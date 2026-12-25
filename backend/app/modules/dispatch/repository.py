"""
RideFlow — Dispatch Repository (Milestone 7, Phase 2 & Phase 3)

Persistence-only data access layer for spatial driver candidate discovery and
provisional dispatch lifecycle management.

Executes high-performance spatial queries with PostGIS ST_DWithin and ST_Distance,
leveraging the GIST index on driver_locations.location, enforcing full 10-gate
driver, user, and vehicle eligibility, and managing atomic provisional dispatch assignments
with row-level locking (`SELECT ... FOR UPDATE`).
"""

from datetime import datetime
from typing import Any
import uuid

from geoalchemy2 import Geography
from sqlalchemy import and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.dispatch.models import (
    DispatchAttemptOutcome,
    DispatchStatus,
    RideDispatch,
    RideDispatchAttempt,
)
from app.modules.dispatch.schemas import CandidateDriver
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.rides.models import RideType
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)


def get_vehicle_compatibility_filter(ride_type: RideType, passenger_count: int):
    """
    Return SQLAlchemy filter expression matching the requested ride type and passenger count
    against vehicle type and seating capacity.

    Matrix:
    - STANDARD: sedan, hatchback, suv, van with seating_capacity >= passenger_count
    - PREMIUM: sedan, suv with seating_capacity >= passenger_count
    - XL: suv, van with seating_capacity >= 6 and seating_capacity >= passenger_count
    """
    if ride_type == RideType.STANDARD:
        return and_(
            Vehicle.vehicle_type.in_([
                VehicleType.SEDAN,
                VehicleType.HATCHBACK,
                VehicleType.SUV,
                VehicleType.VAN,
            ]),
            Vehicle.seating_capacity >= passenger_count,
        )
    elif ride_type == RideType.PREMIUM:
        return and_(
            Vehicle.vehicle_type.in_([
                VehicleType.SEDAN,
                VehicleType.SUV,
            ]),
            Vehicle.seating_capacity >= passenger_count,
        )
    elif ride_type == RideType.XL:
        return and_(
            Vehicle.vehicle_type.in_([
                VehicleType.SUV,
                VehicleType.VAN,
            ]),
            Vehicle.seating_capacity >= 6,
            Vehicle.seating_capacity >= passenger_count,
        )
    else:
        raise ValueError(f"Unsupported ride_type: {ride_type}")


class DispatchRepository:
    """Data-access layer for spatial candidate discovery and RideDispatch entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # -----------------------------------------------------------------------
    # Spatial Candidate Discovery (Phase 2)
    # -----------------------------------------------------------------------
    async def find_eligible_candidates(
        self,
        *,
        pickup_latitude: float,
        pickup_longitude: float,
        ride_type: RideType,
        passenger_count: int,
        search_radius_meters: float,
        freshness_cutoff: datetime,
        max_candidates: int,
        exclude_ride_request_id: uuid.UUID | None = None,
    ) -> list[CandidateDriver]:
        """
        Query eligible nearby drivers for a pickup location using PostGIS spatial indexing.

        Eligibility gates enforced in SQL:
        1. User is active (users.is_active = true)
        2. User has DRIVER role (users.role = 'driver')
        3. Driver onboarding completed (driver_profiles.onboarding_status = 'completed')
        4. Driver trust-and-safety approved (driver_profiles.approval_status = 'approved')
        5. Driver operational status ONLINE (driver_profiles.availability_status = 'online')
        6. Driver license unexpired (driver_profiles.license_expiry_date > CURRENT_DATE)
        7. Vehicle is primary (vehicles.is_primary = true)
        8. Vehicle is active (vehicles.is_active = true)
        9. Vehicle is verified (vehicles.verification_status = 'verified')
        10. Vehicle category and capacity compatible with ride_type & passenger_count
        11. Location freshness (driver_locations.updated_at >= freshness_cutoff)
        12. Spatial proximity: within search_radius_meters via ST_DWithin (hits GIST index)
        13. Excludes drivers with active provisional MATCHED dispatches

        Ordering:
        - Primary: Spheroidal surface distance ST_Distance ascending
        - Deterministic tie-breaker: driver_profiles.id ascending
        - Limit: max_candidates
        """
        pickup_pt = cast(
            func.ST_SetSRID(func.ST_MakePoint(pickup_longitude, pickup_latitude), 4326),
            Geography(geometry_type="POINT", srid=4326),
        )

        distance_expr = func.ST_Distance(DriverLocation.location, pickup_pt).label("distance_meters")
        vehicle_filter = get_vehicle_compatibility_filter(ride_type, passenger_count)

        # Exclude drivers with an existing active provisional MATCHED dispatch
        has_active_matched_dispatch = (
            select(1)
            .where(
                RideDispatch.driver_profile_id == DriverProfile.id,
                RideDispatch.status == DispatchStatus.MATCHED,
            )
            .exists()
        )
        filters: list[Any] = [
            User.is_active.is_(True),
            User.role == UserRole.DRIVER,
            DriverProfile.approval_status == DriverApprovalStatus.APPROVED,
            DriverProfile.onboarding_status == DriverOnboardingStatus.COMPLETED,
            DriverProfile.availability_status == DriverAvailabilityStatus.ONLINE,
            DriverProfile.license_expiry_date.is_not(None),
            DriverProfile.license_expiry_date > func.current_date(),
            Vehicle.is_primary.is_(True),
            Vehicle.is_active.is_(True),
            Vehicle.verification_status == VehicleVerificationStatus.VERIFIED,
            vehicle_filter,
            DriverLocation.updated_at >= freshness_cutoff,
            func.ST_DWithin(DriverLocation.location, pickup_pt, search_radius_meters),
            ~has_active_matched_dispatch,
        ]
        if exclude_ride_request_id is not None:
            already_attempted = (
                select(1)
                .where(
                    RideDispatchAttempt.ride_request_id == exclude_ride_request_id,
                    RideDispatchAttempt.driver_profile_id == DriverProfile.id,
                )
                .exists()
            )
            filters.append(~already_attempted)

        stmt = (
            select(
                User.id.label("driver_id"),
                DriverProfile.id.label("driver_profile_id"),
                Vehicle.id.label("vehicle_id"),
                Vehicle.make.label("vehicle_make"),
                Vehicle.model.label("vehicle_model"),
                Vehicle.color.label("vehicle_color"),
                Vehicle.vehicle_type.label("vehicle_type"),
                distance_expr,
                DriverLocation.updated_at.label("location_updated_at"),
            )
            .select_from(DriverLocation)
            .join(DriverProfile, DriverProfile.id == DriverLocation.driver_profile_id)
            .join(User, User.id == DriverProfile.user_id)
            .join(Vehicle, Vehicle.driver_profile_id == DriverProfile.id)
            .where(*filters)
            .order_by(distance_expr.asc(), DriverProfile.id.asc())
            .limit(max_candidates)
        )

        results = await self.session.execute(stmt)
        candidates: list[CandidateDriver] = []
        for row in results:
            candidates.append(
                CandidateDriver(
                    driver_id=row.driver_id,
                    driver_profile_id=row.driver_profile_id,
                    vehicle_id=row.vehicle_id,
                    vehicle_make=row.vehicle_make,
                    vehicle_model=row.vehicle_model,
                    vehicle_color=row.vehicle_color,
                    vehicle_type=row.vehicle_type,
                    distance_meters=round(float(row.distance_meters), 2),
                    location_updated_at=row.location_updated_at,
                )
            )
        return candidates

    # -----------------------------------------------------------------------
    # Dispatch Lifecycle Persistence (Phase 3)
    # -----------------------------------------------------------------------
    async def create_dispatch(
        self,
        *,
        ride_request_id: uuid.UUID,
        driver_profile_id: uuid.UUID | None = None,
        status: DispatchStatus = DispatchStatus.SEARCHING,
        candidate_distance: float | None = None,
        assigned_at: datetime | None = None,
        notes: str | None = None,
    ) -> RideDispatch:
        """Create and flush a new RideDispatch record."""
        dispatch = RideDispatch(
            ride_request_id=ride_request_id,
            driver_profile_id=driver_profile_id,
            status=status,
            candidate_distance=candidate_distance,
            assigned_at=assigned_at,
            notes=notes,
        )
        self.session.add(dispatch)
        await self.session.flush()
        return dispatch

    async def get_by_id(self, dispatch_id: uuid.UUID) -> RideDispatch | None:
        """Fetch a RideDispatch by primary key ID."""
        stmt = (
            select(RideDispatch)
            .where(RideDispatch.id == dispatch_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(
        self, dispatch_id: uuid.UUID
    ) -> RideDispatch | None:
        """Fetch a RideDispatch by ID with a PostgreSQL row-level lock."""
        stmt = (
            select(RideDispatch)
            .where(RideDispatch.id == dispatch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_ride_request(
        self, ride_request_id: uuid.UUID
    ) -> RideDispatch | None:
        """Return the active (SEARCHING or MATCHED) dispatch for a ride request, if any."""
        stmt = (
            select(RideDispatch)
            .where(
                RideDispatch.ride_request_id == ride_request_id,
                RideDispatch.status.in_([
                    DispatchStatus.SEARCHING,
                    DispatchStatus.MATCHED,
                ]),
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_ride_request_for_update(
        self, ride_request_id: uuid.UUID
    ) -> RideDispatch | None:
        """Lock and return the active (SEARCHING or MATCHED) dispatch for a ride request."""
        stmt = (
            select(RideDispatch)
            .where(
                RideDispatch.ride_request_id == ride_request_id,
                RideDispatch.status.in_([
                    DispatchStatus.SEARCHING,
                    DispatchStatus.MATCHED,
                ]),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_driver(
        self, driver_profile_id: uuid.UUID
    ) -> RideDispatch | None:
        """Return the active provisionally MATCHED dispatch for a driver, if any."""
        stmt = (
            select(RideDispatch)
            .where(
                RideDispatch.driver_profile_id == driver_profile_id,
                RideDispatch.status == DispatchStatus.MATCHED,
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_driver_for_update(
        self, driver_profile_id: uuid.UUID
    ) -> RideDispatch | None:
        """Lock and return the active MATCHED dispatch for a driver, if any."""
        stmt = (
            select(RideDispatch)
            .where(
                RideDispatch.driver_profile_id == driver_profile_id,
                RideDispatch.status == DispatchStatus.MATCHED,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_latest_for_ride_request(
        self, ride_request_id: uuid.UUID
    ) -> RideDispatch | None:
        """Fetch the latest RideDispatch created for a given ride request."""
        stmt = (
            select(RideDispatch)
            .where(RideDispatch.ride_request_id == ride_request_id)
            .order_by(RideDispatch.created_at.desc(), RideDispatch.id.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def mark_matched(
        self,
        dispatch: RideDispatch,
        *,
        driver_profile_id: uuid.UUID,
        candidate_distance: float,
        assigned_at: datetime,
        offer_expires_at: datetime | None = None,
    ) -> RideDispatch:
        """Transition dispatch to MATCHED with provisionally assigned driver."""
        dispatch.status = DispatchStatus.MATCHED
        dispatch.driver_profile_id = driver_profile_id
        dispatch.candidate_distance = candidate_distance
        dispatch.assigned_at = assigned_at
        dispatch.offer_expires_at = offer_expires_at
        dispatch.notes = None
        await self.session.flush()
        return dispatch

    async def mark_completed(
        self,
        dispatch: RideDispatch,
    ) -> RideDispatch:
        """Transition dispatch to COMPLETED after associated Trip finishes, releasing driver exclusivity."""
        dispatch.status = DispatchStatus.COMPLETED
        dispatch.offer_expires_at = None
        await self.session.flush()
        return dispatch

    async def mark_no_drivers_found(
        self,
        dispatch: RideDispatch,
        *,
        notes: str | None = None,
    ) -> RideDispatch:
        """Transition dispatch to NO_DRIVERS_FOUND terminal state."""
        dispatch.status = DispatchStatus.NO_DRIVERS_FOUND
        dispatch.driver_profile_id = None
        dispatch.offer_expires_at = None
        dispatch.notes = notes
        await self.session.flush()
        return dispatch

    async def mark_cancelled(
        self,
        dispatch: RideDispatch,
        *,
        cancelled_at: datetime,
        cancellation_reason: str | None = None,
    ) -> RideDispatch:
        """Transition dispatch to CANCELLED and record timestamp/reason."""
        dispatch.status = DispatchStatus.CANCELLED
        dispatch.offer_expires_at = None
        dispatch.cancelled_at = cancelled_at
        dispatch.cancellation_reason = cancellation_reason
        await self.session.flush()
        return dispatch

    async def mark_expired(
        self,
        dispatch: RideDispatch,
    ) -> RideDispatch:
        """Transition dispatch to EXPIRED terminal state."""
        dispatch.status = DispatchStatus.EXPIRED
        dispatch.offer_expires_at = None
        await self.session.flush()
        return dispatch

    # -----------------------------------------------------------------------
    # Dispatch Attempt Tracking & Expiry Queries (M14C.3.2)
    # -----------------------------------------------------------------------
    async def count_attempts_for_ride(self, ride_request_id: uuid.UUID) -> int:
        """Return total lifetime offer attempts recorded for `ride_request_id`."""
        stmt = (
            select(func.count(RideDispatchAttempt.id))
            .select_from(RideDispatchAttempt)
            .where(RideDispatchAttempt.ride_request_id == ride_request_id)
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def create_attempt(
        self,
        *,
        ride_request_id: uuid.UUID,
        dispatch_id: uuid.UUID,
        driver_profile_id: uuid.UUID,
        attempt_number: int,
        offered_at: datetime,
        expires_at: datetime,
    ) -> RideDispatchAttempt:
        """Create and flush a new RideDispatchAttempt in `offered` state."""
        attempt = RideDispatchAttempt(
            ride_request_id=ride_request_id,
            dispatch_id=dispatch_id,
            driver_profile_id=driver_profile_id,
            attempt_number=attempt_number,
            outcome=DispatchAttemptOutcome.OFFERED,
            offered_at=offered_at,
            expires_at=expires_at,
        )
        self.session.add(attempt)
        await self.session.flush()
        return attempt

    async def get_open_offered_attempt_for_update(
        self,
        dispatch_id: uuid.UUID,
        *,
        driver_profile_id: uuid.UUID | None = None,
    ) -> RideDispatchAttempt | None:
        """Lock and fetch the active `offered` attempt for a dispatch."""
        filters: list[Any] = [
            RideDispatchAttempt.dispatch_id == dispatch_id,
            RideDispatchAttempt.outcome == DispatchAttemptOutcome.OFFERED,
        ]
        if driver_profile_id is not None:
            filters.append(RideDispatchAttempt.driver_profile_id == driver_profile_id)
        stmt = (
            select(RideDispatchAttempt)
            .where(*filters)
            .order_by(RideDispatchAttempt.attempt_number.desc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_attempt_for_ride_driver(
        self,
        ride_request_id: uuid.UUID,
        driver_profile_id: uuid.UUID,
    ) -> RideDispatchAttempt | None:
        """Fetch an attempt record for a `(ride_request_id, driver_profile_id)` pair."""
        stmt = select(RideDispatchAttempt).where(
            RideDispatchAttempt.ride_request_id == ride_request_id,
            RideDispatchAttempt.driver_profile_id == driver_profile_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def mark_attempt_outcome(
        self,
        attempt: RideDispatchAttempt,
        *,
        outcome: DispatchAttemptOutcome,
        responded_at: datetime,
        reason: str | None = None,
    ) -> RideDispatchAttempt:
        """Transition a RideDispatchAttempt to a terminal outcome and flush."""
        attempt.outcome = outcome
        attempt.responded_at = responded_at
        if reason is not None:
            attempt.reason = reason
        await self.session.flush()
        return attempt

    async def list_active_offers_for_driver(
        self,
        driver_profile_id: uuid.UUID,
        *,
        now: datetime,
    ) -> list[RideDispatch]:
        """Return unexpired MATCHED dispatches for `driver_profile_id` without accepted+ Trip."""
        from app.modules.trips.models import Trip, TripStatus

        has_non_created_trip = (
            select(1)
            .where(
                Trip.dispatch_id == RideDispatch.id,
                Trip.status != TripStatus.CREATED,
            )
            .exists()
        )
        stmt = (
            select(RideDispatch)
            .where(
                RideDispatch.driver_profile_id == driver_profile_id,
                RideDispatch.status == DispatchStatus.MATCHED,
                or_(
                    RideDispatch.offer_expires_at.is_(None),
                    RideDispatch.offer_expires_at > now,
                ),
                ~has_non_created_trip,
            )
            .order_by(RideDispatch.assigned_at.desc(), RideDispatch.created_at.desc())
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_expired_matched_dispatch_ids(
        self,
        *,
        now: datetime,
        limit: int,
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """
        Discover `(dispatch_id, ride_request_id)` pairs for expired MATCHED offers
        without acquiring row locks (preserving canonical lock order in worker).
        """
        stmt = (
            select(RideDispatch.id, RideDispatch.ride_request_id)
            .where(
                RideDispatch.status == DispatchStatus.MATCHED,
                RideDispatch.offer_expires_at.is_not(None),
                RideDispatch.offer_expires_at <= now,
            )
            .order_by(RideDispatch.offer_expires_at.asc())
            .limit(limit)
        )
        return [(row[0], row[1]) for row in (await self.session.execute(stmt)).all()]


# Backward-compatible aliases
MatchingRepository = DispatchRepository
