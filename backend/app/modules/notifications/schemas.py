"""
RideFlow — Notifications Pydantic v2 Schemas (Milestone 11, Checkpoint 11A)
"""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.modules.notifications.models import (
    NotificationAttemptEventType,
    NotificationCategory,
    NotificationChannel,
    NotificationDeliveryStatus,
    NotificationOutboxStatus,
    NotificationPriority,
)
from app.modules.users.models import UserRole


class NotificationRead(BaseModel):
    """Serialized notification record returned to the owning recipient."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    recipient_user_id: uuid.UUID
    recipient_role: UserRole
    event_type: str
    category: NotificationCategory
    priority: NotificationPriority
    is_mandatory: bool
    title: str
    body: str
    data: dict[str, Any]
    source_entity_type: str | None = None
    source_entity_id: str | None = None
    read_at: datetime | None = None
    archived_at: datetime | None = None
    expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class NotificationPage(BaseModel):
    """Paginated notification inbox response."""

    total: int
    unread_count: int
    limit: int
    offset: int
    items: list[NotificationRead]


class UnreadCountResponse(BaseModel):
    """Unread notification counter."""

    unread_count: int


class MarkAllReadResponse(BaseModel):
    """Result of marking all unread notifications as read."""

    updated_count: int


class NotificationPreferenceRead(BaseModel):
    """Serialized user preference for a category/channel pair."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    user_id: uuid.UUID
    category: NotificationCategory
    channel: NotificationChannel
    enabled: bool
    created_at: datetime
    updated_at: datetime


class NotificationEffectivePreferenceRead(BaseModel):
    """Effective per-user preference with default and lock metadata."""

    category: NotificationCategory
    channel: NotificationChannel
    enabled: bool
    is_locked: bool
    is_default: bool


class NotificationPreferenceUpdateItem(BaseModel):
    """Single preference toggle."""

    model_config = ConfigDict(extra="forbid")

    category: NotificationCategory
    channel: NotificationChannel
    enabled: bool


class NotificationPreferencesUpdateRequest(BaseModel):
    """Batch preference update request."""

    model_config = ConfigDict(extra="forbid")

    preferences: list[NotificationPreferenceUpdateItem] = Field(min_length=1, max_length=20)


class NotificationOutboxEventRead(BaseModel):
    """Serialized WebSocket outbox event for admin inspection."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    notification_id: uuid.UUID
    recipient_user_id: uuid.UUID
    channel_name: str
    status: NotificationOutboxStatus
    attempt_count: int
    max_attempts: int
    next_retry_at: datetime
    published_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class NotificationDeliveryAttemptRead(BaseModel):
    """Immutable delivery attempt event record."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    delivery_id: uuid.UUID
    notification_id: uuid.UUID
    notification_category: NotificationCategory
    attempt_number: int
    event_type: NotificationAttemptEventType
    lease_token: uuid.UUID
    provider_name: str
    provider_message_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime


class NotificationDeliveryRead(BaseModel):
    """Serialized channel delivery record for admin inspection."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    notification_id: uuid.UUID
    channel: NotificationChannel
    status: NotificationDeliveryStatus
    attempt_count: int
    max_attempts: int
    next_retry_at: datetime | None = None
    provider_name: str | None = None
    provider_message_id: str | None = None
    last_error: str | None = None
    sent_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AdminWorkerRunRequest(BaseModel):
    """Bounded admin trigger for notification outbox/email/retention worker."""

    model_config = ConfigDict(extra="forbid")

    batch_size: int = Field(default=50, ge=1, le=200)
    dry_run: bool = False
    purge_expired: bool = False


class AdminWorkerRunResponse(BaseModel):
    """Summary of a bounded worker execution."""

    outbox_published: int = 0
    outbox_failed: int = 0
    outbox_dead_letter: int = 0
    email_sent: int = 0
    email_failed: int = 0
    email_uncertain_manual_review: int = 0
    email_dead_letter: int = 0
    purged_notifications: int = 0
    dry_run: bool = False


class AdminDeliveryAttemptRead(BaseModel):
    """Read-only attempt history record (omits internal lease_token)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    delivery_id: uuid.UUID
    notification_id: uuid.UUID
    notification_category: NotificationCategory
    attempt_number: int
    event_type: NotificationAttemptEventType
    provider_name: str
    provider_message_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime


class AdminDeliverySummaryRead(BaseModel):
    """Admin delivery list item (omits lease tokens, credentials, and raw payloads)."""

    id: uuid.UUID
    notification_id: uuid.UUID
    recipient_user_id: uuid.UUID
    category: NotificationCategory
    channel: NotificationChannel
    status: NotificationDeliveryStatus
    attempt_count: int
    max_attempts: int
    next_retry_at: datetime | None = None
    provider_name: str | None = None
    provider_message_id: str | None = None
    last_error: str | None = None
    sent_at: datetime | None = None
    is_leased: bool
    lease_expires_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class AdminDeliveryPage(BaseModel):
    """Paginated admin delivery listing."""

    total: int
    limit: int
    offset: int
    items: list[AdminDeliverySummaryRead]


class AdminDeliveryDetailRead(AdminDeliverySummaryRead):
    """Detailed admin view of a single delivery with chronological attempt history."""

    attempts: list[AdminDeliveryAttemptRead]


class AdminDeliveryAttemptPage(BaseModel):
    """Paginated admin attempt history listing."""

    total: int
    limit: int
    offset: int
    items: list[AdminDeliveryAttemptRead]


class AdminDeliverySummaryStats(BaseModel):
    """SQL-aggregated operational summary of deliveries within `lookback_hours`."""

    lookback_hours: int
    total: int
    by_status: dict[str, int]
    by_channel: dict[str, int]
    by_category: dict[str, int]


class AdminDeliveryRetryRequest(BaseModel):
    """Admin manual retry request for an eligible failed/dead-letter delivery."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=10, max_length=500)
    allow_dead_letter_override: bool = False


class AdminUncertainResolveRequest(BaseModel):
    """Admin manual resolution for an UNCERTAIN_MANUAL_REVIEW delivery."""

    model_config = ConfigDict(extra="forbid")

    resolution: Literal[
        "confirmed_delivered",
        "confirmed_not_delivered",
        "unable_to_determine",
    ]
    reason: str = Field(min_length=10, max_length=500)
    provider_message_id: str | None = Field(default=None, max_length=160)


class AdminDeliveryActionResponse(BaseModel):
    """Result of an audited admin retry or uncertain-delivery resolution."""

    delivery_id: uuid.UUID
    previous_status: NotificationDeliveryStatus
    new_status: NotificationDeliveryStatus
    attempt_count: int
    max_attempts: int
    next_retry_at: datetime | None = None
    idempotent_replay: bool = False
    audit_log_id: uuid.UUID
