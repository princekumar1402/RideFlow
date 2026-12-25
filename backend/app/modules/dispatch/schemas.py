"""
RideFlow — Dispatch Domain Schemas (Milestone 7, Phase 2 & Phase 3)

Defines schemas for spatial candidate driver discovery, provisional assignment,
and dispatch lifecycle management.
"""

from datetime import datetime
import math
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.modules.dispatch.models import DispatchStatus
from app.modules.rides.models import RideType
from app.modules.vehicles.models import VehicleType
from app.utils.validators import validate_coordinate, validate_optional_notes


class CandidateDriver(BaseModel):
    """
    Candidate driver discovered by the spatial matching engine.

    Represents an eligible, online driver with an active, verified primary vehicle
    within the search radius of a ride request's pickup location.
    """

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    driver_id: uuid.UUID
    driver_profile_id: uuid.UUID
    vehicle_id: uuid.UUID
    vehicle_make: str
    vehicle_model: str
    vehicle_color: str
    vehicle_type: VehicleType
    distance_meters: float
    location_updated_at: datetime


class CandidateMatchQuery(BaseModel):
    """
    Query parameters for finding eligible nearby candidate drivers.
    """

    model_config = ConfigDict(extra="forbid")

    pickup_latitude: float
    pickup_longitude: float
    ride_type: RideType = RideType.STANDARD
    passenger_count: int = 1
    search_radius_meters: float | None = None
    max_candidates: int | None = None

    @field_validator("pickup_latitude", mode="before")
    @classmethod
    def check_latitude(cls, value: Any) -> float:
        return validate_coordinate(
            value, "pickup_latitude", min_val=-90.0, max_val=90.0
        )

    @field_validator("pickup_longitude", mode="before")
    @classmethod
    def check_longitude(cls, value: Any) -> float:
        return validate_coordinate(
            value, "pickup_longitude", min_val=-180.0, max_val=180.0
        )

    @field_validator("passenger_count", mode="before")
    @classmethod
    def check_passenger_count(cls, value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("passenger_count must be an integer.")
        if value < 1 or value > 6:
            raise ValueError("passenger_count must be between 1 and 6.")
        return value

    @field_validator("search_radius_meters", mode="before")
    @classmethod
    def check_radius(cls, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("search_radius_meters must be a finite number.")
        num = float(value)
        if not math.isfinite(num) or num <= 0:
            raise ValueError("search_radius_meters must be a positive finite number.")
        return num

    @field_validator("max_candidates", mode="before")
    @classmethod
    def check_max_candidates(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("max_candidates must be an integer.")
        if value < 1 or value > 100:
            raise ValueError("max_candidates must be between 1 and 100.")
        return value


class DispatchCreateRequest(BaseModel):
    """
    Optional payload for initiating ride dispatch.
    Allows overriding search radius and candidate limit within system bounds.
    """

    model_config = ConfigDict(extra="forbid")

    search_radius_meters: float | None = None
    max_candidates: int | None = None

    @field_validator("search_radius_meters", mode="before")
    @classmethod
    def check_radius(cls, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("search_radius_meters must be a finite number.")
        num = float(value)
        if not math.isfinite(num) or num <= 0:
            raise ValueError("search_radius_meters must be a positive finite number.")
        return num

    @field_validator("max_candidates", mode="before")
    @classmethod
    def check_max_candidates(cls, value: Any) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("max_candidates must be an integer.")
        if value < 1 or value > 100:
            raise ValueError("max_candidates must be between 1 and 100.")
        return value


class DispatchCancelRequest(BaseModel):
    """
    Payload for cancelling an active provisional dispatch.
    """

    model_config = ConfigDict(extra="forbid")

    cancellation_reason: str | None = None

    @field_validator("cancellation_reason", mode="before")
    @classmethod
    def check_reason(cls, value: Any) -> str | None:
        return validate_optional_notes(value, "cancellation_reason", max_len=255)


class DispatchRead(BaseModel):
    """
    Public representation of a RideDispatch.
    Excludes sensitive driver coordinates or private account info.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ride_request_id: uuid.UUID
    driver_profile_id: uuid.UUID | None
    status: DispatchStatus
    candidate_distance: float | None
    assigned_at: datetime | None
    cancelled_at: datetime | None
    cancellation_reason: str | None
    notes: str | None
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
    passenger_name: str | None = None
    estimated_fare_paise: int | None = None
    estimated_distance_meters: float | None = None
    offer_expires_at: datetime | None = None
    attempt_count: int | None = None


class DriverOfferListResponse(BaseModel):
    """List of active unexpired dispatch offers for the authenticated driver."""

    items: list[DispatchRead]
    total: int


class DispatchDeclineRequest(BaseModel):
    """Optional payload when a driver declines an active dispatch offer."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = None

    @field_validator("reason", mode="before")
    @classmethod
    def check_reason(cls, value: Any) -> str | None:
        return validate_optional_notes(value, "reason", max_len=255)


class DispatchDeclineResponse(BaseModel):
    """Privacy-safe response returned to the declining driver."""

    dispatch_id: uuid.UUID
    ride_request_id: uuid.UUID
    outcome: Literal["declined"] = "declined"
    reassignment_status: Literal["reassigned", "no_drivers_found", "expired"]
