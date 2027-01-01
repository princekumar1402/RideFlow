"""
RideFlow — Payments Domain Models & State Machine (Milestone 10, Phase 2)

Defines:
- PaymentMethod: 'online_gateway', 'cash'
- PaymentProvider: 'razorpay', 'fake', 'cash'
- PaymentStatus & VALID_PAYMENT_TRANSITIONS: explicit payment state machine
- PaymentAttemptStatus: 'initiated', 'succeeded', 'failed', 'uncertain'
- Payment: 1-active-or-captured-per-Trip payment record
- PaymentAttempt: append-only gateway attempt audit log
"""

from dataclasses import dataclass
from datetime import datetime
import enum
from typing import TYPE_CHECKING, Any, Iterable
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.rides.models import RideType
    from app.modules.trips.models import Trip, TripStatus
    from app.modules.users.models import User, UserRole
else:
    from app.modules.rides.models import RideType
    from app.modules.trips.models import TripStatus
    from app.modules.users.models import UserRole


class PaymentMethod(str, enum.Enum):
    """Supported customer payment methods."""

    ONLINE_GATEWAY = "online_gateway"
    CASH = "cash"


class PaymentProvider(str, enum.Enum):
    """Supported payment providers / settlement channels."""

    RAZORPAY = "razorpay"
    FAKE = "fake"
    CASH = "cash"


class PaymentStatus(str, enum.Enum):
    """Explicit lifecycle states for a RideFlow Payment."""

    PENDING = "pending"
    AUTHORIZED = "authorized"
    CAPTURED = "captured"
    FAILED = "failed"
    CANCELLED = "cancelled"
    PARTIALLY_REFUNDED = "partially_refunded"
    REFUNDED = "refunded"


class PaymentAttemptStatus(str, enum.Enum):
    """Outcome of a single gateway initiation or status-check attempt."""

    INITIATED = "initiated"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


class WebhookProcessingStatus(str, enum.Enum):
    """Processing lifecycle states for persisted gateway webhook events."""

    RECEIVED = "received"
    PROCESSING = "processing"
    PROCESSED = "processed"
    IGNORED = "ignored"
    FAILED = "failed"


class RefundStatus(str, enum.Enum):
    """Explicit lifecycle states for a RideFlow Refund."""

    PENDING = "pending"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class CancellationSettlementStatus(str, enum.Enum):
    """Settlement lifecycle for trip cancellation charges."""

    WAIVED = "waived"
    PENDING = "pending"
    SETTLED = "settled"
    DEDUCTED_FROM_REFUND = "deducted_from_refund"


VALID_REFUND_TRANSITIONS: dict[RefundStatus, frozenset[RefundStatus]] = {
    RefundStatus.PENDING: frozenset(
        {
            RefundStatus.PROCESSING,
            RefundStatus.SUCCEEDED,
            RefundStatus.FAILED,
            RefundStatus.CANCELLED,
        }
    ),
    RefundStatus.PROCESSING: frozenset(
        {
            RefundStatus.SUCCEEDED,
            RefundStatus.FAILED,
            RefundStatus.CANCELLED,
        }
    ),
    RefundStatus.SUCCEEDED: frozenset(),
    RefundStatus.FAILED: frozenset(),
    RefundStatus.CANCELLED: frozenset(),
}


class InvalidRefundTransitionError(ValueError):
    """Raised when an invalid RefundStatus transition is attempted."""


def can_transition_refund(current: RefundStatus, target: RefundStatus) -> bool:
    """Return True if transitioning a Refund from `current` to `target` is valid."""
    return target in VALID_REFUND_TRANSITIONS.get(current, frozenset())


def validate_refund_transition(current: RefundStatus, target: RefundStatus) -> None:
    """Raise `InvalidRefundTransitionError` if `current -> target` is not permitted."""
    if not can_transition_refund(current, target):
        raise InvalidRefundTransitionError(
            f"Invalid refund state transition: {current.value} -> {target.value}"
        )


VALID_PAYMENT_TRANSITIONS: dict[PaymentStatus, frozenset[PaymentStatus]] = {
    PaymentStatus.PENDING: frozenset(
        {
            PaymentStatus.AUTHORIZED,
            PaymentStatus.CAPTURED,
            PaymentStatus.FAILED,
            PaymentStatus.CANCELLED,
        }
    ),
    PaymentStatus.AUTHORIZED: frozenset(
        {
            PaymentStatus.CAPTURED,
            PaymentStatus.FAILED,
            PaymentStatus.CANCELLED,
        }
    ),
    PaymentStatus.CAPTURED: frozenset(
        {
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }
    ),
    PaymentStatus.PARTIALLY_REFUNDED: frozenset(
        {
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }
    ),
    PaymentStatus.FAILED: frozenset(),
    PaymentStatus.CANCELLED: frozenset(),
    PaymentStatus.REFUNDED: frozenset(),
}

ACTIVE_OR_CAPTURED_PAYMENT_STATUSES: tuple[str, ...] = (
    PaymentStatus.PENDING.value,
    PaymentStatus.AUTHORIZED.value,
    PaymentStatus.CAPTURED.value,
    PaymentStatus.PARTIALLY_REFUNDED.value,
    PaymentStatus.REFUNDED.value,
)


class InvalidPaymentTransitionError(ValueError):
    """Raised when an invalid PaymentStatus transition is attempted."""


def can_transition_payment(current: PaymentStatus, target: PaymentStatus) -> bool:
    """Return True if transitioning a Payment from `current` to `target` is valid."""
    return target in VALID_PAYMENT_TRANSITIONS.get(current, frozenset())


def validate_payment_transition(current: PaymentStatus, target: PaymentStatus) -> None:
    """Raise `InvalidPaymentTransitionError` if `current -> target` is not permitted."""
    if not can_transition_payment(current, target):
        raise InvalidPaymentTransitionError(
            f"Invalid payment state transition: {current.value} -> {target.value}"
        )


class Payment(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Core payment record for a completed Trip.

    Invariants:
    - All monetary fields are integer minor units (paise) read from `TripFare`.
    - `uq_payments_active_or_captured_trip` ensures at most ONE non-failed/non-cancelled
      payment exists per Trip.
    - `uq_payments_passenger_idempotency_key` deduplicates retries per passenger.
    """

    __tablename__ = "payments"

    trip_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trips.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="Owning Trip ID (RESTRICT preserves financial history)",
    )
    passenger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
        comment="Owning passenger User ID (RESTRICT preserves financial history)",
    )
    settled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        comment="Driver or Admin User ID who recorded cash settlement",
    )
    method: Mapped[PaymentMethod] = mapped_column(
        Enum(
            PaymentMethod,
            name="payment_method",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    provider: Mapped[PaymentProvider] = mapped_column(
        Enum(
            PaymentProvider,
            name="payment_provider",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    status: Mapped[PaymentStatus] = mapped_column(
        Enum(
            PaymentStatus,
            name="payment_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=PaymentStatus.PENDING,
        index=True,
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        comment="3-letter ISO currency code matching TripFare (e.g. INR)",
    )
    amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        comment="Server-authoritative payable amount in minor units (paise)",
    )
    captured_amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        comment="Total captured amount in minor units (paise)",
    )
    refunded_amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        comment="Total refunded amount in minor units (reserved for M10 Phase 4)",
    )
    gateway_order_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        unique=True,
        comment="Provider order reference (e.g. order_xxx)",
    )
    gateway_payment_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        unique=True,
        comment="Provider payment reference (e.g. pay_xxx)",
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="Client or server-generated idempotency key",
    )
    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reconcile_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
        comment="Number of reconciliation attempts performed",
    )
    next_reconcile_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Scheduled UTC timestamp for next reconciliation attempt",
    )
    reconcile_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Fencing token for active reconciliation worker claim",
    )
    reconcile_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC expiry timestamp for active reconciliation lease",
    )

    trip: Mapped["Trip"] = relationship("Trip", foreign_keys=[trip_id])
    passenger: Mapped["User"] = relationship("User", foreign_keys=[passenger_id])
    settled_by: Mapped["User | None"] = relationship(
        "User", foreign_keys=[settled_by_user_id]
    )
    attempts: Mapped[list["PaymentAttempt"]] = relationship(
        "PaymentAttempt",
        back_populates="payment",
        order_by="PaymentAttempt.attempt_number",
    )

    def transition_to(self, target: PaymentStatus) -> None:
        """Validate and apply a state transition on this Payment."""
        validate_payment_transition(self.status, target)
        self.status = target

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("amount_paise >= 0", name="amount_non_neg"),
        CheckConstraint("captured_amount_paise >= 0", name="captured_non_neg"),
        CheckConstraint("refunded_amount_paise >= 0", name="refunded_non_neg"),
        CheckConstraint(
            "captured_amount_paise <= amount_paise", name="captured_le_amount"
        ),
        CheckConstraint(
            "refunded_amount_paise <= captured_amount_paise",
            name="refunded_le_captured",
        ),
        CheckConstraint(
            "reconcile_attempts >= 0",
            name="reconcile_attempts_non_neg",
        ),
        UniqueConstraint(
            "passenger_id",
            "idempotency_key",
            name="uq_payments_passenger_idempotency_key",
        ),
        Index(
            "uq_payments_active_or_captured_trip",
            "trip_id",
            unique=True,
            postgresql_where=text(
                "status IN ('pending', 'authorized', 'captured', 'partially_refunded', 'refunded')"
            ),
        ),
        Index("ix_payments_trip_status", "trip_id", "status"),
        Index("ix_payments_provider_status", "provider", "status"),
        Index(
            "ix_payments_reconcile_due",
            "status",
            "next_reconcile_at",
            "reconcile_lease_expires_at",
            postgresql_where=text("status IN ('pending', 'authorized')"),
        ),
    )


class PaymentAttempt(Base, UUIDPrimaryKeyMixin):
    """
    Append-only audit record for each gateway initiation or status-check attempt.
    Never stores raw secrets, card numbers, CVVs, or UPI PINs.
    """

    __tablename__ = "payment_attempts"

    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    attempt_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    gateway_order_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    gateway_payment_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    status: Mapped[PaymentAttemptStatus] = mapped_column(
        Enum(
            PaymentAttemptStatus,
            name="payment_attempt_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    error_description: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    raw_response_sanitized: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    payment: Mapped["Payment"] = relationship("Payment", back_populates="attempts")

    __table_args__ = (
        CheckConstraint("attempt_number >= 1", name="attempt_number_pos"),
        UniqueConstraint(
            "payment_id",
            "attempt_number",
            name="uq_payment_attempts_payment_attempt_num",
        ),
    )


class WebhookEvent(Base, UUIDPrimaryKeyMixin):
    """
    Durable incoming webhook event record for deduplication, lease-fenced
    processing, and crash recovery (Milestone 10, Phase 3).
    Never stores webhook secrets, authorization headers, or raw signatures.
    """

    __tablename__ = "webhook_events"

    provider: Mapped[PaymentProvider] = mapped_column(
        Enum(
            PaymentProvider,
            name="payment_provider",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    event_id: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="Gateway event identifier (unique per provider)",
    )
    event_type: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        comment="Gateway event name (e.g. payment.captured)",
    )
    payload_sha256: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="Hex SHA-256 of raw webhook request body bytes",
    )
    signature_verified: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        comment="True when HMAC-SHA256 verification succeeded",
    )
    processing_status: Mapped[WebhookProcessingStatus] = mapped_column(
        Enum(
            WebhookProcessingStatus,
            name="webhook_processing_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=WebhookProcessingStatus.RECEIVED,
        server_default=text("'received'"),
    )
    processing_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Fencing token for active webhook processing worker",
    )
    processing_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC expiry timestamp for active webhook processing lease",
    )
    processing_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    is_retryable: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
        comment="False for permanent/manual-review conflicts",
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Scheduled UTC timestamp for next recovery attempt",
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    refund_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("refunds.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    error_description: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    payload_sanitized: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    payment: Mapped["Payment | None"] = relationship(
        "Payment", foreign_keys=[payment_id]
    )

    __table_args__ = (
        CheckConstraint(
            "char_length(payload_sha256) = 64",
            name="payload_sha256_len",
        ),
        CheckConstraint(
            "processing_attempts >= 0",
            name="processing_attempts_non_neg",
        ),
        UniqueConstraint(
            "provider",
            "event_id",
            name="uq_webhook_events_provider_event_id",
        ),
        Index(
            "ix_webhook_events_recovery",
            "processing_status",
            "is_retryable",
            "next_retry_at",
            "processing_lease_expires_at",
        ),
    )


class Refund(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Full or partial refund record linked to a captured `Payment` (Milestone 10, Phase 4).

    Financial & Safety Invariants:
    - `gateway_submission_started_at` is a write-once durable marker committed in Tx 1
      before contacting Razorpay; once non-null, no worker may auto-retry `create_refund`.
    - `creation_lease_*` and `reconcile_lease_*` are strictly separate leases.
    """

    __tablename__ = "refunds"

    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    trip_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trips.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    passenger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    initiated_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    settled_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        comment="Authorized actor who settled a manual cash refund",
    )
    settlement_reference: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="Settlement evidence reference for manual cash refunds",
    )
    method: Mapped[PaymentMethod] = mapped_column(
        Enum(
            PaymentMethod,
            name="payment_method",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    provider: Mapped[PaymentProvider] = mapped_column(
        Enum(
            PaymentProvider,
            name="payment_provider",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    status: Mapped[RefundStatus] = mapped_column(
        Enum(
            RefundStatus,
            name="refund_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=RefundStatus.PENDING,
        server_default=text("'pending'"),
        index=True,
    )
    amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    gateway_refund_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        unique=True,
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    gateway_submission_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Write-once durable marker set in Tx 1 before calling gateway create_refund",
    )
    creation_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    creation_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    manual_review_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    reconcile_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    next_reconcile_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reconcile_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    reconcile_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    processed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    payment: Mapped["Payment"] = relationship("Payment", foreign_keys=[payment_id])
    trip: Mapped["Trip"] = relationship("Trip", foreign_keys=[trip_id])
    attempts: Mapped[list["RefundAttempt"]] = relationship(
        "RefundAttempt",
        back_populates="refund",
        order_by="RefundAttempt.attempt_number",
    )

    def transition_to(self, target: RefundStatus) -> None:
        """Validate and apply a state transition on this Refund."""
        validate_refund_transition(self.status, target)
        self.status = target

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("amount_paise > 0", name="amount_pos"),
        CheckConstraint("reconcile_attempts >= 0", name="reconcile_attempts_non_neg"),
        UniqueConstraint(
            "initiated_by_user_id",
            "idempotency_key",
            name="uq_refunds_actor_idempotency_key",
        ),
        Index(
            "ix_refunds_reconcile_due",
            "status",
            "next_reconcile_at",
            "reconcile_lease_expires_at",
            postgresql_where=text(
                "status IN ('pending', 'processing') AND manual_review_required = false"
            ),
        ),
    )


class RefundAttempt(Base, UUIDPrimaryKeyMixin):
    """
    Append-only audit record for each refund gateway creation or lookup attempt.
    """

    __tablename__ = "refund_attempts"

    refund_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("refunds.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    attempt_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    gateway_refund_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    status: Mapped[PaymentAttemptStatus] = mapped_column(
        Enum(
            PaymentAttemptStatus,
            name="payment_attempt_status",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    error_description: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    raw_response_sanitized: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    refund: Mapped["Refund"] = relationship("Refund", back_populates="attempts")

    __table_args__ = (
        CheckConstraint("attempt_number >= 1", name="attempt_number_pos"),
        UniqueConstraint(
            "refund_id",
            "attempt_number",
            name="uq_refund_attempts_refund_num",
        ),
    )


class CancellationCharge(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Server-authoritative cancellation charge snapshot persisted atomically
    when an active Trip is cancelled (Milestone 10, Phase 4).
    """

    __tablename__ = "cancellation_charges"

    trip_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trips.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    passenger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    cancelled_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    cancelled_by_role: Mapped[UserRole] = mapped_column(
        Enum(
            UserRole,
            name="user_role",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    trip_status_at_cancel: Mapped[TripStatus] = mapped_column(
        Enum(
            TripStatus,
            name="trip_status",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    ride_type: Mapped[RideType] = mapped_column(
        Enum(
            RideType,
            name="ride_type",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    fee_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
    )
    grace_period_applied: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    policy_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )
    settlement_status: Mapped[CancellationSettlementStatus] = mapped_column(
        Enum(
            CancellationSettlementStatus,
            name="cancellation_settlement_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=CancellationSettlementStatus.WAIVED,
        server_default=text("'waived'"),
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    trip: Mapped["Trip"] = relationship("Trip", foreign_keys=[trip_id])
    payment: Mapped["Payment | None"] = relationship(
        "Payment", foreign_keys=[payment_id]
    )

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("fee_paise >= 0", name="fee_non_neg"),
    )


# ---------------------------------------------------------------------------
# Milestone 10, Phase 5: Driver Earnings Ledger & Payouts
# ---------------------------------------------------------------------------


class LedgerEntryType(str, enum.Enum):
    """Signed append-only ledger entry types for a driver's financial account."""

    TRIP_EARNING_CREDIT = "trip_earning_credit"
    CASH_COMMISSION_DEBIT = "cash_commission_debit"
    REFUND_REVERSAL_DEBIT = "refund_reversal_debit"
    CASH_REFUND_CREDIT = "cash_refund_credit"
    CANCELLATION_SHARE_CREDIT = "cancellation_share_credit"
    PAYOUT_RESERVE_DEBIT = "payout_reserve_debit"
    PAYOUT_RELEASE_CREDIT = "payout_release_credit"
    ADMIN_ADJUSTMENT = "admin_adjustment"


class PayoutMethodType(str, enum.Enum):
    """Supported driver payout destination categories."""

    BANK_ACCOUNT = "bank_account"
    UPI = "upi"


class PayoutMethodVerificationStatus(str, enum.Enum):
    """Verification lifecycle for a driver's payout destination."""

    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


class PayoutProvider(str, enum.Enum):
    """Provider used to execute driver payouts."""

    FAKE = "fake"
    BANK_TRANSFER = "bank_transfer"


class PayoutStatus(str, enum.Enum):
    """Explicit lifecycle states for a `DriverPayout`."""

    PENDING = "pending"
    APPROVED = "approved"
    PROCESSING = "processing"
    PAID = "paid"
    FAILED = "failed"
    REVERSED = "reversed"
    CANCELLED = "cancelled"


VALID_PAYOUT_TRANSITIONS: dict[PayoutStatus, frozenset[PayoutStatus]] = {
    PayoutStatus.PENDING: frozenset(
        {
            PayoutStatus.APPROVED,
            PayoutStatus.CANCELLED,
            PayoutStatus.FAILED,
        }
    ),
    PayoutStatus.APPROVED: frozenset(
        {
            PayoutStatus.PROCESSING,
            PayoutStatus.CANCELLED,
            PayoutStatus.FAILED,
        }
    ),
    PayoutStatus.PROCESSING: frozenset(
        {
            PayoutStatus.PAID,
            PayoutStatus.FAILED,
            PayoutStatus.REVERSED,
        }
    ),
    PayoutStatus.PAID: frozenset(
        {
            PayoutStatus.REVERSED,
        }
    ),
    PayoutStatus.FAILED: frozenset(),
    PayoutStatus.REVERSED: frozenset(),
    PayoutStatus.CANCELLED: frozenset(),
}


class InvalidPayoutTransitionError(ValueError):
    """Raised when an invalid PayoutStatus transition is attempted."""


def can_transition_payout(current: PayoutStatus, target: PayoutStatus) -> bool:
    """Return True if transitioning a Payout from `current` to `target` is valid."""
    return target in VALID_PAYOUT_TRANSITIONS.get(current, frozenset())


def validate_payout_transition(current: PayoutStatus, target: PayoutStatus) -> None:
    """Raise `InvalidPayoutTransitionError` if `current -> target` is not permitted."""
    if not can_transition_payout(current, target):
        raise InvalidPayoutTransitionError(
            f"Invalid payout transition from '{current.value}' to '{target.value}'."
        )


_EARNING_ENTRY_TYPES: frozenset[LedgerEntryType] = frozenset(
    {
        LedgerEntryType.TRIP_EARNING_CREDIT,
        LedgerEntryType.CASH_COMMISSION_DEBIT,
        LedgerEntryType.REFUND_REVERSAL_DEBIT,
        LedgerEntryType.CASH_REFUND_CREDIT,
        LedgerEntryType.CANCELLATION_SHARE_CREDIT,
        LedgerEntryType.ADMIN_ADJUSTMENT,
    }
)


@dataclass(frozen=True)
class DriverBalanceSnapshot:
    """
    Reconcilable driver balance summary derived from `DriverLedgerEntry` and `DriverPayout` rows.

    Accounting Rules:
    - `net_ledger_balance_paise` = SUM(all `DriverLedgerEntry.amount_paise`), which already
      includes `PAYOUT_RESERVE_DEBIT` (-X) and `PAYOUT_RELEASE_CREDIT` (+X) exactly once.
    - `available_balance_paise` = `net_ledger_balance_paise - pending_earnings_paise`.
      May be negative (never clamped to zero).
    - `deficit_paise` = `max(0, -available_balance_paise)`.
    - `reserved_payout_paise` = SUM(amount_paise) for payouts in PENDING, APPROVED, PROCESSING.
    - `settled_payout_paise` = SUM(amount_paise) for payouts in PAID (excludes REVERSED).
    """

    lifetime_earned_paise: int
    pending_earnings_paise: int
    available_balance_paise: int
    reserved_payout_paise: int
    settled_payout_paise: int
    deficit_paise: int


def compute_driver_balance_snapshot(
    entries: Iterable["DriverLedgerEntry"],
    payouts: Iterable["DriverPayout"],
    *,
    pending_earnings_paise: int = 0,
) -> DriverBalanceSnapshot:
    """Compute a deterministic `DriverBalanceSnapshot` from ledger entries and payouts."""
    if pending_earnings_paise < 0:
        raise ValueError("pending_earnings_paise must be >= 0.")
    lifetime_earned = 0
    net_ledger = 0
    for entry in entries:
        net_ledger += entry.amount_paise
        if entry.entry_type in _EARNING_ENTRY_TYPES:
            lifetime_earned += entry.amount_paise

    reserved = 0
    settled = 0
    for payout in payouts:
        if payout.status in {
            PayoutStatus.PENDING,
            PayoutStatus.APPROVED,
            PayoutStatus.PROCESSING,
        }:
            reserved += payout.amount_paise
        elif payout.status == PayoutStatus.PAID:
            settled += payout.amount_paise

    available = net_ledger - pending_earnings_paise
    deficit = max(0, -available)
    return DriverBalanceSnapshot(
        lifetime_earned_paise=lifetime_earned,
        pending_earnings_paise=pending_earnings_paise,
        available_balance_paise=available,
        reserved_payout_paise=reserved,
        settled_payout_paise=settled,
        deficit_paise=deficit,
    )


class DriverBalance(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Materialized, lockable balance summary per `DriverProfile` (`driver_balances`).
    Always reconcilable against `driver_ledger_entries` via `compute_driver_balance_snapshot`.
    """

    __tablename__ = "driver_balances"

    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="INR",
        server_default=text("'INR'"),
    )
    lifetime_earned_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    pending_earnings_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    available_balance_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
        comment="Signed balance; negative values represent driver deficit",
    )
    reserved_payout_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    settled_payout_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("pending_earnings_paise >= 0", name="pending_non_neg"),
        CheckConstraint("reserved_payout_paise >= 0", name="reserved_non_neg"),
        CheckConstraint("settled_payout_paise >= 0", name="settled_non_neg"),
    )


class DriverPayoutMethod(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Driver payout destination (`driver_payout_methods`).
    Stores only masked display identifiers and tokenized provider references,
    never raw bank account numbers or secrets.
    """

    __tablename__ = "driver_payout_methods"

    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    method_type: Mapped[PayoutMethodType] = mapped_column(
        Enum(
            PayoutMethodType,
            name="payout_method_type",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    provider: Mapped[PayoutProvider] = mapped_column(
        Enum(
            PayoutProvider,
            name="payout_provider",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    masked_account: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        comment="Masked account/VPA display string (e.g. ****1234)",
    )
    account_holder_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    provider_fund_account_token: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        comment="Provider-issued tokenized fund-account reference",
    )
    verification_status: Mapped[PayoutMethodVerificationStatus] = mapped_column(
        Enum(
            PayoutMethodVerificationStatus,
            name="payout_method_verification_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=PayoutMethodVerificationStatus.PENDING,
        server_default=text("'pending'"),
    )
    is_primary: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
    )

    __table_args__ = (
        UniqueConstraint(
            "id",
            "driver_profile_id",
            name="uq_driver_payout_methods_id_driver",
        ),
        Index(
            "uq_driver_payout_methods_one_primary",
            "driver_profile_id",
            unique=True,
            postgresql_where=text("is_primary = true AND is_active = true"),
        ),
    )


class DriverPayout(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Driver payout request and external execution record (`driver_payouts`).

    At-Most-Once Submission Invariant:
    - `gateway_submission_started_at` is a write-once durable marker committed in Tx 1
      before calling `PayoutGateway.create_payout`. Once non-null, no retry, lease
      expiry, reconciliation, or webhook may trigger another `create_payout` call.
    - `submission_lease_*` and `reconcile_lease_*` are strictly separate leases.
    """

    __tablename__ = "driver_payouts"

    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    payout_method_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    initiated_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    provider: Mapped[PayoutProvider] = mapped_column(
        Enum(
            PayoutProvider,
            name="payout_provider",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    status: Mapped[PayoutStatus] = mapped_column(
        Enum(
            PayoutStatus,
            name="payout_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=PayoutStatus.PENDING,
        server_default=text("'pending'"),
        index=True,
    )
    amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )
    gateway_payout_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
        unique=True,
    )
    gateway_submission_started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Write-once durable marker committed in Tx 1 before calling gateway create_payout",
    )
    submission_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    submission_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    manual_review_required: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default=text("false"),
    )
    reconcile_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    next_reconcile_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reconcile_lease_token: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
    )
    reconcile_lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    paid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    failed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    reversed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    failure_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    payout_method: Mapped["DriverPayoutMethod"] = relationship(
        "DriverPayoutMethod",
        primaryjoin="and_(DriverPayout.payout_method_id == DriverPayoutMethod.id, "
        "DriverPayout.driver_profile_id == DriverPayoutMethod.driver_profile_id)",
        foreign_keys="[DriverPayout.payout_method_id, DriverPayout.driver_profile_id]",
        viewonly=True,
    )
    attempts: Mapped[list["DriverPayoutAttempt"]] = relationship(
        "DriverPayoutAttempt",
        back_populates="payout",
        order_by="DriverPayoutAttempt.attempt_number",
    )

    def transition_to(self, target: PayoutStatus) -> None:
        """Validate and apply a state transition on this `DriverPayout`."""
        validate_payout_transition(self.status, target)
        self.status = target

    __table_args__ = (
        ForeignKeyConstraint(
            ["payout_method_id", "driver_profile_id"],
            ["driver_payout_methods.id", "driver_payout_methods.driver_profile_id"],
            ondelete="RESTRICT",
            name="fk_driver_payouts_method_owner",
        ),
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("amount_paise > 0", name="amount_pos"),
        CheckConstraint("reconcile_attempts >= 0", name="reconcile_attempts_non_neg"),
        UniqueConstraint(
            "driver_profile_id",
            "idempotency_key",
            name="uq_driver_payouts_driver_idempotency",
        ),
        Index(
            "ix_driver_payouts_reconcile_due",
            "status",
            "next_reconcile_at",
            "reconcile_lease_expires_at",
            postgresql_where=text(
                "status IN ('approved', 'processing') AND manual_review_required = false"
            ),
        ),
    )


class DriverPayoutAttempt(Base, UUIDPrimaryKeyMixin):
    """
    Append-only audit record for each payout gateway submission or lookup attempt.
    """

    __tablename__ = "driver_payout_attempts"

    payout_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_payouts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    attempt_number: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    gateway_payout_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    status: Mapped[PaymentAttemptStatus] = mapped_column(
        Enum(
            PaymentAttemptStatus,
            name="payment_attempt_status",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    error_description: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    raw_response_sanitized: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    payout: Mapped["DriverPayout"] = relationship(
        "DriverPayout", back_populates="attempts"
    )

    __table_args__ = (
        CheckConstraint("attempt_number >= 1", name="attempt_number_pos"),
        UniqueConstraint(
            "payout_id",
            "attempt_number",
            name="uq_driver_payout_attempts_payout_num",
        ),
    )


class DriverLedgerEntry(Base, UUIDPrimaryKeyMixin):
    """
    Immutable, append-only signed ledger entry for driver earnings, commissions,
    refund reversals, payout reservations/releases, and admin adjustments.

    Protected at both application level (no update/delete methods) and PostgreSQL
    database level (`BEFORE UPDATE OR DELETE` trigger `prevent_driver_ledger_mutation`).
    """

    __tablename__ = "driver_ledger_entries"

    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    entry_type: Mapped[LedgerEntryType] = mapped_column(
        Enum(
            LedgerEntryType,
            name="ledger_entry_type",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        comment="Signed integer paise (positive=credit, negative=debit, non-zero)",
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
        unique=True,
    )
    trip_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trips.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("payments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    refund_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("refunds.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    payout_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_payouts.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    description: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    calculation_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("amount_paise != 0", name="amount_non_zero"),
        Index(
            "ix_driver_ledger_entries_driver_created",
            "driver_profile_id",
            "created_at",
        ),
    )


class SettlementBatchStatus(str, enum.Enum):
    """Lifecycle states for a persisted admin settlement batch."""

    CREATED = "created"
    PROCESSING = "processing"
    COMPLETED = "completed"
    PARTIALLY_FAILED = "partially_failed"
    FAILED = "failed"


class SettlementBatchItemStatus(str, enum.Enum):
    """Lifecycle states for an individual payout item within a settlement batch."""

    PENDING = "pending"
    PROCESSING = "processing"
    PAID = "paid"
    FAILED = "failed"
    SKIPPED = "skipped"


class SettlementBatch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Persisted admin-triggered settlement batch (`settlement_batches`)."""

    __tablename__ = "settlement_batches"

    batch_reference: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        unique=True,
        index=True,
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
        unique=True,
    )
    provider: Mapped[PayoutProvider] = mapped_column(
        Enum(
            PayoutProvider,
            name="payout_provider",
            create_type=False,
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    status: Mapped[SettlementBatchStatus] = mapped_column(
        Enum(
            SettlementBatchStatus,
            name="settlement_batch_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=SettlementBatchStatus.CREATED,
        server_default=text("'created'"),
        index=True,
    )
    total_payouts_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    succeeded_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    failed_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    total_amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        default="INR",
        server_default=text("'INR'"),
    )
    created_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    notes: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    items: Mapped[list["SettlementBatchItem"]] = relationship(
        "SettlementBatchItem",
        back_populates="batch",
        cascade="all, delete-orphan",
        order_by="SettlementBatchItem.created_at.asc()",
    )

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("total_payouts_count >= 0", name="total_payouts_non_negative"),
        CheckConstraint("succeeded_count >= 0", name="succeeded_non_negative"),
        CheckConstraint("failed_count >= 0", name="failed_non_negative"),
        CheckConstraint("total_amount_paise >= 0", name="total_amount_non_negative"),
        Index(
            "ix_settlement_batches_status_created_at",
            "status",
            "created_at",
        ),
    )


class SettlementBatchItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Individual driver payout membership within a `SettlementBatch`."""

    __tablename__ = "settlement_batch_items"

    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("settlement_batches.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    payout_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_payouts.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
    )
    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    amount_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    item_status: Mapped[SettlementBatchItemStatus] = mapped_column(
        Enum(
            SettlementBatchItemStatus,
            name="settlement_batch_item_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=SettlementBatchItemStatus.PENDING,
        server_default=text("'pending'"),
        index=True,
    )
    error_message: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    batch: Mapped[SettlementBatch] = relationship(
        "SettlementBatch",
        back_populates="items",
    )

    __table_args__ = (
        CheckConstraint("amount_paise > 0", name="amount_positive"),
        Index(
            "ix_settlement_batch_items_batch_status",
            "batch_id",
            "item_status",
        ),
    )


class ReconciliationRunType(str, enum.Enum):
    """Trigger source for a cross-system financial reconciliation sweep."""

    MANUAL = "manual"
    SCHEDULED = "scheduled"
    CLI = "cli"


class ReconciliationRunStatus(str, enum.Enum):
    """Lifecycle status of a persisted `FinancialReconciliationRun`."""

    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class DiscrepancySeverity(str, enum.Enum):
    """Operational severity assigned to a detected financial discrepancy."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class DiscrepancyStatus(str, enum.Enum):
    """Lifecycle status of a `FinancialDiscrepancy`."""

    OPEN = "open"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class DiscrepancyCode(str, enum.Enum):
    """Canonical cross-system financial discrepancy codes (Phase 6A)."""

    COMPLETED_TRIP_MISSING_PAYMENT = "completed_trip_missing_payment"
    PAYMENT_FARE_AMOUNT_MISMATCH = "payment_fare_amount_mismatch"
    REFUND_TOTAL_EXCEEDS_CAPTURED = "refund_total_exceeds_captured"
    MISSING_TRIP_EARNING_ENTRY = "missing_trip_earning_entry"
    MISSING_REFUND_REVERSAL_ENTRY = "missing_refund_reversal_entry"
    DRIVER_BALANCE_DRIFT = "driver_balance_drift"
    STUCK_MANUAL_REVIEW_ITEM = "stuck_manual_review_item"
    EXHAUSTED_WEBHOOK_EVENT = "exhausted_webhook_event"
    CANCELLATION_CHARGE_MISMATCH = "cancellation_charge_mismatch"


class FinancialReconciliationRun(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Persisted record of a non-dry-run cross-system reconciliation sweep."""

    __tablename__ = "financial_reconciliation_runs"

    run_type: Mapped[ReconciliationRunType] = mapped_column(
        Enum(
            ReconciliationRunType,
            name="reconciliation_run_type",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
    )
    status: Mapped[ReconciliationRunStatus] = mapped_column(
        Enum(
            ReconciliationRunStatus,
            name="reconciliation_run_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=ReconciliationRunStatus.RUNNING,
        server_default=text("'running'"),
        index=True,
    )
    triggered_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    lookback_hours: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    batch_size: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    summary_counts: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    error_description: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint("lookback_hours >= 1", name="lookback_hours_pos"),
        CheckConstraint("batch_size >= 1", name="batch_size_pos"),
        Index("ix_fin_recon_runs_started_at", "started_at"),
    )


class FinancialDiscrepancy(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Persistent financial discrepancy record.
    At most one `OPEN` discrepancy may exist per `dedupe_key` (enforced via
    partial unique index `uq_fin_discrepancies_open_dedupe`), while resolved
    and dismissed historical rows remain immutable and allow future recurrences.
    """

    __tablename__ = "financial_discrepancies"

    discrepancy_code: Mapped[DiscrepancyCode] = mapped_column(
        Enum(
            DiscrepancyCode,
            name="discrepancy_code",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    severity: Mapped[DiscrepancySeverity] = mapped_column(
        Enum(
            DiscrepancySeverity,
            name="discrepancy_severity",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        index=True,
    )
    status: Mapped[DiscrepancyStatus] = mapped_column(
        Enum(
            DiscrepancyStatus,
            name="discrepancy_status",
            values_callable=lambda obj: [e.value for e in obj],
        ),
        nullable=False,
        default=DiscrepancyStatus.OPEN,
        server_default=text("'open'"),
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    entity_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    dedupe_key: Mapped[str] = mapped_column(
        String(192),
        nullable=False,
    )
    occurrence_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    first_detected_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("financial_reconciliation_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    last_detected_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("financial_reconciliation_runs.id", ondelete="RESTRICT"),
        nullable=False,
    )
    expected_amount_paise: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    actual_amount_paise: Mapped[int | None] = mapped_column(
        BigInteger,
        nullable=True,
    )
    currency: Mapped[str | None] = mapped_column(
        String(3),
        nullable=True,
    )
    details_sanitized: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )
    resolved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=True,
    )
    resolution_action: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    resolution_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    resolution_idempotency_key: Mapped[str | None] = mapped_column(
        String(160),
        nullable=True,
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint("occurrence_count >= 1", name="occurrence_count_pos"),
        CheckConstraint(
            "currency IS NULL OR char_length(currency) = 3",
            name="currency_len",
        ),
        Index(
            "uq_fin_discrepancies_open_dedupe",
            "dedupe_key",
            unique=True,
            postgresql_where=text("status = 'open'"),
        ),
        Index(
            "ix_fin_discrepancies_status_severity",
            "status",
            "severity",
        ),
        Index(
            "ix_fin_discrepancies_entity",
            "entity_type",
            "entity_id",
        ),
    )


class FinancialReconciliationRunFinding(Base, UUIDPrimaryKeyMixin):
    """
    Association linking each `FinancialReconciliationRun` to every
    `FinancialDiscrepancy` it observed.
    """

    __tablename__ = "financial_reconciliation_run_findings"

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("financial_reconciliation_runs.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    discrepancy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("financial_discrepancies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    details_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "discrepancy_id",
            name="uq_fin_run_findings_run_disc",
        ),
    )


class FinancialAuditLog(Base, UUIDPrimaryKeyMixin):
    """
    Append-only administrative financial audit log (Phase 6A/6B).
    Protected against UPDATE/DELETE by PostgreSQL trigger `trg_financial_audit_logs_immutable`.
    """

    __tablename__ = "financial_audit_logs"

    admin_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )
    entity_type: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    entity_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    discrepancy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("financial_discrepancies.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(160),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
    )
    before_state: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    after_state: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    __table_args__ = (
        CheckConstraint(
            "char_length(btrim(reason)) >= 10",
            name="reason_min_len",
        ),
        UniqueConstraint(
            "action",
            "entity_id",
            "idempotency_key",
            name="uq_fin_audit_logs_action_entity_idem",
        ),
        Index(
            "ix_fin_audit_logs_entity",
            "entity_type",
            "entity_id",
        ),
    )
