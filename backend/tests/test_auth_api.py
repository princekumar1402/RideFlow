"""
RideFlow — Authentication API & RBAC Integration Tests (Milestone 4, Phase 4)

Covers:
1. Auth API endpoints (/api/v1/auth/register, /login, /refresh, /logout)
2. Protected user profile endpoint (/api/v1/users/me)
3. Auth dependencies (missing header, invalid Bearer, expired JWT, invalid sig,
   wrong token type, unknown user, inactive user, authoritative DB role)
4. RBAC enforcement (/api/v1/drivers/access, /api/v1/admin/status, require_passenger,
   immediate effect of DB role change & account deactivation, single DB query caching)
5. Response schema safety (no password hashes or refresh token hashes exposed)

Isolation Strategy:
Each test uses unique per-test `@rideflow.example.com` emails and deletes those
exact users in a `finally` block (cascading to `refresh_tokens`). Zero test
data remains in the development database.
"""

from datetime import timedelta
import uuid

from fastapi import Depends, FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
import jwt as pyjwt
import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import create_access_token, hash_token
from app.database.session import async_session_factory
from app.main import app
from app.modules.auth.dependencies import (
    get_current_user,
    require_driver,
    require_passenger,
    require_role,
)
from app.modules.auth.models import RefreshToken
from app.modules.users.models import User, UserRole
from scripts.create_admin import bootstrap_admin


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


async def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


# ---------------------------------------------------------------------------
# Auth API Endpoints: Register, Login, Refresh, Logout
# ---------------------------------------------------------------------------
class TestAuthAPIEndpoints:
    @pytest.mark.asyncio
    async def test_register_passenger_and_driver_and_reject_admin(self):
        """POST /register creates passenger/driver (201), normalizes email, rejects admin (422)."""
        p_email = f"  Passenger.{uuid.uuid4().hex[:8]}@RIDEFLOW.example.COM  "
        d_email = _email("api_driver")
        a_email = _email("api_admin")

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Passenger registration
                res_p = await client.post(
                    "/api/v1/auth/register",
                    json={"email": p_email, "password": "ride flow secret", "role": "passenger"},
                )
                assert res_p.status_code == 201
                body_p = res_p.json()
                assert body_p["email"] == p_email.strip().lower()
                assert body_p["role"] == "passenger"
                assert body_p["is_active"] is True
                assert "hashed_password" not in body_p
                assert "password" not in body_p

                # Driver registration
                res_d = await client.post(
                    "/api/v1/auth/register",
                    json={"email": d_email, "password": "driver secret 123", "role": "driver"},
                )
                assert res_d.status_code == 201
                assert res_d.json()["role"] == "driver"

                # Duplicate email (different case) -> 409 Conflict
                res_dup = await client.post(
                    "/api/v1/auth/register",
                    json={"email": p_email.strip().upper(), "password": "another password"},
                )
                assert res_dup.status_code == 409

                # Public Admin registration -> 422 Validation Error
                res_a = await client.post(
                    "/api/v1/auth/register",
                    json={"email": a_email, "password": "admin secret 123", "role": "admin"},
                )
                assert res_a.status_code == 422
        finally:
            await _cleanup([p_email, d_email, a_email])

    @pytest.mark.asyncio
    async def test_login_success_invalid_and_inactive(self):
        """POST /login handles valid credentials (200), invalid (401 generic), and inactive (403)."""
        email = _email("api_login")
        password = "valid-passphrase-123"

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": password},
                )

                # Valid login (case-insensitive email)
                res_ok = await client.post(
                    "/api/v1/auth/login",
                    json={"email": f"  {email.upper()} ", "password": password},
                )
                assert res_ok.status_code == 200
                tokens = res_ok.json()
                assert tokens["token_type"] == "bearer"
                assert tokens["expires_in"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60
                assert "access_token" in tokens
                assert "refresh_token" in tokens
                assert "hashed_password" not in tokens

                # Wrong password vs unknown email -> same generic 401 message
                res_bad_pw = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "wrong-password"},
                )
                res_unknown = await client.post(
                    "/api/v1/auth/login",
                    json={"email": _email("missing"), "password": password},
                )
                assert res_bad_pw.status_code == 401
                assert res_unknown.status_code == 401
                assert res_bad_pw.json()["detail"] == res_unknown.json()["detail"]

                # Deactivate user in DB -> 403 Forbidden
                async with async_session_factory() as session:
                    async with session.begin():
                        user = (
                            await session.execute(select(User).where(User.email == email))
                        ).scalar_one()
                        user.is_active = False

                res_inactive = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": password},
                )
                assert res_inactive.status_code == 403
        finally:
            await _cleanup([email])

    @pytest.mark.asyncio
    async def test_refresh_rotation_reuse_detection_and_idempotent_logout(self):
        """
        POST /refresh rotates tokens cleanly and revokes family on reuse;
        POST /logout works without an access token and is idempotent.
        """
        email = _email("api_refresh")
        password = "refresh-passphrase-123"

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": password},
                )
                login_res = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": password},
                )
                rt1 = login_res.json()["refresh_token"]

                # 1. Valid refresh rotation
                ref_res = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": rt1},
                )
                assert ref_res.status_code == 200
                rt2 = ref_res.json()["refresh_token"]
                assert rt2 != rt1

                # 2. Reuse RT1 -> 401 and revokes entire family (including RT2)
                reuse_res = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": rt1},
                )
                assert reuse_res.status_code == 401

                # RT2 should now also be rejected (family revoked)
                rt2_after_reuse = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": rt2},
                )
                assert rt2_after_reuse.status_code == 401

                # 3. Fresh login -> logout without Bearer header -> idempotent
                login2 = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": password},
                )
                rt3 = login2.json()["refresh_token"]

                out1 = await client.post("/api/v1/auth/logout", json={"refresh_token": rt3})
                out2 = await client.post("/api/v1/auth/logout", json={"refresh_token": rt3})
                assert out1.status_code == 200
                assert out2.status_code == 200
                assert out1.json()["message"] == "Logged out successfully."

                # Refresh after logout fails
                post_logout_refresh = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": rt3},
                )
                assert post_logout_refresh.status_code == 401
        finally:
            await _cleanup([email])


# ---------------------------------------------------------------------------
# Authentication Dependencies & /api/v1/users/me Tests
# ---------------------------------------------------------------------------
class TestAuthDependenciesAndUserProfile:
    @pytest.mark.asyncio
    async def test_users_me_rejects_invalid_tokens_and_returns_safe_profile(self):
        """Verify missing, malformed, expired, bad-signature, wrong-type, unknown-user, and valid tokens."""
        email = _email("api_me")
        password = "profile-passphrase-123"

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                reg = await client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": password},
                )
                user_id = reg.json()["id"]

                login = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": password},
                )
                access_token = login.json()["access_token"]

                # Missing header -> 401
                assert (await client.get("/api/v1/users/me")).status_code == 401

                # Non-Bearer scheme -> 401
                assert (
                    await client.get(
                        "/api/v1/users/me", headers={"Authorization": "Basic abc123"}
                    )
                ).status_code == 401

                # Malformed Bearer token -> 401
                assert (
                    await client.get(
                        "/api/v1/users/me", headers={"Authorization": "Bearer not.a.jwt"}
                    )
                ).status_code == 401

                # Expired JWT -> 401
                expired_jwt = create_access_token(
                    user_id=user_id, role="passenger", expires_delta=timedelta(seconds=-5)
                )
                assert (
                    await client.get(
                        "/api/v1/users/me",
                        headers={"Authorization": f"Bearer {expired_jwt}"},
                    )
                ).status_code == 401

                # Invalid signature -> 401
                bad_sig = pyjwt.encode(
                    {
                        "sub": user_id,
                        "role": "passenger",
                        "type": "access",
                        "jti": str(uuid.uuid4()),
                        "iat": 1700000000,
                        "exp": 9999999999,
                        "iss": settings.JWT_ISSUER,
                    },
                    key="wrong-secret-key",
                    algorithm=settings.JWT_ALGORITHM,
                )
                assert (
                    await client.get(
                        "/api/v1/users/me", headers={"Authorization": f"Bearer {bad_sig}"}
                    )
                ).status_code == 401

                # Wrong token type -> 401
                wrong_type = pyjwt.encode(
                    {
                        "sub": user_id,
                        "role": "passenger",
                        "type": "refresh",
                        "jti": str(uuid.uuid4()),
                        "iat": 1700000000,
                        "exp": 9999999999,
                        "iss": settings.JWT_ISSUER,
                    },
                    key=settings.SECRET_KEY,
                    algorithm=settings.JWT_ALGORITHM,
                )
                assert (
                    await client.get(
                        "/api/v1/users/me", headers={"Authorization": f"Bearer {wrong_type}"}
                    )
                ).status_code == 401

                # Unknown user UUID -> 401
                ghost_token = create_access_token(user_id=uuid.uuid4(), role="passenger")
                assert (
                    await client.get(
                        "/api/v1/users/me", headers={"Authorization": f"Bearer {ghost_token}"}
                    )
                ).status_code == 401

                # Valid token -> 200 with safe profile fields only
                me_res = await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                assert me_res.status_code == 200
                profile = me_res.json()
                assert profile["id"] == user_id
                assert profile["email"] == email.lower()
                assert profile["role"] == "passenger"
                assert profile["is_active"] is True
                assert "created_at" in profile
                assert "hashed_password" not in profile
                assert "token_hash" not in profile
        finally:
            await _cleanup([email])


# ---------------------------------------------------------------------------
# RBAC Enforcement & Authoritative DB Role Tests
# ---------------------------------------------------------------------------
class TestRBACEnforcement:
    @pytest.mark.asyncio
    async def test_role_matrix_and_immediate_db_role_and_status_changes(self):
        """
        Verify Passenger, Driver, and Admin RBAC boundaries, and prove that
        DB role changes and account deactivation take effect immediately even
        with a previously issued unexpired JWT.
        """
        p_email = _email("rbac_passenger")
        d_email = _email("rbac_driver")
        a_email = _email("rbac_admin")
        password = "rbac-passphrase-123"

        try:
            # Bootstrap admin safely
            async with async_session_factory() as session:
                await bootstrap_admin(session, email=a_email, password=password)

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": p_email, "password": password, "role": "passenger"},
                )
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": d_email, "password": password, "role": "driver"},
                )

                p_token = (
                    await client.post("/api/v1/auth/login", json={"email": p_email, "password": password})
                ).json()["access_token"]
                d_token = (
                    await client.post("/api/v1/auth/login", json={"email": d_email, "password": password})
                ).json()["access_token"]
                a_token = (
                    await client.post("/api/v1/auth/login", json={"email": a_email, "password": password})
                ).json()["access_token"]

                # 1. Passenger: allowed /users/me, denied driver & admin endpoints
                assert (
                    await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {p_token}"})
                ).status_code == 200
                assert (
                    await client.get("/api/v1/drivers/access", headers={"Authorization": f"Bearer {p_token}"})
                ).status_code == 403
                assert (
                    await client.get("/api/v1/admin/status", headers={"Authorization": f"Bearer {p_token}"})
                ).status_code == 403

                # 2. Driver: allowed /drivers/access, denied /admin/status
                drv_res = await client.get(
                    "/api/v1/drivers/access", headers={"Authorization": f"Bearer {d_token}"}
                )
                assert drv_res.status_code == 200
                assert drv_res.json()["role"] == "driver"
                assert (
                    await client.get("/api/v1/admin/status", headers={"Authorization": f"Bearer {d_token}"})
                ).status_code == 403

                # 3. Admin: allowed /admin/status
                adm_res = await client.get(
                    "/api/v1/admin/status", headers={"Authorization": f"Bearer {a_token}"}
                )
                assert adm_res.status_code == 200
                assert adm_res.json()["role"] == "admin"

                # 4. JWT role claim is NOT trusted over DB role:
                # Mint a token with role='admin' in JWT claims for the PASSENGER user
                async with async_session_factory() as session:
                    p_user = (
                        await session.execute(select(User).where(User.email == p_email))
                    ).scalar_one()
                    p_user_id = p_user.id

                spoofed_claim_token = create_access_token(user_id=p_user_id, role="admin")
                assert (
                    await client.get(
                        "/api/v1/admin/status",
                        headers={"Authorization": f"Bearer {spoofed_claim_token}"},
                    )
                ).status_code == 403

                # 5. Promote passenger -> driver in DB; the OLD p_token (with role='passenger' claim)
                # must IMMEDIATELY grant access to /api/v1/drivers/access!
                async with async_session_factory() as session:
                    async with session.begin():
                        db_u = (
                            await session.execute(select(User).where(User.id == p_user_id))
                        ).scalar_one()
                        db_u.role = UserRole.DRIVER

                promoted_res = await client.get(
                    "/api/v1/drivers/access",
                    headers={"Authorization": f"Bearer {p_token}"},
                )
                assert promoted_res.status_code == 200
                assert promoted_res.json()["role"] == "driver"

                # 6. Deactivate user in DB; the OLD p_token must IMMEDIATELY fail with 403
                async with async_session_factory() as session:
                    async with session.begin():
                        db_u = (
                            await session.execute(select(User).where(User.id == p_user_id))
                        ).scalar_one()
                        db_u.is_active = False

                assert (
                    await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {p_token}"})
                ).status_code == 403
                assert (
                    await client.get("/api/v1/drivers/access", headers={"Authorization": f"Bearer {p_token}"})
                ).status_code == 403
        finally:
            await _cleanup([p_email, d_email, a_email])

    @pytest.mark.asyncio
    async def test_require_passenger_and_single_db_lookup_per_request(self, monkeypatch):
        """
        Verify `require_passenger` enforces PASSENGER role and FastAPI caches
        `get_current_user` so UserRepository.get_by_id runs only once per request.
        """
        # Direct guard verification for require_passenger
        p_user = User(id=uuid.uuid4(), email="p@rideflow.example.com", hashed_password="x", role=UserRole.PASSENGER, is_active=True)
        d_user = User(id=uuid.uuid4(), email="d@rideflow.example.com", hashed_password="x", role=UserRole.DRIVER, is_active=True)
        assert require_passenger(p_user) is p_user
        with pytest.raises(HTTPException) as exc:
            require_passenger(d_user)
        assert exc.value.status_code == 403

        with pytest.raises(ValueError, match="At least one allowed role"):
            require_role()

        # Verify single DB lookup when multiple dependencies depend on get_current_user
        email = _email("single_query")
        password = "single-query-passphrase"
        calls = 0

        from app.modules.users.repository import UserRepository
        orig_get_by_id = UserRepository.get_by_id

        async def counted_get_by_id(self, user_id):
            nonlocal calls
            calls += 1
            return await orig_get_by_id(self, user_id)

        monkeypatch.setattr(UserRepository, "get_by_id", counted_get_by_id)

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": password, "role": "driver"},
                )
                d_token = (
                    await client.post("/api/v1/auth/login", json={"email": email, "password": password})
                ).json()["access_token"]

                calls = 0
                res = await client.get(
                    "/api/v1/drivers/access",
                    headers={"Authorization": f"Bearer {d_token}"},
                )
                assert res.status_code == 200
                assert calls == 1
        finally:
            await _cleanup([email])
