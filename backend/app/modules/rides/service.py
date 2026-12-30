"""
RideFlow — Rides Service (Milestone 6, Phase 2)

Implements:
- Passenger ride booking with User row locking & partial-unique race barrier
- PassengerProfile & E.164 phone prerequisite verification
- PostGIS ST_Distance validation (25m min, configurable 200km max)
- Lazy expiration across create, list, detail, and cancel (committing EXPIRED before 409)
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.dispatch.repository import DispatchRepository
from app.modules.fares.repository import FareRepository
from app.modules.rides.models import RideRequestStatus, RideType
from app.modules.rides.repository import RideRepository
from app.modules.rides.schemas import (
    RideActiveRead,
    RideCancelRequest,
    RideRequestCreate,
    RideRequestListResponse,
    RideRequestRead,
)
from app.modules.users.models import User, UserRole
from app.modules.users.repository import PassengerProfileRepository, UserRepository
from app.utils.validators import E164_PHONE_RE

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain Exceptions (mapped cleanly in rides/router.py)
# ---------------------------------------------------------------------------
class RideError(Exception):
    """Base exception for ride domain operations."""


class UnauthorizedRideRoleError(RideError):
    """Raised when a non-passenger user accesses passenger ride operations."""


class InactiveRideAccountError(RideError):
    """Raised when an inactive user accesses ride operations."""


class PassengerProfilePrerequisiteError(RideError):
    """Raised when PassengerProfile or valid phone number is missing prior to booking."""


class RideDistanceValidationError(RideError):
    """Raised when pickup/drop-off separation violates distance bounds."""


class ActiveRideAlreadyExistsError(RideError):
    """Raised when passenger already has an active REQUESTED ride."""


class RideRequestNotFoundError(RideError):
    """Raised when a ride request does not exist or belongs to another passenger."""


class InvalidRideStateTransitionError(RideError):
    """Raised when cancellation is attempted on an already cancelled or expired ride."""


class FareQuoteNotFoundError(RideError):
    """Raised when a referenced FareQuote does not exist."""


class UnauthorizedFareQuoteError(RideError):
    """Raised when a FareQuote belongs to a different passenger."""


class InvalidFareQuoteError(RideError):
    """Raised when a FareQuote is expired or mismatches the ride type."""


class FareQuoteConflictError(RideError):
    """Raised when a FareQuote has already been linked to another ride."""


# ---------------------------------------------------------------------------
# Ride Service
# ---------------------------------------------------------------------------
class RideService:
    """Orchestrates passenger ride creation, retrieval, cancellation, and lazy expiry."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = RideRepository(session)
        self.dispatch_repo = DispatchRepository(session)
        self.fare_repo = FareRepository(session)
        self.user_repo = UserRepository(session)
        self.profile_repo = PassengerProfileRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """Explicitly commit changes on clean exit and roll back on errors."""
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _ensure_active_passenger(user: User) -> None:
        if user.role != UserRole.PASSENGER:
            raise UnauthorizedRideRoleError(
                "Only passenger accounts can manage ride requests."
            )
        if not user.is_active:
            raise InactiveRideAccountError("Account is inactive.")

    async def create_ride_request(
        self,
        user: User,
        payload: RideRequestCreate,
    ) -> RideRequestRead:
        """
        Create a new ride request inside a User-locked transaction:
        1. Lock User row & re-verify active PASSENGER state.
        2. Verify PassengerProfile and valid E.164 phone number exist.
        3. Compute PostGIS ST_Distance and enforce min/max bounds.
        4. Lazily expire stale REQUESTED rides, confirm no active ride remains.
        5. Persist RideRequest with longitude-first PostGIS points & TTL expiration.
        """
        self._ensure_active_passenger(user)
        now = datetime.now(timezone.utc)

        try:
            async with self._transaction():
                # Lock User row first to serialize booking and account deactivation
                db_user = await self.user_repo.get_by_id_for_update(user.id)
                if db_user is None or not db_user.is_active:
                    raise InactiveRideAccountError("Account is inactive.")
                if db_user.role != UserRole.PASSENGER:
                    raise UnauthorizedRideRoleError(
                        "Only passenger accounts can manage ride requests."
                    )

                profile = await self.profile_repo.get_by_user_id(db_user.id)
                if profile is None:
                    raise PassengerProfilePrerequisiteError(
                        "Create a passenger profile with a valid phone number before booking a ride."
                    )
                if not profile.phone_number or not E164_PHONE_RE.match(
                    profile.phone_number.strip()
                ):
                    raise PassengerProfilePrerequisiteError(
                        "A valid phone number on your passenger profile is required before booking a ride."
                    )

                distance_meters = await self.repo.calculate_distance_meters(
                    pickup_latitude=payload.pickup_latitude,
                    pickup_longitude=payload.pickup_longitude,
                    dropoff_latitude=payload.dropoff_latitude,
                    dropoff_longitude=payload.dropoff_longitude,
                )
                if distance_meters < settings.RIDE_MIN_DISTANCE_METERS:
                    raise RideDistanceValidationError(
                        f"Pickup and drop-off must be at least {int(settings.RIDE_MIN_DISTANCE_METERS)} meters apart."
                    )
                if distance_meters > settings.RIDE_MAX_DISTANCE_METERS:
                    raise RideDistanceValidationError(
                        "Requested distance exceeds the maximum supported ride distance."
                    )

                # Expire any stale open request before checking active-ride constraint
                await self.repo.expire_stale_for_passenger(db_user.id, now=now)

                existing_active = await self.repo.get_active_for_passenger(db_user.id)
                if existing_active is not None:
                    raise ActiveRideAlreadyExistsError(
                        "You already have an active ride request."
                    )

                linked_quote = None
                if payload.fare_quote_id is not None:
                    linked_quote = await self.fare_repo.get_quote_by_id_for_update(
                        payload.fare_quote_id
                    )
                    if linked_quote is None:
                        raise FareQuoteNotFoundError("Fare quote not found.")
                    if linked_quote.passenger_id != db_user.id:
                        raise UnauthorizedFareQuoteError(
                            "You are not authorized to use this fare quote."
                        )
                    if linked_quote.ride_type != payload.ride_type:
                        raise InvalidFareQuoteError(
                            "Fare quote ride type does not match requested ride type."
                        )
                    if linked_quote.expires_at <= now:
                        raise InvalidFareQuoteError(
                            "Fare quote has expired."
                        )
                    if linked_quote.ride_request_id is not None:
                        raise FareQuoteConflictError(
                            "Fare quote has already been linked to another ride request."
                        )

                expires_at = now + timedelta(
                    minutes=settings.RIDE_REQUEST_TTL_MINUTES
                )
                ride = await self.repo.create(
                    passenger_id=db_user.id,
                    pickup_address=payload.pickup_address,
                    pickup_latitude=payload.pickup_latitude,
                    pickup_longitude=payload.pickup_longitude,
                    dropoff_address=payload.dropoff_address,
                    dropoff_latitude=payload.dropoff_latitude,
                    dropoff_longitude=payload.dropoff_longitude,
                    ride_type=payload.ride_type,
                    passenger_count=payload.passenger_count,
                    requested_at=now,
                    expires_at=expires_at,
                )
                if linked_quote is not None:
                    linked_quote.ride_request_id = ride.id
                    await self.session.flush()
                await self.session.refresh(ride)
                from app.modules.notifications.events import emit_ride_requested_in_tx

                await emit_ride_requested_in_tx(
                    self.session,
                    passenger_id=db_user.id,
                    ride_id=ride.id,
                    ride_type=ride.ride_type.value,
                )
        except IntegrityError as exc:
            err_msg = str(exc.orig) if getattr(exc, "orig", None) else str(exc)
            if "uq_fare_quotes_ride_request_id" in err_msg:
                raise FareQuoteConflictError(
                    "Fare quote has already been linked to another ride request."
                ) from exc
            raise ActiveRideAlreadyExistsError(
                "You already have an active ride request."
            ) from exc

        logger.info(
            "Created ride_request id=%s passenger_id=%s ride_type=%s status=%s",
            ride.id,
            db_user.id,
            ride.ride_type.value,
            ride.status.value,
        )
        result = RideRequestRead.model_validate(ride)
        if linked_quote is not None:
            result = result.model_copy(update={"fare_quote_id": linked_quote.id})
        return result

    async def get_active_ride(self, user: User) -> RideActiveRead | None:
        """
        Lazily expire stale requests (excluding active trips/dispatches), then return
        the authenticated passenger's current non-terminal ride with linked dispatch/trip IDs.
        """
        self._ensure_active_passenger(user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            await self.repo.expire_stale_for_passenger(user.id, now=now)
            await self.session.flush()
            row = await self.repo.get_active_for_passenger_with_context(user.id)

        if row is None:
            return None

        ride, dispatch_id, dispatch_status, trip_id, trip_status, fare_quote_id = row
        base = RideRequestRead.model_validate(ride).model_dump()
        base["fare_quote_id"] = fare_quote_id
        return RideActiveRead(
            **base,
            dispatch_id=dispatch_id,
            dispatch_status=dispatch_status.value if dispatch_status is not None else None,
            trip_id=trip_id,
            trip_status=trip_status.value if trip_status is not None else None,
        )

    async def list_ride_requests(
        self,
        user: User,
        *,
        status_filter: RideRequestStatus | None = None,
        q: str | None = None,
        ride_type: RideType | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> RideRequestListResponse:
        """Lazily expire stale requests, then return filtered paginated rides owned by user."""
        self._ensure_active_passenger(user)
        norm_from = (
            created_from.replace(tzinfo=timezone.utc)
            if created_from is not None and created_from.tzinfo is None
            else created_from
        )
        norm_to = (
            created_to.replace(tzinfo=timezone.utc)
            if created_to is not None and created_to.tzinfo is None
            else created_to
        )
        if norm_from is not None and norm_to is not None and norm_from > norm_to:
            raise RideDistanceValidationError(
                "created_from must be less than or equal to created_to."
            )

        norm_q = q.strip() if q is not None else None
        if norm_q == "":
            norm_q = None

        now = datetime.now(timezone.utc)

        async with self._transaction():
            await self.repo.expire_stale_for_passenger(user.id, now=now)
            await self.session.flush()
            items, total = await self.repo.list_by_passenger(
                user.id,
                status=status_filter,
                q=norm_q,
                ride_type=ride_type,
                created_from=norm_from,
                created_to=norm_to,
                limit=limit,
                offset=offset,
            )

        return RideRequestListResponse(
            items=[RideRequestRead.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_ride_request(
        self,
        user: User,
        ride_id: uuid.UUID,
    ) -> RideRequestRead:
        """
        Retrieve an owned RideRequest, transitioning it to EXPIRED if overdue.
        Non-owned or missing IDs raise 404.
        """
        self._ensure_active_passenger(user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            ride = await self.repo.get_owned_for_update(ride_id, user.id)
            if ride is None:
                raise RideRequestNotFoundError("Ride request not found.")
            if (
                ride.status == RideRequestStatus.REQUESTED
                and ride.expires_at <= now
                and not await self.repo.has_active_dispatch_or_trip(ride.id)
            ):
                await self.repo.mark_expired(ride, expired_at=now)
            await self.session.refresh(ride)

        return RideRequestRead.model_validate(ride)

    async def cancel_ride_request(
        self,
        user: User,
        ride_id: uuid.UUID,
        payload: RideCancelRequest | None = None,
    ) -> RideRequestRead:
        """
        Cancel an owned REQUESTED ride under row-level lock (`SELECT ... FOR UPDATE`).

        If the ride is discovered to be past `expires_at`, the transition to `EXPIRED`
        (with `expired_at = now`) is committed BEFORE raising `409 Conflict`.
        """
        self._ensure_active_passenger(user)
        now = datetime.now(timezone.utc)
        payload = payload or RideCancelRequest()
        expired_conflict = False
        cancelled_trip_id: uuid.UUID | None = None

        async with self._transaction():
            ride = await self.repo.get_owned_for_update(ride_id, user.id)
            if ride is None:
                raise RideRequestNotFoundError("Ride request not found.")

            if (
                ride.status == RideRequestStatus.REQUESTED
                and ride.expires_at <= now
                and not await self.repo.has_active_dispatch_or_trip(ride.id)
            ):
                await self.repo.mark_expired(ride, expired_at=now)
                expired_conflict = True
            elif ride.status != RideRequestStatus.REQUESTED:
                raise InvalidRideStateTransitionError(
                    f"Ride request in '{ride.status.value}' state cannot be cancelled."
                )
            else:
                await self.repo.mark_cancelled(
                    ride,
                    cancelled_at=now,
                    cancellation_reason=payload.cancellation_reason,
                )
                # Cancel any active dispatch associated with this ride
                active_dispatch = await self.dispatch_repo.get_active_for_ride_request_for_update(ride.id)
                if active_dispatch is not None:
                    from app.modules.dispatch.models import DispatchAttemptOutcome

                    open_attempt = await self.dispatch_repo.get_open_offered_attempt_for_update(
                        active_dispatch.id
                    )
                    if open_attempt is not None:
                        await self.dispatch_repo.mark_attempt_outcome(
                            open_attempt,
                            outcome=DispatchAttemptOutcome.CANCELLED,
                            responded_at=now,
                            reason="Ride request cancelled by passenger",
                        )
                    await self.dispatch_repo.mark_cancelled(
                        active_dispatch,
                        cancelled_at=now,
                        cancellation_reason="Ride request cancelled by passenger",
                    )
                # Cancel any active Trip associated with this ride
                from app.modules.trips.repository import TripRepository
                from app.modules.trips.service import cancel_active_trip_for_cascade

                active_trip = await TripRepository(self.session).get_by_ride_request_id(
                    ride.id
                )
                if active_trip is not None:
                    cancelled_trip = await cancel_active_trip_for_cascade(
                        self.session,
                        trip_id=active_trip.id,
                        cancelled_at=now,
                        reason=payload.cancellation_reason
                        or "Ride request cancelled by passenger",
                    )
                    if cancelled_trip is not None:
                        cancelled_trip_id = cancelled_trip.id
                        from app.modules.drivers.repository import DriverRepository
                        from app.modules.notifications.events import (
                            emit_trip_cancelled_in_tx,
                        )

                        drv = await DriverRepository(self.session).get_by_id(
                            cancelled_trip.driver_profile_id
                        )
                        await emit_trip_cancelled_in_tx(
                            self.session,
                            passenger_id=cancelled_trip.passenger_id,
                            driver_user_id=drv.user_id if drv else None,
                            trip_id=cancelled_trip.id,
                            reason=payload.cancellation_reason
                            or "Ride request cancelled by passenger",
                        )
                await self.session.refresh(ride)

        if expired_conflict:
            raise InvalidRideStateTransitionError(
                "Ride request has expired and cannot be cancelled."
            )

        if cancelled_trip_id is not None:
            from app.core.redis import publish_trip_event

            await publish_trip_event(
                cancelled_trip_id,
                {
                    "type": "trip_status",
                    "trip_id": str(cancelled_trip_id),
                    "status": "cancelled",
                    "reason": payload.cancellation_reason
                    or "Ride request cancelled by passenger",
                },
            )

        logger.info(
            "Cancelled ride_request id=%s passenger_id=%s",
            ride.id,
            user.id,
        )
        return RideRequestRead.model_validate(ride)
