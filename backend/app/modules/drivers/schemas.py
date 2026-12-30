"""
RideFlow — Drivers Domain Schemas (Milestone 5, Phase 2)
"""

from datetime import date, datetime, timezone
import math
import re
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    normalize_license_number,
)
from app.utils.validators import (
    validate_coordinate,
    validate_name,
    validate_optional_e164_phone,
    validate_optional_notes,
    validate_trimmed_text,
)

_LICENSE_NUM_RE = re.compile(r"^[A-Z0-9-]{4,50}$")
_COUNTRY_ISO2_RE = re.compile(r"^[A-Z]{2}$")


def _validate_license_number(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("license_number must be a string.")
    cleaned = normalize_license_number(value)
    if not _LICENSE_NUM_RE.match(cleaned):
        raise ValueError(
            "license_number must be 4-50 alphanumeric or hyphen characters."
        )
    return cleaned


def _validate_license_country(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("license_country must be a string.")
    cleaned = value.strip().upper()
    if not _COUNTRY_ISO2_RE.match(cleaned):
        raise ValueError(
            "license_country must be a 2-letter ISO 3166-1 alpha-2 code (e.g. US, IN)."
        )
    return cleaned


def _validate_optional_license_state(value: str | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("license_state must be a string.")
    cleaned = value.strip().upper()
    if not cleaned:
        return None
    if len(cleaned) < 2 or len(cleaned) > 64:
        raise ValueError("license_state must be between 2 and 64 characters.")
    return cleaned


def _validate_future_expiry(value: date) -> date:
    if value <= datetime.now(timezone.utc).date():
        raise ValueError("license_expiry_date must be in the future.")
    return value


class DriverProfileCreate(BaseModel):
    """
    Create an initial DriverProfile draft (all application fields optional).
    Server controls all lifecycle statuses.
    """

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = None
    phone_number: str | None = None
    license_number: str | None = None
    license_state: str | None = None
    license_country: str | None = None
    license_expiry_date: date | None = None
    city: str | None = None
    service_area: str | None = None

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str | None) -> str | None:
        return None if value is None else validate_name(value, "full_name")

    @field_validator("phone_number")
    @classmethod
    def check_phone_number(cls, value: str | None) -> str | None:
        return validate_optional_e164_phone(value, "phone_number")

    @field_validator("license_number")
    @classmethod
    def check_license_number(cls, value: str | None) -> str | None:
        return None if value is None else _validate_license_number(value)

    @field_validator("license_state")
    @classmethod
    def check_license_state(cls, value: str | None) -> str | None:
        return _validate_optional_license_state(value)

    @field_validator("license_country")
    @classmethod
    def check_license_country(cls, value: str | None) -> str | None:
        return None if value is None else _validate_license_country(value)

    @field_validator("license_expiry_date")
    @classmethod
    def check_license_expiry_date(cls, value: date | None) -> date | None:
        return None if value is None else _validate_future_expiry(value)

    @field_validator("city")
    @classmethod
    def check_city(cls, value: str | None) -> str | None:
        return (
            None
            if value is None
            else validate_trimmed_text(value, "city", min_len=2, max_len=80)
        )

    @field_validator("service_area")
    @classmethod
    def check_service_area(cls, value: str | None) -> str | None:
        return validate_optional_notes(value, "service_area", max_len=100)


class DriverProfileUpdate(BaseModel):
    """
    Partially update an existing DriverProfile.
    Mandatory onboarding fields cannot be explicitly set to null once provided.
    """

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = None
    phone_number: str | None = None
    license_number: str | None = None
    license_state: str | None = None
    license_country: str | None = None
    license_expiry_date: date | None = None
    city: str | None = None
    service_area: str | None = None

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("full_name cannot be null.")
        return validate_name(value, "full_name")

    @field_validator("phone_number")
    @classmethod
    def check_phone_number(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("phone_number cannot be null.")
        res = validate_optional_e164_phone(value, "phone_number")
        assert res is not None
        return res

    @field_validator("license_number")
    @classmethod
    def check_license_number(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("license_number cannot be null.")
        return _validate_license_number(value)

    @field_validator("license_state")
    @classmethod
    def check_license_state(cls, value: str | None) -> str | None:
        return _validate_optional_license_state(value)

    @field_validator("license_country")
    @classmethod
    def check_license_country(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("license_country cannot be null.")
        return _validate_license_country(value)

    @field_validator("license_expiry_date")
    @classmethod
    def check_license_expiry_date(cls, value: date | None) -> date:
        if value is None:
            raise ValueError("license_expiry_date cannot be null.")
        return _validate_future_expiry(value)

    @field_validator("city")
    @classmethod
    def check_city(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("city cannot be null.")
        return validate_trimmed_text(value, "city", min_len=2, max_len=80)

    @field_validator("service_area")
    @classmethod
    def check_service_area(cls, value: str | None) -> str | None:
        return validate_optional_notes(value, "service_area", max_len=100)


class DriverProfileRead(BaseModel):
    """Driver profile response returned strictly to the owning driver."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    full_name: str | None
    phone_number: str | None
    license_number: str | None
    license_state: str | None
    license_country: str | None
    license_expiry_date: date | None
    city: str | None
    service_area: str | None
    onboarding_status: DriverOnboardingStatus
    approval_status: DriverApprovalStatus
    availability_status: DriverAvailabilityStatus
    submitted_at: datetime | None
    rejection_reason: str | None
    suspension_reason: str | None = None
    reviewed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class DriverAvailabilityUpdate(BaseModel):
    """Driver-requested operational availability state (`online` or `offline` only)."""

    model_config = ConfigDict(extra="forbid")

    availability_status: DriverAvailabilityStatus = Field(
        description="Requested availability status: 'online' or 'offline'"
    )

    @field_validator("availability_status")
    @classmethod
    def disallow_on_trip(
        cls, value: DriverAvailabilityStatus
    ) -> DriverAvailabilityStatus:
        if value == DriverAvailabilityStatus.ON_TRIP:
            raise ValueError(
                "Drivers cannot directly set availability_status to 'on_trip'."
            )
        return value


class DriverAvailabilityRead(BaseModel):
    """Availability state and server-computed eligibility blockers."""

    availability_status: DriverAvailabilityStatus
    approval_status: DriverApprovalStatus
    onboarding_status: DriverOnboardingStatus
    can_go_online: bool
    blockers: list[str]


class DriverLocationUpdate(BaseModel):
    """Driver-supplied current WGS84 coordinates (`PUT /api/v1/drivers/me/location`)."""

    model_config = ConfigDict(extra="forbid")

    latitude: float
    longitude: float
    accuracy_meters: float | None = None
    speed_mps: float | None = None
    heading_deg: float | None = None
    recorded_at: datetime | None = None

    @field_validator("latitude", mode="before")
    @classmethod
    def check_latitude(cls, value: Any) -> float:
        return validate_coordinate(
            value, "latitude", min_val=-90.0, max_val=90.0
        )

    @field_validator("longitude", mode="before")
    @classmethod
    def check_longitude(cls, value: Any) -> float:
        return validate_coordinate(
            value, "longitude", min_val=-180.0, max_val=180.0
        )

    @field_validator("accuracy_meters", mode="before")
    @classmethod
    def check_accuracy(cls, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("accuracy_meters must be a finite number.")
        num = float(value)
        if not math.isfinite(num) or num <= 0.0:
            raise ValueError("accuracy_meters must be a positive finite number.")
        return num

    @field_validator("speed_mps", mode="before")
    @classmethod
    def check_speed(cls, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("speed_mps must be a finite number.")
        num = float(value)
        if not math.isfinite(num) or num < 0.0:
            raise ValueError("speed_mps must be a non-negative finite number.")
        return num

    @field_validator("heading_deg", mode="before")
    @classmethod
    def check_heading(cls, value: Any) -> float | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("heading_deg must be a finite number.")
        num = float(value)
        if not math.isfinite(num) or num < 0.0 or num >= 360.0:
            raise ValueError("heading_deg must be in [0, 360).")
        return num

    @field_validator("recorded_at")
    @classmethod
    def check_recorded_at(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("recorded_at must be timezone-aware.")
        return value.astimezone(timezone.utc)


class DriverLocationRead(BaseModel):
    """Safe DriverLocation response excluding raw PostGIS geography binary columns."""

    model_config = ConfigDict(from_attributes=True)

    driver_profile_id: uuid.UUID
    latitude: float
    longitude: float
    accuracy_meters: float | None = None
    speed_mps: float | None = None
    heading_deg: float | None = None
    recorded_at: datetime | None = None
    updated_at: datetime
    redis_synced: bool = False
    live_broadcast_sent: bool = False


class DriverDailyOnlineHoursItem(BaseModel):
    """Single IST calendar day online-hours bucket."""

    date: date
    online_seconds: int
    online_hours: float


class DriverOnlineHoursRead(BaseModel):
    """Driver online-hours analytics response (`Asia/Kolkata`)."""

    timezone: str
    date_from: date
    date_to: date
    total_online_seconds: int
    total_online_hours: float
    currently_online: bool
    active_session_started_at: datetime | None = None
    sessions_count: int
    daily_breakdown: list[DriverDailyOnlineHoursItem]
