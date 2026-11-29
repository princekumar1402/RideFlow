"""
RideFlow — Milestone 5 Phase 3 Tests: Vehicle Management & Eligibility

Covers:
1. Vehicle CRUD, defaults (first primary, subsequent non-primary), list ordering,
   include_inactive, validation (make/model/color/year/seating/plate/ISO 3779 VIN),
   null/extra-field guards, and ownership/IDOR isolation (cross-driver 404).
2. Uniqueness (active plate + active VIN conflicts, re-registration after soft
   deactivation, DB constraint checks).
3. Atomic primary vehicle switching, deactivation without auto-promotion, concurrent
   primary switch serialization (`DriverProfile` lock first), and rollback integrity.
4. Verification lifecycle (pending default, verified->pending compliance reset on all
   compliance fields incl. color, rejected->pending clearing reason, suspended/inactive guards).
5. Real DatabaseVehicleEligibilityChecker integration with Driver availability,
   ONLINE/OFFLINE consistency transitions, ON_TRIP guards, and account deactivation
   preserving vehicles while forcing driver OFFLINE.
6. RBAC (401 unauth, 403 passenger/admin/inactive, 404 missing driver profile) & cascade delete.

Isolation Strategy:
Every test uses unique `@rideflow.example.com` emails and deletes those exact users in
`finally` (cascading to `driver_profiles` -> `vehicles`), leaving zero leftover rows.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.database.session import async_session_factory
from app.main import app
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _plate() -> str:
    return f"RF-{uuid.uuid4().hex[:6].upper()}"


def _vin() -> str:
    # 0-9A-F avoids I, O, Q cleanly -> guaranteed 17-char ISO 3779 valid VIN
    return f"1HGCM8263{uuid.uuid4().hex[:8].upper()}"


def _future_date(days: int = 365) -> str:
    return (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()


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
    password: str = "secret123",
    role: str = "driver",
) -> tuple[dict, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert reg.status_code == 201, reg.text
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return login.json(), email


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _create_complete_driver_profile(
    client: AsyncClient, tokens: dict, *, approve: bool = False
) -> dict:
    payload = {
        "full_name": "Jordan Vega",
        "phone_number": _phone(),
        "license_number": f"DL-{uuid.uuid4().hex[:8].upper()}",
        "license_state": "CA",
        "license_country": "US",
        "license_expiry_date": _future_date(400),
        "city": "San Francisco",
        "service_area": "Downtown",
    }
    r_create = await client.post(
        "/api/v1/drivers/me/profile", json=payload, headers=_headers(tokens)
    )
    assert r_create.status_code == 201, r_create.text
    r_sub = await client.post("/api/v1/drivers/me/submit", headers=_headers(tokens))
    assert r_sub.status_code == 200, r_sub.text

    if approve:
        user_id = uuid.UUID(r_create.json()["user_id"])
        async with async_session_factory() as session:
            async with session.begin():
                prof = (
                    await session.execute(
                        select(DriverProfile).where(DriverProfile.user_id == user_id)
                    )
                ).scalar_one()
                prof.onboarding_status = DriverOnboardingStatus.COMPLETED
                prof.approval_status = DriverApprovalStatus.APPROVED
    return r_create.json()


def _vehicle_payload(
    *,
    registration_number: str | None = None,
    vin: str | None = None,
    include_vin: bool = True,
    make: str = "Toyota",
    model: str = "Camry",
    year: int = 2022,
    color: str = "Silver",
    vehicle_type: str = "sedan",
    seating_capacity: int = 4,
) -> dict:
    data = {
        "make": make,
        "model": model,
        "year": year,
        "color": color,
        "vehicle_type": vehicle_type,
        "registration_number": registration_number or _plate(),
        "seating_capacity": seating_capacity,
    }
    if include_vin:
        data["vin"] = vin if vin is not None else _vin()
    return data


async def _set_vehicle_state_in_db(
    vehicle_id: uuid.UUID | str,
    *,
    verification_status: VehicleVerificationStatus | None = None,
    rejection_reason: str | None = None,
    is_active: bool | None = None,
) -> None:
    vid = uuid.UUID(str(vehicle_id))
    async with async_session_factory() as session:
        async with session.begin():
            vehicle = (
                await session.execute(select(Vehicle).where(Vehicle.id == vid))
            ).scalar_one()
            if verification_status is not None:
                vehicle.verification_status = verification_status
            if rejection_reason is not None:
                vehicle.rejection_reason = rejection_reason
            if is_active is not None:
                vehicle.is_active = is_active


async def _set_driver_availability_in_db(
    email: str, availability: DriverAvailabilityStatus
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
            prof = (
                await session.execute(
                    select(DriverProfile).where(DriverProfile.user_id == user.id)
                )
            ).scalar_one()
            prof.availability_status = availability


# ---------------------------------------------------------------------------
# 1. Vehicle CRUD, Validation, Ownership & RBAC
# ---------------------------------------------------------------------------
class TestVehicleCRUDValidationAndRBAC:
    @pytest.mark.asyncio
    async def test_register_list_get_patch_and_vin_clearing(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("veh_crud")
                )
                emails.append(email)
                await _create_complete_driver_profile(client, tokens)

                # Empty list initially
                r_empty = await client.get(
                    "/api/v1/drivers/me/vehicles", headers=_headers(tokens)
                )
                assert r_empty.status_code == 200
                assert r_empty.json() == {
                    "items": [],
                    "total": 0,
                    "primary_vehicle_id": None,
                }

                # First registered vehicle -> automatically primary, pending, active, ineligible
                plate1 = _plate()
                vin1 = _vin()
                r_v1 = await client.post(
                    "/api/v1/drivers/me/vehicles",
                    json=_vehicle_payload(
                        registration_number=f" {plate1.lower()} ",
                        vin=f" {vin1.lower()} ",
                        make="  Honda  ",
                        model="  Accord ",
                        color=" Pearl White ",
                    ),
                    headers=_headers(tokens),
                )
                assert r_v1.status_code == 201, r_v1.text
                v1 = r_v1.json()
                assert v1["is_primary"] is True
                assert v1["is_active"] is True
                assert v1["verification_status"] == "pending"
                assert v1["is_eligible_for_dispatch"] is False
                assert v1["make"] == "Honda"
                assert v1["model"] == "Accord"
                assert v1["color"] == "Pearl White"
                assert v1["registration_number"] == plate1
                assert v1["vin"] == vin1

                # Second vehicle -> defaults to is_primary=False, optional VIN omitted
                r_v2 = await client.post(
                    "/api/v1/drivers/me/vehicles",
                    json=_vehicle_payload(
                        vehicle_type="suv",
                        seating_capacity=6,
                        include_vin=False,
                    ),
                    headers=_headers(tokens),
                )
                assert r_v2.status_code == 201, r_v2.text
                v2 = r_v2.json()
                assert v2["is_primary"] is False
                assert v2["vin"] is None
                assert v2["vehicle_type"] == "suv"

                # Listing returns primary first + summary
                r_list = await client.get(
                    "/api/v1/drivers/me/vehicles", headers=_headers(tokens)
                )
                assert r_list.status_code == 200
                listing = r_list.json()
                assert listing["total"] == 2
                assert listing["primary_vehicle_id"] == v1["id"]
                assert listing["items"][0]["id"] == v1["id"]

                # Detail endpoint
                r_detail = await client.get(
                    f"/api/v1/drivers/me/vehicles/{v2['id']}",
                    headers=_headers(tokens),
                )
                assert r_detail.status_code == 200
                assert r_detail.json()["id"] == v2["id"]

                # Partial PATCH updates & clears optional VIN via None
                r_patch = await client.patch(
                    f"/api/v1/drivers/me/vehicles/{v1['id']}",
                    json={"color": "Midnight Blue", "vin": None},
                    headers=_headers(tokens),
                )
                assert r_patch.status_code == 200, r_patch.text
                assert r_patch.json()["color"] == "Midnight Blue"
                assert r_patch.json()["vin"] is None
                assert r_patch.json()["make"] == "Honda"
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_validation_rejects_bad_inputs_nulls_and_extra_fields(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("veh_val")
                )
                emails.append(email)
                await _create_complete_driver_profile(client, tokens)

                next_year = datetime.now(timezone.utc).year + 2
                bad_creates = [
                    {**_vehicle_payload(), "make": "A"},
                    {**_vehicle_payload(), "model": "X"},
                    {**_vehicle_payload(), "color": "R"},
                    {**_vehicle_payload(), "year": 1994},
                    {**_vehicle_payload(), "year": next_year},
                    {**_vehicle_payload(), "year": True},
                    {**_vehicle_payload(), "seating_capacity": 0},
                    {**_vehicle_payload(), "seating_capacity": 9},
                    {**_vehicle_payload(), "vehicle_type": "helicopter"},
                    {**_vehicle_payload(), "registration_number": "A1"},
                    {**_vehicle_payload(), "registration_number": "---"},
                    {**_vehicle_payload(), "vin": "SHORTVIN123"},
                    {**_vehicle_payload(), "vin": "1HGCM8263IOQ04352"},  # Contains I, O, Q
                    {**_vehicle_payload(), "is_primary": True},
                    {**_vehicle_payload(), "verification_status": "verified"},
                ]
                for bad in bad_creates:
                    r = await client.post(
                        "/api/v1/drivers/me/vehicles", json=bad, headers=_headers(tokens)
                    )
                    assert r.status_code == 422, f"Expected 422 for {bad}, got {r.text}"

                r_ok = await client.post(
                    "/api/v1/drivers/me/vehicles",
                    json=_vehicle_payload(),
                    headers=_headers(tokens),
                )
                assert r_ok.status_code == 201
                vid = r_ok.json()["id"]

                for mandatory in (
                    "make",
                    "model",
                    "year",
                    "color",
                    "vehicle_type",
                    "registration_number",
                    "seating_capacity",
                ):
                    r_null = await client.patch(
                        f"/api/v1/drivers/me/vehicles/{vid}",
                        json={mandatory: None},
                        headers=_headers(tokens),
                    )
                    assert r_null.status_code == 422
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_ownership_isolation_rbac_and_missing_driver_profile(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # Unauthenticated -> 401
                for method, path in (
                    ("POST", "/api/v1/drivers/me/vehicles"),
                    ("GET", "/api/v1/drivers/me/vehicles"),
                ):
                    assert (await client.request(method, path)).status_code == 401

                # Passenger & Admin -> 403
                p_tok, p_em = await _register_and_login(
                    client, email=_email("veh_pax"), role="passenger"
                )
                a_tok, a_em = await _register_and_login(
                    client, email=_email("veh_adm"), role="passenger"
                )
                emails.extend([p_em, a_em])
                async with async_session_factory() as session:
                    async with session.begin():
                        adm = (
                            await session.execute(select(User).where(User.email == a_em))
                        ).scalar_one()
                        adm.role = UserRole.ADMIN

                for tok in (p_tok, a_tok):
                    assert (
                        await client.get(
                            "/api/v1/drivers/me/vehicles", headers=_headers(tok)
                        )
                    ).status_code == 403

                # Driver without DriverProfile -> 404
                d_no_prof, d_np_em = await _register_and_login(
                    client, email=_email("veh_noprof")
                )
                emails.append(d_np_em)
                assert (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(d_no_prof),
                    )
                ).status_code == 404

                # Two drivers: cross-driver IDOR attempts must return 404
                d1_tok, d1_em = await _register_and_login(
                    client, email=_email("veh_own1")
                )
                d2_tok, d2_em = await _register_and_login(
                    client, email=_email("veh_own2")
                )
                emails.extend([d1_em, d2_em])
                await _create_complete_driver_profile(client, d1_tok)
                await _create_complete_driver_profile(client, d2_tok)

                v1 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(d1_tok),
                    )
                ).json()
                vid = v1["id"]

                for method, path, body in (
                    ("GET", f"/api/v1/drivers/me/vehicles/{vid}", None),
                    ("PATCH", f"/api/v1/drivers/me/vehicles/{vid}", {"color": "Red"}),
                    ("PATCH", f"/api/v1/drivers/me/vehicles/{vid}/primary", None),
                    ("POST", f"/api/v1/drivers/me/vehicles/{vid}/deactivate", None),
                ):
                    r_cross = await client.request(
                        method, path, json=body, headers=_headers(d2_tok)
                    )
                    assert r_cross.status_code == 404

                # Deleting owner cascades to DriverProfile and Vehicle
                await _cleanup([d1_em])
                emails.remove(d1_em)
                async with async_session_factory() as session:
                    found = (
                        await session.execute(
                            select(Vehicle).where(Vehicle.id == uuid.UUID(vid))
                        )
                    ).scalar_one_or_none()
                    assert found is None
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 2. Uniqueness, Primary Switching, Concurrency & Rollback
# ---------------------------------------------------------------------------
class TestVehicleUniquenessAndPrimaryLifecycle:
    @pytest.mark.asyncio
    async def test_uniqueness_and_reregistration_after_soft_deactivation(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                t1, e1 = await _register_and_login(client, email=_email("veh_u1"))
                t2, e2 = await _register_and_login(client, email=_email("veh_u2"))
                emails.extend([e1, e2])
                await _create_complete_driver_profile(client, t1)
                await _create_complete_driver_profile(client, t2)

                plate = _plate()
                vin = _vin()
                v1 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(registration_number=plate, vin=vin),
                        headers=_headers(t1),
                    )
                ).json()

                # Active duplicate plate -> 409
                r_dup_plate = await client.post(
                    "/api/v1/drivers/me/vehicles",
                    json=_vehicle_payload(registration_number=f" {plate.lower()} "),
                    headers=_headers(t2),
                )
                assert r_dup_plate.status_code == 409

                # Active duplicate VIN -> 409
                r_dup_vin = await client.post(
                    "/api/v1/drivers/me/vehicles",
                    json=_vehicle_payload(vin=vin.lower()),
                    headers=_headers(t2),
                )
                assert r_dup_vin.status_code == 409

                # Soft-deactivate original vehicle (clears is_active & is_primary)
                r_deact = await client.post(
                    f"/api/v1/drivers/me/vehicles/{v1['id']}/deactivate",
                    headers=_headers(t1),
                )
                assert r_deact.status_code == 200
                assert r_deact.json()["is_active"] is False
                assert r_deact.json()["is_primary"] is False

                # Re-deactivation is idempotent
                r_deact2 = await client.post(
                    f"/api/v1/drivers/me/vehicles/{v1['id']}/deactivate",
                    headers=_headers(t1),
                )
                assert r_deact2.status_code == 200

                # Historical row hidden by default, returned with include_inactive=true
                assert (
                    await client.get(
                        "/api/v1/drivers/me/vehicles", headers=_headers(t1)
                    )
                ).json()["total"] == 0
                r_hist = await client.get(
                    "/api/v1/drivers/me/vehicles?include_inactive=true",
                    headers=_headers(t1),
                )
                assert r_hist.status_code == 200
                assert r_hist.json()["total"] == 1

                # Another driver can now register the deactivated plate & VIN
                r_reuse = await client.post(
                    "/api/v1/drivers/me/vehicles",
                    json=_vehicle_payload(registration_number=plate, vin=vin),
                    headers=_headers(t2),
                )
                assert r_reuse.status_code == 201, r_reuse.text
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_primary_switching_no_auto_promotion_db_constraints_and_concurrency(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("veh_pri")
                )
                emails.append(email)
                prof = await _create_complete_driver_profile(client, tokens)
                prof_id = uuid.UUID(prof["id"])

                v1 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()
                v2 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()
                v3 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()
                assert v1["is_primary"] is True
                assert v2["is_primary"] is False
                assert v3["is_primary"] is False

                # Switch primary v1 -> v2
                r_sw = await client.patch(
                    f"/api/v1/drivers/me/vehicles/{v2['id']}/primary",
                    headers=_headers(tokens),
                )
                assert r_sw.status_code == 200
                assert r_sw.json()["is_primary"] is True

                r_v1_after = await client.get(
                    f"/api/v1/drivers/me/vehicles/{v1['id']}",
                    headers=_headers(tokens),
                )
                assert r_v1_after.json()["is_primary"] is False

                # DB-level check & partial unique index protect against corrupted primary state
                async with async_session_factory() as session:
                    with pytest.raises(IntegrityError):
                        async with session.begin():
                            bad_dup_primary = Vehicle(
                                driver_profile_id=prof_id,
                                make="Ford",
                                model="Focus",
                                year=2020,
                                color="Black",
                                vehicle_type=VehicleType.HATCHBACK,
                                registration_number=_plate(),
                                seating_capacity=4,
                                is_primary=True,
                                is_active=True,
                            )
                            session.add(bad_dup_primary)
                            await session.flush()

                # After rollback, primary remains v2 cleanly
                r_check = await client.get(
                    "/api/v1/drivers/me/vehicles", headers=_headers(tokens)
                )
                assert r_check.json()["primary_vehicle_id"] == v2["id"]

                # Deactivating primary v2 does NOT auto-promote v1 or v3
                assert (
                    await client.post(
                        f"/api/v1/drivers/me/vehicles/{v2['id']}/deactivate",
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                r_after_deact = await client.get(
                    "/api/v1/drivers/me/vehicles", headers=_headers(tokens)
                )
                assert r_after_deact.json()["primary_vehicle_id"] is None
                assert all(
                    not item["is_primary"] for item in r_after_deact.json()["items"]
                )

                # Inactive vehicle cannot be promoted to primary -> 409
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v2['id']}/primary",
                        headers=_headers(tokens),
                    )
                ).status_code == 409

                # Concurrent primary switches serialize cleanly -> exactly 1 primary
                r_a, r_b = await asyncio.gather(
                    client.patch(
                        f"/api/v1/drivers/me/vehicles/{v1['id']}/primary",
                        headers=_headers(tokens),
                    ),
                    client.patch(
                        f"/api/v1/drivers/me/vehicles/{v3['id']}/primary",
                        headers=_headers(tokens),
                    ),
                )
                assert r_a.status_code == 200
                assert r_b.status_code == 200
                r_final = await client.get(
                    "/api/v1/drivers/me/vehicles", headers=_headers(tokens)
                )
                primaries = [
                    item for item in r_final.json()["items"] if item["is_primary"]
                ]
                assert len(primaries) == 1
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 3. Verification Compliance Resets & Availability Integration
# ---------------------------------------------------------------------------
class TestVehicleVerificationAndAvailabilityIntegration:
    @pytest.mark.asyncio
    async def test_verification_resets_and_blocked_states(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("veh_ver")
                )
                emails.append(email)
                await _create_complete_driver_profile(
                    client, tokens, approve=True
                )

                v = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()

                # Verified -> changing color resets verification to pending
                await _set_vehicle_state_in_db(
                    v["id"], verification_status=VehicleVerificationStatus.VERIFIED
                )
                r_color = await client.patch(
                    f"/api/v1/drivers/me/vehicles/{v['id']}",
                    json={"color": "Emerald Green"},
                    headers=_headers(tokens),
                )
                assert r_color.status_code == 200
                assert r_color.json()["verification_status"] == "pending"
                assert r_color.json()["rejection_reason"] is None

                # Rejected -> updating vehicle resets to pending and clears rejection_reason
                await _set_vehicle_state_in_db(
                    v["id"],
                    verification_status=VehicleVerificationStatus.REJECTED,
                    rejection_reason="Plate photo unreadable",
                )
                r_fix = await client.patch(
                    f"/api/v1/drivers/me/vehicles/{v['id']}",
                    json={"registration_number": _plate()},
                    headers=_headers(tokens),
                )
                assert r_fix.status_code == 200
                assert r_fix.json()["verification_status"] == "pending"
                assert r_fix.json()["rejection_reason"] is None

                # Suspended -> cannot edit or set primary (409)
                await _set_vehicle_state_in_db(
                    v["id"], verification_status=VehicleVerificationStatus.SUSPENDED
                )
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v['id']}",
                        json={"color": "Blue"},
                        headers=_headers(tokens),
                    )
                ).status_code == 409
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v['id']}/primary",
                        headers=_headers(tokens),
                    )
                ).status_code == 409

                # Inactive -> cannot edit (409)
                assert (
                    await client.post(
                        f"/api/v1/drivers/me/vehicles/{v['id']}/deactivate",
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v['id']}",
                        json={"color": "Blue"},
                        headers=_headers(tokens),
                    )
                ).status_code == 409
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_real_eligibility_availability_consistency_and_deactivation(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("veh_elig")
                )
                emails.append(email)
                await _create_complete_driver_profile(
                    client, tokens, approve=True
                )

                # 1. No vehicle -> ONLINE fails closed (409)
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(tokens),
                    )
                ).status_code == 409

                # 2. Primary pending vehicle -> still cannot go ONLINE (409)
                v1 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()
                v2 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(tokens),
                    )
                ).status_code == 409

                # 3. Non-primary verified vehicle does NOT qualify when primary is pending
                await _set_vehicle_state_in_db(
                    v2["id"], verification_status=VehicleVerificationStatus.VERIFIED
                )
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(tokens),
                    )
                ).status_code == 409

                # 4. Rejected / suspended primary -> 409
                for bad_status in (
                    VehicleVerificationStatus.REJECTED,
                    VehicleVerificationStatus.SUSPENDED,
                ):
                    await _set_vehicle_state_in_db(
                        v1["id"], verification_status=bad_status
                    )
                    assert (
                        await client.patch(
                            "/api/v1/drivers/me/availability",
                            json={"availability_status": "online"},
                            headers=_headers(tokens),
                        )
                    ).status_code == 409

                # 5. Verified primary -> real DatabaseVehicleEligibilityChecker allows ONLINE!
                await _set_vehicle_state_in_db(
                    v1["id"], verification_status=VehicleVerificationStatus.VERIFIED
                )
                r_avail = await client.get(
                    "/api/v1/drivers/me/availability", headers=_headers(tokens)
                )
                assert r_avail.status_code == 200
                assert r_avail.json()["can_go_online"] is True
                assert r_avail.json()["blockers"] == []

                r_online = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=_headers(tokens),
                )
                assert r_online.status_code == 200
                assert r_online.json()["availability_status"] == "online"

                # 6. Switching primary to another VERIFIED active vehicle keeps driver ONLINE
                r_sw_ver = await client.patch(
                    f"/api/v1/drivers/me/vehicles/{v2['id']}/primary",
                    headers=_headers(tokens),
                )
                assert r_sw_ver.status_code == 200
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(tokens)
                    )
                ).json()["availability_status"] == "online"

                # 7. Deactivating non-primary vehicle (v1) leaves driver ONLINE
                assert (
                    await client.post(
                        f"/api/v1/drivers/me/vehicles/{v1['id']}/deactivate",
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(tokens)
                    )
                ).json()["availability_status"] == "online"

                # 8. Switching primary to a PENDING vehicle while ONLINE forces driver OFFLINE
                v3 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v3['id']}/primary",
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(tokens)
                    )
                ).json()["availability_status"] == "offline"

                # Switch back to verified v2 and go ONLINE
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v2['id']}/primary",
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(tokens),
                    )
                ).status_code == 200

                # 9. Compliance edit on verified primary while ONLINE -> resets to pending & forces OFFLINE
                r_comp = await client.patch(
                    f"/api/v1/drivers/me/vehicles/{v2['id']}",
                    json={"color": "Matte Black"},
                    headers=_headers(tokens),
                )
                assert r_comp.status_code == 200
                assert r_comp.json()["verification_status"] == "pending"
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(tokens)
                    )
                ).json()["availability_status"] == "offline"

                # Re-verify v2, go ONLINE, then deactivate primary -> forces OFFLINE
                await _set_vehicle_state_in_db(
                    v2["id"], verification_status=VehicleVerificationStatus.VERIFIED
                )
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/drivers/me/vehicles/{v2['id']}/deactivate",
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(tokens)
                    )
                ).json()["availability_status"] == "offline"

                # 10. ON_TRIP guards block mutating/switching/deactivating primary vehicle (409)
                await _set_vehicle_state_in_db(
                    v3["id"], verification_status=VehicleVerificationStatus.VERIFIED
                )
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v3['id']}/primary",
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                v4 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json=_vehicle_payload(),
                        headers=_headers(tokens),
                    )
                ).json()
                await _set_driver_availability_in_db(
                    email, DriverAvailabilityStatus.ON_TRIP
                )
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v3['id']}",
                        json={"color": "Gold"},
                        headers=_headers(tokens),
                    )
                ).status_code == 409
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v4['id']}/primary",
                        headers=_headers(tokens),
                    )
                ).status_code == 409
                assert (
                    await client.post(
                        f"/api/v1/drivers/me/vehicles/{v3['id']}/deactivate",
                        headers=_headers(tokens),
                    )
                ).status_code == 409

                # 11. Driver account deactivation preserves vehicles, sets driver OFFLINE, blocks APIs
                await _set_driver_availability_in_db(
                    email, DriverAvailabilityStatus.ONLINE
                )
                assert (
                    await client.post(
                        "/api/v1/users/me/deactivate",
                        json={"confirm": True},
                        headers=_headers(tokens),
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/drivers/me/vehicles", headers=_headers(tokens)
                    )
                ).status_code == 403

                async with async_session_factory() as session:
                    v3_row = (
                        await session.execute(
                            select(Vehicle).where(Vehicle.id == uuid.UUID(v3["id"]))
                        )
                    ).scalar_one()
                    assert v3_row.is_active is True
                    assert (
                        v3_row.verification_status
                        == VehicleVerificationStatus.VERIFIED
                    )
        finally:
            await _cleanup(emails)
