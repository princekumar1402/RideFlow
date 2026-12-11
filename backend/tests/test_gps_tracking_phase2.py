"""
RideFlow — Milestone 9 Phase 2 Tests:
Passenger Live Tracking REST API & WebSocket Ticket Infrastructure
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

import app.modules.auth.models  # noqa: F401
from app.core.config import settings
from app.core.redis import (
    driver_location_redis_key,
    get_redis_client,
    ws_ticket_redis_key,
)
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.rides.models import RideRequest, RideRequestStatus, make_wgs84_point
from app.modules.tracking.schemas import WsTicketPurpose
from app.modules.tracking.service import (
    WsTicketInvalidError,
    WsTicketMismatchError,
    WsTicketService,
    WsTicketServiceUnavailableError,
    WsTicketUnauthorizedError,
    hash_ws_ticket,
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
    return f"M9P2-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL92-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup(
    emails: list[str], driver_profile_ids: list[uuid.UUID] | None = None
) -> None:
    if emails:
        normalized = [e.strip().lower() for e in emails]
        async with async_session_factory() as session:
            async with session.begin():
                from sqlalchemy import select as sa_select
                from app.modules.payments.models import CancellationCharge

                user_ids_subq = sa_select(User.id).where(User.email.in_(normalized))
                await session.execute(
                    delete(CancellationCharge).where(
                        (CancellationCharge.passenger_id.in_(user_ids_subq))
                        | (CancellationCharge.cancelled_by_user_id.in_(user_ids_subq))
                    )
                )
                await session.execute(delete(User).where(User.email.in_(normalized)))
    if driver_profile_ids:
        client = await get_redis_client()
        if client is not None:
            keys = [driver_location_redis_key(pid) for pid in driver_profile_ids]
            await client.delete(*keys)


async def _register_and_login_user(
    client: AsyncClient, *, prefix: str, role: str
) -> tuple[dict, User]:
    email = _email(prefix)
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret123", "role": role},
    )
    assert reg.status_code == 201, reg.text
    if role == "admin":
        async with async_session_factory() as session:
            async with session.begin():
                user = (
                    await session.execute(select(User).where(User.email == email))
                ).scalar_one()
                user.role = UserRole.ADMIN
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "secret123"},
    )
    assert login.status_code == 200, login.text
    async with async_session_factory() as session:
        user = (
            await session.execute(select(User).where(User.email == email))
        ).scalar_one()
    return login.json(), user


async def _create_admin_and_login(client: AsyncClient, prefix: str = "m9_adm") -> tuple[dict, User]:
    email = _email(prefix)
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret123", "role": "passenger"},
    )
    assert reg.status_code == 201, reg.text
    async with async_session_factory() as session:
        async with session.begin():
            user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
            user.role = UserRole.ADMIN
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "secret123"},
    )
    assert login.status_code == 200, login.text
    return login.json(), user


async def _create_driver(
    client: AsyncClient,
    *,
    prefix: str,
    availability: DriverAvailabilityStatus = DriverAvailabilityStatus.ONLINE,
) -> tuple[dict, User, DriverProfile]:
    tok, user = await _register_and_login_user(client, prefix=prefix, role="driver")
    async with async_session_factory() as session:
        async with session.begin():
            profile = DriverProfile(
                user_id=user.id,
                full_name="Driver M9P2",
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


async def _create_trip(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    status: TripStatus,
) -> Trip:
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
            return trip


# ===========================================================================
# 1. Passenger Live Tracking REST API (RBAC, Lifecycle, Redis & PG Fallback)
# ===========================================================================
class TestPassengerLiveTrackingApi:
    @pytest.mark.asyncio
    async def test_authorization_lifecycle_and_redis_postgres_fallback(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_pax, u_pax = await _register_and_login_user(
                client, prefix="m9p2_pax", role="passenger"
            )
            tok_other_pax, u_other_pax = await _register_and_login_user(
                client, prefix="m9p2_opax", role="passenger"
            )
            tok_adm, u_adm = await _create_admin_and_login(client, prefix="m9p2_adm")
            tok_drv, u_drv, p_drv = await _create_driver(
                client, prefix="m9p2_drv", availability=DriverAvailabilityStatus.ON_TRIP
            )
            tok_other_drv, u_other_drv, p_other_drv = await _create_driver(
                client, prefix="m9p2_odrv", availability=DriverAvailabilityStatus.ONLINE
            )
            emails.extend(
                [u_pax.email, u_other_pax.email, u_adm.email, u_drv.email, u_other_drv.email]
            )
            prof_ids.extend([p_drv.id, p_other_drv.id])

            try:
                trip_in_prog = await _create_trip(
                    passenger_id=u_pax.id,
                    driver_profile_id=p_drv.id,
                    status=TripStatus.IN_PROGRESS,
                )
                trip_accepted = await _create_trip(
                    passenger_id=u_other_pax.id,
                    driver_profile_id=p_other_drv.id,
                    status=TripStatus.ACCEPTED,
                )

                # 1. Missing location -> 200 with freshness_status="unavailable", source="none"
                r_missing = await client.get(
                    f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                    headers=_headers(tok_pax),
                )
                assert r_missing.status_code == 200, r_missing.text
                d_miss = r_missing.json()
                assert d_miss["freshness_status"] == "unavailable"
                assert d_miss["source"] == "none"
                assert d_miss["latitude"] is None
                assert d_miss["longitude"] is None
                assert d_miss["realtime_available"] is True

                # 2. Driver posts location -> Redis snapshot retrieval for passenger, driver, admin
                r_put = await client.put(
                    "/api/v1/drivers/me/location",
                    json={
                        "latitude": 37.7755,
                        "longitude": -122.4185,
                        "accuracy_meters": 6.0,
                        "speed_mps": 11.5,
                        "heading_deg": 90.0,
                    },
                    headers=_headers(tok_drv),
                )
                assert r_put.status_code == 200, r_put.text

                for actor_tok in (tok_pax, tok_drv, tok_adm):
                    r_live = await client.get(
                        f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                        headers=_headers(actor_tok),
                    )
                    assert r_live.status_code == 200, r_live.text
                    body = r_live.json()
                    assert body["trip_id"] == str(trip_in_prog.id)
                    assert body["driver_profile_id"] == str(p_drv.id)
                    assert body["latitude"] == pytest.approx(37.7755, abs=1e-5)
                    assert body["longitude"] == pytest.approx(-122.4185, abs=1e-5)
                    assert body["freshness_status"] == "live"
                    assert body["source"] == "redis"
                    assert body["realtime_available"] is True

                # 3. Unrelated passenger & unassigned driver -> 403; unknown trip -> 404
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                        headers=_headers(tok_other_pax),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                        headers=_headers(tok_other_drv),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/trips/{uuid.uuid4()}/driver-location",
                        headers=_headers(tok_pax),
                    )
                ).status_code == 404

                # 4. PostgreSQL fallback when Redis cache key is absent
                redis_client = await get_redis_client()
                assert redis_client is not None
                await redis_client.delete(driver_location_redis_key(p_drv.id))

                r_pg = await client.get(
                    f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                    headers=_headers(tok_pax),
                )
                assert r_pg.status_code == 200
                b_pg = r_pg.json()
                assert b_pg["source"] == "postgres_fallback"
                assert b_pg["realtime_available"] is True
                assert b_pg["freshness_status"] == "live"
                # Verify lazy cache warming repopulated Redis
                warmed = await redis_client.hgetall(driver_location_redis_key(p_drv.id))
                assert warmed.get("latitude") is not None

                # 5. Redis unavailable -> PostgreSQL fallback with realtime_available=False
                with patch(
                    "app.core.redis.get_redis_client",
                    new=AsyncMock(return_value=None),
                ):
                    r_down = await client.get(
                        f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                        headers=_headers(tok_pax),
                    )
                    assert r_down.status_code == 200
                    b_down = r_down.json()
                    assert b_down["source"] == "postgres_fallback"
                    assert b_down["realtime_available"] is False
                    assert b_down["latitude"] == pytest.approx(37.7755, abs=1e-5)

                # 6. Stale location detection
                stale_ts = datetime.now(timezone.utc) - timedelta(
                    seconds=settings.TRACKING_STALE_THRESHOLD_SECONDS + 30
                )
                await redis_client.delete(driver_location_redis_key(p_drv.id))
                async with async_session_factory() as session:
                    async with session.begin():
                        loc = (
                            await session.execute(
                                select(DriverLocation).where(
                                    DriverLocation.driver_profile_id == p_drv.id
                                )
                            )
                        ).scalar_one()
                        loc.recorded_at = stale_ts
                        loc.updated_at = stale_ts

                r_stale = await client.get(
                    f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                    headers=_headers(tok_pax),
                )
                assert r_stale.status_code == 200
                assert r_stale.json()["freshness_status"] == "stale"

                # 7. ACCEPTED trip is allowed
                r_acc = await client.get(
                    f"/api/v1/trips/{trip_accepted.id}/driver-location",
                    headers=_headers(tok_other_pax),
                )
                assert r_acc.status_code == 200

                # 8. CREATED, COMPLETED, CANCELLED trips -> 409 Conflict
                for bad_status in (
                    TripStatus.CREATED,
                    TripStatus.COMPLETED,
                    TripStatus.CANCELLED,
                ):
                    async with async_session_factory() as session:
                        async with session.begin():
                            t_db = (
                                await session.execute(
                                    select(Trip).where(Trip.id == trip_in_prog.id)
                                )
                            ).scalar_one()
                            t_db.status = bad_status
                            if bad_status == TripStatus.CREATED:
                                t_db.accepted_at = None
                                t_db.started_at = None
                            elif bad_status == TripStatus.COMPLETED:
                                t_db.accepted_at = t_db.accepted_at or datetime.now(timezone.utc)
                                t_db.started_at = t_db.started_at or datetime.now(timezone.utc)
                                t_db.completed_at = datetime.now(timezone.utc)
                            elif bad_status == TripStatus.CANCELLED:
                                t_db.cancelled_at = datetime.now(timezone.utc)
                    r_bad = await client.get(
                        f"/api/v1/trips/{trip_in_prog.id}/driver-location",
                        headers=_headers(tok_pax),
                    )
                    assert r_bad.status_code == 409, f"Expected 409 for {bad_status}"
            finally:
                await _cleanup(emails, prof_ids)


# ===========================================================================
# 2. Single-Use WebSocket Ticket Infrastructure
# ===========================================================================
class TestWebSocketTicketInfrastructure:
    @pytest.mark.asyncio
    async def test_ticket_issuance_consumption_binding_reuse_expiry_and_redis_down(
        self,
    ) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_pax, u_pax = await _register_and_login_user(
                client, prefix="m9t_pax", role="passenger"
            )
            tok_opax, u_opax = await _register_and_login_user(
                client, prefix="m9t_opax", role="passenger"
            )
            tok_drv, u_drv, p_drv = await _create_driver(
                client, prefix="m9t_drv", availability=DriverAvailabilityStatus.ON_TRIP
            )
            tok_off, u_off, p_off = await _create_driver(
                client, prefix="m9t_off", availability=DriverAvailabilityStatus.OFFLINE
            )
            emails.extend([u_pax.email, u_opax.email, u_drv.email, u_off.email])
            prof_ids.extend([p_drv.id, p_off.id])

            try:
                trip = await _create_trip(
                    passenger_id=u_pax.id,
                    driver_profile_id=p_drv.id,
                    status=TripStatus.IN_PROGRESS,
                )

                # 1. Unauthenticated / unauthorized ticket requests
                assert (
                    await client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                    )
                ).status_code == 401

                assert (
                    await client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                        headers=_headers(tok_opax),
                    )
                ).status_code == 403

                assert (
                    await client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "driver_location"},
                        headers=_headers(tok_pax),
                    )
                ).status_code == 403

                assert (
                    await client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "driver_location"},
                        headers=_headers(tok_off),
                    )
                ).status_code == 409

                # 2. Valid trip_tracking ticket issuance -> SHA-256 hash stored, raw ticket NOT stored
                r_tkt = await client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                    headers=_headers(tok_pax),
                )
                assert r_tkt.status_code == 201, r_tkt.text
                tkt_data = r_tkt.json()
                raw_ticket = tkt_data["ticket"]
                assert tkt_data["expires_in"] == settings.TRACKING_WS_TICKET_TTL_SECONDS
                assert tkt_data["purpose"] == "trip_tracking"
                assert tkt_data["trip_id"] == str(trip.id)

                redis_client = await get_redis_client()
                assert redis_client is not None
                assert await redis_client.get(ws_ticket_redis_key(raw_ticket)) is None
                hashed_val = await redis_client.get(
                    ws_ticket_redis_key(hash_ws_ticket(raw_ticket))
                )
                assert hashed_val is not None
                assert raw_ticket not in hashed_val

                # 3. Single-use GETDEL consumption succeeds once, then fails on reuse
                async with async_session_factory() as session:
                    svc = WsTicketService(session)
                    claims = await svc.consume_ticket(
                        raw_ticket=raw_ticket,
                        expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                        expected_trip_id=trip.id,
                    )
                    assert claims.user_id == u_pax.id
                    assert claims.trip_id == trip.id

                    with pytest.raises(WsTicketInvalidError):
                        await svc.consume_ticket(
                            raw_ticket=raw_ticket,
                            expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                            expected_trip_id=trip.id,
                        )

                # 4. Purpose mismatch & trip binding mismatch
                r_drv_tkt = await client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "driver_location"},
                    headers=_headers(tok_drv),
                )
                assert r_drv_tkt.status_code == 201
                drv_ticket = r_drv_tkt.json()["ticket"]

                async with async_session_factory() as session:
                    svc = WsTicketService(session)
                    with pytest.raises(WsTicketMismatchError):
                        await svc.consume_ticket(
                            raw_ticket=drv_ticket,
                            expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                            expected_trip_id=trip.id,
                        )

                r_trip_tkt2 = await client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                    headers=_headers(tok_pax),
                )
                assert r_trip_tkt2.status_code == 201
                async with async_session_factory() as session:
                    svc = WsTicketService(session)
                    with pytest.raises(WsTicketMismatchError):
                        await svc.consume_ticket(
                            raw_ticket=r_trip_tkt2.json()["ticket"],
                            expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                            expected_trip_id=uuid.uuid4(),
                        )

                # 5. Ticket expiration (1-second TTL)
                with patch.object(settings, "TRACKING_WS_TICKET_TTL_SECONDS", 1):
                    r_exp = await client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                        headers=_headers(tok_pax),
                    )
                    assert r_exp.status_code == 201
                    exp_ticket = r_exp.json()["ticket"]
                await asyncio.sleep(1.25)
                async with async_session_factory() as session:
                    with pytest.raises(WsTicketInvalidError):
                        await WsTicketService(session).consume_ticket(
                            raw_ticket=exp_ticket,
                            expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                            expected_trip_id=trip.id,
                        )

                # 6. Redis failure during ticket issuance (503) & consumption (never bypass auth)
                with patch(
                    "app.core.redis.get_redis_client",
                    new=AsyncMock(return_value=None),
                ):
                    r_503 = await client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                        headers=_headers(tok_pax),
                    )
                    assert r_503.status_code == 503

                    async with async_session_factory() as session:
                        with pytest.raises(WsTicketServiceUnavailableError):
                            await WsTicketService(session).consume_ticket(
                                raw_ticket="a_valid_looking_opaque_ticket_12345",
                                expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                                expected_trip_id=trip.id,
                            )

                # 7. Deactivated user fails revalidation on consumption
                r_deact = await client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                    headers=_headers(tok_pax),
                )
                assert r_deact.status_code == 201
                async with async_session_factory() as session:
                    async with session.begin():
                        db_u = (
                            await session.execute(select(User).where(User.id == u_pax.id))
                        ).scalar_one()
                        db_u.is_active = False

                async with async_session_factory() as session:
                    with pytest.raises(WsTicketUnauthorizedError):
                        await WsTicketService(session).consume_ticket(
                            raw_ticket=r_deact.json()["ticket"],
                            expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                            expected_trip_id=trip.id,
                        )

                # 8. Concurrent ticket consumption: exactly one consumer succeeds
                r_conc = await client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "driver_location"},
                    headers=_headers(tok_drv),
                )
                assert r_conc.status_code == 201
                conc_ticket = r_conc.json()["ticket"]

                async def _try_consume():
                    async with async_session_factory() as s:
                        return await WsTicketService(s).consume_ticket(
                            raw_ticket=conc_ticket,
                            expected_purpose=WsTicketPurpose.DRIVER_LOCATION,
                        )

                conc_res = await asyncio.gather(
                    _try_consume(), _try_consume(), return_exceptions=True
                )
                succ_claims = [r for r in conc_res if not isinstance(r, Exception)]
                err_claims = [r for r in conc_res if isinstance(r, Exception)]
                assert len(succ_claims) == 1
                assert len(err_claims) == 1
                assert isinstance(err_claims[0], WsTicketInvalidError)

                # 9. Driver deactivation deletes driver:location:{id} from Redis
                r_put_drv = await client.put(
                    "/api/v1/drivers/me/location",
                    json={"latitude": 37.7760, "longitude": -122.4180},
                    headers=_headers(tok_drv),
                )
                assert r_put_drv.status_code == 200
                assert await redis_client.hgetall(driver_location_redis_key(p_drv.id)) != {}

                r_deact_drv = await client.post(
                    "/api/v1/users/me/deactivate",
                    json={"confirm": True},
                    headers=_headers(tok_drv),
                )
                assert r_deact_drv.status_code == 200, r_deact_drv.text
                assert await redis_client.hgetall(driver_location_redis_key(p_drv.id)) == {}
            finally:
                await _cleanup(emails, prof_ids)
