"""
RideFlow — Admin Domain Schemas (Milestone 5, Phase 4)
"""

from datetime import date, datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, computed_field, field_validator

from app.modules.admin.models import AdminAuditAction, AdminAuditTargetType
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
)
from app.modules.vehicles.models import VehicleType, VehicleVerificationStatus
from app.utils.validators import validate_optional_notes, validate_trimmed_text


class AdminReasonRequest(BaseModel):
    """Mandatory reason payload for rejection, suspension, and reinstatement."""

    model_config = ConfigDict(extra="forbid")

    reason: str

    @field_validator("reason")
    @classmethod
    def check_reason(cls, value: str) -> str:
        return validate_trimmed_text(value, "reason", min_len=5, max_len=500)


class AdminOptionalReasonRequest(BaseModel):
    """Optional note payload for approval or verification decisions."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = None

    @field_validator("reason")
    @classmethod
    def check_reason(cls, value: str | None) -> str | None:
        return validate_optional_notes(value, "reason", max_len=500)


# ---------------------------------------------------------------------------
# Driver Administration Schemas
# ---------------------------------------------------------------------------
class AdminDriverVehicleSummary(BaseModel):
    """Vehicle summary embedded in Admin driver detail responses."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    make: str
    model: str
    year: int
    color: str
    vehicle_type: VehicleType
    registration_number: str
    is_primary: bool
    is_active: bool
    verification_status: VehicleVerificationStatus
    reviewed_at: datetime | None

    @computed_field
    @property
    def is_eligible_for_dispatch(self) -> bool:
        return (
            self.is_active
            and self.is_primary
            and self.verification_status == VehicleVerificationStatus.VERIFIED
        )


class AdminDriverSummary(BaseModel):
    """Admin-facing summary of a driver profile and user account state."""

    id: uuid.UUID
    user_id: uuid.UUID
    email: str
    user_is_active: bool
    full_name: str | None
    phone_number: str | None
    city: str | None
    service_area: str | None
    license_country: str | None
    license_expiry_date: date | None
    onboarding_status: DriverOnboardingStatus
    approval_status: DriverApprovalStatus
    availability_status: DriverAvailabilityStatus
    submitted_at: datetime | None
    reviewed_at: datetime | None
    reviewed_by_admin_id: uuid.UUID | None
    rejection_reason: str | None
    suspension_reason: str | None
    created_at: datetime
    updated_at: datetime


class AdminDriverDetail(AdminDriverSummary):
    """Full Admin driver review view including license metadata and vehicles."""

    license_number: str | None
    license_state: str | None
    vehicles: list[AdminDriverVehicleSummary]


class AdminDriverListResponse(BaseModel):
    """Paginated Admin driver review queue response."""

    items: list[AdminDriverSummary]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Vehicle Administration Schemas
# ---------------------------------------------------------------------------
class AdminVehicleDriverSummary(BaseModel):
    """Owning driver summary embedded in Admin vehicle detail responses."""

    driver_profile_id: uuid.UUID
    user_id: uuid.UUID
    email: str
    user_is_active: bool
    full_name: str | None
    city: str | None
    onboarding_status: DriverOnboardingStatus
    approval_status: DriverApprovalStatus
    availability_status: DriverAvailabilityStatus


class AdminVehicleSummary(BaseModel):
    """Admin-facing vehicle summary with owning driver context."""

    id: uuid.UUID
    driver_profile_id: uuid.UUID
    driver_user_id: uuid.UUID
    driver_full_name: str | None
    driver_approval_status: DriverApprovalStatus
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
    suspension_reason: str | None
    reviewed_at: datetime | None
    reviewed_by_admin_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    @computed_field
    @property
    def is_eligible_for_dispatch(self) -> bool:
        return (
            self.is_active
            and self.is_primary
            and self.verification_status == VehicleVerificationStatus.VERIFIED
        )


class AdminVehicleDetail(AdminVehicleSummary):
    """Full Admin vehicle review view including nested driver summary."""

    driver: AdminVehicleDriverSummary


class AdminVehicleListResponse(BaseModel):
    """Paginated Admin vehicle review queue response."""

    items: list[AdminVehicleSummary]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Audit Log Schemas
# ---------------------------------------------------------------------------
class AdminAuditLogRead(BaseModel):
    """Immutable administrative audit log entry."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    admin_user_id: uuid.UUID | None
    target_type: AdminAuditTargetType
    target_user_id: uuid.UUID | None
    target_driver_profile_id: uuid.UUID | None
    target_vehicle_id: uuid.UUID | None
    action: AdminAuditAction
    previous_status: str
    new_status: str
    reason: str | None
    audit_metadata: dict[str, Any] | None
    created_at: datetime


class AdminAuditLogListResponse(BaseModel):
    """Paginated audit log query response."""

    items: list[AdminAuditLogRead]
    total: int
    limit: int
    offset: int
