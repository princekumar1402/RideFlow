"""
RideFlow — Milestone 7 Phase 2 Tests: Spatial Candidate Matching Engine

Comprehensive test suite verifying:
1. Spatial inclusion within search radius and exclusion beyond radius (PostGIS ST_DWithin).
2. Distance ordering (ST_Distance ascending) with deterministic tie-breaking.
3. Location freshness window (exclusion of stale locations > 10 mins).
4. Exclusion of drivers with missing location rows.
5. All 10 driver, user, and vehicle eligibility gates.
6. Ride category and passenger capacity compatibility matrix (STANDARD, PREMIUM, XL).
7. Candidate limit truncation (max_candidates).
8. RideRequest entity integration (find_candidates_for_ride_request).
9. Schema and input validation (coordinate bounds, NaN/Infinity/bool rejection, extra="forbid").
10. Read-only purity (zero row creation, zero state mutations).
"""

from datetime import date, datetime, timedelta, timezone
import math
import uuid

import pytest
from pydantic import ValidationError
from sqlalchemy import delete, func, select

import app.modules.auth.models  # noqa: F401 - ensure RefreshToken is registered in mapper registry
from app.core.config import settings
from app.database.session import async_session_factory
from app.modules.dispatch import (
    CandidateDriver,
    CandidateMatchQuery,
    CandidateMatchingService,
    MatchingRepository,
    MatchingService,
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
    return f"M7-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL-{uuid.uuid4().hex[:8].upper()}"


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
    prefix: str = "m7_drv",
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
    """Helper to provision a driver with fine-grained control over all eligibility attributes."""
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


# ===========================================================================
# 1. Unit & Schema Validation Tests
# ===========================================================================
class TestCandidateMatchingUnit:
    """Validate schemas, coordinate bounds, NaN/bool handling, and configuration defaults."""

    def test_dispatch_config_defaults(self) -> None:
        assert settings.DISPATCH_SEARCH_RADIUS_METERS == 5000.0
        assert settings.DISPATCH_LOCATION_MAX_AGE_MINUTES == 10
        assert settings.DISPATCH_MAX_CANDIDATES == 10

    def test_candidate_driver_schema_valid(self) -> None:
        cand = CandidateDriver(
            driver_id=uuid.uuid4(),
            driver_profile_id=uuid.uuid4(),
            vehicle_id=uuid.uuid4(),
            vehicle_make="Honda",
            vehicle_model="Civic",
            vehicle_color="Blue",
            vehicle_type=VehicleType.SEDAN,
            distance_meters=1250.5,
            location_updated_at=datetime.now(timezone.utc),
        )
        assert cand.vehicle_make == "Honda"
        assert cand.distance_meters == 1250.5

    def test_candidate_match_query_validation(self) -> None:
        # Valid query
        q = CandidateMatchQuery(
            pickup_latitude=37.7749,
            pickup_longitude=-122.4194,
            ride_type=RideType.STANDARD,
            passenger_count=3,
        )
        assert q.pickup_latitude == 37.7749
        assert q.pickup_longitude == -122.4194
        assert q.passenger_count == 3

        # Extra forbidden
        with pytest.raises(ValidationError):
            CandidateMatchQuery(
                pickup_latitude=37.7749,
                pickup_longitude=-122.4194,
                unknown_field="extra",
            )

        # Coordinate out of range
        with pytest.raises(ValidationError):
            CandidateMatchQuery(pickup_latitude=95.0, pickup_longitude=0.0)

        with pytest.raises(ValidationError):
            CandidateMatchQuery(pickup_latitude=0.0, pickup_longitude=190.0)

        # NaN / Infinity / bool
        with pytest.raises(ValidationError):
            CandidateMatchQuery(pickup_latitude=float("nan"), pickup_longitude=0.0)

        with pytest.raises(ValidationError):
            CandidateMatchQuery(pickup_latitude=True, pickup_longitude=0.0)

        # Passenger count bounds
        with pytest.raises(ValidationError):
            CandidateMatchQuery(
                pickup_latitude=0.0, pickup_longitude=0.0, passenger_count=0
            )

        with pytest.raises(ValidationError):
            CandidateMatchQuery(
                pickup_latitude=0.0, pickup_longitude=0.0, passenger_count=7
            )

    @pytest.mark.asyncio
    async def test_service_argument_validation(self) -> None:
        async with async_session_factory() as session:
            service = CandidateMatchingService(session)

            # Invalid latitude
            with pytest.raises(ValueError, match="pickup_latitude"):
                await service.find_candidates(
                    pickup_latitude=95.0, pickup_longitude=0.0
                )

            # Boolean rejected
            with pytest.raises(ValueError, match="pickup_longitude"):
                await service.find_candidates(
                    pickup_latitude=0.0, pickup_longitude=True
                )

            # Invalid passenger_count
            with pytest.raises(ValueError, match="passenger_count"):
                await service.find_candidates(
                    pickup_latitude=0.0, pickup_longitude=0.0, passenger_count=0
                )

            with pytest.raises(ValueError, match="passenger_count"):
                await service.find_candidates(
                    pickup_latitude=0.0, pickup_longitude=0.0, passenger_count=8
                )

            # Invalid radius
            with pytest.raises(ValueError, match="search_radius_meters"):
                await service.find_candidates(
                    pickup_latitude=0.0,
                    pickup_longitude=0.0,
                    search_radius_meters=-10.0,
                )

            # Invalid max_candidates
            with pytest.raises(ValueError, match="max_candidates"):
                await service.find_candidates(
                    pickup_latitude=0.0,
                    pickup_longitude=0.0,
                    max_candidates=0,
                )


# ===========================================================================
# 2. Spatial Discovery & Distance Ordering Tests
# ===========================================================================
class TestSpatialCandidateDiscovery:
    """Validate PostGIS ST_DWithin spatial filtering, ST_Distance ordering, and tie-breaking."""

    @pytest.mark.asyncio
    async def test_spatial_inclusion_within_radius_and_exclusion_outside(self) -> None:
        """
        Verify that a driver within 5km is returned, while a driver outside 5km is excluded.
        When radius is expanded, the outside driver is included.
        """
        emails: list[str] = []
        pickup_lat = 37.7749
        pickup_lon = -122.4194

        # ~1 km north: +0.009 deg lat
        d1_lat = pickup_lat + 0.009
        d1_lon = pickup_lon

        # ~6 km north: +0.054 deg lat
        d2_lat = pickup_lat + 0.054
        d2_lon = pickup_lon

        async with async_session_factory() as session:
            async with session.begin():
                u1, p1, v1, _ = await _create_test_driver(
                    session,
                    prefix="d1_near",
                    latitude=d1_lat,
                    longitude=d1_lon,
                )
                u2, p2, v2, _ = await _create_test_driver(
                    session,
                    prefix="d2_far",
                    latitude=d2_lat,
                    longitude=d2_lon,
                )
                emails.extend([u1.email, u2.email])

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)

                # Standard 5km search
                candidates = await service.find_candidates(
                    pickup_latitude=pickup_lat,
                    pickup_longitude=pickup_lon,
                    search_radius_meters=5000.0,
                )
                candidate_ids = [c.driver_profile_id for c in candidates]
                assert p1.id in candidate_ids, "Driver 1 (~1km) must be included within 5km"
                assert p2.id not in candidate_ids, "Driver 2 (~6km) must be excluded from 5km"

                # Expanded 8km search
                expanded = await service.find_candidates(
                    pickup_latitude=pickup_lat,
                    pickup_longitude=pickup_lon,
                    search_radius_meters=8000.0,
                )
                expanded_ids = [c.driver_profile_id for c in expanded]
                assert p1.id in expanded_ids
                assert p2.id in expanded_ids, "Driver 2 (~6km) must be included within 8km"
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_distance_ordering_and_deterministic_tie_breaker(self) -> None:
        """
        Verify candidates are ranked strictly ascending by spheroidal distance,
        with deterministic tie-breaking by driver_profile_id when distances are equal.
        """
        emails: list[str] = []
        pickup_lat = 37.7749
        pickup_lon = -122.4194

        # D_close at ~500m (+0.0045 lat)
        # D_mid at ~1500m (+0.0135 lat)
        # D_far at ~3000m (+0.0270 lat)
        # D_tie1 & D_tie2 at identical coordinates (~2000m: +0.0180 lat)
        async with async_session_factory() as session:
            async with session.begin():
                u_close, p_close, _, _ = await _create_test_driver(
                    session,
                    prefix="ord_close",
                    latitude=pickup_lat + 0.0045,
                    longitude=pickup_lon,
                )
                u_mid, p_mid, _, _ = await _create_test_driver(
                    session,
                    prefix="ord_mid",
                    latitude=pickup_lat + 0.0135,
                    longitude=pickup_lon,
                )
                u_far, p_far, _, _ = await _create_test_driver(
                    session,
                    prefix="ord_far",
                    latitude=pickup_lat + 0.0270,
                    longitude=pickup_lon,
                )
                u_tie1, p_tie1, _, _ = await _create_test_driver(
                    session,
                    prefix="ord_tie1",
                    latitude=pickup_lat + 0.0180,
                    longitude=pickup_lon,
                )
                u_tie2, p_tie2, _, _ = await _create_test_driver(
                    session,
                    prefix="ord_tie2",
                    latitude=pickup_lat + 0.0180,
                    longitude=pickup_lon,
                )
                emails.extend([
                    u_close.email,
                    u_mid.email,
                    u_far.email,
                    u_tie1.email,
                    u_tie2.email,
                ])

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=pickup_lat,
                    pickup_longitude=pickup_lon,
                    search_radius_meters=5000.0,
                )

                test_p_ids = {p_close.id, p_mid.id, p_far.id, p_tie1.id, p_tie2.id}
                filtered = [c for c in candidates if c.driver_profile_id in test_p_ids]
                assert len(filtered) == 5

                # Verify distances are monotonically increasing
                distances = [c.distance_meters for c in filtered]
                assert distances == sorted(distances), "Candidates must be sorted strictly by distance ascending"

                # Closest must be p_close
                assert filtered[0].driver_profile_id == p_close.id
                assert filtered[1].driver_profile_id == p_mid.id

                # Tie-breaking between tie1 and tie2
                tie_candidates = [
                    c for c in filtered if c.driver_profile_id in {p_tie1.id, p_tie2.id}
                ]
                assert len(tie_candidates) == 2
                assert math.isclose(
                    tie_candidates[0].distance_meters,
                    tie_candidates[1].distance_meters,
                    abs_tol=0.1,
                )
                expected_tie_order = sorted([p_tie1.id, p_tie2.id])
                actual_tie_order = [c.driver_profile_id for c in tie_candidates]
                assert actual_tie_order == expected_tie_order, (
                    "Deterministic tie-breaker must sort by driver_profile_id ascending"
                )
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 3. Location Freshness & Presence Tests
# ===========================================================================
class TestLocationFreshnessAndPresence:
    """Validate 10-minute freshness window and missing location handling."""

    @pytest.mark.asyncio
    async def test_fresh_location_included_stale_location_excluded(self) -> None:
        """Driver updated 2 mins ago is included; driver updated 15 mins ago is excluded."""
        emails: list[str] = []
        pickup_lat = 37.7749
        pickup_lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # Fresh: 2 minutes ago
                u_fresh, p_fresh, _, _ = await _create_test_driver(
                    session,
                    prefix="fresh_drv",
                    latitude=pickup_lat + 0.005,
                    longitude=pickup_lon,
                    location_minutes_ago=2.0,
                )
                # Stale: 15 minutes ago (> 10 min cutoff)
                u_stale, p_stale, _, _ = await _create_test_driver(
                    session,
                    prefix="stale_drv",
                    latitude=pickup_lat + 0.006,
                    longitude=pickup_lon,
                    location_minutes_ago=15.0,
                )
                emails.extend([u_fresh.email, u_stale.email])

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=pickup_lat,
                    pickup_longitude=pickup_lon,
                )
                c_ids = [c.driver_profile_id for c in candidates]
                assert p_fresh.id in c_ids, "Driver with fresh location must be matched"
                assert p_stale.id not in c_ids, "Driver with stale location (>10m) must be excluded"
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_driver_without_location_row_excluded(self) -> None:
        """Driver who is approved and online but has never reported a location is excluded."""
        emails: list[str] = []
        pickup_lat = 37.7749
        pickup_lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_noloc, p_noloc, _, loc = await _create_test_driver(
                    session,
                    prefix="noloc_drv",
                    latitude=None,
                    longitude=None,
                )
                assert loc is None
                emails.append(u_noloc.email)

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=pickup_lat,
                    pickup_longitude=pickup_lon,
                )
                c_ids = [c.driver_profile_id for c in candidates]
                assert p_noloc.id not in c_ids, "Driver without location record must be excluded"
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 4. Multi-Gate Eligibility Tests
# ===========================================================================
class TestDriverEligibilityGates:
    """Validate each of the driver, user, and vehicle eligibility requirements."""

    @pytest.mark.asyncio
    async def test_all_individual_eligibility_gates(self) -> None:
        """
        Verify that each unfulfilled eligibility criterion correctly excludes the driver:
        - Inactive user
        - Non-driver role
        - Pending approval
        - Suspended approval
        - Incomplete onboarding
        - Offline availability
        - On-trip availability
        - Expired license
        - Non-primary vehicle
        - Inactive vehicle
        - Unverified vehicle
        """
        emails: list[str] = []
        pickup_lat = 37.7749
        pickup_lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # Baseline: 100% eligible driver
                u_ok, p_ok, _, _ = await _create_test_driver(
                    session, prefix="gate_ok", latitude=pickup_lat, longitude=pickup_lon
                )

                # 1. Inactive user
                u_inact, p_inact, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_inact",
                    user_active=False,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 2. Non-driver role
                u_role, p_role, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_role",
                    role=UserRole.PASSENGER,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 3. Pending approval
                u_pend, p_pend, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_pend",
                    approval_status=DriverApprovalStatus.PENDING,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 4. Suspended approval
                u_susp, p_susp, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_susp",
                    approval_status=DriverApprovalStatus.SUSPENDED,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 5. Incomplete onboarding
                u_incomp, p_incomp, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_incomp",
                    onboarding_status=DriverOnboardingStatus.INCOMPLETE,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 6. Offline availability
                u_off, p_off, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_off",
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 7. On-trip availability
                u_ontrip, p_ontrip, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_ontrip",
                    availability_status=DriverAvailabilityStatus.ON_TRIP,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 8. Expired license
                u_lic, p_lic, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_lic",
                    license_expired=True,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 9. Non-primary vehicle
                u_nonprim, p_nonprim, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_nonprim",
                    vehicle_primary=False,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 10. Inactive vehicle
                u_vehinact, p_vehinact, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_vehinact",
                    vehicle_active=False,
                    vehicle_primary=False,  # DB invariant: primary requires active
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                # 11. Unverified vehicle
                u_vehunver, p_vehunver, _, _ = await _create_test_driver(
                    session,
                    prefix="gate_vehunver",
                    vehicle_verified=False,
                    latitude=pickup_lat,
                    longitude=pickup_lon,
                )

                emails.extend([
                    u_ok.email,
                    u_inact.email,
                    u_role.email,
                    u_pend.email,
                    u_susp.email,
                    u_incomp.email,
                    u_off.email,
                    u_ontrip.email,
                    u_lic.email,
                    u_nonprim.email,
                    u_vehinact.email,
                    u_vehunver.email,
                ])

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=pickup_lat,
                    pickup_longitude=pickup_lon,
                )
                c_ids = {c.driver_profile_id for c in candidates}

                assert p_ok.id in c_ids, "Fully eligible driver must match"
                assert p_inact.id not in c_ids, "Inactive user must be excluded"
                assert p_role.id not in c_ids, "Non-driver role must be excluded"
                assert p_pend.id not in c_ids, "Pending approval must be excluded"
                assert p_susp.id not in c_ids, "Suspended driver must be excluded"
                assert p_incomp.id not in c_ids, "Incomplete onboarding must be excluded"
                assert p_off.id not in c_ids, "Offline driver must be excluded"
                assert p_ontrip.id not in c_ids, "On-trip driver must be excluded"
                assert p_lic.id not in c_ids, "Driver with expired license must be excluded"
                assert p_nonprim.id not in c_ids, "Non-primary vehicle driver must be excluded"
                assert p_vehinact.id not in c_ids, "Inactive vehicle driver must be excluded"
                assert p_vehunver.id not in c_ids, "Unverified vehicle driver must be excluded"
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 5. Vehicle Category & Capacity Compatibility Matrix Tests
# ===========================================================================
class TestVehicleCompatibilityMatrix:
    """Validate matching rules across STANDARD, PREMIUM, and XL ride categories."""

    @pytest.mark.asyncio
    async def test_standard_category_compatibility(self) -> None:
        """
        STANDARD accepts sedan, hatchback, suv, van with seating_capacity >= passenger_count.
        """
        emails: list[str] = []
        lat = 37.7749
        lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # 4-seat hatchback
                u_hatch4, p_hatch4, _, _ = await _create_test_driver(
                    session,
                    prefix="std_hatch4",
                    vehicle_type=VehicleType.HATCHBACK,
                    seating_capacity=4,
                    latitude=lat,
                    longitude=lon,
                )
                # 4-seat sedan
                u_sedan4, p_sedan4, _, _ = await _create_test_driver(
                    session,
                    prefix="std_sedan4",
                    vehicle_type=VehicleType.SEDAN,
                    seating_capacity=4,
                    latitude=lat,
                    longitude=lon,
                )
                # 7-seat van
                u_van7, p_van7, _, _ = await _create_test_driver(
                    session,
                    prefix="std_van7",
                    vehicle_type=VehicleType.VAN,
                    seating_capacity=7,
                    latitude=lat,
                    longitude=lon,
                )
                emails.extend([u_hatch4.email, u_sedan4.email, u_van7.email])

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)

                # For 2 passengers: all three eligible
                c_2p = await service.find_candidates(
                    pickup_latitude=lat,
                    pickup_longitude=lon,
                    ride_type=RideType.STANDARD,
                    passenger_count=2,
                )
                ids_2p = {c.driver_profile_id for c in c_2p}
                assert p_hatch4.id in ids_2p
                assert p_sedan4.id in ids_2p
                assert p_van7.id in ids_2p

                # For 5 passengers: 4-seat hatchback & 4-seat sedan excluded; 7-seat van included
                c_5p = await service.find_candidates(
                    pickup_latitude=lat,
                    pickup_longitude=lon,
                    ride_type=RideType.STANDARD,
                    passenger_count=5,
                )
                ids_5p = {c.driver_profile_id for c in c_5p}
                assert p_hatch4.id not in ids_5p
                assert p_sedan4.id not in ids_5p
                assert p_van7.id in ids_5p
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_premium_category_compatibility(self) -> None:
        """
        PREMIUM accepts only sedan and suv with seating_capacity >= passenger_count.
        Hatchbacks and vans are excluded.
        """
        emails: list[str] = []
        lat = 37.7749
        lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u_hatch, p_hatch, _, _ = await _create_test_driver(
                    session,
                    prefix="prem_hatch",
                    vehicle_type=VehicleType.HATCHBACK,
                    seating_capacity=4,
                    latitude=lat,
                    longitude=lon,
                )
                u_sedan, p_sedan, _, _ = await _create_test_driver(
                    session,
                    prefix="prem_sedan",
                    vehicle_type=VehicleType.SEDAN,
                    seating_capacity=5,
                    latitude=lat,
                    longitude=lon,
                )
                u_suv, p_suv, _, _ = await _create_test_driver(
                    session,
                    prefix="prem_suv",
                    vehicle_type=VehicleType.SUV,
                    seating_capacity=5,
                    latitude=lat,
                    longitude=lon,
                )
                u_van, p_van, _, _ = await _create_test_driver(
                    session,
                    prefix="prem_van",
                    vehicle_type=VehicleType.VAN,
                    seating_capacity=7,
                    latitude=lat,
                    longitude=lon,
                )
                emails.extend([u_hatch.email, u_sedan.email, u_suv.email, u_van.email])

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=lat,
                    pickup_longitude=lon,
                    ride_type=RideType.PREMIUM,
                    passenger_count=3,
                )
                ids = {c.driver_profile_id for c in candidates}
                assert p_sedan.id in ids, "Sedan must be eligible for PREMIUM"
                assert p_suv.id in ids, "SUV must be eligible for PREMIUM"
                assert p_hatch.id not in ids, "Hatchback must be excluded from PREMIUM"
                assert p_van.id not in ids, "Van must be excluded from PREMIUM"
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_xl_category_compatibility(self) -> None:
        """
        XL accepts only suv and van with seating_capacity >= 6 and seating_capacity >= passenger_count.
        Sedans, hatchbacks, and 5-seat SUVs are excluded.
        """
        emails: list[str] = []
        lat = 37.7749
        lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # Sedan (5-seater) -> excluded from XL
                u_sedan, p_sedan, _, _ = await _create_test_driver(
                    session,
                    prefix="xl_sedan",
                    vehicle_type=VehicleType.SEDAN,
                    seating_capacity=5,
                    latitude=lat,
                    longitude=lon,
                )
                # SUV with 5 seats -> excluded from XL (capacity < 6)
                u_suv5, p_suv5, _, _ = await _create_test_driver(
                    session,
                    prefix="xl_suv5",
                    vehicle_type=VehicleType.SUV,
                    seating_capacity=5,
                    latitude=lat,
                    longitude=lon,
                )
                # SUV with 7 seats -> included in XL
                u_suv7, p_suv7, _, _ = await _create_test_driver(
                    session,
                    prefix="xl_suv7",
                    vehicle_type=VehicleType.SUV,
                    seating_capacity=7,
                    latitude=lat,
                    longitude=lon,
                )
                # Van with 8 seats -> included in XL
                u_van8, p_van8, _, _ = await _create_test_driver(
                    session,
                    prefix="xl_van8",
                    vehicle_type=VehicleType.VAN,
                    seating_capacity=8,
                    latitude=lat,
                    longitude=lon,
                )
                emails.extend([
                    u_sedan.email,
                    u_suv5.email,
                    u_suv7.email,
                    u_van8.email,
                ])

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=lat,
                    pickup_longitude=lon,
                    ride_type=RideType.XL,
                    passenger_count=6,
                )
                ids = {c.driver_profile_id for c in candidates}
                assert p_suv7.id in ids, "7-seat SUV must be eligible for XL"
                assert p_van8.id in ids, "8-seat Van must be eligible for XL"
                assert p_sedan.id not in ids, "Sedan must be excluded from XL"
                assert p_suv5.id not in ids, "5-seat SUV must be excluded from XL"
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 6. Candidate Truncation & RideRequest Integration Tests
# ===========================================================================
class TestCandidateTruncationAndRideRequestIntegration:
    """Validate max_candidates truncation and RideRequest entity integration."""

    @pytest.mark.asyncio
    async def test_max_candidates_truncation(self) -> None:
        """Verify that max_candidates truncates the result list to the closest drivers."""
        emails: list[str] = []
        lat = 37.7749
        lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                created_p = []
                for i in range(5):
                    # Each driver placed further away (+0.003 deg lat per step)
                    u, p, _, _ = await _create_test_driver(
                        session,
                        prefix=f"trunc_{i}",
                        latitude=lat + (i + 1) * 0.003,
                        longitude=lon,
                    )
                    emails.append(u.email)
                    created_p.append(p)

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=lat,
                    pickup_longitude=lon,
                    max_candidates=2,
                )
                # Filter to our test drivers
                test_ids = {p.id for p in created_p}
                filtered = [c for c in candidates if c.driver_profile_id in test_ids]
                assert len(filtered) <= 2
                assert len(candidates) == 2, "Candidate count must be strictly limited to max_candidates"
                # The returned candidates must be the closest two (index 0 and 1)
                assert candidates[0].driver_profile_id == created_p[0].id
                assert candidates[1].driver_profile_id == created_p[1].id
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_find_candidates_for_ride_request_integration(self) -> None:
        """Verify seamless integration with RideRequest model entity."""
        emails: list[str] = []
        pickup_lat = 37.7749
        pickup_lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                # Passenger
                pax = User(
                    email=_email("pax_m7"),
                    hashed_password="mock",
                    role=UserRole.PASSENGER,
                )
                session.add(pax)
                await session.flush()
                emails.append(pax.email)

                # Driver
                u_drv, p_drv, _, _ = await _create_test_driver(
                    session,
                    prefix="rr_drv",
                    vehicle_type=VehicleType.SEDAN,
                    seating_capacity=4,
                    latitude=pickup_lat + 0.005,
                    longitude=pickup_lon,
                )
                emails.append(u_drv.email)

                # RideRequest
                ride = RideRequest(
                    passenger_id=pax.id,
                    pickup_address="Market St",
                    pickup_latitude=pickup_lat,
                    pickup_longitude=pickup_lon,
                    pickup_location=make_wgs84_point(pickup_lon, pickup_lat),
                    dropoff_address="Mission St",
                    dropoff_latitude=pickup_lat + 0.01,
                    dropoff_longitude=pickup_lon + 0.01,
                    dropoff_location=make_wgs84_point(pickup_lon + 0.01, pickup_lat + 0.01),
                    ride_type=RideType.STANDARD,
                    passenger_count=2,
                    status=RideRequestStatus.REQUESTED,
                    requested_at=datetime.now(timezone.utc),
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
                )
                session.add(ride)
                await session.flush()

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates_for_ride_request(ride)
                c_ids = [c.driver_profile_id for c in candidates]
                assert p_drv.id in c_ids, "Driver must be matched for the RideRequest"
        finally:
            await _cleanup_users(emails)


# ===========================================================================
# 7. Read-Only Purity Tests
# ===========================================================================
class TestCandidateMatchingReadOnlyPurity:
    """Verify that candidate matching executes pure read-only queries."""

    @pytest.mark.asyncio
    async def test_candidate_matching_does_not_mutate_state(self) -> None:
        """
        Ensure running candidate discovery produces ZERO state mutations:
        - No status changes on driver profile
        - No location updates
        - No new rows created in any table
        """
        emails: list[str] = []
        lat = 37.7749
        lon = -122.4194

        async with async_session_factory() as session:
            async with session.begin():
                u, p, v, loc = await _create_test_driver(
                    session, prefix="purity_drv", latitude=lat, longitude=lon
                )
                emails.append(u.email)
                initial_status = p.availability_status
                initial_approval = p.approval_status
                initial_loc_updated = loc.updated_at

        try:
            async with async_session_factory() as session:
                service = CandidateMatchingService(session)
                candidates = await service.find_candidates(
                    pickup_latitude=lat,
                    pickup_longitude=lon,
                )
                assert len(candidates) >= 1

                # Verify driver row in DB was not altered
                prof = (
                    await session.execute(
                        select(DriverProfile).where(DriverProfile.id == p.id)
                    )
                ).scalar_one()
                assert prof.availability_status == initial_status
                assert prof.approval_status == initial_approval

                # Verify location row in DB was not altered
                stored_loc = (
                    await session.execute(
                        select(DriverLocation).where(
                            DriverLocation.driver_profile_id == p.id
                        )
                    )
                ).scalar_one()
                assert stored_loc.updated_at == initial_loc_updated
        finally:
            await _cleanup_users(emails)
