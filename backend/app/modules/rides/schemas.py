"""
RideFlow — Rides Domain Schemas (Milestone 6, Phase 2)
"""

from datetime import datetime
import math
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.modules.rides.models import RideRequestStatus, RideType
from app.utils.validators import validate_optional_notes, validate_trimmed_text


def _validate_coordinate(
    value: Any,
    field_name: str,
    *,
    min_val: float,
    max_val: float,
) -> float:
    """Validate that a coordinate is a finite number (not bool) within bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number.")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{field_name} must be finite (NaN/Infinity rejected).")
    if num < min_val or num > max_val:
        raise ValueError(f"{field_name} must be between {min_val} and {max_val}.")
    return num


def _validate_passenger_count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("passenger_count must be an integer.")
    if value < 1 or value > 6:
        raise ValueError("passenger_count must be between 1 and 6.")
    return value


class RideRequestCreate(BaseModel):
    """
    Create a new passenger ride booking request (`POST /api/v1/rides`).
    Server controls `id`, `passenger_id`, `status`, timestamps, and PostGIS points.
    """

    model_config = ConfigDict(extra="forbid")

    pickup_address: str
    pickup_latitude: float
    pickup_longitude: float
    dropoff_address: str
    dropoff_latitude: float
    dropoff_longitude: float
    ride_type: RideType = RideType.STANDARD
    passenger_count: int = 1
    fare_quote_id: uuid.UUID | None = None

    @field_validator("pickup_address")
    @classmethod
    def check_pickup_address(cls, value: str) -> str:
        return validate_trimmed_text(
            value, "pickup_address", min_len=3, max_len=255
        )

    @field_validator("dropoff_address")
    @classmethod
    def check_dropoff_address(cls, value: str) -> str:
        return validate_trimmed_text(
            value, "dropoff_address", min_len=3, max_len=255
        )

    @field_validator("pickup_latitude", mode="before")
    @classmethod
    def check_pickup_latitude(cls, value: Any) -> float:
        return _validate_coordinate(
            value, "pickup_latitude", min_val=-90.0, max_val=90.0
        )

    @field_validator("pickup_longitude", mode="before")
    @classmethod
    def check_pickup_longitude(cls, value: Any) -> float:
        return _validate_coordinate(
            value, "pickup_longitude", min_val=-180.0, max_val=180.0
        )

    @field_validator("dropoff_latitude", mode="before")
    @classmethod
    def check_dropoff_latitude(cls, value: Any) -> float:
        return _validate_coordinate(
            value, "dropoff_latitude", min_val=-90.0, max_val=90.0
        )

    @field_validator("dropoff_longitude", mode="before")
    @classmethod
    def check_dropoff_longitude(cls, value: Any) -> float:
        return _validate_coordinate(
            value, "dropoff_longitude", min_val=-180.0, max_val=180.0
        )

    @field_validator("passenger_count", mode="before")
    @classmethod
    def check_passenger_count(cls, value: Any) -> int:
        return _validate_passenger_count(value)

    @model_validator(mode="after")
    def validate_capacity_and_distinct_points(self) -> "RideRequestCreate":
        max_seats = 6 if self.ride_type == RideType.XL else 4
        if self.passenger_count > max_seats:
            raise ValueError(
                f"Ride type '{self.ride_type.value}' supports at most {max_seats} passengers."
            )
        if (
            self.pickup_latitude == self.dropoff_latitude
            and self.pickup_longitude == self.dropoff_longitude
        ):
            raise ValueError("Pickup and drop-off coordinates cannot be identical.")
        return self


class RideCancelRequest(BaseModel):
    """Optional cancellation payload (`POST /api/v1/rides/{ride_id}/cancel`)."""

    model_config = ConfigDict(extra="forbid")

    cancellation_reason: str | None = None

    @field_validator("cancellation_reason")
    @classmethod
    def check_cancellation_reason(cls, value: str | None) -> str | None:
        return validate_optional_notes(
            value, "cancellation_reason", max_len=255
        )


class RideRequestRead(BaseModel):
    """Safe RideRequest representation excluding raw PostGIS binary columns."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    passenger_id: uuid.UUID
    pickup_address: str
    pickup_latitude: float
    pickup_longitude: float
    dropoff_address: str
    dropoff_latitude: float
    dropoff_longitude: float
    ride_type: RideType
    passenger_count: int
    status: RideRequestStatus
    requested_at: datetime
    expires_at: datetime
    cancelled_at: datetime | None
    cancellation_reason: str | None
    expired_at: datetime | None
    created_at: datetime
    updated_at: datetime
    fare_quote_id: uuid.UUID | None = None


class RideActiveRead(RideRequestRead):
    """Active ride discovery response with linked dispatch and trip identifiers."""

    dispatch_id: uuid.UUID | None = None
    dispatch_status: str | None = None
    trip_id: uuid.UUID | None = None
    trip_status: str | None = None


class RideRequestListResponse(BaseModel):
    """Paginated list response for passenger ride requests."""

    items: list[RideRequestRead]
    total: int
    limit: int
    offset: int
