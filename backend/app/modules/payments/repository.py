"""
RideFlow — Payments Domain Repository (Milestone 10, Phase 2)
"""

from datetime import datetime, timedelta
import uuid

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.payments.models import (
    ACTIVE_OR_CAPTURED_PAYMENT_STATUSES,
    CancellationCharge,
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutAttempt,
    DriverPayoutMethod,
    LedgerEntryType,
    Payment,
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    PayoutProvider,
    PayoutStatus,
    Refund,
    RefundAttempt,
    RefundStatus,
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

    async def get_by_id_for_passenger(
        self, payment_id: uuid.UUID, passenger_id: uuid.UUID
    ) -> Payment | None:
        """Fetch a `Payment` only when owned by `passenger_id`."""
        stmt = (
            select(Payment)
            .where(Payment.id == payment_id, Payment.passenger_id == passenger_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_payments_paginated(
        self,
        *,
        passenger_id: uuid.UUID | None = None,
        status: PaymentStatus | None = None,
        method: PaymentMethod | None = None,
        provider: PaymentProvider | None = None,
        trip_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Payment], int]:
        """List `Payment` rows with deterministic newest-first ordering and exact total count."""
        conditions = []
        if passenger_id is not None:
            conditions.append(Payment.passenger_id == passenger_id)
        if status is not None:
            conditions.append(Payment.status == status)
        if method is not None:
            conditions.append(Payment.method == method)
        if provider is not None:
            conditions.append(Payment.provider == provider)
        if trip_id is not None:
            conditions.append(Payment.trip_id == trip_id)
        if created_from is not None:
            conditions.append(Payment.created_at >= created_from)
        if created_to is not None:
            conditions.append(Payment.created_at <= created_to)

        count_stmt = select(func.count(Payment.id))
        rows_stmt = select(Payment)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            rows_stmt = rows_stmt.where(*conditions)

        total = int((await self.session.execute(count_stmt)).scalar_one())
        rows_stmt = (
            rows_stmt.order_by(Payment.created_at.desc(), Payment.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        rows = list((await self.session.execute(rows_stmt)).scalars().all())
        return rows, total


class EarningsRepository:
    """Data-access layer for `DriverBalance` and `DriverLedgerEntry` (append-only)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_balance(self, driver_profile_id: uuid.UUID) -> DriverBalance | None:
        """Fetch `DriverBalance` by `driver_profile_id`."""
        stmt = (
            select(DriverBalance)
            .where(DriverBalance.driver_profile_id == driver_profile_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_or_create_balance_for_update(
        self,
        driver_profile_id: uuid.UUID,
        *,
        currency: str = "INR",
    ) -> DriverBalance:
        """
        Lock and return `DriverBalance` for `driver_profile_id`, creating it
        safely inside a SAVEPOINT if it does not yet exist.
        Caller should already hold `DriverProfile (FOR UPDATE)`.
        """
        stmt = (
            select(DriverBalance)
            .where(DriverBalance.driver_profile_id == driver_profile_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        bal = (await self.session.execute(stmt)).scalar_one_or_none()
        if bal is not None:
            return bal

        bal = DriverBalance(
            driver_profile_id=driver_profile_id,
            currency=currency,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(bal)
                await self.session.flush()
            return bal
        except Exception:
            locked = (await self.session.execute(stmt)).scalar_one()
            return locked

    async def create_ledger_entry(self, entry: DriverLedgerEntry) -> DriverLedgerEntry:
        """Append and flush a new immutable `DriverLedgerEntry`."""
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def get_ledger_entry_by_idempotency(
        self, idempotency_key: str
    ) -> DriverLedgerEntry | None:
        """Fetch a `DriverLedgerEntry` by its unique `idempotency_key`."""
        stmt = (
            select(DriverLedgerEntry)
            .where(DriverLedgerEntry.idempotency_key == idempotency_key)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_trip_earning_entry(
        self, trip_id: uuid.UUID
    ) -> DriverLedgerEntry | None:
        """Fetch the original earning/cash-commission entry for `trip_id`."""
        stmt = (
            select(DriverLedgerEntry)
            .where(
                DriverLedgerEntry.trip_id == trip_id,
                DriverLedgerEntry.entry_type.in_(
                    (
                        LedgerEntryType.TRIP_EARNING_CREDIT,
                        LedgerEntryType.CASH_COMMISSION_DEBIT,
                    )
                ),
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def sum_refund_adjustments_for_payment(
        self, payment_id: uuid.UUID
    ) -> int:
        """
        Return cumulative absolute paise already reversed/credited for `payment_id`
        across `REFUND_REVERSAL_DEBIT` and `CASH_REFUND_CREDIT`.
        """
        stmt = select(
            func.coalesce(func.sum(func.abs(DriverLedgerEntry.amount_paise)), 0)
        ).where(
            DriverLedgerEntry.payment_id == payment_id,
            DriverLedgerEntry.entry_type.in_(
                (
                    LedgerEntryType.REFUND_REVERSAL_DEBIT,
                    LedgerEntryType.CASH_REFUND_CREDIT,
                )
            ),
        )
        return int((await self.session.execute(stmt)).scalar_one())

    async def list_ledger_entries(
        self,
        driver_profile_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[DriverLedgerEntry]:
        """List `DriverLedgerEntry` rows for `driver_profile_id` newest-first."""
        stmt = (
            select(DriverLedgerEntry)
            .where(DriverLedgerEntry.driver_profile_id == driver_profile_id)
            .order_by(DriverLedgerEntry.created_at.desc(), DriverLedgerEntry.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_ledger_entries_paginated(
        self,
        driver_profile_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DriverLedgerEntry], int]:
        """List `DriverLedgerEntry` rows with exact total count."""
        cond = DriverLedgerEntry.driver_profile_id == driver_profile_id
        total = int(
            (await self.session.execute(select(func.count(DriverLedgerEntry.id)).where(cond)))
            .scalar_one()
        )
        rows = await self.list_ledger_entries(
            driver_profile_id, limit=limit, offset=offset
        )
        return rows, total

    async def list_all_ledger_entries_for_driver(
        self, driver_profile_id: uuid.UUID
    ) -> list[DriverLedgerEntry]:
        """Fetch all `DriverLedgerEntry` rows for `driver_profile_id` (reconciliation)."""
        stmt = (
            select(DriverLedgerEntry)
            .where(DriverLedgerEntry.driver_profile_id == driver_profile_id)
            .order_by(DriverLedgerEntry.created_at.asc())
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_payouts_for_driver(
        self, driver_profile_id: uuid.UUID
    ) -> list[DriverPayout]:
        """Fetch all `DriverPayout` rows for `driver_profile_id` (reconciliation)."""
        stmt = (
            select(DriverPayout)
            .where(DriverPayout.driver_profile_id == driver_profile_id)
            .order_by(DriverPayout.created_at.asc())
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())


class PayoutRepository:
    """Data-access layer for `DriverPayoutMethod`, `DriverPayout`, and `DriverPayoutAttempt`."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_method(self, method: DriverPayoutMethod) -> DriverPayoutMethod:
        self.session.add(method)
        await self.session.flush()
        return method

    async def get_method_by_id(
        self, method_id: uuid.UUID
    ) -> DriverPayoutMethod | None:
        stmt = (
            select(DriverPayoutMethod)
            .where(DriverPayoutMethod.id == method_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_method_by_id_for_update(
        self, method_id: uuid.UUID
    ) -> DriverPayoutMethod | None:
        stmt = (
            select(DriverPayoutMethod)
            .where(DriverPayoutMethod.id == method_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_methods_for_driver(
        self, driver_profile_id: uuid.UUID, *, include_inactive: bool = False
    ) -> list[DriverPayoutMethod]:
        stmt = select(DriverPayoutMethod).where(
            DriverPayoutMethod.driver_profile_id == driver_profile_id
        )
        if not include_inactive:
            stmt = stmt.where(DriverPayoutMethod.is_active.is_(True))
        stmt = stmt.order_by(
            DriverPayoutMethod.is_primary.desc(),
            DriverPayoutMethod.created_at.desc(),
        ).execution_options(populate_existing=True)
        return list((await self.session.execute(stmt)).scalars().all())

    async def clear_primary_methods_for_driver(
        self, driver_profile_id: uuid.UUID
    ) -> None:
        stmt = (
            select(DriverPayoutMethod)
            .where(
                DriverPayoutMethod.driver_profile_id == driver_profile_id,
                DriverPayoutMethod.is_primary.is_(True),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        for row in rows:
            row.is_primary = False
        await self.session.flush()

    async def create_payout(self, payout: DriverPayout) -> DriverPayout:
        self.session.add(payout)
        await self.session.flush()
        return payout

    async def create_attempt(
        self, attempt: DriverPayoutAttempt
    ) -> DriverPayoutAttempt:
        self.session.add(attempt)
        await self.session.flush()
        return attempt

    async def get_payout_by_id(self, payout_id: uuid.UUID) -> DriverPayout | None:
        stmt = (
            select(DriverPayout)
            .where(DriverPayout.id == payout_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_payout_by_id_for_update(
        self, payout_id: uuid.UUID
    ) -> DriverPayout | None:
        stmt = (
            select(DriverPayout)
            .where(DriverPayout.id == payout_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_gateway_payout_id(
        self, gateway_payout_id: str
    ) -> DriverPayout | None:
        stmt = (
            select(DriverPayout)
            .where(DriverPayout.gateway_payout_id == gateway_payout_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_driver_idempotency(
        self, driver_profile_id: uuid.UUID, idempotency_key: str
    ) -> DriverPayout | None:
        stmt = (
            select(DriverPayout)
            .where(
                DriverPayout.driver_profile_id == driver_profile_id,
                DriverPayout.idempotency_key == idempotency_key,
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def has_active_payout_for_method(
        self, payout_method_id: uuid.UUID
    ) -> bool:
        stmt = select(DriverPayout.id).where(
            DriverPayout.payout_method_id == payout_method_id,
            DriverPayout.status.in_(
                (
                    PayoutStatus.PENDING,
                    PayoutStatus.APPROVED,
                    PayoutStatus.PROCESSING,
                )
            ),
        ).limit(1)
        return (await self.session.execute(stmt)).scalar_one_or_none() is not None

    async def list_payouts_for_driver_paginated(
        self,
        driver_profile_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[DriverPayout]:
        stmt = (
            select(DriverPayout)
            .where(DriverPayout.driver_profile_id == driver_profile_id)
            .order_by(DriverPayout.created_at.desc(), DriverPayout.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_pending_payouts(
        self, *, limit: int = 50, offset: int = 0
    ) -> list[DriverPayout]:
        stmt = (
            select(DriverPayout)
            .where(DriverPayout.status == PayoutStatus.PENDING)
            .order_by(DriverPayout.created_at.asc(), DriverPayout.id.asc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_payouts_for_driver_with_total(
        self,
        driver_profile_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DriverPayout], int]:
        cond = DriverPayout.driver_profile_id == driver_profile_id
        total = int(
            (await self.session.execute(select(func.count(DriverPayout.id)).where(cond)))
            .scalar_one()
        )
        rows = await self.list_payouts_for_driver_paginated(
            driver_profile_id, limit=limit, offset=offset
        )
        return rows, total

    async def list_pending_payouts_with_total(
        self, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[DriverPayout], int]:
        cond = DriverPayout.status == PayoutStatus.PENDING
        total = int(
            (await self.session.execute(select(func.count(DriverPayout.id)).where(cond)))
            .scalar_one()
        )
        rows = await self.list_pending_payouts(limit=limit, offset=offset)
        return rows, total

    async def list_admin_payouts_paginated(
        self,
        *,
        status: PayoutStatus | None = None,
        driver_profile_id: uuid.UUID | None = None,
        provider: PayoutProvider | None = None,
        manual_review_required: bool | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[DriverPayout], int]:
        """Global Admin listing of `DriverPayout` rows with filters and exact total count."""
        conditions = []
        if status is not None:
            conditions.append(DriverPayout.status == status)
        if driver_profile_id is not None:
            conditions.append(DriverPayout.driver_profile_id == driver_profile_id)
        if provider is not None:
            conditions.append(DriverPayout.provider == provider)
        if manual_review_required is not None:
            conditions.append(
                DriverPayout.manual_review_required.is_(manual_review_required)
            )
        if created_from is not None:
            conditions.append(DriverPayout.created_at >= created_from)
        if created_to is not None:
            conditions.append(DriverPayout.created_at <= created_to)

        count_stmt = select(func.count(DriverPayout.id))
        rows_stmt = select(DriverPayout)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            rows_stmt = rows_stmt.where(*conditions)

        total = int((await self.session.execute(count_stmt)).scalar_one())
        rows_stmt = (
            rows_stmt.order_by(DriverPayout.created_at.desc(), DriverPayout.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        rows = list((await self.session.execute(rows_stmt)).scalars().all())
        return rows, total

    async def list_pending_bank_transfer_payouts(
        self,
        *,
        payout_ids: list[uuid.UUID] | None = None,
        limit: int = 50,
    ) -> list[DriverPayout]:
        """List `PENDING` `BANK_TRANSFER` payouts eligible for manual batch preparation."""
        stmt = select(DriverPayout).where(
            DriverPayout.status == PayoutStatus.PENDING,
            DriverPayout.provider == PayoutProvider.BANK_TRANSFER,
        )
        if payout_ids:
            stmt = stmt.where(DriverPayout.id.in_(payout_ids))
        stmt = (
            stmt.order_by(DriverPayout.created_at.asc(), DriverPayout.id.asc())
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_attempts_for_payout(
        self, payout_id: uuid.UUID
    ) -> list[DriverPayoutAttempt]:
        stmt = (
            select(DriverPayoutAttempt)
            .where(DriverPayoutAttempt.payout_id == payout_id)
            .order_by(DriverPayoutAttempt.attempt_number.asc())
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def claim_due_reconciliation_payouts(
        self,
        *,
        min_age_seconds: int,
        uncertain_cooldown_seconds: int,
        max_attempts: int,
        batch_size: int,
        lease_ttl_seconds: int,
        pg_now: datetime,
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """
        Atomically claim eligible `APPROVED`/`PROCESSING` payouts using
        `FOR UPDATE SKIP LOCKED` and return `[(payout_id, reconcile_lease_token)]`.
        """
        min_created_cutoff = pg_now - timedelta(seconds=min_age_seconds)
        cooldown_cutoff = pg_now - timedelta(seconds=uncertain_cooldown_seconds)

        stmt = (
            select(DriverPayout)
            .where(
                DriverPayout.status.in_(
                    (PayoutStatus.APPROVED, PayoutStatus.PROCESSING)
                ),
                DriverPayout.gateway_submission_started_at.is_not(None),
                DriverPayout.manual_review_required.is_(False),
                DriverPayout.created_at <= min_created_cutoff,
                DriverPayout.reconcile_attempts < max_attempts,
                or_(
                    DriverPayout.next_reconcile_at.is_(None),
                    DriverPayout.next_reconcile_at <= pg_now,
                ),
                or_(
                    DriverPayout.reconcile_lease_expires_at.is_(None),
                    DriverPayout.reconcile_lease_expires_at <= pg_now,
                ),
                or_(
                    DriverPayout.submission_lease_expires_at.is_(None),
                    DriverPayout.submission_lease_expires_at <= pg_now,
                ),
            )
            .order_by(DriverPayout.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        candidates = list((await self.session.execute(stmt)).scalars().all())
        claimed: list[tuple[uuid.UUID, uuid.UUID]] = []

        for payout in candidates:
            if payout.gateway_payout_id is None:
                attempts = await self.list_attempts_for_payout(payout.id)
                if attempts and attempts[-1].created_at > cooldown_cutoff:
                    continue

            lease_token = uuid.uuid4()
            payout.reconcile_lease_token = lease_token
            payout.reconcile_lease_expires_at = pg_now + timedelta(
                seconds=lease_ttl_seconds
            )
            claimed.append((payout.id, lease_token))

        return claimed


class RefundRepository:
    """Data-access layer for `Refund` and `RefundAttempt` entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_refund(self, refund: Refund) -> Refund:
        """Persist and flush a new `Refund`."""
        self.session.add(refund)
        await self.session.flush()
        return refund

    async def create_attempt(self, attempt: RefundAttempt) -> RefundAttempt:
        """Persist and flush an append-only `RefundAttempt`."""
        self.session.add(attempt)
        await self.session.flush()
        return attempt

    async def get_by_id(self, refund_id: uuid.UUID) -> Refund | None:
        """Fetch a `Refund` by primary key."""
        stmt = select(Refund).where(Refund.id == refund_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, refund_id: uuid.UUID) -> Refund | None:
        """Lock and fetch a `Refund` by primary key."""
        stmt = (
            select(Refund)
            .where(Refund.id == refund_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_gateway_refund_id(self, gateway_refund_id: str) -> Refund | None:
        """Fetch a `Refund` by `gateway_refund_id`."""
        stmt = select(Refund).where(Refund.gateway_refund_id == gateway_refund_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_actor_idempotency(
        self, actor_user_id: uuid.UUID, idempotency_key: str
    ) -> Refund | None:
        """Fetch a `Refund` by `(initiated_by_user_id, idempotency_key)`."""
        stmt = (
            select(Refund)
            .where(
                Refund.initiated_by_user_id == actor_user_id,
                Refund.idempotency_key == idempotency_key,
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_for_payment(
        self,
        payment_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Refund]:
        """List `Refund` records for `payment_id` ordered newest-first with pagination."""
        stmt = (
            select(Refund)
            .where(Refund.payment_id == payment_id)
            .order_by(Refund.created_at.desc(), Refund.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_for_payment_with_total(
        self,
        payment_id: uuid.UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Refund], int]:
        """List `Refund` records for `payment_id` with exact total count."""
        cond = Refund.payment_id == payment_id
        total = int(
            (await self.session.execute(select(func.count(Refund.id)).where(cond)))
            .scalar_one()
        )
        rows = await self.list_for_payment(payment_id, limit=limit, offset=offset)
        return rows, total

    async def list_refunds_paginated(
        self,
        *,
        passenger_id: uuid.UUID | None = None,
        status: RefundStatus | None = None,
        method: PaymentMethod | None = None,
        provider: PaymentProvider | None = None,
        payment_id: uuid.UUID | None = None,
        trip_id: uuid.UUID | None = None,
        manual_review_required: bool | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Refund], int]:
        """List `Refund` rows with deterministic newest-first ordering and exact total count."""
        conditions = []
        if passenger_id is not None:
            conditions.append(Refund.passenger_id == passenger_id)
        if status is not None:
            conditions.append(Refund.status == status)
        if method is not None:
            conditions.append(Refund.method == method)
        if provider is not None:
            conditions.append(Refund.provider == provider)
        if payment_id is not None:
            conditions.append(Refund.payment_id == payment_id)
        if trip_id is not None:
            conditions.append(Refund.trip_id == trip_id)
        if manual_review_required is not None:
            conditions.append(Refund.manual_review_required.is_(manual_review_required))
        if created_from is not None:
            conditions.append(Refund.created_at >= created_from)
        if created_to is not None:
            conditions.append(Refund.created_at <= created_to)

        count_stmt = select(func.count(Refund.id))
        rows_stmt = select(Refund)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            rows_stmt = rows_stmt.where(*conditions)

        total = int((await self.session.execute(count_stmt)).scalar_one())
        rows_stmt = (
            rows_stmt.order_by(Refund.created_at.desc(), Refund.id.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        rows = list((await self.session.execute(rows_stmt)).scalars().all())
        return rows, total

    async def list_attempts_for_refund(
        self, refund_id: uuid.UUID
    ) -> list[RefundAttempt]:
        """Fetch all `RefundAttempt` rows for `refund_id` ordered by `attempt_number`."""
        stmt = (
            select(RefundAttempt)
            .where(RefundAttempt.refund_id == refund_id)
            .order_by(RefundAttempt.attempt_number.asc())
            .execution_options(populate_existing=True)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def sum_reserved_paise_for_payment(self, payment_id: uuid.UUID) -> int:
        """
        Compute total reserved/refunded amount in paise across PENDING, PROCESSING,
        and SUCCEEDED refunds for `payment_id`. Must be called with Payment locked FOR UPDATE.
        """
        stmt = select(func.coalesce(func.sum(Refund.amount_paise), 0)).where(
            Refund.payment_id == payment_id,
            Refund.status.in_(
                (
                    RefundStatus.PENDING,
                    RefundStatus.PROCESSING,
                    RefundStatus.SUCCEEDED,
                )
            ),
        )
        val = (await self.session.execute(stmt)).scalar_one()
        return int(val)

    async def claim_due_reconciliation_refunds(
        self,
        *,
        min_age_seconds: int,
        uncertain_cooldown_seconds: int,
        max_attempts: int,
        batch_size: int,
        lease_ttl_seconds: int,
        pg_now: datetime,
    ) -> list[tuple[uuid.UUID, uuid.UUID]]:
        """
        Atomically claim eligible `PENDING`/`PROCESSING` online refunds using
        `FOR UPDATE SKIP LOCKED` and return `[(refund_id, reconcile_lease_token)]`.
        Skips refunds with active creation leases or within uncertain lookup cooldown.
        """
        min_created_cutoff = pg_now - timedelta(seconds=min_age_seconds)
        cooldown_cutoff = pg_now - timedelta(seconds=uncertain_cooldown_seconds)

        stmt = (
            select(Refund)
            .where(
                Refund.method == PaymentMethod.ONLINE_GATEWAY,
                Refund.status.in_((RefundStatus.PENDING, RefundStatus.PROCESSING)),
                Refund.manual_review_required.is_(False),
                Refund.created_at <= min_created_cutoff,
                Refund.reconcile_attempts < max_attempts,
                or_(
                    Refund.next_reconcile_at.is_(None),
                    Refund.next_reconcile_at <= pg_now,
                ),
                or_(
                    Refund.reconcile_lease_expires_at.is_(None),
                    Refund.reconcile_lease_expires_at <= pg_now,
                ),
                or_(
                    Refund.creation_lease_expires_at.is_(None),
                    Refund.creation_lease_expires_at <= pg_now,
                ),
            )
            .order_by(Refund.created_at.asc())
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        candidates = list((await self.session.execute(stmt)).scalars().all())
        claimed: list[tuple[uuid.UUID, uuid.UUID]] = []

        for refund in candidates:
            if refund.gateway_refund_id is None:
                attempts = await self.list_attempts_for_refund(refund.id)
                if attempts and attempts[-1].created_at > cooldown_cutoff:
                    continue

            lease_token = uuid.uuid4()
            refund.reconcile_lease_token = lease_token
            refund.reconcile_lease_expires_at = pg_now + timedelta(
                seconds=lease_ttl_seconds
            )
            claimed.append((refund.id, lease_token))

        return claimed


class CancellationChargeRepository:
    """Data-access layer for `CancellationCharge` entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_charge(self, charge: CancellationCharge) -> CancellationCharge:
        """Persist and flush a new `CancellationCharge`."""
        self.session.add(charge)
        await self.session.flush()
        return charge

    async def get_by_trip_id(self, trip_id: uuid.UUID) -> CancellationCharge | None:
        """Fetch the `CancellationCharge` for `trip_id`, if any."""
        stmt = (
            select(CancellationCharge)
            .where(CancellationCharge.trip_id == trip_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_trip_id_for_update(
        self, trip_id: uuid.UUID
    ) -> CancellationCharge | None:
        """Lock and fetch the `CancellationCharge` for `trip_id`, if any."""
        stmt = (
            select(CancellationCharge)
            .where(CancellationCharge.trip_id == trip_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
