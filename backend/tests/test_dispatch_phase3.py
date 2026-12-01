"""
RideFlow — Milestone 7 Phase 3 Tests: Dispatch Lifecycle, Provisional Assignment & Concurrency Hardening

Comprehensive test suite verifying:
1. Dispatch Creation: Closest driver assigned, NO_DRIVERS_FOUND handling, invalid ride state rejected.
2. Candidate Revalidation: Re-verification under row lock for driver status, license, vehicle, and location freshness.
3. Driver Exclusivity: Database-level partial unique index prevents multi-assignment; cancellation releases reservation.
4. RideRequest Exclusivity & Idempotency: Single active dispatch per ride; repeated dispatch calls return existing MATCHED dispatch.
5. State Machine & Cancellation: Explicit transitions; idempotent cancellation; ride and user deactivation cascades.
6. Real Concurrency: Parallel asyncio.gather testing competing dispatches and duplicate dispatch requests.
7. Authorization & RBAC: IDOR protection, role matrix (passenger/driver/admin), unauthenticated rejection.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import math
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select

import app.modules.auth.models  # noqa: F401
import app.modules.dispatch.models  # noqa: F401
from app.core.config import settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch import (
    ActiveDispatchAlreadyExistsError,
    DispatchCancelRequest,
    DispatchCreateRequest,
    DispatchRepository,
    DispatchService,
    DispatchStatus,
    InvalidDispatchStateTransitionError,
    InvalidRideStateForDispatchError,
    RideDispatch,
    RideRequestNotFoundError,
    UnauthorizedDispatchAccessError,
)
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
from app.modules.rides.schemas import RideCancelRequest
from app.modules.rides.service import RideService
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
    return f"M7P3-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL3-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup_users(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _create_test_driver(
    session,
    *,
    prefix: str = "m7p3_drv",
    role: UserRole = UserRole.DRIVER,
    user_active: bool = True,
    approval_status: DriverApprovalStatus = DriverApprovalStatus.APPROVED,
    onboarding_status: DriverOnboardingStatus = DriverOnboardingStatus.COMPLETED,
    availability_status: DriverAvailabilityStatus = DriverAvailabilityStatus.ONLINE,
    license_expired: bool = False,
    vehicle_type: VehicleType = VehicleType.SEDAN,
    seating_capacity: int = 4,
    vehicle_verified: bool = True,
    vehicle_active: bool = True,
    vehicle_primary: bool = True,
    latitude: float | None = 37.7749,
    longitude: float | None = -122.4194,
    location_minutes_ago: float = 1.0,
    vehicle_make: str = "Toyota",
    vehicle_model: str = "Camry",
    vehicle_color: str = "Silver",
) -> tuple[User, DriverProfile, Vehicle, DriverLocation | None]:
    user = User(
        email=_email(prefix),
        hashed_password="argon2id$mock_hash_for_test",
        role=role,
        is_active=user_active,
    )
    session.add(user)
    await session.flush()

    license_expiry = (
        date.today() - timedelta(days=5)
        if license_expired
        else date.today() + timedelta(days=365)
    )

    profile = DriverProfile(
        user_id=user.id,
        full_name=f"Driver {prefix}",
        phone_number=_phone(),
        license_number=_license(),
        license_state="CA",
        license_country="US",
        license_expiry_date=license_expiry,
        city="San Francisco",
        onboarding_status=onboarding_status,
        approval_status=approval_status,
        availability_status=availability_status,
    )
    session.add(profile)
    await session.flush()

    ver_status = (
        VehicleVerificationStatus.VERIFIED
        if vehicle_verified
        else VehicleVerificationStatus.PENDING
    )

    vehicle = Vehicle(
        driver_profile_id=profile.id,
        make=vehicle_make,
        model=vehicle_model,
        year=2023,
        color=vehicle_color,
        vehicle_type=vehicle_type,
        registration_number=_plate(),
        seating_capacity=seating_capacity,
        is_primary=vehicle_primary,
        is_active=vehicle_active,
        verification_status=ver_status,
    )
    session.add(vehicle)
    await session.flush()

    loc = None
    if latitude is not None and longitude is not None:
        updated_at = datetime.now(timezone.utc) - timedelta(
            minutes=location_minutes_ago
        )
        loc = DriverLocation(
            driver_profile_id=profile.id,
            latitude=latitude,
            longitude=longitude,
            location=make_wgs84_point(longitude, latitude),
            updated_at=updated_at,
        )
        session.add(loc)
        await session.flush()

    return user, profile, vehicle, loc


async def _create_test_ride(
    session,
    *,
    prefix: str = "pax",
    status: RideRequestStatus = RideRequestStatus.REQUESTED,
    ride_type: RideType = RideType.STANDARD,
    passenger_count: int = 1,
    pickup_lat: float = 37.7749,
    pickup_lon: float = -122.4194,
    dropoff_lat: float = 37.7849,
    dropoff_lon: float = -122.4094,
    expired_minutes_ago: float | None = None,
) -> tuple[User, RideRequest]:
    user = User(
        email=_email(prefix),
        hashed_password="argon2id$mock_hash_for_test",
        role=UserRole.PASSENGER,
        is_active=True,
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
        expired_at = now - timedelta(minutes=expired_minutes_ago) if status == RideRequestStatus.EXPIRED else None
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
        dropoff_latitude=dropoff_lat,
        dropoff_longitude=dropoff_lon,
        dropoff_location=make_wgs84_point(dropoff_lon, dropoff_lat),
        ride_type=ride_type,
        passenger_count=passenger_count,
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
# 1. Dispatch Creation & Matching Tests
# ===========================================================================
class TestDispatchCreationAndMatching:
    """Validate provisional driver dispatching, closest driver matching, and edge cases."""

    @pytest.mark.asyncio
    async def test_dispatch_matches_closest_eligible_driver(self) -> None:
        """Verify that dispatch assigns the closest eligible online driver."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # Driver A: ~500m away (+0.0045 lat)
                u_a, p_a, _, _ = await _create_test_driver(
                    session, prefix="closest_a", latitude=pickup_lat + 0.0045, longitude=pickup_lon
                )
                # Driver B: ~1500m away (+0.0135 lat)
                u_b, p_b, _, _ = await _create_test_driver(
                    session, prefix="further_b", latitude=pickup_lat + 0.0135, longitude=pickup_lon
                )
                # Passenger and ride
                u_pax, ride = await _create_test_ride(session, prefix="pax_match")
                emails.extend([u_a.email, u_b.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)
                dispatch = await service.request_dispatch(u_pax, ride.id)

                assert dispatch.status == DispatchStatus.MATCHED
                assert dispatch.driver_profile_id == p_a.id, "Must assign the closest driver (Driver A)"
                assert dispatch.assigned_at is not None
                assert dispatch.candidate_distance is not None
                assert math.isclose(dispatch.candidate_distance, 500.0, abs_tol=50.0)
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_dispatch_no_drivers_found(self) -> None:
        """Verify NO_DRIVERS_FOUND status when no eligible drivers are within radius."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # Driver is 10km away (+0.090 deg lat) -> outside 5km
                u_far, _, _, _ = await _create_test_driver(
                    session, prefix="very_far", latitude=pickup_lat + 0.090, longitude=pickup_lon
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_nodrv")
                emails.extend([u_far.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)
                dispatch = await service.request_dispatch(u_pax, ride.id)

                assert dispatch.status == DispatchStatus.NO_DRIVERS_FOUND
                assert dispatch.driver_profile_id is None
                assert dispatch.assigned_at is None
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_dispatch_rejects_cancelled_or_expired_ride(self) -> None:
        """Verify that dispatching a non-REQUESTED or expired ride raises 409 conflict."""
        emails: list[str] = []

        async with async_session_factory() as session:
            async with session.begin():
                u_pax1, ride_cancelled = await _create_test_ride(
                    session, prefix="pax_canc", status=RideRequestStatus.CANCELLED
                )
                u_pax2, ride_expired = await _create_test_ride(
                    session, prefix="pax_exp", expired_minutes_ago=5.0
                )
                emails.extend([u_pax1.email, u_pax2.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)

                with pytest.raises(InvalidRideStateForDispatchError):
                    await service.request_dispatch(u_pax1, ride_cancelled.id)

                with pytest.raises(InvalidRideStateForDispatchError):
                    await service.request_dispatch(u_pax2, ride_expired.id)
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 2. Candidate Revalidation Under Lock Tests
# ===========================================================================
class TestDispatchRevalidationUnderLock:
    """Verify that candidate revalidation filters drivers who changed eligibility after discovery."""

    @pytest.mark.asyncio
    async def test_revalidation_skips_driver_who_went_offline_and_picks_next(self) -> None:
        """
        If closest driver went OFFLINE between discovery and assignment,
        revalidation rejects them and falls back to the next eligible driver.
        """
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # D1 is closest (~500m)
                u_1, p_1, _, _ = await _create_test_driver(
                    session, prefix="reval_1", latitude=pickup_lat + 0.0045, longitude=pickup_lon
                )
                # D2 is next closest (~1500m)
                u_2, p_2, _, _ = await _create_test_driver(
                    session, prefix="reval_2", latitude=pickup_lat + 0.0135, longitude=pickup_lon
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_reval")
                emails.extend([u_1.email, u_2.email, u_pax.email])

                # Simulate D1 going OFFLINE immediately
                p_1.availability_status = DriverAvailabilityStatus.OFFLINE

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)
                dispatch = await service.request_dispatch(u_pax, ride.id)

                assert dispatch.status == DispatchStatus.MATCHED
                assert dispatch.driver_profile_id == p_2.id, (
                    "D1 is OFFLINE, so dispatch must safely skip to D2"
                )
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_revalidation_skips_driver_with_stale_location(self) -> None:
        """If closest driver's location became stale (>10 mins ago), revalidation skips them."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # Driver has stale location (15 min ago)
                u_stale, p_stale, _, _ = await _create_test_driver(
                    session,
                    prefix="reval_stale",
                    latitude=pickup_lat + 0.005,
                    longitude=pickup_lon,
                    location_minutes_ago=15.0,
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_stale")
                emails.extend([u_stale.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)
                dispatch = await service.request_dispatch(u_pax, ride.id)

                assert dispatch.status == DispatchStatus.NO_DRIVERS_FOUND
                assert dispatch.driver_profile_id is None
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 3. Driver Exclusivity & Partial Unique Index Tests
# ===========================================================================
class TestDispatchDriverExclusivity:
    """Verify that a driver cannot be provisionally matched to multiple dispatches."""

    @pytest.mark.asyncio
    async def test_driver_exclusivity_prevents_dual_assignment(self) -> None:
        """
        When Driver D is matched to Ride 1, a dispatch attempt for Ride 2
        must NOT assign Driver D.
        """
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(
                    session, prefix="excl_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax1, ride1 = await _create_test_ride(session, prefix="pax_excl1")
                u_pax2, ride2 = await _create_test_ride(session, prefix="pax_excl2")
                emails.extend([u_drv.email, u_pax1.email, u_pax2.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)

                # Dispatch Ride 1 -> matches Driver D
                disp1 = await service.request_dispatch(u_pax1, ride1.id)
                assert disp1.status == DispatchStatus.MATCHED
                assert disp1.driver_profile_id == p_drv.id

                # Dispatch Ride 2 -> Driver D is already MATCHED, so Ride 2 gets NO_DRIVERS_FOUND
                disp2 = await service.request_dispatch(u_pax2, ride2.id)
                assert disp2.status == DispatchStatus.NO_DRIVERS_FOUND
                assert disp2.driver_profile_id is None
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_cancelled_dispatch_releases_driver_reservation(self) -> None:
        """Cancelling Ride 1's dispatch releases Driver D so Ride 2 can match Driver D."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(
                    session, prefix="rel_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax1, ride1 = await _create_test_ride(session, prefix="pax_rel1")
                u_pax2, ride2 = await _create_test_ride(session, prefix="pax_rel2")
                emails.extend([u_drv.email, u_pax1.email, u_pax2.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)

                # 1. Match Ride 1 with Driver D
                disp1 = await service.request_dispatch(u_pax1, ride1.id)
                assert disp1.status == DispatchStatus.MATCHED

                # 2. Cancel Ride 1's dispatch
                cancelled_disp1 = await service.cancel_dispatch(u_pax1, disp1.id)
                assert cancelled_disp1.status == DispatchStatus.CANCELLED

                # 3. Dispatch Ride 2 -> Driver D is now released and gets matched!
                disp2 = await service.request_dispatch(u_pax2, ride2.id)
                assert disp2.status == DispatchStatus.MATCHED
                assert disp2.driver_profile_id == p_drv.id
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 4. RideRequest Exclusivity & Idempotency Tests
# ===========================================================================
class TestDispatchRideRequestExclusivityAndIdempotency:
    """Verify single active dispatch per ride and idempotent re-request."""

    @pytest.mark.asyncio
    async def test_repeated_dispatch_request_returns_existing_matched_dispatch(self) -> None:
        """Calling request_dispatch multiple times for the same ride returns existing dispatch idempotently."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(
                    session, prefix="idem_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_idem")
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)

                # First call creates MATCHED dispatch
                disp1 = await service.request_dispatch(u_pax, ride.id)
                assert disp1.status == DispatchStatus.MATCHED

                # Second call returns existing MATCHED dispatch without error
                disp2 = await service.request_dispatch(u_pax, ride.id)
                assert disp2.status == DispatchStatus.MATCHED
                assert disp2.id == disp1.id
                assert disp2.driver_profile_id == disp1.driver_profile_id
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 5. State Machine & Cancellation Cascade Tests
# ===========================================================================
class TestDispatchStateMachineAndCascades:
    """Verify state transitions, idempotency, and cancellation cascades."""

    @pytest.mark.asyncio
    async def test_idempotent_cancellation(self) -> None:
        """Calling cancel_dispatch on an already CANCELLED dispatch returns it cleanly."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, _, _, _ = await _create_test_driver(
                    session, prefix="canc_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_canc")
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                service = DispatchService(session)
                disp = await service.request_dispatch(u_pax, ride.id)
                assert disp.status == DispatchStatus.MATCHED

                canc1 = await service.cancel_dispatch(
                    u_pax, disp.id, DispatchCancelRequest(cancellation_reason="Changed plans")
                )
                assert canc1.status == DispatchStatus.CANCELLED
                assert canc1.cancelled_at is not None

                # Second cancel call is idempotent
                canc2 = await service.cancel_dispatch(u_pax, disp.id)
                assert canc2.status == DispatchStatus.CANCELLED
                assert canc2.id == canc1.id
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_cancelling_ride_request_cancels_active_dispatch(self) -> None:
        """Cancelling the parent RideRequest cascades cancellation to its active dispatch."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(
                    session, prefix="casc_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_casc")
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                disp_service = DispatchService(session)
                ride_service = RideService(session)

                # 1. Dispatch ride -> MATCHED
                disp = await disp_service.request_dispatch(u_pax, ride.id)
                assert disp.status == DispatchStatus.MATCHED

                # 2. Cancel parent RideRequest via RideService
                await ride_service.cancel_ride_request(
                    u_pax, ride.id, RideCancelRequest(cancellation_reason="Test cancel")
                )

                # 3. Verify dispatch was automatically cancelled
                updated_disp = await disp_service.get_dispatch(u_pax, disp.id)
                assert updated_disp.status == DispatchStatus.CANCELLED
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_user_deactivation_cancels_active_dispatches(self) -> None:
        """Passenger deactivating account cancels active ride and its active dispatch."""
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, _, _, _ = await _create_test_driver(
                    session, prefix="deact_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_deact")
                emails.extend([u_drv.email, u_pax.email])

        try:
            async with async_session_factory() as session:
                disp_service = DispatchService(session)
                user_service = UserService(session)

                disp = await disp_service.request_dispatch(u_pax, ride.id)
                assert disp.status == DispatchStatus.MATCHED

                # Deactivate passenger
                await user_service.deactivate_account(
                    u_pax, AccountDeactivateRequest(confirm=True)
                )

                # Verify dispatch is CANCELLED
                async with async_session_factory() as check_session:
                    stmt = select(RideDispatch).where(RideDispatch.id == disp.id)
                    d_row = (await check_session.execute(stmt)).scalar_one()
                    assert d_row.status == DispatchStatus.CANCELLED
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 6. Concurrency & Race Condition Tests
# ===========================================================================
class TestDispatchConcurrency:
    """Verify thread-safety and database-level serialization under concurrent load."""

    @pytest.mark.asyncio
    async def test_concurrent_dispatch_competition_for_single_driver(self) -> None:
        """
        Two ride requests simultaneously attempt to dispatch the same single nearby driver.
        Concurrency guarantee: Exactly ONE ride matches the driver; the other gets NO_DRIVERS_FOUND.
        """
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(
                    session, prefix="race_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax1, ride1 = await _create_test_ride(session, prefix="pax_race1")
                u_pax2, ride2 = await _create_test_ride(session, prefix="pax_race2")
                emails.extend([u_drv.email, u_pax1.email, u_pax2.email])

        try:
            async def run_dispatch(pax: User, r_id: uuid.UUID):
                async with async_session_factory() as s:
                    srv = DispatchService(s)
                    return await srv.request_dispatch(pax, r_id)

            res1, res2 = await asyncio.gather(
                run_dispatch(u_pax1, ride1.id),
                run_dispatch(u_pax2, ride2.id),
            )

            statuses = [res1.status, res2.status]
            assert DispatchStatus.MATCHED in statuses, "One ride must successfully match the driver"
            assert DispatchStatus.NO_DRIVERS_FOUND in statuses, "The other ride must receive NO_DRIVERS_FOUND"

            # Exactly one matched dispatch has driver_profile_id set
            matched_dispatches = [r for r in [res1, res2] if r.status == DispatchStatus.MATCHED]
            assert len(matched_dispatches) == 1
            assert matched_dispatches[0].driver_profile_id == p_drv.id
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_concurrent_duplicate_dispatch_requests_for_same_ride(self) -> None:
        """
        Two simultaneous dispatch calls for the EXACT SAME ride request.
        Concurrency guarantee: Both succeed safely and return the same MATCHED dispatch.
        """
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_drv, p_drv, _, _ = await _create_test_driver(
                    session, prefix="dup_drv", latitude=pickup_lat + 0.005, longitude=pickup_lon
                )
                u_pax, ride = await _create_test_ride(session, prefix="pax_dup")
                emails.extend([u_drv.email, u_pax.email])

        try:
            async def run_dispatch():
                async with async_session_factory() as s:
                    srv = DispatchService(s)
                    return await srv.request_dispatch(u_pax, ride.id)

            res1, res2 = await asyncio.gather(run_dispatch(), run_dispatch())

            assert res1.status == DispatchStatus.MATCHED
            assert res2.status == DispatchStatus.MATCHED
            assert res1.id == res2.id, "Both concurrent requests must resolve to the single active dispatch"
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 7. Authorization & REST API Tests
# ===========================================================================
class TestDispatchAPIAndRBAC:
    """Verify API endpoints, authorization checks, IDOR protection, and error handling."""

    @pytest.mark.asyncio
    async def test_dispatch_api_endpoints_and_idor_protection(self) -> None:
        emails: list[str] = []
        pickup_lat, pickup_lon = 37.7749, -122.4194

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            tokens_pax1, email_pax1 = await _register_and_login(
                client, email=_email("api_pax1"), role="passenger"
            )
            tokens_pax2, email_pax2 = await _register_and_login(
                client, email=_email("api_pax2"), role="passenger"
            )
            tokens_drv, email_drv = await _register_and_login(
                client, email=_email("api_drv"), role="driver"
            )
            emails.extend([email_pax1, email_pax2, email_drv])

            # Provision profile & ride for Pax 1 via DB
            async with async_session_factory() as session:
                async with session.begin():
                    # Pax 1 user ID
                    u_pax1 = (
                        await session.execute(
                            select(User).where(User.email == email_pax1)
                        )
                    ).scalar_one()
                    p_pax1 = PassengerProfile(
                        user_id=u_pax1.id, full_name="Pax 1", phone_number=_phone()
                    )
                    session.add(p_pax1)

                    now = datetime.now(timezone.utc)
                    ride = RideRequest(
                        passenger_id=u_pax1.id,
                        pickup_address="Market St",
                        pickup_latitude=pickup_lat,
                        pickup_longitude=pickup_lon,
                        pickup_location=make_wgs84_point(pickup_lon, pickup_lat),
                        dropoff_address="Mission St",
                        dropoff_latitude=pickup_lat + 0.01,
                        dropoff_longitude=pickup_lon + 0.01,
                        dropoff_location=make_wgs84_point(pickup_lon + 0.01, pickup_lat + 0.01),
                        ride_type=RideType.STANDARD,
                        passenger_count=1,
                        status=RideRequestStatus.REQUESTED,
                        requested_at=now,
                        expires_at=now + timedelta(minutes=15),
                    )
                    session.add(ride)
                    await session.flush()
                    ride_id = ride.id

            try:
                # 1. Unauthenticated request rejected (401)
                r_unauth = await client.post(f"/api/v1/dispatch/rides/{ride_id}")
                assert r_unauth.status_code == 401

                # 2. Driver role cannot initiate passenger ride dispatch (403)
                r_drv = await client.post(
                    f"/api/v1/dispatch/rides/{ride_id}", headers=_headers(tokens_drv)
                )
                assert r_drv.status_code == 403

                # 3. IDOR protection: Pax 2 cannot dispatch Pax 1's ride (403)
                r_idor = await client.post(
                    f"/api/v1/dispatch/rides/{ride_id}", headers=_headers(tokens_pax2)
                )
                assert r_idor.status_code == 403

                # 4. Owning Pax 1 initiates dispatch -> 200 OK (NO_DRIVERS_FOUND since no driver in radius)
                r_ok = await client.post(
                    f"/api/v1/dispatch/rides/{ride_id}", headers=_headers(tokens_pax1)
                )
                assert r_ok.status_code == 200, r_ok.text
                disp_data = r_ok.json()
                assert disp_data["status"] == "no_drivers_found"
                disp_id = disp_data["id"]

                # 5. Pax 2 cannot view Pax 1's dispatch (403)
                r_view_idor = await client.get(
                    f"/api/v1/dispatch/{disp_id}", headers=_headers(tokens_pax2)
                )
                assert r_view_idor.status_code == 403

                # 6. Owning Pax 1 can view dispatch (200 OK)
                r_view = await client.get(
                    f"/api/v1/dispatch/{disp_id}", headers=_headers(tokens_pax1)
                )
                assert r_view.status_code == 200
                assert r_view.json()["id"] == disp_id

                # 7. GET /api/v1/rides/{ride_id}/dispatch endpoint works
                r_ride_disp = await client.get(
                    f"/api/v1/rides/{ride_id}/dispatch", headers=_headers(tokens_pax1)
                )
                assert r_ride_disp.status_code == 200
                assert r_ride_disp.json()["id"] == disp_id
            finally:
                await _cleanup_users(emails)
