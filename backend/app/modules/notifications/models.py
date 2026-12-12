"""
RideFlow — Notifications Domain Models (Milestone 11, Checkpoint 11A)

Defines:
- NotificationCategory, NotificationPriority, NotificationChannel,
  NotificationDeliveryStatus, NotificationAttemptEventType, NotificationOutboxStatus
- Notification: durable PostgreSQL inbox & outbox record
- NotificationOutboxEvent: durable WebSocket Redis Pub/Sub outbox
- NotificationDelivery: per-channel delivery tracking & lease-claimed worker queue
- NotificationDeliveryAttempt: strictly immutable append-only attempt events
- NotificationPreference: per-user channel/category preferences
"""

from datetime import datetime
import enum
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.modules.users.models import UserRole

if TYPE_CHECKING:
    from app.modules.users.models import User


class NotificationCategory(str, enum.Enum):
    """High-level notification domain categories."""

    TRIP = "trip"
    DISPATCH = "dispatch"
    PAYMENT = "payment"
    PAYOUT = "payout"
    ADMIN_ALERT = "admin_alert"


class NotificationPriority(str, enum.Enum):
    """Notification delivery priority levels."""

    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class NotificationChannel(str, enum.Enum):
    """Durable notification delivery channels tracked in notification_deliveries."""

    IN_APP = "in_app"
    EMAIL = "email"


class NotificationDeliveryStatus(str, enum.Enum):
    """Lifecycle states for NotificationDelivery."""

    PENDING = "pending"
    PROCESSING = "processing"
    SENT = "sent"
    FAILED = "failed"
    UNCERTAIN_MANUAL_REVIEW = "uncertain_manual_review"
    DEAD_LETTER = "dead_letter"
    SKIPPED = "skipped"


class NotificationAttemptEventType(str, enum.Enum):
    """Immutable append-only attempt event types."""

    INITIATED = "initiated"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNCERTAIN = "uncertain"


class NotificationOutboxStatus(str, enum.Enum):
    """Lifecycle states for NotificationOutboxEvent (WebSocket Redis Pub/Sub relay)."""

    PENDING = "pending"
    PROCESSING = "processing"
    PUBLISHED = "published"
    FAILED = "failed"
    DEAD_LETTER = "dead_letter"


def _enum_values(enum_cls: type[enum.Enum]) -> list[str]:
    return [str(member.value) for member in enum_cls]


class Notification(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Authoritative PostgreSQL notification inbox & transactional outbox parent."""

    __tablename__ = "notifications"

    recipient_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    recipient_role: Mapped[UserRole] = mapped_column(
        Enum(
            UserRole,
            name="user_role",
            values_callable=_enum_values,
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    category: Mapped[NotificationCategory] = mapped_column(
        Enum(
            NotificationCategory,
            name="notification_category",
            values_callable=_enum_values,
            native_enum=True,
        ),
        nullable=False,
        index=True,
    )
    priority: Mapped[NotificationPriority] = mapped_column(
        Enum(
            NotificationPriority,
            name="notification_priority",
            values_callable=_enum_values,
            native_enum=True,
        ),
        default=NotificationPriority.NORMAL,
        server_default=text("'normal'"),
        nullable=False,
    )
    is_mandatory: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        default=dict,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )
    source_entity_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    source_entity_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    recipient: Mapped["User"] = relationship("User", foreign_keys=[recipient_user_id])
    outbox_event: Mapped["NotificationOutboxEvent | None"] = relationship(
        "NotificationOutboxEvent",
        back_populates="notification",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    deliveries: Mapped[list["NotificationDelivery"]] = relationship(
        "NotificationDelivery",
        back_populates="notification",
    )

    __table_args__ = (
        UniqueConstraint(
            "recipient_user_id",
            "idempotency_key",
            name="uq_notifications_recipient_idem",
        ),
        Index(
            "ix_notifications_inbox",
            "recipient_user_id",
            "read_at",
            "created_at",
        ),
        Index(
            "ix_notifications_purge",
            "expires_at",
            postgresql_where=text("expires_at IS NOT NULL"),
        ),
    )


class NotificationOutboxEvent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Durable PostgreSQL outbox for WebSocket Redis Pub/Sub publication."""

    __tablename__ = "notification_outbox_events"

    notification_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notifications.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    channel_name: Mapped[str] = mapped_column(String(120), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[NotificationOutboxStatus] = mapped_column(
        Enum(
            NotificationOutboxStatus,
            name="notification_outbox_status",
            values_callable=_enum_values,
            native_enum=True,
        ),
        default=NotificationOutboxStatus.PENDING,
        server_default=text("'pending'"),
        nullable=False,
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        default=6,
        server_default=text("6"),
        nullable=False,
    )
    next_retry_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)

    notification: Mapped["Notification"] = relationship(
        "Notification",
        back_populates="outbox_event",
    )

    __table_args__ = (
        CheckConstraint("attempt_count >= 0", name="attempt_count_non_neg"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_pos"),
        Index(
            "ix_notification_outbox_claim",
            "status",
            "next_retry_at",
            postgresql_where=text("status IN ('pending', 'failed', 'processing')"),
        ),
    )


class NotificationDelivery(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Per-channel delivery state & lease-claimed worker queue (`in_app`, `email`)."""

    __tablename__ = "notification_deliveries"

    notification_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notifications.id", ondelete="RESTRICT"),
        nullable=False,
    )
    channel: Mapped[NotificationChannel] = mapped_column(
        Enum(
            NotificationChannel,
            name="notification_channel",
            values_callable=_enum_values,
            native_enum=True,
        ),
        nullable=False,
    )
    status: Mapped[NotificationDeliveryStatus] = mapped_column(
        Enum(
            NotificationDeliveryStatus,
            name="notification_delivery_status",
            values_callable=_enum_values,
            native_enum=True,
        ),
        nullable=False,
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        default=5,
        server_default=text("5"),
        nullable=False,
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    provider_message_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    notification: Mapped["Notification"] = relationship(
        "Notification",
        back_populates="deliveries",
    )
    attempts: Mapped[list["NotificationDeliveryAttempt"]] = relationship(
        "NotificationDeliveryAttempt",
        back_populates="delivery",
    )

    __table_args__ = (
        UniqueConstraint(
            "notification_id",
            "channel",
            name="uq_notification_deliveries_notif_channel",
        ),
        CheckConstraint("attempt_count >= 0", name="attempt_count_non_neg"),
        CheckConstraint("max_attempts >= 1", name="max_attempts_pos"),
        Index(
            "ix_notification_deliveries_claim",
            "channel",
            "status",
            "next_retry_at",
            postgresql_where=text("status IN ('pending', 'failed', 'processing')"),
        ),
    )


class NotificationDeliveryAttempt(Base, UUIDPrimaryKeyMixin):
    """Strictly immutable append-only external delivery attempt events."""

    __tablename__ = "notification_delivery_attempts"

    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notification_deliveries.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    notification_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
    )
    notification_category: Mapped[NotificationCategory] = mapped_column(
        Enum(
            NotificationCategory,
            name="notification_category",
            values_callable=_enum_values,
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
        index=True,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[NotificationAttemptEventType] = mapped_column(
        Enum(
            NotificationAttemptEventType,
            name="notification_attempt_event_type",
            values_callable=_enum_values,
            native_enum=True,
        ),
        nullable=False,
    )
    lease_token: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_name: Mapped[str] = mapped_column(String(40), nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )

    delivery: Mapped["NotificationDelivery"] = relationship(
        "NotificationDelivery",
        back_populates="attempts",
    )

    __table_args__ = (
        CheckConstraint("attempt_number >= 1", name="attempt_number_pos"),
        UniqueConstraint(
            "delivery_id",
            "attempt_number",
            "event_type",
            name="uq_delivery_attempt_event",
        ),
    )


class NotificationPreference(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Per-user opt-in/opt-out notification preference by category & channel."""

    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    category: Mapped[NotificationCategory] = mapped_column(
        Enum(
            NotificationCategory,
            name="notification_category",
            values_callable=_enum_values,
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
    )
    channel: Mapped[NotificationChannel] = mapped_column(
        Enum(
            NotificationChannel,
            name="notification_channel",
            values_callable=_enum_values,
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    user: Mapped["User"] = relationship("User", foreign_keys=[user_id])

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "category",
            "channel",
            name="uq_notification_pref_user_cat_chan",
        ),
    )
