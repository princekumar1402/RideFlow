"""
RideFlow — Cross-System Financial Reconciliation Detection Engine
(Milestone 10, Phase 6A)

Detection-Only Guarantees:
- Never modifies `DriverBalance`, `DriverLedgerEntry`, `Payment`, `Refund`, `DriverPayout`, or `manual_review_required`.
- Never calls external payment or payout gateways.
- `dry_run=True` executes inside `SET TRANSACTION READ ONLY` and performs zero database writes.
- Non-dry-run sweeps persist `FinancialReconciliationRun`, upsert `OPEN` `FinancialDiscrepancy`
  rows via PostgreSQL `ON CONFLICT (dedupe_key) WHERE status = 'open'`, and link each observed
  discrepancy via `FinancialReconciliationRunFinding`.
"""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import logging
from typing import Any
import uuid

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.fares.models import TripFare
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
from app.modules.payments.repository import EarningsRepository, PaymentRepository
from app.modules.trips.models import Trip, TripStatus

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DetectedFinding:
    """In-memory representation of a single detected financial discrepancy."""

    discrepancy_code: DiscrepancyCode
    severity: DiscrepancySeverity
    entity_type: str
    entity_id: str
    dedupe_key: str
    expected_amount_paise: int | None
    actual_amount_paise: int | None
    currency: str | None
    details_sanitized: dict[str, Any]


@dataclass
class ReconciliationAuditReport:
    """Structured result returned by `FinancialReconciliationDetectionService.run_detection`."""

    run_id: uuid.UUID | None
    run_type: ReconciliationRunType
    dry_run: bool
    status: ReconciliationRunStatus
    lookback_hours: int
    batch_size: int
    summary_counts: dict[str, int] = field(default_factory=dict)
    findings: list[DetectedFinding] = field(default_factory=list)


def _sanitize_details(raw: dict[str, Any]) -> dict[str, Any]:
    """Strip any potentially sensitive keys before persisting JSONB evidence."""
    return sanitize_gateway_payload(raw) or {}


class FinancialReconciliationDetectionService:
    """
    Bounded, detection-only cross-system financial reconciliation service.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.payment_repo = PaymentRepository(session)
        self.earnings_repo = EarningsRepository(session)

    async def run_detection(
        self,
        *,
        run_type: ReconciliationRunType = ReconciliationRunType.MANUAL,
        triggered_by_user_id: uuid.UUID | None = None,
        dry_run: bool = False,
        lookback_hours: int | None = None,
        batch_size: int | None = None,
        grace_seconds: int | None = None,
        simulate_failure: bool = False,
    ) -> ReconciliationAuditReport:
        """
        Execute bounded cross-system discrepancy detection.

        - When `dry_run=True`: enforces PostgreSQL `SET TRANSACTION READ ONLY`,
          performs zero database writes, and returns `run_id=None`.
        - When `dry_run=False`: persists a `FinancialReconciliationRun`, upserts
          `OPEN` discrepancies concurrently via partial-index `ON CONFLICT`,
          links `FinancialReconciliationRunFinding`, and marks the run `COMPLETED`
          (or `FAILED` on error).
        """
        eff_lookback = (
            lookback_hours
            if lookback_hours is not None
            else settings.FIN_RECONCILE_DEFAULT_LOOKBACK_HOURS
        )
        eff_batch = (
            batch_size
            if batch_size is not None
            else settings.FIN_RECONCILE_DEFAULT_BATCH_SIZE
        )
        eff_grace = (
            grace_seconds
            if grace_seconds is not None
            else settings.FIN_RECONCILE_GRACE_SECONDS
        )
        if eff_lookback < 1:
            raise ValueError("lookback_hours must be >= 1.")
        if eff_batch < 1 or eff_batch > 1000:
            raise ValueError("batch_size must be between 1 and 1000.")
        if eff_grace < 0:
            raise ValueError("grace_seconds must be >= 0.")

        if dry_run:
            return await self._run_dry(
                run_type=run_type,
                lookback_hours=eff_lookback,
                batch_size=eff_batch,
                grace_seconds=eff_grace,
            )

        # Tx 1: Create RUNNING run record
        run_id: uuid.UUID
        try:
            pg_now = await self.payment_repo.get_db_now()
            run_row = FinancialReconciliationRun(
                run_type=run_type,
                status=ReconciliationRunStatus.RUNNING,
                triggered_by_user_id=triggered_by_user_id,
                lookback_hours=eff_lookback,
                batch_size=eff_batch,
                started_at=pg_now,
            )
            self.session.add(run_row)
            await self.session.flush()
            run_id = run_row.id
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

        # Detection + Persistence
        try:
            if simulate_failure:
                raise RuntimeError("Simulated reconciliation detection failure.")

            pg_now = await self.payment_repo.get_db_now()
            findings = await self._collect_all_findings(
                pg_now=pg_now,
                lookback_hours=eff_lookback,
                batch_size=eff_batch,
                grace_seconds=eff_grace,
            )
            summary = self._summarize_findings(findings)

            # Persist findings & complete run atomically (no domain row locks held)
            await self._persist_findings_and_complete_run(
                run_id=run_id,
                pg_now=pg_now,
                findings=findings,
                summary=summary,
                run_type=run_type,
                triggered_by_user_id=triggered_by_user_id,
                lookback_hours=eff_lookback,
                batch_size=eff_batch,
            )
            await self.session.commit()

            return ReconciliationAuditReport(
                run_id=run_id,
                run_type=run_type,
                dry_run=False,
                status=ReconciliationRunStatus.COMPLETED,
                lookback_hours=eff_lookback,
                batch_size=eff_batch,
                summary_counts=summary,
                findings=findings,
            )
        except Exception as exc:
            await self.session.rollback()
            try:
                err_now = await self.payment_repo.get_db_now()
                failed_run = await self.session.get(FinancialReconciliationRun, run_id)
                if failed_run is not None:
                    failed_run.status = ReconciliationRunStatus.FAILED
                    failed_run.completed_at = err_now
                    failed_run.error_description = f"{type(exc).__name__}: {str(exc)}"[
                        :500
                    ]
                    await self.session.commit()
            except Exception:
                await self.session.rollback()
            raise

    async def _run_dry(
        self,
        *,
        run_type: ReconciliationRunType,
        lookback_hours: int,
        batch_size: int,
        grace_seconds: int,
    ) -> ReconciliationAuditReport:
        try:
            await self.session.execute(text("SET TRANSACTION READ ONLY"))
            pg_now = await self.payment_repo.get_db_now()
            findings = await self._collect_all_findings(
                pg_now=pg_now,
                lookback_hours=lookback_hours,
                batch_size=batch_size,
                grace_seconds=grace_seconds,
            )
            summary = self._summarize_findings(findings)
            return ReconciliationAuditReport(
                run_id=None,
                run_type=run_type,
                dry_run=True,
                status=ReconciliationRunStatus.COMPLETED,
                lookback_hours=lookback_hours,
                batch_size=batch_size,
                summary_counts=summary,
                findings=findings,
            )
        finally:
            await self.session.rollback()

    @staticmethod
    def _summarize_findings(findings: list[DetectedFinding]) -> dict[str, int]:
        counts: dict[str, int] = {"total": len(findings)}
        for f in findings:
            code_key = f.discrepancy_code.value
            sev_key = f"severity_{f.severity.value}"
            counts[code_key] = counts.get(code_key, 0) + 1
            counts[sev_key] = counts.get(sev_key, 0) + 1
        return counts

    async def _persist_findings_and_complete_run(
        self,
        *,
        run_id: uuid.UUID,
        pg_now: datetime,
        findings: list[DetectedFinding],
        summary: dict[str, int],
        run_type: ReconciliationRunType,
        triggered_by_user_id: uuid.UUID | None,
        lookback_hours: int,
        batch_size: int,
    ) -> None:
        for finding in findings:
            upsert_stmt = (
                pg_insert(FinancialDiscrepancy)
                .values(
                    discrepancy_code=finding.discrepancy_code,
                    severity=finding.severity,
                    status=DiscrepancyStatus.OPEN,
                    entity_type=finding.entity_type,
                    entity_id=finding.entity_id,
                    dedupe_key=finding.dedupe_key,
                    occurrence_count=1,
                    first_detected_run_id=run_id,
                    last_detected_run_id=run_id,
                    expected_amount_paise=finding.expected_amount_paise,
                    actual_amount_paise=finding.actual_amount_paise,
                    currency=finding.currency,
                    details_sanitized=finding.details_sanitized,
                )
                .on_conflict_do_update(
                    index_elements=["dedupe_key"],
                    index_where=text("status = 'open'"),
                    set_={
                        "occurrence_count": FinancialDiscrepancy.occurrence_count + 1,
                        "last_detected_run_id": run_id,
                        "expected_amount_paise": finding.expected_amount_paise,
                        "actual_amount_paise": finding.actual_amount_paise,
                        "details_sanitized": finding.details_sanitized,
                        "updated_at": pg_now,
                    },
                )
                .returning(
                    FinancialDiscrepancy.id,
                    FinancialDiscrepancy.occurrence_count,
                )
            )
            row_ret = (await self.session.execute(upsert_stmt)).one()
            discrepancy_id = row_ret[0]
            occ_count = row_ret[1]

            from app.modules.notifications.events import emit_admin_alert_in_tx

            await emit_admin_alert_in_tx(
                self.session,
                event_type="alert.reconciliation_discrepancy",
                idempotency_key=f"alert.disc:{discrepancy_id}:v{occ_count}",
                context={
                    "discrepancy_id": str(discrepancy_id),
                    "discrepancy_code": finding.discrepancy_code.value,
                    "entity_type": finding.entity_type,
                    "entity_id": finding.entity_id,
                },
                source_entity_type="financial_discrepancy",
                source_entity_id=str(discrepancy_id),
            )

            link_stmt = (
                pg_insert(FinancialReconciliationRunFinding)
                .values(
                    run_id=run_id,
                    discrepancy_id=discrepancy_id,
                    observed_at=pg_now,
                    details_snapshot=finding.details_sanitized,
                )
                .on_conflict_do_nothing(
                    index_elements=["run_id", "discrepancy_id"]
                )
            )
            await self.session.execute(link_stmt)

        run_row = await self.session.get(FinancialReconciliationRun, run_id)
        assert run_row is not None
        run_row.status = ReconciliationRunStatus.COMPLETED
        run_row.completed_at = pg_now
        run_row.summary_counts = summary
        if run_type == ReconciliationRunType.MANUAL and triggered_by_user_id is not None:
            from app.modules.payments.audit import record_financial_audit_log_in_tx

            await record_financial_audit_log_in_tx(
                self.session,
                admin_user_id=triggered_by_user_id,
                action="trigger_reconciliation_run",
                entity_type="financial_reconciliation_run",
                entity_id=run_id,
                idempotency_key=f"recon_run:{run_id}",
                reason="Admin triggered manual financial reconciliation detection run",
                before_state={
                    "status": ReconciliationRunStatus.RUNNING.value,
                    "lookback_hours": lookback_hours,
                    "batch_size": batch_size,
                },
                after_state={
                    "status": ReconciliationRunStatus.COMPLETED.value,
                    "summary_counts": summary,
                },
            )

    async def _collect_all_findings(
        self,
        *,
        pg_now: datetime,
        lookback_hours: int,
        batch_size: int,
        grace_seconds: int,
    ) -> list[DetectedFinding]:
        cutoff_start = pg_now - timedelta(hours=lookback_hours)
        grace_cutoff = pg_now - timedelta(seconds=grace_seconds)

        findings: list[DetectedFinding] = []
        findings.extend(
            await self._detect_completed_trips_missing_payment(
                cutoff_start=cutoff_start,
                grace_cutoff=grace_cutoff,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_payment_fare_mismatches(
                cutoff_start=cutoff_start,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_refund_total_anomalies(
                cutoff_start=cutoff_start,
                grace_cutoff=grace_cutoff,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_missing_trip_earnings(
                cutoff_start=cutoff_start,
                grace_cutoff=grace_cutoff,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_missing_refund_reversals(
                cutoff_start=cutoff_start,
                grace_cutoff=grace_cutoff,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_driver_balance_drift(
                cutoff_start=cutoff_start,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_stuck_manual_review_items(
                cutoff_start=cutoff_start,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_exhausted_webhooks(
                cutoff_start=cutoff_start,
                batch_size=batch_size,
            )
        )
        findings.extend(
            await self._detect_cancellation_charge_mismatches(
                cutoff_start=cutoff_start,
                grace_cutoff=grace_cutoff,
                batch_size=batch_size,
            )
        )
        return findings

    # 1. COMPLETED_TRIP_MISSING_PAYMENT
    async def _detect_completed_trips_missing_payment(
        self,
        *,
        cutoff_start: datetime,
        grace_cutoff: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        stmt = (
            select(Trip, TripFare)
            .outerjoin(Payment, Payment.trip_id == Trip.id)
            .outerjoin(TripFare, TripFare.trip_id == Trip.id)
            .where(
                Trip.status == TripStatus.COMPLETED,
                Trip.completed_at.is_not(None),
                Trip.completed_at >= cutoff_start,
                Trip.completed_at <= grace_cutoff,
                Payment.id.is_(None),
            )
            .order_by(Trip.completed_at.asc(), Trip.id.asc())
            .limit(batch_size)
        )
        rows = (await self.session.execute(stmt)).all()
        out: list[DetectedFinding] = []
        for trip, fare in rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.COMPLETED_TRIP_MISSING_PAYMENT,
                    severity=DiscrepancySeverity.HIGH,
                    entity_type="trip",
                    entity_id=str(trip.id),
                    dedupe_key=f"completed_trip_missing_payment:trip:{trip.id}",
                    expected_amount_paise=fare.total_amount_paise if fare is not None else None,
                    actual_amount_paise=0,
                    currency=fare.currency if fare is not None else None,
                    details_sanitized=_sanitize_details(
                        {
                            "trip_id": str(trip.id),
                            "completed_at": (
                                trip.completed_at.isoformat() if trip.completed_at else None
                            ),
                            "has_trip_fare": fare is not None,
                        }
                    ),
                )
            )
        return out

    # 2. PAYMENT_FARE_AMOUNT_MISMATCH
    async def _detect_payment_fare_mismatches(
        self,
        *,
        cutoff_start: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        stmt = (
            select(Payment, TripFare)
            .join(TripFare, TripFare.trip_id == Payment.trip_id)
            .where(
                Payment.status.in_(
                    (
                        PaymentStatus.CAPTURED,
                        PaymentStatus.PARTIALLY_REFUNDED,
                        PaymentStatus.REFUNDED,
                    )
                ),
                Payment.updated_at >= cutoff_start,
                or_(
                    Payment.amount_paise != TripFare.total_amount_paise,
                    Payment.captured_amount_paise != TripFare.total_amount_paise,
                    Payment.currency != TripFare.currency,
                ),
            )
            .order_by(Payment.updated_at.asc(), Payment.id.asc())
            .limit(batch_size)
        )
        rows = (await self.session.execute(stmt)).all()
        out: list[DetectedFinding] = []
        for pay, fare in rows:
            actual_amt = (
                pay.captured_amount_paise
                if pay.captured_amount_paise != fare.total_amount_paise
                else pay.amount_paise
            )
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.PAYMENT_FARE_AMOUNT_MISMATCH,
                    severity=DiscrepancySeverity.CRITICAL,
                    entity_type="payment",
                    entity_id=str(pay.id),
                    dedupe_key=f"payment_fare_amount_mismatch:payment:{pay.id}",
                    expected_amount_paise=fare.total_amount_paise,
                    actual_amount_paise=actual_amt,
                    currency=fare.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "payment_id": str(pay.id),
                            "trip_id": str(pay.trip_id),
                            "fare_currency": fare.currency,
                            "payment_currency": pay.currency,
                            "fare_total_paise": fare.total_amount_paise,
                            "payment_amount_paise": pay.amount_paise,
                            "payment_captured_amount_paise": pay.captured_amount_paise,
                        }
                    ),
                )
            )
        return out

    # 3. REFUND_TOTAL_EXCEEDS_CAPTURED
    async def _detect_refund_total_anomalies(
        self,
        *,
        cutoff_start: datetime,
        grace_cutoff: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        reserved_sum = func.coalesce(
            func.sum(Refund.amount_paise).filter(
                Refund.status.in_(
                    (
                        RefundStatus.PENDING,
                        RefundStatus.PROCESSING,
                        RefundStatus.SUCCEEDED,
                    )
                )
            ),
            0,
        ).label("reserved_sum")
        succeeded_sum = func.coalesce(
            func.sum(Refund.amount_paise).filter(
                Refund.status == RefundStatus.SUCCEEDED
            ),
            0,
        ).label("succeeded_sum")

        stmt = (
            select(Payment, reserved_sum, succeeded_sum)
            .join(Refund, Refund.payment_id == Payment.id)
            .where(Payment.updated_at >= cutoff_start)
            .group_by(Payment.id)
            .having(
                or_(
                    reserved_sum > func.coalesce(Payment.captured_amount_paise, 0),
                    and_(
                        succeeded_sum != Payment.refunded_amount_paise,
                        Payment.updated_at <= grace_cutoff,
                    ),
                )
            )
            .order_by(Payment.updated_at.asc(), Payment.id.asc())
            .limit(batch_size)
        )
        rows = (await self.session.execute(stmt)).all()
        out: list[DetectedFinding] = []
        for pay, res_sum, succ_sum in rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.REFUND_TOTAL_EXCEEDS_CAPTURED,
                    severity=DiscrepancySeverity.CRITICAL,
                    entity_type="payment",
                    entity_id=str(pay.id),
                    dedupe_key=f"refund_total_exceeds_captured:payment:{pay.id}",
                    expected_amount_paise=pay.captured_amount_paise,
                    actual_amount_paise=int(res_sum),
                    currency=pay.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "payment_id": str(pay.id),
                            "payment_amount_paise": pay.amount_paise,
                            "captured_amount_paise": pay.captured_amount_paise,
                            "payment_refunded_amount_paise": pay.refunded_amount_paise,
                            "reserved_refund_sum_paise": int(res_sum),
                            "succeeded_refund_sum_paise": int(succ_sum),
                        }
                    ),
                )
            )
        return out

    # 4. MISSING_TRIP_EARNING_ENTRY
    async def _detect_missing_trip_earnings(
        self,
        *,
        cutoff_start: datetime,
        grace_cutoff: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        earning_exists = (
            select(DriverLedgerEntry.id)
            .where(
                DriverLedgerEntry.trip_id == Trip.id,
                DriverLedgerEntry.entry_type.in_(
                    (
                        LedgerEntryType.TRIP_EARNING_CREDIT,
                        LedgerEntryType.CASH_COMMISSION_DEBIT,
                    )
                ),
            )
            .exists()
        )
        stmt = (
            select(Trip, Payment, TripFare)
            .join(Payment, Payment.trip_id == Trip.id)
            .join(TripFare, TripFare.trip_id == Trip.id)
            .where(
                Trip.status == TripStatus.COMPLETED,
                Trip.driver_profile_id.is_not(None),
                Trip.completed_at.is_not(None),
                Trip.completed_at >= cutoff_start,
                Trip.completed_at <= grace_cutoff,
                Payment.status.in_(
                    (
                        PaymentStatus.CAPTURED,
                        PaymentStatus.PARTIALLY_REFUNDED,
                        PaymentStatus.REFUNDED,
                    )
                ),
                Payment.amount_paise == TripFare.total_amount_paise,
                Payment.currency == TripFare.currency,
                ~earning_exists,
            )
            .order_by(Trip.completed_at.asc(), Trip.id.asc())
            .limit(batch_size)
        )
        rows = (await self.session.execute(stmt)).all()
        out: list[DetectedFinding] = []
        for trip, pay, fare in rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.MISSING_TRIP_EARNING_ENTRY,
                    severity=DiscrepancySeverity.HIGH,
                    entity_type="trip",
                    entity_id=str(trip.id),
                    dedupe_key=f"missing_trip_earning_entry:trip:{trip.id}",
                    expected_amount_paise=fare.total_amount_paise,
                    actual_amount_paise=0,
                    currency=fare.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "trip_id": str(trip.id),
                            "payment_id": str(pay.id),
                            "payment_method": pay.method.value,
                            "driver_profile_id": str(trip.driver_profile_id),
                        }
                    ),
                )
            )
        return out

    # 5. MISSING_REFUND_REVERSAL_ENTRY
    async def _detect_missing_refund_reversals(
        self,
        *,
        cutoff_start: datetime,
        grace_cutoff: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        reversal_exists = (
            select(DriverLedgerEntry.id)
            .where(
                DriverLedgerEntry.refund_id == Refund.id,
                DriverLedgerEntry.entry_type == LedgerEntryType.REFUND_REVERSAL_DEBIT,
            )
            .exists()
        )
        earning_exists = (
            select(DriverLedgerEntry.id)
            .where(
                DriverLedgerEntry.trip_id == Trip.id,
                DriverLedgerEntry.entry_type == LedgerEntryType.TRIP_EARNING_CREDIT,
            )
            .exists()
        )
        stmt = (
            select(Refund, Payment, Trip)
            .join(Payment, Payment.id == Refund.payment_id)
            .join(Trip, Trip.id == Refund.trip_id)
            .where(
                Refund.status == RefundStatus.SUCCEEDED,
                Refund.updated_at >= cutoff_start,
                Refund.updated_at <= grace_cutoff,
                Payment.method == PaymentMethod.ONLINE_GATEWAY,
                Trip.driver_profile_id.is_not(None),
                earning_exists,
                ~reversal_exists,
            )
            .order_by(Refund.updated_at.asc(), Refund.id.asc())
            .limit(batch_size)
        )
        rows = (await self.session.execute(stmt)).all()
        out: list[DetectedFinding] = []
        for refund, pay, trip in rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.MISSING_REFUND_REVERSAL_ENTRY,
                    severity=DiscrepancySeverity.HIGH,
                    entity_type="refund",
                    entity_id=str(refund.id),
                    dedupe_key=f"missing_refund_reversal_entry:refund:{refund.id}",
                    expected_amount_paise=refund.amount_paise,
                    actual_amount_paise=0,
                    currency=refund.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "refund_id": str(refund.id),
                            "payment_id": str(pay.id),
                            "trip_id": str(trip.id),
                            "driver_profile_id": str(trip.driver_profile_id),
                        }
                    ),
                )
            )
        return out

    # 6. DRIVER_BALANCE_DRIFT (strictly read-only, never mutates DriverBalance)
    async def _detect_driver_balance_drift(
        self,
        *,
        cutoff_start: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        stmt = (
            select(DriverBalance)
            .where(DriverBalance.updated_at >= cutoff_start)
            .order_by(DriverBalance.id.asc())
            .limit(batch_size)
        )
        balances = list((await self.session.execute(stmt)).scalars().all())
        out: list[DetectedFinding] = []
        for bal in balances:
            entries = await self.earnings_repo.list_all_ledger_entries_for_driver(
                bal.driver_profile_id
            )
            payouts = await self.earnings_repo.list_payouts_for_driver(
                bal.driver_profile_id
            )
            computed = compute_driver_balance_snapshot(
                entries, payouts, pending_earnings_paise=bal.pending_earnings_paise
            )
            diffs: dict[str, list[int]] = {}
            for field_name in (
                "lifetime_earned_paise",
                "pending_earnings_paise",
                "available_balance_paise",
                "reserved_payout_paise",
                "settled_payout_paise",
            ):
                m_val = getattr(bal, field_name)
                c_val = getattr(computed, field_name)
                if m_val != c_val:
                    diffs[field_name] = [m_val, c_val]

            if diffs:
                out.append(
                    DetectedFinding(
                        discrepancy_code=DiscrepancyCode.DRIVER_BALANCE_DRIFT,
                        severity=DiscrepancySeverity.CRITICAL,
                        entity_type="driver_balance",
                        entity_id=str(bal.driver_profile_id),
                        dedupe_key=f"driver_balance_drift:driver_profile:{bal.driver_profile_id}",
                        expected_amount_paise=computed.available_balance_paise,
                        actual_amount_paise=bal.available_balance_paise,
                        currency=bal.currency,
                        details_sanitized=_sanitize_details(
                            {
                                "driver_profile_id": str(bal.driver_profile_id),
                                "diffs": diffs,
                            }
                        ),
                    )
                )
        return out

    # 7. STUCK_MANUAL_REVIEW_ITEM
    async def _detect_stuck_manual_review_items(
        self,
        *,
        cutoff_start: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        out: list[DetectedFinding] = []
        per_model_limit = max(1, batch_size // 3)

        pay_rows = (
            await self.session.execute(
                select(Payment)
                .where(
                    Payment.status.in_(
                        (PaymentStatus.PENDING, PaymentStatus.AUTHORIZED)
                    ),
                    Payment.reconcile_attempts >= settings.PAYMENT_RECONCILE_MAX_ATTEMPTS,
                    Payment.updated_at >= cutoff_start,
                )
                .order_by(Payment.updated_at.asc(), Payment.id.asc())
                .limit(per_model_limit)
            )
        ).scalars().all()
        for p in pay_rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.STUCK_MANUAL_REVIEW_ITEM,
                    severity=DiscrepancySeverity.MEDIUM,
                    entity_type="payment",
                    entity_id=str(p.id),
                    dedupe_key=f"stuck_manual_review_item:payment:{p.id}",
                    expected_amount_paise=p.amount_paise,
                    actual_amount_paise=p.amount_paise,
                    currency=p.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "entity_type": "payment",
                            "payment_id": str(p.id),
                            "status": p.status.value,
                            "reconcile_attempts": p.reconcile_attempts,
                        }
                    ),
                )
            )

        ref_rows = (
            await self.session.execute(
                select(Refund)
                .where(
                    Refund.manual_review_required.is_(True),
                    Refund.updated_at >= cutoff_start,
                )
                .order_by(Refund.updated_at.asc(), Refund.id.asc())
                .limit(per_model_limit)
            )
        ).scalars().all()
        for r in ref_rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.STUCK_MANUAL_REVIEW_ITEM,
                    severity=DiscrepancySeverity.MEDIUM,
                    entity_type="refund",
                    entity_id=str(r.id),
                    dedupe_key=f"stuck_manual_review_item:refund:{r.id}",
                    expected_amount_paise=r.amount_paise,
                    actual_amount_paise=r.amount_paise,
                    currency=r.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "entity_type": "refund",
                            "refund_id": str(r.id),
                            "status": r.status.value,
                            "reconcile_attempts": r.reconcile_attempts,
                        }
                    ),
                )
            )

        pout_rows = (
            await self.session.execute(
                select(DriverPayout)
                .where(
                    DriverPayout.manual_review_required.is_(True),
                    DriverPayout.updated_at >= cutoff_start,
                )
                .order_by(DriverPayout.updated_at.asc(), DriverPayout.id.asc())
                .limit(per_model_limit)
            )
        ).scalars().all()
        for po in pout_rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.STUCK_MANUAL_REVIEW_ITEM,
                    severity=DiscrepancySeverity.MEDIUM,
                    entity_type="driver_payout",
                    entity_id=str(po.id),
                    dedupe_key=f"stuck_manual_review_item:driver_payout:{po.id}",
                    expected_amount_paise=po.amount_paise,
                    actual_amount_paise=po.amount_paise,
                    currency=po.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "entity_type": "driver_payout",
                            "payout_id": str(po.id),
                            "status": po.status.value,
                            "reconcile_attempts": po.reconcile_attempts,
                        }
                    ),
                )
            )

        return out

    # 8. EXHAUSTED_WEBHOOK_EVENT
    async def _detect_exhausted_webhooks(
        self,
        *,
        cutoff_start: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        stmt = (
            select(WebhookEvent)
            .where(
                WebhookEvent.processing_status == WebhookProcessingStatus.FAILED,
                WebhookEvent.created_at >= cutoff_start,
                or_(
                    WebhookEvent.is_retryable.is_(False),
                    WebhookEvent.processing_attempts >= settings.PAYMENT_WEBHOOK_MAX_ATTEMPTS,
                ),
            )
            .order_by(WebhookEvent.created_at.asc(), WebhookEvent.id.asc())
            .limit(batch_size)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        out: list[DetectedFinding] = []
        for ev in rows:
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.EXHAUSTED_WEBHOOK_EVENT,
                    severity=DiscrepancySeverity.MEDIUM,
                    entity_type="webhook_event",
                    entity_id=str(ev.id),
                    dedupe_key=f"exhausted_webhook_event:webhook_event:{ev.id}",
                    expected_amount_paise=None,
                    actual_amount_paise=None,
                    currency=None,
                    details_sanitized=_sanitize_details(
                        {
                            "webhook_event_id": str(ev.id),
                            "event_id": ev.event_id,
                            "event_type": ev.event_type,
                            "processing_attempts": ev.processing_attempts,
                            "is_retryable": ev.is_retryable,
                        }
                    ),
                )
            )
        return out

    # 9. CANCELLATION_CHARGE_MISMATCH
    async def _detect_cancellation_charge_mismatches(
        self,
        *,
        cutoff_start: datetime,
        grace_cutoff: datetime,
        batch_size: int,
    ) -> list[DetectedFinding]:
        out: list[DetectedFinding] = []

        # Cancelled trips missing CancellationCharge
        missing_stmt = (
            select(Trip)
            .outerjoin(CancellationCharge, CancellationCharge.trip_id == Trip.id)
            .where(
                Trip.status == TripStatus.CANCELLED,
                Trip.cancelled_at.is_not(None),
                Trip.cancelled_at >= cutoff_start,
                Trip.cancelled_at <= grace_cutoff,
                CancellationCharge.id.is_(None),
            )
            .order_by(Trip.cancelled_at.asc(), Trip.id.asc())
            .limit(batch_size)
        )
        for trip in (await self.session.execute(missing_stmt)).scalars().all():
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.CANCELLATION_CHARGE_MISMATCH,
                    severity=DiscrepancySeverity.MEDIUM,
                    entity_type="trip",
                    entity_id=str(trip.id),
                    dedupe_key=f"cancellation_charge_mismatch:trip:{trip.id}",
                    expected_amount_paise=None,
                    actual_amount_paise=0,
                    currency=None,
                    details_sanitized=_sanitize_details(
                        {
                            "trip_id": str(trip.id),
                            "reason": "cancelled_trip_missing_cancellation_charge",
                        }
                    ),
                )
            )

        # Inconsistent CancellationCharge records
        bad_charge_stmt = (
            select(CancellationCharge)
            .where(
                CancellationCharge.updated_at >= cutoff_start,
                or_(
                    and_(
                        CancellationCharge.settlement_status
                        == CancellationSettlementStatus.SETTLED,
                        CancellationCharge.payment_id.is_(None),
                    ),
                    and_(
                        CancellationCharge.settlement_status
                        == CancellationSettlementStatus.WAIVED,
                        CancellationCharge.fee_paise > 0,
                        CancellationCharge.policy_snapshot["admin_waived"].astext.is_distinct_from("true"),
                    ),
                ),
            )
            .order_by(CancellationCharge.updated_at.asc(), CancellationCharge.id.asc())
            .limit(batch_size)
        )
        for ch in (await self.session.execute(bad_charge_stmt)).scalars().all():
            out.append(
                DetectedFinding(
                    discrepancy_code=DiscrepancyCode.CANCELLATION_CHARGE_MISMATCH,
                    severity=DiscrepancySeverity.MEDIUM,
                    entity_type="cancellation_charge",
                    entity_id=str(ch.id),
                    dedupe_key=f"cancellation_charge_mismatch:charge:{ch.id}",
                    expected_amount_paise=ch.fee_paise,
                    actual_amount_paise=ch.fee_paise,
                    currency=ch.currency,
                    details_sanitized=_sanitize_details(
                        {
                            "cancellation_charge_id": str(ch.id),
                            "trip_id": str(ch.trip_id),
                            "fee_paise": ch.fee_paise,
                            "settlement_status": ch.settlement_status.value,
                            "payment_id": str(ch.payment_id) if ch.payment_id else None,
                        }
                    ),
                )
            )

        return out
