"""
RideFlow — Milestone 9 Phase 4 Tests:
Trip Location History, Sampling Strategy, Route-History API & Retention Purge
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
import uuid

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

import app.modules.auth.models  # noqa: F401
from app.core.config import settings
from app.core.redis import driver_location_redis_key, get_redis_client
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.schemas import DriverLocationUpdate
from app.modules.drivers.service import InvalidLocationTelemetryError
from app.modules.rides.models import RideRequest, RideRequestStatus, make_wgs84_point
from app.modules.tracking.models import TripLocationHistory
from app.modules.tracking.service import (
    DriverWsLocationService,
    TripLocationHistoryService,
)
from app.modules.trips.models import Trip, TripStatus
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
    return f"M9P4-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL94-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _cleanup(
    emails: list[str], driver_profile_ids: list[uuid.UUID] | None = None
) -> None:
    if emails:
        normalized = [e.strip().lower() for e in emails]
        async with async_session_factory() as session:
            async with session.begin():
                from app.modules.fares.models import TripFare

                user_ids_subq = select(User.id).where(User.email.in_(normalized))
                trip_ids_subq = select(Trip.id).where(Trip.passenger_id.in_(user_ids_subq))
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids_subq))
                )
                await session.execute(delete(User).where(User.email.in_(normalized)))
    if driver_profile_ids:
        client = await get_redis_client()
        if client is not None:
            keys = [driver_location_redis_key(pid) for pid in driver_profile_ids]
            await client.delete(*keys)


async def _setup_user(
    *, prefix: str, role: str, make_admin: bool = False
) -> tuple[str, User]:
    email = _email(prefix)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "secret123", "role": role},
        )
        assert reg.status_code == 201, reg.text
        if make_admin:
            async with async_session_factory() as session:
                async with session.begin():
                    u = (
                        await session.execute(select(User).where(User.email == email))
                    ).scalar_one()
                    u.role = UserRole.ADMIN
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "secret123"},
        )
        assert login.status_code == 200, login.text
        async with async_session_factory() as session:
            u = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
        return login.json()["access_token"], u


async def _setup_driver(
    *,
    prefix: str,
    availability: DriverAvailabilityStatus = DriverAvailabilityStatus.ON_TRIP,
) -> tuple[str, User, DriverProfile]:
    tok, user = await _setup_user(prefix=prefix, role="driver")
    async with async_session_factory() as session:
        async with session.begin():
            profile = DriverProfile(
                user_id=user.id,
                full_name="Driver M9P4",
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
            vehicle = Vehicle(
                driver_profile_id=profile.id,
                make="Toyota",
                model="Prius",
                year=2023,
                color="Blue",
                registration_number=_plate(),
                vehicle_type=VehicleType.SEDAN,
                seating_capacity=4,
                is_primary=True,
                is_active=True,
                verification_status=VehicleVerificationStatus.VERIFIED,
            )
            session.add(vehicle)
    return tok, user, profile


async def _setup_trip(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    status: TripStatus,
) -> tuple[RideRequest, Trip]:
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        async with session.begin():
            ride = RideRequest(
                passenger_id=passenger_id,
                pickup_address="100 Market St, San Francisco, CA",
                pickup_latitude=37.7749,
                pickup_longitude=-122.4194,
                pickup_location=make_wgs84_point(-122.4194, 37.7749),
                dropoff_address="200 Mission St, San Francisco, CA",
                dropoff_latitude=37.7849,
                dropoff_longitude=-122.4094,
                dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                status=RideRequestStatus.REQUESTED,
                expires_at=now + timedelta(minutes=15),
            )
            session.add(ride)
            await session.flush()
            dispatch = RideDispatch(
                ride_request_id=ride.id,
                driver_profile_id=driver_profile_id,
                status=DispatchStatus.MATCHED,
                assigned_at=now,
            )
            session.add(dispatch)
            await session.flush()
            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_id,
                driver_profile_id=driver_profile_id,
                status=status,
                accepted_at=(
                    now
                    if status in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS)
                    else None
                ),
                started_at=now if status == TripStatus.IN_PROGRESS else None,
            )
            session.add(trip)
            await session.flush()
            return ride, trip


# ===========================================================================
# 1. Sampling Strategy, Persistence, Out-of-Order & Failure Handling
# ===========================================================================
class TestTripLocationHistorySampling:
    @pytest.mark.asyncio
    async def test_sampling_thresholds_duplicates_ooo_invalid_and_db_failure(
        self,
    ) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m9p4_pax", role="passenger")
        tok_drv, u_drv, p_drv = await _setup_driver(prefix="m9p4_drv")
        tok_pax2, u_pax2 = await _setup_user(prefix="m9p4_pax2", role="passenger")
        tok_drv2, u_drv2, p_drv2 = await _setup_driver(prefix="m9p4_drv2")
        emails.extend([u_pax.email, u_drv.email, u_pax2.email, u_drv2.email])
        prof_ids.extend([p_drv.id, p_drv2.id])

        try:
            _, trip1 = await _setup_trip(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )
            _, trip2 = await _setup_trip(
                passenger_id=u_pax2.id,
                driver_profile_id=p_drv2.id,
                status=TripStatus.ACCEPTED,
            )

            base_ts = datetime.now(timezone.utc) - timedelta(seconds=45)

            async with async_session_factory() as session:
                svc = TripLocationHistoryService(session)

                # 1. Invalid coordinates rejected
                with pytest.raises(InvalidLocationTelemetryError):
                    await svc.maybe_record_sample(
                        trip_id=trip1.id,
                        driver_profile_id=p_drv.id,
                        latitude=95.0,
                        longitude=0.0,
                        accuracy_meters=5.0,
                        speed_mps=0.0,
                        heading_deg=0.0,
                        recorded_at=base_ts,
                    )

                # 2. First sample recorded immediately
                assert (
                    await svc.maybe_record_sample(
                        trip_id=trip1.id,
                        driver_profile_id=p_drv.id,
                        latitude=37.7749,
                        longitude=-122.4194,
                        accuracy_meters=5.0,
                        speed_mps=10.0,
                        heading_deg=90.0,
                        recorded_at=base_ts,
                    )
                    is True
                )
                await session.commit()

                # 3. Duplicate & sub-threshold (< 15s and < 50m) skipped
                assert (
                    await svc.maybe_record_sample(
                        trip_id=trip1.id,
                        driver_profile_id=p_drv.id,
                        latitude=37.7749,
                        longitude=-122.4194,
                        accuracy_meters=5.0,
                        speed_mps=10.0,
                        heading_deg=90.0,
                        recorded_at=base_ts,
                    )
                    is False
                )
                assert (
                    await svc.maybe_record_sample(
                        trip_id=trip1.id,
                        driver_profile_id=p_drv.id,
                        latitude=37.77495,
                        longitude=-122.41945,
                        accuracy_meters=5.0,
                        speed_mps=10.0,
                        heading_deg=90.0,
                        recorded_at=base_ts + timedelta(seconds=5),
                    )
                    is False
                )

                # 4. Out-of-order timestamp skipped without corrupting chronology
                assert (
                    await svc.maybe_record_sample(
                        trip_id=trip1.id,
                        driver_profile_id=p_drv.id,
                        latitude=37.7800,
                        longitude=-122.4200,
                        accuracy_meters=5.0,
                        speed_mps=10.0,
                        heading_deg=90.0,
                        recorded_at=base_ts - timedelta(seconds=10),
                    )
                    is False
                )

                # 5. >= 15s elapsed triggers new sample
                assert (
                    await svc.maybe_record_sample(
                        trip_id=trip1.id,
                        driver_profile_id=p_drv.id,
                        latitude=37.7750,
                        longitude=-122.4193,
                        accuracy_meters=6.0,
                        speed_mps=12.0,
                        heading_deg=95.0,
                        recorded_at=base_ts + timedelta(seconds=16),
                    )
                    is True
                )
                await session.commit()

                # 6. >= 50m displacement within < 15s triggers new sample
                assert (
                    await svc.maybe_record_sample(
                        trip_id=trip1.id,
                        driver_profile_id=p_drv.id,
                        latitude=37.7760,
                        longitude=-122.4193,
                        accuracy_meters=6.0,
                        speed_mps=15.0,
                        heading_deg=0.0,
                        recorded_at=base_ts + timedelta(seconds=24),
                    )
                    is True
                )
                await session.commit()

            # 7. ACCEPTED trip (trip2) does NOT record history via REST location update
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                r_acc = await client.put(
                    "/api/v1/drivers/me/location",
                    json={"latitude": 37.7749, "longitude": -122.4194},
                    headers=_headers(tok_drv2),
                )
                assert r_acc.status_code == 200

            async with async_session_factory() as session:
                rows_t1 = (
                    await session.execute(
                        select(TripLocationHistory)
                        .where(TripLocationHistory.trip_id == trip1.id)
                        .order_by(TripLocationHistory.recorded_at.asc())
                    )
                ).scalars().all()
                rows_t2 = (
                    await session.execute(
                        select(TripLocationHistory).where(
                            TripLocationHistory.trip_id == trip2.id
                        )
                    )
                ).scalars().all()
                assert len(rows_t1) == 3
                assert rows_t1[0].recorded_at < rows_t1[1].recorded_at < rows_t1[2].recorded_at
                assert len(rows_t2) == 0

            # 8. WS ingestion DB history failure sets history_recorded=False without failing live ack
            async with async_session_factory() as session:
                ws_svc = DriverWsLocationService(session)
                with patch(
                    "app.modules.tracking.repository.TripLocationHistoryRepository.insert_sample",
                    new=AsyncMock(side_effect=RuntimeError("history DB error")),
                ):
                    ack, _ = await ws_svc.ingest_frame(
                        user_id=u_drv.id,
                        driver_profile_id=p_drv.id,
                        payload=DriverLocationUpdate(
                            latitude=37.7762,
                            longitude=-122.4193,
                            accuracy_meters=5.0,
                        ),
                        last_db_sync_at=datetime.now(timezone.utc),
                    )
                    assert ack["type"] == "ack"
                    assert ack["history_recorded"] is False
                    assert ack["live_broadcast_sent"] is True
        finally:
            await _cleanup(emails, prof_ids)


# ===========================================================================
# 2. Route-History REST API & Retention Purge
# ===========================================================================
class TestRouteHistoryApiAndRetentionPurge:
    @pytest.mark.asyncio
    async def test_route_api_rbac_idor_pagination_and_empty_history(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m9r_pax", role="passenger")
        tok_opax, u_opax = await _setup_user(prefix="m9r_opax", role="passenger")
        tok_adm, u_adm = await _setup_user(
            prefix="m9r_adm", role="passenger", make_admin=True
        )
        tok_drv, u_drv, p_drv = await _setup_driver(prefix="m9r_drv")
        tok_odrv, u_odrv, p_odrv = await _setup_driver(prefix="m9r_odrv")
        emails.extend(
            [u_pax.email, u_opax.email, u_adm.email, u_drv.email, u_odrv.email]
        )
        prof_ids.extend([p_drv.id, p_odrv.id])

        try:
            _, trip1 = await _setup_trip(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )
            _, trip2 = await _setup_trip(
                passenger_id=u_opax.id,
                driver_profile_id=p_odrv.id,
                status=TripStatus.IN_PROGRESS,
            )

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Empty history -> 200 OK with total=0, items=[]
                r_empty = await client.get(
                    f"/api/v1/trips/{trip1.id}/location-history",
                    headers=_headers(tok_pax),
                )
                assert r_empty.status_code == 200
                assert r_empty.json()["total"] == 0
                assert r_empty.json()["items"] == []

                # 2. Seed 3 chronological samples on trip1
                base_ts = datetime.now(timezone.utc) - timedelta(minutes=5)
                async with async_session_factory() as session:
                    svc = TripLocationHistoryService(session)
                    for idx in range(3):
                        await svc.maybe_record_sample(
                            trip_id=trip1.id,
                            driver_profile_id=p_drv.id,
                            latitude=37.7749 + idx * 0.001,
                            longitude=-122.4194,
                            accuracy_meters=5.0,
                            speed_mps=10.0,
                            heading_deg=90.0,
                            recorded_at=base_ts + timedelta(seconds=idx * 20),
                        )
                    await session.commit()

                # 3. Passenger, assigned driver, and admin can access
                for actor_tok in (tok_pax, tok_drv, tok_adm):
                    r_ok = await client.get(
                        f"/api/v1/trips/{trip1.id}/location-history",
                        headers=_headers(actor_tok),
                    )
                    assert r_ok.status_code == 200
                    body = r_ok.json()
                    assert body["trip_id"] == str(trip1.id)
                    assert body["total"] == 3
                    assert [it["latitude"] for it in body["items"]] == pytest.approx(
                        [37.7749, 37.7759, 37.7769], abs=1e-5
                    )

                # 4. Pagination (limit=2, offset=1)
                r_page = await client.get(
                    f"/api/v1/trips/{trip1.id}/location-history?limit=2&offset=1",
                    headers=_headers(tok_pax),
                )
                assert r_page.status_code == 200
                p_body = r_page.json()
                assert p_body["total"] == 3
                assert p_body["limit"] == 2
                assert p_body["offset"] == 1
                assert len(p_body["items"]) == 2
                assert p_body["items"][0]["latitude"] == pytest.approx(37.7759, abs=1e-5)

                # 5. Unrelated passenger, unassigned driver -> 403; unknown trip -> 404; unauth -> 401
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip1.id}/location-history",
                        headers=_headers(tok_opax),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip1.id}/location-history",
                        headers=_headers(tok_odrv),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/trips/{uuid.uuid4()}/location-history",
                        headers=_headers(tok_pax),
                    )
                ).status_code == 404
                assert (
                    await client.get(f"/api/v1/trips/{trip1.id}/location-history")
                ).status_code == 401

                # 6. Cross-trip isolation: trip2 has 0 items
                r_t2 = await client.get(
                    f"/api/v1/trips/{trip2.id}/location-history",
                    headers=_headers(tok_opax),
                )
                assert r_t2.status_code == 200
                assert r_t2.json()["total"] == 0

                # 7. Route history remains accessible after Trip completes
                r_comp = await client.post(
                    f"/api/v1/trips/{trip1.id}/complete",
                    headers=_headers(tok_drv),
                )
                assert r_comp.status_code == 200
                r_after = await client.get(
                    f"/api/v1/trips/{trip1.id}/location-history",
                    headers=_headers(tok_pax),
                )
                assert r_after.status_code == 200
                assert r_after.json()["total"] == 3
        finally:
            await _cleanup(emails, prof_ids)

    @pytest.mark.asyncio
    async def test_retention_purge_batches_boundaries_and_idempotency(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        _, u_pax = await _setup_user(prefix="m9p_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m9p_drv")
        emails.extend([u_pax.email, u_drv.email])
        prof_ids.append(p_drv.id)

        try:
            ride, trip = await _setup_trip(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )

            now = datetime.now(timezone.utc)
            cutoff = now - timedelta(days=30)

            async with async_session_factory() as session:
                svc = TripLocationHistoryService(session)
                # 5 expired rows (35..31 days old, inserted chronologically)
                for i in range(5):
                    ts = now - timedelta(days=35 - i)
                    await svc.maybe_record_sample(
                        trip_id=trip.id,
                        driver_profile_id=p_drv.id,
                        latitude=37.7700 + i * 0.001,
                        longitude=-122.4100,
                        accuracy_meters=5.0,
                        speed_mps=10.0,
                        heading_deg=90.0,
                        recorded_at=ts,
                        created_at=ts,
                    )
                # 1 boundary row (created_at == cutoff -> preserved because purge is `< cutoff`)
                await svc.history_repo.insert_sample(
                    trip_id=trip.id,
                    driver_profile_id=p_drv.id,
                    latitude=37.7790,
                    longitude=-122.4190,
                    accuracy_meters=5.0,
                    speed_mps=10.0,
                    heading_deg=90.0,
                    recorded_at=cutoff,
                    created_at=cutoff,
                )
                # 1 recent row (1 day old -> preserved)
                recent_ts = now - timedelta(days=1)
                await svc.history_repo.insert_sample(
                    trip_id=trip.id,
                    driver_profile_id=p_drv.id,
                    latitude=37.7799,
                    longitude=-122.4199,
                    accuracy_meters=5.0,
                    speed_mps=10.0,
                    heading_deg=90.0,
                    recorded_at=recent_ts,
                    created_at=recent_ts,
                )
                await session.commit()

                # Purge in small batches (batch_size=2) -> deletes exactly 5 rows
                deleted_1 = await svc.purge_expired_history(
                    retention_days=30, batch_size=2, now=now
                )
                assert deleted_1 == 5

                # Repeated purge execution is safe and deletes 0 rows
                deleted_2 = await svc.purge_expired_history(
                    retention_days=30, batch_size=2, now=now
                )
                assert deleted_2 == 0

                # Verify 2 rows remain (boundary + recent), and Trip & RideRequest intact
                remaining = (
                    await session.execute(
                        select(TripLocationHistory).where(
                            TripLocationHistory.trip_id == trip.id
                        )
                    )
                ).scalars().all()
                assert len(remaining) == 2
                assert (
                    await session.execute(select(Trip).where(Trip.id == trip.id))
                ).scalar_one_or_none() is not None
                assert (
                    await session.execute(
                        select(RideRequest).where(RideRequest.id == ride.id)
                    )
                ).scalar_one_or_none() is not None
        finally:
            await _cleanup(emails, prof_ids)
