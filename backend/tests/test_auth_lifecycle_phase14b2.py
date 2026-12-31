"""
RideFlow — M14B.2 Tests:
Forgot Password, Reset Password, and Authenticated Change Password
"""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from urllib.parse import parse_qs, urlparse
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select

from app.core import rate_limit as rl_module
from app.core.security import generate_refresh_token
from app.database.session import async_session_factory
from app.main import app
from app.modules.auth.dependencies import get_auth_email_provider
from app.modules.auth.models import AuthActionToken, AuthTokenPurpose, RefreshToken
from app.modules.notifications.email_provider import FakeEmailProvider
from app.modules.notifications.models import Notification, NotificationOutboxEvent
from app.modules.users.models import User


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails if e]
    if not normalized:
        return
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


def _extract_token_from_email_body(body_text: str) -> str:
    for line in body_text.splitlines():
        if "token=" in line:
            parsed = urlparse(line.strip())
            values = parse_qs(parsed.query).get("token")
            if values:
                return values[0]
    raise AssertionError("Reset token URL not found in email body")


@pytest.mark.asyncio
async def test_forgot_and_reset_password_lifecycle_anti_enumeration_and_invalidation(
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = _email("m14b2_reset")
    other_email = _email("m14b2_other")
    unknown_email = _email("m14b2_unknown")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: fake_email

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Register primary and secondary users
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "old-password-1", "role": "passenger"},
            )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])

            r_other_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": other_email, "password": "other-password-1", "role": "passenger"},
            )
            assert r_other_reg.status_code == 201

            # Create active refresh sessions for both users
            r_login_1 = await client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "old-password-1"},
            )
            assert r_login_1.status_code == 200
            refresh_token_1 = r_login_1.json()["refresh_token"]

            r_other_login = await client.post(
                "/api/v1/auth/login",
                json={"email": other_email, "password": "other-password-1"},
            )
            assert r_other_login.status_code == 200
            other_refresh_token = r_other_login.json()["refresh_token"]
            fake_email.clear()  # clear registration verification emails before reset checks

            # 1. Existing vs nonexistent email returns identical generic 202 response
            with caplog.at_level(logging.DEBUG):
                r_forgot_unknown = await client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": unknown_email},
                )
                r_forgot_1 = await client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": f"  {email.upper()}  "},
                )

            assert r_forgot_unknown.status_code == 202
            assert r_forgot_1.status_code == 202
            assert r_forgot_unknown.json() == r_forgot_1.json()
            assert r_forgot_1.headers["cache-control"] == "no-store"
            assert len(fake_email.captured_messages) == 1
            first_token = _extract_token_from_email_body(
                fake_email.captured_messages[0].body_text
            )

            # 2. Requesting a second reset invalidates the previous unused token
            r_forgot_2 = await client.post(
                "/api/v1/auth/forgot-password",
                json={"email": email},
            )
            assert r_forgot_2.status_code == 202
            assert len(fake_email.captured_messages) == 2
            second_token = _extract_token_from_email_body(
                fake_email.captured_messages[1].body_text
            )
            assert second_token != first_token

            r_old_tok = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": first_token, "new_password": "new-password-88"},
            )
            assert r_old_tok.status_code == 400
            assert r_old_tok.headers["cache-control"] == "no-store"

            # 3. 8-char minimum enforced on reset-password (7 chars -> 422)
            r_short = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": second_token, "new_password": "short77"},
            )
            assert r_short.status_code == 422

            # 4. Valid reset succeeds and revokes all refresh sessions for user
            r_reset_ok = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": second_token, "new_password": "new-password-88"},
            )
            assert r_reset_ok.status_code == 200
            assert r_reset_ok.headers["cache-control"] == "no-store"

            # Reusing consumed token returns identical 400 error
            r_reuse = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": second_token, "new_password": "another-password-99"},
            )
            assert r_reuse.status_code == 400
            assert r_reuse.json()["detail"] == r_old_tok.json()["detail"]

            # Old password fails, new password succeeds
            r_login_old = await client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "old-password-1"},
            )
            assert r_login_old.status_code == 401
            r_login_new = await client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "new-password-88"},
            )
            assert r_login_new.status_code == 200

            # User's prior refresh token was revoked; other user's token stays valid
            r_refresh_revoked = await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": refresh_token_1},
            )
            assert r_refresh_revoked.status_code == 401

            r_other_refresh = await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": other_refresh_token},
            )
            assert r_other_refresh.status_code == 200

        # 5. Verify zero raw tokens leaked into notifications, outbox, or logs
        assert first_token not in caplog.text
        assert second_token not in caplog.text
        async with async_session_factory() as session:
            notifs = list(
                (
                    await session.execute(
                        select(Notification).where(
                            Notification.recipient_user_id == user_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            outbox_cnt = (
                await session.execute(
                    select(func.count(NotificationOutboxEvent.id)).where(
                        NotificationOutboxEvent.recipient_user_id == user_id
                    )
                )
            ).scalar_one()
            for notif in notifs:
                assert first_token not in notif.body
                assert second_token not in notif.body
                assert first_token not in str(notif.data)
                assert second_token not in str(notif.data)
            assert outbox_cnt == 0
    finally:
        app.dependency_overrides.pop(get_auth_email_provider, None)
        await _cleanup_users([email, other_email])


@pytest.mark.asyncio
async def test_reset_password_rejects_invalid_expired_wrong_purpose_and_concurrent_reuse() -> None:
    email = _email("m14b2_edge")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "initial-password-1", "role": "driver"},
            )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])

            # Insert expired token, wrong-purpose token, and valid token directly
            expired_raw, expired_hash = generate_refresh_token()
            verify_raw, verify_hash = generate_refresh_token()
            valid_raw, valid_hash = generate_refresh_token()
            now = datetime.now(timezone.utc)

            async with async_session_factory() as session:
                async with session.begin():
                    session.add_all(
                        [
                            AuthActionToken(
                                user_id=user_id,
                                purpose=AuthTokenPurpose.PASSWORD_RESET,
                                token_hash=expired_hash,
                                expires_at=now - timedelta(minutes=1),
                            ),
                            AuthActionToken(
                                user_id=user_id,
                                purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                                token_hash=verify_hash,
                                expires_at=now + timedelta(minutes=30),
                            ),
                            AuthActionToken(
                                user_id=user_id,
                                purpose=AuthTokenPurpose.PASSWORD_RESET,
                                token_hash=valid_hash,
                                expires_at=now + timedelta(minutes=30),
                            ),
                        ]
                    )

            r_invalid = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": "nonexistent-token-value", "new_password": "new-password-123"},
            )
            r_expired = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": expired_raw, "new_password": "new-password-123"},
            )
            r_wrong_purpose = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": verify_raw, "new_password": "new-password-123"},
            )
            assert r_invalid.status_code == 400
            assert r_expired.status_code == 400
            assert r_wrong_purpose.status_code == 400
            assert (
                r_invalid.json()["detail"]
                == r_expired.json()["detail"]
                == r_wrong_purpose.json()["detail"]
            )

            # Concurrent reset with the exact same valid token -> only 1 succeeds
            r1, r2 = await asyncio.gather(
                client.post(
                    "/api/v1/auth/reset-password",
                    json={"token": valid_raw, "new_password": "concurrent-pass-1"},
                ),
                client.post(
                    "/api/v1/auth/reset-password",
                    json={"token": valid_raw, "new_password": "concurrent-pass-2"},
                ),
            )
            statuses = sorted([r1.status_code, r2.status_code])
            assert statuses == [200, 400]
    finally:
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_change_password_and_rate_limiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = _email("m14b2_change")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "old-secret-99", "role": "passenger"},
            )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])

            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "old-secret-99"},
            )
            assert r_login.status_code == 200
            access_token = r_login.json()["access_token"]
            refresh_token = r_login.json()["refresh_token"]
            headers = {"Authorization": f"Bearer {access_token}"}

            # Unauthenticated -> 401
            r_unauth = await client.post(
                "/api/v1/auth/change-password",
                json={"current_password": "old-secret-99", "new_password": "new-secret-99"},
            )
            assert r_unauth.status_code == 401

            # 8-character minimum enforced -> 422
            r_short = await client.post(
                "/api/v1/auth/change-password",
                headers=headers,
                json={"current_password": "old-secret-99", "new_password": "short77"},
            )
            assert r_short.status_code == 422

            # Wrong current password -> 401
            r_wrong = await client.post(
                "/api/v1/auth/change-password",
                headers=headers,
                json={"current_password": "wrong-password", "new_password": "new-secret-99"},
            )
            assert r_wrong.status_code == 401

            # Password reuse rejected -> 400
            r_reuse = await client.post(
                "/api/v1/auth/change-password",
                headers=headers,
                json={"current_password": "old-secret-99", "new_password": "old-secret-99"},
            )
            assert r_reuse.status_code == 400

            # Valid change succeeds (8 chars exact boundary) and revokes refresh sessions
            r_change = await client.post(
                "/api/v1/auth/change-password",
                headers=headers,
                json={"current_password": "old-secret-99", "new_password": "exact8ch"},
            )
            assert r_change.status_code == 200
            assert r_change.headers["cache-control"] == "no-store"
            assert r_change.json()["sessions_revoked"] >= 1

            # Prior refresh token is revoked
            r_refresh = await client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": refresh_token},
            )
            assert r_refresh.status_code == 401

            # Fresh login with new password succeeds
            r_fresh = await client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "exact8ch"},
            )
            assert r_fresh.status_code == 200

            async with async_session_factory() as session:
                active_tokens = (
                    await session.execute(
                        select(func.count(RefreshToken.id)).where(
                            RefreshToken.user_id == user_id,
                            RefreshToken.revoked_at.is_(None),
                        )
                    )
                ).scalar_one()
                assert active_tokens == 1  # only the fresh login session

            # Verify rate-limiter wiring on forgot-password using in-memory fake Redis
            class _FakeRedis:
                def __init__(self) -> None:
                    self.counts: dict[str, int] = {}

                async def eval(self, _script: str, _numkeys: int, key: str, window: int):
                    self.counts[key] = self.counts.get(key, 0) + 1
                    return [self.counts[key], window]

            fake_redis = _FakeRedis()
            monkeypatch.setattr(rl_module, "get_redis_client", lambda: fake_redis)
            monkeypatch.setattr(rl_module.settings, "RATE_LIMIT_ENABLED", True)
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_FORGOT_PASSWORD_LIMIT", 1
            )

            r_rl_1 = await client.post(
                "/api/v1/auth/forgot-password",
                json={"email": "nobody@rideflow.example.com"},
            )
            r_rl_2 = await client.post(
                "/api/v1/auth/forgot-password",
                json={"email": "nobody@rideflow.example.com"},
            )
            assert r_rl_1.status_code == 202
            assert r_rl_2.status_code == 429
            assert "retry-after" in r_rl_2.headers
    finally:
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_immediate_access_token_invalidation_and_legacy_login_compatibility() -> None:
    from app.core.security import create_access_token, hash_password
    from app.core.config import settings as app_settings
    import jwt as pyjwt

    email_reset = _email("m14b2_tv_reset")
    email_legacy = _email("m14b2_legacy6")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: fake_email

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1. Registration now enforces 8-char minimum
            r_short_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email_reset, "password": "short77", "role": "passenger"},
            )
            assert r_short_reg.status_code == 422

            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email_reset, "password": "valid-pass-8", "role": "passenger"},
            )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])

            # 2. Login issues access token; valid on /users/me
            r_login1 = await client.post(
                "/api/v1/auth/login",
                json={"email": email_reset, "password": "valid-pass-8"},
            )
            assert r_login1.status_code == 200
            old_access_1 = r_login1.json()["access_token"]
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {old_access_1}"},
                )
            ).status_code == 200

            # Legacy JWT missing `tv` claim or invalid `tv` rejected with 401
            now_ts = int(datetime.now(timezone.utc).timestamp())
            no_tv_jwt = pyjwt.encode(
                {
                    "sub": str(user_id),
                    "role": "passenger",
                    "type": "access",
                    "jti": str(uuid.uuid4()),
                    "iat": now_ts,
                    "exp": now_ts + 300,
                    "iss": app_settings.JWT_ISSUER,
                },
                app_settings.SECRET_KEY,
                algorithm=app_settings.JWT_ALGORITHM,
            )
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {no_tv_jwt}"},
                )
            ).status_code == 401

            # 3. Change password immediately invalidates old_access_1
            r_chg = await client.post(
                "/api/v1/auth/change-password",
                headers={"Authorization": f"Bearer {old_access_1}"},
                json={"current_password": "valid-pass-8", "new_password": "new-valid-pass-8"},
            )
            assert r_chg.status_code == 200
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {old_access_1}"},
                )
            ).status_code == 401

            # Immediate fresh login succeeds with new token_version
            r_login2 = await client.post(
                "/api/v1/auth/login",
                json={"email": email_reset, "password": "new-valid-pass-8"},
            )
            assert r_login2.status_code == 200
            old_access_2 = r_login2.json()["access_token"]
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {old_access_2}"},
                )
            ).status_code == 200

            # 4. Reset password immediately invalidates old_access_2
            assert (
                await client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": email_reset},
                )
            ).status_code == 202
            reset_tok = _extract_token_from_email_body(
                fake_email.captured_messages[-1].body_text
            )
            assert (
                await client.post(
                    "/api/v1/auth/reset-password",
                    json={"token": reset_tok, "new_password": "reset-valid-8"},
                )
            ).status_code == 200
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {old_access_2}"},
                )
            ).status_code == 401

            # Fresh login after reset works, then deactivation revokes access
            r_login3 = await client.post(
                "/api/v1/auth/login",
                json={"email": email_reset, "password": "reset-valid-8"},
            )
            assert r_login3.status_code == 200
            access_3 = r_login3.json()["access_token"]
            assert (
                await client.post(
                    "/api/v1/users/me/deactivate",
                    headers={"Authorization": f"Bearer {access_3}"},
                    json={"confirm": True},
                )
            ).status_code == 200
            r_after_deact = await client.get(
                "/api/v1/users/me",
                headers={"Authorization": f"Bearer {access_3}"},
            )
            assert r_after_deact.status_code in (401, 403)

            # 5. Existing legacy user with a 6-char password can still log in
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        User(
                            email=email_legacy,
                            hashed_password=hash_password("legacy"),
                            is_active=True,
                        )
                    )
            r_legacy_login = await client.post(
                "/api/v1/auth/login",
                json={"email": email_legacy, "password": "legacy"},
            )
            assert r_legacy_login.status_code == 200
            # Keep unused create_access_token import check clean
            _ = create_access_token(user_id=user_id, role="passenger", token_version=1)
    finally:
        app.dependency_overrides.pop(get_auth_email_provider, None)
        await _cleanup_users([email_reset, email_legacy])


@pytest.mark.asyncio
async def test_inactive_users_and_dual_rate_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.core.security import hash_password

    inactive_email = _email("m14b2_inactive")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: fake_email

    try:
        async with async_session_factory() as session:
            async with session.begin():
                user = User(
                    email=inactive_email,
                    hashed_password=hash_password("inactive-pass-8"),
                    is_active=False,
                )
                session.add(user)
                await session.flush()
                inactive_user_id = user.id

                raw_reset, hash_reset = generate_refresh_token()
                session.add(
                    AuthActionToken(
                        user_id=inactive_user_id,
                        purpose=AuthTokenPurpose.PASSWORD_RESET,
                        token_hash=hash_reset,
                        expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
                    )
                )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Inactive account on forgot-password -> 202 and 0 emails sent
            r_inact_forgot = await client.post(
                "/api/v1/auth/forgot-password",
                json={"email": inactive_email},
            )
            assert r_inact_forgot.status_code == 202
            assert len(fake_email.captured_messages) == 0

            # Inactive account on reset-password -> 403
            r_inact_reset = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": raw_reset, "new_password": "new-inactive-8"},
            )
            assert r_inact_reset.status_code == 403

            # Dual forgot-password rate limits + reset-password + change-password 429s
            class _FakeRedis:
                def __init__(self) -> None:
                    self.counts: dict[str, int] = {}

                async def eval(self, _script: str, _numkeys: int, key: str, window: int):
                    self.counts[key] = self.counts.get(key, 0) + 1
                    return [self.counts[key], window]

            fake_redis = _FakeRedis()
            monkeypatch.setattr(rl_module, "get_redis_client", lambda: fake_redis)
            monkeypatch.setattr(rl_module.settings, "RATE_LIMIT_ENABLED", True)
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_FORGOT_PASSWORD_LIMIT", 5
            )
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_FORGOT_PASSWORD_IP_LIMIT", 3
            )
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_RESET_PASSWORD_LIMIT", 1
            )
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_CHANGE_PASSWORD_LIMIT", 1
            )

            # Distinct emails from same IP cannot bypass the per-IP ceiling (3)
            for idx in range(3):
                r_ok = await client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": f"spray{idx}@rideflow.example.com"},
                )
                assert r_ok.status_code == 202
            r_ip_blocked = await client.post(
                "/api/v1/auth/forgot-password",
                json={"email": "spray_new@rideflow.example.com"},
            )
            assert r_ip_blocked.status_code == 429

            # Reset-password 429
            assert (
                await client.post(
                    "/api/v1/auth/reset-password",
                    json={"token": "bad", "new_password": "new-pass-88"},
                )
            ).status_code == 400
            assert (
                await client.post(
                    "/api/v1/auth/reset-password",
                    json={"token": "bad", "new_password": "new-pass-88"},
                )
            ).status_code == 429

            # Change-password 429
            assert (
                await client.post(
                    "/api/v1/auth/change-password",
                    json={"current_password": "x", "new_password": "new-pass-88"},
                )
            ).status_code == 401
            assert (
                await client.post(
                    "/api/v1/auth/change-password",
                    json={"current_password": "x", "new_password": "new-pass-88"},
                )
            ).status_code == 429
    finally:
        app.dependency_overrides.pop(get_auth_email_provider, None)
        await _cleanup_users([inactive_email])
