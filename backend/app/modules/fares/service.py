"""
RideFlow — Fare Service (Milestone 10, Phase 1)

Implements:
- `estimate_fare`: Server-authoritative pre-booking FareQuote calculation & persistence
- `finalize_trip_fare`: Immutable TripFare calculation & persistence during Trip completion
- `get_trip_fare`: RBAC/IDOR-protected retrieval of a Trip's finalized fare
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.drivers.service import _haversine_meters
from app.modules.fares.engine import (
    FareEngine,
    FareEngineError,
    InvalidFareInputError,
    get_pricing_rule_for_ride_type,
)
from app.modules.fares.models import FareQuote, TripFare
from app.modules.fares.repository import FareRepository
from app.modules.fares.schemas import FareEstimateRequest, FareQuoteRead, TripFareRead
from app.modules.rides.models import RideRequest
from app.modules.tracking.repository import TripLocationHistoryRepository
from app.modules.trips.models import Trip, TripStatus
from app.modules.trips.repository import TripRepository
from app.modules.users.models import User, UserRole

logger = logging.getLogger(__name__)


class FareError(Exception):
    """Base exception for fare domain operations."""


class FareNotFoundError(FareError):
    """Raised when a referenced Trip or FareQuote does not exist."""


class UnauthorizedFareAccessError(FareError):
    """Raised when the caller is not authorized to view or estimate the fare."""


class TripFareNotFinalizedError(FareError):
    """Raised when a Trip has not yet been finalized with a TripFare."""


class FareValidationError(FareError):
    """Raised when fare inputs or timestamps are invalid."""


class FareService:
    """Orchestrates fare estimation, finalization, and authorized retrieval."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.fare_repo = FareRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)
        self.history_repo = TripLocationHistoryRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def estimate_fare(
        self,
        *,
        current_user: User,
        payload: FareEstimateRequest,
    ) -> FareQuoteRead:
        """
        Compute and persist an informational `FareQuote` for `current_user`.
        Accessible to `PASSENGER` and `ADMIN` roles.
        """
        if current_user.role not in (UserRole.PASSENGER, UserRole.ADMIN):
            raise UnauthorizedFareAccessError(
                "Only passengers or admins can request a fare estimate."
            )

        distance_m = _haversine_meters(
            payload.pickup_latitude,
            payload.pickup_longitude,
            payload.dropoff_latitude,
            payload.dropoff_longitude,
        )
        if distance_m < settings.RIDE_MIN_DISTANCE_METERS:
            raise FareValidationError(
                f"Pickup and dropoff must be at least {settings.RIDE_MIN_DISTANCE_METERS}m apart."
            )
        if distance_m > settings.RIDE_MAX_DISTANCE_METERS:
            raise FareValidationError(
                f"Estimated distance exceeds maximum allowed ({settings.RIDE_MAX_DISTANCE_METERS}m)."
            )

        duration_s = max(
            1, int(round(distance_m / settings.FARE_ESTIMATED_AVERAGE_SPEED_MPS))
        )

        try:
            rule = get_pricing_rule_for_ride_type(payload.ride_type)
            breakdown = FareEngine.calculate(
                rule=rule,
                distance_meters=distance_m,
                duration_seconds=duration_s,
            )
        except FareEngineError as exc:
            raise FareValidationError(str(exc)) from exc

        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(minutes=settings.FARE_QUOTE_TTL_MINUTES)

        async with self._transaction():
            quote = FareQuote(
                passenger_id=current_user.id,
                ride_request_id=None,
                ride_type=breakdown.ride_type,
                currency=breakdown.currency,
                distance_source="straight_line_haversine",
                estimated_distance_meters=breakdown.distance_meters,
                estimated_duration_seconds=breakdown.duration_seconds,
                base_fare_paise=breakdown.base_fare_paise,
                distance_fare_paise=breakdown.distance_fare_paise,
                time_fare_paise=breakdown.time_fare_paise,
                platform_fee_paise=breakdown.platform_fee_paise,
                total_amount_paise=breakdown.total_amount_paise,
                surge_multiplier=breakdown.surge_multiplier,
                expires_at=expires_at,
                created_at=now,
            )
            await self.fare_repo.create_quote(quote)
            await self.session.refresh(quote)

        return FareQuoteRead.model_validate(quote)

    async def finalize_trip_fare(
        self,
        *,
        trip: Trip,
        ride: RideRequest,
        finalized_at: datetime | None = None,
    ) -> TripFare:
        """
        Compute and persist the immutable `TripFare` for a completed `Trip`
        inside the caller's active database transaction.

        - Requires valid `started_at` and `completed_at` with `completed_at >= started_at`.
        - Uses `trip_location_history` when at least `FARE_MIN_WAYPOINTS_FOR_ROUTE_DISTANCE`
          chronological samples exist; otherwise falls back to pickup-to-dropoff distance.
        - Idempotent via existing-row check + SAVEPOINT `IntegrityError` handling.
        """
        existing = await self.fare_repo.get_trip_fare_by_trip_id(trip.id)
        if existing is not None:
            return existing

        if trip.started_at is None or trip.completed_at is None:
            raise InvalidFareInputError(
                "Trip must have both started_at and completed_at to finalize fare."
            )
        if trip.completed_at < trip.started_at:
            raise InvalidFareInputError(
                "Trip completed_at cannot be earlier than started_at."
            )

        duration_seconds = int((trip.completed_at - trip.started_at).total_seconds())

        waypoints, total_waypoints = await self.history_repo.list_for_trip(
            trip.id, limit=10_000, offset=0
        )
        if len(waypoints) >= settings.FARE_MIN_WAYPOINTS_FOR_ROUTE_DISTANCE:
            distance_meters = 0.0
            for prev_wp, curr_wp in zip(waypoints, waypoints[1:]):
                distance_meters += _haversine_meters(
                    prev_wp.latitude,
                    prev_wp.longitude,
                    curr_wp.latitude,
                    curr_wp.longitude,
                )
            distance_source = "trip_location_history"
        else:
            distance_meters = _haversine_meters(
                ride.pickup_latitude,
                ride.pickup_longitude,
                ride.dropoff_latitude,
                ride.dropoff_longitude,
            )
            distance_source = "pickup_dropoff_fallback"

        rule = get_pricing_rule_for_ride_type(ride.ride_type)
        breakdown = FareEngine.calculate(
            rule=rule,
            distance_meters=distance_meters,
            duration_seconds=duration_seconds,
        )

        linked_quote = await self.fare_repo.get_quote_by_ride_request_id(ride.id)

        eff_finalized_at = finalized_at or trip.completed_at
        trip_fare = TripFare(
            trip_id=trip.id,
            fare_quote_id=linked_quote.id if linked_quote is not None else None,
            ride_type=breakdown.ride_type,
            currency=breakdown.currency,
            distance_source=distance_source,
            waypoint_count=total_waypoints,
            actual_distance_meters=breakdown.distance_meters,
            actual_duration_seconds=breakdown.duration_seconds,
            base_fare_paise=breakdown.base_fare_paise,
            distance_fare_paise=breakdown.distance_fare_paise,
            time_fare_paise=breakdown.time_fare_paise,
            platform_fee_paise=breakdown.platform_fee_paise,
            cancellation_fee_paise=breakdown.cancellation_fee_paise,
            total_amount_paise=breakdown.total_amount_paise,
            surge_multiplier=breakdown.surge_multiplier,
            pricing_snapshot={
                **breakdown.pricing_snapshot,
                "distance_source": distance_source,
                "waypoint_count": total_waypoints,
            },
            finalized_at=eff_finalized_at,
        )

        try:
            async with self.session.begin_nested():
                await self.fare_repo.create_trip_fare(trip_fare)
        except IntegrityError:
            existing = await self.fare_repo.get_trip_fare_by_trip_id(trip.id)
            if existing is not None:
                return existing
            raise

        return trip_fare

    async def get_trip_fare(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> TripFareRead:
        """
        Retrieve the finalized `TripFare` for `trip_id`.
        Enforces strict IDOR protection (owning passenger, assigned driver, or ADMIN).
        """
        trip = await self.trip_repo.get_by_id(trip_id)
        if trip is None:
            raise FareNotFoundError("Trip not found.")

        authorized = False
        if current_user.role == UserRole.ADMIN:
            authorized = True
        elif trip.passenger_id == current_user.id:
            authorized = True
        else:
            driver_profile = await self.driver_repo.get_by_id(trip.driver_profile_id)
            if driver_profile is not None and driver_profile.user_id == current_user.id:
                authorized = True

        if not authorized:
            raise UnauthorizedFareAccessError(
                "You are not authorized to access this trip's fare."
            )

        trip_fare = await self.fare_repo.get_trip_fare_by_trip_id(trip.id)
        if trip_fare is None:
            if trip.status != TripStatus.COMPLETED:
                raise TripFareNotFinalizedError(
                    f"Trip fare is not finalized (current trip status: '{trip.status.value}')."
                )
            raise TripFareNotFinalizedError("Final fare record not found for this trip.")

        return TripFareRead.model_validate(trip_fare)
