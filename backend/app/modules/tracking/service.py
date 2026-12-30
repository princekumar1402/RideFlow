"""
RideFlow — Real-Time Tracking & WebSocket Ticket Service (Milestone 9, Phase 2)

Implements:
- Single-use, short-lived WebSocket ticket issuance (`POST /api/v1/ws/tickets`)
  and atomic `GETDEL` consumption with SHA-256 hashing and live DB revalidation.
- Passenger live driver location REST snapshot (`GET /api/v1/trips/{trip_id}/driver-location`)
  with Redis-first reads, PostgreSQL fallback, freshness calculation, and RBAC/IDOR checks.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import math
import secrets
from typing import Any
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import (
    atomic_upsert_driver_location,
    consume_ws_ticket_payload,
    get_driver_location_from_redis,
    publish_trip_event,
    store_ws_ticket_payload,
)
from app.modules.drivers.models import (
    DriverAvailabilityStatus,
)
from app.modules.drivers.repository import DriverLocationRepository, DriverRepository
from app.modules.drivers.schemas import DriverLocationUpdate
from app.modules.drivers.service import (
    DriverNotEligibleError,
    DriverService,
    InactiveDriverAccountError,
    InvalidLocationTelemetryError,
    _haversine_meters,
)
from app.modules.tracking.repository import TripLocationHistoryRepository
from app.modules.tracking.schemas import (
    TripDriverLocationRead,
    TripLocationHistoryItem,
    TripLocationHistoryPage,
    WsTicketClaims,
    WsTicketPurpose,
    WsTicketRequest,
    WsTicketResponse,
)
from app.modules.trips.models import Trip, TripStatus
from app.modules.trips.repository import TripRepository
from app.modules.trips.service import (
    TripNotFoundError,
    TripTrackingUnavailableError,
    UnauthorizedTripAccessError,
)
from app.modules.users.models import User, UserRole
from app.modules.users.repository import UserRepository
from app.modules.vehicles.service import DatabaseVehicleEligibilityChecker

logger = logging.getLogger(__name__)

_ACTIVE_TRACKING_TRIP_STATUSES = frozenset({TripStatus.ACCEPTED, TripStatus.IN_PROGRESS})


# ---------------------------------------------------------------------------
# Ticket Domain Exceptions
# ---------------------------------------------------------------------------
class WsTicketError(Exception):
    """Base exception for WebSocket ticket operations."""


class WsTicketUnauthorizedError(WsTicketError):
    """Raised when the caller is not authorized for the requested ticket or claim."""


class WsTicketNotFoundError(WsTicketError):
    """Raised when a referenced Trip does not exist."""


class WsTicketConflictError(WsTicketError):
    """Raised when the Trip or Driver state is ineligible for real-time tracking."""


class WsTicketInvalidError(WsTicketError):
    """Raised when a ticket is missing, malformed, expired, or already used."""


class WsTicketMismatchError(WsTicketError):
    """Raised when a ticket's bound purpose or trip_id does not match the target."""


class WsTicketServiceUnavailableError(WsTicketError):
    """Raised when Redis is unavailable during ticket issuance or consumption."""


def hash_ws_ticket(raw_ticket: str) -> str:
    """Compute the SHA-256 hex digest of an opaque WebSocket ticket."""
    return hashlib.sha256(raw_ticket.encode("utf-8")).hexdigest()


def _parse_optional_float(value: str | None) -> float | None:
    if value is None or value == "":
        return None
    parsed = float(value)
    return parsed if math.isfinite(parsed) else None


def _parse_ms_timestamp(value: str | None) -> datetime | None:
    if value is None or value == "":
        return None
    ms = int(value)
    return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)


def _compute_freshness_status(reference_ts: datetime, now: datetime) -> str:
    age_seconds = max(0.0, (now - reference_ts).total_seconds())
    if age_seconds <= settings.TRACKING_STALE_THRESHOLD_SECONDS:
        return "live"
    return "stale"


class WsTicketService:
    """Issues and atomically consumes single-use short-lived WebSocket tickets."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.user_repo = UserRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)

    async def _authorize_trip_participant(
        self,
        user: User,
        trip_id: uuid.UUID,
    ) -> None:
        trip = await self.trip_repo.get_by_id_hydrated(trip_id)
        if trip is None:
            raise WsTicketNotFoundError("Trip not found.")

        authorized = False
        if user.role == UserRole.ADMIN:
            authorized = True
        elif trip.passenger_id == user.id:
            authorized = True
        else:
            driver_profile = await self.driver_repo.get_by_id(trip.driver_profile_id)
            if driver_profile is not None and driver_profile.user_id == user.id:
                authorized = True

        if not authorized:
            raise WsTicketUnauthorizedError(
                "You are not authorized to track this trip."
            )

        if trip.status not in _ACTIVE_TRACKING_TRIP_STATUSES:
            raise WsTicketConflictError(
                f"Real-time tracking is not available for trip in '{trip.status.value}' state."
            )

    async def _authorize_trip_chat_participant(
        self,
        user: User,
        trip_id: uuid.UUID,
    ) -> None:
        trip = await self.trip_repo.get_by_id_hydrated(trip_id)
        if trip is None:
            raise WsTicketNotFoundError("Trip not found.")

        authorized = False
        if user.role == UserRole.PASSENGER and trip.passenger_id == user.id:
            authorized = True
        elif user.role == UserRole.DRIVER:
            driver_profile = await self.driver_repo.get_by_id(trip.driver_profile_id)
            if driver_profile is not None and driver_profile.user_id == user.id:
                authorized = True

        if not authorized:
            raise WsTicketUnauthorizedError(
                "You are not authorized to access chat for this trip."
            )

        if trip.status not in _ACTIVE_TRACKING_TRIP_STATUSES:
            raise WsTicketConflictError(
                f"In-trip chat is not active for trip in '{trip.status.value}' state."
            )

    async def _authorize_driver_location_publisher(
        self,
        user: User,
    ) -> uuid.UUID:
        if user.role != UserRole.DRIVER:
            raise WsTicketUnauthorizedError(
                "Only drivers can obtain a driver_location WebSocket ticket."
            )

        driver_profile = await self.driver_repo.get_by_user_id(user.id)
        if driver_profile is None:
            raise WsTicketUnauthorizedError("Driver profile not found.")

        if driver_profile.availability_status not in (
            DriverAvailabilityStatus.ONLINE,
            DriverAvailabilityStatus.ON_TRIP,
        ):
            raise WsTicketConflictError(
                "Driver must be online or on_trip to stream location."
            )

        driver_service = DriverService(
            self.session,
            vehicle_checker=DatabaseVehicleEligibilityChecker(self.session),
        )
        blockers = await driver_service._compute_blockers(user, driver_profile)
        if blockers:
            raise WsTicketConflictError(" ".join(blockers))
        return driver_profile.id

    async def issue_ticket(
        self,
        *,
        current_user: User,
        payload: WsTicketRequest,
    ) -> WsTicketResponse:
        """
        Validate participant/driver eligibility, generate an opaque 32-byte URL-safe
        ticket, and store its SHA-256 hash in Redis with configurable TTL.
        """
        if not current_user.is_active:
            raise WsTicketUnauthorizedError("Account is inactive.")

        driver_profile_id: uuid.UUID | None = None
        if payload.purpose == WsTicketPurpose.DRIVER_LOCATION:
            driver_profile_id = await self._authorize_driver_location_publisher(
                current_user
            )
        elif payload.purpose == WsTicketPurpose.TRIP_TRACKING:
            assert payload.trip_id is not None
            await self._authorize_trip_participant(current_user, payload.trip_id)
        elif payload.purpose == WsTicketPurpose.TRIP_CHAT:
            assert payload.trip_id is not None
            await self._authorize_trip_chat_participant(current_user, payload.trip_id)

        raw_ticket = secrets.token_urlsafe(32)
        ticket_hash = hash_ws_ticket(raw_ticket)
        ttl_seconds = settings.TRACKING_WS_TICKET_TTL_SECONDS

        claims_payload = json.dumps(
            {
                "user_id": str(current_user.id),
                "role": current_user.role.value,
                "purpose": payload.purpose.value,
                "trip_id": str(payload.trip_id) if payload.trip_id else None,
                "driver_profile_id": (
                    str(driver_profile_id) if driver_profile_id else None
                ),
            }
        )

        stored = await store_ws_ticket_payload(ticket_hash, claims_payload, ttl_seconds)
        if not stored:
            raise WsTicketServiceUnavailableError(
                "Real-time ticket service is temporarily unavailable."
            )

        return WsTicketResponse(
            ticket=raw_ticket,
            expires_in=ttl_seconds,
            purpose=payload.purpose,
            trip_id=payload.trip_id,
        )

    async def consume_ticket(
        self,
        *,
        raw_ticket: str,
        expected_purpose: WsTicketPurpose,
        expected_trip_id: uuid.UUID | None = None,
    ) -> WsTicketClaims:
        """
        Atomically consume a single-use WebSocket ticket via Redis GETDEL,
        verify binding claims, and revalidate live PostgreSQL user/trip/driver state.
        """
        if (
            not isinstance(raw_ticket, str)
            or not raw_ticket
            or len(raw_ticket) < 16
            or len(raw_ticket) > 256
            or any(ch.isspace() for ch in raw_ticket)
        ):
            raise WsTicketInvalidError("Malformed WebSocket ticket.")

        ticket_hash = hash_ws_ticket(raw_ticket)
        payload_json, redis_available = await consume_ws_ticket_payload(ticket_hash)
        if not redis_available:
            raise WsTicketServiceUnavailableError(
                "Real-time ticket service is temporarily unavailable."
            )
        if payload_json is None:
            raise WsTicketInvalidError("Invalid, expired, or already used WebSocket ticket.")

        try:
            data = json.loads(payload_json)
            claims = WsTicketClaims(
                user_id=uuid.UUID(data["user_id"]),
                role=str(data["role"]),
                purpose=WsTicketPurpose(data["purpose"]),
                trip_id=uuid.UUID(data["trip_id"]) if data.get("trip_id") else None,
                driver_profile_id=(
                    uuid.UUID(data["driver_profile_id"])
                    if data.get("driver_profile_id")
                    else None
                ),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise WsTicketInvalidError("Corrupted WebSocket ticket payload.") from exc

        if claims.purpose != expected_purpose:
            raise WsTicketMismatchError("WebSocket ticket purpose mismatch.")
        if expected_trip_id != claims.trip_id:
            raise WsTicketMismatchError("WebSocket ticket trip binding mismatch.")

        # Revalidate live PostgreSQL user activity and role
        user = await self.user_repo.get_by_id(claims.user_id)
        if user is None or not user.is_active or user.role.value != claims.role:
            raise WsTicketUnauthorizedError(
                "User is inactive or no longer matches ticket role."
            )

        if expected_purpose == WsTicketPurpose.TRIP_TRACKING:
            if expected_trip_id is None:
                raise WsTicketMismatchError("Trip ID is required for trip tracking.")
            await self._authorize_trip_participant(user, expected_trip_id)
        elif expected_purpose == WsTicketPurpose.DRIVER_LOCATION:
            resolved_profile_id = await self._authorize_driver_location_publisher(user)
            if claims.driver_profile_id != resolved_profile_id:
                raise WsTicketUnauthorizedError(
                    "Driver profile binding mismatch."
                )

        return claims


class TripTrackingService:
    """Provides authorized live driver location snapshots for active Trips."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)
        self.location_repo = DriverLocationRepository(session)

    @staticmethod
    def _compute_eta(
        trip: Trip,
        latitude: float | None,
        longitude: float | None,
    ) -> tuple[int | None, float | None]:
        """Compute Haversine remaining distance and ETA using configured average speed."""
        if (
            latitude is None
            or longitude is None
            or not (math.isfinite(latitude) and math.isfinite(longitude))
        ):
            return None, None
        ride = trip.__dict__.get("ride_request")
        if ride is None:
            return None, None
        if trip.status == TripStatus.ACCEPTED:
            target_lat, target_lon = ride.pickup_latitude, ride.pickup_longitude
        elif trip.status == TripStatus.IN_PROGRESS:
            target_lat, target_lon = ride.dropoff_latitude, ride.dropoff_longitude
        else:
            return None, None
        remaining_m = round(
            _haversine_meters(latitude, longitude, target_lat, target_lon),
            2,
        )
        speed_mps = max(0.1, float(settings.FARE_ESTIMATED_AVERAGE_SPEED_MPS))
        eta_s = max(0, int(round(remaining_m / speed_mps)))
        return eta_s, remaining_m

    async def get_trip_driver_location(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> TripDriverLocationRead:
        """
        Return the assigned driver's latest location for an `ACCEPTED` or `IN_PROGRESS` Trip.
        Reads Redis first and falls back to PostgreSQL `driver_locations`.
        """
        trip = await self.trip_repo.get_by_id_hydrated(trip_id)
        if trip is None:
            raise TripNotFoundError("Trip not found.")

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
            raise UnauthorizedTripAccessError(
                "You are not authorized to access this trip's location."
            )

        if trip.status not in _ACTIVE_TRACKING_TRIP_STATUSES:
            raise TripTrackingUnavailableError(
                f"Live location tracking is only available for accepted or in-progress trips "
                f"(current status: '{trip.status.value}')."
            )

        now = datetime.now(timezone.utc)

        # 1. Attempt Redis snapshot retrieval
        redis_data, redis_available = await get_driver_location_from_redis(
            trip.driver_profile_id
        )
        redis_snapshot: TripDriverLocationRead | None = None
        redis_ref_ts: datetime | None = None
        if redis_data is not None:
            try:
                lat = float(redis_data["latitude"])
                lon = float(redis_data["longitude"])
                if not (math.isfinite(lat) and math.isfinite(lon)):
                    raise ValueError("Non-finite coordinates in Redis")
                recorded_at = _parse_ms_timestamp(redis_data.get("recorded_at_ms"))
                updated_at = _parse_ms_timestamp(redis_data.get("updated_at_ms"))
                redis_ref_ts = recorded_at or updated_at or now
                freshness = _compute_freshness_status(redis_ref_ts, now)
                eta_seconds, remaining_distance_meters = self._compute_eta(trip, lat, lon)
                redis_snapshot = TripDriverLocationRead(
                    trip_id=trip.id,
                    driver_profile_id=trip.driver_profile_id,
                    latitude=lat,
                    longitude=lon,
                    accuracy_meters=_parse_optional_float(
                        redis_data.get("accuracy_meters")
                    ),
                    speed_mps=_parse_optional_float(redis_data.get("speed_mps")),
                    heading_deg=_parse_optional_float(redis_data.get("heading_deg")),
                    recorded_at=recorded_at,
                    updated_at=updated_at,
                    freshness_status=freshness,
                    source="redis",
                    realtime_available=True,
                    eta_seconds=eta_seconds,
                    remaining_distance_meters=remaining_distance_meters,
                )
                if freshness == "live":
                    return redis_snapshot
            except (KeyError, ValueError, TypeError) as exc:
                logger.warning(
                    "Ignoring malformed Redis location for driver_profile_id=%s: %s",
                    trip.driver_profile_id,
                    exc,
                )

        # 2. Fall back to PostgreSQL DriverLocation (or compare when Redis cache is stale)
        pg_loc = await self.location_repo.get_by_driver_profile_id(
            trip.driver_profile_id
        )
        if pg_loc is None:
            if redis_snapshot is not None:
                return redis_snapshot
            return TripDriverLocationRead(
                trip_id=trip.id,
                driver_profile_id=trip.driver_profile_id,
                freshness_status="unavailable",
                source="none",
                realtime_available=redis_available,
            )

        pg_ref_ts = pg_loc.recorded_at or pg_loc.updated_at
        if redis_snapshot is not None and redis_ref_ts is not None and pg_ref_ts <= redis_ref_ts:
            return redis_snapshot

        freshness = _compute_freshness_status(pg_ref_ts, now)

        # Lazily warm/heal Redis if Redis is reachable and location is within Redis TTL
        if redis_available:
            age_sec = (now - pg_loc.updated_at).total_seconds()
            remaining_ttl = int(settings.TRACKING_REDIS_TTL_SECONDS - age_sec)
            if remaining_ttl > 0:
                await atomic_upsert_driver_location(
                    driver_profile_id=trip.driver_profile_id,
                    latitude=pg_loc.latitude,
                    longitude=pg_loc.longitude,
                    accuracy_meters=pg_loc.accuracy_meters,
                    speed_mps=pg_loc.speed_mps,
                    heading_deg=pg_loc.heading_deg,
                    recorded_at_ms=int((pg_loc.recorded_at or pg_loc.updated_at).timestamp() * 1000),
                    updated_at_ms=int(pg_loc.updated_at.timestamp() * 1000),
                    trip_id=trip.id,
                    ttl_seconds=remaining_ttl,
                )

        eta_seconds, remaining_distance_meters = self._compute_eta(
            trip, pg_loc.latitude, pg_loc.longitude
        )
        return TripDriverLocationRead(
            trip_id=trip.id,
            driver_profile_id=trip.driver_profile_id,
            latitude=pg_loc.latitude,
            longitude=pg_loc.longitude,
            accuracy_meters=pg_loc.accuracy_meters,
            speed_mps=pg_loc.speed_mps,
            heading_deg=pg_loc.heading_deg,
            recorded_at=pg_loc.recorded_at,
            updated_at=pg_loc.updated_at,
            freshness_status=freshness,
            source="postgres_fallback",
            realtime_available=redis_available,
            eta_seconds=eta_seconds,
            remaining_distance_meters=remaining_distance_meters,
        )


class DriverWsLocationService:
    """Handles WebSocket GPS frame validation, atomic Redis upsert, throttled DB sync, and Pub/Sub broadcast."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.user_repo = UserRepository(session)
        self.driver_repo = DriverRepository(session)
        self.location_repo = DriverLocationRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_service = DriverService(
            session,
            vehicle_checker=DatabaseVehicleEligibilityChecker(session),
        )

    async def ingest_frame(
        self,
        *,
        user_id: uuid.UUID,
        driver_profile_id: uuid.UUID,
        payload: DriverLocationUpdate,
        last_db_sync_at: datetime | None,
    ) -> tuple[dict[str, Any], datetime | None]:
        """
        Validate a driver GPS frame, update Redis atomically, perform throttled
        PostgreSQL sync, and publish to any active Trip Pub/Sub channel.
        Returns `(response_frame, updated_last_db_sync_at)`.
        """
        now = datetime.now(timezone.utc)
        effective_recorded_at = DriverService.validate_telemetry_bounds(payload, now)

        user = await self.user_repo.get_by_id(user_id)
        if user is None or not user.is_active:
            raise InactiveDriverAccountError("Account is inactive.")

        profile = await self.driver_repo.get_by_id(driver_profile_id)
        if profile is None or profile.user_id != user.id:
            raise DriverNotEligibleError("Driver profile not found.")

        if profile.availability_status not in (
            DriverAvailabilityStatus.ONLINE,
            DriverAvailabilityStatus.ON_TRIP,
        ):
            raise DriverNotEligibleError(
                "Driver must be online or on_trip to stream location."
            )

        blockers = await self.driver_service._compute_blockers(user, profile)
        if blockers:
            raise DriverNotEligibleError(" ".join(blockers))

        # Check plausibility against Redis latest state or PostgreSQL fallback
        redis_prev, _ = await get_driver_location_from_redis(profile.id)
        is_duplicate = False
        if redis_prev is not None and "latitude" in redis_prev and "longitude" in redis_prev:
            try:
                prev_lat = float(redis_prev["latitude"])
                prev_lon = float(redis_prev["longitude"])
                prev_rec = _parse_ms_timestamp(redis_prev.get("recorded_at_ms"))
                prev_upd = _parse_ms_timestamp(redis_prev.get("updated_at_ms")) or now
                is_duplicate = DriverService.evaluate_location_delta(
                    prev_lat=prev_lat,
                    prev_lon=prev_lon,
                    prev_recorded_at=prev_rec,
                    prev_updated_at=prev_upd,
                    payload=payload,
                    effective_recorded_at=effective_recorded_at,
                    driver_profile_id=profile.id,
                )
            except (ValueError, TypeError):
                pass
        else:
            pg_prev = await self.location_repo.get_by_driver_profile_id(profile.id)
            if pg_prev is not None:
                is_duplicate = DriverService.evaluate_location_delta(
                    prev_lat=pg_prev.latitude,
                    prev_lon=pg_prev.longitude,
                    prev_recorded_at=pg_prev.recorded_at,
                    prev_updated_at=pg_prev.updated_at,
                    payload=payload,
                    effective_recorded_at=effective_recorded_at,
                    driver_profile_id=profile.id,
                )

        if is_duplicate:
            return (
                {
                    "type": "ack",
                    "status": "duplicate",
                    "persisted_to_db": False,
                    "live_broadcast_sent": False,
                },
                last_db_sync_at,
            )

        active_trip = await self.trip_repo.get_active_for_driver(profile.id)
        active_trip_id = (
            active_trip.id
            if active_trip is not None
            and active_trip.status in _ACTIVE_TRACKING_TRIP_STATUSES
            else None
        )

        redis_synced, redis_status = await atomic_upsert_driver_location(
            driver_profile_id=profile.id,
            latitude=payload.latitude,
            longitude=payload.longitude,
            accuracy_meters=payload.accuracy_meters,
            speed_mps=payload.speed_mps,
            heading_deg=payload.heading_deg,
            recorded_at_ms=int(effective_recorded_at.timestamp() * 1000),
            updated_at_ms=int(now.timestamp() * 1000),
            trip_id=active_trip_id,
        )
        if redis_status == "out_of_order":
            raise InvalidLocationTelemetryError("Out-of-order location update rejected.")
        if redis_status == "duplicate":
            return (
                {
                    "type": "ack",
                    "status": "duplicate",
                    "persisted_to_db": False,
                    "live_broadcast_sent": False,
                },
                last_db_sync_at,
            )

        persisted_to_db = False
        history_recorded = False
        new_last_db_sync_at = last_db_sync_at
        sync_due = (
            last_db_sync_at is None
            or (now - last_db_sync_at).total_seconds()
            >= settings.TRACKING_DB_SYNC_INTERVAL_SECONDS
            or not redis_synced
        )
        if sync_due:
            try:
                await self.location_repo.upsert(
                    driver_profile_id=profile.id,
                    latitude=payload.latitude,
                    longitude=payload.longitude,
                    accuracy_meters=payload.accuracy_meters,
                    speed_mps=payload.speed_mps,
                    heading_deg=payload.heading_deg,
                    recorded_at=payload.recorded_at,
                    updated_at=now,
                )
                await self.session.commit()
                persisted_to_db = True
                new_last_db_sync_at = now
            except Exception as exc:
                await self.session.rollback()
                logger.warning(
                    "Deferred WS DB sync for driver_profile_id=%s: %s",
                    profile.id,
                    exc,
                )

        if active_trip_id is not None and active_trip.status == TripStatus.IN_PROGRESS:
            try:
                history_svc = TripLocationHistoryService(self.session)
                recorded = await history_svc.maybe_record_sample(
                    trip_id=active_trip_id,
                    driver_profile_id=profile.id,
                    latitude=payload.latitude,
                    longitude=payload.longitude,
                    accuracy_meters=payload.accuracy_meters,
                    speed_mps=payload.speed_mps,
                    heading_deg=payload.heading_deg,
                    recorded_at=effective_recorded_at,
                    created_at=now,
                )
                if recorded:
                    await self.session.commit()
                    history_recorded = True
            except Exception as exc:
                await self.session.rollback()
                history_recorded = False
                logger.warning(
                    "Failed to persist trip_location_history for trip_id=%s: %s",
                    active_trip_id,
                    exc,
                )

        if not redis_synced:
            return (
                {
                    "type": "error",
                    "code": "live_transport_unavailable",
                    "persisted_to_db": persisted_to_db,
                    "live_broadcast_sent": False,
                },
                new_last_db_sync_at,
            )

        live_broadcast_sent = False
        if active_trip_id is not None:
            hydrated_trip = await self.trip_repo.get_by_id_hydrated(active_trip_id)
            eta_seconds, remaining_distance_meters = (
                TripTrackingService._compute_eta(
                    hydrated_trip,
                    payload.latitude,
                    payload.longitude,
                )
                if hydrated_trip is not None
                else (None, None)
            )
            event = {
                "type": "location_update",
                "trip_id": str(active_trip_id),
                "driver_profile_id": str(driver_profile_id),
                "latitude": payload.latitude,
                "longitude": payload.longitude,
                "accuracy_meters": payload.accuracy_meters,
                "speed_mps": payload.speed_mps,
                "heading_deg": payload.heading_deg,
                "recorded_at": effective_recorded_at.isoformat(),
                "updated_at": now.isoformat(),
                "freshness_status": "live",
                "eta_seconds": eta_seconds,
                "remaining_distance_meters": remaining_distance_meters,
            }
            live_broadcast_sent = await publish_trip_event(active_trip_id, event)
            if not live_broadcast_sent:
                return (
                    {
                        "type": "error",
                        "code": "live_transport_unavailable",
                        "persisted_to_db": persisted_to_db,
                        "live_broadcast_sent": False,
                    },
                    new_last_db_sync_at,
                )

        return (
            {
                "type": "ack",
                "status": "updated",
                "persisted_to_db": persisted_to_db,
                "history_recorded": history_recorded,
                "live_broadcast_sent": live_broadcast_sent,
                "trip_id": str(active_trip_id) if active_trip_id else None,
            },
            new_last_db_sync_at,
        )


class TripLocationHistoryService:
    """
    Manages sampled GPS route-history persistence during `IN_PROGRESS` Trips,
    authorized chronological route retrieval, and bounded-batch retention purge.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.history_repo = TripLocationHistoryRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)

    async def maybe_record_sample(
        self,
        *,
        trip_id: uuid.UUID,
        driver_profile_id: uuid.UUID | None,
        latitude: float,
        longitude: float,
        accuracy_meters: float | None,
        speed_mps: float | None,
        heading_deg: float | None,
        recorded_at: datetime,
        created_at: datetime | None = None,
    ) -> bool:
        """
        Persist a sampled GPS waypoint for `trip_id` if sampling thresholds
        (`TRACKING_HISTORY_SAMPLE_SECONDS` or `TRACKING_HISTORY_SAMPLE_METERS`)
        are met and `recorded_at` is monotonically non-decreasing.
        """
        if not (
            math.isfinite(latitude)
            and math.isfinite(longitude)
            and -90.0 <= latitude <= 90.0
            and -180.0 <= longitude <= 180.0
        ):
            raise InvalidLocationTelemetryError("Invalid GPS coordinates for history.")

        eff_created_at = created_at or datetime.now(timezone.utc)
        latest = await self.history_repo.get_latest_for_trip(trip_id)
        if latest is not None:
            if recorded_at < latest.recorded_at:
                logger.debug(
                    "Skipping out-of-order history sample trip_id=%s recorded_at=%s < latest=%s",
                    trip_id,
                    recorded_at.isoformat(),
                    latest.recorded_at.isoformat(),
                )
                return False

            dist_m = _haversine_meters(
                latest.latitude, latest.longitude, latitude, longitude
            )
            if (
                recorded_at == latest.recorded_at
                and dist_m <= settings.TRACKING_DUPLICATE_DISTANCE_METERS
            ):
                return False

            elapsed_s = (recorded_at - latest.recorded_at).total_seconds()
            if (
                elapsed_s < settings.TRACKING_HISTORY_SAMPLE_SECONDS
                and dist_m < settings.TRACKING_HISTORY_SAMPLE_METERS
            ):
                return False

        await self.history_repo.insert_sample(
            trip_id=trip_id,
            driver_profile_id=driver_profile_id,
            latitude=latitude,
            longitude=longitude,
            accuracy_meters=accuracy_meters,
            speed_mps=speed_mps,
            heading_deg=heading_deg,
            recorded_at=recorded_at,
            created_at=eff_created_at,
        )
        return True

    async def get_trip_location_history(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> TripLocationHistoryPage:
        """
        Return paginated chronological route history for `trip_id`.
        Permitted only for owning passenger, assigned driver, or ADMIN.
        """
        trip = await self.trip_repo.get_by_id_hydrated(trip_id)
        if trip is None:
            raise TripNotFoundError("Trip not found.")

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
            raise UnauthorizedTripAccessError(
                "You are not authorized to access this trip's location history."
            )

        rows, total = await self.history_repo.list_for_trip(
            trip.id, limit=limit, offset=offset
        )
        return TripLocationHistoryPage(
            trip_id=trip.id,
            total=total,
            limit=limit,
            offset=offset,
            items=[TripLocationHistoryItem.model_validate(r) for r in rows],
        )

    async def purge_expired_history(
        self,
        *,
        retention_days: int | None = None,
        batch_size: int | None = None,
        now: datetime | None = None,
    ) -> int:
        """
        Delete expired `trip_location_history` records older than `retention_days`
        in bounded batches, committing each batch independently for lock safety.
        """
        days = (
            retention_days
            if retention_days is not None
            else settings.TRACKING_HISTORY_RETENTION_DAYS
        )
        b_size = (
            batch_size
            if batch_size is not None
            else settings.TRACKING_HISTORY_PURGE_BATCH_SIZE
        )
        if days < 1:
            raise ValueError("retention_days must be >= 1")
        if b_size < 1:
            raise ValueError("batch_size must be >= 1")

        ref_now = now or datetime.now(timezone.utc)
        cutoff = ref_now - timedelta(days=days)
        total_deleted = 0

        while True:
            deleted = await self.history_repo.purge_older_than_batch(
                cutoff, batch_size=b_size
            )
            await self.session.commit()
            total_deleted += deleted
            if deleted < b_size:
                break

        logger.info(
            "TripLocationHistory retention purge completed: cutoff=%s deleted=%d",
            cutoff.isoformat(),
            total_deleted,
        )
        return total_deleted
