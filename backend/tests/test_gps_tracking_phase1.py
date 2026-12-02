"""
RideFlow — Milestone 9 Phase 1 Tests: Redis Core, Atomic GPS Ingestion & Validation

Covers:
1. Valid location updates for ONLINE and ON_TRIP drivers (with & without telemetry fields).
2. Authorization & eligibility: passenger/unauthenticated/inactive/offline driver rejections.
3. Coordinate & telemetry validation: out-of-bounds, NaN/Inf, invalid accuracy/speed/heading.
4. Temporal & plausibility checks: stale/future timestamps, out-of-order, duplicate suppression,
   and implausible GPS jumps (without suspending the driver).
5. Redis Lua atomic upsert: monotonic timestamp guard, duplicate detection, TTL verification.
6. Concurrency, Redis unavailable graceful fallback, and PostgreSQL failure isolation.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import math
from unittest.mock import AsyncMock, patch
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

import app.modules.auth.models  # noqa: F401
from app.core.config import settings
from app.core.redis import (
    atomic_upsert_driver_location,
    close_redis,
    driver_location_redis_key,
    get_redis_client,
    init_redis,
)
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
from app.modules.drivers.service import DriverService, InvalidLocationTelemetryError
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
    return f"M9P1-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL91-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup_users_and_redis(
    emails: list[str], driver_profile_ids: list[uuid.UUID] | None = None
) -> None:
    if emails:
        normalized = [e.strip().lower() for e in emails]
        async with async_session_factory() as session:
            async with session.begin():
                await session.execute(delete(User).where(User.email.in_(normalized)))
    if driver_profile_ids:
        client = await get_redis_client()
        if client is not None:
            keys = [driver_location_redis_key(pid) for pid in driver_profile_ids]
            await client.delete(*keys)


async def _register_and_login_driver(
    client: AsyncClient,
    *,
    prefix: str = "m9_drv",
    availability: DriverAvailabilityStatus = DriverAvailabilityStatus.ONLINE,
) -> tuple[dict, User, DriverProfile]:
    email = _email(prefix)
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret123", "role": "driver"},
    )
    assert reg.status_code == 201, reg.text
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "secret123"},
    )
    assert login.status_code == 200, login.text
    tokens = login.json()

    async with async_session_factory() as session:
        async with session.begin():
            user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
            profile = DriverProfile(
                user_id=user.id,
                full_name="Driver M9",
                phone_number=_phone(),
                license_number=_license(),
                license_state="CA",
                license_country="US",
                license_expiry_date=date.today() + timedelta(days=365),
                city="San Francisco",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=availability,
            )
            session.add(profile)
            await session.flush()
            session.add(
                Vehicle(
                    driver_profile_id=profile.id,
                    make="Toyota",
                    model="Prius",
                    year=2024,
                    color="Blue",
                    vehicle_type=VehicleType.SEDAN,
                    registration_number=_plate(),
                    seating_capacity=4,
                    is_primary=True,
                    is_active=True,
                    verification_status=VehicleVerificationStatus.VERIFIED,
                )
            )
            await session.flush()
            await session.refresh(profile)
            await session.refresh(user)

    return tokens, user, profile


# ===========================================================================
# 1. Ingestion, ON_TRIP Support & Authorization
# ===========================================================================
class TestGpsIngestionAndAuth:
    @pytest.mark.asyncio
    async def test_online_and_on_trip_driver_location_updates_and_redis_ttl(
        self,
    ) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_on, u_on, p_on = await _register_and_login_driver(
                client, prefix="m9_on", availability=DriverAvailabilityStatus.ONLINE
            )
            tok_trip, u_trip, p_trip = await _register_and_login_driver(
                client, prefix="m9_trip", availability=DriverAvailabilityStatus.ON_TRIP
            )
            tok_off, u_off, p_off = await _register_and_login_driver(
                client, prefix="m9_off", availability=DriverAvailabilityStatus.OFFLINE
            )
            emails.extend([u_on.email, u_trip.email, u_off.email])
            prof_ids.extend([p_on.id, p_trip.id, p_off.id])

            # Passenger user (unauthorized)
            em_pax = _email("m9_pax")
            emails.append(em_pax)
            await client.post(
                "/api/v1/auth/register",
                json={"email": em_pax, "password": "secret123", "role": "passenger"},
            )
            tok_pax = (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": em_pax, "password": "secret123"},
                )
            ).json()

            try:
                now = datetime.now(timezone.utc)
                payload = {
                    "latitude": 37.7749,
                    "longitude": -122.4194,
                    "accuracy_meters": 12.5,
                    "speed_mps": 8.4,
                    "heading_deg": 180.0,
                    "recorded_at": now.isoformat(),
                }

                # 1. ONLINE driver succeeds and syncs Redis with TTL
                r1 = await client.put(
                    "/api/v1/drivers/me/location",
                    json=payload,
                    headers=_headers(tok_on),
                )
                assert r1.status_code == 200, r1.text
                d1 = r1.json()
                assert d1["latitude"] == 37.7749
                assert d1["accuracy_meters"] == 12.5
                assert d1["speed_mps"] == 8.4
                assert d1["heading_deg"] == 180.0
                assert d1["redis_synced"] is True
                assert d1["live_broadcast_sent"] is False

                r_client = await get_redis_client()
                assert r_client is not None
                ttl = await r_client.ttl(driver_location_redis_key(p_on.id))
                assert 0 < ttl <= settings.TRACKING_REDIS_TTL_SECONDS

                # 2. ON_TRIP driver succeeds (M9 requirement)
                r2 = await client.put(
                    "/api/v1/drivers/me/location",
                    json={"latitude": 37.7755, "longitude": -122.4190},
                    headers=_headers(tok_trip),
                )
                assert r2.status_code == 200, r2.text
                assert r2.json()["redis_synced"] is True

                # 3. OFFLINE driver -> 409 Conflict
                r3 = await client.put(
                    "/api/v1/drivers/me/location",
                    json={"latitude": 37.7749, "longitude": -122.4194},
                    headers=_headers(tok_off),
                )
                assert r3.status_code == 409

                # 4. Passenger -> 403, Unauthenticated -> 401
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                        headers=_headers(tok_pax),
                    )
                ).status_code == 403
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7749, "longitude": -122.4194},
                    )
                ).status_code == 401

                # 5. Inactive driver -> 403
                async with async_session_factory() as session:
                    async with session.begin():
                        db_u = (
                            await session.execute(
                                select(User).where(User.id == u_on.id)
                            )
                        ).scalar_one()
                        db_u.is_active = False

                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7750, "longitude": -122.4195},
                        headers=_headers(tok_on),
                    )
                ).status_code == 403
            finally:
                await _cleanup_users_and_redis(emails, prof_ids)


# ===========================================================================
# 2. GPS Validation, Plausibility & Out-of-Order / Duplicate Handling
# ===========================================================================
class TestGpsValidationAndPlausibility:
    @pytest.mark.asyncio
    async def test_rejects_bad_coords_telemetry_timestamps_and_jumps(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok, u_drv, p_drv = await _register_and_login_driver(client, prefix="m9_val")
            emails.append(u_drv.email)
            prof_ids.append(p_drv.id)

            try:
                # 1. Invalid coords & NaN/Inf
                for bad in [
                    {"latitude": 91.0, "longitude": 0.0},
                    {"latitude": 0.0, "longitude": -181.0},
                    {"latitude": math.nan, "longitude": 0.0},
                    {"latitude": 0.0, "longitude": math.inf},
                    {"latitude": 37.7, "longitude": -122.4, "accuracy_meters": -5.0},
                    {"latitude": 37.7, "longitude": -122.4, "accuracy_meters": 500.0},
                    {"latitude": 37.7, "longitude": -122.4, "speed_mps": -1.0},
                    {"latitude": 37.7, "longitude": -122.4, "heading_deg": 360.0},
                ]:
                    resp = await client.put(
                        "/api/v1/drivers/me/location",
                        content=None,
                        json=bad if not (isinstance(bad["latitude"], float) and not math.isfinite(bad["latitude"]) or isinstance(bad["longitude"], float) and not math.isfinite(bad["longitude"])) else None,
                        headers=_headers(tok),
                    ) if all(
                        not isinstance(v, float) or math.isfinite(v)
                        for v in bad.values()
                    ) else None
                    if resp is not None:
                        assert resp.status_code == 422, f"Expected 422 for {bad}, got {resp.status_code}"

                # NaN / Infinity at schema level
                with pytest.raises(ValueError):
                    DriverLocationUpdate(latitude=math.nan, longitude=0.0)
                with pytest.raises(ValueError):
                    DriverLocationUpdate(latitude=0.0, longitude=math.inf)

                # 2. Stale & future timestamps -> 422
                now = datetime.now(timezone.utc)
                stale_ts = (now - timedelta(seconds=120)).isoformat()
                future_ts = (now + timedelta(seconds=60)).isoformat()
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={
                            "latitude": 37.7749,
                            "longitude": -122.4194,
                            "recorded_at": stale_ts,
                        },
                        headers=_headers(tok),
                    )
                ).status_code == 422
                assert (
                    await client.put(
                        "/api/v1/drivers/me/location",
                        json={
                            "latitude": 37.7749,
                            "longitude": -122.4194,
                            "recorded_at": future_ts,
                        },
                        headers=_headers(tok),
                    )
                ).status_code == 422

                # 3. Valid baseline at T-5s
                t1 = now - timedelta(seconds=5)
                r_base = await client.put(
                    "/api/v1/drivers/me/location",
                    json={
                        "latitude": 37.7749,
                        "longitude": -122.4194,
                        "recorded_at": t1.isoformat(),
                    },
                    headers=_headers(tok),
                )
                assert r_base.status_code == 200

                # 4. Duplicate update (same timestamp + coords) -> idempotent 200
                r_dup = await client.put(
                    "/api/v1/drivers/me/location",
                    json={
                        "latitude": 37.7749,
                        "longitude": -122.4194,
                        "recorded_at": t1.isoformat(),
                    },
                    headers=_headers(tok),
                )
                assert r_dup.status_code == 200

                # 5. Out-of-order update (T-10s < T-5s) -> 422
                r_ooo = await client.put(
                    "/api/v1/drivers/me/location",
                    json={
                        "latitude": 37.7750,
                        "longitude": -122.4195,
                        "recorded_at": (now - timedelta(seconds=10)).isoformat(),
                    },
                    headers=_headers(tok),
                )
                assert r_ooo.status_code == 422

                # 6. Implausible GPS jump (10 km in 2 seconds = 5000 m/s) -> 422
                #    AND driver remains ONLINE (not suspended!)
                t2 = now - timedelta(seconds=3)
                r_jump = await client.put(
                    "/api/v1/drivers/me/location",
                    json={
                        "latitude": 37.8649,
                        "longitude": -122.4194,
                        "recorded_at": t2.isoformat(),
                    },
                    headers=_headers(tok),
                )
                assert r_jump.status_code == 422

                # Subsequent normal update (50m in 3 seconds) succeeds cleanly
                r_next = await client.put(
                    "/api/v1/drivers/me/location",
                    json={
                        "latitude": 37.7753,
                        "longitude": -122.4194,
                        "recorded_at": now.isoformat(),
                    },
                    headers=_headers(tok),
                )
                assert r_next.status_code == 200
            finally:
                await _cleanup_users_and_redis(emails, prof_ids)


# ===========================================================================
# 3. Redis Lua Atomicity, Concurrency & Failure Fallback
# ===========================================================================
class TestRedisLuaConcurrencyAndFallbacks:
    @pytest.mark.asyncio
    async def test_redis_lua_monotonic_and_duplicate_handling(self) -> None:
        pid = uuid.uuid4()
        try:
            ok1, st1 = await atomic_upsert_driver_location(
                driver_profile_id=pid,
                latitude=37.7749,
                longitude=-122.4194,
                accuracy_meters=10.0,
                speed_mps=5.0,
                heading_deg=90.0,
                recorded_at_ms=2000,
                updated_at_ms=2000,
            )
            assert ok1 is True and st1 == "updated"

            # Older timestamp rejected atomically
            ok2, st2 = await atomic_upsert_driver_location(
                driver_profile_id=pid,
                latitude=37.8000,
                longitude=-122.4000,
                accuracy_meters=10.0,
                speed_mps=5.0,
                heading_deg=90.0,
                recorded_at_ms=1000,
                updated_at_ms=2001,
            )
            assert ok2 is False and st2 == "out_of_order"

            # Identical timestamp+coords -> duplicate
            ok3, st3 = await atomic_upsert_driver_location(
                driver_profile_id=pid,
                latitude=37.7749,
                longitude=-122.4194,
                accuracy_meters=10.0,
                speed_mps=5.0,
                heading_deg=90.0,
                recorded_at_ms=2000,
                updated_at_ms=2002,
            )
            assert ok3 is True and st3 == "duplicate"
        finally:
            await _cleanup_users_and_redis([], [pid])

    @pytest.mark.asyncio
    async def test_concurrent_updates_and_redis_or_postgres_failure_behavior(
        self,
    ) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok, u_drv, p_drv = await _register_and_login_driver(client, prefix="m9_conc")
            emails.append(u_drv.email)
            prof_ids.append(p_drv.id)

            try:
                # 1. Concurrent location updates serialize cleanly
                now = datetime.now(timezone.utc)

                async def send_update(lat: float, ts_offset_ms: int):
                    async with async_session_factory() as s:
                        return await DriverService(
                            s, vehicle_checker=DatabaseVehicleEligibilityChecker(s)
                        ).update_location(
                            u_drv,
                            DriverLocationUpdate(
                                latitude=lat,
                                longitude=-122.4194,
                                recorded_at=now + timedelta(milliseconds=ts_offset_ms),
                            ),
                        )

                res = await asyncio.gather(
                    send_update(37.7749, 0),
                    send_update(37.7750, 100),
                    return_exceptions=True,
                )
                # At least one succeeds cleanly; any out-of-order loser raises InvalidLocationTelemetryError
                succ = [r for r in res if not isinstance(r, Exception)]
                errs = [r for r in res if isinstance(r, Exception)]
                assert len(succ) >= 1
                for e in errs:
                    assert isinstance(e, InvalidLocationTelemetryError)

                # 2. Redis unavailable -> PostgreSQL still succeeds with redis_synced=False
                with patch(
                    "app.core.redis.get_redis_client",
                    new=AsyncMock(return_value=None),
                ):
                    r_deg = await client.put(
                        "/api/v1/drivers/me/location",
                        json={"latitude": 37.7751, "longitude": -122.4194},
                        headers=_headers(tok),
                    )
                    assert r_deg.status_code == 200
                    d_deg = r_deg.json()
                    assert d_deg["redis_synced"] is False
                    assert d_deg["live_broadcast_sent"] is False

                # 3. PostgreSQL failure -> raises cleanly without touching Redis
                with patch(
                    "app.modules.drivers.repository.DriverLocationRepository.upsert",
                    new=AsyncMock(side_effect=RuntimeError("DB down")),
                ), patch(
                    "app.modules.drivers.service.atomic_upsert_driver_location",
                    new=AsyncMock(),
                ) as mock_redis_upsert:
                    async with async_session_factory() as s:
                        with pytest.raises(RuntimeError, match="DB down"):
                            await DriverService(
                                s, vehicle_checker=DatabaseVehicleEligibilityChecker(s)
                            ).update_location(
                                u_drv,
                                DriverLocationUpdate(
                                    latitude=37.7752, longitude=-122.4194
                                ),
                            )
                    mock_redis_upsert.assert_not_awaited()
            finally:
                await _cleanup_users_and_redis(emails, prof_ids)

    @pytest.mark.asyncio
    async def test_init_redis_startup_failure_returns_none(self) -> None:
        from redis.exceptions import RedisError

        fake_client = AsyncMock()
        fake_client.ping = AsyncMock(side_effect=RedisError("connection refused"))

        await close_redis()
        with patch("app.core.redis.aioredis.from_url", return_value=fake_client):
            client = await init_redis()
            assert client is None

    @pytest.mark.asyncio
    async def test_redis_ttl_expiration_equal_ts_different_coords_and_malformed_reply(
        self,
    ) -> None:
        client = await get_redis_client()
        assert client is not None

        profile_id = uuid.uuid4()
        key = driver_location_redis_key(profile_id)
        try:
            now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

            # 1. Equal timestamp with different coordinates updates Redis
            ok1, st1 = await atomic_upsert_driver_location(
                driver_profile_id=profile_id,
                latitude=37.7749,
                longitude=-122.4194,
                accuracy_meters=5.0,
                speed_mps=10.0,
                heading_deg=90.0,
                recorded_at_ms=now_ms,
                updated_at_ms=now_ms,
                ttl_seconds=30,
            )
            assert (ok1, st1) == (True, "updated")

            ok2, st2 = await atomic_upsert_driver_location(
                driver_profile_id=profile_id,
                latitude=37.7755,
                longitude=-122.4180,
                accuracy_meters=5.0,
                speed_mps=11.0,
                heading_deg=95.0,
                recorded_at_ms=now_ms,
                updated_at_ms=now_ms + 50,
                ttl_seconds=1,
            )
            assert (ok2, st2) == (True, "updated")
            stored = await client.hgetall(key)
            assert stored["latitude"] == "37.7755"

            # 2. Actual TTL expiration removes key after 1 second
            await asyncio.sleep(1.25)
            assert await client.hgetall(key) == {}

            # 3. Malformed Lua reply shape is handled defensively
            bad_client = AsyncMock()
            bad_client.eval = AsyncMock(return_value="unexpected")
            with patch(
                "app.core.redis.get_redis_client",
                new=AsyncMock(return_value=bad_client),
            ):
                ok_bad, st_bad = await atomic_upsert_driver_location(
                    driver_profile_id=profile_id,
                    latitude=37.7755,
                    longitude=-122.4180,
                    accuracy_meters=5.0,
                    speed_mps=11.0,
                    heading_deg=95.0,
                    recorded_at_ms=now_ms,
                    updated_at_ms=now_ms,
                )
                assert (ok_bad, st_bad) == (False, "redis_unavailable")
        finally:
            await client.delete(key)
