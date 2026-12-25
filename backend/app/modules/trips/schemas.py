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
