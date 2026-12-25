"""
RideFlow — M14B.4 Tests:
User Identity Endpoint (`GET/PATCH /api/v1/users/me`)
"""

import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.core.security import hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.users.models import User, UserRole
from scripts.create_admin import bootstrap_admin


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails if e]
    if not normalized:
        return
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _login(client: AsyncClient, email: str, password: str) -> dict:
    res = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert res.status_code == 200
    return res.json()


@pytest.mark.asyncio
async def test_get_and_patch_user_identity_for_all_roles() -> None:
    p_email = _email("m14b4_pax")
    d_email = _email("m14b4_drv")
    a_email = _email("m14b4_adm")

    try:
        async with async_session_factory() as session:
            await bootstrap_admin(
                session,
                email=a_email,
                password="admin-pass-88",
            )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Unauthenticated rejected
            assert (await client.get("/api/v1/users/me")).status_code == 401
            assert (
                await client.patch("/api/v1/users/me", json={"full_name": "Anon User"})
            ).status_code == 401

            # Register passenger and driver
            assert (
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": p_email, "password": "pax-pass-88", "role": "passenger"},
                )
            ).status_code == 201
            assert (
                await client.post(
                    "/api/v1/auth/register",
                    json={"email": d_email, "password": "drv-pass-88", "role": "driver"},
                )
            ).status_code == 201

            p_tokens = await _login(client, p_email, "pax-pass-88")
            d_tokens = await _login(client, d_email, "drv-pass-88")
            a_tokens = await _login(client, a_email, "admin-pass-88")

            for label, tokens, expected_role in (
                ("Passenger", p_tokens, "passenger"),
                ("Driver", d_tokens, "driver"),
                ("Admin", a_tokens, "admin"),
            ):
                headers = {"Authorization": f"Bearer {tokens['access_token']}"}
                r_get = await client.get("/api/v1/users/me", headers=headers)
                assert r_get.status_code == 200
                assert r_get.headers["cache-control"] == "no-store"
                assert r_get.json()["role"] == expected_role
                assert r_get.json()["full_name"] is None
                assert "email_verified_at" in r_get.json()

                new_name = f"  {label} Test User  "
                r_patch = await client.patch(
                    "/api/v1/users/me",
                    headers=headers,
                    json={"full_name": new_name},
                )
                assert r_patch.status_code == 200
                assert r_patch.headers["cache-control"] == "no-store"
                assert r_patch.json()["full_name"] == f"{label} Test User"

                r_get_after = await client.get("/api/v1/users/me", headers=headers)
                assert r_get_after.status_code == 200
                assert r_get_after.json()["full_name"] == f"{label} Test User"

            # Verify clearing full_name with null works, and invalid lengths fail (422)
            a_headers = {"Authorization": f"Bearer {a_tokens['access_token']}"}
            assert (
                await client.patch(
                    "/api/v1/users/me",
                    headers=a_headers,
                    json={"full_name": None},
                )
            ).json()["full_name"] is None

            for bad_name in ("", " ", "A", "x" * 101):
                r_bad = await client.patch(
                    "/api/v1/users/me",
                    headers=a_headers,
                    json={"full_name": bad_name},
                )
                assert r_bad.status_code == 422

            # Cross-user isolation: Passenger updating own full_name never touches Admin or Driver
            p_headers = {"Authorization": f"Bearer {p_tokens['access_token']}"}
            await client.patch(
                "/api/v1/users/me",
                headers=p_headers,
                json={"full_name": "Updated Passenger Only"},
            )
            assert (
                await client.get("/api/v1/users/me", headers=a_headers)
            ).json()["full_name"] is None
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {d_tokens['access_token']}"},
                )
            ).json()["full_name"] == "Driver Test User"
    finally:
        await _cleanup_users([p_email, d_email, a_email])


@pytest.mark.asyncio
async def test_patch_user_rejects_protected_fields_and_respects_token_version_and_deactivation() -> None:
    email = _email("m14b4_sec")
    other_email = _email("m14b4_other")

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "valid-pass-8", "role": "passenger"},
            )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])

            r_other = await client.post(
                "/api/v1/auth/register",
                json={"email": other_email, "password": "valid-pass-8", "role": "passenger"},
            )
            assert r_other.status_code == 201
            other_id = r_other.json()["id"]

            tokens = await _login(client, email, "valid-pass-8")
            headers = {"Authorization": f"Bearer {tokens['access_token']}"}

            # Reject protected / arbitrary fields (extra="forbid")
            forbidden_payloads = [
                {"email": "hijack@rideflow.example.com"},
                {"role": "admin"},
                {"is_active": False},
                {"email_verified_at": "2026-12-24T00:00:00Z"},
                {"token_version": 99},
                {"hashed_password": hash_password("override-88")},
                {"id": other_id},
                {"user_id": other_id, "full_name": "Valid Name"},
            ]
            for payload in forbidden_payloads:
                r_rej = await client.patch(
                    "/api/v1/users/me",
                    headers=headers,
                    json=payload,
                )
                assert r_rej.status_code == 422, payload

            async with async_session_factory() as session:
                db_user = (
                    await session.execute(select(User).where(User.id == user_id))
                ).scalar_one()
                assert db_user.email == email
                assert db_user.role == UserRole.PASSENGER
                assert db_user.is_active is True
                assert db_user.email_verified_at is None

            # Change password invalidates old access token for PATCH /users/me
            assert (
                await client.post(
                    "/api/v1/auth/change-password",
                    headers=headers,
                    json={"current_password": "valid-pass-8", "new_password": "new-valid-88"},
                )
            ).status_code == 200
            assert (
                await client.patch(
                    "/api/v1/users/me",
                    headers=headers,
                    json={"full_name": "Stale Token"},
                )
            ).status_code == 401

            # Fresh login works, then deactivation blocks GET/PATCH /users/me
            fresh = await _login(client, email, "new-valid-88")
            fresh_headers = {"Authorization": f"Bearer {fresh['access_token']}"}
            assert (
                await client.post(
                    "/api/v1/users/me/deactivate",
                    headers=fresh_headers,
                    json={"confirm": True},
                )
            ).status_code == 200
            assert (
                await client.patch(
                    "/api/v1/users/me",
                    headers=fresh_headers,
                    json={"full_name": "Deactivated"},
                )
            ).status_code == 403
    finally:
        await _cleanup_users([email, other_email])
