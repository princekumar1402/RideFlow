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

from app.modules.dispatch.models import DispatchStatus, RideDispatch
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
            .where(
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
            )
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
    ) -> RideDispatch:
        """Transition dispatch to MATCHED with provisionally assigned driver."""
        dispatch.status = DispatchStatus.MATCHED
        dispatch.driver_profile_id = driver_profile_id
        dispatch.candidate_distance = candidate_distance
        dispatch.assigned_at = assigned_at
        dispatch.notes = None
        await self.session.flush()
        return dispatch

    async def mark_completed(
        self,
        dispatch: RideDispatch,
    ) -> RideDispatch:
        """Transition dispatch to COMPLETED after associated Trip finishes, releasing driver exclusivity."""
        dispatch.status = DispatchStatus.COMPLETED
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
        await self.session.flush()
        return dispatch


# Backward-compatible aliases
MatchingRepository = DispatchRepository
