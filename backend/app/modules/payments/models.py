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

from datetime import datetime
import enum
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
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
    from app.modules.trips.models import Trip
    from app.modules.users.models import User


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
