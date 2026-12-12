"""
RideFlow — Admin Notification Delivery Monitoring & Manual Retry Service
(Milestone 11, Checkpoint 11F Parts A & B)
"""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import AsyncIterator
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.models import (
    Notification,
    NotificationAttemptEventType,
    NotificationCategory,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDeliveryStatus,
)
from app.modules.notifications.schemas import (
    AdminDeliveryActionResponse,
    AdminDeliveryAttemptPage,
    AdminDeliveryAttemptRead,
    AdminDeliveryDetailRead,
    AdminDeliveryPage,
    AdminDeliveryRetryRequest,
    AdminDeliverySummaryRead,
    AdminDeliverySummaryStats,
    AdminUncertainResolveRequest,
)
from app.modules.notifications.service import (
    NotificationError,
    NotificationNotFoundError,
    NotificationValidationError,
)
from app.modules.payments.models import FinancialAuditLog
from app.modules.users.models import User, UserRole


class NotificationAdminAccessError(NotificationError):
    """Raised when a non-admin attempts an admin notification operation."""


class NotificationDeliveryConflictError(NotificationError):
    """Raised when a delivery state or idempotency key conflicts."""


class NotificationAdminService:
    """Admin-only monitoring, SQL summary, manual retry, and uncertain resolution."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _require_admin(current_user: User) -> None:
        if current_user.role != UserRole.ADMIN or not current_user.is_active:
            raise NotificationAdminAccessError("Admin privileges required.")

    @staticmethod
    def _validate_idempotency_key(raw_key: str) -> str:
        cleaned = (raw_key or "").strip()
        if not cleaned or len(cleaned) > 128:
            raise NotificationValidationError(
                "Idempotency-Key header must be 1 to 128 non-whitespace characters."
            )
        return cleaned

    async def _get_db_now(self) -> datetime:
        return (await self.session.execute(select(func.current_timestamp()))).scalar_one()

    @staticmethod
    def _to_summary_read(
        delivery: NotificationDelivery,
        notif: Notification,
        pg_now: datetime,
    ) -> AdminDeliverySummaryRead:
        is_leased = bool(
            delivery.status == NotificationDeliveryStatus.PROCESSING
            and delivery.lease_token is not None
            and delivery.lease_expires_at is not None
            and delivery.lease_expires_at > pg_now
        )
        return AdminDeliverySummaryRead(
            id=delivery.id,
            notification_id=delivery.notification_id,
            recipient_user_id=notif.recipient_user_id,
            category=notif.category,
            channel=delivery.channel,
            status=delivery.status,
            attempt_count=delivery.attempt_count,
            max_attempts=delivery.max_attempts,
            next_retry_at=delivery.next_retry_at,
            provider_name=delivery.provider_name,
            provider_message_id=delivery.provider_message_id,
            last_error=delivery.last_error,
            sent_at=delivery.sent_at,
            is_leased=is_leased,
            lease_expires_at=delivery.lease_expires_at if is_leased else None,
            created_at=delivery.created_at,
            updated_at=delivery.updated_at,
        )

    async def list_deliveries(
        self,
        *,
        current_user: User,
        notification_id: uuid.UUID | None = None,
        recipient_user_id: uuid.UUID | None = None,
        category: NotificationCategory | None = None,
        channel: NotificationChannel | None = None,
        status: NotificationDeliveryStatus | None = None,
        provider_name: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminDeliveryPage:
        self._require_admin(current_user)
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)

        filters = []
        if notification_id is not None:
            filters.append(NotificationDelivery.notification_id == notification_id)
        if recipient_user_id is not None:
            filters.append(Notification.recipient_user_id == recipient_user_id)
        if category is not None:
            filters.append(Notification.category == category)
        if channel is not None:
            filters.append(NotificationDelivery.channel == channel)
        if status is not None:
            filters.append(NotificationDelivery.status == status)
        if provider_name is not None:
            filters.append(NotificationDelivery.provider_name == provider_name.strip().lower())
        if created_from is not None:
            filters.append(NotificationDelivery.created_at >= created_from)
        if created_to is not None:
            filters.append(NotificationDelivery.created_at <= created_to)

        pg_now = await self._get_db_now()
        total_stmt = (
            select(func.count(NotificationDelivery.id))
            .select_from(NotificationDelivery)
            .join(Notification, Notification.id == NotificationDelivery.notification_id)
            .where(*filters)
        )
        total = int((await self.session.execute(total_stmt)).scalar_one())

        rows_stmt = (
            select(NotificationDelivery, Notification)
            .join(Notification, Notification.id == NotificationDelivery.notification_id)
            .where(*filters)
            .order_by(
                NotificationDelivery.created_at.desc(),
                NotificationDelivery.id.desc(),
            )
            .limit(bounded_limit)
            .offset(bounded_offset)
        )
        rows = (await self.session.execute(rows_stmt)).all()
        items = [self._to_summary_read(d, n, pg_now) for d, n in rows]
        return AdminDeliveryPage(
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
            items=items,
        )

    async def get_delivery_detail(
        self,
        *,
        current_user: User,
        delivery_id: uuid.UUID,
    ) -> AdminDeliveryDetailRead:
        self._require_admin(current_user)
        row = (
            await self.session.execute(
                select(NotificationDelivery, Notification)
                .join(
                    Notification,
                    Notification.id == NotificationDelivery.notification_id,
                )
                .where(NotificationDelivery.id == delivery_id)
            )
        ).first()
        if row is None:
            raise NotificationNotFoundError(f"Delivery '{delivery_id}' not found.")

        delivery, notif = row
        pg_now = await self._get_db_now()
        attempts = list(
            (
                await self.session.execute(
                    select(NotificationDeliveryAttempt)
                    .where(NotificationDeliveryAttempt.delivery_id == delivery.id)
                    .order_by(
                        NotificationDeliveryAttempt.attempt_number.asc(),
                        NotificationDeliveryAttempt.created_at.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )
        summary = self._to_summary_read(delivery, notif, pg_now)
        return AdminDeliveryDetailRead(
            **summary.model_dump(),
            attempts=[AdminDeliveryAttemptRead.model_validate(a) for a in attempts],
        )

    async def list_attempts(
        self,
        *,
        current_user: User,
        delivery_id: uuid.UUID | None = None,
        notification_id: uuid.UUID | None = None,
        category: NotificationCategory | None = None,
        event_type: NotificationAttemptEventType | None = None,
        provider_name: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminDeliveryAttemptPage:
        self._require_admin(current_user)
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)

        filters = []
        if delivery_id is not None:
            filters.append(NotificationDeliveryAttempt.delivery_id == delivery_id)
        if notification_id is not None:
            filters.append(NotificationDeliveryAttempt.notification_id == notification_id)
        if category is not None:
            filters.append(NotificationDeliveryAttempt.notification_category == category)
        if event_type is not None:
            filters.append(NotificationDeliveryAttempt.event_type == event_type)
        if provider_name is not None:
            filters.append(
                NotificationDeliveryAttempt.provider_name == provider_name.strip().lower()
            )

        total = int(
            (
                await self.session.execute(
                    select(func.count(NotificationDeliveryAttempt.id)).where(*filters)
                )
            ).scalar_one()
        )
        rows = list(
            (
                await self.session.execute(
                    select(NotificationDeliveryAttempt)
                    .where(*filters)
                    .order_by(
                        NotificationDeliveryAttempt.created_at.desc(),
                        NotificationDeliveryAttempt.id.desc(),
                    )
                    .limit(bounded_limit)
                    .offset(bounded_offset)
                )
            )
            .scalars()
            .all()
        )
        return AdminDeliveryAttemptPage(
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
            items=[AdminDeliveryAttemptRead.model_validate(r) for r in rows],
        )

    async def get_summary_stats(
        self,
        *,
        current_user: User,
        lookback_hours: int = 24,
    ) -> AdminDeliverySummaryStats:
        self._require_admin(current_user)
        pg_now = await self._get_db_now()
        cutoff = pg_now - timedelta(hours=lookback_hours)

        status_rows = (
            await self.session.execute(
                select(NotificationDelivery.status, func.count(NotificationDelivery.id))
                .where(NotificationDelivery.created_at >= cutoff)
                .group_by(NotificationDelivery.status)
            )
        ).all()
        channel_rows = (
            await self.session.execute(
                select(NotificationDelivery.channel, func.count(NotificationDelivery.id))
                .where(NotificationDelivery.created_at >= cutoff)
                .group_by(NotificationDelivery.channel)
            )
        ).all()
        cat_rows = (
            await self.session.execute(
                select(Notification.category, func.count(NotificationDelivery.id))
                .select_from(NotificationDelivery)
                .join(
                    Notification,
                    Notification.id == NotificationDelivery.notification_id,
                )
                .where(NotificationDelivery.created_at >= cutoff)
                .group_by(Notification.category)
            )
        ).all()

        by_status = {s.value: 0 for s in NotificationDeliveryStatus}
        total = 0
        for st, cnt in status_rows:
            by_status[st.value] = int(cnt)
            total += int(cnt)

        by_channel = {ch.value: int(cnt) for ch, cnt in channel_rows}
        by_category = {cat.value: int(cnt) for cat, cnt in cat_rows}
        return AdminDeliverySummaryStats(
            lookback_hours=lookback_hours,
            total=total,
            by_status=by_status,
            by_channel=by_channel,
            by_category=by_category,
        )

    async def manual_retry_delivery(
        self,
        *,
        current_user: User,
        delivery_id: uuid.UUID,
        idempotency_key: str,
        payload: AdminDeliveryRetryRequest,
    ) -> AdminDeliveryActionResponse:
        self._require_admin(current_user)
        cleaned_key = self._validate_idempotency_key(idempotency_key)
        action_name = "manual_retry_delivery"
        scoped_key = f"notif_admin:{action_name}:{delivery_id}:{cleaned_key}"

        async with self._transaction():
            delivery = (
                await self.session.execute(
                    select(NotificationDelivery)
                    .where(NotificationDelivery.id == delivery_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if delivery is None:
                raise NotificationNotFoundError(f"Delivery '{delivery_id}' not found.")

            existing_audit = (
                await self.session.execute(
                    select(FinancialAuditLog).where(
                        FinancialAuditLog.action == action_name,
                        FinancialAuditLog.entity_id == str(delivery_id),
                        FinancialAuditLog.idempotency_key == scoped_key,
                    )
                )
            ).scalar_one_or_none()
            if existing_audit is not None:
                prev_override = (existing_audit.after_state or {}).get(
                    "allow_dead_letter_override"
                )
                if (
                    existing_audit.reason != payload.reason.strip()
                    or prev_override != payload.allow_dead_letter_override
                ):
                    raise NotificationDeliveryConflictError(
                        "Idempotency-Key reused with different retry parameters."
                    )
                return AdminDeliveryActionResponse(
                    delivery_id=delivery.id,
                    previous_status=NotificationDeliveryStatus(
                        (existing_audit.before_state or {}).get(
                            "status", delivery.status.value
                        )
                    ),
                    new_status=delivery.status,
                    attempt_count=delivery.attempt_count,
                    max_attempts=delivery.max_attempts,
                    next_retry_at=delivery.next_retry_at,
                    idempotent_replay=True,
                    audit_log_id=existing_audit.id,
                )

            prev_status = delivery.status
            if prev_status == NotificationDeliveryStatus.SENT:
                raise NotificationDeliveryConflictError(
                    "SENT delivery cannot be retried."
                )
            if prev_status == NotificationDeliveryStatus.SKIPPED:
                raise NotificationDeliveryConflictError(
                    "SKIPPED delivery cannot be retried via manual retry."
                )
            if prev_status == NotificationDeliveryStatus.PENDING:
                raise NotificationDeliveryConflictError(
                    "PENDING delivery is already queued for processing."
                )
            if prev_status == NotificationDeliveryStatus.PROCESSING:
                raise NotificationDeliveryConflictError(
                    "Active PROCESSING delivery cannot be stolen from worker."
                )
            if prev_status == NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW:
                raise NotificationDeliveryConflictError(
                    "UNCERTAIN_MANUAL_REVIEW delivery must use resolve-uncertain workflow."
                )

            if prev_status == NotificationDeliveryStatus.DEAD_LETTER:
                if not payload.allow_dead_letter_override:
                    raise NotificationDeliveryConflictError(
                        "DEAD_LETTER delivery requires allow_dead_letter_override=True."
                    )
                if delivery.attempt_count >= delivery.max_attempts:
                    delivery.max_attempts = delivery.attempt_count + 1
            elif prev_status == NotificationDeliveryStatus.FAILED:
                if delivery.attempt_count >= delivery.max_attempts:
                    if not payload.allow_dead_letter_override:
                        raise NotificationDeliveryConflictError(
                            "Delivery has reached max_attempts; explicit override required."
                        )
                    delivery.max_attempts = delivery.attempt_count + 1

            pg_now = await self._get_db_now()
            before_state = {
                "status": prev_status.value,
                "attempt_count": delivery.attempt_count,
                "max_attempts": delivery.max_attempts,
            }
            delivery.status = NotificationDeliveryStatus.FAILED
            delivery.next_retry_at = pg_now
            delivery.last_error = f"Manual retry queued by admin: {payload.reason.strip()}"[:500]

            audit = FinancialAuditLog(
                admin_user_id=current_user.id,
                action=action_name,
                entity_type="notification_delivery",
                entity_id=str(delivery.id),
                discrepancy_id=None,
                idempotency_key=scoped_key,
                reason=payload.reason.strip(),
                before_state=before_state,
                after_state={
                    "status": delivery.status.value,
                    "attempt_count": delivery.attempt_count,
                    "max_attempts": delivery.max_attempts,
                    "allow_dead_letter_override": payload.allow_dead_letter_override,
                },
            )
            self.session.add(audit)
            await self.session.flush()
            return AdminDeliveryActionResponse(
                delivery_id=delivery.id,
                previous_status=prev_status,
                new_status=delivery.status,
                attempt_count=delivery.attempt_count,
                max_attempts=delivery.max_attempts,
                next_retry_at=delivery.next_retry_at,
                idempotent_replay=False,
                audit_log_id=audit.id,
            )

    async def resolve_uncertain_delivery(
        self,
        *,
        current_user: User,
        delivery_id: uuid.UUID,
        idempotency_key: str,
        payload: AdminUncertainResolveRequest,
    ) -> AdminDeliveryActionResponse:
        self._require_admin(current_user)
        cleaned_key = self._validate_idempotency_key(idempotency_key)
        action_name = "resolve_uncertain_delivery"
        scoped_key = f"notif_admin:{action_name}:{delivery_id}:{cleaned_key}"

        async with self._transaction():
            delivery = (
                await self.session.execute(
                    select(NotificationDelivery)
                    .where(NotificationDelivery.id == delivery_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if delivery is None:
                raise NotificationNotFoundError(f"Delivery '{delivery_id}' not found.")

            existing_audit = (
                await self.session.execute(
                    select(FinancialAuditLog).where(
                        FinancialAuditLog.action == action_name,
                        FinancialAuditLog.entity_id == str(delivery_id),
                        FinancialAuditLog.idempotency_key == scoped_key,
                    )
                )
            ).scalar_one_or_none()
            if existing_audit is not None:
                prev_res = (existing_audit.after_state or {}).get("resolution")
                if (
                    existing_audit.reason != payload.reason.strip()
                    or prev_res != payload.resolution
                ):
                    raise NotificationDeliveryConflictError(
                        "Idempotency-Key reused with different resolution parameters."
                    )
                return AdminDeliveryActionResponse(
                    delivery_id=delivery.id,
                    previous_status=NotificationDeliveryStatus(
                        (existing_audit.before_state or {}).get(
                            "status", delivery.status.value
                        )
                    ),
                    new_status=delivery.status,
                    attempt_count=delivery.attempt_count,
                    max_attempts=delivery.max_attempts,
                    next_retry_at=delivery.next_retry_at,
                    idempotent_replay=True,
                    audit_log_id=existing_audit.id,
                )

            prev_status = delivery.status
            if prev_status != NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW:
                raise NotificationDeliveryConflictError(
                    f"Delivery in '{prev_status.value}' state is not awaiting uncertain manual review."
                )

            pg_now = await self._get_db_now()
            before_state = {
                "status": prev_status.value,
                "attempt_count": delivery.attempt_count,
                "max_attempts": delivery.max_attempts,
            }

            if payload.resolution == "confirmed_delivered":
                delivery.status = NotificationDeliveryStatus.SENT
                delivery.sent_at = pg_now
                delivery.next_retry_at = None
                delivery.last_error = None
                if payload.provider_message_id:
                    delivery.provider_message_id = payload.provider_message_id.strip()
            elif payload.resolution == "confirmed_not_delivered":
                if delivery.attempt_count >= delivery.max_attempts:
                    delivery.max_attempts = delivery.attempt_count + 1
                delivery.status = NotificationDeliveryStatus.FAILED
                delivery.next_retry_at = pg_now
                delivery.last_error = (
                    f"Admin confirmed not delivered: {payload.reason.strip()}"[:500]
                )
            else:
                # unable_to_determine -> preserve UNCERTAIN_MANUAL_REVIEW
                delivery.last_error = (
                    f"Manual review retained (unable to determine): {payload.reason.strip()}"[
                        :500
                    ]
                )

            audit = FinancialAuditLog(
                admin_user_id=current_user.id,
                action=action_name,
                entity_type="notification_delivery",
                entity_id=str(delivery.id),
                discrepancy_id=None,
                idempotency_key=scoped_key,
                reason=payload.reason.strip(),
                before_state=before_state,
                after_state={
                    "status": delivery.status.value,
                    "attempt_count": delivery.attempt_count,
                    "max_attempts": delivery.max_attempts,
                    "resolution": payload.resolution,
                },
            )
            self.session.add(audit)
            await self.session.flush()
            return AdminDeliveryActionResponse(
                delivery_id=delivery.id,
                previous_status=prev_status,
                new_status=delivery.status,
                attempt_count=delivery.attempt_count,
                max_attempts=delivery.max_attempts,
                next_retry_at=delivery.next_retry_at,
                idempotent_replay=False,
                audit_log_id=audit.id,
            )
