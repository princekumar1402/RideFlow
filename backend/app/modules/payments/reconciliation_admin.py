"""
RideFlow — Admin Financial Reconciliation Query, Resolution & Audit Service
(Milestone 10, Phase 6B)

Enforces:
- Strict ADMIN-only RBAC
- Canonical lock ordering:
  DriverProfile -> Trip -> Payment -> Refund -> DriverPayout -> WebhookEvent
  -> DriverBalance -> DriverLedgerEntry -> FinancialDiscrepancy -> FinancialAuditLog
- Fresh DB revalidation before `repair_missing_earning`, `repair_missing_reversal`,
  and `confirm_resolved`
- Separation-of-duties checks on payout approvals/initiations and manual adjustments
- Scoped `Idempotency-Key` + parameter mismatch detection (`409 Conflict`)
- Atomic append-only `FinancialAuditLog` recording
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.pagination import PaginatedResponse

from app.modules.drivers.repository import DriverRepository
from app.modules.fares.models import TripFare
from app.modules.fares.repository import FareRepository
from app.modules.payments.earnings import EarningsService
from app.modules.payments.gateway import sanitize_gateway_payload
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    DiscrepancyCode,
    DiscrepancySeverity,
    DiscrepancyStatus,
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    FinancialAuditLog,
    FinancialDiscrepancy,
    FinancialReconciliationRun,
    FinancialReconciliationRunFinding,
    LedgerEntryType,
    Payment,
    PaymentMethod,
    PaymentStatus,
    ReconciliationRunStatus,
    ReconciliationRunType,
    Refund,
    RefundStatus,
    WebhookEvent,
    WebhookProcessingStatus,
    compute_driver_balance_snapshot,
)
from app.modules.payments.repository import (
    EarningsRepository,
    PaymentRepository,
    PayoutRepository,
    RefundRepository,
)
from app.modules.payments.schemas import (
    DiscrepancyResolveRequest,
    FinancialAuditLogRead,
    FinancialDiscrepancyDetailRead,
    FinancialDiscrepancyRead,
    FinancialReconciliationRunDetailRead,
    FinancialReconciliationRunFindingRead,
    FinancialReconciliationRunRead,
)
from app.modules.payments.service import (
    PaymentNotFoundError,
    PaymentStateConflictError,
    PaymentValidationError,
    UnauthorizedPaymentAccessError,
)
from app.modules.trips.repository import TripRepository
from app.modules.users.models import User, UserRole


class FinancialReconciliationAdminService:
    """Admin-only inspection and safe resolution workflows for Phase 6B."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.driver_repo = DriverRepository(session)
        self.trip_repo = TripRepository(session)
        self.fare_repo = FareRepository(session)
        self.payment_repo = PaymentRepository(session)
        self.refund_repo = RefundRepository(session)
        self.payout_repo = PayoutRepository(session)
        self.earnings_repo = EarningsRepository(session)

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
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")

    @staticmethod
    def _validate_idempotency_key(idempotency_key: str) -> str:
        cleaned = (idempotency_key or "").strip()
        if not cleaned or len(cleaned) > 128:
            raise PaymentValidationError(
                "Idempotency-Key header is required and must be 1..128 characters."
            )
        return cleaned

    @staticmethod
    def _bound_pagination(limit: int, offset: int) -> tuple[int, int]:
        return max(1, min(limit, 100)), max(0, offset)

    # ------------------------------------------------------------------
    # Read / Inspection Endpoints
    # ------------------------------------------------------------------
    async def list_runs(
        self,
        *,
        current_user: User,
        status: ReconciliationRunStatus | None = None,
        run_type: ReconciliationRunType | None = None,
        started_from: datetime | None = None,
        started_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[FinancialReconciliationRunRead]:
        self._require_admin(current_user)
        lim, off = self._bound_pagination(limit, offset)
        conditions = []
        if status is not None:
            conditions.append(FinancialReconciliationRun.status == status)
        if run_type is not None:
            conditions.append(FinancialReconciliationRun.run_type == run_type)
        if started_from is not None:
            conditions.append(FinancialReconciliationRun.started_at >= started_from)
        if started_to is not None:
            conditions.append(FinancialReconciliationRun.started_at <= started_to)

        count_stmt = select(func.count(FinancialReconciliationRun.id))
        stmt = select(FinancialReconciliationRun)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            stmt = stmt.where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            stmt.order_by(
                FinancialReconciliationRun.started_at.desc(),
                FinancialReconciliationRun.id.desc(),
            )
            .limit(lim)
            .offset(off)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return PaginatedResponse[FinancialReconciliationRunRead](
            items=[FinancialReconciliationRunRead.model_validate(r) for r in rows],
            total=total,
            limit=lim,
            offset=off,
        )

    async def get_run_detail(
        self, *, current_user: User, run_id: uuid.UUID
    ) -> FinancialReconciliationRunDetailRead:
        self._require_admin(current_user)
        run_row = await self.session.get(FinancialReconciliationRun, run_id)
        if run_row is None:
            raise PaymentNotFoundError(f"Reconciliation run '{run_id}' not found.")
        findings = (
            await self.session.execute(
                select(FinancialReconciliationRunFinding)
                .where(FinancialReconciliationRunFinding.run_id == run_id)
                .order_by(FinancialReconciliationRunFinding.observed_at.asc())
            )
        ).scalars().all()
        base = FinancialReconciliationRunRead.model_validate(run_row)
        return FinancialReconciliationRunDetailRead(
            **base.model_dump(),
            findings=[
                FinancialReconciliationRunFindingRead.model_validate(f)
                for f in findings
            ],
        )

    async def list_discrepancies(
        self,
        *,
        current_user: User,
        status: DiscrepancyStatus | None = None,
        severity: DiscrepancySeverity | None = None,
        discrepancy_code: DiscrepancyCode | None = None,
        entity_type: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[FinancialDiscrepancyRead]:
        self._require_admin(current_user)
        lim, off = self._bound_pagination(limit, offset)
        conditions = []
        if status is not None:
            conditions.append(FinancialDiscrepancy.status == status)
        if severity is not None:
            conditions.append(FinancialDiscrepancy.severity == severity)
        if discrepancy_code is not None:
            conditions.append(FinancialDiscrepancy.discrepancy_code == discrepancy_code)
        if entity_type is not None:
            conditions.append(FinancialDiscrepancy.entity_type == entity_type)

        count_stmt = select(func.count(FinancialDiscrepancy.id))
        stmt = select(FinancialDiscrepancy)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            stmt = stmt.where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            stmt.order_by(
                FinancialDiscrepancy.created_at.desc(),
                FinancialDiscrepancy.id.desc(),
            )
            .limit(lim)
            .offset(off)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return PaginatedResponse[FinancialDiscrepancyRead](
            items=[FinancialDiscrepancyRead.model_validate(r) for r in rows],
            total=total,
            limit=lim,
            offset=off,
        )

    async def get_discrepancy_detail(
        self, *, current_user: User, discrepancy_id: uuid.UUID
    ) -> FinancialDiscrepancyDetailRead:
        self._require_admin(current_user)
        disc = await self.session.get(FinancialDiscrepancy, discrepancy_id)
        if disc is None:
            raise PaymentNotFoundError(f"Discrepancy '{discrepancy_id}' not found.")
        obs = (
            await self.session.execute(
                select(FinancialReconciliationRunFinding)
                .where(
                    FinancialReconciliationRunFinding.discrepancy_id == discrepancy_id
                )
                .order_by(FinancialReconciliationRunFinding.observed_at.asc())
            )
        ).scalars().all()
        base = FinancialDiscrepancyRead.model_validate(disc)
        return FinancialDiscrepancyDetailRead(
            **base.model_dump(),
            observations=[
                FinancialReconciliationRunFindingRead.model_validate(o) for o in obs
            ],
        )

    @staticmethod
    def _normalize_utc(dt: datetime | None) -> datetime | None:
        if dt is None:
            return None
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    async def list_audit_logs(
        self,
        *,
        current_user: User,
        action: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        admin_user_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[FinancialAuditLogRead]:
        self._require_admin(current_user)
        norm_from = self._normalize_utc(created_from)
        norm_to = self._normalize_utc(created_to)
        if norm_from is not None and norm_to is not None and norm_from > norm_to:
            raise PaymentValidationError(
                "created_from must be less than or equal to created_to."
            )
        lim, off = self._bound_pagination(limit, offset)
        conditions = []
        if action is not None:
            conditions.append(FinancialAuditLog.action == action)
        if entity_type is not None:
            conditions.append(FinancialAuditLog.entity_type == entity_type)
        if entity_id is not None:
            conditions.append(FinancialAuditLog.entity_id == entity_id)
        if admin_user_id is not None:
            conditions.append(FinancialAuditLog.admin_user_id == admin_user_id)
        if norm_from is not None:
            conditions.append(FinancialAuditLog.created_at >= norm_from)
        if norm_to is not None:
            conditions.append(FinancialAuditLog.created_at <= norm_to)

        count_stmt = select(func.count(FinancialAuditLog.id))
        stmt = select(FinancialAuditLog)
        if conditions:
            count_stmt = count_stmt.where(*conditions)
            stmt = stmt.where(*conditions)
        total = int((await self.session.execute(count_stmt)).scalar_one())
        stmt = (
            stmt.order_by(
                FinancialAuditLog.created_at.desc(),
                FinancialAuditLog.id.desc(),
            )
            .limit(lim)
            .offset(off)
        )
        rows = (await self.session.execute(stmt)).scalars().all()
        return PaginatedResponse[FinancialAuditLogRead](
            items=[FinancialAuditLogRead.model_validate(r) for r in rows],
            total=total,
            limit=lim,
            offset=off,
        )

    # ------------------------------------------------------------------
    # Safe Discrepancy Resolution & Atomic Audit Logging
    # ------------------------------------------------------------------
    async def resolve_discrepancy(
        self,
        *,
        current_user: User,
        discrepancy_id: uuid.UUID,
        idempotency_key: str,
        payload: DiscrepancyResolveRequest,
    ) -> tuple[FinancialDiscrepancyRead, bool]:
        self._require_admin(current_user)
        cleaned_key = self._validate_idempotency_key(idempotency_key)
        scoped_key = f"fin_res:{discrepancy_id}:{cleaned_key}"

        # Un-locked metadata lookup to plan canonical lock acquisition order
        disc_meta = await self.session.get(FinancialDiscrepancy, discrepancy_id)
        if disc_meta is None:
            raise PaymentNotFoundError(f"Discrepancy '{discrepancy_id}' not found.")

        async with self._transaction():
            # Fast-path idempotency check (after acquiring domain locks or before if already logged)
            existing_audit = (
                await self.session.execute(
                    select(FinancialAuditLog).where(
                        FinancialAuditLog.action == "resolve_discrepancy",
                        FinancialAuditLog.entity_id == str(discrepancy_id),
                        FinancialAuditLog.idempotency_key == scoped_key,
                    )
                )
            ).scalar_one_or_none()
            if existing_audit is not None:
                prev_action = (existing_audit.after_state or {}).get("resolution_action")
                if prev_action != payload.action or existing_audit.reason != payload.reason:
                    raise PaymentStateConflictError(
                        "Idempotency-Key reused with different resolution parameters."
                    )
                locked_disc = (
                    await self.session.execute(
                        select(FinancialDiscrepancy)
                        .where(FinancialDiscrepancy.id == discrepancy_id)
                        .with_for_update()
                    )
                ).scalar_one()
                return FinancialDiscrepancyRead.model_validate(locked_disc), False

            # Acquire domain locks in canonical M1-M10 order BEFORE locking FinancialDiscrepancy
            domain_ctx = await self._lock_and_inspect_domain_entities(
                disc_meta=disc_meta,
                current_user=current_user,
            )

            disc = (
                await self.session.execute(
                    select(FinancialDiscrepancy)
                    .where(FinancialDiscrepancy.id == discrepancy_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            ).scalar_one_or_none()
            if disc is None:
                raise PaymentNotFoundError(f"Discrepancy '{discrepancy_id}' not found.")

            # Re-check idempotency inside the lock in case a concurrent same-key request
            # committed while we waited on domain/discrepancy locks.
            concurrent_audit = (
                await self.session.execute(
                    select(FinancialAuditLog).where(
                        FinancialAuditLog.action == "resolve_discrepancy",
                        FinancialAuditLog.entity_id == str(discrepancy_id),
                        FinancialAuditLog.idempotency_key == scoped_key,
                    )
                )
            ).scalar_one_or_none()
            if concurrent_audit is not None:
                prev_action = (concurrent_audit.after_state or {}).get("resolution_action")
                if prev_action != payload.action or concurrent_audit.reason != payload.reason:
                    raise PaymentStateConflictError(
                        "Idempotency-Key reused with different resolution parameters."
                    )
                return FinancialDiscrepancyRead.model_validate(disc), False

            if disc.status != DiscrepancyStatus.OPEN:
                raise PaymentStateConflictError(
                    f"Discrepancy is already '{disc.status.value}' and cannot be modified."
                )

            pg_now = await self.payment_repo.get_db_now()
            before_state = sanitize_gateway_payload(
                {
                    "status": disc.status.value,
                    "discrepancy_code": disc.discrepancy_code.value,
                    "occurrence_count": disc.occurrence_count,
                    "expected_amount_paise": disc.expected_amount_paise,
                    "actual_amount_paise": disc.actual_amount_paise,
                }
            )
            extra_audit_state: dict[str, str] = {}

            if payload.action == "repair_missing_earning":
                if disc.discrepancy_code != DiscrepancyCode.MISSING_TRIP_EARNING_ENTRY:
                    raise PaymentStateConflictError(
                        "repair_missing_earning is only valid for MISSING_TRIP_EARNING_ENTRY."
                    )
                trip = domain_ctx.get("trip")
                if trip is None:
                    raise PaymentStateConflictError("Target Trip no longer exists.")
                existing_entry = await self.earnings_repo.get_trip_earning_entry(trip.id)
                if existing_entry is not None:
                    raise PaymentStateConflictError(
                        "Trip earning entry already exists; use confirm_resolved."
                    )
                outcome, entry = await EarningsService(
                    self.session
                ).record_trip_earning_in_tx(trip_id=trip.id)
                if outcome != "recorded" or entry is None:
                    raise PaymentStateConflictError(
                        f"Cannot repair trip earning: {outcome}."
                    )
                extra_audit_state["repaired_ledger_entry_id"] = str(entry.id)
                disc.status = DiscrepancyStatus.RESOLVED

            elif payload.action == "repair_missing_reversal":
                if disc.discrepancy_code != DiscrepancyCode.MISSING_REFUND_REVERSAL_ENTRY:
                    raise PaymentStateConflictError(
                        "repair_missing_reversal is only valid for MISSING_REFUND_REVERSAL_ENTRY."
                    )
                payment = domain_ctx.get("payment")
                refund = domain_ctx.get("refund")
                if payment is None or refund is None:
                    raise PaymentStateConflictError(
                        "Target Payment or Refund no longer exists."
                    )
                if payment.method != PaymentMethod.ONLINE_GATEWAY:
                    raise PaymentStateConflictError(
                        "repair_missing_reversal applies only to online gateway refunds."
                    )
                rev_key = f"refund_rev:refund:{refund.id}"
                if (
                    await self.earnings_repo.get_ledger_entry_by_idempotency(rev_key)
                ) is not None:
                    raise PaymentStateConflictError(
                        "Refund reversal ledger entry already exists; use confirm_resolved."
                    )
                outcome, entry = await EarningsService(
                    self.session
                ).record_refund_reversal_in_tx(payment=payment, refund=refund)
                if outcome != "recorded" or entry is None:
                    raise PaymentStateConflictError(
                        f"Cannot repair refund reversal: {outcome}."
                    )
                extra_audit_state["repaired_ledger_entry_id"] = str(entry.id)
                disc.status = DiscrepancyStatus.RESOLVED

            elif payload.action == "confirm_resolved":
                still_broken, detail = await self._check_discrepancy_still_present(
                    disc=disc, domain_ctx=domain_ctx
                )
                if still_broken:
                    raise PaymentStateConflictError(
                        f"Underlying discrepancy condition still exists: {detail}"
                    )
                disc.status = DiscrepancyStatus.RESOLVED

            elif payload.action == "dismiss":
                disc.status = DiscrepancyStatus.DISMISSED

            disc.resolved_by_user_id = current_user.id
            disc.resolution_action = payload.action
            disc.resolution_reason = payload.reason
            disc.resolution_idempotency_key = scoped_key
            disc.resolved_at = pg_now
            await self.session.flush()

            after_state = sanitize_gateway_payload(
                {
                    "status": disc.status.value,
                    "resolution_action": payload.action,
                    "resolved_by_user_id": str(current_user.id),
                    **extra_audit_state,
                }
            )
            audit_entry = FinancialAuditLog(
                admin_user_id=current_user.id,
                action="resolve_discrepancy",
                entity_type=disc.entity_type,
                entity_id=str(disc.id),
                discrepancy_id=disc.id,
                idempotency_key=scoped_key,
                reason=payload.reason,
                before_state=before_state,
                after_state=after_state,
            )
            self.session.add(audit_entry)
            await self.session.flush()
            await self.session.refresh(disc)
            return FinancialDiscrepancyRead.model_validate(disc), True

    # ------------------------------------------------------------------
    # Canonical Domain Locking & Separation-of-Duties Checks
    # ------------------------------------------------------------------
    async def _lock_and_inspect_domain_entities(
        self,
        *,
        disc_meta: FinancialDiscrepancy,
        current_user: User,
    ) -> dict[str, object]:
        """
        Acquire domain row locks in strict canonical M1-M10 order:
        DriverProfile -> Trip -> Payment -> Refund -> DriverPayout -> WebhookEvent -> DriverBalance
        and enforce separation-of-duties restrictions.
        """
        ctx: dict[str, object] = {}
        etype = disc_meta.entity_type
        eid_str = disc_meta.entity_id

        try:
            eid_uuid = uuid.UUID(eid_str)
        except ValueError:
            eid_uuid = None

        trip_id: uuid.UUID | None = None
        payment_id: uuid.UUID | None = None
        refund_id: uuid.UUID | None = None
        payout_id: uuid.UUID | None = None
        driver_profile_id: uuid.UUID | None = None
        webhook_event_id: uuid.UUID | None = None
        charge_id: uuid.UUID | None = None

        if etype == "trip" and eid_uuid is not None:
            trip_id = eid_uuid
        elif etype == "payment" and eid_uuid is not None:
            payment_id = eid_uuid
        elif etype == "refund" and eid_uuid is not None:
            refund_id = eid_uuid
        elif etype == "driver_payout" and eid_uuid is not None:
            payout_id = eid_uuid
        elif etype == "driver_balance" and eid_uuid is not None:
            driver_profile_id = eid_uuid
        elif etype == "webhook_event" and eid_uuid is not None:
            webhook_event_id = eid_uuid
        elif etype == "cancellation_charge" and eid_uuid is not None:
            charge_id = eid_uuid

        # Resolve upstream IDs read-only before acquiring FOR UPDATE locks
        if refund_id is not None:
            ref_meta = await self.refund_repo.get_by_id(refund_id)
            if ref_meta is not None:
                payment_id = ref_meta.payment_id
                trip_id = ref_meta.trip_id
        if payment_id is not None and trip_id is None:
            pay_meta = await self.payment_repo.get_by_id(payment_id)
            if pay_meta is not None:
                trip_id = pay_meta.trip_id
        if charge_id is not None:
            ch_meta = await self.session.get(CancellationCharge, charge_id)
            if ch_meta is not None:
                trip_id = ch_meta.trip_id
        if trip_id is not None and driver_profile_id is None:
            t_meta = await self.trip_repo.get_by_id(trip_id)
            if t_meta is not None:
                driver_profile_id = t_meta.driver_profile_id
        if payout_id is not None and driver_profile_id is None:
            po_meta = await self.payout_repo.get_payout_by_id(payout_id)
            if po_meta is not None:
                driver_profile_id = po_meta.driver_profile_id

        # 1. DriverProfile
        if driver_profile_id is not None:
            ctx["driver_profile"] = await self.driver_repo.get_by_id_for_update(
                driver_profile_id
            )
        # 2. Trip
        if trip_id is not None:
            ctx["trip"] = await self.trip_repo.get_by_id_for_update(trip_id)
        # 3. Payment
        if payment_id is not None:
            ctx["payment"] = await self.payment_repo.get_by_id_for_update(payment_id)
        elif trip_id is not None:
            ctx["payment"] = await self.payment_repo.get_active_or_captured_for_trip(
                trip_id, for_update=True
            )
        # 4. Refund
        if refund_id is not None:
            ctx["refund"] = await self.refund_repo.get_by_id_for_update(refund_id)
        # 5. DriverPayout (and separation of duties)
        if payout_id is not None:
            po = await self.payout_repo.get_payout_by_id_for_update(payout_id)
            ctx["payout"] = po
            if po is not None and (
                po.approved_by_user_id == current_user.id
                or po.initiated_by_user_id == current_user.id
            ):
                raise UnauthorizedPaymentAccessError(
                    "Separation of duties: cannot resolve a discrepancy for a payout you initiated or approved."
                )
        # 6. WebhookEvent
        if webhook_event_id is not None:
            ctx["webhook_event"] = (
                await self.payment_repo.get_webhook_event_by_id_for_update(
                    webhook_event_id
                )
            )
        # 7. DriverBalance (for drift + separation of duties on own ADMIN_ADJUSTMENT)
        if etype == "driver_balance" and driver_profile_id is not None:
            bal = (
                await self.session.execute(
                    select(DriverBalance)
                    .where(DriverBalance.driver_profile_id == driver_profile_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            ctx["driver_balance"] = bal
            own_adj = (
                await self.session.execute(
                    select(DriverLedgerEntry.id)
                    .where(
                        DriverLedgerEntry.driver_profile_id == driver_profile_id,
                        DriverLedgerEntry.entry_type == LedgerEntryType.ADMIN_ADJUSTMENT,
                        DriverLedgerEntry.created_by_user_id == current_user.id,
                    )
                    .limit(1)
                )
            ).scalar_one_or_none()
            if own_adj is not None:
                raise UnauthorizedPaymentAccessError(
                    "Separation of duties: cannot resolve balance drift involving your own manual adjustment."
                )
        if charge_id is not None:
            ctx["cancellation_charge"] = (
                await self.session.execute(
                    select(CancellationCharge)
                    .where(CancellationCharge.id == charge_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()

        return ctx

    async def _check_discrepancy_still_present(
        self,
        *,
        disc: FinancialDiscrepancy,
        domain_ctx: dict[str, object],
    ) -> tuple[bool, str]:
        """Re-evaluate the underlying invariant directly from locked database rows."""
        code = disc.discrepancy_code

        if code == DiscrepancyCode.COMPLETED_TRIP_MISSING_PAYMENT:
            pay = domain_ctx.get("payment")
            return (pay is None), "Trip still has no Payment record."

        if code == DiscrepancyCode.PAYMENT_FARE_AMOUNT_MISMATCH:
            pay = domain_ctx.get("payment")
            trip = domain_ctx.get("trip")
            if not isinstance(pay, Payment) or trip is None:
                return False, ""
            fare = await self.fare_repo.get_trip_fare_by_trip_id(trip.id)
            if fare is None:
                return True, "TripFare is missing."
            mismatch = (
                pay.amount_paise != fare.total_amount_paise
                or pay.captured_amount_paise != fare.total_amount_paise
                or pay.currency.upper() != fare.currency.upper()
            )
            return mismatch, "Payment amount/captured amount/currency still mismatches TripFare."

        if code == DiscrepancyCode.REFUND_TOTAL_EXCEEDS_CAPTURED:
            pay = domain_ctx.get("payment")
            if not isinstance(pay, Payment):
                return False, ""
            res_sum = (
                await self.session.execute(
                    select(func.coalesce(func.sum(Refund.amount_paise), 0)).where(
                        Refund.payment_id == pay.id,
                        Refund.status.in_(
                            (
                                RefundStatus.PENDING,
                                RefundStatus.PROCESSING,
                                RefundStatus.SUCCEEDED,
                            )
                        ),
                    )
                )
            ).scalar_one()
            succ_sum = (
                await self.session.execute(
                    select(func.coalesce(func.sum(Refund.amount_paise), 0)).where(
                        Refund.payment_id == pay.id,
                        Refund.status == RefundStatus.SUCCEEDED,
                    )
                )
            ).scalar_one()
            broken = (
                int(res_sum) > (pay.captured_amount_paise or 0)
                or int(succ_sum) != pay.refunded_amount_paise
            )
            return broken, "Refund totals still exceed captured amount or disagree with refunded_amount_paise."

        if code == DiscrepancyCode.MISSING_TRIP_EARNING_ENTRY:
            trip = domain_ctx.get("trip")
            if trip is None:
                return False, ""
            entry = await self.earnings_repo.get_trip_earning_entry(trip.id)  # type: ignore[attr-defined]
            return (entry is None), "Trip earning ledger entry is still missing."

        if code == DiscrepancyCode.MISSING_REFUND_REVERSAL_ENTRY:
            refund = domain_ctx.get("refund")
            if not isinstance(refund, Refund):
                return False, ""
            rev_entry = await self.earnings_repo.get_ledger_entry_by_idempotency(
                f"refund_rev:refund:{refund.id}"
            )
            return (rev_entry is None), "Refund reversal ledger entry is still missing."

        if code == DiscrepancyCode.DRIVER_BALANCE_DRIFT:
            bal = domain_ctx.get("driver_balance")
            if not isinstance(bal, DriverBalance):
                return False, ""
            entries = await self.earnings_repo.list_all_ledger_entries_for_driver(
                bal.driver_profile_id
            )
            payouts = await self.earnings_repo.list_payouts_for_driver(
                bal.driver_profile_id
            )
            computed = compute_driver_balance_snapshot(
                entries, payouts, pending_earnings_paise=bal.pending_earnings_paise
            )
            drifted = any(
                getattr(bal, f) != getattr(computed, f)
                for f in (
                    "lifetime_earned_paise",
                    "pending_earnings_paise",
                    "available_balance_paise",
                    "reserved_payout_paise",
                    "settled_payout_paise",
                )
            )
            return drifted, "DriverBalance materialized totals still differ from ledger snapshot."

        if code == DiscrepancyCode.STUCK_MANUAL_REVIEW_ITEM:
            if disc.entity_type == "payment":
                pay = domain_ctx.get("payment")
                if isinstance(pay, Payment):
                    still = pay.status in {PaymentStatus.PENDING, PaymentStatus.AUTHORIZED}
                    return still, "Payment is still in PENDING/AUTHORIZED state."
            elif disc.entity_type == "refund":
                ref = domain_ctx.get("refund")
                if isinstance(ref, Refund):
                    return ref.manual_review_required, "Refund still requires manual review."
            elif disc.entity_type == "driver_payout":
                po = domain_ctx.get("payout")
                if isinstance(po, DriverPayout):
                    return po.manual_review_required, "DriverPayout still requires manual review."
            return False, ""

        if code == DiscrepancyCode.EXHAUSTED_WEBHOOK_EVENT:
            ev = domain_ctx.get("webhook_event")
            if isinstance(ev, WebhookEvent):
                broken = ev.processing_status == WebhookProcessingStatus.FAILED
                return broken, "WebhookEvent is still in FAILED state."
            return False, ""

        if code == DiscrepancyCode.CANCELLATION_CHARGE_MISMATCH:
            if disc.entity_type == "trip":
                trip = domain_ctx.get("trip")
                if trip is not None:
                    ch = (
                        await self.session.execute(
                            select(CancellationCharge).where(
                                CancellationCharge.trip_id == trip.id  # type: ignore[attr-defined]
                            )
                        )
                    ).scalar_one_or_none()
                    return (ch is None), "Cancelled trip still has no CancellationCharge."
            elif disc.entity_type == "cancellation_charge":
                ch = domain_ctx.get("cancellation_charge")
                if isinstance(ch, CancellationCharge):
                    is_admin_waived = bool(
                        isinstance(ch.policy_snapshot, dict)
                        and ch.policy_snapshot.get("admin_waived") is True
                    )
                    broken = (
                        ch.settlement_status == CancellationSettlementStatus.SETTLED
                        and ch.payment_id is None
                    ) or (
                        ch.settlement_status == CancellationSettlementStatus.WAIVED
                        and ch.fee_paise > 0
                        and not is_admin_waived
                    )
                    return broken, "CancellationCharge settlement state is still inconsistent."
            return False, ""

        return False, ""
