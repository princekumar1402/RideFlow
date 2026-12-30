"""
RideFlow — Trips Domain Schemas (Milestone 8, Phase 1)
"""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, field_validator

from app.modules.rides.models import RideType
from app.modules.trips.models import TripStatus
from app.modules.vehicles.models import VehicleType
from app.utils.validators import validate_optional_notes


class TripCancelRequest(BaseModel):
    """Optional cancellation payload (`POST /api/v1/trips/{trip_id}/cancel`)."""

    model_config = ConfigDict(extra="forbid")

    cancellation_reason: str | None = None

    @field_validator("cancellation_reason", mode="before")
    @classmethod
    def check_reason(cls, value: Any) -> str | None:
        return validate_optional_notes(value, "cancellation_reason", max_len=255)


class TripRead(BaseModel):
    """Public representation of a Trip entity."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ride_request_id: uuid.UUID
    dispatch_id: uuid.UUID
    passenger_id: uuid.UUID
    driver_profile_id: uuid.UUID
    status: TripStatus
    accepted_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    created_at: datetime
    updated_at: datetime
    pickup_address: str | None = None
    pickup_latitude: float | None = None
    pickup_longitude: float | None = None
    dropoff_address: str | None = None
    dropoff_latitude: float | None = None
    dropoff_longitude: float | None = None
    ride_type: RideType | None = None
    passenger_count: int | None = None
    driver_name: str | None = None
    vehicle_make: str | None = None
    vehicle_model: str | None = None
    vehicle_color: str | None = None
    vehicle_license_plate: str | None = None
    vehicle_type: VehicleType | None = None
    passenger_name: str | None = None
    estimated_fare_paise: int | None = None
    final_fare_paise: int | None = None


class TripListResponse(BaseModel):
    """Paginated list response for trips."""

    items: list[TripRead]
    total: int
    limit: int
    offset: int


class TripMessageCreate(BaseModel):
    """Plain-text in-trip chat message creation payload (`POST /api/v1/trips/{trip_id}/messages`)."""

    model_config = ConfigDict(extra="forbid")

    body: str
    client_message_id: uuid.UUID | None = None

    @field_validator("body")
    @classmethod
    def validate_body(cls, value: str) -> str:
        from app.core.config import settings

        if not isinstance(value, str):
            raise ValueError("body must be a string.")
        if "\x00" in value:
            raise ValueError("body cannot contain null bytes.")
        if not value.strip():
            raise ValueError("body must contain at least 1 non-whitespace character.")
        if len(value) > settings.TRIP_CHAT_MAX_MESSAGE_LENGTH:
            raise ValueError(
                f"body cannot exceed {settings.TRIP_CHAT_MAX_MESSAGE_LENGTH} characters."
            )
        return value


class TripMessageRead(BaseModel):
    """Public representation of a persisted in-trip chat message."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    sender_user_id: uuid.UUID
    sender_role: str
    sender_display_name: str | None = None
    body: str
    client_message_id: uuid.UUID | None = None
    seq: int
    created_at: datetime


class TripMessageListResponse(BaseModel):
    """Cursor-paginated ascending list of in-trip chat messages."""

    trip_id: uuid.UUID
    items: list[TripMessageRead]
    limit: int
    after_seq: int | None = None
    latest_seq: int
    has_more: bool
