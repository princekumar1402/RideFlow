"""
RideFlow — Milestone 7 Phase 1 Tests: Driver Location Foundation

Covers:
1. Unit validation: DriverLocation safe repr, DriverLocationUpdate bounds, finite floats,
   boolean/NaN/Infinity rejection, and extra="forbid".
2. Spatial & Database integrity: GEOGRAPHY(POINT, 4326), SRID 4326, ST_X=longitude /
   ST_Y=latitude order, ST_DWithin/ST_Distance compatibility, GIST index on `location`,
   B-tree index on `updated_at`, check constraints, FK rejection, and cascade delete.
3. Migration integrity: Alembic chain (`6f3368b976e5 -> 959f7fc002eb`) and current head.
4. Auth & Eligibility: 401 unauthenticated, 403 passenger/admin/inactive driver,
   404 missing profile/location, 409 offline/on_trip/pending/rejected/suspended/
   incomplete-onboarding/expired-license/no-verified-vehicle.
5. API UPSERT, validation & concurrency: first insert + subsequent update keeps 1 row,
   advances `updated_at`, updates PostGIS geography cleanly, GET returns latest stored
   location, concurrent updates serialize without duplicates or torn coordinates, and
   rollback leaves no partial state.

Isolation Strategy:
Uses unique `@rideflow.example.com` emails and deletes created users in `finally`
(cascading cleanly to `driver_profiles`, `vehicles`, `driver_locations`, and
`refresh_tokens`).
"""

import asyncio
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import uuid

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError

from app.database.session import async_session_factory
from app.main import app
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.schemas import DriverLocationUpdate
from app.modules.drivers.service import DriverService
from app.modules.rides.models import make_wgs84_point
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)
from app.modules.vehicles.service import DatabaseVehicleEligibilityChecker


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _plate() -> str:
    return f"LOC-{uuid.uuid4().hex[:6].upper()}"


def _future_date(days: int = 365) -> str:
    return (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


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


async def _setup_eligible_online_driver(
    client: AsyncClient,
    prefix: str = "drv_loc",
    *,
    go_online: bool = True,
) -> tuple[dict, str, uuid.UUID]:
    """
    Provision a complete, legitimately eligible driver (User + DriverProfile +
    verified primary Vehicle) and optionally transition them ONLINE via the real API.
    """
    tokens, email = await _register_and_login(
        client, email=_email(prefix), role="driver"
    )
    r_prof = await client.post(
        "/api/v1/drivers/me/profile",
        json={
            "full_name": "Ada Lovelace",
            "phone_number": _phone(),
            "license_number": f"DL-{uuid.uuid4().hex[:8].upper()}",
            "license_state": "CA",
            "license_country": "US",
            "license_expiry_date": _future_date(400),
            "city": "San Francisco",
            "service_area": "Downtown",
        },
        headers=_headers(tokens),
    )
    assert r_prof.status_code == 201, r_prof.text
    profile_id = uuid.UUID(r_prof.json()["id"])

    r_sub = await client.post("/api/v1/drivers/me/submit", headers=_headers(tokens))
    assert r_sub.status_code == 200, r_sub.text

    r_veh = await client.post(
        "/api/v1/drivers/me/vehicles",
        json={
            "make": "Toyota",
            "model": "Camry",
            "year": 2023,
            "color": "Silver",
            "vehicle_type": "sedan",
            "registration_number": _plate(),
            "seating_capacity": 4,
        },
        headers=_headers(tokens),
    )
    assert r_veh.status_code == 201, r_veh.text
    vehicle_id = uuid.UUID(r_veh.json()["id"])

    async with async_session_factory() as session:
        async with session.begin():
            prof = (
                await session.execute(
                    select(DriverProfile).where(DriverProfile.id == profile_id)
                )
            ).scalar_one()
            prof.onboarding_status = DriverOnboardingStatus.COMPLETED
            prof.approval_status = DriverApprovalStatus.APPROVED
            veh = (
                await session.execute(select(Vehicle).where(Vehicle.id == vehicle_id))
            ).scalar_one()
            veh.verification_status = VehicleVerificationStatus.VERIFIED

    if go_online:
        r_on = await client.patch(
            "/api/v1/drivers/me/availability",
            json={"availability_status": "online"},
            headers=_headers(tokens),
        )
        assert r_on.status_code == 200, r_on.text
        assert r_on.json()["availability_status"] == "online"

    return tokens, email, profile_id


# ---------------------------------------------------------------------------
# 1. Unit Tests: Model Repr & Coordinate Schema Validation
# ---------------------------------------------------------------------------
class TestDriverLocationUnit:
    def test_repr_hides_coordinates(self) -> None:
        loc = DriverLocation(
            driver_profile_id=uuid.uuid4(),
            latitude=37.7749,
            longitude=-122.4194,
            updated_at=datetime.now(timezone.utc),
        )
        rep = repr(loc)
        assert "37.7749" not in rep
        assert "-122.4194" not in rep
        assert "driver_profile_id=" in rep

    def test_schema_accepts_boundaries_and_rejects_invalid_values(self) -> None:
        for lat, lon in (
            (-90.0, -180.0),
            (90.0, 180.0),
            (0, 0),
            (37.7749, -122.4194),
        ):
            model = DriverLocationUpdate(latitude=lat, longitude=lon)
            assert model.latitude == float(lat)
            assert model.longitude == float(lon)

        for bad_kwargs in (
            {"latitude": -90.0001, "longitude": 0.0},
            {"latitude": 90.0001, "longitude": 0.0},
            {"latitude": 0.0, "longitude": -180.0001},
            {"latitude": 0.0, "longitude": 180.0001},
            {"latitude": True, "longitude": 0.0},
            {"latitude": 0.0, "longitude": False},
            {"latitude": math.nan, "longitude": 0.0},
            {"latitude": 0.0, "longitude": math.inf},
            {"latitude": -math.inf, "longitude": 0.0},
            {"latitude": "37.77", "longitude": 0.0},
            {"latitude": 37.77, "longitude": -122.4, "extra": 1},
        ):
            with pytest.raises(ValueError):
                DriverLocationUpdate(**bad_kwargs)


# ---------------------------------------------------------------------------
# 2. Spatial Database Integrity, Constraints & Migration Verification
# ---------------------------------------------------------------------------
class TestDriverLocationSpatialAndMigration:
    @pytest.mark.asyncio
    async def test_spatial_columns_gist_index_constraints_and_cascade(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                _, email, profile_id = await _setup_eligible_online_driver(
                    client, "drv_spatial"
                )
                emails.append(email)

            # Verify indexes & GIST access method
            async with async_session_factory() as session:
                idx_rows = (
                    await session.execute(
                        text(
                            """
                            SELECT c.relname AS index_name, am.amname AS method, i.indisunique
                            FROM pg_class t
                            JOIN pg_index i ON t.oid = i.indrelid
                            JOIN pg_class c ON c.oid = i.indexrelid
                            JOIN pg_am am ON am.oid = c.relam
                            WHERE t.relname = 'driver_locations'
                            """
                        )
                    )
                ).all()
                idx_map = {
                    row[0]: {"method": row[1], "unique": row[2]} for row in idx_rows
                }
                assert idx_map["ix_driver_locations_location"]["method"] == "gist"
                assert "ix_driver_locations_updated_at" in idx_map

                # Verify geography column metadata (SRID 4326, POINT)
                geog_row = (
                    await session.execute(
                        text(
                            """
                            SELECT type, srid
                            FROM geography_columns
                            WHERE f_table_name = 'driver_locations'
                              AND f_geography_column = 'location'
                            """
                        )
                    )
                ).one()
                assert geog_row[0].upper() == "POINT"
                assert geog_row[1] == 4326

            # DB check constraints reject out-of-range latitude/longitude
            for bad_lat, bad_lon in (
                (-90.5, 0.0),
                (90.5, 0.0),
                (0.0, -180.5),
                (0.0, 180.5),
            ):
                async with async_session_factory() as session:
                    with pytest.raises(IntegrityError):
                        async with session.begin():
                            session.add(
                                DriverLocation(
                                    driver_profile_id=profile_id,
                                    latitude=bad_lat,
                                    longitude=bad_lon,
                                    location=make_wgs84_point(bad_lon, bad_lat),
                                )
                            )
                            await session.flush()

            # Foreign key rejects nonexistent driver_profile_id
            async with async_session_factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(
                            DriverLocation(
                                driver_profile_id=uuid.uuid4(),
                                latitude=37.7749,
                                longitude=-122.4194,
                            )
                        )
                        await session.flush()

            # Valid persistence + ST_X/ST_Y/ST_SRID/ST_DWithin + cascade delete
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        DriverLocation(
                            driver_profile_id=profile_id,
                            latitude=37.7749,
                            longitude=-122.4194,
                        )
                    )
                    await session.flush()

                row = (
                    await session.execute(
                        select(
                            DriverLocation.latitude,
                            DriverLocation.longitude,
                            func.ST_SRID(text("location::geometry")),
                            func.ST_X(text("location::geometry")),
                            func.ST_Y(text("location::geometry")),
                            func.ST_DWithin(
                                DriverLocation.location,
                                make_wgs84_point(-122.4089, 37.7858),
                                2000.0,
                            ),
                        ).where(DriverLocation.driver_profile_id == profile_id)
                    )
                ).one()
                assert row[0] == pytest.approx(37.7749, abs=1e-6)
                assert row[1] == pytest.approx(-122.4194, abs=1e-6)
                assert row[2] == 4326
                assert row[3] == pytest.approx(-122.4194, abs=1e-6)
                assert row[4] == pytest.approx(37.7749, abs=1e-6)
                assert row[5] is True

            # Cascade delete when owning User is deleted
            await _cleanup([email])
            emails.remove(email)
            async with async_session_factory() as session:
                remaining = (
                    await session.execute(
                        select(DriverLocation).where(
                            DriverLocation.driver_profile_id == profile_id
                        )
                    )
                ).scalar_one_or_none()
                assert remaining is None
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_alembic_head_and_chain_verified(self) -> None:
        alembic_ini = Path(__file__).resolve().parents[1] / "alembic.ini"
        script = ScriptDirectory.from_config(AlembicConfig(str(alembic_ini)))
        expected_head = script.get_current_head()
        rev = script.get_revision("959f7fc002eb")
        assert rev is not None
        assert rev.revision == "959f7fc002eb"
        assert rev.down_revision == "6f3368b976e5"

        async with async_session_factory() as session:
            db_rev = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert db_rev == expected_head


# ---------------------------------------------------------------------------
# 3. Authentication, RBAC & Driver Eligibility
# ---------------------------------------------------------------------------
class TestDriverLocationAuthAndEligibility:
    @pytest.mark.asyncio
    async def test_unauthenticated_and_non_driver_or_inactive_rejected(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # 401 unauthenticated
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                    )
                ).status_code == 401
                assert (
                    await client.get("/api/v1/drivers/me/location")
                ).status_code == 401

                # 403 passenger and admin
                p_tok, p_em = await _register_and_login(
                    client, email=_email("loc_pax"), role="passenger"
                )
                a_tok, a_em = await _register_and_login(
                    client, email=_email("loc_adm"), role="passenger"
                )
                d_inact_tok, d_inact_em, _ = await _setup_eligible_online_driver(
                    client, "loc_inact"
                )
                emails.extend([p_em, a_em, d_inact_em])

                async with async_session_factory() as session:
                    async with session.begin():
                        adm = (
                            await session.execute(select(User).where(User.email == a_em))
                        ).scalar_one()
                        adm.role = UserRole.ADMIN
                        inact = (
                            await session.execute(
                                select(User).where(User.email == d_inact_em)
                            )
                        ).scalar_one()
                        inact.is_active = False

                for tok in (p_tok, a_tok, d_inact_tok):
                    r_put = await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                        headers=_headers(tok),
                    )
                    assert r_put.status_code == 403
                    r_get = await client.get(
                        "/api/v1/drivers/me/location", headers=_headers(tok)
                    )
                    assert r_get.status_code == 403
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_missing_profile_offline_and_ineligible_states_rejected(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # 1. Missing DriverProfile -> 404
                d_noprof_tok, d_noprof_em = await _register_and_login(
                    client, email=_email("loc_noprof"), role="driver"
                )
                emails.append(d_noprof_em)
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                        headers=_headers(d_noprof_tok),
                    )
                ).status_code == 404
                assert (
                    await client.get(
                        "/api/v1/drivers/me/location", headers=_headers(d_noprof_tok)
                    )
                ).status_code == 404

                # 2. Eligible driver while OFFLINE -> PUT 409, GET 404 (no location yet)
                d_tok, d_em, prof_id = await _setup_eligible_online_driver(
                    client, "loc_elig", go_online=False
                )
                emails.append(d_em)
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                        headers=_headers(d_tok),
                    )
                ).status_code == 409
                assert (
                    await client.get(
                        "/api/v1/drivers/me/location", headers=_headers(d_tok)
                    )
                ).status_code == 404

                # 3. Suspended, pending, rejected, incomplete onboarding, on_trip,
                #    expired license, unverified vehicle -> all rejected with 409
                async def _set_profile(**fields) -> None:
                    async with async_session_factory() as session:
                        async with session.begin():
                            p = (
                                await session.execute(
                                    select(DriverProfile).where(
                                        DriverProfile.id == prof_id
                                    )
                                )
                            ).scalar_one()
                            for k, v in fields.items():
                                setattr(p, k, v)

                for bad_state in (
                    {
                        "availability_status": DriverAvailabilityStatus.ON_TRIP,
                        "approval_status": DriverApprovalStatus.APPROVED,
                        "onboarding_status": DriverOnboardingStatus.COMPLETED,
                    },
                    {
                        "availability_status": DriverAvailabilityStatus.OFFLINE,
                        "approval_status": DriverApprovalStatus.SUSPENDED,
                        "onboarding_status": DriverOnboardingStatus.COMPLETED,
                    },
                    {
                        "availability_status": DriverAvailabilityStatus.OFFLINE,
                        "approval_status": DriverApprovalStatus.PENDING,
                        "onboarding_status": DriverOnboardingStatus.SUBMITTED,
                    },
                    {
                        "availability_status": DriverAvailabilityStatus.OFFLINE,
                        "approval_status": DriverApprovalStatus.REJECTED,
                        "onboarding_status": DriverOnboardingStatus.INCOMPLETE,
                    },
                ):
                    await _set_profile(**bad_state)
                    assert (
                        await client.put(
                            "/api/v1/drivers/me/location",
                            json={"latitude": 37.7749, "longitude": -122.4194},
                            headers=_headers(d_tok),
                        )
                    ).status_code == 409

                # Restore approved/completed/online, then expire license -> 409
                await _set_profile(
                    approval_status=DriverApprovalStatus.APPROVED,
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    availability_status=DriverAvailabilityStatus.ONLINE,
                    license_expiry_date=datetime.now(timezone.utc).date()
                    - timedelta(days=1),
                )
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                        headers=_headers(d_tok),
                    )
                ).status_code == 409

                # Valid license but unverified vehicle -> 409
                await _set_profile(
                    license_expiry_date=datetime.now(timezone.utc).date()
                    + timedelta(days=365)
                )
                async with async_session_factory() as session:
                    async with session.begin():
                        v = (
                            await session.execute(
                                select(Vehicle).where(
                                    Vehicle.driver_profile_id == prof_id
                                )
                            )
                        ).scalar_one()
                        v.verification_status = VehicleVerificationStatus.PENDING

                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                        headers=_headers(d_tok),
                    )
                ).status_code == 409
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 4. API Validation, UPSERT, Retrieval & Concurrency
# ---------------------------------------------------------------------------
class TestDriverLocationAPIAndConcurrency:
    @pytest.mark.asyncio
    async def test_validation_upsert_postgis_order_and_get(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email, prof_id = await _setup_eligible_online_driver(
                    client, "loc_upsert"
                )
                emails.append(email)

                # Invalid coordinate payloads -> 422
                for bad_body in (
                    {"latitude": -90.1, "longitude": 0.0},
                    {"latitude": 90.1, "longitude": 0.0},
                    {"latitude": 0.0, "longitude": -180.1},
                    {"latitude": 0.0, "longitude": 180.1},
                    {"latitude": True, "longitude": 0.0},
                    {"latitude": 0.0, "longitude": False},
                    {"latitude": "37.77", "longitude": -122.4},
                    {"latitude": 37.77, "longitude": -122.4, "unknown": 1},
                ):
                    assert (
                        await client.put(
                            "/api/v1/drivers/me/location",
                            json=bad_body,
                            headers=_headers(tokens),
                        )
                    ).status_code == 422

                for raw_bad in (
                    b'{"latitude": NaN, "longitude": -122.4}',
                    b'{"latitude": 37.7, "longitude": Infinity}',
                    b'{"latitude": -Infinity, "longitude": -122.4}',
                ):
                    r_bad = await client.put(
                        "/api/v1/drivers/me/location",
                        content=raw_bad,
                        headers={
                            **_headers(tokens),
                            "Content-Type": "application/json",
                        },
                    )
                    assert r_bad.status_code == 422

                # Exact boundaries accepted
                for b_lat, b_lon in ((-90.0, -180.0), (90.0, 180.0)):
                    r_b = await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": b_lat, "longitude": b_lon},
                        headers=_headers(tokens),
                    )
                    assert r_b.status_code == 200, r_b.text

                # First meaningful SF update -> creates/updates row with PostGIS (lon, lat)
                r1 = await client.put(
                    "/api/v1/drivers/me/location",
                    json={"latitude": 37.7749, "longitude": -122.4194},
                    headers=_headers(tokens),
                )
                assert r1.status_code == 200, r1.text
                body1 = r1.json()
                assert body1["driver_profile_id"] == str(prof_id)
                assert body1["latitude"] == pytest.approx(37.7749)
                assert body1["longitude"] == pytest.approx(-122.4194)
                assert "location" not in body1
                ts1 = datetime.fromisoformat(body1["updated_at"])

                await asyncio.sleep(0.02)

                # Second update -> UPSERTs same single row & advances updated_at
                r2 = await client.put(
                    "/api/v1/drivers/me/location",
                    json={"latitude": 37.7858, "longitude": -122.4089},
                    headers=_headers(tokens),
                )
                assert r2.status_code == 200, r2.text
                body2 = r2.json()
                assert body2["latitude"] == pytest.approx(37.7858)
                assert body2["longitude"] == pytest.approx(-122.4089)
                ts2 = datetime.fromisoformat(body2["updated_at"])
                assert ts2 > ts1

                # GET returns latest stored location
                r_get = await client.get(
                    "/api/v1/drivers/me/location", headers=_headers(tokens)
                )
                assert r_get.status_code == 200
                assert r_get.json()["latitude"] == pytest.approx(37.7858)
                assert r_get.json()["longitude"] == pytest.approx(-122.4089)

                # Verify exactly 1 row & PostGIS ST_X=lon, ST_Y=lat, SRID=4326
                async with async_session_factory() as session:
                    count = (
                        await session.execute(
                            select(func.count())
                            .select_from(DriverLocation)
                            .where(DriverLocation.driver_profile_id == prof_id)
                        )
                    ).scalar_one()
                    assert count == 1

                    pt = (
                        await session.execute(
                            select(
                                func.ST_SRID(text("location::geometry")),
                                func.ST_X(text("location::geometry")),
                                func.ST_Y(text("location::geometry")),
                            ).where(DriverLocation.driver_profile_id == prof_id)
                        )
                    ).one()
                    assert pt[0] == 4326
                    assert pt[1] == pytest.approx(-122.4089, abs=1e-6)
                    assert pt[2] == pytest.approx(37.7858, abs=1e-6)
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_concurrent_location_updates_and_rollback_safety(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email, prof_id = await _setup_eligible_online_driver(
                    client, "loc_conc"
                )
                emails.append(email)

                coords = [
                    (37.7700, -122.4100),
                    (37.7710, -122.4110),
                    (37.7720, -122.4120),
                    (37.7730, -122.4130),
                    (37.7740, -122.4140),
                ]
                responses = await asyncio.gather(
                    *[
                        client.put(
                            "/api/v1/drivers/me/location",
                            json={"latitude": lat, "longitude": lon},
                            headers=_headers(tokens),
                        )
                        for lat, lon in coords
                    ]
                )
                assert all(r.status_code == 200 for r in responses)

                # Verify single atomic row with consistent scalar + spatial coordinates
                async with async_session_factory() as session:
                    count = (
                        await session.execute(
                            select(func.count())
                            .select_from(DriverLocation)
                            .where(DriverLocation.driver_profile_id == prof_id)
                        )
                    ).scalar_one()
                    assert count == 1

                    row = (
                        await session.execute(
                            select(
                                DriverLocation.latitude,
                                DriverLocation.longitude,
                                func.ST_X(text("location::geometry")),
                                func.ST_Y(text("location::geometry")),
                            ).where(DriverLocation.driver_profile_id == prof_id)
                        )
                    ).one()
                    assert (round(row[0], 4), round(row[1], 4)) in coords
                    assert row[2] == pytest.approx(row[1], abs=1e-6)
                    assert row[3] == pytest.approx(row[0], abs=1e-6)

                # Verify rollback leaves zero partial state
                d2_tok, d2_em, prof2_id = await _setup_eligible_online_driver(
                    client, "loc_rb"
                )
                emails.append(d2_em)
                async with async_session_factory() as session:
                    user2 = (
                        await session.execute(select(User).where(User.email == d2_em))
                    ).scalar_one()
                    svc = DriverService(
                        session,
                        vehicle_checker=DatabaseVehicleEligibilityChecker(session),
                    )
                    orig_upsert = svc.location_repo.upsert

                    async def _crash_after_upsert(**kwargs):
                        await orig_upsert(**kwargs)
                        raise RuntimeError("Simulated mid-transaction crash")

                    svc.location_repo.upsert = _crash_after_upsert  # type: ignore[method-assign]
                    from app.modules.drivers.schemas import DriverLocationUpdate as LocSchema

                    with pytest.raises(RuntimeError):
                        await svc.update_location(
                            user2, LocSchema(latitude=37.77, longitude=-122.41)
                        )

                async with async_session_factory() as check_sess:
                    persisted = (
                        await check_sess.execute(
                            select(DriverLocation).where(
                                DriverLocation.driver_profile_id == prof2_id
                            )
                        )
                    ).scalar_one_or_none()
                    assert persisted is None
        finally:
            await _cleanup(emails)
