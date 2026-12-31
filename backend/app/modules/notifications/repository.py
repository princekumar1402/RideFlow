"""
RideFlow — Notifications Repository (Milestone 11, Checkpoint 11B)

Encapsulates async PostgreSQL persistence for:
- Notification (inbox + idempotent outbox parent)
- NotificationOutboxEvent (durable WebSocket publication outbox)
- NotificationDelivery (per-channel delivery records)
- NotificationDeliveryAttempt (read-only audit inspection)
- NotificationPreference (per-user category/channel preferences)
"""

from datetime import datetime, timedelta
from typing import Any
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.notifications.auth_email import AUTH_EMAIL_EVENT_TYPES
from app.modules.notifications.models import (
    Notification,
    NotificationCategory,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
    NotificationOutboxStatus,
    NotificationPreference,
    NotificationPriority,
)
from app.modules.users.models import UserRole


class NotificationRepository:
    """Data-access layer for M11 notifications."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_db_now(self) -> datetime:
        """Return authoritative PostgreSQL CURRENT_TIMESTAMP."""
        result = await self.session.execute(select(func.current_timestamp()))
        return result.scalar_one()

    async def insert_notification_on_conflict_do_nothing(
        self,
        *,
        recipient_user_id: uuid.UUID,
        recipient_role: UserRole,
        event_type: str,
        category: NotificationCategory,
        priority: NotificationPriority,
        is_mandatory: bool,
        title: str,
        body: str,
        data: dict[str, Any],
        source_entity_type: str | None,
        source_entity_id: str | None,
        idempotency_key: str,
    ) -> uuid.UUID | None:
        """
        Atomically insert a Notification row using `ON CONFLICT DO NOTHING`
        on `(recipient_user_id, idempotency_key)`.

        Returns the newly created `Notification.id`, or `None` if an identical
        `(recipient_user_id, idempotency_key)` row already exists.
        """
        stmt = (
            pg_insert(Notification)
            .values(
                recipient_user_id=recipient_user_id,
                recipient_role=recipient_role,
                event_type=event_type,
                category=category,
                priority=priority,
                is_mandatory=is_mandatory,
                title=title,
                body=body,
                data=data,
                source_entity_type=source_entity_type,
                source_entity_id=source_entity_id,
                idempotency_key=idempotency_key,
            )
            .on_conflict_do_nothing(
                index_elements=["recipient_user_id", "idempotency_key"]
            )
            .returning(Notification.id)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create_deliveries(
        self, deliveries: list[NotificationDelivery]
    ) -> list[NotificationDelivery]:
        """Persist channel delivery rows within the active transaction."""
        if not deliveries:
            return []
        self.session.add_all(deliveries)
        await self.session.flush()
        return deliveries

    async def create_outbox_event(
        self, outbox_event: NotificationOutboxEvent
    ) -> NotificationOutboxEvent:
        """Persist a WebSocket outbox event within the active transaction."""
        self.session.add(outbox_event)
        await self.session.flush()
        return outbox_event

    async def get_by_id_for_recipient(
        self,
        notification_id: uuid.UUID,
        recipient_user_id: uuid.UUID,
    ) -> Notification | None:
        """Fetch a notification strictly scoped to `recipient_user_id`."""
        stmt = select(Notification).where(
            Notification.id == notification_id,
            Notification.recipient_user_id == recipient_user_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_recipient_and_idempotency(
        self,
        recipient_user_id: uuid.UUID,
        idempotency_key: str,
    ) -> Notification | None:
        """Fetch a notification by `(recipient_user_id, idempotency_key)`."""
        stmt = select(Notification).where(
            Notification.recipient_user_id == recipient_user_id,
            Notification.idempotency_key == idempotency_key,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def count_unread_for_recipient(self, recipient_user_id: uuid.UUID) -> int:
        """Return total unread notification count for `recipient_user_id`."""
        stmt = select(func.count(Notification.id)).where(
            Notification.recipient_user_id == recipient_user_id,
            Notification.read_at.is_(None),
            Notification.event_type.notin_(AUTH_EMAIL_EVENT_TYPES),
        )
        result = await self.session.execute(stmt)
        return int(result.scalar_one())

    async def list_for_recipient(
        self,
        recipient_user_id: uuid.UUID,
        *,
        unread_only: bool = False,
        category: NotificationCategory | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Notification], int, int]:
        """Return `(items, total, unread_count)` strictly scoped to `recipient_user_id`."""
        filters = [
            Notification.recipient_user_id == recipient_user_id,
            Notification.event_type.notin_(AUTH_EMAIL_EVENT_TYPES),
        ]
        if unread_only:
            filters.append(Notification.read_at.is_(None))
        if category is not None:
            filters.append(Notification.category == category)

        total_stmt = select(func.count(Notification.id)).where(*filters)
        total = int((await self.session.execute(total_stmt)).scalar_one())
        unread_count = await self.count_unread_for_recipient(recipient_user_id)

        items_stmt = (
            select(Notification)
            .where(*filters)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(items_stmt)).scalars().all())
        return items, total, unread_count

    async def mark_read_for_recipient(
        self,
        notification_id: uuid.UUID,
        recipient_user_id: uuid.UUID,
        read_at: datetime,
    ) -> Notification | None:
        """
        Mark a single notification as read if owned by `recipient_user_id`.
        Idempotent: preserves existing `read_at` if already read.
        """
        stmt = (
            select(Notification)
            .where(
                Notification.id == notification_id,
                Notification.recipient_user_id == recipient_user_id,
                Notification.event_type.notin_(AUTH_EMAIL_EVENT_TYPES),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        notif = (await self.session.execute(stmt)).scalar_one_or_none()
        if notif is None:
            return None
        if notif.read_at is None:
            notif.read_at = read_at
            if notif.category in {
                NotificationCategory.TRIP,
                NotificationCategory.DISPATCH,
            }:
                notif.expires_at = read_at + timedelta(
                    days=settings.NOTIFICATION_RETENTION_DAYS
                )
            await self.session.flush()
        return notif

    async def mark_all_read_for_recipient(
        self,
        recipient_user_id: uuid.UUID,
        read_at: datetime,
        *,
        category: NotificationCategory | None = None,
    ) -> int:
        """Mark all unread notifications as read for `recipient_user_id`."""
        base_filters = [
            Notification.recipient_user_id == recipient_user_id,
            Notification.read_at.is_(None),
            Notification.event_type.notin_(AUTH_EMAIL_EVENT_TYPES),
        ]
        if category is not None:
            base_filters.append(Notification.category == category)

        std_expiry = read_at + timedelta(days=settings.NOTIFICATION_RETENTION_DAYS)
        std_stmt = (
            update(Notification)
            .where(
                *base_filters,
                Notification.category.in_(
                    [NotificationCategory.TRIP, NotificationCategory.DISPATCH]
                ),
            )
            .values(read_at=read_at, expires_at=std_expiry, updated_at=read_at)
        )
        std_res = await self.session.execute(std_stmt)

        other_stmt = (
            update(Notification)
            .where(
                *base_filters,
                Notification.category.notin_(
                    [NotificationCategory.TRIP, NotificationCategory.DISPATCH]
                ),
            )
            .values(read_at=read_at, updated_at=read_at)
        )
        other_res = await self.session.execute(other_stmt)
        return int(std_res.rowcount or 0) + int(other_res.rowcount or 0)

    async def get_preference(
        self,
        user_id: uuid.UUID,
        category: NotificationCategory,
        channel: NotificationChannel,
    ) -> NotificationPreference | None:
        """Fetch a single preference row by `(user_id, category, channel)`."""
        stmt = select(NotificationPreference).where(
            NotificationPreference.user_id == user_id,
            NotificationPreference.category == category,
            NotificationPreference.channel == channel,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_preferences_for_user(
        self, user_id: uuid.UUID
    ) -> list[NotificationPreference]:
        """List all persisted preferences for `user_id`."""
        stmt = (
            select(NotificationPreference)
            .where(NotificationPreference.user_id == user_id)
            .order_by(
                NotificationPreference.category.asc(),
                NotificationPreference.channel.asc(),
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def upsert_preference(
        self,
        user_id: uuid.UUID,
        category: NotificationCategory,
        channel: NotificationChannel,
        enabled: bool,
    ) -> NotificationPreference:
        """Atomically insert or update a user preference row."""
        stmt = (
            pg_insert(NotificationPreference)
            .values(
                user_id=user_id,
                category=category,
                channel=channel,
                enabled=enabled,
            )
            .on_conflict_do_update(
                index_elements=["user_id", "category", "channel"],
                set_={
                    "enabled": enabled,
                    "updated_at": func.current_timestamp(),
                },
            )
            .returning(NotificationPreference.id)
        )
        pref_id = (await self.session.execute(stmt)).scalar_one()
        pref = await self.session.get(NotificationPreference, pref_id)
        assert pref is not None
        return pref

    async def list_deliveries(
        self,
        *,
        status: NotificationDeliveryStatus | None = None,
        channel: NotificationChannel | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[NotificationDelivery]:
        """Admin/internal bounded query of channel delivery records."""
        filters = []
        if status is not None:
            filters.append(NotificationDelivery.status == status)
        if channel is not None:
            filters.append(NotificationDelivery.channel == channel)
        stmt = (
            select(NotificationDelivery)
            .where(*filters)
            .order_by(NotificationDelivery.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_attempts_for_delivery(
        self, delivery_id: uuid.UUID
    ) -> list[NotificationDeliveryAttempt]:
        """Fetch immutable attempt history for a delivery in chronological order."""
        stmt = (
            select(NotificationDeliveryAttempt)
            .where(NotificationDeliveryAttempt.delivery_id == delivery_id)
            .order_by(
                NotificationDeliveryAttempt.attempt_number.asc(),
                NotificationDeliveryAttempt.created_at.asc(),
            )
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_outbox_events(
        self,
        *,
        status: NotificationOutboxStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[NotificationOutboxEvent]:
        """Admin/internal bounded query of WebSocket outbox events."""
        filters = []
        if status is not None:
            filters.append(NotificationOutboxEvent.status == status)
        stmt = (
            select(NotificationOutboxEvent)
            .where(*filters)
            .order_by(NotificationOutboxEvent.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list((await self.session.execute(stmt)).scalars().all())
