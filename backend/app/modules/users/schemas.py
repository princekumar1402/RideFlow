"""
RideFlow — Users Domain Schemas (Milestone 4 & Milestone 5 Phase 1)
"""

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.modules.users.models import UserRole
from app.utils.validators import (
    validate_name as _validate_name,
    validate_optional_e164_phone as _validate_optional_e164,
    validate_optional_name as _validate_optional_name,
    validate_optional_notes as _validate_optional_notes,
)


class UserRead(BaseModel):
    """Public/authenticated representation of a User (never exposes hashed_password)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: EmailStr
    full_name: str | None = None
    role: UserRole
    is_active: bool
    email_verified_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class UserSelfUpdateRequest(BaseModel):
    """Self-service identity update payload for PATCH /api/v1/users/me."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = Field(
        default=None,
        description="User display/full name (2-100 characters, or null to clear)",
    )

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str | None) -> str | None:
        return _validate_optional_name(value, "full_name")


class PassengerProfileUpsert(BaseModel):
    """Complete Passenger profile payload for PUT upsert."""

    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(description="Passenger full name (2-100 characters)")
    phone_number: str | None = Field(
        default=None,
        description="Optional E.164 phone number (e.g. +14155552671)",
    )
    emergency_contact_name: str | None = Field(
        default=None,
        description="Optional emergency contact name (2-100 characters)",
    )
    emergency_contact_phone: str | None = Field(
        default=None,
        description="Optional emergency contact E.164 phone number",
    )
    default_pickup_notes: str | None = Field(
        default=None,
        description="Optional pickup instructions (up to 255 characters)",
    )

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str) -> str:
        return _validate_name(value, "full_name")

    @field_validator("phone_number")
    @classmethod
    def check_phone_number(cls, value: str | None) -> str | None:
        return _validate_optional_e164(value, "phone_number")

    @field_validator("emergency_contact_name")
    @classmethod
    def check_emergency_contact_name(cls, value: str | None) -> str | None:
        return _validate_optional_name(value, "emergency_contact_name")

    @field_validator("emergency_contact_phone")
    @classmethod
    def check_emergency_contact_phone(cls, value: str | None) -> str | None:
        return _validate_optional_e164(value, "emergency_contact_phone")

    @field_validator("default_pickup_notes")
    @classmethod
    def check_default_pickup_notes(cls, value: str | None) -> str | None:
        return _validate_optional_notes(value)


class PassengerProfileUpdate(BaseModel):
    """Partial Passenger profile update payload for PATCH."""

    model_config = ConfigDict(extra="forbid")

    full_name: str | None = None
    phone_number: str | None = None
    emergency_contact_name: str | None = None
    emergency_contact_phone: str | None = None
    default_pickup_notes: str | None = None

    @field_validator("full_name")
    @classmethod
    def check_full_name(cls, value: str | None) -> str:
        # Triggered only when full_name is explicitly supplied in the PATCH JSON
        if value is None:
            raise ValueError("full_name cannot be null.")
        return _validate_name(value, "full_name")

    @field_validator("phone_number")
    @classmethod
    def check_phone_number(cls, value: str | None) -> str | None:
        return _validate_optional_e164(value, "phone_number")

    @field_validator("emergency_contact_name")
    @classmethod
    def check_emergency_contact_name(cls, value: str | None) -> str | None:
        return _validate_optional_name(value, "emergency_contact_name")

    @field_validator("emergency_contact_phone")
    @classmethod
    def check_emergency_contact_phone(cls, value: str | None) -> str | None:
        return _validate_optional_e164(value, "emergency_contact_phone")

    @field_validator("default_pickup_notes")
    @classmethod
    def check_default_pickup_notes(cls, value: str | None) -> str | None:
        return _validate_optional_notes(value)


class PassengerProfileRead(BaseModel):
    """Safe Passenger profile response schema."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    full_name: str
    phone_number: str | None
    emergency_contact_name: str | None
    emergency_contact_phone: str | None
    default_pickup_notes: str | None
    created_at: datetime
    updated_at: datetime


class AccountDeactivateRequest(BaseModel):
    """Confirmation payload required to self-deactivate an account."""

    model_config = ConfigDict(extra="forbid")

    confirm: bool

    @field_validator("confirm")
    @classmethod
    def require_explicit_true(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("Account deactivation requires confirm=true.")
        return value


class AccountDeactivateResponse(BaseModel):
    """Safe response returned after account deactivation."""

    message: str = "Account deactivated successfully."
