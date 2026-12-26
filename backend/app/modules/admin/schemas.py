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
from app.modules.dispatch.models import DispatchStatus
from app.modules.documents.schemas import KycDocumentRead
from app.modules.rides.models import RideRequestStatus, RideType
from app.modules.trips.models import TripStatus
from app.modules.vehicles.models import VehicleType, VehicleVerificationStatus
from app.schemas.pagination import PaginatedResponse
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


class AdminPassengerSummary(BaseModel):
    """Safe Admin passenger directory row (never exposes credentials or pickup/emergency PII)."""

    user_id: uuid.UUID
    email: str
    user_full_name: str | None
    is_active: bool
    email_verified_at: datetime | None
    has_profile: bool
    passenger_profile_id: uuid.UUID | None
    profile_full_name: str | None
    phone_number: str | None
    ride_count: int
    created_at: datetime
    updated_at: datetime


class AdminPassengerDetail(AdminPassengerSummary):
    """Admin passenger governance detail view (excludes emergency contacts & pickup notes)."""

    completed_trips_count: int
    active_ride_id: uuid.UUID | None


class AdminPassengerListResponse(BaseModel):
    """Standard paginated passenger directory response."""

    items: list[AdminPassengerSummary]
    total: int
    limit: int
    offset: int


class AdminRideSummary(BaseModel):
    """Privacy-safe Admin global ride request list row."""

    id: uuid.UUID
    passenger_id: uuid.UUID
    passenger_display_name: str | None
    pickup_address: str
    dropoff_address: str
    ride_type: RideType
    passenger_count: int
    status: RideRequestStatus
    requested_at: datetime
    expires_at: datetime
    created_at: datetime
    trip_id: uuid.UUID | None
    dispatch_id: uuid.UUID | None


AdminRideListResponse = PaginatedResponse[AdminRideSummary]


class AdminTripSummary(BaseModel):
    """Privacy-safe Admin global trip list row."""

    id: uuid.UUID
    ride_request_id: uuid.UUID
    dispatch_id: uuid.UUID
    passenger_id: uuid.UUID
    driver_profile_id: uuid.UUID
    passenger_display_name: str | None
    driver_display_name: str | None
    pickup_address: str | None
    dropoff_address: str | None
    status: TripStatus
    total_amount_paise: int | None
    accepted_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


AdminTripListResponse = PaginatedResponse[AdminTripSummary]


class AdminDispatchSummary(BaseModel):
    """Privacy-safe Admin global dispatch queue row."""

    id: uuid.UUID
    ride_request_id: uuid.UUID
    driver_profile_id: uuid.UUID | None
    driver_display_name: str | None
    status: DispatchStatus
    candidate_distance: float | None
    attempt_count: int
    latest_attempt_number: int | None
    assigned_at: datetime | None
    offer_expires_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


AdminDispatchListResponse = PaginatedResponse[AdminDispatchSummary]


class AdminAnalyticsPassengersSummary(BaseModel):
    total_passengers: int
    active_passengers: int
    suspended_passengers: int


class AdminAnalyticsDriversSummary(BaseModel):
    total_drivers: int
    pending_drivers: int
    approved_drivers: int
    rejected_drivers: int
    suspended_drivers: int
    online_drivers: int
    on_trip_drivers: int
    offline_drivers: int


class AdminAnalyticsVehiclesSummary(BaseModel):
    total_vehicles: int
    pending_vehicles: int
    verified_vehicles: int
    rejected_vehicles: int
    suspended_vehicles: int
    active_vehicles: int


class AdminAnalyticsRidesSummary(BaseModel):
    total_rides: int
    requested_rides: int
    completed_rides: int
    cancelled_rides: int
    expired_rides: int
    window_rides: int


class AdminAnalyticsTripsSummary(BaseModel):
    total_trips: int
    created_trips: int
    accepted_trips: int
    in_progress_trips: int
    completed_trips: int
    cancelled_trips: int
    window_trips: int
    window_completed_trips: int


class AdminAnalyticsDispatchesSummary(BaseModel):
    total_dispatches: int
    searching_dispatches: int
    matched_dispatches: int
    completed_dispatches: int
    no_drivers_found_dispatches: int
    cancelled_dispatches: int
    expired_dispatches: int


class AdminAnalyticsPaymentsSummary(BaseModel):
    total_payments: int
    captured_payments: int
    failed_payments: int
    total_captured_paise: int
    window_captured_paise: int


class AdminAnalyticsRefundsSummary(BaseModel):
    total_refunds: int
    succeeded_refunds: int
    pending_refunds: int
    failed_refunds: int
    total_refunded_paise: int


class AdminAnalyticsPayoutsSummary(BaseModel):
    total_payouts: int
    pending_payouts: int
    paid_payouts: int
    failed_payouts: int
    pending_payout_paise: int
    paid_payout_paise: int


class AdminAnalyticsReconciliationSummary(BaseModel):
    open_discrepancies: int


class AdminAnalyticsSummaryResponse(BaseModel):
    """Authoritative platform-wide operational and financial analytics summary."""

    lookback_hours: int
    generated_at: datetime
    passengers: AdminAnalyticsPassengersSummary
    drivers: AdminAnalyticsDriversSummary
    vehicles: AdminAnalyticsVehiclesSummary
    rides: AdminAnalyticsRidesSummary
    trips: AdminAnalyticsTripsSummary
    dispatches: AdminAnalyticsDispatchesSummary
    payments: AdminAnalyticsPaymentsSummary
    refunds: AdminAnalyticsRefundsSummary
    payouts: AdminAnalyticsPayoutsSummary
    reconciliation: AdminAnalyticsReconciliationSummary


# ---------------------------------------------------------------------------
# KYC Document Administration Schemas (Milestone 16.3)
# ---------------------------------------------------------------------------
class AdminKycDocumentListResponse(PaginatedResponse[KycDocumentRead]):
    """Paginated Admin KYC document review queue."""


class AdminKycDocumentDetail(KycDocumentRead):
    """Detailed Admin KYC document metadata with complete version history."""

    history: list[KycDocumentRead]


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


class AdminPassengerSummary(BaseModel):
    """Safe Admin passenger directory row (never exposes credentials or pickup/emergency PII)."""

    user_id: uuid.UUID
    email: str
    user_full_name: str | None
    is_active: bool
    email_verified_at: datetime | None
    has_profile: bool
    passenger_profile_id: uuid.UUID | None
    profile_full_name: str | None
    phone_number: str | None
    ride_count: int
    created_at: datetime
    updated_at: datetime


class AdminPassengerDetail(AdminPassengerSummary):
    """Admin passenger governance detail view (excludes emergency contacts & pickup notes)."""

    completed_trips_count: int
    active_ride_id: uuid.UUID | None


class AdminPassengerListResponse(BaseModel):
    """Standard paginated passenger directory response."""

    items: list[AdminPassengerSummary]
    total: int
    limit: int
    offset: int


class AdminRideSummary(BaseModel):
    """Privacy-safe Admin global ride request list row."""

    id: uuid.UUID
    passenger_id: uuid.UUID
    passenger_display_name: str | None
    pickup_address: str
    dropoff_address: str
    ride_type: RideType
    passenger_count: int
    status: RideRequestStatus
    requested_at: datetime
    expires_at: datetime
    created_at: datetime
    trip_id: uuid.UUID | None
    dispatch_id: uuid.UUID | None


AdminRideListResponse = PaginatedResponse[AdminRideSummary]


class AdminTripSummary(BaseModel):
    """Privacy-safe Admin global trip list row."""

    id: uuid.UUID
    ride_request_id: uuid.UUID
    dispatch_id: uuid.UUID
    passenger_id: uuid.UUID
    driver_profile_id: uuid.UUID
    passenger_display_name: str | None
    driver_display_name: str | None
    pickup_address: str | None
    dropoff_address: str | None
    status: TripStatus
    total_amount_paise: int | None
    accepted_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


AdminTripListResponse = PaginatedResponse[AdminTripSummary]


class AdminDispatchSummary(BaseModel):
    """Privacy-safe Admin global dispatch queue row."""

    id: uuid.UUID
    ride_request_id: uuid.UUID
    driver_profile_id: uuid.UUID | None
    driver_display_name: str | None
    status: DispatchStatus
    candidate_distance: float | None
    attempt_count: int
    latest_attempt_number: int | None
    assigned_at: datetime | None
    offer_expires_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


AdminDispatchListResponse = PaginatedResponse[AdminDispatchSummary]


class AdminAnalyticsPassengersSummary(BaseModel):
    total_passengers: int
    active_passengers: int
    suspended_passengers: int


class AdminAnalyticsDriversSummary(BaseModel):
    total_drivers: int
    pending_drivers: int
    approved_drivers: int
    rejected_drivers: int
    suspended_drivers: int
    online_drivers: int
    on_trip_drivers: int
    offline_drivers: int


class AdminAnalyticsVehiclesSummary(BaseModel):
    total_vehicles: int
    pending_vehicles: int
    verified_vehicles: int
    rejected_vehicles: int
    suspended_vehicles: int
    active_vehicles: int


class AdminAnalyticsRidesSummary(BaseModel):
    total_rides: int
    requested_rides: int
    completed_rides: int
    cancelled_rides: int
    expired_rides: int
    window_rides: int


class AdminAnalyticsTripsSummary(BaseModel):
    total_trips: int
    created_trips: int
    accepted_trips: int
    in_progress_trips: int
    completed_trips: int
    cancelled_trips: int
    window_trips: int
    window_completed_trips: int


class AdminAnalyticsDispatchesSummary(BaseModel):
    total_dispatches: int
    searching_dispatches: int
    matched_dispatches: int
    completed_dispatches: int
    no_drivers_found_dispatches: int
    cancelled_dispatches: int
    expired_dispatches: int


class AdminAnalyticsPaymentsSummary(BaseModel):
    total_payments: int
    captured_payments: int
    failed_payments: int
    total_captured_paise: int
    window_captured_paise: int


class AdminAnalyticsRefundsSummary(BaseModel):
    total_refunds: int
    succeeded_refunds: int
    pending_refunds: int
    failed_refunds: int
    total_refunded_paise: int


class AdminAnalyticsPayoutsSummary(BaseModel):
    total_payouts: int
    pending_payouts: int
    paid_payouts: int
    failed_payouts: int
    pending_payout_paise: int
    paid_payout_paise: int


class AdminAnalyticsReconciliationSummary(BaseModel):
    open_discrepancies: int


class AdminAnalyticsSummaryResponse(BaseModel):
    """Authoritative platform-wide operational and financial analytics summary."""

    lookback_hours: int
    generated_at: datetime
    passengers: AdminAnalyticsPassengersSummary
    drivers: AdminAnalyticsDriversSummary
    vehicles: AdminAnalyticsVehiclesSummary
    rides: AdminAnalyticsRidesSummary
    trips: AdminAnalyticsTripsSummary
    dispatches: AdminAnalyticsDispatchesSummary
    payments: AdminAnalyticsPaymentsSummary
    refunds: AdminAnalyticsRefundsSummary
    payouts: AdminAnalyticsPayoutsSummary
    reconciliation: AdminAnalyticsReconciliationSummary


# ---------------------------------------------------------------------------
# KYC Document Administration Schemas (Milestone 16.3)
# ---------------------------------------------------------------------------
class AdminKycDocumentListResponse(PaginatedResponse[KycDocumentRead]):
    """Paginated Admin KYC document review queue."""


class AdminKycDocumentDetail(KycDocumentRead):
    """Detailed Admin KYC document metadata with complete version history."""

    history: list[KycDocumentRead]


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


class AdminPassengerSummary(BaseModel):
    """Safe Admin passenger directory row (never exposes credentials or pickup/emergency PII)."""

    user_id: uuid.UUID
    email: str
    user_full_name: str | None
    is_active: bool
    email_verified_at: datetime | None
    has_profile: bool
    passenger_profile_id: uuid.UUID | None
    profile_full_name: str | None
    phone_number: str | None
    ride_count: int
    created_at: datetime
    updated_at: datetime


class AdminPassengerDetail(AdminPassengerSummary):
    """Admin passenger governance detail view (excludes emergency contacts & pickup notes)."""

    completed_trips_count: int
    active_ride_id: uuid.UUID | None


class AdminPassengerListResponse(BaseModel):
    """Standard paginated passenger directory response."""

    items: list[AdminPassengerSummary]
    total: int
    limit: int
    offset: int


class AdminRideSummary(BaseModel):
    """Privacy-safe Admin global ride request list row."""

    id: uuid.UUID
    passenger_id: uuid.UUID
    passenger_display_name: str | None
    pickup_address: str
    dropoff_address: str
    ride_type: RideType
    passenger_count: int
    status: RideRequestStatus
    requested_at: datetime
    expires_at: datetime
    created_at: datetime
    trip_id: uuid.UUID | None
    dispatch_id: uuid.UUID | None


AdminRideListResponse = PaginatedResponse[AdminRideSummary]


class AdminTripSummary(BaseModel):
    """Privacy-safe Admin global trip list row."""

    id: uuid.UUID
    ride_request_id: uuid.UUID
    dispatch_id: uuid.UUID
    passenger_id: uuid.UUID
    driver_profile_id: uuid.UUID
    passenger_display_name: str | None
    driver_display_name: str | None
    pickup_address: str | None
    dropoff_address: str | None
    status: TripStatus
    total_amount_paise: int | None
    accepted_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


AdminTripListResponse = PaginatedResponse[AdminTripSummary]


class AdminDispatchSummary(BaseModel):
    """Privacy-safe Admin global dispatch queue row."""

    id: uuid.UUID
    ride_request_id: uuid.UUID
    driver_profile_id: uuid.UUID | None
    driver_display_name: str | None
    status: DispatchStatus
    candidate_distance: float | None
    attempt_count: int
    latest_attempt_number: int | None
    assigned_at: datetime | None
    offer_expires_at: datetime | None
    cancelled_at: datetime | None
    created_at: datetime


AdminDispatchListResponse = PaginatedResponse[AdminDispatchSummary]


class AdminAnalyticsPassengersSummary(BaseModel):
    total_passengers: int
    active_passengers: int
    suspended_passengers: int


class AdminAnalyticsDriversSummary(BaseModel):
    total_drivers: int
    pending_drivers: int
    approved_drivers: int
    rejected_drivers: int
    suspended_drivers: int
    online_drivers: int
    on_trip_drivers: int
    offline_drivers: int


class AdminAnalyticsVehiclesSummary(BaseModel):
    total_vehicles: int
    pending_vehicles: int
    verified_vehicles: int
    rejected_vehicles: int
    suspended_vehicles: int
    active_vehicles: int


class AdminAnalyticsRidesSummary(BaseModel):
    total_rides: int
    requested_rides: int
    completed_rides: int
    cancelled_rides: int
    expired_rides: int
    window_rides: int


class AdminAnalyticsTripsSummary(BaseModel):
    total_trips: int
    created_trips: int
    accepted_trips: int
    in_progress_trips: int
    completed_trips: int
    cancelled_trips: int
    window_trips: int
    window_completed_trips: int


class AdminAnalyticsDispatchesSummary(BaseModel):
    total_dispatches: int
    searching_dispatches: int
    matched_dispatches: int
    completed_dispatches: int
    no_drivers_found_dispatches: int
    cancelled_dispatches: int
    expired_dispatches: int


class AdminAnalyticsPaymentsSummary(BaseModel):
    total_payments: int
    captured_payments: int
    failed_payments: int
    total_captured_paise: int
    window_captured_paise: int


class AdminAnalyticsRefundsSummary(BaseModel):
    total_refunds: int
    succeeded_refunds: int
    pending_refunds: int
    failed_refunds: int
    total_refunded_paise: int


class AdminAnalyticsPayoutsSummary(BaseModel):
    total_payouts: int
    pending_payouts: int
    paid_payouts: int
    failed_payouts: int
    pending_payout_paise: int
    paid_payout_paise: int


class AdminAnalyticsReconciliationSummary(BaseModel):
    open_discrepancies: int


class AdminAnalyticsSummaryResponse(BaseModel):
    """Authoritative platform-wide operational and financial analytics summary."""

    lookback_hours: int
    generated_at: datetime
    passengers: AdminAnalyticsPassengersSummary
    drivers: AdminAnalyticsDriversSummary
    vehicles: AdminAnalyticsVehiclesSummary
    rides: AdminAnalyticsRidesSummary
    trips: AdminAnalyticsTripsSummary
    dispatches: AdminAnalyticsDispatchesSummary
    payments: AdminAnalyticsPaymentsSummary
    refunds: AdminAnalyticsRefundsSummary
    payouts: AdminAnalyticsPayoutsSummary
    reconciliation: AdminAnalyticsReconciliationSummary


# ---------------------------------------------------------------------------
# KYC Document Administration Schemas (Milestone 16.3)
# ---------------------------------------------------------------------------
class AdminKycDocumentListResponse(PaginatedResponse[KycDocumentRead]):
    """Paginated Admin KYC document review queue."""


class AdminKycDocumentDetail(KycDocumentRead):
    """Detailed Admin KYC document metadata with complete version history."""

    history: list[KycDocumentRead]
