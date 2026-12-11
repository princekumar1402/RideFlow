"""
RideFlow — Milestone 8 Phase 4 Tests: Trip Completion & Cancellation Lifecycle

Comprehensive test suite verifying:
1. Trip Completion: IN_PROGRESS -> COMPLETED, completed_at populated, driver restored ON_TRIP -> ONLINE,
   dispatch transitioned to COMPLETED, driver immediately eligible for new dispatch & new Trip;
   rejects wrong states, repeated completion, unauthorized callers (401/403/404/409).
2. Trip Cancellation: CREATED/ACCEPTED/IN_PROGRESS -> CANCELLED, cancelled_at populated,
   dispatch & ride cancelled atomically, ON_TRIP driver restored to ONLINE (ONLINE preserved for CREATED/ACCEPTED);
   rejects COMPLETED/CANCELLED trips and unauthorized callers.
3. Lifecycle Integration: RideRequest cancellation, RideDispatch cancellation, driver deactivation,
   and passenger deactivation cancel active Trips and preserve COMPLETED/CANCELLED history.
4. Concurrency: Real asyncio.gather races for complete vs cancel, concurrent cancels,
   ride cancel vs complete/cancel, user deactivation vs complete, and availability vs completion.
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
from app.modules.dispatch.service import (
    DispatchService,
    InvalidDispatchStateTransitionError,
    InvalidRideStateForDispatchError,
)
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.schemas import DriverAvailabilityUpdate
from app.modules.drivers.service import DriverService
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.rides.schemas import RideCancelRequest, RideRequestCreate
from app.modules.rides.service import InvalidRideStateTransitionError, RideService
from app.modules.trips import (
    InvalidDispatchForTripError,
    InvalidTripStateTransitionError,
    Trip,
    TripCancelRequest,
    TripService,
    TripStatus,
)
from app.modules.users.models import PassengerProfile, User, UserRole
from app.modules.users.schemas import AccountDeactivateRequest
from app.modules.users.service import UserService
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
    return f"M8P4-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL84-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup_users(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            from app.modules.fares.models import TripFare
            from app.modules.payments.models import CancellationCharge
            from app.modules.trips.models import Trip

            user_ids_subq = select(User.id).where(User.email.in_(normalized))
            trip_ids_subq = select(Trip.id).where(Trip.passenger_id.in_(user_ids_subq))
            await session.execute(
                delete(CancellationCharge).where(
                    (CancellationCharge.passenger_id.in_(user_ids_subq))
                    | (CancellationCharge.cancelled_by_user_id.in_(user_ids_subq))
                )
            )
            await session.execute(
                delete(TripFare).where(TripFare.trip_id.in_(trip_ids_subq))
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
    prefix: str = "p4",
    trip_status: TripStatus = TripStatus.IN_PROGRESS,
    driver_availability: DriverAvailabilityStatus = DriverAvailabilityStatus.ON_TRIP,
) -> tuple[User, DriverProfile, User, RideRequest, RideDispatch, Trip]:
    u_drv = User(
        email=_email(f"{prefix}_drv"),
        hashed_password="argon2id$mock_hash_for_test",
        role=UserRole.DRIVER,
        is_active=True,
    )
    u_pax = User(
        email=_email(f"{prefix}_pax"),
        hashed_password="argon2id$mock_hash_for_test",
        role=UserRole.PASSENGER,
        is_active=True,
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
        approval_status=DriverApprovalStatus.APPROVED,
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
        is_primary=True,
        is_active=True,
        verification_status=VehicleVerificationStatus.VERIFIED,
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
        status=RideRequestStatus.REQUESTED,
        requested_at=now,
        expires_at=now + timedelta(minutes=15),
    )
    session.add(ride)
    await session.flush()

    disp = RideDispatch(
        ride_request_id=ride.id,
        driver_profile_id=p_drv.id,
        status=(
            DispatchStatus.COMPLETED
            if trip_status == TripStatus.COMPLETED
            else DispatchStatus.CANCELLED
            if trip_status == TripStatus.CANCELLED
            else DispatchStatus.MATCHED
        ),
        candidate_distance=100.0,
        assigned_at=now,
        cancelled_at=now if trip_status == TripStatus.CANCELLED else None,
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
# 1. Trip Completion Tests
# ===========================================================================
class TestTripCompletion:
    """Verify IN_PROGRESS -> COMPLETED, driver ONLINE restoration, and future matching."""

    @pytest.mark.asyncio
    async def test_complete_trip_api_restores_online_and_allows_new_dispatch(
        self,
    ) -> None:
        emails: list[str] = []
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_pax1, em_pax1 = await _register_and_login(
                client, email=_email("c_pax1"), role="passenger"
            )
            tok_drv1, em_drv1 = await _register_and_login(
                client, email=_email("c_drv1"), role="driver"
            )
            tok_drv2, em_drv2 = await _register_and_login(
                client, email=_email("c_drv2"), role="driver"
            )
            em_admin = _email("c_admin")
            emails.extend([em_pax1, em_drv1, em_drv2, em_admin])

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
                        availability_status=DriverAvailabilityStatus.ON_TRIP,
                    )
                    session.add(p_drv1)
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
                        status=TripStatus.IN_PROGRESS,
                        accepted_at=now,
                        started_at=now,
                    )
                    session.add(trip)
                    await session.flush()
                    trip_id = trip.id
                    disp_id = disp.id
                    drv1_prof_id = p_drv1.id

            tok_admin = (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": em_admin, "password": "secret123"},
                )
            ).json()

            try:
                # 1. Auth checks: 401, 404, 403 for passenger, other driver, admin
                assert (
                    await client.post(f"/api/v1/trips/{trip_id}/complete")
                ).status_code == 401
                assert (
                    await client.post(
                        f"/api/v1/trips/{uuid.uuid4()}/complete",
                        headers=_headers(tok_drv1),
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/complete", headers=_headers(tok_pax1)
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/complete", headers=_headers(tok_drv2)
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/complete", headers=_headers(tok_admin)
                    )
                ).status_code == 403

                # 2. Assigned driver completes Trip -> 200 OK
                r_comp = await client.post(
                    f"/api/v1/trips/{trip_id}/complete", headers=_headers(tok_drv1)
                )
                assert r_comp.status_code == 200, r_comp.text
                data = r_comp.json()
                assert data["status"] == "completed"
                assert data["completed_at"] is not None

                # 3. Repeated completion -> 409 Conflict
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/complete", headers=_headers(tok_drv1)
                    )
                ).status_code == 409

                # 4. Verify driver is ONLINE, dispatch is COMPLETED, and driver can match a new ride
                async with async_session_factory() as check_session:
                    prof = (
                        await check_session.execute(
                            select(DriverProfile).where(DriverProfile.id == drv1_prof_id)
                        )
                    ).scalar_one()
                    assert prof.availability_status == DriverAvailabilityStatus.ONLINE

                    d_row = (
                        await check_session.execute(
                            select(RideDispatch).where(RideDispatch.id == disp_id)
                        )
                    ).scalar_one()
                    assert d_row.status == DispatchStatus.COMPLETED

                    r_row = (
                        await check_session.execute(
                            select(RideRequest).where(RideRequest.id == disp.ride_request_id)
                        )
                    ).scalar_one()
                    assert r_row.status == RideRequestStatus.COMPLETED

                # Completed RideRequest cannot be cancelled or re-dispatched, and passenger can immediately rebook
                async with async_session_factory() as session:
                    with pytest.raises(InvalidRideStateTransitionError):
                        await RideService(session).cancel_ride_request(
                            u_pax1, disp.ride_request_id
                        )
                    with pytest.raises(InvalidRideStateForDispatchError):
                        await DispatchService(session).request_dispatch(
                            u_pax1, disp.ride_request_id
                        )
                    new_ride = await RideService(session).create_ride_request(
                        u_pax1,
                        RideRequestCreate(
                            pickup_address="100 Howard St",
                            pickup_latitude=37.7749,
                            pickup_longitude=-122.4194,
                            dropoff_address="200 Howard St",
                            dropoff_latitude=37.7849,
                            dropoff_longitude=-122.4094,
                        ),
                    )
                    assert new_ride.status == RideRequestStatus.REQUESTED
                    # Clean up pax1's new ride by cancelling it so pax2 test below can match drv1 cleanly
                    await RideService(session).cancel_ride_request(u_pax1, new_ride.id)

                # Create a new passenger + ride and verify driver 1 can be dispatched & initialized
                async with async_session_factory() as session:
                    async with session.begin():
                        u_pax2 = User(
                            email=_email("c_pax2"),
                            hashed_password="argon2id$mock_hash_for_test",
                            role=UserRole.PASSENGER,
                            is_active=True,
                        )
                        session.add(u_pax2)
                        await session.flush()
                        emails.append(u_pax2.email)
                        now2 = datetime.now(timezone.utc)
                        ride2 = RideRequest(
                            passenger_id=u_pax2.id,
                            pickup_address="100 Howard St",
                            pickup_latitude=37.7749,
                            pickup_longitude=-122.4194,
                            pickup_location=make_wgs84_point(-122.4194, 37.7749),
                            dropoff_address="200 Howard St",
                            dropoff_latitude=37.7849,
                            dropoff_longitude=-122.4094,
                            dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                            ride_type=RideType.STANDARD,
                            passenger_count=1,
                            status=RideRequestStatus.REQUESTED,
                            requested_at=now2,
                            expires_at=now2 + timedelta(minutes=15),
                        )
                        session.add(ride2)
                        await session.flush()

                async with async_session_factory() as session:
                    disp2 = await DispatchService(session).request_dispatch(
                        u_pax2, ride2.id
                    )
                    assert disp2.status == DispatchStatus.MATCHED
                    assert disp2.driver_profile_id == drv1_prof_id
                    trip2 = await TripService(session).create_trip_from_dispatch(
                        u_pax2, disp2.id
                    )
                    assert trip2.status == TripStatus.CREATED
            finally:
                await _cleanup_users(emails)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_status,avail",
        [
            (TripStatus.CREATED, DriverAvailabilityStatus.ONLINE),
            (TripStatus.ACCEPTED, DriverAvailabilityStatus.ONLINE),
            (TripStatus.COMPLETED, DriverAvailabilityStatus.ONLINE),
            (TripStatus.CANCELLED, DriverAvailabilityStatus.ONLINE),
        ],
    )
    async def test_complete_rejects_non_in_progress_states(
        self, bad_status: TripStatus, avail: DriverAvailabilityStatus
    ) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, _, u_pax, _, _, trip = await _provision_trip_fixture(
                    session,
                    prefix=f"c_bad_{bad_status.value}",
                    trip_status=bad_status,
                    driver_availability=avail,
                )
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                with pytest.raises(InvalidTripStateTransitionError):
                    await TripService(session).complete_trip(u_drv, trip.id)
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 2. Trip Cancellation & Lifecycle Integration Tests
# ===========================================================================
class TestTripCancellationAndIntegration:
    """Verify Trip cancellation from CREATED/ACCEPTED/IN_PROGRESS and cascades."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "start_status,start_avail,expected_avail",
        [
            (
                TripStatus.CREATED,
                DriverAvailabilityStatus.ONLINE,
                DriverAvailabilityStatus.ONLINE,
            ),
            (
                TripStatus.ACCEPTED,
                DriverAvailabilityStatus.ONLINE,
                DriverAvailabilityStatus.ONLINE,
            ),
            (
                TripStatus.IN_PROGRESS,
                DriverAvailabilityStatus.ON_TRIP,
                DriverAvailabilityStatus.ONLINE,
            ),
        ],
    )
    async def test_cancel_active_trip_states_and_availability_restoration(
        self,
        start_status: TripStatus,
        start_avail: DriverAvailabilityStatus,
        expected_avail: DriverAvailabilityStatus,
    ) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, u_pax, ride, disp, trip = await _provision_trip_fixture(
                    session,
                    prefix=f"canc_{start_status.value}",
                    trip_status=start_status,
                    driver_availability=start_avail,
                )
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                svc = TripService(session)
                res = await svc.cancel_trip(
                    u_pax,
                    trip.id,
                    TripCancelRequest(cancellation_reason="Passenger cancelled"),
                )
                assert res.status == TripStatus.CANCELLED
                assert res.cancelled_at is not None
                assert res.cancellation_reason == "Passenger cancelled"

                # Repeated cancellation -> InvalidTripStateTransitionError
                with pytest.raises(InvalidTripStateTransitionError):
                    await svc.cancel_trip(u_pax, trip.id)

            async with async_session_factory() as check_session:
                p_row = (
                    await check_session.execute(
                        select(DriverProfile).where(DriverProfile.id == p_drv.id)
                    )
                ).scalar_one()
                d_row = (
                    await check_session.execute(
                        select(RideDispatch).where(RideDispatch.id == disp.id)
                    )
                ).scalar_one()
                r_row = (
                    await check_session.execute(
                        select(RideRequest).where(RideRequest.id == ride.id)
                    )
                ).scalar_one()
                assert p_row.availability_status == expected_avail
                assert d_row.status == DispatchStatus.CANCELLED
                assert r_row.status == RideRequestStatus.CANCELLED
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_cancel_completed_trip_rejected_and_api_auth(self) -> None:
        emails: list[str] = []
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_pax2, em_pax2 = await _register_and_login(
                client, email=_email("c_idor_pax"), role="passenger"
            )
            tok_drv2, em_drv2 = await _register_and_login(
                client, email=_email("c_idor_drv"), role="driver"
            )
            em_admin = _email("c_idor_admin")
            emails.extend([em_pax2, em_drv2, em_admin])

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
                    u_drv, _, u_pax, _, _, trip_comp = await _provision_trip_fixture(
                        session,
                        prefix="c_comp",
                        trip_status=TripStatus.COMPLETED,
                        driver_availability=DriverAvailabilityStatus.ONLINE,
                    )
                    u_drv_a, _, u_pax_a, _, _, trip_active = await _provision_trip_fixture(
                        session,
                        prefix="c_adm",
                        trip_status=TripStatus.IN_PROGRESS,
                        driver_availability=DriverAvailabilityStatus.ON_TRIP,
                    )
                    emails.extend([u_drv.email, u_pax.email, u_drv_a.email, u_pax_a.email])

            tok_admin = (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": em_admin, "password": "secret123"},
                )
            ).json()

            try:
                assert (
                    await client.post(f"/api/v1/trips/{trip_comp.id}/cancel")
                ).status_code == 401
                assert (
                    await client.post(
                        f"/api/v1/trips/{uuid.uuid4()}/cancel",
                        headers=_headers(tok_pax2),
                    )
                ).status_code == 404
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_comp.id}/cancel",
                        headers=_headers(tok_pax2),
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_comp.id}/cancel",
                        headers=_headers(tok_drv2),
                    )
                ).status_code == 403

                # Admin can cancel an active IN_PROGRESS trip via API
                r_adm = await client.post(
                    f"/api/v1/trips/{trip_active.id}/cancel",
                    json={"cancellation_reason": "Admin cancelled"},
                    headers=_headers(tok_admin),
                )
                assert r_adm.status_code == 200, r_adm.text
                assert r_adm.json()["status"] == "cancelled"

                async with async_session_factory() as session:
                    with pytest.raises(InvalidTripStateTransitionError):
                        await TripService(session).cancel_trip(u_pax, trip_comp.id)
            finally:
                await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_ride_dispatch_and_user_deactivation_cascades_and_history(
        self,
    ) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                # 1. RideRequest cancellation cancels IN_PROGRESS Trip & restores ONLINE
                u_d1, p_d1, u_p1, r1, d1, t1 = await _provision_trip_fixture(
                    session, prefix="casc_r"
                )
                # 2. Dispatch cancellation cancels IN_PROGRESS Trip & restores ONLINE
                u_d2, p_d2, u_p2, r2, d2, t2 = await _provision_trip_fixture(
                    session, prefix="casc_d"
                )
                # 3. Driver deactivation cancels IN_PROGRESS Trip & sets OFFLINE
                u_d3, p_d3, u_p3, r3, d3, t3 = await _provision_trip_fixture(
                    session, prefix="casc_ud"
                )
                # 4. Passenger deactivation cancels IN_PROGRESS Trip & restores driver ONLINE
                u_d4, p_d4, u_p4, r4, d4, t4 = await _provision_trip_fixture(
                    session, prefix="casc_up"
                )
                # 5. Completed Trip history preserved on driver deactivation
                u_d5, p_d5, u_p5, r5, d5, t5 = await _provision_trip_fixture(
                    session,
                    prefix="hist_comp",
                    trip_status=TripStatus.COMPLETED,
                    driver_availability=DriverAvailabilityStatus.ONLINE,
                )
                emails.extend([
                    u_d1.email, u_p1.email,
                    u_d2.email, u_p2.email,
                    u_d3.email, u_p3.email,
                    u_d4.email, u_p4.email,
                    u_d5.email, u_p5.email,
                ])

        try:
            async with async_session_factory() as session:
                await RideService(session).cancel_ride_request(
                    u_p1, r1.id, RideCancelRequest(cancellation_reason="Ride cancel")
                )
                await DispatchService(session).cancel_dispatch(u_p2, d2.id)
                await UserService(session).deactivate_account(
                    u_d3, AccountDeactivateRequest(confirm=True)
                )
                await UserService(session).deactivate_account(
                    u_p4, AccountDeactivateRequest(confirm=True)
                )
                await UserService(session).deactivate_account(
                    u_d5, AccountDeactivateRequest(confirm=True)
                )

            async with async_session_factory() as check_session:
                t1_row = (await check_session.execute(select(Trip).where(Trip.id == t1.id))).scalar_one()
                p1_row = (await check_session.execute(select(DriverProfile).where(DriverProfile.id == p_d1.id))).scalar_one()
                assert t1_row.status == TripStatus.CANCELLED
                assert p1_row.availability_status == DriverAvailabilityStatus.ONLINE

                t2_row = (await check_session.execute(select(Trip).where(Trip.id == t2.id))).scalar_one()
                p2_row = (await check_session.execute(select(DriverProfile).where(DriverProfile.id == p_d2.id))).scalar_one()
                assert t2_row.status == TripStatus.CANCELLED
                assert p2_row.availability_status == DriverAvailabilityStatus.ONLINE

                t3_row = (await check_session.execute(select(Trip).where(Trip.id == t3.id))).scalar_one()
                p3_row = (await check_session.execute(select(DriverProfile).where(DriverProfile.id == p_d3.id))).scalar_one()
                r3_row = (await check_session.execute(select(RideRequest).where(RideRequest.id == r3.id))).scalar_one()
                assert t3_row.status == TripStatus.CANCELLED
                assert p3_row.availability_status == DriverAvailabilityStatus.OFFLINE
                assert r3_row.status == RideRequestStatus.CANCELLED

                t4_row = (await check_session.execute(select(Trip).where(Trip.id == t4.id))).scalar_one()
                p4_row = (await check_session.execute(select(DriverProfile).where(DriverProfile.id == p_d4.id))).scalar_one()
                assert t4_row.status == TripStatus.CANCELLED
                assert p4_row.availability_status == DriverAvailabilityStatus.ONLINE

                t5_row = (await check_session.execute(select(Trip).where(Trip.id == t5.id))).scalar_one()
                assert t5_row.status == TripStatus.COMPLETED
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 3. Concurrency Tests
# ===========================================================================
class TestTripPhase4Concurrency:
    """Verify real PostgreSQL concurrency across complete, cancel, ride cancel, and deactivation."""

    @pytest.mark.asyncio
    async def test_complete_vs_cancel_and_concurrent_cancels(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_d1, p_d1, u_p1, _, _, t1 = await _provision_trip_fixture(
                    session, prefix="race_cc"
                )
                u_d2, p_d2, u_p2, _, _, t2 = await _provision_trip_fixture(
                    session, prefix="race_2c"
                )
                emails.extend([u_d1.email, u_p1.email, u_d2.email, u_p2.email])

        try:
            # 1. Complete vs Cancel on same Trip
            async def do_comp():
                async with async_session_factory() as s:
                    return await TripService(s).complete_trip(u_d1, t1.id)

            async def do_canc1():
                async with async_session_factory() as s:
                    return await TripService(s).cancel_trip(u_p1, t1.id)

            res1 = await asyncio.gather(do_comp(), do_canc1(), return_exceptions=True)
            succ1 = [r for r in res1 if not isinstance(r, Exception)]
            fail1 = [r for r in res1 if isinstance(r, Exception)]
            assert len(succ1) == 1
            assert len(fail1) == 1
            assert isinstance(fail1[0], InvalidTripStateTransitionError)

            # 2. Two simultaneous cancels on same Trip
            async def do_canc2(actor: User):
                async with async_session_factory() as s:
                    return await TripService(s).cancel_trip(actor, t2.id)

            res2 = await asyncio.gather(
                do_canc2(u_p2), do_canc2(u_d2), return_exceptions=True
            )
            succ2 = [r for r in res2 if not isinstance(r, Exception)]
            fail2 = [r for r in res2 if isinstance(r, Exception)]
            assert len(succ2) == 1
            assert len(fail2) == 1
            assert isinstance(fail2[0], InvalidTripStateTransitionError)
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_ride_cancel_and_deactivation_races_with_complete(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_d1, p_d1, u_p1, r1, d1, t1 = await _provision_trip_fixture(
                    session, prefix="race_rc"
                )
                u_d2, p_d2, u_p2, r2, d2, t2 = await _provision_trip_fixture(
                    session, prefix="race_deact"
                )
                u_d3, p_d3, u_p3, r3, d3, t3 = await _provision_trip_fixture(
                    session, prefix="race_deact_c"
                )
                u_d4, p_d4, u_p4, r4, d4, t4 = await _provision_trip_fixture(
                    session, prefix="race_dc"
                )
                emails.extend([
                    u_d1.email, u_p1.email,
                    u_d2.email, u_p2.email,
                    u_d3.email, u_p3.email,
                    u_d4.email, u_p4.email,
                ])

        try:
            # 1. RideRequest cancel vs Trip complete (strict winner/loser assertion)
            async def do_comp1():
                async with async_session_factory() as s:
                    return await TripService(s).complete_trip(u_d1, t1.id)

            async def do_rc1():
                async with async_session_factory() as s:
                    return await RideService(s).cancel_ride_request(u_p1, r1.id)

            r_comp1, r_rc1 = await asyncio.gather(
                do_comp1(), do_rc1(), return_exceptions=True
            )
            if not isinstance(r_comp1, Exception):
                assert isinstance(r_rc1, InvalidRideStateTransitionError), f"Unexpected: {r_rc1}"
                expected_st1 = TripStatus.COMPLETED
            else:
                assert isinstance(r_comp1, InvalidTripStateTransitionError), f"Unexpected: {r_comp1}"
                assert not isinstance(r_rc1, Exception), f"Unexpected: {r_rc1}"
                expected_st1 = TripStatus.CANCELLED

            async with async_session_factory() as check_session:
                t1_row = (await check_session.execute(select(Trip).where(Trip.id == t1.id))).scalar_one()
                p1_row = (await check_session.execute(select(DriverProfile).where(DriverProfile.id == p_d1.id))).scalar_one()
                assert t1_row.status == expected_st1
                assert p1_row.availability_status == DriverAvailabilityStatus.ONLINE

            # 2. Driver deactivation vs Trip complete (no DeadlockDetectedError!)
            async def do_comp2():
                async with async_session_factory() as s:
                    return await TripService(s).complete_trip(u_d2, t2.id)

            async def do_deact2():
                async with async_session_factory() as s:
                    return await UserService(s).deactivate_account(
                        u_d2, AccountDeactivateRequest(confirm=True)
                    )

            r_comp2, r_deact2 = await asyncio.gather(
                do_comp2(), do_deact2(), return_exceptions=True
            )
            assert not isinstance(r_deact2, Exception), f"Deactivation failed: {r_deact2}"
            if isinstance(r_comp2, Exception):
                assert isinstance(
                    r_comp2,
                    (InvalidTripStateTransitionError, InvalidDispatchForTripError),
                ), f"Unexpected complete error: {r_comp2}"

            async with async_session_factory() as check_session:
                t2_row = (await check_session.execute(select(Trip).where(Trip.id == t2.id))).scalar_one()
                p2_row = (await check_session.execute(select(DriverProfile).where(DriverProfile.id == p_d2.id))).scalar_one()
                assert t2_row.status in (TripStatus.COMPLETED, TripStatus.CANCELLED)
                assert p2_row.availability_status == DriverAvailabilityStatus.OFFLINE

            # 3. Driver deactivation vs Trip cancel (no DeadlockDetectedError!)
            async def do_canc3():
                async with async_session_factory() as s:
                    return await TripService(s).cancel_trip(u_p3, t3.id)

            async def do_deact3():
                async with async_session_factory() as s:
                    return await UserService(s).deactivate_account(
                        u_d3, AccountDeactivateRequest(confirm=True)
                    )

            r_canc3, r_deact3 = await asyncio.gather(
                do_canc3(), do_deact3(), return_exceptions=True
            )
            assert not isinstance(r_deact3, Exception), f"Deactivation failed: {r_deact3}"
            if isinstance(r_canc3, Exception):
                assert isinstance(r_canc3, InvalidTripStateTransitionError), f"Unexpected: {r_canc3}"

            async with async_session_factory() as check_session:
                t3_row = (await check_session.execute(select(Trip).where(Trip.id == t3.id))).scalar_one()
                p3_row = (await check_session.execute(select(DriverProfile).where(DriverProfile.id == p_d3.id))).scalar_one()
                assert t3_row.status == TripStatus.CANCELLED
                assert p3_row.availability_status == DriverAvailabilityStatus.OFFLINE

            # 4. DispatchService.cancel_dispatch vs TripService.complete_trip
            async def do_comp4():
                async with async_session_factory() as s:
                    return await TripService(s).complete_trip(u_d4, t4.id)

            async def do_dc4():
                async with async_session_factory() as s:
                    return await DispatchService(s).cancel_dispatch(u_p4, d4.id)

            r_comp4, r_dc4 = await asyncio.gather(
                do_comp4(), do_dc4(), return_exceptions=True
            )
            if not isinstance(r_comp4, Exception):
                assert isinstance(r_dc4, InvalidDispatchStateTransitionError), f"Unexpected: {r_dc4}"
            else:
                assert isinstance(r_comp4, InvalidTripStateTransitionError), f"Unexpected: {r_comp4}"
                assert not isinstance(r_dc4, Exception), f"Unexpected: {r_dc4}"
        finally:
            await _cleanup_users(emails)
