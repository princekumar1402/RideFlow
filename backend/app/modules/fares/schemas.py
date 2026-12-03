"""
RideFlow — Fare Domain Schemas (Milestone 10, Phase 1)
"""

from datetime import datetime
from decimal import Decimal
import uuid

from pydantic import BaseModel, ConfigDict, field_validator

from app.modules.rides.models import RideType
from app.utils.validators import validate_coordinate


class FareEstimateRequest(BaseModel):
    """
    Request payload for `POST /api/v1/fares/estimate`.
    Strictly forbids client-supplied monetary amounts (`extra="forbid"`).
    """

    model_config = ConfigDict(extra="forbid")

    pickup_latitude: float
    pickup_longitude: float
    dropoff_latitude: float
    dropoff_longitude: float
    ride_type: RideType = RideType.STANDARD

    @field_validator("pickup_latitude", "dropoff_latitude", mode="before")
    @classmethod
    def check_lat(cls, value: object) -> float:
        return validate_coordinate(value, "latitude", min_val=-90.0, max_val=90.0)

    @field_validator("pickup_longitude", "dropoff_longitude", mode="before")
    @classmethod
    def check_lon(cls, value: object) -> float:
        return validate_coordinate(value, "longitude", min_val=-180.0, max_val=180.0)


class FareQuoteRead(BaseModel):
    """Public representation of a persisted pre-booking `FareQuote`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    passenger_id: uuid.UUID
    ride_request_id: uuid.UUID | None
    ride_type: RideType
    currency: str
    distance_source: str
    estimated_distance_meters: float
    estimated_duration_seconds: int
    base_fare_paise: int
    distance_fare_paise: int
    time_fare_paise: int
    platform_fee_paise: int
    total_amount_paise: int
    surge_multiplier: Decimal
    expires_at: datetime
    created_at: datetime


class TripFareRead(BaseModel):
    """Public representation of an immutable finalized `TripFare`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    fare_quote_id: uuid.UUID | None
    ride_type: RideType
    currency: str
    distance_source: str
    waypoint_count: int
    actual_distance_meters: float
    actual_duration_seconds: int
    base_fare_paise: int
    distance_fare_paise: int
    time_fare_paise: int
    platform_fee_paise: int
    cancellation_fee_paise: int
    total_amount_paise: int
    surge_multiplier: Decimal
    pricing_snapshot: dict
    finalized_at: datetime
    created_at: datetime
