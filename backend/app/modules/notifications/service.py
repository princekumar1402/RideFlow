"""
RideFlow — Notifications Service (Milestone 11, Checkpoint 11B)

Provides:
- `enqueue_in_tx(...)`: Atomic transactional outbox enqueue inside caller's DB tx
- `enqueue_for_admins_in_tx(...)`: Active admin fan-out inside caller's DB tx
- User inbox queries, read/unread state management, and preference management
"""

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.notifications.models import (
    NotificationCategory,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
    NotificationOutboxStatus,
)
from app.modules.notifications.repository import NotificationRepository
from app.modules.notifications.schemas import (
    MarkAllReadResponse,
    NotificationEffectivePreferenceRead,
    NotificationPage,
    NotificationPreferenceRead,
    NotificationPreferencesUpdateRequest,
    NotificationRead,
    UnreadCountResponse,
)
from app.modules.notifications.templates import (
    is_preference_locked,
    render_notification,
)
from app.modules.users.models import User, UserRole
from app.modules.users.repository import UserRepository


class NotificationError(Exception):
    """Base domain exception for notifications."""


class NotificationNotFoundError(NotificationError):
    """Raised when a notification does not exist or is not owned by the caller."""


class NotificationTemplateError(NotificationError):
    """Raised when an unknown or invalid notification template is requested."""


class NotificationPreferenceLockedError(NotificationError):
    """Raised when attempting to disable a mandatory notification channel/category."""


class NotificationValidationError(NotificationError):
    """Raised on invalid notification input parameters."""


@dataclass(frozen=True, slots=True)
class EnqueueResult:
    """Result returned by `NotificationService.enqueue_in_tx`."""

    notification_id: uuid.UUID | None
    created: bool
    recipient_user_id: uuid.UUID
    event_type: str
    outbox_event_id: uuid.UUID | None = None
    email_delivery_id: uuid.UUID | None = None
    channels_queued: list[NotificationChannel] = field(default_factory=list)


class NotificationService:
    """Core service for transactional notification enqueue, inbox, and preferences."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = NotificationRepository(session)
        self.user_repo = UserRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def enqueue_in_tx(
        self,
        *,
        recipient_user_id: uuid.UUID,
        recipient_role: UserRole,
        event_type: str,
        idempotency_key: str,
        context: dict[str, Any] | None = None,
        source_entity_type: str | None = None,
        source_entity_id: str | None = None,
        email_only: bool = False,
    ) -> EnqueueResult:
        """
        Atomically insert `Notification`, `NotificationDelivery` rows (`in_app` and
        `email`), and `NotificationOutboxEvent` inside the caller's active transaction.

        Never starts/commits an independent transaction and never invokes Redis
        or external email providers.
        """
        cleaned_key = idempotency_key.strip()
        if not cleaned_key or len(cleaned_key) > 160:
            raise NotificationValidationError(
                "idempotency_key must be between 1 and 160 characters."
            )

        try:
            spec, title, body, sanitized_data = render_notification(event_type, context)
        except KeyError as exc:
            raise NotificationTemplateError(str(exc)) from exc

        inserted_id = await self.repo.insert_notification_on_conflict_do_nothing(
            recipient_user_id=recipient_user_id,
            recipient_role=recipient_role,
            event_type=spec.event_type,
            category=spec.category,
            priority=spec.priority,
            is_mandatory=spec.is_mandatory,
            title=title,
            body=body,
            data=sanitized_data,
            source_entity_type=source_entity_type,
            source_entity_id=source_entity_id,
            idempotency_key=cleaned_key,
        )
        if inserted_id is None:
            return EnqueueResult(
                notification_id=None,
                created=False,
                recipient_user_id=recipient_user_id,
                event_type=spec.event_type,
            )

        pg_now = await self.repo.get_db_now()
        deliveries: list[NotificationDelivery] = []
        queued_channels: list[NotificationChannel] = []
        if not email_only:
            deliveries.append(
                NotificationDelivery(
                    notification_id=inserted_id,
                    channel=NotificationChannel.IN_APP,
                    status=NotificationDeliveryStatus.SENT,
                    max_attempts=1,
                    sent_at=pg_now,
                )
            )
            queued_channels.append(NotificationChannel.IN_APP)

        # Determine email channel eligibility (mandatory_channels overrides user opt-out)
        email_mandatory = NotificationChannel.EMAIL in spec.mandatory_channels
        if email_mandatory:
            email_enabled = True
        else:
            pref = await self.repo.get_preference(
                recipient_user_id, spec.category, NotificationChannel.EMAIL
            )
            email_enabled = pref.enabled if pref is not None else spec.default_email

        email_delivery: NotificationDelivery | None = None
        if email_enabled:
            email_delivery = NotificationDelivery(
                notification_id=inserted_id,
                channel=NotificationChannel.EMAIL,
                status=NotificationDeliveryStatus.PENDING,
                max_attempts=settings.NOTIFICATION_EMAIL_MAX_ATTEMPTS,
                next_retry_at=pg_now,
                provider_name=settings.NOTIFICATION_EMAIL_PROVIDER,
            )
            deliveries.append(email_delivery)
            queued_channels.append(NotificationChannel.EMAIL)
        elif spec.default_email or spec.is_mandatory:
            deliveries.append(
                NotificationDelivery(
                    notification_id=inserted_id,
                    channel=NotificationChannel.EMAIL,
                    status=NotificationDeliveryStatus.SKIPPED,
                    max_attempts=settings.NOTIFICATION_EMAIL_MAX_ATTEMPTS,
                    provider_name=settings.NOTIFICATION_EMAIL_PROVIDER,
                )
            )

        await self.repo.create_deliveries(deliveries)

        outbox_event_id: uuid.UUID | None = None
        if not email_only:
            outbox_event = NotificationOutboxEvent(
                notification_id=inserted_id,
                recipient_user_id=recipient_user_id,
                channel_name=f"user:notifications:{recipient_user_id}",
                payload={
                    "version": "1.0",
                    "type": "notification",
                    "notification_id": str(inserted_id),
                    "event_type": spec.event_type,
                    "category": spec.category.value,
                    "priority": spec.priority.value,
                    "title": title,
                    "body": body,
                    "data": sanitized_data,
                    "created_at": pg_now.isoformat(),
                },
                status=NotificationOutboxStatus.PENDING,
                max_attempts=settings.NOTIFICATION_WS_OUTBOX_MAX_ATTEMPTS,
                next_retry_at=pg_now,
            )
            await self.repo.create_outbox_event(outbox_event)
            outbox_event_id = outbox_event.id

        return EnqueueResult(
            notification_id=inserted_id,
            created=True,
            recipient_user_id=recipient_user_id,
            event_type=spec.event_type,
            outbox_event_id=outbox_event_id,
            email_delivery_id=email_delivery.id if email_delivery is not None else None,
            channels_queued=queued_channels,
        )

    async def enqueue_for_admins_in_tx(
        self,
        *,
        event_type: str,
        idempotency_key: str,
        context: dict[str, Any] | None = None,
        source_entity_type: str | None = None,
        source_entity_id: str | None = None,
    ) -> list[EnqueueResult]:
        """Fan out an administrative alert inside the caller's active transaction."""
        admin_ids = await self.user_repo.list_active_admin_ids()
        results: list[EnqueueResult] = []
        for admin_id in admin_ids:
            res = await self.enqueue_in_tx(
                recipient_user_id=admin_id,
                recipient_role=UserRole.ADMIN,
                event_type=event_type,
                idempotency_key=idempotency_key,
                context=context,
                source_entity_type=source_entity_type,
                source_entity_id=source_entity_id,
            )
            results.append(res)
        return results

    async def list_my_notifications(
        self,
        *,
        current_user: User,
        unread_only: bool = False,
        category: NotificationCategory | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> NotificationPage:
        """Return paginated notifications strictly owned by `current_user`."""
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        items, total, unread_count = await self.repo.list_for_recipient(
            current_user.id,
            unread_only=unread_only,
            category=category,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        return NotificationPage(
            total=total,
            unread_count=unread_count,
            limit=bounded_limit,
            offset=bounded_offset,
            items=[NotificationRead.model_validate(item) for item in items],
        )

    async def get_unread_count(self, *, current_user: User) -> UnreadCountResponse:
        """Return unread notification count for `current_user`."""
        count = await self.repo.count_unread_for_recipient(current_user.id)
        return UnreadCountResponse(unread_count=count)

    async def mark_as_read(
        self,
        *,
        current_user: User,
        notification_id: uuid.UUID,
    ) -> NotificationRead:
        """Mark a single owned notification as read."""
        async with self._transaction():
            pg_now = await self.repo.get_db_now()
            notif = await self.repo.mark_read_for_recipient(
                notification_id, current_user.id, pg_now
            )
            if notif is None:
                raise NotificationNotFoundError(
                    f"Notification '{notification_id}' not found."
                )
            return NotificationRead.model_validate(notif)

    async def mark_all_as_read(
        self,
        *,
        current_user: User,
        category: NotificationCategory | None = None,
    ) -> MarkAllReadResponse:
        """Mark all unread notifications owned by `current_user` as read."""
        async with self._transaction():
            pg_now = await self.repo.get_db_now()
            updated = await self.repo.mark_all_read_for_recipient(
                current_user.id, pg_now, category=category
            )
            return MarkAllReadResponse(updated_count=updated)

    async def get_preferences(
        self, *, current_user: User
    ) -> list[NotificationPreferenceRead]:
        """Return persisted notification preferences for `current_user`."""
        prefs = await self.repo.list_preferences_for_user(current_user.id)
        return [NotificationPreferenceRead.model_validate(p) for p in prefs]

    async def get_effective_preferences(
        self, *, current_user: User
    ) -> list[NotificationEffectivePreferenceRead]:
        """
        Return all category/channel preference pairs for `current_user`,
        applying default behavior where no persisted row exists.
        """
        persisted = {
            (p.category, p.channel): p
            for p in await self.repo.list_preferences_for_user(current_user.id)
        }
        effective: list[NotificationEffectivePreferenceRead] = []
        for category in NotificationCategory:
            for channel in NotificationChannel:
                locked = is_preference_locked(category, channel)
                row = persisted.get((category, channel))
                if locked:
                    enabled = True
                elif row is not None:
                    enabled = row.enabled
                else:
                    enabled = False
                effective.append(
                    NotificationEffectivePreferenceRead(
                        category=category,
                        channel=channel,
                        enabled=enabled,
                        is_locked=locked,
                        is_default=row is None,
                    )
                )
        return effective

    async def update_preferences(
        self,
        *,
        current_user: User,
        payload: NotificationPreferencesUpdateRequest,
    ) -> list[NotificationPreferenceRead]:
        """
        Update user notification preferences while rejecting attempts to disable
        locked category/channel combinations.
        """
        for item in payload.preferences:
            if not item.enabled and is_preference_locked(item.category, item.channel):
                raise NotificationPreferenceLockedError(
                    f"Preference for category '{item.category.value}' and channel '{item.channel.value}' cannot be disabled."
                )

        async with self._transaction():
            for item in payload.preferences:
                await self.repo.upsert_preference(
                    current_user.id, item.category, item.channel, item.enabled
                )
            prefs = await self.repo.list_preferences_for_user(current_user.id)
            return [NotificationPreferenceRead.model_validate(p) for p in prefs]
