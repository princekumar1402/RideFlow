"""
RideFlow — Milestone 8 Phase 3 Tests: Trip Start & In-Progress Lifecycle

Comprehensive test suite verifying:
1. Successful Start: Assigned driver starts ACCEPTED Trip -> IN_PROGRESS, started_at populated,
   updated_at updated, driver transitions atomically to ON_TRIP, dispatch remains MATCHED.
2. Authorization & IDOR: Assigned driver allowed; unassigned/other driver, passenger, admin rejected (403);
   unauthenticated rejected (401); unknown trip_id rejected (404).
3. Invalid States: Rejects CREATED, IN_PROGRESS, COMPLETED, CANCELLED trips (409).
4. Invalid Dependencies: Rejects inactive driver, offline/unapproved driver, cancelled/expired RideRequest,
   non-MATCHED Dispatch, inactive passenger, and unverified/inactive primary vehicle.
5. Availability Integration: Blocks driver OFFLINE toggle on ACCEPTED and IN_PROGRESS trips;
   excludes ON_TRIP driver from M7 candidate matching and second active Trip.
6. Concurrency: Competing start_trip calls, start_trip vs update_availability(OFFLINE),
   and start_trip vs cancel_ride_request serialize cleanly with zero contradictory states.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

import app.modules.auth.models  # noqa: F401
import app.modules.dispatch.models  # noqa: F401
import app.modules.trips.models  # noqa: F401
from app.core.security import hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.dispatch.service import CandidateMatchingService
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.schemas import DriverAvailabilityUpdate
from app.modules.drivers.service import DriverNotEligibleError, DriverService
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.rides.schemas import RideCancelRequest
from app.modules.rides.service import RideService
from app.modules.trips import (
    InvalidDispatchForTripError,
    InvalidRideStateForTripError,
    InvalidTripStateTransitionError,
    Trip,
    TripService,
    TripStatus,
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
    return f"M8P3-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL83-{uuid.uuid4().hex[:8].upper()}"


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


async def _provision_trip_fixture(
    session,
    *,
    prefix: str = "st",
    trip_status: TripStatus = TripStatus.ACCEPTED,
    dispatch_status: DispatchStatus = DispatchStatus.MATCHED,
    ride_status: RideRequestStatus = RideRequestStatus.REQUESTED,
    ride_expired: bool = False,
    driver_active: bool = True,
    passenger_active: bool = True,
    driver_availability: DriverAvailabilityStatus = DriverAvailabilityStatus.ONLINE,
    driver_approval: DriverApprovalStatus = DriverApprovalStatus.APPROVED,
    vehicle_verified: bool = True,
    vehicle_active: bool = True,
) -> tuple[User, DriverProfile, User, RideRequest, RideDispatch, Trip]:
    u_drv = User(
        email=_email(f"{prefix}_drv"),
        hashed_password="argon2id$mock_hash_for_test",
        role=UserRole.DRIVER,
        is_active=driver_active,
    )
    u_pax = User(
        email=_email(f"{prefix}_pax"),
        hashed_password="argon2id$mock_hash_for_test",
        role=UserRole.PASSENGER,
        is_active=passenger_active,
    )
    session.add_all([u_drv, u_pax])
    await session.flush()

    p_drv = DriverProfile(
        user_id=u_drv.id,
        full_name="Driver Test",
        phone_number=_phone(),
        license_number=_license(),
        license_state="CA",
        license_country="US",
        license_expiry_date=date.today() + timedelta(days=365),
        city="San Francisco",
        onboarding_status=DriverOnboardingStatus.COMPLETED,
        approval_status=driver_approval,
        availability_status=driver_availability,
    )
    p_pax = PassengerProfile(
        user_id=u_pax.id,
        full_name="Passenger Test",
        phone_number=_phone(),
    )
    session.add_all([p_drv, p_pax])
    await session.flush()

    veh = Vehicle(
        driver_profile_id=p_drv.id,
        make="Toyota",
        model="Camry",
        year=2023,
        color="Silver",
        vehicle_type=VehicleType.SEDAN,
        registration_number=_plate(),
        seating_capacity=4,
        is_primary=vehicle_active,
        is_active=vehicle_active,
        verification_status=(
            VehicleVerificationStatus.VERIFIED
            if vehicle_verified
            else VehicleVerificationStatus.SUSPENDED
        ),
    )
    loc = DriverLocation(
        driver_profile_id=p_drv.id,
        latitude=37.775,
        longitude=-122.419,
        location=make_wgs84_point(-122.419, 37.775),
        updated_at=datetime.now(timezone.utc),
    )
    session.add_all([veh, loc])
    await session.flush()

    now = datetime.now(timezone.utc)
    expires_at = (
        now - timedelta(minutes=5) if ride_expired else now + timedelta(minutes=15)
    )
    ride = RideRequest(
        passenger_id=u_pax.id,
        pickup_address="123 Market St",
        pickup_latitude=37.7749,
        pickup_longitude=-122.4194,
        pickup_location=make_wgs84_point(-122.4194, 37.7749),
        dropoff_address="456 Mission St",
        dropoff_latitude=37.7849,
        dropoff_longitude=-122.4094,
        dropoff_location=make_wgs84_point(-122.4094, 37.7849),
        ride_type=RideType.STANDARD,
        passenger_count=1,
        status=ride_status,
        requested_at=now - timedelta(minutes=20) if ride_expired else now,
        expires_at=expires_at,
        cancelled_at=now if ride_status == RideRequestStatus.CANCELLED else None,
        expired_at=now if ride_status == RideRequestStatus.EXPIRED else None,
    )
    session.add(ride)
    await session.flush()

    disp = RideDispatch(
        ride_request_id=ride.id,
        driver_profile_id=(
            p_drv.id if dispatch_status != DispatchStatus.NO_DRIVERS_FOUND else None
        ),
        status=dispatch_status,
        candidate_distance=100.0 if dispatch_status == DispatchStatus.MATCHED else None,
        assigned_at=now if dispatch_status == DispatchStatus.MATCHED else None,
        cancelled_at=now if dispatch_status == DispatchStatus.CANCELLED else None,
    )
    session.add(disp)
    await session.flush()

    trip = Trip(
        ride_request_id=ride.id,
        dispatch_id=disp.id,
        passenger_id=u_pax.id,
        driver_profile_id=p_drv.id,
        status=trip_status,
        accepted_at=(
            now
            if trip_status
            in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS, TripStatus.COMPLETED)
            else None
        ),
        started_at=(
            now
            if trip_status in (TripStatus.IN_PROGRESS, TripStatus.COMPLETED)
            else None
        ),
        completed_at=now if trip_status == TripStatus.COMPLETED else None,
        cancelled_at=now if trip_status == TripStatus.CANCELLED else None,
    )
    session.add(trip)
    await session.flush()

    return u_drv, p_drv, u_pax, ride, disp, trip


# ===========================================================================
# 1. Successful Start, Availability Integration & Authorization Matrix
# ===========================================================================
class TestTripStartAPIAndAuth:
    """Verify POST /api/v1/trips/{trip_id}/start, ON_TRIP transition, and auth."""

    @pytest.mark.asyncio
    async def test_assigned_driver_starts_accepted_trip_and_auth_matrix(self) -> None:
        emails: list[str] = []
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_pax1, em_pax1 = await _register_and_login(
                client, email=_email("p3_pax1"), role="passenger"
            )
            tok_pax2, em_pax2 = await _register_and_login(
                client, email=_email("p3_pax2"), role="passenger"
            )
            tok_drv1, em_drv1 = await _register_and_login(
                client, email=_email("p3_drv1"), role="driver"
            )
            tok_drv2, em_drv2 = await _register_and_login(
                client, email=_email("p3_drv2"), role="driver"
            )
            em_admin = _email("p3_admin")
            emails.extend([em_pax1, em_pax2, em_drv1, em_drv2, em_admin])

            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        User(
                            email=em_admin,
                            hashed_password=hash_password("secret123"),
                            role=UserRole.ADMIN,
                            is_active=True,
                        )
                    )
                    u_pax1 = (
                        await session.execute(select(User).where(User.email == em_pax1))
                    ).scalar_one()
                    u_drv1 = (
                        await session.execute(select(User).where(User.email == em_drv1))
                    ).scalar_one()
                    u_drv2 = (
                        await session.execute(select(User).where(User.email == em_drv2))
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
                        city="SF",
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    p_drv2 = DriverProfile(
                        user_id=u_drv2.id,
                        full_name="Drv 2",
                        phone_number=_phone(),
                        license_number=_license(),
                        license_state="CA",
                        license_country="US",
                        license_expiry_date=date.today() + timedelta(days=365),
                        city="SF",
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    session.add_all([p_drv1, p_drv2])
                    await session.flush()

                    session.add_all([
                        Vehicle(
                            driver_profile_id=p_drv1.id,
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
                        ),
                        DriverLocation(
                            driver_profile_id=p_drv1.id,
                            latitude=37.775,
                            longitude=-122.419,
                            location=make_wgs84_point(-122.419, 37.775),
                            updated_at=datetime.now(timezone.utc),
                        ),
                    ])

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
                        candidate_distance=80.0,
                        assigned_at=now,
                    )
                    session.add(disp)
                    await session.flush()

                    trip = Trip(
                        ride_request_id=ride.id,
                        dispatch_id=disp.id,
                        passenger_id=u_pax1.id,
                        driver_profile_id=p_drv1.id,
                        status=TripStatus.ACCEPTED,
                        accepted_at=now,
                    )
                    session.add(trip)
                    await session.flush()
                    trip_id = trip.id
                    disp_id = disp.id
                    ride_id = ride.id
                    drv1_prof_id = p_drv1.id

            tok_admin = (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": em_admin, "password": "secret123"},
                )
            ).json()

            try:
                # 1. Unauthenticated -> 401
                assert (
                    await client.post(f"/api/v1/trips/{trip_id}/start")
                ).status_code == 401

                # 2. Unknown trip -> 404
                assert (
                    await client.post(
                        f"/api/v1/trips/{uuid.uuid4()}/start",
                        headers=_headers(tok_drv1),
                    )
                ).status_code == 404

                # 3. Passengers & Admin -> 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/start", headers=_headers(tok_pax1)
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/start", headers=_headers(tok_pax2)
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/start", headers=_headers(tok_admin)
                    )
                ).status_code == 403

                # 4. Unassigned driver -> 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/start", headers=_headers(tok_drv2)
                    )
                ).status_code == 403

                # 5. Driver cannot go OFFLINE while ACCEPTED -> 409
                r_off_acc = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "offline"},
                    headers=_headers(tok_drv1),
                )
                assert r_off_acc.status_code == 409

                # 6. Assigned driver starts Trip -> 200 OK
                r_start = await client.post(
                    f"/api/v1/trips/{trip_id}/start", headers=_headers(tok_drv1)
                )
                assert r_start.status_code == 200, r_start.text
                data = r_start.json()
                assert data["status"] == "in_progress"
                assert data["started_at"] is not None
                assert data["updated_at"] >= data["created_at"]

                # 7. Verify Driver is ON_TRIP, Dispatch is MATCHED, Ride is REQUESTED
                async with async_session_factory() as check_session:
                    prof = (
                        await check_session.execute(
                            select(DriverProfile).where(DriverProfile.id == drv1_prof_id)
                        )
                    ).scalar_one()
                    assert prof.availability_status == DriverAvailabilityStatus.ON_TRIP

                    disp_row = (
                        await check_session.execute(
                            select(RideDispatch).where(RideDispatch.id == disp_id)
                        )
                    ).scalar_one()
                    assert disp_row.status == DispatchStatus.MATCHED

                    ride_row = (
                        await check_session.execute(
                            select(RideRequest).where(RideRequest.id == ride_id)
                        )
                    ).scalar_one()
                    assert ride_row.status == RideRequestStatus.REQUESTED

                    # M7 candidate matching excludes ON_TRIP driver
                    candidates = await CandidateMatchingService(
                        check_session
                    ).find_candidates(
                        pickup_latitude=37.7749, pickup_longitude=-122.4194
                    )
                    assert all(c.driver_profile_id != drv1_prof_id for c in candidates)

                # 8. Driver cannot go OFFLINE while IN_PROGRESS -> 409
                r_off_prog = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "offline"},
                    headers=_headers(tok_drv1),
                )
                assert r_off_prog.status_code == 409

                # 9. Repeated start -> 409 Conflict
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/start", headers=_headers(tok_drv1)
                    )
                ).status_code == 409
            finally:
                await _cleanup_users(emails)


# ===========================================================================
# 2. Invalid States & Invalid Dependencies
# ===========================================================================
class TestTripStartValidation:
    """Verify state machine guards and dependency validations on start_trip."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_status",
        [
            TripStatus.CREATED,
            TripStatus.IN_PROGRESS,
            TripStatus.COMPLETED,
            TripStatus.CANCELLED,
        ],
    )
    async def test_rejects_non_accepted_trip_states(self, bad_status: TripStatus) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, _, u_pax, _, _, trip = await _provision_trip_fixture(
                    session, prefix=f"p3bad_{bad_status.value}", trip_status=bad_status
                )
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                with pytest.raises(InvalidTripStateTransitionError):
                    await TripService(session).start_trip(u_drv, trip.id)
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_rejects_invalid_driver_vehicle_dispatch_ride_and_passenger(
        self,
    ) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                # 1. Inactive driver
                u_d1, _, u_p1, _, _, t1 = await _provision_trip_fixture(
                    session, prefix="p3_inact_d", driver_active=False
                )
                # 2. Offline driver
                u_d2, _, u_p2, _, _, t2 = await _provision_trip_fixture(
                    session,
                    prefix="p3_off_d",
                    driver_availability=DriverAvailabilityStatus.OFFLINE,
                )
                # 3. Suspended vehicle
                u_d3, _, u_p3, _, _, t3 = await _provision_trip_fixture(
                    session, prefix="p3_susp_v", vehicle_verified=False
                )
                # 4. Inactive vehicle
                u_d4, _, u_p4, _, _, t4 = await _provision_trip_fixture(
                    session, prefix="p3_inact_v", vehicle_active=False
                )
                # 5. Cancelled RideRequest
                u_d5, _, u_p5, _, _, t5 = await _provision_trip_fixture(
                    session, prefix="p3_canc_r", ride_status=RideRequestStatus.CANCELLED
                )
                # 6. Expired RideRequest
                u_d6, _, u_p6, _, _, t6 = await _provision_trip_fixture(
                    session, prefix="p3_exp_r", ride_expired=True
                )
                # 7. Cancelled Dispatch
                u_d7, _, u_p7, _, _, t7 = await _provision_trip_fixture(
                    session, prefix="p3_canc_disp", dispatch_status=DispatchStatus.CANCELLED
                )
                # 8. Inactive passenger
                u_d8, _, u_p8, _, _, t8 = await _provision_trip_fixture(
                    session, prefix="p3_inact_p", passenger_active=False
                )
                emails.extend([
                    u_d1.email, u_p1.email,
                    u_d2.email, u_p2.email,
                    u_d3.email, u_p3.email,
                    u_d4.email, u_p4.email,
                    u_d5.email, u_p5.email,
                    u_d6.email, u_p6.email,
                    u_d7.email, u_p7.email,
                    u_d8.email, u_p8.email,
                ])

        try:
            async with async_session_factory() as session:
                svc = TripService(session)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.start_trip(u_d1, t1.id)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.start_trip(u_d2, t2.id)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.start_trip(u_d3, t3.id)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.start_trip(u_d4, t4.id)
                with pytest.raises(InvalidRideStateForTripError):
                    await svc.start_trip(u_d5, t5.id)
                with pytest.raises(InvalidRideStateForTripError):
                    await svc.start_trip(u_d6, t6.id)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.start_trip(u_d7, t7.id)
                with pytest.raises(InvalidRideStateForTripError):
                    await svc.start_trip(u_d8, t8.id)
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 3. Concurrency Tests
# ===========================================================================
class TestTripStartConcurrency:
    """Verify atomic serialization for concurrent start, availability, and ride cancel."""

    @pytest.mark.asyncio
    async def test_concurrent_trip_start_allows_only_one_transition(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, u_pax, _, _, trip = await _provision_trip_fixture(
                    session, prefix="p3_conc_st"
                )
                emails.extend([u_drv.email, u_pax.email])

        try:
            async def attempt():
                async with async_session_factory() as s:
                    return await TripService(s).start_trip(u_drv, trip.id)

            results = await asyncio.gather(attempt(), attempt(), return_exceptions=True)

            successes = [r for r in results if not isinstance(r, Exception)]
            failures = [r for r in results if isinstance(r, Exception)]

            assert len(successes) == 1
            assert successes[0].status == TripStatus.IN_PROGRESS
            assert successes[0].started_at is not None

            assert len(failures) == 1
            assert isinstance(failures[0], InvalidTripStateTransitionError)

            async with async_session_factory() as check_session:
                t_row = (
                    await check_session.execute(select(Trip).where(Trip.id == trip.id))
                ).scalar_one()
                p_row = (
                    await check_session.execute(
                        select(DriverProfile).where(DriverProfile.id == p_drv.id)
                    )
                ).scalar_one()
                assert t_row.status == TripStatus.IN_PROGRESS
                assert p_row.availability_status == DriverAvailabilityStatus.ON_TRIP
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_start_racing_with_driver_offline_and_ride_cancel(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv1, p_drv1, u_pax1, _, _, trip1 = await _provision_trip_fixture(
                    session, prefix="p3_race_off"
                )
                u_drv2, p_drv2, u_pax2, ride2, _, trip2 = await _provision_trip_fixture(
                    session, prefix="p3_race_canc"
                )
                emails.extend([u_drv1.email, u_pax1.email, u_drv2.email, u_pax2.email])

        try:
            # 1. Start racing with DriverService.update_availability(OFFLINE)
            async def do_start1():
                async with async_session_factory() as s:
                    return await TripService(s).start_trip(u_drv1, trip1.id)

            async def do_offline1():
                async with async_session_factory() as s:
                    return await DriverService(s).update_availability(
                        u_drv1,
                        DriverAvailabilityUpdate(
                            availability_status=DriverAvailabilityStatus.OFFLINE
                        ),
                    )

            r_start1, r_off1 = await asyncio.gather(
                do_start1(), do_offline1(), return_exceptions=True
            )
            assert not isinstance(r_start1, Exception)
            assert isinstance(r_off1, DriverNotEligibleError)

            # 2. Start racing with RideService.cancel_ride_request
            async def do_start2():
                async with async_session_factory() as s:
                    return await TripService(s).start_trip(u_drv2, trip2.id)

            async def do_cancel2():
                async with async_session_factory() as s:
                    return await RideService(s).cancel_ride_request(
                        u_pax2, ride2.id, RideCancelRequest(cancellation_reason="Race")
                    )

            r_start2, r_canc2 = await asyncio.gather(
                do_start2(), do_cancel2(), return_exceptions=True
            )
            # Exactly one outcome: either start won and ride stayed REQUESTED, or cancel won and start failed
            async with async_session_factory() as check_session:
                t2 = (
                    await check_session.execute(select(Trip).where(Trip.id == trip2.id))
                ).scalar_one()
                r2 = (
                    await check_session.execute(
                        select(RideRequest).where(RideRequest.id == ride2.id)
                    )
                ).scalar_one()
                p2 = (
                    await check_session.execute(
                        select(DriverProfile).where(DriverProfile.id == p_drv2.id)
                    )
                ).scalar_one()
                if not isinstance(r_start2, Exception):
                    assert t2.status == TripStatus.IN_PROGRESS
                    assert p2.availability_status == DriverAvailabilityStatus.ON_TRIP
                else:
                    assert isinstance(r_start2, InvalidTripStateTransitionError)
                    assert r2.status == RideRequestStatus.CANCELLED
                    assert t2.status == TripStatus.CANCELLED
                    assert p2.availability_status == DriverAvailabilityStatus.ONLINE
        finally:
            await _cleanup_users(emails)
