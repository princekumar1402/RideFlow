"""
RideFlow — Dispatch Service (Milestone 7, Phase 2 & Phase 3)

Implements:
- Read-only spatial candidate matching engine (Phase 2)
- Provisional driver assignment and dispatch lifecycle (Phase 3)
- Explicit validated state machine: SEARCHING -> MATCHED | NO_DRIVERS_FOUND | CANCELLED | EXPIRED
- Database-backed driver and ride request exclusivity guarantees
- Concurrency hardening with canonical lock order (`RideRequest` -> `DriverProfile`)
- Candidate revalidation at assignment time across all 10 eligibility gates
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
import logging
import math
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.dispatch.repository import DispatchRepository, MatchingRepository
from app.modules.dispatch.schemas import (
    CandidateDriver,
    DispatchCancelRequest,
    DispatchCreateRequest,
    DispatchRead,
)
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.repository import DriverLocationRepository, DriverRepository
from app.modules.rides.models import RideRequest, RideRequestStatus, RideType
from app.modules.rides.repository import RideRepository
from app.modules.users.models import User, UserRole
from app.modules.users.repository import UserRepository
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)
from app.utils.validators import validate_coordinate

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------
class DispatchError(Exception):
    """Base exception for dispatch domain operations."""


class DispatchNotFoundError(DispatchError):
    """Raised when a dispatch record is not found."""


class RideRequestNotFoundError(DispatchError):
    """Raised when the associated ride request is not found."""


class UnauthorizedDispatchAccessError(DispatchError):
    """Raised when the caller is not authorized to access or modify a dispatch."""


class InvalidRideStateForDispatchError(DispatchError):
    """Raised when a ride request is not in a valid state (e.g. not REQUESTED or expired)."""


class ActiveDispatchAlreadyExistsError(DispatchError):
    """Raised when a ride request already has an active dispatch and duplicate creation is attempted."""


class InvalidDispatchStateTransitionError(DispatchError):
    """Raised when a state transition is rejected by the dispatch state machine."""


class DriverNotEligibleForAssignmentError(DispatchError):
    """Raised when candidate fails revalidation at assignment time."""


# ---------------------------------------------------------------------------
# Phase 2: Candidate Matching Service
# ---------------------------------------------------------------------------
class CandidateMatchingService:
    """
    Read-only spatial candidate matching engine for RideFlow dispatch.

    Discovers nearby eligible drivers within configurable search radius and freshness window,
    ordered by spheroidal surface distance. Pure read-only: creates no database records and
    mutates no driver state.
    """

    def __init__(
        self,
        session: AsyncSession,
        repository: DispatchRepository | None = None,
    ) -> None:
        self.session = session
        self.repository = repository or DispatchRepository(session)

    async def find_candidates(
        self,
        *,
        pickup_latitude: float,
        pickup_longitude: float,
        ride_type: RideType = RideType.STANDARD,
        passenger_count: int = 1,
        search_radius_meters: float | None = None,
        max_candidates: int | None = None,
    ) -> list[CandidateDriver]:
        """
        Find and rank eligible online drivers near the specified pickup coordinates.

        Enforces:
        - Strict coordinate validation (-90..90 lat, -180..180 lon, finite floats)
        - Passenger count range (1..6)
        - Radius bounds (positive finite float, defaults to settings.DISPATCH_SEARCH_RADIUS_METERS)
        - Freshness window (defaults to settings.DISPATCH_LOCATION_MAX_AGE_MINUTES)
        - Candidate limit (defaults to settings.DISPATCH_MAX_CANDIDATES)
        """
        lat = validate_coordinate(
            pickup_latitude, "pickup_latitude", min_val=-90.0, max_val=90.0
        )
        lon = validate_coordinate(
            pickup_longitude, "pickup_longitude", min_val=-180.0, max_val=180.0
        )

        if isinstance(passenger_count, bool) or not isinstance(passenger_count, int):
            raise ValueError("passenger_count must be an integer.")
        if passenger_count < 1 or passenger_count > 6:
            raise ValueError("passenger_count must be between 1 and 6.")

        if search_radius_meters is None:
            radius = float(settings.DISPATCH_SEARCH_RADIUS_METERS)
        else:
            if isinstance(search_radius_meters, bool) or not isinstance(
                search_radius_meters, (int, float)
            ):
                raise ValueError("search_radius_meters must be a finite number.")
            radius = float(search_radius_meters)
            if not math.isfinite(radius) or radius <= 0:
                raise ValueError("search_radius_meters must be a positive finite number.")

        if max_candidates is None:
            limit = int(settings.DISPATCH_MAX_CANDIDATES)
        else:
            if isinstance(max_candidates, bool) or not isinstance(max_candidates, int):
                raise ValueError("max_candidates must be an integer.")
            if max_candidates < 1 or max_candidates > 100:
                raise ValueError("max_candidates must be between 1 and 100.")
            limit = max_candidates

        if not isinstance(ride_type, RideType):
            try:
                ride_type = RideType(ride_type)
            except ValueError:
                raise ValueError(f"Invalid ride_type: {ride_type}")

        freshness_cutoff = datetime.now(timezone.utc) - timedelta(
            minutes=settings.DISPATCH_LOCATION_MAX_AGE_MINUTES
        )

        return await self.repository.find_eligible_candidates(
            pickup_latitude=lat,
            pickup_longitude=lon,
            ride_type=ride_type,
            passenger_count=passenger_count,
            search_radius_meters=radius,
            freshness_cutoff=freshness_cutoff,
            max_candidates=limit,
        )

    async def find_candidates_for_ride_request(
        self,
        ride_request: RideRequest,
        *,
        search_radius_meters: float | None = None,
        max_candidates: int | None = None,
    ) -> list[CandidateDriver]:
        """Convenience wrapper extracting pickup coordinates directly from RideRequest."""
        return await self.find_candidates(
            pickup_latitude=ride_request.pickup_latitude,
            pickup_longitude=ride_request.pickup_longitude,
            ride_type=ride_request.ride_type,
            passenger_count=ride_request.passenger_count,
            search_radius_meters=search_radius_meters,
            max_candidates=max_candidates,
        )


MatchingService = CandidateMatchingService


# ---------------------------------------------------------------------------
# Phase 3: Dispatch Lifecycle & Provisional Assignment Service
# ---------------------------------------------------------------------------
class DispatchService:
    """
    Manages the provisional driver assignment lifecycle for ride requests.

    Orchestrates candidate discovery, concurrency-safe provisional assignment,
    revalidation, cancellation, and state machine transitions.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = DispatchRepository(session)
        self.ride_repo = RideRepository(session)
        self.driver_repo = DriverRepository(session)
        self.user_repo = UserRepository(session)
        self.location_repo = DriverLocationRepository(session)
        self.matching_service = CandidateMatchingService(session, repository=self.repo)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """Explicitly commit changes on clean exit and roll back on error."""
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def _revalidate_candidate(
        self,
        driver_profile: DriverProfile,
        ride: RideRequest,
        now: datetime,
    ) -> tuple[bool, str | None]:
        """
        Revalidate driver eligibility at assignment time under row lock.

        Checks:
        1. DriverProfile status: ONLINE, APPROVED, COMPLETED, license unexpired.
        2. Owning User: active and DRIVER role.
        3. Vehicle: primary, active, verified, compatible with ride type and passenger count.
        4. DriverLocation: exists and updated within freshness window.
        5. Active dispatch: driver is not provisionally MATCHED to another dispatch.
        """
        # 1. DriverProfile status checks
        if driver_profile.availability_status != DriverAvailabilityStatus.ONLINE:
            return False, "Driver is no longer online."
        if driver_profile.approval_status != DriverApprovalStatus.APPROVED:
            return False, "Driver profile is not approved."
        if driver_profile.onboarding_status != DriverOnboardingStatus.COMPLETED:
            return False, "Driver onboarding is incomplete."
        if (
            driver_profile.license_expiry_date is None
            or driver_profile.license_expiry_date <= date.today()
        ):
            return False, "Driver license has expired."

        # 2. Owning User checks
        user = await self.user_repo.get_by_id(driver_profile.user_id)
        if user is None or not user.is_active:
            return False, "Driver user account is inactive."
        if user.role != UserRole.DRIVER:
            return False, "User role is not driver."

        # 3. Vehicle checks
        veh_stmt = select(Vehicle).where(
            Vehicle.driver_profile_id == driver_profile.id,
            Vehicle.is_primary.is_(True),
            Vehicle.is_active.is_(True),
        )
        vehicle = (await self.session.execute(veh_stmt)).scalar_one_or_none()
        if vehicle is None:
            return False, "Driver has no active primary vehicle."
        if vehicle.verification_status != VehicleVerificationStatus.VERIFIED:
            return False, "Primary vehicle is not verified."

        # Compatibility check
        if ride.ride_type == RideType.STANDARD:
            if vehicle.vehicle_type not in (
                VehicleType.SEDAN,
                VehicleType.HATCHBACK,
                VehicleType.SUV,
                VehicleType.VAN,
            ) or vehicle.seating_capacity < ride.passenger_count:
                return False, "Vehicle not compatible with STANDARD ride."
        elif ride.ride_type == RideType.PREMIUM:
            if vehicle.vehicle_type not in (
                VehicleType.SEDAN,
                VehicleType.SUV,
            ) or vehicle.seating_capacity < ride.passenger_count:
                return False, "Vehicle not compatible with PREMIUM ride."
        elif ride.ride_type == RideType.XL:
            if (
                vehicle.vehicle_type not in (VehicleType.SUV, VehicleType.VAN)
                or vehicle.seating_capacity < 6
                or vehicle.seating_capacity < ride.passenger_count
            ):
                return False, "Vehicle not compatible with XL ride."

        # 4. Location freshness check
        loc = await self.location_repo.get_by_driver_profile_id(driver_profile.id)
        if loc is None:
            return False, "Driver location record missing."
        freshness_cutoff = now - timedelta(
            minutes=settings.DISPATCH_LOCATION_MAX_AGE_MINUTES
        )
        if loc.updated_at < freshness_cutoff:
            return False, "Driver location is stale."

        # 5. Active dispatch check
        active_disp = await self.repo.get_active_for_driver(driver_profile.id)
        if active_disp is not None:
            return False, "Driver is already provisionally assigned to another dispatch."

        return True, None

    async def request_dispatch(
        self,
        current_user: User,
        ride_id: uuid.UUID,
        payload: DispatchCreateRequest | None = None,
    ) -> DispatchRead:
        """
        Initiate provisional driver dispatch for a ride request.

        Concurrency & State Rules:
        1. Lock `RideRequest` first (`SELECT ... FOR UPDATE`).
        2. Verify caller authorization (must be owning passenger or admin).
        3. Verify ride is `REQUESTED` and not expired (`expires_at > now`).
        4. Duplicate request handling: If ride already has an active `MATCHED` dispatch,
           return it idempotently. If `SEARCHING`, proceed.
        5. Discover candidate drivers via Phase 2 spatial engine.
        6. Iterate candidates nearest-first. Lock `DriverProfile` and revalidate all gates.
        7. If eligible, atomically assign driver (`status = MATCHED`).
        8. If no candidates eligible, transition to `NO_DRIVERS_FOUND`.
        9. Commit transaction and return `DispatchRead`.
        """
        now = datetime.now(timezone.utc)
        payload = payload or DispatchCreateRequest()

        async with self._transaction():
            # 1. Lock RideRequest row first (canonical lock hierarchy: RideRequest -> DriverProfile)
            ride = await self.ride_repo.get_by_id_for_update(ride_id)
            if ride is None:
                raise RideRequestNotFoundError("Ride request not found.")

            # 2. Authorization check
            if current_user.role != UserRole.ADMIN and ride.passenger_id != current_user.id:
                raise UnauthorizedDispatchAccessError(
                    "You are not authorized to dispatch this ride request."
                )

            # 3. Ride state validation & lazy expiry
            if ride.status == RideRequestStatus.REQUESTED and ride.expires_at <= now:
                await self.ride_repo.mark_expired(ride, expired_at=now)
                raise InvalidRideStateForDispatchError(
                    "Ride request has expired and cannot be dispatched."
                )
            if ride.status != RideRequestStatus.REQUESTED:
                raise InvalidRideStateForDispatchError(
                    f"Ride request in '{ride.status.value}' state cannot be dispatched."
                )

            # 4. Duplicate request check (idempotency)
            active_dispatch = await self.repo.get_active_for_ride_request_for_update(ride.id)
            if active_dispatch is not None:
                if active_dispatch.status == DispatchStatus.MATCHED:
                    # Idempotently return the existing provisional assignment
                    logger.info(
                        "Returning existing MATCHED dispatch %s for ride %s",
                        active_dispatch.id,
                        ride.id,
                    )
                    return DispatchRead.model_validate(active_dispatch)
                dispatch = active_dispatch
            else:
                try:
                    dispatch = await self.repo.create_dispatch(
                        ride_request_id=ride.id,
                        status=DispatchStatus.SEARCHING,
                    )
                except IntegrityError as exc:
                    # Catch partial unique race if concurrent request created active dispatch
                    active_dispatch = await self.repo.get_active_for_ride_request(ride.id)
                    if active_dispatch is not None:
                        return DispatchRead.model_validate(active_dispatch)
                    raise ActiveDispatchAlreadyExistsError(
                        "An active dispatch already exists for this ride request."
                    ) from exc

            # 5. Discover candidate drivers using Phase 2 engine
            candidates = await self.matching_service.find_candidates_for_ride_request(
                ride,
                search_radius_meters=payload.search_radius_meters,
                max_candidates=payload.max_candidates,
            )

            # 6. Attempt provisional assignment in nearest-first order
            assigned_driver_id: uuid.UUID | None = None
            assigned_distance: float | None = None

            for candidate in candidates:
                # Lock DriverProfile (canonical order: RideRequest -> DriverProfile)
                driver_prof = await self.driver_repo.get_by_id_for_update(
                    candidate.driver_profile_id
                )
                if driver_prof is None:
                    continue

                # Revalidate candidate eligibility under lock
                is_valid, reason = await self._revalidate_candidate(driver_prof, ride, now)
                if not is_valid:
                    logger.debug(
                        "Skipping candidate %s: %s", candidate.driver_profile_id, reason
                    )
                    continue

                # Candidate is eligible! Attempt provisional assignment
                try:
                    await self.repo.mark_matched(
                        dispatch,
                        driver_profile_id=driver_prof.id,
                        candidate_distance=candidate.distance_meters,
                        assigned_at=now,
                    )
                    assigned_driver_id = driver_prof.id
                    assigned_distance = candidate.distance_meters
                    from app.modules.notifications.events import (
                        emit_dispatch_offer_created_in_tx,
                    )

                    await emit_dispatch_offer_created_in_tx(
                        self.session,
                        driver_user_id=driver_prof.user_id,
                        dispatch_id=dispatch.id,
                        ride_id=ride.id,
                    )
                    break
                except IntegrityError:
                    # Driver exclusivity partial index conflict; try next candidate
                    logger.info(
                        "Driver %s was concurrently reserved; trying next candidate",
                        driver_prof.id,
                    )
                    continue

            # 7. If no candidate could be assigned, set NO_DRIVERS_FOUND
            if assigned_driver_id is None:
                await self.repo.mark_no_drivers_found(
                    dispatch,
                    notes="No eligible drivers available within search radius.",
                )

            await self.session.flush()
            await self.session.refresh(dispatch)

        logger.info(
            "Dispatch completed id=%s ride_id=%s status=%s driver_id=%s",
            dispatch.id,
            ride.id,
            dispatch.status.value,
            dispatch.driver_profile_id,
        )
        return DispatchRead.model_validate(dispatch)

    async def get_dispatch(
        self,
        current_user: User,
        dispatch_id: uuid.UUID,
    ) -> DispatchRead:
        """
        Retrieve dispatch detail by ID with RBAC authorization.

        Allowed for:
        - Admin
        - Passenger owning the associated ride request
        - Driver provisionally assigned to the dispatch
        """
        dispatch = await self.repo.get_by_id(dispatch_id)
        if dispatch is None:
            raise DispatchNotFoundError("Dispatch not found.")

        # Verify authorization
        if current_user.role != UserRole.ADMIN:
            ride = await self.ride_repo.get_by_id(dispatch.ride_request_id)
            is_owner = ride is not None and ride.passenger_id == current_user.id

            is_assigned_driver = False
            if dispatch.driver_profile_id is not None:
                prof = await self.driver_repo.get_by_id(dispatch.driver_profile_id)
                if prof is not None and prof.user_id == current_user.id:
                    is_assigned_driver = True

            if not is_owner and not is_assigned_driver:
                raise UnauthorizedDispatchAccessError(
                    "You are not authorized to view this dispatch."
                )

        return DispatchRead.model_validate(dispatch)

    async def get_dispatch_for_ride(
        self,
        current_user: User,
        ride_id: uuid.UUID,
    ) -> DispatchRead:
        """
        Retrieve the latest dispatch for a ride request.
        """
        ride = await self.ride_repo.get_by_id(ride_id)
        if ride is None:
            raise RideRequestNotFoundError("Ride request not found.")

        if current_user.role != UserRole.ADMIN and ride.passenger_id != current_user.id:
            raise UnauthorizedDispatchAccessError(
                "You are not authorized to view dispatches for this ride request."
            )

        # Check active first, then latest
        dispatch = await self.repo.get_active_for_ride_request(ride_id)
        if dispatch is None:
            dispatch = await self.repo.get_latest_for_ride_request(ride_id)

        if dispatch is None:
            raise DispatchNotFoundError("No dispatch found for this ride request.")

        return DispatchRead.model_validate(dispatch)

    async def cancel_dispatch(
        self,
        current_user: User,
        dispatch_id: uuid.UUID,
        payload: DispatchCancelRequest | None = None,
    ) -> DispatchRead:
        """
        Cancel an active provisional dispatch (SEARCHING or MATCHED).

        Rules:
        - Permitted for owning passenger or admin.
        - Idempotent: If already CANCELLED, returns current record cleanly.
        - Transition to CANCELLED releases driver exclusivity lock immediately in DB.
        - Rejects cancellation on terminal states (NO_DRIVERS_FOUND, EXPIRED).
        """
        now = datetime.now(timezone.utc)
        payload = payload or DispatchCancelRequest()
        dispatch_meta = await self.repo.get_by_id(dispatch_id)
        if dispatch_meta is None:
            raise DispatchNotFoundError("Dispatch not found.")
        cancelled_trip_id: uuid.UUID | None = None

        async with self._transaction():
            # Canonical lock order: RideRequest -> RideDispatch
            ride = await self.ride_repo.get_by_id_for_update(
                dispatch_meta.ride_request_id
            )
            dispatch = await self.repo.get_by_id_for_update(dispatch_id)
            if dispatch is None:
                raise DispatchNotFoundError("Dispatch not found.")
            if ride is not None and current_user.role != UserRole.ADMIN:
                if ride.passenger_id != current_user.id:
                    raise UnauthorizedDispatchAccessError(
                        "You are not authorized to cancel this dispatch."
                    )

            # Idempotent cancellation check
            if dispatch.status == DispatchStatus.CANCELLED:
                return DispatchRead.model_validate(dispatch)

            # Reject cancellation on other terminal states
            if dispatch.status not in (DispatchStatus.SEARCHING, DispatchStatus.MATCHED):
                raise InvalidDispatchStateTransitionError(
                    f"Dispatch in '{dispatch.status.value}' state cannot be cancelled."
                )

            await self.repo.mark_cancelled(
                dispatch,
                cancelled_at=now,
                cancellation_reason=payload.cancellation_reason,
            )
            from app.modules.trips.repository import TripRepository
            from app.modules.trips.service import cancel_active_trip_for_cascade

            active_trip = await TripRepository(self.session).get_by_dispatch_id(
                dispatch.id
            )
            if active_trip is not None:
                cancelled_trip = await cancel_active_trip_for_cascade(
                    self.session,
                    trip_id=active_trip.id,
                    cancelled_at=now,
                    reason=payload.cancellation_reason or "Dispatch cancelled",
                )
                if cancelled_trip is not None:
                    cancelled_trip_id = cancelled_trip.id
                    from app.modules.notifications.events import emit_trip_cancelled_in_tx

                    drv_t = await self.driver_repo.get_by_id(
                        cancelled_trip.driver_profile_id
                    )
                    await emit_trip_cancelled_in_tx(
                        self.session,
                        passenger_id=cancelled_trip.passenger_id,
                        driver_user_id=drv_t.user_id if drv_t else None,
                        trip_id=cancelled_trip.id,
                        reason=payload.cancellation_reason or "Dispatch cancelled",
                    )
            if dispatch.driver_profile_id is not None:
                from app.modules.notifications.events import emit_dispatch_cancelled_in_tx

                drv_d = await self.driver_repo.get_by_id(dispatch.driver_profile_id)
                if drv_d is not None:
                    await emit_dispatch_cancelled_in_tx(
                        self.session,
                        driver_user_id=drv_d.user_id,
                        dispatch_id=dispatch.id,
                        ride_id=dispatch.ride_request_id,
                    )
            await self.session.flush()
            await self.session.refresh(dispatch)

        if cancelled_trip_id is not None:
            from app.core.redis import publish_trip_event

            await publish_trip_event(
                cancelled_trip_id,
                {
                    "type": "trip_status",
                    "trip_id": str(cancelled_trip_id),
                    "status": "cancelled",
                    "reason": payload.cancellation_reason or "Dispatch cancelled",
                },
            )

        logger.info("Cancelled dispatch id=%s ride_id=%s", dispatch.id, dispatch.ride_request_id)
        return DispatchRead.model_validate(dispatch)
