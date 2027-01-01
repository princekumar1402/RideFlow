"""
RideFlow — Admin Settlement Batch Service (Milestone 21.1)

Orchestrates persisted `SettlementBatch` and `SettlementBatchItem` creation,
at-most-once payout execution via `PayoutService`, and failed-item retries.

Invariants preserved:
- Canonical lock order: DriverProfile -> DriverPayout -> DriverBalance -> DriverLedgerEntry
- Multi-driver batches lock in deterministic `driver_profile_id` ascending order
- No `PayoutGateway.create_payout` calls inside an open DB transaction
- Reuses `PayoutService.approve_and_submit_payout` two-tx lease fencing
- Simulated payouts (`FakePayoutGatewayAdapter`) are strictly blocked in production/staging
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.modules.drivers.models import DriverProfile
from app.modules.drivers.repository import DriverRepository
from app.modules.payments.audit import record_financial_audit_log_in_tx
from app.modules.payments.models import (
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutMethod,
    FinancialAuditLog,
    LedgerEntryType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    SettlementBatch,
    SettlementBatchItem,
    SettlementBatchItemStatus,
    SettlementBatchStatus,
    compute_driver_balance_snapshot,
)
from app.modules.payments.payout_gateway import PayoutGateway, get_payout_gateway
from app.modules.payments.payouts import (
    PayoutLeaseError,
    PayoutService,
    _append_payout_ledger_entry_and_sync_balance,
)
from app.modules.payments.repository import EarningsRepository, PayoutRepository
from app.modules.payments.schemas import (
    SettlementBatchCreateRequest,
    SettlementBatchDetailRead,
    SettlementBatchItemRead,
    SettlementBatchRead,
)
from app.modules.payments.service import (
    PaymentError,
    PaymentGatewayRejectedError,
    PaymentGatewayUncertainError,
    PaymentNotFoundError,
    PaymentStateConflictError,
    PaymentValidationError,
    UnauthorizedPaymentAccessError,
)
from app.modules.users.models import User, UserRole
from app.schemas.pagination import PaginatedResponse

logger = logging.getLogger(__name__)

_SECRET_PATTERN = re.compile(r"(rzp_[a-zA-Z0-9_]+|Bearer\s+[A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE)


def sanitize_settlement_error(message: str | None) -> str | None:
    """Strip sensitive tokens/whitespace and bound stored error messages."""
    if not message:
        return None
    cleaned = _SECRET_PATTERN.sub("[REDACTED]", " ".join(message.split()))
    return cleaned[:300] if cleaned else None


class SettlementService:
    """Admin-only settlement batch orchestration built on `PayoutService`."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        gateway: PayoutGateway | None = None,
    ) -> None:
        self.session = session
        self._gateway_override = gateway
        self.driver_repo = DriverRepository(session)
        self.earnings_repo = EarningsRepository(session)
        self.payout_repo = PayoutRepository(session)

    @property
    def gateway(self) -> PayoutGateway:
        return self._gateway_override or get_payout_gateway()

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _validate_idempotency_key(raw: str | None) -> str:
        if raw is None or not raw.strip():
            raise PaymentValidationError("Idempotency-Key header is required.")
        cleaned = raw.strip()
        if len(cleaned) > 128:
            raise PaymentValidationError("Idempotency-Key must not exceed 128 characters.")
        return cleaned

    async def _load_batch_with_items(
        self, batch_id: uuid.UUID
    ) -> SettlementBatch | None:
        stmt = (
            select(SettlementBatch)
            .options(selectinload(SettlementBatch.items))
            .where(SettlementBatch.id == batch_id)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def _load_batch_by_idempotency(
        self, idem_key: str
    ) -> SettlementBatch | None:
        stmt = (
            select(SettlementBatch)
            .options(selectinload(SettlementBatch.items))
            .where(SettlementBatch.idempotency_key == idem_key)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    def _compute_batch_status(
        self, items: list[SettlementBatchItem]
    ) -> tuple[SettlementBatchStatus, int, int]:
        succeeded = sum(1 for i in items if i.item_status == SettlementBatchItemStatus.PAID)
        failed = sum(1 for i in items if i.item_status == SettlementBatchItemStatus.FAILED)
        processing = sum(
            1
            for i in items
            if i.item_status in {SettlementBatchItemStatus.PROCESSING, SettlementBatchItemStatus.PENDING}
        )
        total = len(items)
        if total == 0:
            return SettlementBatchStatus.COMPLETED, 0, 0
        if failed == 0 and succeeded == total:
            return SettlementBatchStatus.COMPLETED, succeeded, failed
        if failed == total and succeeded == 0 and processing == 0:
            return SettlementBatchStatus.FAILED, succeeded, failed
        if failed > 0:
            return SettlementBatchStatus.PARTIALLY_FAILED, succeeded, failed
        return SettlementBatchStatus.PROCESSING, succeeded, failed

    async def _execute_batch_items(
        self,
        *,
        current_user: User,
        batch_id: uuid.UUID,
        item_ids: list[uuid.UUID],
        gateway: PayoutGateway,
    ) -> SettlementBatchDetailRead:
        payout_service = PayoutService(self.session, gateway=gateway)

        # Load item -> payout mapping cleanly before external calls
        stmt = (
            select(SettlementBatchItem)
            .where(
                SettlementBatchItem.batch_id == batch_id,
                SettlementBatchItem.id.in_(item_ids),
            )
            .order_by(SettlementBatchItem.driver_profile_id.asc(), SettlementBatchItem.id.asc())
        )
        target_items = list((await self.session.execute(stmt)).scalars().all())
        target_pairs = [(item.id, item.payout_id) for item in target_items]

        outcomes: dict[uuid.UUID, tuple[SettlementBatchItemStatus, str | None]] = {}
        for item_id, payout_id in target_pairs:
            try:
                result = await payout_service.approve_and_submit_payout(
                    current_user=current_user,
                    payout_id=payout_id,
                )
                if result.status == PayoutStatus.PAID:
                    outcomes[item_id] = (SettlementBatchItemStatus.PAID, None)
                elif result.status == PayoutStatus.PROCESSING:
                    outcomes[item_id] = (SettlementBatchItemStatus.PROCESSING, None)
                else:
                    outcomes[item_id] = (
                        SettlementBatchItemStatus.FAILED,
                        sanitize_settlement_error(result.failure_reason or f"Payout ended in '{result.status.value}'."),
                    )
            except PaymentGatewayUncertainError as exc:
                outcomes[item_id] = (
                    SettlementBatchItemStatus.FAILED,
                    sanitize_settlement_error(str(exc)),
                )
            except (PaymentGatewayRejectedError, PaymentError, PayoutLeaseError) as exc:
                outcomes[item_id] = (
                    SettlementBatchItemStatus.FAILED,
                    sanitize_settlement_error(str(exc)),
                )

        # Finalize item statuses & batch counters in Tx 2
        now = datetime.now(timezone.utc)
        async with self._transaction():
            batch = (
                await self.session.execute(
                    select(SettlementBatch)
                    .options(selectinload(SettlementBatch.items))
                    .where(SettlementBatch.id == batch_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            assert batch is not None
            for batch_item in batch.items:
                if batch_item.id in outcomes:
                    new_status, err_msg = outcomes[batch_item.id]
                    batch_item.item_status = new_status
                    batch_item.error_message = err_msg

            new_batch_status, succeeded, failed = self._compute_batch_status(batch.items)
            batch.status = new_batch_status
            batch.succeeded_count = succeeded
            batch.failed_count = failed
            if new_batch_status in {
                SettlementBatchStatus.COMPLETED,
                SettlementBatchStatus.PARTIALLY_FAILED,
                SettlementBatchStatus.FAILED,
            }:
                batch.completed_at = now
            await self.session.flush()
            await self.session.refresh(batch)

        final_batch = await self._load_batch_with_items(batch_id)
        assert final_batch is not None
        return SettlementBatchDetailRead.model_validate(final_batch)

    async def create_and_process_batch(
        self,
        *,
        current_user: User,
        idempotency_key: str,
        payload: SettlementBatchCreateRequest,
    ) -> tuple[SettlementBatchDetailRead, bool]:
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        idem_key = self._validate_idempotency_key(idempotency_key)
        if payload.payout_ids is not None and payload.driver_profile_ids is not None:
            raise PaymentValidationError(
                "Specify either payout_ids or driver_profile_ids, not both."
            )

        gw = self.gateway
        existing = await self._load_batch_by_idempotency(idem_key)
        if existing is not None:
            if existing.provider != gw.provider:
                raise PaymentStateConflictError(
                    "Idempotency-Key reused with a different payout provider."
                )
            if payload.payout_ids is not None:
                existing_pids = {item.payout_id for item in existing.items}
                if existing_pids != set(payload.payout_ids):
                    raise PaymentStateConflictError(
                        "Idempotency-Key reused with different payout_ids."
                    )
            return SettlementBatchDetailRead.model_validate(existing), False

        now = datetime.now(timezone.utc)
        batch_id = uuid.uuid4()
        batch_ref = f"rf_batch_{batch_id.hex[:16]}"
        created_item_ids: list[uuid.UUID] = []

        try:
            async with self._transaction():
                batch = SettlementBatch(
                    id=batch_id,
                    batch_reference=batch_ref,
                    idempotency_key=idem_key,
                    provider=gw.provider,
                    status=SettlementBatchStatus.PROCESSING,
                    total_payouts_count=0,
                    succeeded_count=0,
                    failed_count=0,
                    total_amount_paise=0,
                    currency=settings.PAYOUT_CURRENCY,
                    created_by_user_id=current_user.id,
                    started_at=now,
                    notes=payload.notes,
                )
                self.session.add(batch)
                await self.session.flush()

                staged_items: list[SettlementBatchItem] = []

                if payload.payout_ids is not None:
                    # Explicit payout_ids path: lock in deterministic (driver_profile_id, payout_id) order
                    rows = list(
                        (
                            await self.session.execute(
                                select(DriverPayout).where(
                                    DriverPayout.id.in_(payload.payout_ids)
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    by_id = {r.id: r for r in rows}
                    for req_pid in payload.payout_ids:
                        if req_pid not in by_id:
                            raise PaymentNotFoundError(f"Payout '{req_pid}' not found.")

                    sorted_payouts = sorted(
                        rows, key=lambda p: (str(p.driver_profile_id), str(p.id))
                    )
                    for meta_p in sorted_payouts:
                        await self.driver_repo.get_by_id_for_update(
                            meta_p.driver_profile_id
                        )
                        payout = await self.payout_repo.get_payout_by_id_for_update(
                            meta_p.id
                        )
                        assert payout is not None
                        if payout.provider != gw.provider:
                            raise PaymentStateConflictError(
                                f"Payout '{payout.id}' provider '{payout.provider.value}' "
                                f"does not match active settlement provider '{gw.provider.value}'."
                            )
                        if payout.status != PayoutStatus.PENDING:
                            raise PaymentStateConflictError(
                                f"Payout '{payout.id}' is '{payout.status.value}' and cannot be batched."
                            )
                        already_batched = (
                            await self.session.execute(
                                select(SettlementBatchItem.id).where(
                                    SettlementBatchItem.payout_id == payout.id
                                )
                            )
                        ).scalar_one_or_none()
                        if already_batched is not None:
                            raise PaymentStateConflictError(
                                f"Payout '{payout.id}' already belongs to a settlement batch."
                            )

                        method = await self.payout_repo.get_method_by_id(
                            payout.payout_method_id
                        )
                        if (
                            method is None
                            or not method.is_active
                            or method.verification_status
                            != PayoutMethodVerificationStatus.VERIFIED
                        ):
                            raise PaymentStateConflictError(
                                f"Payout '{payout.id}' does not have an active verified payout method."
                            )

                        balance = await self.earnings_repo.get_or_create_balance_for_update(
                            payout.driver_profile_id, currency=payout.currency
                        )
                        entries = await self.earnings_repo.list_all_ledger_entries_for_driver(
                            payout.driver_profile_id
                        )
                        payouts = await self.earnings_repo.list_payouts_for_driver(
                            payout.driver_profile_id
                        )
                        snap = compute_driver_balance_snapshot(
                            entries,
                            payouts,
                            pending_earnings_paise=balance.pending_earnings_paise,
                        )
                        if snap.deficit_paise > 0:
                            raise PaymentStateConflictError(
                                f"Driver '{payout.driver_profile_id}' has a negative balance deficit."
                            )

                        item = SettlementBatchItem(
                            batch_id=batch.id,
                            payout_id=payout.id,
                            driver_profile_id=payout.driver_profile_id,
                            amount_paise=payout.amount_paise,
                            item_status=SettlementBatchItemStatus.PENDING,
                        )
                        self.session.add(item)
                        staged_items.append(item)
                else:
                    # Eligible-driver sweep path: deterministic driver_profile_id order
                    dp_stmt = select(DriverProfile.id).order_by(DriverProfile.id.asc())
                    if payload.driver_profile_ids is not None:
                        dp_stmt = dp_stmt.where(
                            DriverProfile.id.in_(payload.driver_profile_ids)
                        )
                    candidate_ids = list((await self.session.execute(dp_stmt)).scalars().all())

                    for dp_id in candidate_ids:
                        if len(staged_items) >= payload.limit:
                            break
                        profile = await self.driver_repo.get_by_id_for_update(dp_id)
                        if profile is None:
                            continue
                        balance = await self.earnings_repo.get_or_create_balance_for_update(
                            profile.id, currency=settings.PAYOUT_CURRENCY
                        )
                        entries = await self.earnings_repo.list_all_ledger_entries_for_driver(
                            profile.id
                        )
                        payouts = await self.earnings_repo.list_payouts_for_driver(
                            profile.id
                        )
                        snap = compute_driver_balance_snapshot(
                            entries,
                            payouts,
                            pending_earnings_paise=balance.pending_earnings_paise,
                        )
                        if (
                            snap.deficit_paise > 0
                            or snap.available_balance_paise < settings.PAYOUT_MIN_AMOUNT_PAISE
                        ):
                            continue

                        methods = await self.payout_repo.list_methods_for_driver(
                            profile.id
                        )
                        method = next(
                            (
                                m
                                for m in methods
                                if m.is_primary
                                and m.is_active
                                and m.verification_status
                                == PayoutMethodVerificationStatus.VERIFIED
                                and m.provider == gw.provider
                            ),
                            None,
                        )
                        if method is None:
                            continue

                        payout_amount = snap.available_balance_paise
                        new_payout = DriverPayout(
                            driver_profile_id=profile.id,
                            payout_method_id=method.id,
                            initiated_by_user_id=current_user.id,
                            provider=gw.provider,
                            status=PayoutStatus.PENDING,
                            amount_paise=payout_amount,
                            currency=settings.PAYOUT_CURRENCY,
                            idempotency_key=f"batch:{batch.id}:drv:{profile.id}",
                        )
                        await self.payout_repo.create_payout(new_payout)
                        await _append_payout_ledger_entry_and_sync_balance(
                            session=self.session,
                            earnings_repo=self.earnings_repo,
                            balance=balance,
                            entry=DriverLedgerEntry(
                                driver_profile_id=profile.id,
                                entry_type=LedgerEntryType.PAYOUT_RESERVE_DEBIT,
                                amount_paise=-payout_amount,
                                currency=settings.PAYOUT_CURRENCY,
                                idempotency_key=f"payout_res:payout:{new_payout.id}",
                                payout_id=new_payout.id,
                                created_by_user_id=current_user.id,
                                description=(
                                    f"Settlement batch {batch_ref} reservation for payout {new_payout.id}"
                                ),
                            ),
                            reserved_delta=payout_amount,
                        )

                        item = SettlementBatchItem(
                            batch_id=batch.id,
                            payout_id=new_payout.id,
                            driver_profile_id=profile.id,
                            amount_paise=payout_amount,
                            item_status=SettlementBatchItemStatus.PENDING,
                        )
                        self.session.add(item)
                        staged_items.append(item)

                if not staged_items:
                    raise PaymentValidationError(
                        "No eligible payouts or drivers met settlement criteria."
                    )

                await self.session.flush()
                batch.total_payouts_count = len(staged_items)
                batch.total_amount_paise = sum(i.amount_paise for i in staged_items)
                created_item_ids = [i.id for i in staged_items]

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=current_user.id,
                    action="create_settlement_batch",
                    entity_type="settlement_batch",
                    entity_id=str(batch.id),
                    idempotency_key=f"settlement_create:{idem_key}"[:160],
                    reason=f"Created settlement batch {batch_ref} with {len(staged_items)} item(s)",
                    before_state=None,
                    after_state={
                        "batch_reference": batch_ref,
                        "provider": gw.provider.value,
                        "total_payouts_count": batch.total_payouts_count,
                        "total_amount_paise": batch.total_amount_paise,
                    },
                )
        except IntegrityError as exc:
            raise PaymentStateConflictError(
                "Settlement batch conflicts with an existing idempotency key or already-batched payout."
            ) from exc

        detail = await self._execute_batch_items(
            current_user=current_user,
            batch_id=batch_id,
            item_ids=created_item_ids,
            gateway=gw,
        )
        return detail, True

    async def list_batches(
        self,
        *,
        current_user: User,
        status: SettlementBatchStatus | None = None,
        provider: PayoutProvider | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> PaginatedResponse[SettlementBatchRead]:
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        if created_from and created_to and created_from > created_to:
            raise PaymentValidationError("created_from must be <= created_to.")

        filters = []
        if status is not None:
            filters.append(SettlementBatch.status == status)
        if provider is not None:
            filters.append(SettlementBatch.provider == provider)
        if created_from is not None:
            filters.append(SettlementBatch.created_at >= created_from)
        if created_to is not None:
            filters.append(SettlementBatch.created_at <= created_to)

        total = int(
            (
                await self.session.execute(
                    select(func.count(SettlementBatch.id)).where(*filters)
                )
            ).scalar_one()
        )
        rows = list(
            (
                await self.session.execute(
                    select(SettlementBatch)
                    .where(*filters)
                    .order_by(SettlementBatch.created_at.desc(), SettlementBatch.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
            )
            .scalars()
            .all()
        )
        return PaginatedResponse[SettlementBatchRead](
            items=[SettlementBatchRead.model_validate(r) for r in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_batch(
        self,
        *,
        current_user: User,
        batch_id: uuid.UUID,
    ) -> SettlementBatchDetailRead:
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        batch = await self._load_batch_with_items(batch_id)
        if batch is None:
            raise PaymentNotFoundError(f"Settlement batch '{batch_id}' not found.")
        return SettlementBatchDetailRead.model_validate(batch)

    async def retry_failed_items(
        self,
        *,
        current_user: User,
        batch_id: uuid.UUID,
        idempotency_key: str,
    ) -> SettlementBatchDetailRead:
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        idem_key = self._validate_idempotency_key(idempotency_key)
        gw = self.gateway

        scoped_audit_key = f"settlement_retry:{batch_id}:{idem_key}"[:160]
        existing_audit = (
            await self.session.execute(
                select(FinancialAuditLog).where(
                    FinancialAuditLog.action == "retry_settlement_batch",
                    FinancialAuditLog.idempotency_key == scoped_audit_key,
                )
            )
        ).scalar_one_or_none()
        if existing_audit is not None:
            return await self.get_batch(current_user=current_user, batch_id=batch_id)

        retry_item_ids: list[uuid.UUID] = []
        async with self._transaction():
            batch = (
                await self.session.execute(
                    select(SettlementBatch)
                    .where(SettlementBatch.id == batch_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if batch is None:
                raise PaymentNotFoundError(f"Settlement batch '{batch_id}' not found.")
            if batch.status == SettlementBatchStatus.PROCESSING:
                raise PaymentStateConflictError(
                    "Settlement batch retry or processing is already in progress."
                )
            if batch.provider != gw.provider:
                raise PaymentStateConflictError(
                    f"Batch provider '{batch.provider.value}' does not match active provider '{gw.provider.value}'."
                )

            failed_items = list(
                (
                    await self.session.execute(
                        select(SettlementBatchItem)
                        .where(
                            SettlementBatchItem.batch_id == batch_id,
                            SettlementBatchItem.item_status
                            == SettlementBatchItemStatus.FAILED,
                        )
                        .order_by(
                            SettlementBatchItem.driver_profile_id.asc(),
                            SettlementBatchItem.id.asc(),
                        )
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                )
                .scalars()
                .all()
            )
            if not failed_items:
                raise PaymentStateConflictError(
                    "No failed items available to retry in this settlement batch."
                )

            for item in failed_items:
                await self.driver_repo.get_by_id_for_update(item.driver_profile_id)
                existing_payout = await self.payout_repo.get_payout_by_id_for_update(
                    item.payout_id
                )
                assert existing_payout is not None

                if existing_payout.status in {
                    PayoutStatus.PENDING,
                    PayoutStatus.APPROVED,
                    PayoutStatus.PROCESSING,
                }:
                    item.item_status = SettlementBatchItemStatus.PROCESSING
                    item.error_message = None
                    retry_item_ids.append(item.id)
                    continue

                if existing_payout.status == PayoutStatus.PAID:
                    item.item_status = SettlementBatchItemStatus.PAID
                    item.error_message = None
                    continue

                # Terminal FAILED/REVERSED/CANCELLED: create a fresh DriverPayout + reservation
                balance = await self.earnings_repo.get_or_create_balance_for_update(
                    item.driver_profile_id, currency=batch.currency
                )
                entries = await self.earnings_repo.list_all_ledger_entries_for_driver(
                    item.driver_profile_id
                )
                payouts = await self.earnings_repo.list_payouts_for_driver(
                    item.driver_profile_id
                )
                snap = compute_driver_balance_snapshot(
                    entries,
                    payouts,
                    pending_earnings_paise=balance.pending_earnings_paise,
                )
                if snap.deficit_paise > 0 or snap.available_balance_paise < item.amount_paise:
                    item.error_message = "Insufficient available balance for retry."
                    continue

                method = await self.payout_repo.get_method_by_id(
                    existing_payout.payout_method_id
                )
                if (
                    method is None
                    or not method.is_active
                    or method.verification_status
                    != PayoutMethodVerificationStatus.VERIFIED
                ):
                    item.error_message = "Payout method is no longer active or verified."
                    continue

                new_payout = DriverPayout(
                    driver_profile_id=item.driver_profile_id,
                    payout_method_id=method.id,
                    initiated_by_user_id=current_user.id,
                    provider=gw.provider,
                    status=PayoutStatus.PENDING,
                    amount_paise=item.amount_paise,
                    currency=batch.currency,
                    idempotency_key=f"batch_retry:{batch.id}:{item.id}:{idem_key}"[:128],
                )
                await self.payout_repo.create_payout(new_payout)
                await _append_payout_ledger_entry_and_sync_balance(
                    session=self.session,
                    earnings_repo=self.earnings_repo,
                    balance=balance,
                    entry=DriverLedgerEntry(
                        driver_profile_id=item.driver_profile_id,
                        entry_type=LedgerEntryType.PAYOUT_RESERVE_DEBIT,
                        amount_paise=-item.amount_paise,
                        currency=batch.currency,
                        idempotency_key=f"payout_res:payout:{new_payout.id}",
                        payout_id=new_payout.id,
                        created_by_user_id=current_user.id,
                        description=(
                            f"Settlement batch {batch.batch_reference} retry reservation for payout {new_payout.id}"
                        ),
                    ),
                    reserved_delta=item.amount_paise,
                )
                item.payout_id = new_payout.id
                item.item_status = SettlementBatchItemStatus.PROCESSING
                item.error_message = None
                retry_item_ids.append(item.id)

            batch.status = SettlementBatchStatus.PROCESSING
            batch.completed_at = None
            await record_financial_audit_log_in_tx(
                self.session,
                admin_user_id=current_user.id,
                action="retry_settlement_batch",
                entity_type="settlement_batch",
                entity_id=str(batch.id),
                idempotency_key=scoped_audit_key,
                reason=f"Retrying {len(retry_item_ids)} failed item(s) in batch {batch.batch_reference}",
                before_state={"failed_count": batch.failed_count},
                after_state={"retried_item_ids": [str(i) for i in retry_item_ids]},
            )

        if not retry_item_ids:
            # All failed items were skipped due to balance/method ineligibility; finalize status
            async with self._transaction():
                batch = await self._load_batch_with_items(batch_id)
                assert batch is not None
                new_status, succeeded, failed = self._compute_batch_status(batch.items)
                batch.status = new_status
                batch.succeeded_count = succeeded
                batch.failed_count = failed
                batch.completed_at = datetime.now(timezone.utc)
            return await self.get_batch(current_user=current_user, batch_id=batch_id)

        return await self._execute_batch_items(
            current_user=current_user,
            batch_id=batch_id,
            item_ids=retry_item_ids,
            gateway=gw,
        )
