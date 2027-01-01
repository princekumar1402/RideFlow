"""
RideFlow — Payments Domain Schemas (Milestone 10, Phase 2)
"""

from datetime import date, datetime
import enum
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.payments.models import (
    CancellationSettlementStatus,
    DiscrepancyCode,
    DiscrepancySeverity,
    DiscrepancyStatus,
    LedgerEntryType,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    ReconciliationRunStatus,
    ReconciliationRunType,
    RefundStatus,
    SettlementBatchItemStatus,
    SettlementBatchStatus,
)
from app.modules.rides.models import RideType
from app.modules.trips.models import TripStatus
from app.modules.users.models import UserRole


class OnlinePaymentInitiateRequest(BaseModel):
    """
    Optional request body for `POST /api/v1/trips/{trip_id}/payments`.
    Strictly forbids client-supplied monetary amounts (`extra="forbid"`).
    """

    model_config = ConfigDict(extra="forbid")

    method: Literal[PaymentMethod.ONLINE_GATEWAY] = PaymentMethod.ONLINE_GATEWAY


class CashPaymentSettleRequest(BaseModel):
    """
    Optional request body for `POST /api/v1/trips/{trip_id}/payments/cash`.
    Strictly forbids client-supplied monetary amounts (`extra="forbid"`).
    """

    model_config = ConfigDict(extra="forbid")

    method: Literal[PaymentMethod.CASH] = PaymentMethod.CASH


class PaymentRead(BaseModel):
    """Safe public representation of a `Payment` (never exposes secrets or raw gateway payloads)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    passenger_id: uuid.UUID
    settled_by_user_id: uuid.UUID | None
    method: PaymentMethod
    provider: PaymentProvider
    status: PaymentStatus
    currency: str
    amount_paise: int
    captured_amount_paise: int
    refunded_amount_paise: int
    gateway_order_id: str | None
    gateway_payment_id: str | None
    paid_at: datetime | None
    failed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PaymentInitiateResponse(BaseModel):
    """
    Response for `POST /api/v1/trips/{trip_id}/payments`.
    Contains only safe checkout parameters (`checkout_order_id`, `checkout_key_id`).
    """

    payment: PaymentRead
    checkout_order_id: str | None
    checkout_key_id: str | None


class PaymentVerifyRequest(BaseModel):
    """
    Request payload for `POST /api/v1/trips/{trip_id}/payments/verify`.
    Strictly forbids client-supplied amount, currency, or status (`extra="forbid"`).
    """

    model_config = ConfigDict(extra="forbid")

    razorpay_order_id: str = Field(..., min_length=1, max_length=128)
    razorpay_payment_id: str = Field(..., min_length=1, max_length=128)
    razorpay_signature: str = Field(..., min_length=1, max_length=256)

    @field_validator("razorpay_order_id", "razorpay_payment_id", "razorpay_signature")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class WebhookAckResponse(BaseModel):
    """Safe acknowledgment response for `POST /api/v1/webhooks/razorpay`."""

    status: str
    event_id: str
    processing_status: str


class ReconciliationResultRead(BaseModel):
    """Safe normalized response for `POST /api/v1/admin/payments/{payment_id}/reconcile`."""

    payment: PaymentRead
    outcome: Literal[
        "captured",
        "authorized",
        "failed",
        "pending",
        "uncertain",
        "conflicting",
        "rejected",
        "already_terminal",
    ]
    detail: str | None = None


class RefundCreateRequest(BaseModel):
    """
    Request payload for `POST /api/v1/payments/{payment_id}/refunds`.
    If `amount_paise` is omitted, refunds the full remaining refundable balance.
    """

    model_config = ConfigDict(extra="forbid")

    amount_paise: int | None = Field(default=None, gt=0)
    reason: str = Field(..., min_length=1, max_length=255)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Reason must not be blank.")
        return cleaned


class CashRefundRequest(BaseModel):
    """
    Request payload for `POST /api/v1/trips/{trip_id}/refunds/cash` (ADMIN only).
    """

    model_config = ConfigDict(extra="forbid")

    amount_paise: int | None = Field(default=None, gt=0)
    reason: str = Field(..., min_length=1, max_length=255)
    settlement_reference: str = Field(..., min_length=1, max_length=128)

    @field_validator("reason", "settlement_reference")
    @classmethod
    def strip_non_empty_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class RefundRead(BaseModel):
    """
    Safe public representation of a `Refund`.
    Never exposes lease tokens, raw gateway payloads, or secrets.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    trip_id: uuid.UUID
    passenger_id: uuid.UUID
    initiated_by_user_id: uuid.UUID
    settled_by_user_id: uuid.UUID | None
    settlement_reference: str | None
    method: PaymentMethod
    provider: PaymentProvider
    status: RefundStatus
    amount_paise: int
    currency: str
    reason: str
    gateway_refund_id: str | None
    manual_review_required: bool
    processed_at: datetime | None
    failed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class RefundReconcileResultRead(BaseModel):
    """Safe normalized response for `POST /api/v1/admin/refunds/{refund_id}/reconcile`."""

    refund: RefundRead
    outcome: Literal[
        "succeeded",
        "processing",
        "failed",
        "pending",
        "uncertain",
        "conflicting",
        "manual_review",
        "already_terminal",
    ]
    detail: str | None = None


class CancellationChargeRead(BaseModel):
    """Safe public representation of a `CancellationCharge`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    passenger_id: uuid.UUID
    cancelled_by_user_id: uuid.UUID
    cancelled_by_role: UserRole
    trip_status_at_cancel: TripStatus
    ride_type: RideType
    fee_paise: int
    currency: str
    grace_period_applied: bool
    policy_snapshot: dict[str, Any]
    settlement_status: CancellationSettlementStatus
    payment_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CancellationChargePayResponse(BaseModel):
    """Response for `POST /api/v1/trips/{trip_id}/cancellation-charge/pay`."""

    cancellation_charge: CancellationChargeRead
    payment: PaymentRead
    checkout_order_id: str | None
    checkout_key_id: str | None


class CancellationChargeWaiveRequest(BaseModel):
    """Request payload for `POST /api/v1/admin/trips/{trip_id}/cancellation-charge/waive`."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=10, max_length=500)

    @field_validator("reason")
    @classmethod
    def validate_reason_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("reason must contain at least 10 non-whitespace characters.")
        return cleaned


class DriverEarningsSummaryRead(BaseModel):
    """Safe driver earnings and balance summary (`GET /api/v1/drivers/me/earnings/summary`)."""

    driver_profile_id: uuid.UUID
    currency: str
    lifetime_earned_paise: int
    pending_earnings_paise: int
    available_balance_paise: int
    reserved_payout_paise: int
    settled_payout_paise: int
    deficit_paise: int


class DriverLedgerEntryRead(BaseModel):
    """Safe representation of an immutable `DriverLedgerEntry`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    driver_profile_id: uuid.UUID
    entry_type: LedgerEntryType
    amount_paise: int
    currency: str
    trip_id: uuid.UUID | None
    payment_id: uuid.UUID | None
    refund_id: uuid.UUID | None
    payout_id: uuid.UUID | None
    created_by_user_id: uuid.UUID | None
    description: str
    calculation_snapshot: dict[str, Any] | None
    created_at: datetime


class AdminLedgerAdjustmentRequest(BaseModel):
    """Request payload for `POST /api/v1/admin/drivers/{driver_profile_id}/adjustments`."""

    model_config = ConfigDict(extra="forbid")

    amount_paise: int
    reason: str = Field(..., min_length=1, max_length=255)

    @field_validator("amount_paise")
    @classmethod
    def validate_non_zero(cls, value: int) -> int:
        if isinstance(value, bool) or value == 0:
            raise ValueError("amount_paise must be a non-zero integer.")
        return value

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("reason must not be blank.")
        return cleaned


class PayoutMethodCreateRequest(BaseModel):
    """Request payload for `POST /api/v1/drivers/me/payout-methods`."""

    model_config = ConfigDict(extra="forbid")

    method_type: PayoutMethodType
    masked_account: str = Field(..., min_length=4, max_length=64)
    account_holder_name: str = Field(..., min_length=2, max_length=100)
    is_primary: bool = False

    @field_validator("masked_account", "account_holder_name")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class PayoutMethodVerifyRequest(BaseModel):
    """Admin request payload for verifying/rejecting a `DriverPayoutMethod`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal[
        PayoutMethodVerificationStatus.VERIFIED,
        PayoutMethodVerificationStatus.REJECTED,
    ]


class DriverPayoutMethodRead(BaseModel):
    """
    Safe public representation of a `DriverPayoutMethod`.
    Never exposes `provider_fund_account_token` or full account secrets.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    driver_profile_id: uuid.UUID
    method_type: PayoutMethodType
    provider: PayoutProvider
    masked_account: str
    account_holder_name: str
    verification_status: PayoutMethodVerificationStatus
    is_primary: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime


class PayoutCreateRequest(BaseModel):
    """Request payload for `POST /api/v1/drivers/me/payouts`."""

    model_config = ConfigDict(extra="forbid")

    amount_paise: int = Field(..., gt=0)
    payout_method_id: uuid.UUID | None = None


class PayoutCancelRequest(BaseModel):
    """Optional reason for cancelling an eligible `DriverPayout`."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="Cancelled", min_length=1, max_length=255)


class DriverPayoutRead(BaseModel):
    """
    Safe public representation of a `DriverPayout`.
    Never exposes lease tokens, raw gateway payloads, or provider tokens.
    """

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    driver_profile_id: uuid.UUID
    payout_method_id: uuid.UUID
    initiated_by_user_id: uuid.UUID
    approved_by_user_id: uuid.UUID | None
    provider: PayoutProvider
    status: PayoutStatus
    amount_paise: int
    currency: str
    gateway_payout_id: str | None
    manual_review_required: bool
    approved_at: datetime | None
    paid_at: datetime | None
    failed_at: datetime | None
    reversed_at: datetime | None
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime


class PayoutReconcileResultRead(BaseModel):
    """Safe normalized response for `POST /api/v1/admin/payouts/{payout_id}/reconcile`."""

    payout: DriverPayoutRead
    outcome: Literal[
        "paid",
        "processing",
        "failed",
        "reversed",
        "pending",
        "uncertain",
        "conflicting",
        "manual_review",
        "already_terminal",
    ]
    detail: str | None = None


class ReconciliationRunCreateRequest(BaseModel):
    """Request payload for `POST /api/v1/admin/reconciliation/runs`."""

    model_config = ConfigDict(extra="forbid")

    dry_run: bool = False
    lookback_hours: int | None = Field(default=None, ge=1)
    batch_size: int | None = Field(default=None, ge=1, le=1000)
    grace_seconds: int | None = Field(default=None, ge=0)


class DetectedFindingRead(BaseModel):
    """Sanitized representation of a detected discrepancy finding."""

    discrepancy_code: DiscrepancyCode
    severity: DiscrepancySeverity
    entity_type: str
    entity_id: str
    dedupe_key: str
    expected_amount_paise: int | None
    actual_amount_paise: int | None
    currency: str | None
    details_sanitized: dict[str, Any]


class ReconciliationRunExecuteResponse(BaseModel):
    """Response for `POST /api/v1/admin/reconciliation/runs` (supports `dry_run=True`)."""

    run_id: uuid.UUID | None
    run_type: ReconciliationRunType
    dry_run: bool
    status: ReconciliationRunStatus
    lookback_hours: int
    batch_size: int
    summary_counts: dict[str, int]
    findings: list[DetectedFindingRead]


class FinancialReconciliationRunFindingRead(BaseModel):
    """Association row linking a reconciliation run to a persisted discrepancy."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID
    discrepancy_id: uuid.UUID
    observed_at: datetime
    details_snapshot: dict[str, Any]


class FinancialReconciliationRunRead(BaseModel):
    """Safe summary representation of a persisted `FinancialReconciliationRun`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_type: ReconciliationRunType
    status: ReconciliationRunStatus
    triggered_by_user_id: uuid.UUID | None
    lookback_hours: int
    batch_size: int
    started_at: datetime
    completed_at: datetime | None
    summary_counts: dict[str, int] | None
    error_description: str | None
    created_at: datetime


class FinancialReconciliationRunDetailRead(FinancialReconciliationRunRead):
    """Detailed reconciliation run including linked finding observations."""

    findings: list[FinancialReconciliationRunFindingRead]


class FinancialDiscrepancyRead(BaseModel):
    """Safe representation of a `FinancialDiscrepancy`."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    discrepancy_code: DiscrepancyCode
    severity: DiscrepancySeverity
    status: DiscrepancyStatus
    entity_type: str
    entity_id: str
    dedupe_key: str
    occurrence_count: int
    first_detected_run_id: uuid.UUID
    last_detected_run_id: uuid.UUID
    expected_amount_paise: int | None
    actual_amount_paise: int | None
    currency: str | None
    details_sanitized: dict[str, Any]
    resolved_by_user_id: uuid.UUID | None
    resolution_action: str | None
    resolution_reason: str | None
    resolved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class FinancialDiscrepancyDetailRead(FinancialDiscrepancyRead):
    """Detailed discrepancy including per-run observation history."""

    observations: list[FinancialReconciliationRunFindingRead]


class DiscrepancyResolveRequest(BaseModel):
    """Request payload for `POST /api/v1/admin/reconciliation/discrepancies/{id}/resolve`."""

    model_config = ConfigDict(extra="forbid")

    action: Literal[
        "repair_missing_earning",
        "repair_missing_reversal",
        "confirm_resolved",
        "dismiss",
    ]
    reason: str = Field(..., min_length=10, max_length=500)

    @field_validator("reason")
    @classmethod
    def validate_reason_non_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("reason must contain at least 10 non-whitespace characters.")
        return cleaned


class FinancialAuditLogRead(BaseModel):
    """Safe append-only `FinancialAuditLog` entry representation."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    admin_user_id: uuid.UUID
    action: str
    entity_type: str
    entity_id: str
    discrepancy_id: uuid.UUID | None
    reason: str
    before_state: dict[str, Any] | None
    after_state: dict[str, Any] | None
    created_at: datetime


class ManualPayoutBatchPrepareRequest(BaseModel):
    """Request payload for `POST /api/v1/admin/payouts/batches/prepare`."""

    model_config = ConfigDict(extra="forbid")

    payout_ids: list[uuid.UUID] | None = Field(default=None, max_length=100)
    limit: int = Field(default=50, ge=1, le=100)


class ManualPayoutBatchRead(BaseModel):
    """Safe summary of a prepared manual bank-transfer payout batch."""

    batch_reference: str
    provider: PayoutProvider
    payout_count: int
    total_amount_paise: int
    items: list[DriverPayoutRead]


class ManualPayoutSettleRequest(BaseModel):
    """
    Request payload for `POST /api/v1/admin/payouts/{payout_id}/settle-manual`.
    Records final bank-batch settlement outcome (`paid`, `failed`, or `reversed`).
    """

    model_config = ConfigDict(extra="forbid")

    outcome: Literal["paid", "failed", "reversed"]
    bank_reference: str | None = Field(default=None, min_length=3, max_length=128)
    reason: str = Field(..., min_length=10, max_length=500)

    @field_validator("reason")
    @classmethod
    def validate_manual_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 10:
            raise ValueError("reason must contain at least 10 non-whitespace characters.")
        return cleaned

    @field_validator("bank_reference")
    @classmethod
    def validate_bank_reference(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("bank_reference must contain at least 3 characters.")
        return cleaned


class EarningsAnalyticsGranularity(str, enum.Enum):
    """Supported reporting granularities for driver earnings analytics."""

    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class DriverEarningsPeriodItem(BaseModel):
    """Single IST reporting period (day, ISO week, or calendar month) bucket."""

    period_start: date
    period_end: date
    total_earnings_paise: int
    gross_credits_paise: int
    deductions_and_reversals_paise: int
    completed_trips: int
    online_seconds: int
    online_hours: float
    earnings_per_online_hour_paise: int | None = None


class DriverEarningsAnalyticsRead(BaseModel):
    """Driver earnings breakdown response (`Asia/Kolkata`)."""

    timezone: str
    currency: str
    granularity: EarningsAnalyticsGranularity
    date_from: date
    date_to: date
    total_earnings_paise: int
    gross_credits_paise: int
    deductions_and_reversals_paise: int
    total_completed_trips: int
    total_online_seconds: int
    total_online_hours: float
    earnings_per_online_hour_paise: int | None = None
    currently_online: bool
    active_session_started_at: datetime | None = None
    periods: list[DriverEarningsPeriodItem]


class SettlementBatchCreateRequest(BaseModel):
    """Admin request to create and execute a settlement batch."""

    model_config = ConfigDict(extra="forbid")

    payout_ids: list[uuid.UUID] | None = None
    driver_profile_ids: list[uuid.UUID] | None = None
    limit: int = Field(default=50, ge=1, le=200)
    notes: str | None = Field(default=None, max_length=500)

    @field_validator("payout_ids")
    @classmethod
    def check_payout_ids(
        cls, value: list[uuid.UUID] | None
    ) -> list[uuid.UUID] | None:
        if value is None:
            return None
        if len(value) == 0:
            raise ValueError("payout_ids cannot be empty when provided.")
        if len(set(value)) != len(value):
            raise ValueError("payout_ids must not contain duplicates.")
        return value

    @field_validator("driver_profile_ids")
    @classmethod
    def check_driver_profile_ids(
        cls, value: list[uuid.UUID] | None
    ) -> list[uuid.UUID] | None:
        if value is None:
            return None
        if len(value) == 0:
            raise ValueError("driver_profile_ids cannot be empty when provided.")
        if len(set(value)) != len(value):
            raise ValueError("driver_profile_ids must not contain duplicates.")
        return value

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class SettlementBatchItemRead(BaseModel):
    """Serialized item inside a settlement batch."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_id: uuid.UUID
    payout_id: uuid.UUID
    driver_profile_id: uuid.UUID
    amount_paise: int
    item_status: SettlementBatchItemStatus
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class SettlementBatchRead(BaseModel):
    """Serialized settlement batch summary."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    batch_reference: str
    idempotency_key: str
    provider: PayoutProvider
    status: SettlementBatchStatus
    total_payouts_count: int
    succeeded_count: int
    failed_count: int
    total_amount_paise: int
    currency: str
    created_by_user_id: uuid.UUID
    started_at: datetime | None = None
    completed_at: datetime | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime


class SettlementBatchDetailRead(SettlementBatchRead):
    """Serialized settlement batch with all constituent items."""

    items: list[SettlementBatchItemRead]


class DriverRideEarningRead(BaseModel):
    """Read-only ride-wise driver earning projection."""

    trip_id: uuid.UUID
    completed_at: datetime
    currency: str
    gross_fare_paise: int
    platform_fee_paise: int
    commission_bps: int | None = None
    commission_paise: int | None = None
    original_net_earning_paise: int
    adjustments_paise: int
    net_driver_earning_paise: int
    payment_method: PaymentMethod | None = None
    payment_status: PaymentStatus | None = None
    has_adjustments: bool
