"""
RideFlow — Trips Service (Milestone 8, Phase 1)

Implements:
- Safe foundational Dispatch-to-Trip initialization (`CREATED` state)
- Canonical lock hierarchy (`RideRequest` -> `RideDispatch` -> `DriverProfile`)
- Idempotent duplicate-request handling and SAVEPOINT-protected concurrency safety
- RBAC authorization and IDOR protection
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.dispatch.repository import (
    DispatchRepository,
    get_vehicle_compatibility_filter,
)
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.repository import DriverRepository
from app.modules.rides.models import RideRequest, RideRequestStatus
from app.modules.rides.repository import RideRepository
from app.modules.trips.models import Trip, TripStatus, can_transition_trip
from app.modules.trips.repository import TripRepository
from app.modules.trips.schemas import TripCancelRequest, TripRead
from app.modules.users.models import User, UserRole
from app.modules.users.repository import UserRepository
from app.modules.vehicles.models import Vehicle, VehicleVerificationStatus

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain Exceptions
# ---------------------------------------------------------------------------
class TripError(Exception):
    """Base exception for trip domain operations."""


class TripNotFoundError(TripError):
    """Raised when a trip record is not found."""


class DispatchNotFoundForTripError(TripError):
    """Raised when the referenced dispatch record is not found."""


class UnauthorizedTripAccessError(TripError):
    """Raised when the caller is not authorized to access or create the trip."""


class InvalidDispatchForTripError(TripError):
    """Raised when a dispatch is not eligible for trip creation (e.g. not MATCHED)."""


class InvalidRideStateForTripError(TripError):
    """Raised when the associated RideRequest is cancelled, expired, or invalid."""


class TripAlreadyExistsError(TripError):
    """Raised when a conflicting Trip already exists for the ride or driver."""


class InvalidTripStateTransitionError(TripError):
    """Raised when a Trip state transition is invalid for its current status."""


class TripTrackingUnavailableError(TripError):
    """Raised when live tracking is requested for a Trip not in ACCEPTED/IN_PROGRESS."""


# ---------------------------------------------------------------------------
# Trip Service (Phase 1)
# ---------------------------------------------------------------------------
class TripService:
    """
    Manages Trip initialization from matched RideDispatches and Trip retrieval.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.trip_repo = TripRepository(session)
        self.dispatch_repo = DispatchRepository(session)
        self.ride_repo = RideRepository(session)
        self.driver_repo = DriverRepository(session)
        self.user_repo = UserRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """Explicitly commit changes on clean exit and roll back on error."""
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def _authorize_trip_participants(
        self,
        current_user: User,
        *,
        passenger_id: uuid.UUID,
        driver_profile_id: uuid.UUID | None,
    ) -> None:
        """
        Allow access only to Admin, the owning passenger, or the assigned driver.
        """
        if current_user.role == UserRole.ADMIN:
            return
        if passenger_id == current_user.id:
            return
        if driver_profile_id is not None:
            driver_profile = await self.driver_repo.get_by_id(driver_profile_id)
            if driver_profile is not None and driver_profile.user_id == current_user.id:
                return
        raise UnauthorizedTripAccessError(
            "You are not authorized to access or initialize this trip."
        )

    async def create_trip_from_dispatch(
        self,
        current_user: User,
        dispatch_id: uuid.UUID,
    ) -> TripRead:
        """
        Initialize a Trip in `CREATED` state from a valid `MATCHED` RideDispatch.

        Concurrency & Integrity Rules:
        1. Look up `dispatch_id` to obtain `ride_request_id` (404 if missing).
        2. Lock in canonical order: `RideRequest` -> `RideDispatch` -> `DriverProfile`.
        3. Enforce authorization (Admin, owning passenger, or assigned driver).
        4. Idempotency: if a Trip already exists for this exact `dispatch_id` and
           `ride_request_id`, return it cleanly.
        5. Reject if another Trip already exists for `ride_request_id`.
        6. Validate `dispatch.status == MATCHED`, `driver_profile_id` present,
           and `ride.status == REQUESTED` with `ride.expires_at > now`.
        7. Validate passenger and driver users are active, distinct, driver is `ONLINE`
           (without transitioning driver to `ON_TRIP`), and driver has no active Trip.
        8. Persist Trip (`status = CREATED`) inside a SAVEPOINT (`begin_nested()`).
        """
        now = datetime.now(timezone.utc)
        dispatch_meta = await self.dispatch_repo.get_by_id(dispatch_id)
        if dispatch_meta is None:
            raise DispatchNotFoundForTripError("Dispatch not found.")

        async with self._transaction():
            # 1. Canonical lock order: RideRequest -> RideDispatch -> DriverProfile
            ride = await self.ride_repo.get_by_id_for_update(
                dispatch_meta.ride_request_id
            )
            if ride is None:
                raise InvalidRideStateForTripError("Associated ride request not found.")

            dispatch = await self.dispatch_repo.get_by_id_for_update(dispatch_id)
            if dispatch is None:
                raise DispatchNotFoundForTripError("Dispatch not found.")

            # 2. Authorization check
            await self._authorize_trip_participants(
                current_user,
                passenger_id=ride.passenger_id,
                driver_profile_id=dispatch.driver_profile_id,
            )

            # 3. Idempotency check for the same dispatch
            existing_for_dispatch = await self.trip_repo.get_by_dispatch_id(
                dispatch.id
            )
            if existing_for_dispatch is not None:
                if existing_for_dispatch.ride_request_id != ride.id:
                    raise TripAlreadyExistsError(
                        "Existing trip does not match the associated ride request."
                    )
                return TripRead.model_validate(existing_for_dispatch)

            # 4. Prevent multiple Trips for the same RideRequest
            existing_for_ride = await self.trip_repo.get_by_ride_request_id(ride.id)
            if existing_for_ride is not None:
                raise TripAlreadyExistsError(
                    "A trip already exists for this ride request."
                )

            # 5. Validate dispatch & ride eligibility
            if dispatch.status != DispatchStatus.MATCHED:
                raise InvalidDispatchForTripError(
                    f"Dispatch in '{dispatch.status.value}' state cannot initialize a trip."
                )
            if dispatch.driver_profile_id is None:
                raise InvalidDispatchForTripError(
                    "Matched dispatch is missing an assigned driver."
                )
            if dispatch.ride_request_id != ride.id:
                raise InvalidDispatchForTripError(
                    "Dispatch does not belong to the associated ride request."
                )

            if ride.status != RideRequestStatus.REQUESTED:
                raise InvalidRideStateForTripError(
                    f"Ride request in '{ride.status.value}' state cannot initialize a trip."
                )
            if ride.expires_at <= now:
                raise InvalidRideStateForTripError(
                    "Ride request has expired and cannot initialize a trip."
                )

            # 6. Lock DriverProfile and verify participant & reservation invariants
            driver_profile = await self.driver_repo.get_by_id_for_update(
                dispatch.driver_profile_id
            )
            if driver_profile is None:
                raise InvalidDispatchForTripError(
                    "Assigned driver profile no longer exists."
                )
            if driver_profile.user_id == ride.passenger_id:
                raise InvalidDispatchForTripError(
                    "Passenger and assigned driver cannot be the same user."
                )

            passenger_user = await self.user_repo.get_by_id(ride.passenger_id)
            if passenger_user is None or not passenger_user.is_active:
                raise InvalidRideStateForTripError(
                    "Passenger account is inactive."
                )

            driver_user = await self.user_repo.get_by_id(driver_profile.user_id)
            if (
                driver_user is None
                or not driver_user.is_active
                or driver_user.role != UserRole.DRIVER
            ):
                raise InvalidDispatchForTripError(
                    "Assigned driver account is inactive or lacks driver role."
                )

            if driver_profile.availability_status != DriverAvailabilityStatus.ONLINE:
                raise InvalidDispatchForTripError(
                    "Assigned driver is no longer online."
                )

            active_driver_trip = await self.trip_repo.get_active_for_driver_for_update(
                driver_profile.id
            )
            if active_driver_trip is not None:
                raise TripAlreadyExistsError(
                    "Assigned driver already has an active trip."
                )

            # 7. Persist Trip inside a SAVEPOINT to handle concurrent unique races cleanly
            try:
                async with self.session.begin_nested():
                    trip = await self.trip_repo.create_trip(
                        ride_request_id=ride.id,
                        dispatch_id=dispatch.id,
                        passenger_id=ride.passenger_id,
                        driver_profile_id=driver_profile.id,
                        status=TripStatus.CREATED,
                    )
            except IntegrityError as exc:
                existing = await self.trip_repo.get_by_dispatch_id(dispatch.id)
                if existing is not None and existing.ride_request_id == ride.id:
                    return TripRead.model_validate(existing)
                raise TripAlreadyExistsError(
                    "Trip creation conflicted with an existing trip."
                ) from exc

            await self.session.refresh(trip)

        logger.info(
            "Initialized trip id=%s ride_id=%s dispatch_id=%s driver_profile_id=%s status=%s",
            trip.id,
            trip.ride_request_id,
            trip.dispatch_id,
            trip.driver_profile_id,
            trip.status.value,
        )
        return TripRead.model_validate(trip)

    async def get_trip(
        self,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> TripRead:
        """Retrieve a Trip by ID with RBAC/IDOR enforcement."""
        trip = await self.trip_repo.get_by_id(trip_id)
        if trip is None:
            raise TripNotFoundError("Trip not found.")

        await self._authorize_trip_participants(
            current_user,
            passenger_id=trip.passenger_id,
            driver_profile_id=trip.driver_profile_id,
        )
        return TripRead.model_validate(trip)

    async def get_trip_for_ride(
        self,
        current_user: User,
        ride_id: uuid.UUID,
    ) -> TripRead:
        """Retrieve a Trip by originating RideRequest ID with RBAC/IDOR enforcement."""
        trip = await self.trip_repo.get_by_ride_request_id(ride_id)
        if trip is None:
            raise TripNotFoundError("Trip not found for this ride request.")

        await self._authorize_trip_participants(
            current_user,
            passenger_id=trip.passenger_id,
            driver_profile_id=trip.driver_profile_id,
        )
        return TripRead.model_validate(trip)

    async def _validate_locked_driver_and_dependencies(
        self,
        *,
        current_user: User,
        driver_profile: DriverProfile,
        dispatch: RideDispatch,
        ride: RideRequest,
        now: datetime,
        require_eligible_vehicle: bool = False,
    ) -> None:
        """
        Validate assigned driver authorization, driver/passenger account status,
        driver eligibility/availability, dispatch state, ride state, and optionally
        active verified compatible primary vehicle under locked transaction.
        """
        if driver_profile.user_id != current_user.id:
            raise UnauthorizedTripAccessError(
                "You are not authorized to operate on this trip."
            )

        driver_user = await self.user_repo.get_by_id(driver_profile.user_id)
        if (
            driver_user is None
            or not driver_user.is_active
            or driver_user.role != UserRole.DRIVER
        ):
            raise InvalidDispatchForTripError(
                "Assigned driver account is inactive or lacks driver role."
            )

        if (
            driver_profile.approval_status != DriverApprovalStatus.APPROVED
            or driver_profile.onboarding_status != DriverOnboardingStatus.COMPLETED
            or driver_profile.license_expiry_date is None
            or driver_profile.license_expiry_date <= now.date()
            or driver_profile.availability_status != DriverAvailabilityStatus.ONLINE
        ):
            raise InvalidDispatchForTripError(
                "Assigned driver is no longer eligible or online for this trip."
            )

        if require_eligible_vehicle:
            vehicle_filter = get_vehicle_compatibility_filter(
                ride.ride_type, ride.passenger_count
            )
            veh_stmt = select(Vehicle).where(
                Vehicle.driver_profile_id == driver_profile.id,
                Vehicle.is_primary.is_(True),
                Vehicle.is_active.is_(True),
                Vehicle.verification_status == VehicleVerificationStatus.VERIFIED,
                vehicle_filter,
            )
            vehicle = (await self.session.execute(veh_stmt)).scalar_one_or_none()
            if vehicle is None:
                raise InvalidDispatchForTripError(
                    "Assigned driver lacks an active, verified, compatible primary vehicle."
                )

        if (
            dispatch.status != DispatchStatus.MATCHED
            or dispatch.driver_profile_id != driver_profile.id
            or dispatch.ride_request_id != ride.id
        ):
            raise InvalidDispatchForTripError(
                f"Associated dispatch in '{dispatch.status.value}' state is invalid."
            )

        if ride.status != RideRequestStatus.REQUESTED:
            raise InvalidRideStateForTripError(
                f"Ride request in '{ride.status.value}' state is invalid."
            )
        if ride.expires_at <= now:
            raise InvalidRideStateForTripError("Ride request has expired.")

        passenger_user = await self.user_repo.get_by_id(ride.passenger_id)
        if passenger_user is None or not passenger_user.is_active:
            raise InvalidRideStateForTripError("Passenger account is inactive.")

    async def accept_trip(
        self,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> TripRead:
        """
        Accept a `CREATED` Trip as the assigned driver (`CREATED -> ACCEPTED`).
        """
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedTripAccessError(
                "Only the assigned driver can accept a trip."
            )

        now = datetime.now(timezone.utc)
        trip_meta = await self.trip_repo.get_by_id(trip_id)
        if trip_meta is None:
            raise TripNotFoundError("Trip not found.")

        async with self._transaction():
            # Canonical lock order: RideRequest -> RideDispatch -> DriverProfile -> Trip
            ride = await self.ride_repo.get_by_id_for_update(trip_meta.ride_request_id)
            if ride is None:
                raise InvalidRideStateForTripError("Associated ride request not found.")

            dispatch = await self.dispatch_repo.get_by_id_for_update(
                trip_meta.dispatch_id
            )
            if dispatch is None:
                raise InvalidDispatchForTripError("Associated dispatch not found.")

            driver_profile = await self.driver_repo.get_by_id_for_update(
                trip_meta.driver_profile_id
            )
            if driver_profile is None:
                raise InvalidDispatchForTripError(
                    "Assigned driver profile no longer exists."
                )

            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise TripNotFoundError("Trip not found.")

            if driver_profile.user_id != current_user.id:
                raise UnauthorizedTripAccessError(
                    "You are not authorized to accept this trip."
                )

            if trip.status != TripStatus.CREATED or not can_transition_trip(
                trip.status, TripStatus.ACCEPTED
            ):
                raise InvalidTripStateTransitionError(
                    f"Trip in '{trip.status.value}' state cannot be accepted."
                )

            await self._validate_locked_driver_and_dependencies(
                current_user=current_user,
                driver_profile=driver_profile,
                dispatch=dispatch,
                ride=ride,
                now=now,
                require_eligible_vehicle=False,
            )

            await self.trip_repo.mark_accepted(trip, accepted_at=now)
            await self.session.flush()
            await self.session.refresh(trip)
            from app.modules.notifications.events import emit_driver_assigned_in_tx

            await emit_driver_assigned_in_tx(
                self.session,
                passenger_id=trip.passenger_id,
                trip_id=trip.id,
                ride_id=trip.ride_request_id,
            )

        logger.info(
            "Driver accepted trip id=%s driver_profile_id=%s ride_id=%s",
            trip.id,
            trip.driver_profile_id,
            trip.ride_request_id,
        )
        return TripRead.model_validate(trip)

    async def start_trip(
        self,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> TripRead:
        """
        Start an `ACCEPTED` Trip as the assigned driver (`ACCEPTED -> IN_PROGRESS`)
        and atomically transition `DriverProfile.availability_status` to `ON_TRIP`.
        """
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedTripAccessError(
                "Only the assigned driver can start a trip."
            )

        now = datetime.now(timezone.utc)
        trip_meta = await self.trip_repo.get_by_id(trip_id)
        if trip_meta is None:
            raise TripNotFoundError("Trip not found.")

        async with self._transaction():
            # Canonical lock order: RideRequest -> RideDispatch -> DriverProfile -> Trip
            ride = await self.ride_repo.get_by_id_for_update(trip_meta.ride_request_id)
            if ride is None:
                raise InvalidRideStateForTripError("Associated ride request not found.")

            dispatch = await self.dispatch_repo.get_by_id_for_update(
                trip_meta.dispatch_id
            )
            if dispatch is None:
                raise InvalidDispatchForTripError("Associated dispatch not found.")

            driver_profile = await self.driver_repo.get_by_id_for_update(
                trip_meta.driver_profile_id
            )
            if driver_profile is None:
                raise InvalidDispatchForTripError(
                    "Assigned driver profile no longer exists."
                )

            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise TripNotFoundError("Trip not found.")

            if driver_profile.user_id != current_user.id:
                raise UnauthorizedTripAccessError(
                    "You are not authorized to start this trip."
                )

            if trip.status != TripStatus.ACCEPTED or not can_transition_trip(
                trip.status, TripStatus.IN_PROGRESS
            ):
                raise InvalidTripStateTransitionError(
                    f"Trip in '{trip.status.value}' state cannot be started."
                )

            await self._validate_locked_driver_and_dependencies(
                current_user=current_user,
                driver_profile=driver_profile,
                dispatch=dispatch,
                ride=ride,
                now=now,
                require_eligible_vehicle=True,
            )

            await self.trip_repo.mark_started(trip, started_at=now)
            driver_profile.availability_status = DriverAvailabilityStatus.ON_TRIP
            await self.session.flush()
            await self.session.refresh(trip)
            from app.modules.notifications.events import emit_trip_started_in_tx

            await emit_trip_started_in_tx(
                self.session,
                passenger_id=trip.passenger_id,
                driver_user_id=driver_profile.user_id,
                trip_id=trip.id,
            )

        logger.info(
            "Driver started trip id=%s driver_profile_id=%s ride_id=%s",
            trip.id,
            trip.driver_profile_id,
            trip.ride_request_id,
        )
        return TripRead.model_validate(trip)

    async def complete_trip(
        self,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> TripRead:
        """
        Complete an `IN_PROGRESS` Trip as the assigned driver (`IN_PROGRESS -> COMPLETED`)
        and atomically restore `DriverProfile.availability_status` from `ON_TRIP` to `ONLINE`,
        transitioning the associated `MATCHED` dispatch to `COMPLETED` so the driver is
        immediately eligible for future matching.
        """
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedTripAccessError(
                "Only the assigned driver can complete a trip."
            )

        now = datetime.now(timezone.utc)
        trip_meta = await self.trip_repo.get_by_id(trip_id)
        if trip_meta is None:
            raise TripNotFoundError("Trip not found.")

        async with self._transaction():
            # Canonical lock order: RideRequest -> RideDispatch -> DriverProfile -> Trip
            ride = await self.ride_repo.get_by_id_for_update(trip_meta.ride_request_id)
            if ride is None:
                raise InvalidRideStateForTripError("Associated ride request not found.")

            dispatch = await self.dispatch_repo.get_by_id_for_update(
                trip_meta.dispatch_id
            )
            if dispatch is None:
                raise InvalidDispatchForTripError("Associated dispatch not found.")

            driver_profile = await self.driver_repo.get_by_id_for_update(
                trip_meta.driver_profile_id
            )
            if driver_profile is None:
                raise InvalidDispatchForTripError(
                    "Assigned driver profile no longer exists."
                )

            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise TripNotFoundError("Trip not found.")

            if driver_profile.user_id != current_user.id:
                raise UnauthorizedTripAccessError(
                    "You are not authorized to complete this trip."
                )

            if trip.status != TripStatus.IN_PROGRESS or not can_transition_trip(
                trip.status, TripStatus.COMPLETED
            ):
                raise InvalidTripStateTransitionError(
                    f"Trip in '{trip.status.value}' state cannot be completed."
                )

            driver_user = await self.user_repo.get_by_id(driver_profile.user_id)
            if (
                driver_user is None
                or not driver_user.is_active
                or driver_user.role != UserRole.DRIVER
            ):
                raise InvalidDispatchForTripError(
                    "Assigned driver account is inactive or lacks driver role."
                )

            if driver_profile.availability_status != DriverAvailabilityStatus.ON_TRIP:
                raise InvalidDispatchForTripError(
                    "Assigned driver is not in ON_TRIP availability state."
                )

            await self.trip_repo.mark_completed(trip, completed_at=now)
            driver_profile.availability_status = DriverAvailabilityStatus.ONLINE
            if dispatch.status == DispatchStatus.MATCHED:
                await self.dispatch_repo.mark_completed(dispatch)
            if ride.status == RideRequestStatus.REQUESTED:
                await self.ride_repo.mark_completed(ride)

            await self.session.flush()
            from app.modules.fares.service import FareService

            finalized_fare = await FareService(self.session).finalize_trip_fare(
                trip=trip,
                ride=ride,
                finalized_at=now,
            )
            from app.modules.payments.earnings import EarningsService

            await EarningsService(self.session).record_trip_earning_in_tx(
                trip_id=trip.id
            )
            await self.session.refresh(trip)
            from app.modules.notifications.events import emit_trip_completed_in_tx

            await emit_trip_completed_in_tx(
                self.session,
                passenger_id=trip.passenger_id,
                driver_user_id=driver_profile.user_id,
                trip_id=trip.id,
                total_amount_paise=finalized_fare.total_amount_paise,
                currency=finalized_fare.currency,
            )

        logger.info(
            "Driver completed trip id=%s driver_profile_id=%s ride_id=%s",
            trip.id,
            trip.driver_profile_id,
            trip.ride_request_id,
        )
        from app.core.redis import publish_trip_event

        await publish_trip_event(
            trip.id,
            {
                "type": "trip_status",
                "trip_id": str(trip.id),
                "status": "completed",
            },
        )
        return TripRead.model_validate(trip)

    async def cancel_trip(
        self,
        current_user: User,
        trip_id: uuid.UUID,
        payload: TripCancelRequest | None = None,
    ) -> TripRead:
        """
        Cancel an active Trip (`CREATED`, `ACCEPTED`, or `IN_PROGRESS` -> `CANCELLED`).

        Allowed for owning passenger, assigned driver, or Admin.
        Atomically cancels associated active `RideDispatch` and `RideRequest` records,
        and restores `ON_TRIP` driver availability to `ONLINE` (or preserves `ONLINE`/`OFFLINE`
        for `CREATED`/`ACCEPTED` trips). Rejects `COMPLETED` and already `CANCELLED` Trips.
        """
        now = datetime.now(timezone.utc)
        payload = payload or TripCancelRequest()
        trip_meta = await self.trip_repo.get_by_id(trip_id)
        if trip_meta is None:
            raise TripNotFoundError("Trip not found.")

        async with self._transaction():
            # Canonical lock order: RideRequest -> RideDispatch -> DriverProfile -> Trip
            ride = await self.ride_repo.get_by_id_for_update(trip_meta.ride_request_id)
            if ride is None:
                raise InvalidRideStateForTripError("Associated ride request not found.")

            dispatch = await self.dispatch_repo.get_by_id_for_update(
                trip_meta.dispatch_id
            )
            if dispatch is None:
                raise InvalidDispatchForTripError("Associated dispatch not found.")

            driver_profile = await self.driver_repo.get_by_id_for_update(
                trip_meta.driver_profile_id
            )
            if driver_profile is None:
                raise InvalidDispatchForTripError(
                    "Assigned driver profile no longer exists."
                )

            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise TripNotFoundError("Trip not found.")

            await self._authorize_trip_participants(
                current_user,
                passenger_id=ride.passenger_id,
                driver_profile_id=driver_profile.id,
            )

            if trip.status not in (
                TripStatus.CREATED,
                TripStatus.ACCEPTED,
                TripStatus.IN_PROGRESS,
            ) or not can_transition_trip(trip.status, TripStatus.CANCELLED):
                raise InvalidTripStateTransitionError(
                    f"Trip in '{trip.status.value}' state cannot be cancelled."
                )

            status_at_cancel = trip.status
            reason = payload.cancellation_reason
            await self.trip_repo.mark_cancelled(
                trip,
                cancelled_at=now,
                cancellation_reason=reason,
            )

            from app.modules.fares.cancellation import CancellationChargeService

            await CancellationChargeService(self.session).compute_and_persist_charge(
                trip=trip,
                ride_type=ride.ride_type,
                trip_status_at_cancel=status_at_cancel,
                cancelled_by_user_id=current_user.id,
                cancelled_by_role=current_user.role,
                cancelled_at=now,
                cascade=False,
            )

            if dispatch.status in (DispatchStatus.SEARCHING, DispatchStatus.MATCHED):
                await self.dispatch_repo.mark_cancelled(
                    dispatch,
                    cancelled_at=now,
                    cancellation_reason=reason or "Trip cancelled",
                )

            if ride.status == RideRequestStatus.REQUESTED:
                await self.ride_repo.mark_cancelled(
                    ride,
                    cancelled_at=now,
                    cancellation_reason=reason or "Trip cancelled",
                )

            if driver_profile.availability_status == DriverAvailabilityStatus.ON_TRIP:
                driver_user = await self.user_repo.get_by_id(driver_profile.user_id)
                if driver_user is not None and driver_user.is_active:
                    driver_profile.availability_status = DriverAvailabilityStatus.ONLINE
                else:
                    driver_profile.availability_status = DriverAvailabilityStatus.OFFLINE

            await self.session.flush()
            await self.session.refresh(trip)
            from app.modules.notifications.events import emit_trip_cancelled_in_tx

            await emit_trip_cancelled_in_tx(
                self.session,
                passenger_id=trip.passenger_id,
                driver_user_id=driver_profile.user_id,
                trip_id=trip.id,
                reason=reason,
            )

        logger.info(
            "Cancelled trip id=%s driver_profile_id=%s ride_id=%s",
            trip.id,
            trip.driver_profile_id,
            trip.ride_request_id,
        )
        from app.core.redis import publish_trip_event

        await publish_trip_event(
            trip.id,
            {
                "type": "trip_status",
                "trip_id": str(trip.id),
                "status": "cancelled",
                "reason": trip.cancellation_reason,
            },
        )
        return TripRead.model_validate(trip)


async def cancel_active_trip_for_cascade(
    session: AsyncSession,
    *,
    trip_id: uuid.UUID,
    cancelled_at: datetime,
    reason: str,
    force_driver_offline: bool = False,
) -> Trip | None:
    """
    Shared lifecycle cascade helper to cancel an active Trip (`CREATED`, `ACCEPTED`,
    or `IN_PROGRESS`) when an owning `RideRequest`, `RideDispatch`, or `User` is
    cancelled/deactivated.

    Acquires locks in canonical order (`DriverProfile` -> `Trip`) and preserves
    already `COMPLETED` or `CANCELLED` Trip history.
    """
    trip_repo = TripRepository(session)
    driver_repo = DriverRepository(session)
    user_repo = UserRepository(session)

    trip_meta = await trip_repo.get_by_id(trip_id)
    if trip_meta is None or trip_meta.status not in (
        TripStatus.CREATED,
        TripStatus.ACCEPTED,
        TripStatus.IN_PROGRESS,
    ):
        return None

    driver_profile = await driver_repo.get_by_id_for_update(trip_meta.driver_profile_id)
    trip = await trip_repo.get_by_id_for_update(trip_id)
    if trip is None or trip.status not in (
        TripStatus.CREATED,
        TripStatus.ACCEPTED,
        TripStatus.IN_PROGRESS,
    ):
        return None

    status_at_cancel = trip.status
    await trip_repo.mark_cancelled(
        trip,
        cancelled_at=cancelled_at,
        cancellation_reason=reason,
    )

    ride_for_charge = await RideRepository(session).get_by_id(trip.ride_request_id)
    if ride_for_charge is not None:
        from app.modules.fares.cancellation import CancellationChargeService

        await CancellationChargeService(session).compute_and_persist_charge(
            trip=trip,
            ride_type=ride_for_charge.ride_type,
            trip_status_at_cancel=status_at_cancel,
            cancelled_by_user_id=trip.passenger_id,
            cancelled_by_role=UserRole.ADMIN,
            cancelled_at=cancelled_at,
            cascade=True,
        )

    if driver_profile is not None:
        if force_driver_offline:
            driver_profile.availability_status = DriverAvailabilityStatus.OFFLINE
        elif driver_profile.availability_status == DriverAvailabilityStatus.ON_TRIP:
            driver_user = await user_repo.get_by_id(driver_profile.user_id)
            if driver_user is not None and driver_user.is_active:
                driver_profile.availability_status = DriverAvailabilityStatus.ONLINE
            else:
                driver_profile.availability_status = DriverAvailabilityStatus.OFFLINE

    await session.flush()
    return trip
