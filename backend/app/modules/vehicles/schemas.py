"""
RideFlow — Vehicles Domain Schemas (Milestone 5, Phase 3)
"""

from datetime import datetime, timezone
import re
import uuid

from pydantic import BaseModel, ConfigDict, computed_field, field_validator

from app.modules.vehicles.models import (
    VehicleType,
    VehicleVerificationStatus,
    normalize_registration_number,
    normalize_vin,
)
from app.utils.validators import validate_trimmed_text

# Country-agnostic plate format: 3-20 alphanumeric/hyphen chars with at least 1 alnum.
_REGISTRATION_RE = re.compile(r"^(?=.*[A-Z0-9])[A-Z0-9-]{3,20}$")
# Strict ISO 3779 VIN: exactly 17 uppercase alphanumeric characters excluding I, O, Q.
_VIN_ISO3779_RE = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
_MIN_VEHICLE_YEAR = 1995


def _validate_year(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("year must be an integer.")
    max_year = datetime.now(timezone.utc).year + 1
    if value < _MIN_VEHICLE_YEAR or value > max_year:
        raise ValueError(f"year must be between {_MIN_VEHICLE_YEAR} and {max_year}.")
    return value


def _validate_seating_capacity(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("seating_capacity must be an integer.")
    if value < 1 or value > 8:
        raise ValueError("seating_capacity must be between 1 and 8.")
    return value


def _validate_registration_number(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("registration_number must be a string.")
    cleaned = normalize_registration_number(value)
    if not _REGISTRATION_RE.match(cleaned):
        raise ValueError(
            "registration_number must be 3-20 uppercase alphanumeric or hyphen characters."
        )
    return cleaned


def _validate_optional_vin(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("vin must be a string.")
    cleaned = normalize_vin(value)
    if not cleaned:
        return None
    if not _VIN_ISO3779_RE.match(cleaned):
        raise ValueError(
            "vin must be exactly 17 uppercase ISO 3779 alphanumeric characters (excluding I, O, and Q)."
        )
    return cleaned


class VehicleCreate(BaseModel):
    """
    Register a new driver vehicle.
    Server controls `id`, `driver_profile_id`, `is_primary`, `is_active`,
    `verification_status`, and `rejection_reason`.
    """

    model_config = ConfigDict(extra="forbid")

    make: str
    model: str
    year: int
    color: str
    vehicle_type: VehicleType
    registration_number: str
    seating_capacity: int
    vin: str | None = None

    @field_validator("make")
    @classmethod
    def check_make(cls, value: str) -> str:
        return validate_trimmed_text(value, "make", min_len=2, max_len=50)

    @field_validator("model")
    @classmethod
    def check_model(cls, value: str) -> str:
        return validate_trimmed_text(value, "model", min_len=2, max_len=50)

    @field_validator("color")
    @classmethod
    def check_color(cls, value: str) -> str:
        return validate_trimmed_text(value, "color", min_len=2, max_len=30)

    @field_validator("year")
    @classmethod
    def check_year(cls, value: int) -> int:
        return _validate_year(value)

    @field_validator("seating_capacity")
    @classmethod
    def check_seating_capacity(cls, value: int) -> int:
        return _validate_seating_capacity(value)

    @field_validator("registration_number")
    @classmethod
    def check_registration_number(cls, value: str) -> str:
        return _validate_registration_number(value)

    @field_validator("vin")
    @classmethod
    def check_vin(cls, value: str | None) -> str | None:
        return _validate_optional_vin(value)


class VehicleUpdate(BaseModel):
    """
    Partially update an existing driver vehicle.
    Mandatory fields cannot be explicitly set to null; `vin: null` clears VIN.
    """

    model_config = ConfigDict(extra="forbid")

    make: str | None = None
    model: str | None = None
    year: int | None = None
    color: str | None = None
    vehicle_type: VehicleType | None = None
    registration_number: str | None = None
    seating_capacity: int | None = None
    vin: str | None = None

    @field_validator("make")
    @classmethod
    def check_make(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("make cannot be null.")
        return validate_trimmed_text(value, "make", min_len=2, max_len=50)

    @field_validator("model")
    @classmethod
    def check_model(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("model cannot be null.")
        return validate_trimmed_text(value, "model", min_len=2, max_len=50)

    @field_validator("color")
    @classmethod
    def check_color(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("color cannot be null.")
        return validate_trimmed_text(value, "color", min_len=2, max_len=30)

    @field_validator("year")
    @classmethod
    def check_year(cls, value: int | None) -> int:
        if value is None:
            raise ValueError("year cannot be null.")
        return _validate_year(value)

    @field_validator("vehicle_type")
    @classmethod
    def check_vehicle_type(cls, value: VehicleType | None) -> VehicleType:
        if value is None:
            raise ValueError("vehicle_type cannot be null.")
        return value

    @field_validator("seating_capacity")
    @classmethod
    def check_seating_capacity(cls, value: int | None) -> int:
        if value is None:
            raise ValueError("seating_capacity cannot be null.")
        return _validate_seating_capacity(value)

    @field_validator("registration_number")
    @classmethod
    def check_registration_number(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("registration_number cannot be null.")
        return _validate_registration_number(value)

    @field_validator("vin")
    @classmethod
    def check_vin(cls, value: str | None) -> str | None:
        return _validate_optional_vin(value)


class VehicleRead(BaseModel):
    """Vehicle response returned strictly to the owning driver."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    driver_profile_id: uuid.UUID
    make: str
    model: str
    year: int
    color: str
    vehicle_type: VehicleType
    registration_number: str
    vin: str | None
    seating_capacity: int
    is_primary: bool
    is_active: bool
    verification_status: VehicleVerificationStatus
    rejection_reason: str | None
    suspension_reason: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def is_eligible_for_dispatch(self) -> bool:
        """True only when this vehicle is active, primary, and verified."""
        return (
            self.is_active
            and self.is_primary
            and self.verification_status == VehicleVerificationStatus.VERIFIED
        )


class VehicleListResponse(BaseModel):
    """List response containing driver vehicles and active primary summary."""

    items: list[VehicleRead]
    total: int
    primary_vehicle_id: uuid.UUID | None
