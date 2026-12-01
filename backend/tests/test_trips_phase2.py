"""
RideFlow — Milestone 8 Phase 2 Tests: Driver Acceptance & Trip State Transition

Comprehensive test suite verifying:
1. Successful Acceptance: Assigned driver accepts CREATED Trip -> ACCEPTED, accepted_at populated,
   updated_at updated, driver remains ONLINE, dispatch remains MATCHED.
2. Authorization & IDOR: Assigned driver allowed; unassigned/other driver, passenger, admin rejected (403);
   unauthenticated rejected (401); unknown trip_id rejected (404).
3. Invalid States: Rejects accepting ACCEPTED, IN_PROGRESS, COMPLETED, CANCELLED trips (409).
4. Invalid Dependencies: Rejects inactive driver, offline/unapproved driver, cancelled/expired RideRequest,
   non-MATCHED RideDispatch.
5. Concurrency: Real asyncio.gather competing acceptances -> exactly 1 succeeds, 1 raises
   InvalidTripStateTransitionError, DB and subsequent sessions remain consistent.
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
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.trips import (
    InvalidDispatchForTripError,
    InvalidRideStateForTripError,
    InvalidTripStateTransitionError,
    Trip,
    TripService,
    TripStatus,
    UnauthorizedTripAccessError,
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
    return f"M8P2-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL82-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup_users(emails: list[str]) -> None:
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
    prefix: str = "acc",
    trip_status: TripStatus = TripStatus.CREATED,
    dispatch_status: DispatchStatus = DispatchStatus.MATCHED,
    ride_status: RideRequestStatus = RideRequestStatus.REQUESTED,
    ride_expired: bool = False,
    driver_active: bool = True,
    driver_availability: DriverAvailabilityStatus = DriverAvailabilityStatus.ONLINE,
    driver_approval: DriverApprovalStatus = DriverApprovalStatus.APPROVED,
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
    expires_at = now - timedelta(minutes=5) if ride_expired else now + timedelta(minutes=15)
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
        driver_profile_id=p_drv.id if dispatch_status != DispatchStatus.NO_DRIVERS_FOUND else None,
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
        accepted_at=now if trip_status in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS, TripStatus.COMPLETED) else None,
        started_at=now if trip_status in (TripStatus.IN_PROGRESS, TripStatus.COMPLETED) else None,
        completed_at=now if trip_status == TripStatus.COMPLETED else None,
        cancelled_at=now if trip_status == TripStatus.CANCELLED else None,
    )
    session.add(trip)
    await session.flush()

    return u_drv, p_drv, u_pax, ride, disp, trip


# ===========================================================================
# 1. Successful Acceptance & API Authorization Matrix
# ===========================================================================
class TestTripAcceptanceAPIAndAuth:
    """Verify POST /api/v1/trips/{trip_id}/accept behavior and authorization matrix."""

    @pytest.mark.asyncio
    async def test_assigned_driver_accepts_created_trip_and_auth_matrix(self) -> None:
        emails: list[str] = []
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tok_pax1, em_pax1 = await _register_and_login(
                client, email=_email("p2_pax1"), role="passenger"
            )
            tok_pax2, em_pax2 = await _register_and_login(
                client, email=_email("p2_pax2"), role="passenger"
            )
            tok_drv1, em_drv1 = await _register_and_login(
                client, email=_email("p2_drv1"), role="driver"
            )
            tok_drv2, em_drv2 = await _register_and_login(
                client, email=_email("p2_drv2"), role="driver"
            )
            emails.extend([em_pax1, em_pax2, em_drv1, em_drv2])

            # Provision Admin directly in DB
            em_admin = _email("p2_admin")
            emails.append(em_admin)
            async with async_session_factory() as session:
                async with session.begin():
                    from app.core.security import hash_password

                    u_admin = User(
                        email=em_admin,
                        hashed_password=hash_password("secret123"),
                        role=UserRole.ADMIN,
                        is_active=True,
                    )
                    session.add(u_admin)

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
                        status=TripStatus.CREATED,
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
                # 1. Unauthenticated -> 401
                assert (
                    await client.post(f"/api/v1/trips/{trip_id}/accept")
                ).status_code == 401

                # 2. Unknown trip ID -> 404
                assert (
                    await client.post(
                        f"/api/v1/trips/{uuid.uuid4()}/accept",
                        headers=_headers(tok_drv1),
                    )
                ).status_code == 404

                # 3. Owning passenger & other passenger -> 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/accept", headers=_headers(tok_pax1)
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/accept", headers=_headers(tok_pax2)
                    )
                ).status_code == 403

                # 4. Admin cannot impersonate driver acceptance -> 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/accept", headers=_headers(tok_admin)
                    )
                ).status_code == 403

                # 5. Unassigned driver -> 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_id}/accept", headers=_headers(tok_drv2)
                    )
                ).status_code == 403

                # 6. Assigned driver accepts -> 200 OK
                resp = await client.post(
                    f"/api/v1/trips/{trip_id}/accept", headers=_headers(tok_drv1)
                )
                assert resp.status_code == 200, resp.text
                data = resp.json()
                assert data["id"] == str(trip_id)
                assert data["status"] == "accepted"
                assert data["accepted_at"] is not None
                assert data["updated_at"] >= data["created_at"]

                # Verify driver remains ONLINE and dispatch remains MATCHED
                async with async_session_factory() as check_session:
                    prof_row = (
                        await check_session.execute(
                            select(DriverProfile).where(DriverProfile.id == drv1_prof_id)
                        )
                    ).scalar_one()
                    assert prof_row.availability_status == DriverAvailabilityStatus.ONLINE
                    disp_row = (
                        await check_session.execute(
                            select(RideDispatch).where(RideDispatch.id == disp_id)
                        )
                    ).scalar_one()
                    assert disp_row.status == DispatchStatus.MATCHED

                # 7. Repeated acceptance -> 409 Conflict
                resp_repeat = await client.post(
                    f"/api/v1/trips/{trip_id}/accept", headers=_headers(tok_drv1)
                )
                assert resp_repeat.status_code == 409
            finally:
                await _cleanup_users(emails)


# ===========================================================================
# 2. Invalid States & Invalid Dependencies
# ===========================================================================
class TestTripAcceptanceValidation:
    """Verify state machine guards and dependency validations on accept_trip."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "bad_status",
        [
            TripStatus.ACCEPTED,
            TripStatus.IN_PROGRESS,
            TripStatus.COMPLETED,
            TripStatus.CANCELLED,
        ],
    )
    async def test_rejects_non_created_trip_states(self, bad_status: TripStatus) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, _, u_pax, _, _, trip = await _provision_trip_fixture(
                    session, prefix=f"badst_{bad_status.value}", trip_status=bad_status
                )
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                with pytest.raises(InvalidTripStateTransitionError):
                    await TripService(session).accept_trip(u_drv, trip.id)
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_rejects_invalid_driver_dispatch_and_ride_dependencies(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                # 1. Inactive driver
                u_d1, _, u_p1, _, _, t1 = await _provision_trip_fixture(
                    session, prefix="inact_drv", driver_active=False
                )
                # 2. Offline driver
                u_d2, _, u_p2, _, _, t2 = await _provision_trip_fixture(
                    session,
                    prefix="off_drv",
                    driver_availability=DriverAvailabilityStatus.OFFLINE,
                )
                # 3. Cancelled RideRequest
                u_d3, _, u_p3, _, _, t3 = await _provision_trip_fixture(
                    session, prefix="canc_ride", ride_status=RideRequestStatus.CANCELLED
                )
                # 4. Expired RideRequest
                u_d4, _, u_p4, _, _, t4 = await _provision_trip_fixture(
                    session, prefix="exp_ride", ride_expired=True
                )
                # 5. Cancelled Dispatch
                u_d5, _, u_p5, _, _, t5 = await _provision_trip_fixture(
                    session, prefix="canc_disp", dispatch_status=DispatchStatus.CANCELLED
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
                svc = TripService(session)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.accept_trip(u_d1, t1.id)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.accept_trip(u_d2, t2.id)
                with pytest.raises(InvalidRideStateForTripError):
                    await svc.accept_trip(u_d3, t3.id)
                with pytest.raises(InvalidRideStateForTripError):
                    await svc.accept_trip(u_d4, t4.id)
                with pytest.raises(InvalidDispatchForTripError):
                    await svc.accept_trip(u_d5, t5.id)
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 3. Concurrency Tests
# ===========================================================================
class TestTripAcceptanceConcurrency:
    """Verify atomic serialization under concurrent acceptance attempts."""

    @pytest.mark.asyncio
    async def test_concurrent_acceptance_allows_only_one_transition(self) -> None:
        emails: list[str] = []
        async with async_session_factory() as session:
            async with session.begin():
                u_drv, _, u_pax, _, _, trip = await _provision_trip_fixture(
                    session, prefix="conc_acc"
                )
                emails.extend([u_drv.email, u_pax.email])

        try:
            async def attempt():
                async with async_session_factory() as s:
                    return await TripService(s).accept_trip(u_drv, trip.id)

            results = await asyncio.gather(attempt(), attempt(), return_exceptions=True)

            successes = [r for r in results if not isinstance(r, Exception)]
            failures = [r for r in results if isinstance(r, Exception)]

            assert len(successes) == 1
            assert successes[0].status == TripStatus.ACCEPTED
            assert successes[0].accepted_at is not None

            assert len(failures) == 1
            assert isinstance(failures[0], InvalidTripStateTransitionError)

            # Verify DB state and usability
            async with async_session_factory() as check_session:
                row = (
                    await check_session.execute(select(Trip).where(Trip.id == trip.id))
                ).scalar_one()
                assert row.status == TripStatus.ACCEPTED
                assert row.accepted_at is not None
        finally:
            await _cleanup_users(emails)
