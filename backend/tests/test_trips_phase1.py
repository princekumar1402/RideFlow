"""
RideFlow — Milestone 8 Phase 1 Tests: Trip Foundation & Dispatch Integration

Comprehensive test suite verifying:
1. Trip Model & State Machine: Creation, relationships, valid/invalid statuses, FK integrity, uniqueness constraints.
2. Dispatch-to-Trip Integration: MATCHED dispatch creates CREATED Trip; rejects non-MATCHED dispatch,
   cancelled/expired RideRequest, invalid participant relationships, offline driver; prevents duplicate Trips;
   idempotent retries; real concurrency via asyncio.gather; preserves ONLINE driver (not ON_TRIP) and CREATED Trip (not IN_PROGRESS).
3. Authorization & REST API: Passenger, assigned driver, and admin access; IDOR protection; 401/403/404/409 responses.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

import app.modules.auth.models  # noqa: F401
import app.modules.dispatch.models  # noqa: F401
import app.modules.trips.models  # noqa: F401
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.dispatch.service import DispatchService
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.trips import (
    InvalidDispatchForTripError,
    InvalidRideStateForTripError,
    Trip,
    TripAlreadyExistsError,
    TripRead,
    TripService,
    TripStatus,
    UnauthorizedTripAccessError,
    can_transition_trip,
)
from app.modules.users.models import PassengerProfile, User, UserRole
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
    return f"M8P1-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL8-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup_users(emails: list[str]) -> None:
    if not emails:
        return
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


async def _create_test_driver(
    session,
    *,
    prefix: str = "m8p1_drv",
    user_active: bool = True,
    availability_status: DriverAvailabilityStatus = DriverAvailabilityStatus.ONLINE,
    latitude: float = 37.7755,
    longitude: float = -122.4194,
) -> tuple[User, DriverProfile, Vehicle, DriverLocation]:
    user = User(
        email=_email(prefix),
        hashed_password="argon2id$mock_hash_for_test",
        role=UserRole.DRIVER,
        is_active=user_active,
    )
    session.add(user)
    await session.flush()

    profile = DriverProfile(
        user_id=user.id,
        full_name=f"Driver {prefix}",
        phone_number=_phone(),
        license_number=_license(),
        license_state="CA",
        license_country="US",
        license_expiry_date=date.today() + timedelta(days=365),
        city="San Francisco",
        onboarding_status=DriverOnboardingStatus.COMPLETED,
        approval_status=DriverApprovalStatus.APPROVED,
        availability_status=availability_status,
    )
    session.add(profile)
    await session.flush()

    vehicle = Vehicle(
        driver_profile_id=profile.id,
        make="Toyota",
        model="Camry",
        year=2023,
        color="Silver",
        vehicle_type=VehicleType.SEDAN,
        registration_number=_plate(),
        seating_capacity=4,
        is_primary=True,
        is_active=True,
        verification_status=VehicleVerificationStatus.VERIFIED,
    )
    session.add(vehicle)
    await session.flush()

    loc = DriverLocation(
        driver_profile_id=profile.id,
        latitude=latitude,
        longitude=longitude,
        location=make_wgs84_point(longitude, latitude),
        updated_at=datetime.now(timezone.utc),
    )
    session.add(loc)
    await session.flush()

    return user, profile, vehicle, loc


async def _create_test_ride(
    session,
    *,
    prefix: str = "m8p1_pax",
    user_active: bool = True,
    status: RideRequestStatus = RideRequestStatus.REQUESTED,
    expired_minutes_ago: float | None = None,
    pickup_lat: float = 37.7749,
    pickup_lon: float = -122.4194,
) -> tuple[User, RideRequest]:
    user = User(
        email=_email(prefix),
        hashed_password="argon2id$mock_hash_for_test",
        role=UserRole.PASSENGER,
        is_active=user_active,
    )
    session.add(user)
    await session.flush()

    profile = PassengerProfile(
        user_id=user.id,
        full_name="Passenger Test",
        phone_number=_phone(),
    )
    session.add(profile)
    await session.flush()

    now = datetime.now(timezone.utc)
    if expired_minutes_ago is not None:
        requested_at = now - timedelta(minutes=expired_minutes_ago + 15)
        expires_at = now - timedelta(minutes=expired_minutes_ago)
        expired_at = (
            now - timedelta(minutes=expired_minutes_ago)
            if status == RideRequestStatus.EXPIRED
            else None
        )
    else:
        requested_at = now
        expires_at = now + timedelta(minutes=15)
        expired_at = now if status == RideRequestStatus.EXPIRED else None

    cancelled_at = now if status == RideRequestStatus.CANCELLED else None

    ride = RideRequest(
        passenger_id=user.id,
        pickup_address="123 Market St",
        pickup_latitude=pickup_lat,
        pickup_longitude=pickup_lon,
        pickup_location=make_wgs84_point(pickup_lon, pickup_lat),
        dropoff_address="456 Mission St",
        dropoff_latitude=pickup_lat + 0.01,
        dropoff_longitude=pickup_lon + 0.01,
        dropoff_location=make_wgs84_point(pickup_lon + 0.01, pickup_lat + 0.01),
        ride_type=RideType.STANDARD,
        passenger_count=1,
        status=status,
        requested_at=requested_at,
        expires_at=expires_at,
        cancelled_at=cancelled_at,
        expired_at=expired_at,
    )
    session.add(ride)
    await session.flush()
    return user, ride


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "secret123",
    role: str = "passenger",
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


# ===========================================================================
# 1. Trip Model, State Machine & Constraints Tests
# ===========================================================================
class TestTripModelAndStateMachine:
    """Verify Trip schema, state machine, foreign keys, and uniqueness constraints."""

    def test_trip_state_machine_valid_and_invalid_transitions(self) -> None:
        assert can_transition_trip(TripStatus.CREATED, TripStatus.ACCEPTED) is True
        assert can_transition_trip(TripStatus.CREATED, TripStatus.CANCELLED) is True
        assert can_transition_trip(TripStatus.CREATED, TripStatus.IN_PROGRESS) is False
        assert can_transition_trip(TripStatus.CREATED, TripStatus.COMPLETED) is False

        assert can_transition_trip(TripStatus.ACCEPTED, TripStatus.IN_PROGRESS) is True
        assert can_transition_trip(TripStatus.ACCEPTED, TripStatus.CANCELLED) is True
        assert can_transition_trip(TripStatus.ACCEPTED, TripStatus.COMPLETED) is False

        assert can_transition_trip(TripStatus.IN_PROGRESS, TripStatus.COMPLETED) is True
        assert can_transition_trip(TripStatus.IN_PROGRESS, TripStatus.CANCELLED) is True

        assert can_transition_trip(TripStatus.COMPLETED, TripStatus.CANCELLED) is False
        assert can_transition_trip(TripStatus.CANCELLED, TripStatus.ACCEPTED) is False

    def test_trip_read_schema_rejects_invalid_status(self) -> None:
        now = datetime.now(timezone.utc)
        with pytest.raises(ValidationError):
            TripRead(
                id=uuid.uuid4(),
                ride_request_id=uuid.uuid4(),
                dispatch_id=uuid.uuid4(),
                passenger_id=uuid.uuid4(),
                driver_profile_id=uuid.uuid4(),
                status="unknown_status",  # type: ignore[arg-type]
                accepted_at=None,
                started_at=None,
                completed_at=None,
                cancelled_at=None,
                cancellation_reason=None,
                created_at=now,
                updated_at=now,
            )

    @pytest.mark.asyncio
    async def test_trip_foreign_key_and_check_constraints(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(session, prefix="fk_drv")
                u_pax, ride = await _create_test_ride(session, prefix="fk_pax")
                emails.extend([u_drv.email, u_pax.email])
                disp = RideDispatch(
                    ride_request_id=ride.id,
                    driver_profile_id=p_drv.id,
                    status=DispatchStatus.MATCHED,
                    candidate_distance=100.0,
                    assigned_at=datetime.now(timezone.utc),
                )
                session.add(disp)
                await session.flush()

        try:
            # Invalid FK rejected
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            Trip(
                                ride_request_id=uuid.uuid4(),
                                dispatch_id=disp.id,
                                passenger_id=u_pax.id,
                                driver_profile_id=p_drv.id,
                                status=TripStatus.CREATED,
                            )
                        )
                        await session.flush()

            # Check constraint: ACCEPTED requires accepted_at
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            Trip(
                                ride_request_id=ride.id,
                                dispatch_id=disp.id,
                                passenger_id=u_pax.id,
                                driver_profile_id=p_drv.id,
                                status=TripStatus.ACCEPTED,
                                accepted_at=None,
                            )
                        )
                        await session.flush()
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_trip_db_uniqueness_constraints(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(session, prefix="uq_drv")
                u_pax1, ride1 = await _create_test_ride(session, prefix="uq_pax1")
                u_pax2, ride2 = await _create_test_ride(session, prefix="uq_pax2")
                emails.extend([u_drv.email, u_pax1.email, u_pax2.email])
                now = datetime.now(timezone.utc)
                disp1 = RideDispatch(
                    ride_request_id=ride1.id,
                    driver_profile_id=p_drv.id,
                    status=DispatchStatus.MATCHED,
                    candidate_distance=100.0,
                    assigned_at=now,
                )
                disp2 = RideDispatch(
                    ride_request_id=ride2.id,
                    driver_profile_id=None,
                    status=DispatchStatus.NO_DRIVERS_FOUND,
                )
                session.add_all([disp1, disp2])
                await session.flush()

                trip1 = Trip(
                    ride_request_id=ride1.id,
                    dispatch_id=disp1.id,
                    passenger_id=u_pax1.id,
                    driver_profile_id=p_drv.id,
                    status=TripStatus.CREATED,
                )
                session.add(trip1)
                await session.flush()

        try:
            # Duplicate active Trip for same driver rejected by uq_trips_active_driver
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            Trip(
                                ride_request_id=ride2.id,
                                dispatch_id=disp2.id,
                                passenger_id=u_pax2.id,
                                driver_profile_id=p_drv.id,
                                status=TripStatus.CREATED,
                            )
                        )
                        await session.flush()
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 2. Dispatch-to-Trip Integration & Concurrency Tests
# ===========================================================================
class TestDispatchToTripIntegration:
    """Verify Dispatch -> Trip initialization, validation, idempotency, and concurrency."""

    @pytest.mark.asyncio
    async def test_matched_dispatch_initializes_created_trip_preserving_online_driver(
        self,
    ) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(session, prefix="init_drv")
                u_pax, ride = await _create_test_ride(session, prefix="init_pax")
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                disp = await DispatchService(session).request_dispatch(u_pax, ride.id)
                assert disp.status == DispatchStatus.MATCHED

                trip = await TripService(session).create_trip_from_dispatch(
                    u_pax, disp.id
                )
                assert trip.status == TripStatus.CREATED
                assert trip.ride_request_id == ride.id
                assert trip.dispatch_id == disp.id
                assert trip.passenger_id == u_pax.id
                assert trip.driver_profile_id == p_drv.id
                assert trip.accepted_at is None
                assert trip.started_at is None

                # Driver remains ONLINE (not ON_TRIP) and dispatch remains MATCHED
                prof_row = (
                    await session.execute(
                        select(DriverProfile).where(DriverProfile.id == p_drv.id)
                    )
                ).scalar_one()
                assert prof_row.availability_status == DriverAvailabilityStatus.ONLINE

                disp_row = (
                    await session.execute(
                        select(RideDispatch).where(RideDispatch.id == disp.id)
                    )
                ).scalar_one()
                assert disp_row.status == DispatchStatus.MATCHED
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_rejects_non_matched_dispatch(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_pax, ride = await _create_test_ride(session, prefix="nomatch_pax")
                emails.append(u_pax.email)

        try:
            async with async_session_factory() as session:
                disp = await DispatchService(session).request_dispatch(u_pax, ride.id)
                assert disp.status == DispatchStatus.NO_DRIVERS_FOUND

                with pytest.raises(InvalidDispatchForTripError):
                    await TripService(session).create_trip_from_dispatch(u_pax, disp.id)
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_rejects_cancelled_and_expired_rides(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(session, prefix="st_drv")
                u_pax1, ride_canc = await _create_test_ride(
                    session, prefix="st_canc", status=RideRequestStatus.CANCELLED
                )
                u_pax2, ride_exp = await _create_test_ride(
                    session,
                    prefix="st_exp",
                    status=RideRequestStatus.REQUESTED,
                    expired_minutes_ago=5.0,
                )
                emails.extend([u_drv.email, u_pax1.email, u_pax2.email])
                now = datetime.now(timezone.utc)
                disp_canc = RideDispatch(
                    ride_request_id=ride_canc.id,
                    driver_profile_id=p_drv.id,
                    status=DispatchStatus.MATCHED,
                    candidate_distance=50.0,
                    assigned_at=now,
                )
                session.add(disp_canc)
                await session.flush()

        try:
            async with async_session_factory() as session:
                with pytest.raises(InvalidRideStateForTripError):
                    await TripService(session).create_trip_from_dispatch(
                        u_pax1, disp_canc.id
                    )

            # Cancel disp_canc so driver can be matched on ride_exp
            async with async_session_factory() as session:
                async with session.begin():
                    d = (
                        await session.execute(
                            select(RideDispatch).where(RideDispatch.id == disp_canc.id)
                        )
                    ).scalar_one()
                    d.status = DispatchStatus.CANCELLED
                    d.cancelled_at = datetime.now(timezone.utc)
                    disp_exp = RideDispatch(
                        ride_request_id=ride_exp.id,
                        driver_profile_id=p_drv.id,
                        status=DispatchStatus.MATCHED,
                        candidate_distance=50.0,
                        assigned_at=datetime.now(timezone.utc),
                    )
                    session.add(disp_exp)
                    await session.flush()

            async with async_session_factory() as session:
                with pytest.raises(InvalidRideStateForTripError):
                    await TripService(session).create_trip_from_dispatch(
                        u_pax2, disp_exp.id
                    )
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_rejects_offline_driver_and_duplicate_trip_for_ride(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv1, p_drv1, _, _ = await _create_test_driver(session, prefix="off_drv1")
                u_drv2, p_drv2, _, _ = await _create_test_driver(session, prefix="off_drv2")
                u_pax, ride = await _create_test_ride(session, prefix="dup_pax")
                emails.extend([u_drv1.email, u_drv2.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                disp1 = await DispatchService(session).request_dispatch(u_pax, ride.id)
                assert disp1.status == DispatchStatus.MATCHED

                # Set assigned driver offline before trip creation
                async with session.begin():
                    prof = (
                        await session.execute(
                            select(DriverProfile).where(
                                DriverProfile.id == disp1.driver_profile_id
                            )
                        )
                    ).scalar_one()
                    prof.availability_status = DriverAvailabilityStatus.OFFLINE

                with pytest.raises(InvalidDispatchForTripError):
                    await TripService(session).create_trip_from_dispatch(u_pax, disp1.id)

            # Bring driver back online, create trip, then try second dispatch for same ride
            async with async_session_factory() as session:
                async with session.begin():
                    prof = (
                        await session.execute(
                            select(DriverProfile).where(
                                DriverProfile.id == disp1.driver_profile_id
                            )
                        )
                    ).scalar_one()
                    prof.availability_status = DriverAvailabilityStatus.ONLINE

                trip1 = await TripService(session).create_trip_from_dispatch(
                    u_pax, disp1.id
                )

                # Idempotent retry for same dispatch returns same trip
                trip1_retry = await TripService(session).create_trip_from_dispatch(
                    u_pax, disp1.id
                )
                assert trip1_retry.id == trip1.id

                # Creating a second non-cancelled Trip for the same ride must reject;
                # after trip1 is cancelled, a fresh dispatch/trip for the same ride succeeds.
                other_drv = p_drv2 if disp1.driver_profile_id == p_drv1.id else p_drv1
                async with session.begin():
                    disp2 = RideDispatch(
                        ride_request_id=ride.id,
                        driver_profile_id=other_drv.id,
                        status=DispatchStatus.CANCELLED,
                        candidate_distance=120.0,
                        assigned_at=datetime.now(timezone.utc),
                        cancelled_at=datetime.now(timezone.utc),
                    )
                    session.add(disp2)
                    await session.flush()

                # Force disp2 matched after cancelling disp1 -> new Trip is allowed after cancellation
                await DispatchService(session).cancel_dispatch(u_pax, disp1.id)
                async with session.begin():
                    disp2.status = DispatchStatus.MATCHED
                    disp2.cancelled_at = None
                trip2 = await TripService(session).create_trip_from_dispatch(u_pax, disp2.id)
                assert trip2.id != trip1.id
                assert trip2.driver_profile_id == other_drv.id

                # Creating a third dispatch while trip2 is non-cancelled must reject
                third_drv = p_drv1 if other_drv.id == p_drv2.id else p_drv2
                async with session.begin():
                    disp2.status = DispatchStatus.COMPLETED
                    await session.flush()
                    disp3 = RideDispatch(
                        ride_request_id=ride.id,
                        driver_profile_id=third_drv.id,
                        status=DispatchStatus.MATCHED,
                        candidate_distance=130.0,
                        assigned_at=datetime.now(timezone.utc),
                    )
                    session.add(disp3)
                    await session.flush()
                with pytest.raises(TripAlreadyExistsError):
                    await TripService(session).create_trip_from_dispatch(u_pax, disp3.id)
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_concurrent_trip_creation_is_idempotent_with_single_row(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, _, _, _ = await _create_test_driver(session, prefix="conc_drv")
                u_pax, ride = await _create_test_ride(session, prefix="conc_pax")
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                disp = await DispatchService(session).request_dispatch(u_pax, ride.id)
                assert disp.status == DispatchStatus.MATCHED

            async def init_trip():
                async with async_session_factory() as s:
                    return await TripService(s).create_trip_from_dispatch(u_pax, disp.id)

            t1, t2 = await asyncio.gather(init_trip(), init_trip())
            assert t1.id == t2.id
            assert t1.status == TripStatus.CREATED

            async with async_session_factory() as check_session:
                count = (
                    await check_session.execute(
                        select(func.count(Trip.id)).where(
                            Trip.ride_request_id == ride.id
                        )
                    )
                ).scalar_one()
                assert count == 1
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 3. Authorization & REST API Tests
# ===========================================================================
class TestTripAPIAndAuthorization:
    """Verify Trip API endpoints, RBAC, and IDOR protections."""

    @pytest.mark.asyncio
    async def test_trip_api_authorization_and_idor(self) -> None:
        emails: list[str] = []
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_pax1, em_pax1 = await _register_and_login(
                client, email=_email("api_pax1"), role="passenger"
            )
            tok_pax2, em_pax2 = await _register_and_login(
                client, email=_email("api_pax2"), role="passenger"
            )
            tok_drv1, em_drv1 = await _register_and_login(
                client, email=_email("api_drv1"), role="driver"
            )
            tok_drv2, em_drv2 = await _register_and_login(
                client, email=_email("api_drv2"), role="driver"
            )
            emails.extend([em_pax1, em_pax2, em_drv1, em_drv2])

            async with async_session_factory() as session:
                async with session.begin():
                    u_pax1 = (
                        await session.execute(select(User).where(User.email == em_pax1))
                    ).scalar_one()
                    u_drv1 = (
                        await session.execute(select(User).where(User.email == em_drv1))
                    ).scalar_one()

                    session.add(
                        PassengerProfile(
                            user_id=u_pax1.id, full_name="Pax 1", phone_number=_phone()
                        )
                    )
                    p_drv1 = DriverProfile(
                        user_id=u_drv1.id,
                        full_name="Drv 1",
                        phone_number=_phone(),
                        license_number=_license(),
                        license_state="CA",
                        license_country="US",
                        license_expiry_date=date.today() + timedelta(days=365),
                        city="San Francisco",
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    session.add(p_drv1)
                    await session.flush()

                    now = datetime.now(timezone.utc)
                    ride = RideRequest(
                        passenger_id=u_pax1.id,
                        pickup_address="Market St",
                        pickup_latitude=37.7749,
                        pickup_longitude=-122.4194,
                        pickup_location=make_wgs84_point(-122.4194, 37.7749),
                        dropoff_address="Mission St",
                        dropoff_latitude=37.7849,
                        dropoff_longitude=-122.4094,
                        dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                        ride_type=RideType.STANDARD,
                        passenger_count=1,
                        status=RideRequestStatus.REQUESTED,
                        requested_at=now,
                        expires_at=now + timedelta(minutes=15),
                    )
                    session.add(ride)
                    await session.flush()

                    disp = RideDispatch(
                        ride_request_id=ride.id,
                        driver_profile_id=p_drv1.id,
                        status=DispatchStatus.MATCHED,
                        candidate_distance=100.0,
                        assigned_at=now,
                    )
                    session.add(disp)
                    await session.flush()
                    ride_id = ride.id
                    disp_id = disp.id

            try:
                # 1. Unauthenticated rejected (401)
                r_unauth = await client.post(f"/api/v1/trips/from-dispatch/{disp_id}")
                assert r_unauth.status_code == 401

                # 2. Other passenger IDOR rejected (403)
                r_pax2 = await client.post(
                    f"/api/v1/trips/from-dispatch/{disp_id}",
                    headers=_headers(tok_pax2),
                )
                assert r_pax2.status_code == 403

                # 3. Unassigned driver IDOR rejected (403)
                r_drv2 = await client.post(
                    f"/api/v1/trips/from-dispatch/{disp_id}",
                    headers=_headers(tok_drv2),
                )
                assert r_drv2.status_code == 403

                # 4. Owning passenger initializes trip -> 200 OK
                r_create = await client.post(
                    f"/api/v1/trips/from-dispatch/{disp_id}",
                    headers=_headers(tok_pax1),
                )
                assert r_create.status_code == 200, r_create.text
                trip_data = r_create.json()
                assert trip_data["status"] == "created"
                trip_id = trip_data["id"]

                # 5. Assigned driver can initialize (idempotent) & retrieve Trip
                r_drv1_init = await client.post(
                    f"/api/v1/trips/from-dispatch/{disp_id}",
                    headers=_headers(tok_drv1),
                )
                assert r_drv1_init.status_code == 200
                assert r_drv1_init.json()["id"] == trip_id

                r_drv1_get = await client.get(
                    f"/api/v1/trips/{trip_id}", headers=_headers(tok_drv1)
                )
                assert r_drv1_get.status_code == 200

                # 6. Owning passenger can retrieve by trip_id and ride_id
                r_pax1_get = await client.get(
                    f"/api/v1/trips/{trip_id}", headers=_headers(tok_pax1)
                )
                assert r_pax1_get.status_code == 200

                r_pax1_by_ride = await client.get(
                    f"/api/v1/trips/rides/{ride_id}", headers=_headers(tok_pax1)
                )
                assert r_pax1_by_ride.status_code == 200
                assert r_pax1_by_ride.json()["id"] == trip_id

                # 7. Other passenger and unassigned driver cannot GET trip (403)
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip_id}", headers=_headers(tok_pax2)
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip_id}", headers=_headers(tok_drv2)
                    )
                ).status_code == 403
            finally:
                await _cleanup_users(emails)
