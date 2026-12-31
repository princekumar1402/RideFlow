"""
RideFlow — Passenger Saved Places Pydantic Schemas (Milestone 20, API-009)
"""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from app.modules.saved_places.models import SavedPlaceType
from app.utils.validators import validate_coordinate, validate_trimmed_text

MAX_SAVED_PLACES_PER_USER = 20


def _validate_optional_landmark(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("landmark must be a string.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > 120:
        raise ValueError("landmark must not exceed 120 characters.")
    return cleaned


class SavedPlaceCreate(BaseModel):
    """Create a passenger saved place (`POST /api/v1/users/me/saved-places`)."""

    model_config = ConfigDict(extra="forbid")

    place_type: SavedPlaceType = SavedPlaceType.CUSTOM
    label: str
    address: str
    landmark: str | None = None
    latitude: float
    longitude: float

    @field_validator("label")
    @classmethod
    def check_label(cls, value: str) -> str:
        return validate_trimmed_text(value, "label", min_len=1, max_len=60)

    @field_validator("address")
    @classmethod
    def check_address(cls, value: str) -> str:
        return validate_trimmed_text(value, "address", min_len=3, max_len=255)

    @field_validator("landmark")
    @classmethod
    def check_landmark(cls, value: str | None) -> str | None:
        return _validate_optional_landmark(value)

    @field_validator("latitude", mode="before")
    @classmethod
    def check_latitude(cls, value: Any) -> float:
        return validate_coordinate(value, "latitude", min_val=-90.0, max_val=90.0)

    @field_validator("longitude", mode="before")
    @classmethod
    def check_longitude(cls, value: Any) -> float:
        return validate_coordinate(value, "longitude", min_val=-180.0, max_val=180.0)


class SavedPlaceUpdate(BaseModel):
    """Partially update a passenger saved place (`PATCH /api/v1/users/me/saved-places/{id}`)."""

    model_config = ConfigDict(extra="forbid")

    place_type: SavedPlaceType | None = None
    label: str | None = None
    address: str | None = None
    landmark: str | None = None
    latitude: float | None = None
    longitude: float | None = None

    @field_validator("place_type", mode="before")
    @classmethod
    def check_place_type(cls, value: Any) -> Any:
        if value is None:
            raise ValueError("place_type cannot be null.")
        return value

    @field_validator("label")
    @classmethod
    def check_label(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("label cannot be null.")
        return validate_trimmed_text(value, "label", min_len=1, max_len=60)

    @field_validator("address")
    @classmethod
    def check_address(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("address cannot be null.")
        return validate_trimmed_text(value, "address", min_len=3, max_len=255)

    @field_validator("landmark")
    @classmethod
    def check_landmark(cls, value: str | None) -> str | None:
        return _validate_optional_landmark(value)

    @field_validator("latitude", mode="before")
    @classmethod
    def check_latitude(cls, value: Any) -> float | None:
        if value is None:
            raise ValueError("latitude cannot be null.")
        return validate_coordinate(value, "latitude", min_val=-90.0, max_val=90.0)

    @field_validator("longitude", mode="before")
    @classmethod
    def check_longitude(cls, value: Any) -> float | None:
        if value is None:
            raise ValueError("longitude cannot be null.")
        return validate_coordinate(value, "longitude", min_val=-180.0, max_val=180.0)

    @model_validator(mode="after")
    def ensure_non_empty_update(self) -> "SavedPlaceUpdate":
        if not self.model_fields_set:
            raise ValueError("At least one field must be provided for update.")
        return self


class SavedPlaceRead(BaseModel):
    """Serialized passenger saved place response."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    place_type: SavedPlaceType
    label: str
    address: str
    landmark: str | None
    latitude: float
    longitude: float
    created_at: datetime
    updated_at: datetime


class SavedPlacePage(BaseModel):
    """Paginated list of passenger saved places."""

    items: list[SavedPlaceRead]
    total: int
    limit: int
    offset: int
