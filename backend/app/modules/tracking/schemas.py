"""
RideFlow — Real-Time Tracking & WebSocket Ticket Schemas (Milestone 9, Phase 2)
"""

from datetime import datetime
import enum
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, model_validator


class WsTicketPurpose(str, enum.Enum):
    """Supported WebSocket ticket purposes."""

    DRIVER_LOCATION = "driver_location"
    TRIP_TRACKING = "trip_tracking"
    TRIP_CHAT = "trip_chat"
    USER_NOTIFICATIONS = "user_notifications"


class WsTicketRequest(BaseModel):
    """Request payload for `POST /api/v1/ws/tickets`."""

    model_config = ConfigDict(extra="forbid")

    purpose: WsTicketPurpose
    trip_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def validate_purpose_trip_binding(self) -> "WsTicketRequest":
        if self.purpose in (
            WsTicketPurpose.TRIP_TRACKING,
            WsTicketPurpose.TRIP_CHAT,
        ) and self.trip_id is None:
            raise ValueError(
                f"trip_id is required when purpose is '{self.purpose.value}'."
            )
        if self.purpose == WsTicketPurpose.DRIVER_LOCATION and self.trip_id is not None:
            raise ValueError("trip_id must not be set when purpose is 'driver_location'.")
        if self.purpose == WsTicketPurpose.USER_NOTIFICATIONS and self.trip_id is not None:
            raise ValueError("trip_id must not be set when purpose is 'user_notifications'.")
        return self


class WsTicketResponse(BaseModel):
    """Response payload for `POST /api/v1/ws/tickets`."""

    ticket: str
    expires_in: int
    purpose: WsTicketPurpose
    trip_id: uuid.UUID | None = None


class WsTicketClaims(BaseModel):
    """Validated claims returned after consuming a single-use WebSocket ticket."""

    user_id: uuid.UUID
    role: str
    purpose: WsTicketPurpose
    trip_id: uuid.UUID | None = None
    driver_profile_id: uuid.UUID | None = None


class TripDriverLocationRead(BaseModel):
    """
    Live driver location snapshot for an active Trip (`ACCEPTED` / `IN_PROGRESS`),
    returned by `GET /api/v1/trips/{trip_id}/driver-location`.
    """

    trip_id: uuid.UUID
    driver_profile_id: uuid.UUID
    latitude: float | None = None
    longitude: float | None = None
    accuracy_meters: float | None = None
    speed_mps: float | None = None
    heading_deg: float | None = None
    recorded_at: datetime | None = None
    updated_at: datetime | None = None
    freshness_status: Literal["live", "stale", "unavailable"]
    source: Literal["redis", "postgres_fallback", "none"]
    realtime_available: bool
    eta_seconds: int | None = None
    remaining_distance_meters: float | None = None


class TripLocationHistoryItem(BaseModel):
    """Single sampled GPS waypoint in a Trip's route history."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    driver_profile_id: uuid.UUID | None = None
    latitude: float
    longitude: float
    accuracy_meters: float | None = None
    speed_mps: float | None = None
    heading_deg: float | None = None
    recorded_at: datetime
    created_at: datetime


class TripLocationHistoryPage(BaseModel):
    """Paginated chronological route history for a Trip."""

    trip_id: uuid.UUID
    total: int
    limit: int
    offset: int
    items: list[TripLocationHistoryItem]
