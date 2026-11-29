"""
RideFlow — Milestone 5 Phase 1 Tests: Passenger Profiles & Account Management

Covers:
1. Passenger profile CRUD (GET, PUT upsert create/replace, PATCH partial update)
2. Missing profile handling (GET -> 404, PATCH -> 404 without creating)
3. Input validation (full_name, E.164 phone_number, emergency contact, pickup notes,
   rejection of unexpected fields like role/is_active/user_id/hashed_password)
4. Duplicate phone-number conflict handling (409) & cascade delete on User deletion
5. Authorization & RBAC (401 unauthenticated, 200/201 Passenger, 403 Driver & Admin)
6. Self-deactivation (`POST /api/v1/users/me/deactivate`), confirmation checks,
   transactional refresh-token revocation, and isolation from other users' tokens
"""

import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.core.security import hash_token
from app.database.session import async_session_factory
from app.main import app
from app.modules.auth.models import RefreshToken
from app.modules.users.models import PassengerProfile, User
from scripts.create_admin import bootstrap_admin


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone(seed: int) -> str:
    # Generates deterministic-length E.164 phone number like +14155550001
    return f"+1415{seed % 10_000_000:07d}"


async def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "passenger passphrase 123",
    role: str = "passenger",
) -> dict:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert reg.status_code == 201
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    data = login.json()
    data["user_id"] = reg.json()["id"]
    return data


# ---------------------------------------------------------------------------
# Passenger Profile Lifecycle & Validation Tests
# ---------------------------------------------------------------------------
class TestPassengerProfileAPI:
    @pytest.mark.asyncio
    async def test_put_create_replace_get_and_patch_lifecycle(self):
        """Verify GET (404 -> 200), PUT (201 create -> 200 replace), and PATCH partial updates."""
        email = _email("p_prof")
        phone1 = _phone(uuid.uuid4().int)
        phone2 = _phone(uuid.uuid4().int + 1)
        em_phone = _phone(uuid.uuid4().int + 2)

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                auth = await _register_and_login(client, email=email)
                headers = {"Authorization": f"Bearer {auth['access_token']}"}

                # Existing /users/me remains intact
                me_res = await client.get("/api/v1/users/me", headers=headers)
                assert me_res.status_code == 200
                assert me_res.json()["email"] == email

                # GET before profile creation -> 404
                assert (
                    await client.get("/api/v1/users/me/passenger-profile", headers=headers)
                ).status_code == 404

                # PATCH before profile creation -> 404 (must NOT silently create)
                assert (
                    await client.patch(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "Should Not Create"},
                    )
                ).status_code == 404

                # PUT creates profile -> 201
                put_create = await client.put(
                    "/api/v1/users/me/passenger-profile",
                    headers=headers,
                    json={
                        "full_name": "  Alice Rider  ",
                        "phone_number": phone1,
                        "emergency_contact_name": "Bob Contact",
                        "emergency_contact_phone": em_phone,
                        "default_pickup_notes": "  Wait near main gate  ",
                    },
                )
                assert put_create.status_code == 201
                body = put_create.json()
                assert body["user_id"] == auth["user_id"]
                assert body["full_name"] == "Alice Rider"
                assert body["phone_number"] == phone1
                assert body["emergency_contact_name"] == "Bob Contact"
                assert body["emergency_contact_phone"] == em_phone
                assert body["default_pickup_notes"] == "Wait near main gate"

                # GET retrieves created profile -> 200
                get_res = await client.get("/api/v1/users/me/passenger-profile", headers=headers)
                assert get_res.status_code == 200
                assert get_res.json()["id"] == body["id"]

                # PATCH updates only selected fields and preserves others
                patch_res = await client.patch(
                    "/api/v1/users/me/passenger-profile",
                    headers=headers,
                    json={"phone_number": phone2, "default_pickup_notes": None},
                )
                assert patch_res.status_code == 200
                patched = patch_res.json()
                assert patched["full_name"] == "Alice Rider"
                assert patched["phone_number"] == phone2
                assert patched["emergency_contact_name"] == "Bob Contact"
                assert patched["default_pickup_notes"] is None

                # PUT replaces full profile (omitted optional fields reset to None) -> 200
                put_replace = await client.put(
                    "/api/v1/users/me/passenger-profile",
                    headers=headers,
                    json={"full_name": "Alice Replaced"},
                )
                assert put_replace.status_code == 200
                replaced = put_replace.json()
                assert replaced["full_name"] == "Alice Replaced"
                assert replaced["phone_number"] is None
                assert replaced["emergency_contact_name"] is None
                assert replaced["emergency_contact_phone"] is None
        finally:
            await _cleanup([email])

    @pytest.mark.asyncio
    async def test_profile_validation_and_extra_fields_rejected(self):
        """Reject invalid names, non-E.164 phones, long notes, null full_name, and extra fields."""
        email = _email("p_val")

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                auth = await _register_and_login(client, email=email)
                headers = {"Authorization": f"Bearer {auth['access_token']}"}

                # Extra forbidden fields rejected on PUT
                for extra_key, extra_val in [
                    ("role", "admin"),
                    ("is_active", False),
                    ("user_id", str(uuid.uuid4())),
                    ("id", str(uuid.uuid4())),
                    ("email", "spoof@rideflow.example.com"),
                    ("hashed_password", "fakehash"),
                ]:
                    res = await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "Valid Name", extra_key: extra_val},
                    )
                    assert res.status_code == 422

                # Invalid full_name (too short / blank / too long)
                for bad_name in ["", "A", "   ", "X" * 101]:
                    res = await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": bad_name},
                    )
                    assert res.status_code == 422

                # Invalid phone_number (must be E.164)
                for bad_phone in ["1234567890", "+01234567", "+123", "not-a-phone", ""]:
                    res = await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "Valid Name", "phone_number": bad_phone},
                    )
                    assert res.status_code == 422

                # Invalid emergency contact & pickup notes > 255 chars
                assert (
                    await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "Valid Name", "emergency_contact_name": "A"},
                    )
                ).status_code == 422
                assert (
                    await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "Valid Name", "emergency_contact_phone": "5551234"},
                    )
                ).status_code == 422
                assert (
                    await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "Valid Name", "default_pickup_notes": "N" * 256},
                    )
                ).status_code == 422

                # Create valid profile, then verify PATCH forbids null/empty full_name and extra fields
                assert (
                    await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "Valid Name"},
                    )
                ).status_code == 201

                assert (
                    await client.patch(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": None},
                    )
                ).status_code == 422
                assert (
                    await client.patch(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"full_name": "  "},
                    )
                ).status_code == 422
                assert (
                    await client.patch(
                        "/api/v1/users/me/passenger-profile",
                        headers=headers,
                        json={"role": "admin"},
                    )
                ).status_code == 422
        finally:
            await _cleanup([email])

    @pytest.mark.asyncio
    async def test_duplicate_phone_number_returns_409_and_user_isolation(self):
        """Duplicate phone numbers return 409 Conflict, and passengers only access their own profile."""
        email1 = _email("p_one")
        email2 = _email("p_two")
        shared_phone = _phone(uuid.uuid4().int + 77)

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                auth1 = await _register_and_login(client, email=email1)
                auth2 = await _register_and_login(client, email=email2)
                h1 = {"Authorization": f"Bearer {auth1['access_token']}"}
                h2 = {"Authorization": f"Bearer {auth2['access_token']}"}

                assert (
                    await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=h1,
                        json={"full_name": "Passenger One", "phone_number": shared_phone},
                    )
                ).status_code == 201

                # Passenger Two gets 404 on own profile (does NOT see Passenger One's profile)
                assert (
                    await client.get("/api/v1/users/me/passenger-profile", headers=h2)
                ).status_code == 404

                # Passenger Two claiming Passenger One's phone via PUT -> 409 Conflict
                dup_put = await client.put(
                    "/api/v1/users/me/passenger-profile",
                    headers=h2,
                    json={"full_name": "Passenger Two", "phone_number": shared_phone},
                )
                assert dup_put.status_code == 409

                # Passenger Two creates profile without phone, then PATCH with duplicate phone -> 409
                assert (
                    await client.put(
                        "/api/v1/users/me/passenger-profile",
                        headers=h2,
                        json={"full_name": "Passenger Two"},
                    )
                ).status_code == 201
                dup_patch = await client.patch(
                    "/api/v1/users/me/passenger-profile",
                    headers=h2,
                    json={"phone_number": shared_phone},
                )
                assert dup_patch.status_code == 409
        finally:
            await _cleanup([email1, email2])

    @pytest.mark.asyncio
    async def test_deleting_user_cascades_to_passenger_profile(self):
        """Deleting a User automatically deletes their PassengerProfile via ON DELETE CASCADE."""
        email = _email("p_cascade")

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                auth = await _register_and_login(client, email=email)
                res = await client.put(
                    "/api/v1/users/me/passenger-profile",
                    headers={"Authorization": f"Bearer {auth['access_token']}"},
                    json={"full_name": "Cascade Passenger"},
                )
                assert res.status_code == 201
                profile_id = uuid.UUID(res.json()["id"])

            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(delete(User).where(User.email == email))

            async with async_session_factory() as session:
                remaining = (
                    await session.execute(
                        select(PassengerProfile).where(PassengerProfile.id == profile_id)
                    )
                ).scalar_one_or_none()
                assert remaining is None
        finally:
            await _cleanup([email])


# ---------------------------------------------------------------------------
# Authorization Tests
# ---------------------------------------------------------------------------
class TestPassengerProfileAuthorization:
    @pytest.mark.asyncio
    async def test_unauthenticated_and_non_passenger_roles_rejected(self):
        """Unauthenticated -> 401; Driver and Admin -> 403 on passenger profile endpoints."""
        driver_email = _email("drv_denied")
        admin_email = _email("adm_denied")
        password = "role-check-passphrase"

        try:
            async with async_session_factory() as session:
                await bootstrap_admin(session, email=admin_email, password=password)

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Unauthenticated -> 401
                assert (await client.get("/api/v1/users/me/passenger-profile")).status_code == 401
                assert (
                    await client.put(
                        "/api/v1/users/me/passenger-profile",
                        json={"full_name": "No Auth"},
                    )
                ).status_code == 401
                assert (
                    await client.patch(
                        "/api/v1/users/me/passenger-profile",
                        json={"full_name": "No Auth"},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/v1/users/me/deactivate",
                        json={"confirm": True},
                    )
                ).status_code == 401

                drv_auth = await _register_and_login(
                    client, email=driver_email, password=password, role="driver"
                )
                adm_login = await client.post(
                    "/api/v1/auth/login",
                    json={"email": admin_email, "password": password},
                )
                assert adm_login.status_code == 200

                for role_token in [
                    drv_auth["access_token"],
                    adm_login.json()["access_token"],
                ]:
                    hdrs = {"Authorization": f"Bearer {role_token}"}
                    assert (
                        await client.get("/api/v1/users/me/passenger-profile", headers=hdrs)
                    ).status_code == 403
                    assert (
                        await client.put(
                            "/api/v1/users/me/passenger-profile",
                            headers=hdrs,
                            json={"full_name": "Wrong Role"},
                        )
                    ).status_code == 403
                    assert (
                        await client.patch(
                            "/api/v1/users/me/passenger-profile",
                            headers=hdrs,
                            json={"full_name": "Wrong Role"},
                        )
                    ).status_code == 403
        finally:
            await _cleanup([driver_email, admin_email])


# ---------------------------------------------------------------------------
# Self-Deactivation & Refresh Token Revocation Tests
# ---------------------------------------------------------------------------
class TestAccountSelfDeactivation:
    @pytest.mark.asyncio
    async def test_deactivation_validation_and_token_revocation_isolation(self):
        """
        Verify confirm=true requirement, deactivation persistence, revocation of ALL
        user refresh tokens, rejection of subsequent refresh/login/me calls, and
        non-interference with other users' active refresh tokens.
        """
        email_target = _email("deact_target")
        email_other = _email("deact_other")
        password = "deactivate-passphrase-123"

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Target user logs in twice to create two separate active refresh families
                t_login1 = await _register_and_login(client, email=email_target, password=password)
                t_login2 = (
                    await client.post(
                        "/api/v1/auth/login",
                        json={"email": email_target, "password": password},
                    )
                ).json()

                # Other user logs in
                other_auth = await _register_and_login(client, email=email_other, password=password)
                target_headers = {"Authorization": f"Bearer {t_login1['access_token']}"}

                # Missing confirmation / confirm=false / extra fields rejected (422)
                assert (
                    await client.post("/api/v1/users/me/deactivate", headers=target_headers, json={})
                ).status_code == 422
                assert (
                    await client.post(
                        "/api/v1/users/me/deactivate",
                        headers=target_headers,
                        json={"confirm": False},
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        "/api/v1/users/me/deactivate",
                        headers=target_headers,
                        json={"confirm": True, "user_id": other_auth["user_id"]},
                    )
                ).status_code == 422

                # Valid deactivation with confirm=true
                deact_res = await client.post(
                    "/api/v1/users/me/deactivate",
                    headers=target_headers,
                    json={"confirm": True},
                )
                assert deact_res.status_code == 200
                assert deact_res.json()["message"] == "Account deactivated successfully."

                # Existing access token immediately blocked (403)
                assert (
                    await client.get("/api/v1/users/me", headers=target_headers)
                ).status_code == 403

                # Login blocked (403)
                assert (
                    await client.post(
                        "/api/v1/auth/login",
                        json={"email": email_target, "password": password},
                    )
                ).status_code == 403

                # Both refresh tokens belonging to target user are revoked and cannot refresh
                assert (
                    await client.post(
                        "/api/v1/auth/refresh",
                        json={"refresh_token": t_login1["refresh_token"]},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/v1/auth/refresh",
                        json={"refresh_token": t_login2["refresh_token"]},
                    )
                ).status_code == 401

                # Verify DB state: both target tokens revoked, other user's token still active
                async with async_session_factory() as session:
                    t1_row = (
                        await session.execute(
                            select(RefreshToken).where(
                                RefreshToken.token_hash == hash_token(t_login1["refresh_token"])
                            )
                        )
                    ).scalar_one()
                    t2_row = (
                        await session.execute(
                            select(RefreshToken).where(
                                RefreshToken.token_hash == hash_token(t_login2["refresh_token"])
                            )
                        )
                    ).scalar_one()
                    other_row = (
                        await session.execute(
                            select(RefreshToken).where(
                                RefreshToken.token_hash == hash_token(other_auth["refresh_token"])
                            )
                        )
                    ).scalar_one()
                    assert t1_row.revoked_at is not None
                    assert t2_row.revoked_at is not None
                    assert other_row.revoked_at is None

                # Other user can still refresh normally
                other_refresh = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": other_auth["refresh_token"]},
                )
                assert other_refresh.status_code == 200
        finally:
            await _cleanup([email_target, email_other])
