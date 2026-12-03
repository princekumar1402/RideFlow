"""
RideFlow — Milestone 4 End-to-End Workflows & Security Audit Regression Tests

Covers:
1. Complete E2E Passenger HTTP workflow (register -> DB verify -> login -> /users/me ->
   RBAC denials -> refresh -> reuse family revocation -> logout -> post-logout checks)
2. Complete E2E Driver HTTP workflow (register -> login -> /users/me -> /drivers/access ->
   admin denial -> refresh -> logout)
3. Complete E2E Admin HTTP workflow (bootstrap -> login -> /admin/status -> passenger/driver
   denials -> immediate DB role change -> immediate deactivation block)
4. Security audit regression tests:
   - Production configuration validation blocks unsafe defaults & DEBUG=True
   - Login rejects >128-char DoS payloads cleanly (422)
   - Logging audit confirms zero passwords, password hashes, JWTs, or raw refresh tokens logged
"""

from datetime import timedelta
import logging
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.core.config import Settings
from app.core.security import create_access_token, hash_token, verify_password
from app.database.session import async_session_factory
from app.main import app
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
# End-to-End Workflows
# ---------------------------------------------------------------------------
class TestEndToEndAuthWorkflows:
    @pytest.mark.asyncio
    async def test_passenger_full_e2e_workflow(self):
        """End-to-end Passenger lifecycle across registration, RBAC, refresh, reuse, and logout."""
        email = _email("e2e_passenger")
        password = "passenger pass 🚕"

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Register Passenger
                reg = await client.post(
                    "/api/v1/auth/register",
                    json={"email": f"  {email.upper()} ", "password": password, "role": "passenger"},
                )
                assert reg.status_code == 201
                user_id = reg.json()["id"]

                # 2. Verify stored cleanly in DB (normalized email + Argon2id hash)
                async with async_session_factory() as session:
                    db_user = (
                        await session.execute(select(User).where(User.email == email))
                    ).scalar_one()
                    assert str(db_user.id) == user_id
                    assert db_user.role == UserRole.PASSENGER
                    assert db_user.hashed_password != password
                    assert verify_password(password, db_user.hashed_password) is True

                # 3 & 4. Login -> receive access and refresh tokens
                login_res = await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": password},
                )
                assert login_res.status_code == 200
                pair1 = login_res.json()
                at1, rt1 = pair1["access_token"], pair1["refresh_token"]

                # 5 & 6. Access /api/v1/users/me (Passenger-permitted)
                me_res = await client.get(
                    "/api/v1/users/me", headers={"Authorization": f"Bearer {at1}"}
                )
                assert me_res.status_code == 200
                assert me_res.json()["email"] == email

                # 7. Driver and Admin endpoints denied (403)
                assert (
                    await client.get(
                        "/api/v1/drivers/access", headers={"Authorization": f"Bearer {at1}"}
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        "/api/v1/admin/status", headers={"Authorization": f"Bearer {at1}"}
                    )
                ).status_code == 403

                # 8. Refresh tokens
                ref_res = await client.post(
                    "/api/v1/auth/refresh", json={"refresh_token": rt1}
                )
                assert ref_res.status_code == 200
                rt2 = ref_res.json()["refresh_token"]
                assert rt2 != rt1

                # 9. Reusing old RT1 fails (401) and revokes family (RT2 also fails)
                assert (
                    await client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
                ).status_code == 401
                assert (
                    await client.post("/api/v1/auth/refresh", json={"refresh_token": rt2})
                ).status_code == 401

                # 10 & 11. Fresh login -> Logout revokes refresh-token family
                pair3 = (
                    await client.post(
                        "/api/v1/auth/login", json={"email": email, "password": password}
                    )
                ).json()
                rt3 = pair3["refresh_token"]
                out_res = await client.post(
                    "/api/v1/auth/logout", json={"refresh_token": rt3}
                )
                assert out_res.status_code == 200
                assert (
                    await client.post("/api/v1/auth/refresh", json={"refresh_token": rt3})
                ).status_code == 401

                # 12. Expired access token fails with 401 on protected endpoint
                expired_at = create_access_token(
                    user_id=user_id, role="passenger", expires_delta=timedelta(seconds=-1)
                )
                assert (
                    await client.get(
                        "/api/v1/users/me", headers={"Authorization": f"Bearer {expired_at}"}
                    )
                ).status_code == 401
        finally:
            await _cleanup([email])

    @pytest.mark.asyncio
    async def test_driver_full_e2e_workflow(self):
        """End-to-end Driver lifecycle across login, /users/me, /drivers/access, refresh, and logout."""
        email = _email("e2e_driver")
        password = "driver passphrase 123"

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (
                    await client.post(
                        "/api/v1/auth/register",
                        json={"email": email, "password": password, "role": "driver"},
                    )
                ).status_code == 201

                pair1 = (
                    await client.post(
                        "/api/v1/auth/login", json={"email": email, "password": password}
                    )
                ).json()
                at1, rt1 = pair1["access_token"], pair1["refresh_token"]

                # /users/me and /drivers/access allowed; /admin/status denied
                assert (
                    await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {at1}"})
                ).status_code == 200
                drv = await client.get(
                    "/api/v1/drivers/access", headers={"Authorization": f"Bearer {at1}"}
                )
                assert drv.status_code == 200
                assert drv.json()["role"] == "driver"
                assert (
                    await client.get("/api/v1/admin/status", headers={"Authorization": f"Bearer {at1}"})
                ).status_code == 403

                # Refresh and logout lifecycle
                ref = await client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
                assert ref.status_code == 200
                rt2 = ref.json()["refresh_token"]

                assert (
                    await client.post("/api/v1/auth/logout", json={"refresh_token": rt2})
                ).status_code == 200
                assert (
                    await client.post("/api/v1/auth/refresh", json={"refresh_token": rt2})
                ).status_code == 401
        finally:
            await _cleanup([email])

    @pytest.mark.asyncio
    async def test_admin_full_e2e_workflow(self):
        """End-to-end Admin workflow: bootstrap, access, isolation from non-admins, role/status updates."""
        admin_email = _email("e2e_admin")
        passenger_email = _email("e2e_p_for_admin")
        driver_email = _email("e2e_d_for_admin")
        password = "admin e2e passphrase"

        try:
            async with async_session_factory() as session:
                res = await bootstrap_admin(session, email=admin_email, password=password)
                assert res.action == "created"

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": passenger_email, "password": password, "role": "passenger"},
                )
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": driver_email, "password": password, "role": "driver"},
                )

                admin_at = (
                    await client.post(
                        "/api/v1/auth/login", json={"email": admin_email, "password": password}
                    )
                ).json()["access_token"]
                p_at = (
                    await client.post(
                        "/api/v1/auth/login", json={"email": passenger_email, "password": password}
                    )
                ).json()["access_token"]
                d_at = (
                    await client.post(
                        "/api/v1/auth/login", json={"email": driver_email, "password": password}
                    )
                ).json()["access_token"]

                # Admin accesses /admin/status; Passenger and Driver denied
                adm_res = await client.get(
                    "/api/v1/admin/status", headers={"Authorization": f"Bearer {admin_at}"}
                )
                assert adm_res.status_code == 200
                assert adm_res.json()["role"] == "admin"
                assert (
                    await client.get(
                        "/api/v1/admin/status", headers={"Authorization": f"Bearer {p_at}"}
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        "/api/v1/admin/status", headers={"Authorization": f"Bearer {d_at}"}
                    )
                ).status_code == 403

                # Demote Admin -> Passenger in DB; existing admin_at immediately loses /admin/status
                async with async_session_factory() as session:
                    async with session.begin():
                        db_admin = (
                            await session.execute(select(User).where(User.email == admin_email))
                        ).scalar_one()
                        db_admin.role = UserRole.PASSENGER

                assert (
                    await client.get(
                        "/api/v1/admin/status", headers={"Authorization": f"Bearer {admin_at}"}
                    )
                ).status_code == 403

                # Deactivate account; existing admin_at immediately fails with 403 on /users/me
                async with async_session_factory() as session:
                    async with session.begin():
                        db_admin = (
                            await session.execute(select(User).where(User.email == admin_email))
                        ).scalar_one()
                        db_admin.is_active = False

                assert (
                    await client.get(
                        "/api/v1/users/me", headers={"Authorization": f"Bearer {admin_at}"}
                    )
                ).status_code == 403
        finally:
            await _cleanup([admin_email, passenger_email, driver_email])


# ---------------------------------------------------------------------------
# Security Audit Regression Tests
# ---------------------------------------------------------------------------
class TestSecurityAuditRegressions:
    def test_production_settings_reject_unsafe_defaults(self):
        """Production and staging environments must reject placeholder secrets, short keys, and DEBUG=True."""
        valid_secret = "x" * 40
        valid_db = "postgresql+asyncpg://prod_user:strong_real_pw@db:5432/rideflow"

        # Valid production config passes
        prod = Settings(
            APP_ENV="production",
            DEBUG=False,
            SECRET_KEY=valid_secret,
            DATABASE_URL=valid_db,
            PAYMENT_PROVIDER="razorpay",
            RAZORPAY_KEY_ID="rzp_live_test_key",
            RAZORPAY_KEY_SECRET="rzp_live_test_secret",
            RAZORPAY_WEBHOOK_SECRET="rzp_live_webhook_secret",
        )
        assert prod.APP_ENV == "production"

        # Placeholder SECRET_KEY rejected
        with pytest.raises(ValueError, match="Unsafe SECRET_KEY"):
            Settings(
                APP_ENV="production",
                DEBUG=False,
                SECRET_KEY="change-me-before-production",
                DATABASE_URL=valid_db,
            )

        # Short SECRET_KEY (<32 chars) rejected
        with pytest.raises(ValueError, match="Unsafe SECRET_KEY"):
            Settings(
                APP_ENV="staging",
                DEBUG=False,
                SECRET_KEY="too-short-secret",
                DATABASE_URL=valid_db,
            )

        # Placeholder DB password rejected
        with pytest.raises(ValueError, match="Placeholder database password"):
            Settings(
                APP_ENV="production",
                DEBUG=False,
                SECRET_KEY=valid_secret,
                DATABASE_URL="postgresql+asyncpg://rideflow_user:change-me-strong-password@db:5432/rideflow",
            )

        # DEBUG=True in production rejected
        with pytest.raises(ValueError, match="DEBUG must be False"):
            Settings(
                APP_ENV="production",
                DEBUG=True,
                SECRET_KEY=valid_secret,
                DATABASE_URL=valid_db,
            )

    @pytest.mark.asyncio
    async def test_login_rejects_oversized_password_payload(self):
        """Login rejects >128-character passwords with 422 before hitting Argon2id hashing."""
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            res = await client.post(
                "/api/v1/auth/login",
                json={"email": "dos_guard@rideflow.example.com", "password": "A" * 129},
            )
            assert res.status_code == 422

    @pytest.mark.asyncio
    async def test_logs_never_expose_passwords_hashes_or_tokens(self, caplog):
        """Verify no plaintext password, Argon2id hash, JWT, or raw refresh token appears in logs."""
        email = _email("log_audit")
        secret_pw = "unique-audit-secret-pw-98765"

        try:
            with caplog.at_level(logging.DEBUG):
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    await client.post(
                        "/api/v1/auth/register",
                        json={"email": email, "password": secret_pw},
                    )
                    pair1 = (
                        await client.post(
                            "/api/v1/auth/login", json={"email": email, "password": secret_pw}
                        )
                    ).json()
                    pair2 = (
                        await client.post(
                            "/api/v1/auth/refresh",
                            json={"refresh_token": pair1["refresh_token"]},
                        )
                    ).json()
                    await client.post(
                        "/api/v1/auth/logout",
                        json={"refresh_token": pair2["refresh_token"]},
                    )

            combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
            assert secret_pw not in combined_logs
            assert "$argon2id$" not in combined_logs
            assert pair1["access_token"] not in combined_logs
            assert pair1["refresh_token"] not in combined_logs
            assert pair2["access_token"] not in combined_logs
            assert pair2["refresh_token"] not in combined_logs
            assert hash_token(pair1["refresh_token"]) not in combined_logs
        finally:
            await _cleanup([email])
