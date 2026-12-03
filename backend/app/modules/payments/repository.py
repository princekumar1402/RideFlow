"""
RideFlow — Payments Domain Repository (Milestone 10, Phase 2)
"""

from datetime import datetime, timedelta
import uuid

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.payments.models import (
    ACTIVE_OR_CAPTURED_PAYMENT_STATUSES,
    Payment,
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    WebhookEvent,
    WebhookProcessingStatus,
)


class PaymentRepository:
    """Data-access layer for `Payment` and `PaymentAttempt` entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_payment(self, payment: Payment) -> Payment:
        """Persist and flush a new `Payment`."""
        self.session.add(payment)
        await self.session.flush()
        return payment

    async def create_attempt(self, attempt: PaymentAttempt) -> PaymentAttempt:
        """Persist and flush an append-only `PaymentAttempt`."""
        self.session.add(attempt)
        await self.session.flush()
        return attempt

    async def get_by_id(self, payment_id: uuid.UUID) -> Payment | None:
        """Fetch a `Payment` by primary key."""
        stmt = select(Payment).where(Payment.id == payment_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, payment_id: uuid.UUID) -> Payment | None:
        """Lock and fetch a `Payment` by primary key."""
        stmt = (
            select(Payment)
            .where(Payment.id == payment_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_attempts_for_payment(
        self, payment_id: uuid.UUID
    ) -> list[PaymentAttempt]:
        """Fetch all `PaymentAttempt` rows for `payment_id` ordered by `attempt_number`."""
        stmt = (
            select(PaymentAttempt)
            .where(PaymentAttempt.payment_id == payment_id)
            .order_by(PaymentAttempt.attempt_number.asc())
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_db_now(self) -> datetime:
        """Fetch authoritative PostgreSQL CURRENT_TIMESTAMP."""
        val = (await self.session.execute(select(func.now()))).scalar_one()
        return val

    async def get_by_gateway_order_id(self, gateway_order_id: str) -> Payment | None:
        """Fetch a `Payment` by `gateway_order_id`."""
        stmt = select(Payment).where(Payment.gateway_order_id == gateway_order_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_gateway_payment_id(
        self, gateway_payment_id: str
    ) -> Payment | None:
        """Fetch a `Payment` by `gateway_payment_id`."""
        stmt = select(Payment).where(Payment.gateway_payment_id == gateway_payment_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create_webhook_event(self, event: WebhookEvent) -> WebhookEvent:
        """Persist and flush a new `WebhookEvent`."""
        self.session.add(event)
        await self.session.flush()
        return event

    async def get_webhook_event_by_id_for_update(
        self, webhook_event_id: uuid.UUID
    ) -> WebhookEvent | None:
        """Lock and fetch a `WebhookEvent` by primary key."""
        stmt = (
            select(WebhookEvent)
            .where(WebhookEvent.id == webhook_event_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_webhook_event_by_provider_event_id(
        self, provider: PaymentProvider, event_id: str
    ) -> WebhookEvent | None:
        """Fetch a `WebhookEvent` by `(provider, event_id)`."""
        stmt = (
            select(WebhookEvent)
            .where(
                WebhookEvent.provider == provider,
                WebhookEvent.event_id == event_id,
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def claim_due_reconciliation_payments(
        self,
        *,
        min_age_seconds: int,
        max_attempts: int,
        batch_size: int,
        lease_ttl_seconds: int,
        user_lease_ttl_seconds: float,
        pg_now: datetime,
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """
        Atomically claim eligible stale `PENDING`/`AUTHORIZED` payments using
        `FOR UPDATE SKIP LOCKED` and return `[(payment_id, reconcile_lease_token)]`.
        """
        min_created_cutoff = pg_now - timedelta(seconds=min_age_seconds)
        user_lease_cutoff = pg_now - timedelta(seconds=user_lease_ttl_seconds)

        stmt = (
            select(Payment)
            .where(
                Payment.method == PaymentMethod.ONLINE_GATEWAY,
                Payment.status.in_((PaymentStatus.PENDING, PaymentStatus.AUTHORIZED)),
                Payment.created_at <= min_created_cutoff,
                Payment.reconcile_attempts < max_attempts,
                or_(
                    Payment.next_reconcile_at.is_(None),
                    Payment.next_reconcile_at <= pg_now,
                ),
                or_(
                    Payment.reconcile_lease_expires_at.is_(None),
                    Payment.reconcile_lease_expires_at <= pg_now,
                ),
            )
            .order_by(Payment.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        candidates = list((await self.session.execute(stmt)).scalars().all())
        claimed: list[tuple[uuid.UUID, uuid.UUID]] = []

        for payment in candidates:
            attempts = await self.list_attempts_for_payment(payment.id)
            if (
                attempts
                and attempts[-1].status == PaymentAttemptStatus.INITIATED
                and attempts[-1].created_at >= user_lease_cutoff
            ):
                continue

            lease_token = uuid.uuid4()
            payment.reconcile_lease_token = lease_token
            payment.reconcile_lease_expires_at = pg_now + timedelta(
                seconds=lease_ttl_seconds
            )
            claimed.append((payment.id, lease_token))

        return claimed

    async def claim_recoverable_webhook_events(
        self,
        *,
        max_attempts: int,
        batch_size: int,
        lease_ttl_seconds: int,
        pg_now: datetime,
    ) -> tuple[list[tuple[uuid.UUID, uuid.UUID]], int]:
        """
        Atomically claim recoverable `WebhookEvent` rows using `FOR UPDATE SKIP LOCKED`.
        Exhausted events are marked `FAILED` (`is_retryable=False`).
        Returns `(claimed_list, exhausted_count)`.
        """
        stmt = (
            select(WebhookEvent)
            .where(
                or_(
                    WebhookEvent.processing_status == WebhookProcessingStatus.RECEIVED,
                    and_(
                        WebhookEvent.processing_status == WebhookProcessingStatus.FAILED,
                        WebhookEvent.is_retryable.is_(True),
                        or_(
                            WebhookEvent.next_retry_at.is_(None),
                            WebhookEvent.next_retry_at <= pg_now,
                        ),
                    ),
                    and_(
                        WebhookEvent.processing_status == WebhookProcessingStatus.PROCESSING,
                        WebhookEvent.processing_lease_expires_at.is_not(None),
                        WebhookEvent.processing_lease_expires_at <= pg_now,
                    ),
                )
            )
            .order_by(WebhookEvent.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        candidates = list((await self.session.execute(stmt)).scalars().all())
        claimed: list[tuple[uuid.UUID, uuid.UUID]] = []
        exhausted = 0

        for ev in candidates:
            if ev.processing_attempts >= max_attempts:
                ev.processing_status = WebhookProcessingStatus.FAILED
                ev.is_retryable = False
                ev.processing_lease_token = None
                ev.processing_lease_expires_at = None
                ev.error_description = (
                    "Maximum webhook processing attempts exhausted; manual review required."
                )
                exhausted += 1
                continue

            lease_token = uuid.uuid4()
            ev.processing_status = WebhookProcessingStatus.PROCESSING
            ev.processing_lease_token = lease_token
            ev.processing_lease_expires_at = pg_now + timedelta(
                seconds=lease_ttl_seconds
            )
            ev.processing_attempts += 1
            claimed.append((ev.id, lease_token))

        return claimed, exhausted

    async def get_by_passenger_idempotency(
        self, passenger_id: uuid.UUID, idempotency_key: str
    ) -> Payment | None:
        """Fetch a `Payment` by `(passenger_id, idempotency_key)`."""
        stmt = (
            select(Payment)
            .where(
                Payment.passenger_id == passenger_id,
                Payment.idempotency_key == idempotency_key,
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_or_captured_for_trip(
        self, trip_id: uuid.UUID, *, for_update: bool = False
    ) -> Payment | None:
        """Fetch the active or captured `Payment` for `trip_id`, if any."""
        active_statuses = tuple(PaymentStatus(s) for s in ACTIVE_OR_CAPTURED_PAYMENT_STATUSES)
        stmt = (
            select(Payment)
            .where(Payment.trip_id == trip_id, Payment.status.in_(active_statuses))
            .execution_options(populate_existing=True)
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_latest_for_trip(self, trip_id: uuid.UUID) -> Payment | None:
        """Fetch the most recent `Payment` for `trip_id` (active, captured, or failed)."""
        stmt = (
            select(Payment)
            .where(Payment.trip_id == trip_id)
            .order_by(Payment.created_at.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
