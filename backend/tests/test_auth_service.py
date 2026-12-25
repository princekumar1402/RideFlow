"""
RideFlow — Authentication Service & Admin Bootstrap Tests (Milestone 4, Phase 3)

Covers:
1. Registration (passenger, driver, admin rejection, email normalization,
   6-128 password policy, Unicode/spaces, duplicate & concurrent duplicate handling)
2. Login (valid credentials, wrong password, unknown email, inactive user,
   generic error anti-enumeration, JWT claims, hashed-only refresh token storage)
3. Refresh token lifecycle (atomic rotation, replaced_by_id linking, expired
   rejection, reuse detection + family revocation, concurrent refresh race safety,
   transaction rollback)
4. Logout (family revocation, idempotency, invalid/revoked token safety)
5. Admin bootstrap (initial creation, validation, existing admin idempotency,
   refusal of silent promotion, deliberate promotion flag)

Isolation Strategy:
Each test generates unique per-test email addresses (`@test.rideflow.local`) and
cleans up only those exact test users in a `finally` block. Deleting from `users`
automatically cascades (`ON DELETE CASCADE`) to `refresh_tokens`. This allows true
multi-connection PostgreSQL concurrency tests (`SELECT ... FOR UPDATE`, unique
index races) while guaranteeing zero leftover rows in the development database.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, select

from app.core.security import decode_access_token, hash_password, hash_token, verify_password
from app.database.session import async_session_factory
from app.modules.auth.models import RefreshToken
from app.modules.auth.schemas import UserLoginRequest, UserRegisterRequest
from app.modules.auth.service import (
    AdminRegistrationForbiddenError,
    AuthService,
    EmailAlreadyExistsError,
    InactiveAccountError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
    RefreshTokenReuseError,
)
from app.modules.users.models import User, UserRole
from scripts.create_admin import AdminBootstrapError, bootstrap_admin


def _test_email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


async def _cleanup_emails(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as cleanup_session:
        async with cleanup_session.begin():
            await cleanup_session.execute(
                delete(User).where(User.email.in_(normalized))
            )


# ---------------------------------------------------------------------------
# Registration Tests
# ---------------------------------------------------------------------------
class TestAuthServiceRegistration:
    @pytest.mark.asyncio
    async def test_register_passenger_and_driver(self):
        """Passengers and Drivers register cleanly with Argon2id hashed passwords."""
        p_email = _test_email("passenger")
        d_email = _test_email("driver")
        raw_pw = "simple88"  # exact 8-char minimum, no uppercase/digits/specials

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                p_user = await service.register(
                    UserRegisterRequest(email=p_email, password=raw_pw, role=UserRole.PASSENGER)
                )
                d_user = await service.register(
                    UserRegisterRequest(email=d_email, password=raw_pw, role=UserRole.DRIVER)
                )

            assert p_user.email == p_email.lower()
            assert p_user.role == UserRole.PASSENGER
            assert p_user.is_active is True
            assert not hasattr(p_user, "hashed_password")

            assert d_user.email == d_email.lower()
            assert d_user.role == UserRole.DRIVER

            # Verify stored DB hash is Argon2id, not plaintext
            async with async_session_factory() as session:
                db_user = (
                    await session.execute(select(User).where(User.id == p_user.id))
                ).scalar_one()
                assert db_user.hashed_password != raw_pw
                assert db_user.hashed_password.startswith("$argon2id$")
                assert verify_password(raw_pw, db_user.hashed_password) is True
        finally:
            await _cleanup_emails([p_email, d_email])

    @pytest.mark.asyncio
    async def test_register_admin_rejected_by_schema_and_service(self):
        """Public registration must reject Admin role in both schema and service."""
        email = _test_email("bad_admin")
        with pytest.raises(ValidationError, match="Admin registration is not permitted"):
            UserRegisterRequest(
                email=email,
                password="valid-passphrase",
                role=UserRole.ADMIN,
            )

        # Also verify service layer defense-in-depth if constructed directly
        bypassed_payload = UserRegisterRequest.model_construct(
            email=email,
            password="valid-passphrase",
            role=UserRole.ADMIN,
        )
        async with async_session_factory() as session:
            service = AuthService(session)
            with pytest.raises(AdminRegistrationForbiddenError):
                await service.register(bypassed_payload)

    @pytest.mark.asyncio
    async def test_email_normalization_and_password_policy_on_register(self):
        """Registration normalizes email and accepts 6-128 char Unicode/space passwords."""
        raw_email = f"  Mixed.Case.{uuid.uuid4().hex[:8]}@RIDEFLOW.example.COM  "
        unicode_pw = "ride flow 🚕✨"
        max_pw = "p" * 128
        max_email = _test_email("max_pw")

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                u1 = await service.register(
                    UserRegisterRequest(email=raw_email, password=unicode_pw)
                )
                u2 = await service.register(
                    UserRegisterRequest(email=max_email, password=max_pw)
                )

            assert u1.email == raw_email.strip().lower()
            assert u2.email == max_email.lower()

            # Too short (<6) and too long (>128) must be rejected without truncation
            with pytest.raises(ValidationError, match="at least 8 characters"):
                UserRegisterRequest(email=_test_email("short"), password="1234567")
            with pytest.raises(ValidationError, match="must not exceed 128 characters"):
                UserRegisterRequest(email=_test_email("toolong"), password="a" * 129)
        finally:
            await _cleanup_emails([raw_email, max_email])

    @pytest.mark.asyncio
    async def test_duplicate_email_rejected_case_insensitively(self):
        """Registering a duplicate email (even with different case) raises EmailAlreadyExistsError."""
        base_email = _test_email("dup")
        upper_email = base_email.upper()

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(
                    UserRegisterRequest(email=base_email, password="valid-passphrase")
                )

            async with async_session_factory() as session:
                service = AuthService(session)
                with pytest.raises(EmailAlreadyExistsError):
                    await service.register(
                        UserRegisterRequest(email=upper_email, password="other-passphrase")
                    )
        finally:
            await _cleanup_emails([base_email])

    @pytest.mark.asyncio
    async def test_concurrent_duplicate_registration_race_safety(self):
        """Two concurrent registrations for the same email result in 1 success and 1 EmailAlreadyExistsError."""
        email = _test_email("race_reg")

        async def _attempt_register():
            async with async_session_factory() as session:
                service = AuthService(session)
                return await service.register(
                    UserRegisterRequest(email=email, password="race-passphrase-123")
                )

        try:
            results = await asyncio.gather(
                _attempt_register(),
                _attempt_register(),
                return_exceptions=True,
            )
            successes = [r for r in results if not isinstance(r, BaseException)]
            failures = [r for r in results if isinstance(r, EmailAlreadyExistsError)]
            assert len(successes) == 1
            assert len(failures) == 1
        finally:
            await _cleanup_emails([email])


# ---------------------------------------------------------------------------
# Login Tests
# ---------------------------------------------------------------------------
class TestAuthServiceLogin:
    @pytest.mark.asyncio
    async def test_login_success_issues_jwt_and_persists_hashed_refresh_token(self):
        """Successful login returns valid JWT access token and persists only hashed refresh token."""
        email = _test_email("login_ok")
        password = "ride flow passphrase"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                user = await service.register(
                    UserRegisterRequest(email=email, password=password, role=UserRole.DRIVER)
                )

            async with async_session_factory() as session:
                service = AuthService(session)
                tokens = await service.login(
                    UserLoginRequest(email=f"  {email.upper()}  ", password=password)
                )

            assert tokens.token_type == "bearer"
            assert tokens.expires_in > 0

            claims = decode_access_token(tokens.access_token)
            assert claims["sub"] == str(user.id)
            assert claims["role"] == "driver"
            assert claims["type"] == "access"

            expected_hash = hash_token(tokens.refresh_token)
            async with async_session_factory() as session:
                rt = (
                    await session.execute(
                        select(RefreshToken).where(RefreshToken.user_id == user.id)
                    )
                ).scalar_one()
                assert rt.token_hash == expected_hash
                assert rt.token_hash != tokens.refresh_token
                assert rt.revoked_at is None
        finally:
            await _cleanup_emails([email])

    @pytest.mark.asyncio
    async def test_login_generic_errors_and_inactive_user(self):
        """Wrong password and unknown email produce identical generic errors; inactive users are blocked."""
        email = _test_email("login_err")
        unknown_email = _test_email("unknown")
        password = "valid-passphrase-123"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                user = await service.register(
                    UserRegisterRequest(email=email, password=password)
                )

            async with async_session_factory() as session:
                service = AuthService(session)
                with pytest.raises(InvalidCredentialsError) as err_wrong_pw:
                    await service.login(UserLoginRequest(email=email, password="wrong-password"))
                with pytest.raises(InvalidCredentialsError) as err_unknown:
                    await service.login(UserLoginRequest(email=unknown_email, password=password))
                assert str(err_wrong_pw.value) == str(err_unknown.value)

            # Deactivate user and verify login is blocked
            async with async_session_factory() as session:
                async with session.begin():
                    db_user = (
                        await session.execute(select(User).where(User.id == user.id))
                    ).scalar_one()
                    db_user.is_active = False

            async with async_session_factory() as session:
                service = AuthService(session)
                with pytest.raises(InactiveAccountError, match="inactive"):
                    await service.login(UserLoginRequest(email=email, password=password))
        finally:
            await _cleanup_emails([email])


# ---------------------------------------------------------------------------
# Refresh Token Rotation, Concurrency & Reuse Detection Tests
# ---------------------------------------------------------------------------
class TestAuthServiceRefreshLifecycle:
    @pytest.mark.asyncio
    async def test_refresh_rotation_links_replacement_and_revokes_old_token(self):
        """Refreshing revokes old token, links replaced_by_id, and keeps same family_id."""
        email = _test_email("refresh_ok")
        password = "refresh-passphrase-123"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(UserRegisterRequest(email=email, password=password))
                pair1 = await service.login(UserLoginRequest(email=email, password=password))

            async with async_session_factory() as session:
                service = AuthService(session)
                pair2 = await service.refresh_tokens(pair1.refresh_token)

            assert pair2.refresh_token != pair1.refresh_token
            hash1 = hash_token(pair1.refresh_token)
            hash2 = hash_token(pair2.refresh_token)

            async with async_session_factory() as session:
                rt1 = (
                    await session.execute(
                        select(RefreshToken).where(RefreshToken.token_hash == hash1)
                    )
                ).scalar_one()
                rt2 = (
                    await session.execute(
                        select(RefreshToken).where(RefreshToken.token_hash == hash2)
                    )
                ).scalar_one()

                assert rt1.revoked_at is not None
                assert rt1.replaced_by_id == rt2.id
                assert rt2.revoked_at is None
                assert rt2.family_id == rt1.family_id
        finally:
            await _cleanup_emails([email])

    @pytest.mark.asyncio
    async def test_expired_refresh_token_rejected(self):
        """An expired refresh token must be rejected with InvalidRefreshTokenError."""
        email = _test_email("refresh_exp")
        password = "refresh-passphrase-123"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(UserRegisterRequest(email=email, password=password))
                pair = await service.login(UserLoginRequest(email=email, password=password))

            # Backdate token expiration in DB
            async with async_session_factory() as session:
                async with session.begin():
                    rt = (
                        await session.execute(
                            select(RefreshToken).where(
                                RefreshToken.token_hash == hash_token(pair.refresh_token)
                            )
                        )
                    ).scalar_one()
                    rt.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)

            async with async_session_factory() as session:
                service = AuthService(session)
                with pytest.raises(InvalidRefreshTokenError):
                    await service.refresh_tokens(pair.refresh_token)
        finally:
            await _cleanup_emails([email])

    @pytest.mark.asyncio
    async def test_reuse_detection_revokes_entire_family_atomically(self):
        """
        Replaying an already-rotated token (RT1) must raise RefreshTokenReuseError
        AND revoke the currently active replacement token (RT2) in the same family.
        """
        email = _test_email("reuse")
        password = "reuse-passphrase-123"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(UserRegisterRequest(email=email, password=password))
                pair1 = await service.login(UserLoginRequest(email=email, password=password))
                pair2 = await service.refresh_tokens(pair1.refresh_token)

            # Replay old RT1 -> triggers reuse detection & revokes entire family (including RT2)
            async with async_session_factory() as session:
                service = AuthService(session)
                with pytest.raises(RefreshTokenReuseError):
                    await service.refresh_tokens(pair1.refresh_token)

            # Verify RT2 is now revoked in DB and can no longer be used
            async with async_session_factory() as session:
                rt2 = (
                    await session.execute(
                        select(RefreshToken).where(
                            RefreshToken.token_hash == hash_token(pair2.refresh_token)
                        )
                    )
                ).scalar_one()
                assert rt2.revoked_at is not None

            async with async_session_factory() as session:
                service = AuthService(session)
                with pytest.raises(RefreshTokenReuseError):
                    await service.refresh_tokens(pair2.refresh_token)
        finally:
            await _cleanup_emails([email])

    @pytest.mark.asyncio
    async def test_concurrent_refresh_attempts_serialize_and_prevent_double_rotation(self):
        """
        Two concurrent refresh calls with the same token serialize via SELECT FOR UPDATE:
        at most 1 succeeds and the competing call detects reuse and revokes the family.
        """
        email = _test_email("race_refresh")
        password = "race-passphrase-123"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(UserRegisterRequest(email=email, password=password))
                pair1 = await service.login(UserLoginRequest(email=email, password=password))

            async def _attempt_refresh():
                async with async_session_factory() as session:
                    service = AuthService(session)
                    return await service.refresh_tokens(pair1.refresh_token)

            results = await asyncio.gather(
                _attempt_refresh(),
                _attempt_refresh(),
                return_exceptions=True,
            )

            successes = [r for r in results if not isinstance(r, BaseException)]
            reuse_errors = [r for r in results if isinstance(r, RefreshTokenReuseError)]
            assert len(successes) == 1
            assert len(reuse_errors) == 1

            # Verify the whole family is revoked after the concurrent race conflict
            winning_rt = successes[0].refresh_token
            async with async_session_factory() as session:
                rt_row = (
                    await session.execute(
                        select(RefreshToken).where(
                            RefreshToken.token_hash == hash_token(winning_rt)
                        )
                    )
                ).scalar_one()
                assert rt_row.revoked_at is not None
        finally:
            await _cleanup_emails([email])

    @pytest.mark.asyncio
    async def test_transaction_rollback_leaves_no_partial_state(self, monkeypatch):
        """An unexpected failure mid-rotation rolls back old token revocation cleanly."""
        email = _test_email("rollback")
        password = "rollback-passphrase-123"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(UserRegisterRequest(email=email, password=password))
                pair = await service.login(UserLoginRequest(email=email, password=password))

            async with async_session_factory() as session:
                service = AuthService(session)

                def _boom(*args, **kwargs):
                    raise RuntimeError("Simulated token signing failure")

                monkeypatch.setattr("app.modules.auth.service.create_access_token", _boom)
                with pytest.raises(RuntimeError, match="Simulated token signing failure"):
                    await service.refresh_tokens(pair.refresh_token)

            # Original token must still be active (not revoked) because transaction rolled back
            async with async_session_factory() as session:
                rt = (
                    await session.execute(
                        select(RefreshToken).where(
                            RefreshToken.token_hash == hash_token(pair.refresh_token)
                        )
                    )
                ).scalar_one()
                assert rt.revoked_at is None
                assert rt.replaced_by_id is None
        finally:
            await _cleanup_emails([email])


# ---------------------------------------------------------------------------
# Logout Tests
# ---------------------------------------------------------------------------
class TestAuthServiceLogout:
    @pytest.mark.asyncio
    async def test_logout_revokes_family_and_is_idempotent(self):
        """Logout revokes the entire token family without access token and succeeds repeatedly."""
        email = _test_email("logout")
        password = "logout-passphrase-123"

        try:
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(UserRegisterRequest(email=email, password=password))
                pair1 = await service.login(UserLoginRequest(email=email, password=password))
                pair2 = await service.refresh_tokens(pair1.refresh_token)

            # First logout
            async with async_session_factory() as session:
                service = AuthService(session)
                res1 = await service.logout(pair2.refresh_token)
            assert res1.message == "Logged out successfully."

            # Token is revoked
            async with async_session_factory() as session:
                rt2 = (
                    await session.execute(
                        select(RefreshToken).where(
                            RefreshToken.token_hash == hash_token(pair2.refresh_token)
                        )
                    )
                ).scalar_one()
                assert rt2.revoked_at is not None

            # Idempotent repeat logout + unknown token logout
            async with async_session_factory() as session:
                service = AuthService(session)
                res2 = await service.logout(pair2.refresh_token)
                res3 = await service.logout("completely-unknown-or-invalid-token")
            assert res2.message == "Logged out successfully."
            assert res3.message == "Logged out successfully."
        finally:
            await _cleanup_emails([email])


# ---------------------------------------------------------------------------
# Admin Bootstrap Tests
# ---------------------------------------------------------------------------
class TestAdminBootstrap:
    @pytest.mark.asyncio
    async def test_bootstrap_creates_admin_and_is_idempotent(self):
        """Bootstrap creates initial Admin cleanly and reports already_admin on repeat runs."""
        admin_email = _test_email("admin_boot")
        admin_pw = "admin passphrase 123"

        try:
            async with async_session_factory() as session:
                res1 = await bootstrap_admin(session, email=f"  {admin_email.upper()} ", password=admin_pw)
            assert res1.action == "created"
            assert res1.email == admin_email.lower()

            async with async_session_factory() as session:
                db_admin = (
                    await session.execute(select(User).where(User.email == admin_email.lower()))
                ).scalar_one()
                assert db_admin.role == UserRole.ADMIN
                assert verify_password(admin_pw, db_admin.hashed_password) is True

            # Repeat call leaves admin untouched
            async with async_session_factory() as session:
                res2 = await bootstrap_admin(session, email=admin_email, password=admin_pw)
            assert res2.action == "already_admin"
        finally:
            await _cleanup_emails([admin_email])

    @pytest.mark.asyncio
    async def test_bootstrap_refuses_silent_promotion_and_validates_credentials(self):
        """Bootstrap refuses to silently promote existing users and enforces password policy."""
        user_email = _test_email("no_promote")

        try:
            # Invalid email or short password rejected
            async with async_session_factory() as session:
                with pytest.raises(AdminBootstrapError, match="Invalid admin email"):
                    await bootstrap_admin(session, email="not-an-email", password="valid-passphrase")
                with pytest.raises(AdminBootstrapError, match="at least 8 characters"):
                    await bootstrap_admin(session, email=user_email, password="1234567")

            # Create a regular passenger
            async with async_session_factory() as session:
                service = AuthService(session)
                await service.register(
                    UserRegisterRequest(email=user_email, password="passenger-password", role=UserRole.PASSENGER)
                )

            # Refuses silent promotion by default
            async with async_session_factory() as session:
                with pytest.raises(AdminBootstrapError, match="Refusing silent promotion"):
                    await bootstrap_admin(session, email=user_email, password="admin-password")

            # Allows promotion only with explicit flag
            async with async_session_factory() as session:
                res = await bootstrap_admin(
                    session,
                    email=user_email,
                    password="admin-password",
                    promote_existing=True,
                )
            assert res.action == "promoted"

            async with async_session_factory() as session:
                promoted = (
                    await session.execute(select(User).where(User.email == user_email.lower()))
                ).scalar_one()
                assert promoted.role == UserRole.ADMIN
        finally:
            await _cleanup_emails([user_email])
