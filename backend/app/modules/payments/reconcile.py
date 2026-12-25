"""
RideFlow — Payment Reconciliation Service & CLI (Milestone 10, Phase 3E)

Usage (from `backend/`):
    python -m app.modules.payments.reconcile
"""

import argparse
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
import json
import logging
import sys
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import configure_logging
from app.database.session import async_session_factory, close_db_connection
from app.modules.drivers.repository import DriverRepository
from app.modules.payments.gateway import (
    GatewayError,
    GatewayPaymentResult,
    GatewayRefundResult,
    GatewayRejectedError,
    GatewayUncertainOutcomeError,
    PaymentGateway,
    get_payment_gateway,
)
from app.modules.payments.models import (
    DriverPayout,
    DriverPayoutAttempt,
    Payment,
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentStatus,
    PayoutProvider,
    PayoutStatus,
    Refund,
    RefundAttempt,
    RefundStatus,
)
from app.modules.payments.payout_gateway import (
    GatewayPayoutResult,
    PayoutGateway,
    get_payout_gateway,
)
from app.modules.payments.payouts import (
    PayoutLeaseError,
    apply_authoritative_payout_outcome_in_tx,
    build_payout_reference,
)
from app.modules.payments.refunds import (
    RefundLeaseError,
    apply_authoritative_refund_outcome,
    build_refund_reference,
)
from app.modules.payments.repository import (
    EarningsRepository,
    PaymentRepository,
    PayoutRepository,
    RefundRepository,
)
from app.modules.payments.schemas import (
    DriverPayoutRead,
    PaymentRead,
    PayoutReconcileResultRead,
    ReconciliationResultRead,
    RefundRead,
    RefundReconcileResultRead,
)
from app.modules.payments.service import (
    PaymentError,
    PaymentNotFoundError,
    PaymentStateConflictError,
    apply_authoritative_payment_outcome,
    build_payment_receipt,
)
from app.modules.trips.repository import TripRepository

logger = logging.getLogger(__name__)


class ReconciliationLeaseError(PaymentError):
    """Raised when a reconciliation lease token is expired or superseded."""


class ReconciliationService:
    """
    Two-phase, lease-fenced payment reconciliation service.
    Never holds database locks or transactions across external gateway calls.
    """

    def __init__(
        self,
        session: AsyncSession,
        gateway: PaymentGateway | None = None,
    ) -> None:
        self.session = session
        self._gateway = gateway
        self.payment_repo = PaymentRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)

    @property
    def gateway(self) -> PaymentGateway:
        if self._gateway is None:
            self._gateway = get_payment_gateway()
        return self._gateway

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def reconcile_payment(
        self,
        *,
        payment_id: uuid.UUID,
        actor_user_id: uuid.UUID | None = None,
    ) -> ReconciliationResultRead:
        """
        Claim and reconcile a single `Payment` (used by Admin API and tests).
        """
        lease_token = uuid.uuid4()
        immediate_res: ReconciliationResultRead | None = None
        before_state: dict[str, Any] | None = None
        user_lease_ttl = timedelta(
            seconds=(
                settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                + 5.0
            )
        )

        async with self._transaction():
            payment = await self.payment_repo.get_by_id_for_update(payment_id)
            if payment is None:
                raise PaymentNotFoundError(f"Payment '{payment_id}' not found.")
            if payment.method != PaymentMethod.ONLINE_GATEWAY:
                raise PaymentStateConflictError(
                    "Only online gateway payments can be reconciled."
                )
            before_state = {
                "status": payment.status.value,
                "captured_amount_paise": payment.captured_amount_paise,
                "gateway_payment_id": payment.gateway_payment_id,
            }
            if payment.status not in {PaymentStatus.PENDING, PaymentStatus.AUTHORIZED}:
                immediate_res = ReconciliationResultRead(
                    payment=PaymentRead.model_validate(payment),
                    outcome="already_terminal",
                    detail=f"Payment is already in '{payment.status.value}' state.",
                )
                if actor_user_id is not None:
                    from app.modules.payments.audit import (
                        record_financial_audit_log_in_tx,
                    )

                    await record_financial_audit_log_in_tx(
                        self.session,
                        admin_user_id=actor_user_id,
                        action="admin_reconcile_payment",
                        entity_type="payment",
                        entity_id=payment.id,
                        idempotency_key=f"admin_rec_pay:{payment.id}:{lease_token}",
                        reason="Admin triggered manual payment gateway reconciliation",
                        before_state=before_state,
                        after_state={
                            "outcome": "already_terminal",
                            "status": payment.status.value,
                        },
                    )
            else:
                pg_now = await self.payment_repo.get_db_now()
                if (
                    payment.reconcile_lease_token is not None
                    and payment.reconcile_lease_expires_at is not None
                    and payment.reconcile_lease_expires_at > pg_now
                ):
                    raise PaymentStateConflictError(
                        "Reconciliation is already in progress for this payment."
                    )

                attempts = await self.payment_repo.list_attempts_for_payment(payment.id)
                if (
                    attempts
                    and attempts[-1].status == PaymentAttemptStatus.INITIATED
                    and attempts[-1].created_at >= pg_now - user_lease_ttl
                ):
                    raise PaymentStateConflictError(
                        "An active checkout/verification request is in progress for this payment."
                    )

                payment.reconcile_lease_token = lease_token
                payment.reconcile_lease_expires_at = pg_now + timedelta(
                    seconds=settings.PAYMENT_RECONCILE_LEASE_TTL_SECONDS
                )

        if immediate_res is not None:
            return immediate_res

        return await self._reconcile_claimed_payment(
            payment_id=payment_id,
            lease_token=lease_token,
            actor_user_id=actor_user_id,
            before_state=before_state,
        )

    async def _reconcile_claimed_payment(
        self,
        *,
        payment_id: uuid.UUID,
        lease_token: uuid.UUID,
        actor_user_id: uuid.UUID | None = None,
        before_state: dict[str, Any] | None = None,
    ) -> ReconciliationResultRead:
        """
        Execute external gateway lookup (zero DB locks) and apply result under
        strict PostgreSQL `CURRENT_TIMESTAMP` lease expiry & token fencing.
        """
        gw = self.gateway
        snap_order_id: str | None = None
        snap_payment_id: str | None = None
        snap_amount: int = 0
        snap_currency: str = ""

        async with self._transaction():
            p = await self.payment_repo.get_by_id(payment_id)
            if p is None:
                raise PaymentNotFoundError(f"Payment '{payment_id}' not found.")
            snap_order_id = p.gateway_order_id
            snap_payment_id = p.gateway_payment_id
            snap_amount = p.amount_paise
            snap_currency = p.currency

        # ------------------------------------------------------------------
        # External Gateway Phase (zero DB locks held)
        # ------------------------------------------------------------------
        adopted_order_id: str | None = None
        selected_gw_payment: GatewayPaymentResult | None = None
        gateway_exc: GatewayError | None = None
        ambiguous_code: str | None = None
        ambiguous_detail: str | None = None

        try:
            if snap_payment_id is not None:
                selected_gw_payment = await gw.fetch_payment(payment_id=snap_payment_id)
            else:
                target_order_id = snap_order_id
                if target_order_id is None:
                    receipt = build_payment_receipt(payment_id)
                    orders = await gw.find_orders_by_receipt(receipt=receipt)
                    if len(orders) > 1:
                        ambiguous_code = "MULTIPLE_GATEWAY_ORDERS"
                        ambiguous_detail = "Multiple gateway orders found for receipt."
                    elif len(orders) == 1:
                        o = orders[0]
                        if (
                            not o.order_id
                            or o.amount_paise != snap_amount
                            or o.currency.upper() != snap_currency.upper()
                            or (o.receipt is not None and o.receipt != receipt)
                        ):
                            ambiguous_code = "GATEWAY_ORDER_MISMATCH"
                            ambiguous_detail = (
                                "Recovered gateway order does not match Payment."
                            )
                        else:
                            target_order_id = o.order_id
                            adopted_order_id = o.order_id

                if target_order_id is not None and ambiguous_code is None:
                    order_payments = await gw.fetch_order_payments(
                        order_id=target_order_id
                    )
                    captured_list = [
                        gp
                        for gp in order_payments
                        if gp.captured or gp.status == "captured"
                    ]
                    auth_list = [
                        gp for gp in order_payments if gp.status == "authorized"
                    ]
                    if len(captured_list) > 1:
                        ambiguous_code = "MULTIPLE_CAPTURED_PAYMENTS"
                        ambiguous_detail = (
                            "Multiple captured payments found for gateway order."
                        )
                    elif len(captured_list) == 1:
                        selected_gw_payment = captured_list[0]
                    elif len(auth_list) > 1:
                        ambiguous_code = "MULTIPLE_AUTHORIZED_PAYMENTS"
                        ambiguous_detail = (
                            "Multiple authorized payments found for gateway order."
                        )
                    elif len(auth_list) == 1:
                        selected_gw_payment = auth_list[0]
        except GatewayError as exc:
            gateway_exc = exc

        # ------------------------------------------------------------------
        # Tx 2: Canonical Locking (Trip -> Payment) & Strict Lease Fence
        # ------------------------------------------------------------------
        outcome_label: str = "pending"
        detail: str | None = None
        result_payment: Payment | None = None

        async with self._transaction():
            ref = await self.payment_repo.get_by_id(payment_id)
            assert ref is not None
            t_meta = await self.trip_repo.get_by_id(ref.trip_id)
            if t_meta is not None and t_meta.driver_profile_id is not None:
                await self.driver_repo.get_by_id_for_update(t_meta.driver_profile_id)
            await self.trip_repo.get_by_id_for_update(ref.trip_id)
            locked = await self.payment_repo.get_by_id_for_update(payment_id)
            assert locked is not None
            pg_now = await self.payment_repo.get_db_now()

            # Mandatory PostgreSQL time & token fence
            if (
                locked.reconcile_lease_token != lease_token
                or locked.reconcile_lease_expires_at is None
                or locked.reconcile_lease_expires_at <= pg_now
            ):
                raise ReconciliationLeaseError(
                    "Reconciliation lease expired or was superseded before commit."
                )

            if locked.status not in {PaymentStatus.PENDING, PaymentStatus.AUTHORIZED}:
                locked.reconcile_lease_token = None
                locked.reconcile_lease_expires_at = None
                locked.next_reconcile_at = None
                outcome_label = "already_terminal"
                detail = f"Payment is already '{locked.status.value}'."
            else:
                attempts = await self.payment_repo.list_attempts_for_payment(locked.id)
                next_num = (attempts[-1].attempt_number + 1) if attempts else 1

                if (
                    adopted_order_id is not None
                    and locked.gateway_order_id is None
                    and ambiguous_code is None
                ):
                    locked.gateway_order_id = adopted_order_id

                if ambiguous_code is not None:
                    locked.reconcile_attempts += 1
                    locked.reconcile_lease_token = None
                    locked.reconcile_lease_expires_at = None
                    locked.next_reconcile_at = None
                    await self.payment_repo.create_attempt(
                        PaymentAttempt(
                            payment_id=locked.id,
                            attempt_number=next_num,
                            gateway_order_id=locked.gateway_order_id,
                            status=PaymentAttemptStatus.UNCERTAIN,
                            error_code=ambiguous_code,
                            error_description=ambiguous_detail,
                        )
                    )
                    outcome_label = "conflicting"
                    detail = ambiguous_detail
                elif gateway_exc is not None:
                    locked.reconcile_attempts += 1
                    locked.reconcile_lease_token = None
                    locked.reconcile_lease_expires_at = None
                    if locked.reconcile_attempts < settings.PAYMENT_RECONCILE_MAX_ATTEMPTS:
                        backoff = min(3600, 60 * (2**locked.reconcile_attempts))
                        locked.next_reconcile_at = pg_now + timedelta(seconds=backoff)
                    else:
                        locked.next_reconcile_at = None
                    is_rej = isinstance(gateway_exc, GatewayRejectedError)
                    await self.payment_repo.create_attempt(
                        PaymentAttempt(
                            payment_id=locked.id,
                            attempt_number=next_num,
                            gateway_order_id=locked.gateway_order_id,
                            gateway_payment_id=locked.gateway_payment_id,
                            status=(
                                PaymentAttemptStatus.FAILED
                                if is_rej
                                else PaymentAttemptStatus.UNCERTAIN
                            ),
                            error_code=gateway_exc.error_code,
                            error_description=gateway_exc.error_description,
                            raw_response_sanitized=gateway_exc.sanitized_response,
                        )
                    )
                    outcome_label = "rejected" if is_rej else "uncertain"
                    detail = gateway_exc.error_description
                elif selected_gw_payment is not None and (
                    selected_gw_payment.captured
                    or selected_gw_payment.status == "captured"
                    or selected_gw_payment.status == "authorized"
                    or selected_gw_payment.status == "failed"
                ):
                    target = (
                        "captured"
                        if (
                            selected_gw_payment.captured
                            or selected_gw_payment.status == "captured"
                        )
                        else (
                            "authorized"
                            if selected_gw_payment.status == "authorized"
                            else "failed"
                        )
                    )
                    res = apply_authoritative_payment_outcome(
                        payment=locked,
                        target_outcome=target,
                        gateway_payment_id=selected_gw_payment.payment_id,
                        gateway_order_id=selected_gw_payment.order_id,
                        amount_paise=selected_gw_payment.amount_paise,
                        currency=selected_gw_payment.currency,
                        now=pg_now,
                    )
                    if res.kind == "conflict":
                        locked.reconcile_attempts += 1
                        locked.reconcile_lease_token = None
                        locked.reconcile_lease_expires_at = None
                        locked.next_reconcile_at = None
                        await self.session.flush()
                        if locked.status == PaymentStatus.CAPTURED:
                            locked_trip = await self.trip_repo.get_by_id(locked.trip_id)
                            if (
                                locked_trip is not None
                                and locked_trip.status.value == "cancelled"
                            ):
                                from app.modules.payments.service import (
                                    settle_cancellation_charge_on_payment_capture_in_tx,
                                )

                                await settle_cancellation_charge_on_payment_capture_in_tx(
                                    self.session,
                                    trip=locked_trip,
                                    payment=locked,
                                )
                            else:
                                from app.modules.payments.earnings import (
                                    EarningsService,
                                )

                                await EarningsService(
                                    self.session
                                ).record_trip_earning_in_tx(trip_id=locked.trip_id)
                        if res.kind == "applied" and locked.status in {
                            PaymentStatus.CAPTURED,
                            PaymentStatus.FAILED,
                        }:
                            from app.modules.notifications.events import (
                                emit_payment_outcome_in_tx,
                            )

                            await emit_payment_outcome_in_tx(
                                self.session,
                                passenger_id=locked.passenger_id,
                                payment_id=locked.id,
                                trip_id=locked.trip_id,
                                amount_paise=locked.amount_paise,
                                currency=locked.currency,
                                succeeded=(locked.status == PaymentStatus.CAPTURED),
                                failure_suffix=f"reconcile:{next_num}",
                            )
                        await self.payment_repo.create_attempt(
                            PaymentAttempt(
                                payment_id=locked.id,
                                attempt_number=next_num,
                                gateway_order_id=selected_gw_payment.order_id,
                                gateway_payment_id=selected_gw_payment.payment_id,
                                status=PaymentAttemptStatus.FAILED,
                                error_code=res.code,
                                error_description=res.detail,
                                raw_response_sanitized=selected_gw_payment.sanitized_response,
                            )
                        )
                        outcome_label = "conflicting"
                        detail = res.detail
                    else:
                        locked.reconcile_lease_token = None
                        locked.reconcile_lease_expires_at = None
                        if target == "authorized":
                            locked.reconcile_attempts += 1
                            if (
                                locked.reconcile_attempts
                                < settings.PAYMENT_RECONCILE_MAX_ATTEMPTS
                            ):
                                backoff = min(
                                    3600, 60 * (2**locked.reconcile_attempts)
                                )
                                locked.next_reconcile_at = pg_now + timedelta(
                                    seconds=backoff
                                )
                            else:
                                locked.next_reconcile_at = None
                        await self.session.flush()
                        if locked.status == PaymentStatus.CAPTURED:
                            locked_trip = await self.trip_repo.get_by_id(locked.trip_id)
                            if (
                                locked_trip is not None
                                and locked_trip.status.value == "cancelled"
                            ):
                                from app.modules.payments.service import (
                                    settle_cancellation_charge_on_payment_capture_in_tx,
                                )

                                await settle_cancellation_charge_on_payment_capture_in_tx(
                                    self.session,
                                    trip=locked_trip,
                                    payment=locked,
                                )
                            else:
                                from app.modules.payments.earnings import (
                                    EarningsService,
                                )

                                await EarningsService(
                                    self.session
                                ).record_trip_earning_in_tx(trip_id=locked.trip_id)
                        if res.kind == "applied" and locked.status in {
                            PaymentStatus.CAPTURED,
                            PaymentStatus.FAILED,
                        }:
                            from app.modules.notifications.events import (
                                emit_payment_outcome_in_tx,
                            )

                            await emit_payment_outcome_in_tx(
                                self.session,
                                passenger_id=locked.passenger_id,
                                payment_id=locked.id,
                                trip_id=locked.trip_id,
                                amount_paise=locked.amount_paise,
                                currency=locked.currency,
                                succeeded=(locked.status == PaymentStatus.CAPTURED),
                                failure_suffix=f"reconcile:{next_num}",
                            )
                        await self.payment_repo.create_attempt(
                            PaymentAttempt(
                                payment_id=locked.id,
                                attempt_number=next_num,
                                gateway_order_id=selected_gw_payment.order_id,
                                gateway_payment_id=selected_gw_payment.payment_id,
                                status=(
                                    PaymentAttemptStatus.FAILED
                                    if target == "failed"
                                    else PaymentAttemptStatus.SUCCEEDED
                                ),
                                raw_response_sanitized=selected_gw_payment.sanitized_response,
                            )
                        )
                        outcome_label = target
                else:
                    # Still pending on gateway (no payment or only non-terminal attempts)
                    locked.reconcile_attempts += 1
                    locked.reconcile_lease_token = None
                    locked.reconcile_lease_expires_at = None
                    if locked.reconcile_attempts < settings.PAYMENT_RECONCILE_MAX_ATTEMPTS:
                        backoff = min(3600, 60 * (2**locked.reconcile_attempts))
                        locked.next_reconcile_at = pg_now + timedelta(seconds=backoff)
                    else:
                        locked.next_reconcile_at = None
                    await self.payment_repo.create_attempt(
                        PaymentAttempt(
                            payment_id=locked.id,
                            attempt_number=next_num,
                            gateway_order_id=locked.gateway_order_id,
                            status=(
                                PaymentAttemptStatus.SUCCEEDED
                                if adopted_order_id is not None
                                else PaymentAttemptStatus.UNCERTAIN
                            ),
                            error_code=None if adopted_order_id else "GATEWAY_PENDING",
                            error_description=(
                                "Adopted gateway order; payment still pending."
                                if adopted_order_id
                                else "Payment remains pending on gateway."
                            ),
                        )
                    )
                    outcome_label = "pending"

            await self.session.flush()
            if actor_user_id is not None:
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=actor_user_id,
                    action="admin_reconcile_payment",
                    entity_type="payment",
                    entity_id=locked.id,
                    idempotency_key=f"admin_rec_pay:{locked.id}:{lease_token}",
                    reason="Admin triggered manual payment gateway reconciliation",
                    before_state=before_state,
                    after_state={
                        "outcome": outcome_label,
                        "status": locked.status.value,
                        "captured_amount_paise": locked.captured_amount_paise,
                        "gateway_payment_id": locked.gateway_payment_id,
                    },
                )
            await self.session.refresh(locked)
            result_payment = locked

        assert result_payment is not None
        return ReconciliationResultRead(
            payment=PaymentRead.model_validate(result_payment),
            outcome=outcome_label,  # type: ignore[arg-type]
            detail=detail,
        )


async def reconcile_pending_payments(
    session: AsyncSession,
    *,
    gateway: PaymentGateway | None = None,
) -> dict[str, int]:
    """
    Batch-reconcile eligible stale `PENDING`/`AUTHORIZED` payments using
    `FOR UPDATE SKIP LOCKED` claims and strict lease fencing.
    """
    repo = PaymentRepository(session)
    user_lease_ttl = (
        settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
        + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
        + 5.0
    )

    try:
        pg_now = await repo.get_db_now()
        claimed = await repo.claim_due_reconciliation_payments(
            min_age_seconds=settings.PAYMENT_RECONCILE_MIN_AGE_SECONDS,
            max_attempts=settings.PAYMENT_RECONCILE_MAX_ATTEMPTS,
            batch_size=settings.PAYMENT_RECONCILE_BATCH_SIZE,
            lease_ttl_seconds=settings.PAYMENT_RECONCILE_LEASE_TTL_SECONDS,
            user_lease_ttl_seconds=user_lease_ttl,
            pg_now=pg_now,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    counts: dict[str, int] = {
        "claimed": len(claimed),
        "captured": 0,
        "authorized": 0,
        "failed": 0,
        "pending": 0,
        "uncertain": 0,
        "conflicting": 0,
        "rejected": 0,
        "already_terminal": 0,
        "skipped": 0,
    }

    svc = ReconciliationService(session, gateway=gateway)
    for payment_id, lease_token in claimed:
        try:
            res = await svc._reconcile_claimed_payment(
                payment_id=payment_id, lease_token=lease_token
            )
            counts[res.outcome] = counts.get(res.outcome, 0) + 1
        except ReconciliationLeaseError:
            counts["skipped"] += 1
        except Exception as exc:
            logger.warning(
                "Reconciliation failed for payment_id=%s: %s",
                payment_id,
                type(exc).__name__,
            )
            counts["skipped"] += 1

    return counts


async def run_reconcile_cli(
    *,
    dry_run: bool = False,
    audit_only: bool = False,
    lookback_hours: int | None = None,
    batch_size: int | None = None,
) -> dict[str, Any]:
    import app.modules.auth.models  # noqa: F401
    import app.modules.trips.models  # noqa: F401
    from app.modules.payments.models import ReconciliationRunType
    from app.modules.payments.reconciliation_audit import (
        FinancialReconciliationDetectionService,
    )

    try:
        async with async_session_factory() as session:
            result: dict[str, Any] = {"dry_run": dry_run, "audit_only": audit_only}
            if not dry_run and not audit_only:
                result["payments"] = await reconcile_pending_payments(session)
                result["refunds"] = await reconcile_pending_refunds(session)
                result["payouts"] = await reconcile_pending_payouts(session)

            audit_report = await FinancialReconciliationDetectionService(
                session
            ).run_detection(
                run_type=ReconciliationRunType.CLI,
                dry_run=dry_run,
                lookback_hours=lookback_hours,
                batch_size=batch_size,
            )
            result["audit"] = {
                "run_id": str(audit_report.run_id) if audit_report.run_id else None,
                "status": audit_report.status.value,
                "lookback_hours": audit_report.lookback_hours,
                "batch_size": audit_report.batch_size,
                "summary_counts": audit_report.summary_counts,
            }
            logger.info("Reconciliation batch completed: %s", result)
            return result
    finally:
        await close_db_connection()


class RefundReconciliationService:
    """
    Two-phase, lease-fenced refund reconciliation service.
    Never holds DB locks during external HTTP and NEVER calls `create_refund`.
    """

    def __init__(
        self,
        session: AsyncSession,
        gateway: PaymentGateway | None = None,
    ) -> None:
        self.session = session
        self._gateway = gateway
        self.payment_repo = PaymentRepository(session)
        self.refund_repo = RefundRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)

    @property
    def gateway(self) -> PaymentGateway:
        if self._gateway is None:
            self._gateway = get_payment_gateway()
        return self._gateway

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def reconcile_refund(
        self,
        *,
        refund_id: uuid.UUID,
        actor_user_id: uuid.UUID | None = None,
    ) -> RefundReconcileResultRead:
        """Claim and reconcile a single `Refund` (Admin API and tests)."""
        lease_token = uuid.uuid4()
        immediate_res: RefundReconcileResultRead | None = None
        before_state: dict[str, Any] | None = None
        lease_ttl = timedelta(
            seconds=max(
                settings.PAYMENT_REFUND_RECONCILE_LEASE_TTL_SECONDS,
                int(
                    settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                    + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                    + 5
                ),
            )
        )

        async with self._transaction():
            refund = await self.refund_repo.get_by_id_for_update(refund_id)
            if refund is None:
                raise PaymentNotFoundError(f"Refund '{refund_id}' not found.")
            if refund.method != PaymentMethod.ONLINE_GATEWAY:
                raise PaymentStateConflictError(
                    "Only online gateway refunds can be reconciled."
                )
            before_state = {
                "status": refund.status.value,
                "amount_paise": refund.amount_paise,
                "gateway_refund_id": refund.gateway_refund_id,
                "manual_review_required": refund.manual_review_required,
            }
            if refund.status not in {RefundStatus.PENDING, RefundStatus.PROCESSING}:
                immediate_res = RefundReconcileResultRead(
                    refund=RefundRead.model_validate(refund),
                    outcome="already_terminal",
                    detail=f"Refund is already in '{refund.status.value}' state.",
                )
            else:
                pg_now = await self.payment_repo.get_db_now()
                if (
                    refund.creation_lease_token is not None
                    and refund.creation_lease_expires_at is not None
                    and refund.creation_lease_expires_at > pg_now
                ):
                    raise RefundLeaseError(
                        "Refund creation/recovery lease is currently active."
                    )
                if (
                    refund.reconcile_lease_token is not None
                    and refund.reconcile_lease_expires_at is not None
                    and refund.reconcile_lease_expires_at > pg_now
                ):
                    raise RefundLeaseError(
                        "Refund reconciliation lease is currently active."
                    )
                if refund.gateway_refund_id is None:
                    attempts = await self.refund_repo.list_attempts_for_refund(
                        refund.id
                    )
                    if attempts:
                        cooldown_until = attempts[-1].created_at + timedelta(
                            seconds=settings.PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS
                        )
                        if pg_now < cooldown_until:
                            immediate_res = RefundReconcileResultRead(
                                refund=RefundRead.model_validate(refund),
                                outcome="pending",
                                detail="Waiting for uncertain submission cooldown before lookup.",
                            )
                if immediate_res is None:
                    refund.reconcile_lease_token = lease_token
                    refund.reconcile_lease_expires_at = pg_now + lease_ttl

            if immediate_res is not None and actor_user_id is not None:
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=actor_user_id,
                    action="admin_reconcile_refund",
                    entity_type="refund",
                    entity_id=refund.id,
                    idempotency_key=f"admin_rec_ref:{refund.id}:{lease_token}",
                    reason="Admin triggered manual refund gateway reconciliation",
                    before_state=before_state,
                    after_state={
                        "outcome": immediate_res.outcome,
                        "status": refund.status.value,
                    },
                )

        if immediate_res is not None:
            return immediate_res

        return await self._reconcile_claimed_refund(
            refund_id=refund_id,
            lease_token=lease_token,
            actor_user_id=actor_user_id,
            before_state=before_state,
        )

    async def _reconcile_claimed_refund(
        self,
        *,
        refund_id: uuid.UUID,
        lease_token: uuid.UUID,
        actor_user_id: uuid.UUID | None = None,
        before_state: dict[str, Any] | None = None,
    ) -> RefundReconcileResultRead:
        """
        Execute read-only gateway lookup (no DB locks) and fenced Tx 2 update
        for a claimed `Refund`. Never calls `create_refund`.
        """
        async with self._transaction():
            refund = await self.refund_repo.get_by_id(refund_id)
            if refund is None:
                raise PaymentNotFoundError(f"Refund '{refund_id}' not found.")
            payment = await self.payment_repo.get_by_id(refund.payment_id)
            assert payment is not None
            trip_id = refund.trip_id
            payment_id = refund.payment_id
            gateway_payment_id = payment.gateway_payment_id
            gateway_refund_id = refund.gateway_refund_id
            attempts = await self.refund_repo.list_attempts_for_refund(refund_id)
            next_attempt_num = (attempts[-1].attempt_number + 1) if attempts else 1

        if not gateway_payment_id:
            async with self._transaction():
                await self.trip_repo.get_by_id_for_update(trip_id)
                await self.payment_repo.get_by_id_for_update(payment_id)
                locked_refund = await self.refund_repo.get_by_id_for_update(refund_id)
                assert locked_refund is not None
                pg_now = await self.payment_repo.get_db_now()
                if (
                    locked_refund.reconcile_lease_token != lease_token
                    or locked_refund.reconcile_lease_expires_at is None
                    or locked_refund.reconcile_lease_expires_at <= pg_now
                ):
                    raise RefundLeaseError("Refund reconciliation lease expired or superseded.")
                locked_refund.reconcile_lease_token = None
                locked_refund.reconcile_lease_expires_at = None
                locked_refund.manual_review_required = True
                res_missing_gp = RefundReconcileResultRead(
                    refund=RefundRead.model_validate(locked_refund),
                    outcome="manual_review",
                    detail="Parent payment missing gateway_payment_id.",
                )
                if actor_user_id is not None:
                    from app.modules.payments.audit import (
                        record_financial_audit_log_in_tx,
                    )

                    await record_financial_audit_log_in_tx(
                        self.session,
                        admin_user_id=actor_user_id,
                        action="admin_reconcile_refund",
                        entity_type="refund",
                        entity_id=locked_refund.id,
                        idempotency_key=f"admin_rec_ref:{locked_refund.id}:{lease_token}",
                        reason="Admin triggered manual refund gateway reconciliation",
                        before_state=before_state,
                        after_state={
                            "outcome": res_missing_gp.outcome,
                            "status": locked_refund.status.value,
                            "manual_review_required": locked_refund.manual_review_required,
                        },
                    )
                return res_missing_gp

        gw = self.gateway
        rf_ref = build_refund_reference(refund_id)
        gw_result: GatewayRefundResult | None = None
        gw_rejected: GatewayRejectedError | None = None
        gw_uncertain: GatewayUncertainOutcomeError | None = None
        lookup_empty = False
        lookup_multiple = False

        # Read-only gateway lookup phase (zero DB locks held)
        try:
            if gateway_refund_id is not None:
                gw_result = await gw.fetch_refund(
                    payment_id=gateway_payment_id,
                    refund_id=gateway_refund_id,
                )
            else:
                all_refunds = await gw.fetch_payment_refunds(
                    payment_id=gateway_payment_id
                )
                matches = [
                    r for r in all_refunds if r.rideflow_refund_ref == rf_ref
                ]
                if len(matches) == 1:
                    gw_result = matches[0]
                elif len(matches) > 1:
                    lookup_multiple = True
                else:
                    lookup_empty = True
        except GatewayRejectedError as exc:
            gw_rejected = exc
        except GatewayUncertainOutcomeError as exc:
            gw_uncertain = exc

        # Tx 2: Canonical Lock (DriverProfile -> Trip -> Payment -> Refund) + Lease Fence
        async with self._transaction():
            t_meta = await self.trip_repo.get_by_id(trip_id)
            if t_meta is not None and t_meta.driver_profile_id is not None:
                await self.driver_repo.get_by_id_for_update(t_meta.driver_profile_id)
            await self.trip_repo.get_by_id_for_update(trip_id)
            locked_payment = await self.payment_repo.get_by_id_for_update(payment_id)
            locked_refund = await self.refund_repo.get_by_id_for_update(refund_id)
            assert locked_payment is not None and locked_refund is not None
            pg_now = await self.payment_repo.get_db_now()

            if (
                locked_refund.reconcile_lease_token != lease_token
                or locked_refund.reconcile_lease_expires_at is None
                or locked_refund.reconcile_lease_expires_at <= pg_now
            ):
                if locked_refund.status == RefundStatus.SUCCEEDED:
                    return RefundReconcileResultRead(
                        refund=RefundRead.model_validate(locked_refund),
                        outcome="already_terminal",
                        detail="Refund already completed before reconciliation commit.",
                    )
                raise RefundLeaseError(
                    "Refund reconciliation lease expired or was superseded."
                )

            locked_refund.reconcile_lease_token = None
            locked_refund.reconcile_lease_expires_at = None

            final_res: RefundReconcileResultRead
            if locked_refund.status not in {
                RefundStatus.PENDING,
                RefundStatus.PROCESSING,
            }:
                final_res = RefundReconcileResultRead(
                    refund=RefundRead.model_validate(locked_refund),
                    outcome="already_terminal",
                    detail=f"Refund already in '{locked_refund.status.value}' state.",
                )
            elif gw_result is not None:
                locked_refund.reconcile_attempts += 1
                target_st: str = (
                    "succeeded"
                    if gw_result.status == "processed"
                    else ("failed" if gw_result.status == "failed" else "processing")
                )
                res_kind, detail = apply_authoritative_refund_outcome(
                    payment=locked_payment,
                    refund=locked_refund,
                    target_status=target_st,  # type: ignore[arg-type]
                    gateway_refund_id=gw_result.refund_id,
                    gateway_payment_id=gw_result.payment_id,
                    amount_paise=gw_result.amount_paise,
                    currency=gw_result.currency,
                    pg_now=pg_now,
                )
                await self.refund_repo.create_attempt(
                    RefundAttempt(
                        refund_id=locked_refund.id,
                        attempt_number=next_attempt_num,
                        gateway_refund_id=gw_result.refund_id,
                        status=(
                            PaymentAttemptStatus.SUCCEEDED
                            if res_kind in {"applied", "already_terminal"}
                            and target_st != "failed"
                            else PaymentAttemptStatus.FAILED
                        ),
                        error_code=None if res_kind != "conflicting" else "REFUND_CONFLICT",
                        error_description=detail,
                        raw_response_sanitized=gw_result.sanitized_response,
                    )
                )
                if res_kind == "conflicting":
                    final_res = RefundReconcileResultRead(
                        refund=RefundRead.model_validate(locked_refund),
                        outcome="conflicting",
                        detail=detail,
                    )
                else:
                    await self.session.flush()
                    if locked_refund.status == RefundStatus.SUCCEEDED:
                        from app.modules.payments.earnings import EarningsService

                        await EarningsService(self.session).record_refund_reversal_in_tx(
                            payment=locked_payment, refund=locked_refund
                        )
                    if res_kind == "applied" and locked_refund.status in {
                        RefundStatus.SUCCEEDED,
                        RefundStatus.FAILED,
                    }:
                        from app.modules.notifications.events import emit_refund_event_in_tx

                        await emit_refund_event_in_tx(
                            self.session,
                            passenger_id=locked_payment.passenger_id,
                            refund_id=locked_refund.id,
                            payment_id=locked_refund.payment_id,
                            amount_paise=locked_refund.amount_paise,
                            currency=locked_refund.currency,
                            event_type=(
                                "refund.succeeded"
                                if locked_refund.status == RefundStatus.SUCCEEDED
                                else "refund.failed"
                            ),
                        )
                    out_literal = (
                        "succeeded"
                        if locked_refund.status == RefundStatus.SUCCEEDED
                        else (
                            "failed"
                            if locked_refund.status == RefundStatus.FAILED
                            else "processing"
                        )
                    )
                    final_res = RefundReconcileResultRead(
                        refund=RefundRead.model_validate(locked_refund),
                        outcome=out_literal,  # type: ignore[arg-type]
                        detail=detail,
                    )
            elif lookup_multiple:
                locked_refund.reconcile_attempts += 1
                locked_refund.manual_review_required = True
                locked_refund.next_reconcile_at = None
                await self.refund_repo.create_attempt(
                    RefundAttempt(
                        refund_id=locked_refund.id,
                        attempt_number=next_attempt_num,
                        status=PaymentAttemptStatus.UNCERTAIN,
                        error_code="MULTIPLE_GATEWAY_REFUNDS",
                        error_description=(
                            "Multiple gateway refunds matched deterministic reference."
                        ),
                    )
                )
                from app.modules.notifications.events import emit_admin_alert_in_tx

                await emit_admin_alert_in_tx(
                    self.session,
                    event_type="alert.refund_manual_review",
                    idempotency_key=f"alert.refund_manual_review:{locked_refund.id}",
                    context={
                        "refund_id": str(locked_refund.id),
                        "payment_id": str(locked_refund.payment_id),
                        "reason": "MULTIPLE_GATEWAY_REFUNDS",
                    },
                    source_entity_type="refund",
                    source_entity_id=str(locked_refund.id),
                )
                final_res = RefundReconcileResultRead(
                    refund=RefundRead.model_validate(locked_refund),
                    outcome="manual_review",
                    detail="Multiple gateway refunds matched; manual review required.",
                )
            elif gw_rejected is not None:
                locked_refund.reconcile_attempts += 1
                locked_refund.manual_review_required = True
                locked_refund.next_reconcile_at = None
                await self.refund_repo.create_attempt(
                    RefundAttempt(
                        refund_id=locked_refund.id,
                        attempt_number=next_attempt_num,
                        status=PaymentAttemptStatus.FAILED,
                        error_code=gw_rejected.error_code,
                        error_description=gw_rejected.error_description,
                        raw_response_sanitized=gw_rejected.sanitized_response,
                    )
                )
                from app.modules.notifications.events import emit_admin_alert_in_tx

                await emit_admin_alert_in_tx(
                    self.session,
                    event_type="alert.refund_manual_review",
                    idempotency_key=f"alert.refund_manual_review:{locked_refund.id}",
                    context={
                        "refund_id": str(locked_refund.id),
                        "payment_id": str(locked_refund.payment_id),
                        "reason": gw_rejected.error_code or "GATEWAY_REJECTED",
                    },
                    source_entity_type="refund",
                    source_entity_id=str(locked_refund.id),
                )
                final_res = RefundReconcileResultRead(
                    refund=RefundRead.model_validate(locked_refund),
                    outcome="manual_review",
                    detail=gw_rejected.error_description,
                )
            else:
                locked_refund.reconcile_attempts += 1
                # lookup_empty or gw_uncertain
                err_code = (
                    "REFUND_LOOKUP_EMPTY"
                    if lookup_empty
                    else (gw_uncertain.error_code if gw_uncertain else "UNCERTAIN")
                )
                err_desc = (
                    "No matching refund found on gateway yet; reservation retained."
                    if lookup_empty
                    else (
                        gw_uncertain.error_description
                        if gw_uncertain
                        else "Gateway lookup outcome uncertain."
                    )
                )
                await self.refund_repo.create_attempt(
                    RefundAttempt(
                        refund_id=locked_refund.id,
                        attempt_number=next_attempt_num,
                        status=PaymentAttemptStatus.UNCERTAIN,
                        error_code=err_code,
                        error_description=err_desc,
                        raw_response_sanitized=(
                            gw_uncertain.sanitized_response if gw_uncertain else None
                        ),
                    )
                )
                if (
                    locked_refund.reconcile_attempts
                    >= settings.PAYMENT_REFUND_RECONCILE_MAX_ATTEMPTS
                ):
                    locked_refund.manual_review_required = True
                    locked_refund.next_reconcile_at = None
                    from app.modules.notifications.events import emit_admin_alert_in_tx

                    await emit_admin_alert_in_tx(
                        self.session,
                        event_type="alert.refund_manual_review",
                        idempotency_key=f"alert.refund_manual_review:{locked_refund.id}",
                        context={
                            "refund_id": str(locked_refund.id),
                            "payment_id": str(locked_refund.payment_id),
                            "reason": "RECONCILE_MAX_ATTEMPTS_EXHAUSTED",
                        },
                        source_entity_type="refund",
                        source_entity_id=str(locked_refund.id),
                    )
                    final_res = RefundReconcileResultRead(
                        refund=RefundRead.model_validate(locked_refund),
                        outcome="manual_review",
                        detail="Maximum refund reconciliation attempts exhausted; manual review required.",
                    )
                else:
                    backoff_sec = min(
                        3600,
                        max(
                            settings.PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS,
                            60 * (2 ** min(locked_refund.reconcile_attempts, 6)),
                        ),
                    )
                    locked_refund.next_reconcile_at = pg_now + timedelta(seconds=backoff_sec)
                    final_res = RefundReconcileResultRead(
                        refund=RefundRead.model_validate(locked_refund),
                        outcome="uncertain",
                        detail=err_desc,
                    )

            if actor_user_id is not None:
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=actor_user_id,
                    action="admin_reconcile_refund",
                    entity_type="refund",
                    entity_id=locked_refund.id,
                    idempotency_key=f"admin_rec_ref:{locked_refund.id}:{lease_token}",
                    reason="Admin triggered manual refund gateway reconciliation",
                    before_state=before_state,
                    after_state={
                        "outcome": final_res.outcome,
                        "status": locked_refund.status.value,
                        "gateway_refund_id": locked_refund.gateway_refund_id,
                        "manual_review_required": locked_refund.manual_review_required,
                    },
                )
            return final_res


async def reconcile_pending_refunds(
    session: AsyncSession,
    *,
    gateway: PaymentGateway | None = None,
) -> dict[str, int]:
    """
    Batch-reconcile eligible `PENDING`/`PROCESSING` online refunds using
    `FOR UPDATE SKIP LOCKED` claims and strict lease fencing.
    """
    repo = RefundRepository(session)
    pay_repo = PaymentRepository(session)

    try:
        pg_now = await pay_repo.get_db_now()
        claimed = await repo.claim_due_reconciliation_refunds(
            min_age_seconds=settings.PAYMENT_REFUND_MIN_AGE_SECONDS,
            uncertain_cooldown_seconds=settings.PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS,
            max_attempts=settings.PAYMENT_REFUND_RECONCILE_MAX_ATTEMPTS,
            batch_size=settings.PAYMENT_REFUND_RECONCILE_BATCH_SIZE,
            lease_ttl_seconds=settings.PAYMENT_REFUND_RECONCILE_LEASE_TTL_SECONDS,
            pg_now=pg_now,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    counts: dict[str, int] = {
        "claimed": len(claimed),
        "succeeded": 0,
        "processing": 0,
        "failed": 0,
        "pending": 0,
        "uncertain": 0,
        "conflicting": 0,
        "manual_review": 0,
        "already_terminal": 0,
        "skipped": 0,
    }

    svc = RefundReconciliationService(session, gateway=gateway)
    for refund_id, lease_token in claimed:
        try:
            res = await svc._reconcile_claimed_refund(
                refund_id=refund_id, lease_token=lease_token
            )
            counts[res.outcome] = counts.get(res.outcome, 0) + 1
        except RefundLeaseError:
            counts["skipped"] += 1
        except Exception as exc:
            logger.warning(
                "Refund reconciliation failed for refund_id=%s: %s",
                refund_id,
                type(exc).__name__,
            )
            counts["skipped"] += 1

    return counts


class PayoutReconciliationService:
    """
    Two-phase, lease-fenced payout reconciliation service.
    Never holds DB locks during external HTTP and NEVER calls `create_payout`.
    """

    def __init__(
        self,
        session: AsyncSession,
        gateway: PayoutGateway | None = None,
    ) -> None:
        self.session = session
        self._gateway = gateway
        self.driver_repo = DriverRepository(session)
        self.earnings_repo = EarningsRepository(session)
        self.payment_repo = PaymentRepository(session)
        self.payout_repo = PayoutRepository(session)

    @property
    def gateway(self) -> PayoutGateway:
        if self._gateway is None:
            self._gateway = get_payout_gateway()
        return self._gateway

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def reconcile_payout(
        self,
        *,
        payout_id: uuid.UUID,
        actor_user_id: uuid.UUID | None = None,
    ) -> PayoutReconcileResultRead:
        """Claim and reconcile a single `DriverPayout` (Admin API and tests)."""
        lease_token = uuid.uuid4()
        immediate_res: PayoutReconcileResultRead | None = None
        before_state: dict[str, Any] | None = None
        lease_ttl = timedelta(
            seconds=max(
                settings.PAYOUT_RECONCILE_LEASE_TTL_SECONDS,
                int(
                    settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                    + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                    + 5
                ),
            )
        )

        async with self._transaction():
            payout = await self.payout_repo.get_payout_by_id_for_update(payout_id)
            if payout is None:
                raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")
            before_state = {
                "status": payout.status.value,
                "amount_paise": payout.amount_paise,
                "gateway_payout_id": payout.gateway_payout_id,
                "manual_review_required": payout.manual_review_required,
            }
            if payout.status in {
                PayoutStatus.PAID,
                PayoutStatus.FAILED,
                PayoutStatus.REVERSED,
                PayoutStatus.CANCELLED,
            }:
                immediate_res = PayoutReconcileResultRead(
                    payout=DriverPayoutRead.model_validate(payout),
                    outcome="already_terminal",
                    detail=f"Payout is already in '{payout.status.value}' state.",
                )
            elif payout.gateway_submission_started_at is None:
                immediate_res = PayoutReconcileResultRead(
                    payout=DriverPayoutRead.model_validate(payout),
                    outcome="pending",
                    detail="Payout has not been submitted to external gateway yet.",
                )
            else:
                pg_now = await self.payment_repo.get_db_now()
                if (
                    payout.submission_lease_token is not None
                    and payout.submission_lease_expires_at is not None
                    and payout.submission_lease_expires_at > pg_now
                ):
                    raise PayoutLeaseError(
                        "Payout submission/recovery lease is currently active."
                    )
                if (
                    payout.reconcile_lease_token is not None
                    and payout.reconcile_lease_expires_at is not None
                    and payout.reconcile_lease_expires_at > pg_now
                ):
                    raise PayoutLeaseError(
                        "Payout reconciliation lease is currently active."
                    )
                if payout.gateway_payout_id is None:
                    attempts = await self.payout_repo.list_attempts_for_payout(
                        payout.id
                    )
                    if attempts:
                        cooldown_until = attempts[-1].created_at + timedelta(
                            seconds=settings.PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS
                        )
                        if pg_now < cooldown_until:
                            immediate_res = PayoutReconcileResultRead(
                                payout=DriverPayoutRead.model_validate(payout),
                                outcome="pending",
                                detail="Waiting for uncertain submission cooldown before lookup.",
                            )
                if immediate_res is None:
                    payout.reconcile_lease_token = lease_token
                    payout.reconcile_lease_expires_at = pg_now + lease_ttl

            if immediate_res is not None and actor_user_id is not None:
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=actor_user_id,
                    action="admin_reconcile_payout",
                    entity_type="driver_payout",
                    entity_id=payout.id,
                    idempotency_key=f"admin_rec_po:{payout.id}:{lease_token}",
                    reason="Admin triggered manual payout gateway reconciliation",
                    before_state=before_state,
                    after_state={
                        "outcome": immediate_res.outcome,
                        "status": payout.status.value,
                    },
                )

        if immediate_res is not None:
            return immediate_res

        return await self._reconcile_claimed_payout(
            payout_id=payout_id,
            lease_token=lease_token,
            actor_user_id=actor_user_id,
            before_state=before_state,
        )

    async def _reconcile_claimed_payout(
        self,
        *,
        payout_id: uuid.UUID,
        lease_token: uuid.UUID,
        actor_user_id: uuid.UUID | None = None,
        before_state: dict[str, Any] | None = None,
    ) -> PayoutReconcileResultRead:
        """
        Execute read-only gateway lookup (no DB locks) and fenced Tx 2 update
        for a claimed `DriverPayout`. Never calls `create_payout`.
        """
        async with self._transaction():
            payout = await self.payout_repo.get_payout_by_id(payout_id)
            if payout is None:
                raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")
            gateway_payout_id = payout.gateway_payout_id
            attempts = await self.payout_repo.list_attempts_for_payout(payout_id)
            next_attempt_num = (attempts[-1].attempt_number + 1) if attempts else 1

        gw = self.gateway
        ref_id = build_payout_reference(payout_id)
        gw_result: GatewayPayoutResult | None = None
        gw_rejected: GatewayRejectedError | None = None
        gw_uncertain: GatewayUncertainOutcomeError | None = None
        lookup_empty = False
        lookup_multiple = False

        try:
            if gateway_payout_id is not None:
                gw_result = await gw.fetch_payout(payout_id=gateway_payout_id)
            else:
                matches = await gw.fetch_payout_by_reference(reference_id=ref_id)
                if len(matches) == 1:
                    gw_result = matches[0]
                elif len(matches) > 1:
                    lookup_multiple = True
                else:
                    lookup_empty = True
        except GatewayRejectedError as exc:
            gw_rejected = exc
        except GatewayUncertainOutcomeError as exc:
            gw_uncertain = exc

        # Tx 2: Canonical Lock (DriverProfile -> DriverPayout -> DriverBalance) + Fence
        async with self._transaction():
            p_meta = await self.payout_repo.get_payout_by_id(payout_id)
            assert p_meta is not None
            await self.driver_repo.get_by_id_for_update(p_meta.driver_profile_id)
            locked = await self.payout_repo.get_payout_by_id_for_update(payout_id)
            assert locked is not None
            balance = await self.earnings_repo.get_or_create_balance_for_update(
                locked.driver_profile_id, currency=locked.currency
            )
            pg_now = await self.payment_repo.get_db_now()

            if (
                locked.reconcile_lease_token != lease_token
                or locked.reconcile_lease_expires_at is None
                or locked.reconcile_lease_expires_at <= pg_now
            ):
                if locked.status in {
                    PayoutStatus.PAID,
                    PayoutStatus.FAILED,
                    PayoutStatus.REVERSED,
                }:
                    return PayoutReconcileResultRead(
                        payout=DriverPayoutRead.model_validate(locked),
                        outcome="already_terminal",
                        detail="Payout already finalized before reconciliation commit.",
                    )
                raise PayoutLeaseError(
                    "Payout reconciliation lease expired or was superseded."
                )

            locked.reconcile_lease_token = None
            locked.reconcile_lease_expires_at = None

            final_res: PayoutReconcileResultRead
            if locked.status not in {PayoutStatus.APPROVED, PayoutStatus.PROCESSING}:
                final_res = PayoutReconcileResultRead(
                    payout=DriverPayoutRead.model_validate(locked),
                    outcome="already_terminal",
                    detail=f"Payout already in '{locked.status.value}' state.",
                )
            elif gw_result is not None:
                locked.reconcile_attempts += 1
                target_st: str = (
                    "paid"
                    if gw_result.status == "processed"
                    else (
                        "reversed"
                        if gw_result.status == "reversed"
                        else ("failed" if gw_result.status == "failed" else "processing")
                    )
                )
                res_kind, detail = await apply_authoritative_payout_outcome_in_tx(
                    session=self.session,
                    earnings_repo=self.earnings_repo,
                    balance=balance,
                    payout=locked,
                    target_status=target_st,  # type: ignore[arg-type]
                    gateway_payout_id=gw_result.payout_id,
                    amount_paise=(
                        locked.amount_paise
                        if gw.provider == PayoutProvider.BANK_TRANSFER
                        else gw_result.amount_paise
                    ),
                    currency=gw_result.currency,
                    failure_reason=None if target_st in {"processing", "paid"} else "Gateway payout failed.",
                    pg_now=pg_now,
                )
                await self.payout_repo.create_attempt(
                    DriverPayoutAttempt(
                        payout_id=locked.id,
                        attempt_number=next_attempt_num,
                        gateway_payout_id=gw_result.payout_id,
                        status=(
                            PaymentAttemptStatus.SUCCEEDED
                            if res_kind in {"applied", "already_terminal"}
                            and target_st in {"processing", "paid"}
                            else PaymentAttemptStatus.FAILED
                        ),
                        error_code=None if res_kind != "conflicting" else "PAYOUT_CONFLICT",
                        error_description=detail,
                        raw_response_sanitized=gw_result.sanitized_response,
                    )
                )
                if res_kind == "conflicting":
                    from app.modules.notifications.events import emit_admin_alert_in_tx

                    await emit_admin_alert_in_tx(
                        self.session,
                        event_type="alert.payout_manual_review",
                        idempotency_key=f"alert.payout_manual_review:{locked.id}",
                        context={
                            "payout_id": str(locked.id),
                            "driver_id": str(locked.driver_profile_id),
                            "reason": "PAYOUT_CONFLICT",
                        },
                        source_entity_type="driver_payout",
                        source_entity_id=str(locked.id),
                    )
                    final_res = PayoutReconcileResultRead(
                        payout=DriverPayoutRead.model_validate(locked),
                        outcome="conflicting",
                        detail=detail,
                    )
                else:
                    if res_kind == "applied" and locked.status in {
                        PayoutStatus.PAID,
                        PayoutStatus.FAILED,
                        PayoutStatus.REVERSED,
                    }:
                        from app.modules.drivers.models import DriverProfile
                        from app.modules.notifications.events import (
                            emit_admin_alert_in_tx,
                            emit_payout_event_in_tx,
                        )

                        driver_user_id = await self.session.scalar(
                            select(DriverProfile.user_id).where(
                                DriverProfile.id == locked.driver_profile_id
                            )
                        )
                        if driver_user_id is not None:
                            await emit_payout_event_in_tx(
                                self.session,
                                driver_user_id=driver_user_id,
                                payout_id=locked.id,
                                amount_paise=locked.amount_paise,
                                currency=locked.currency,
                                event_type=(
                                    "payout.paid"
                                    if locked.status == PayoutStatus.PAID
                                    else "payout.failed"
                                ),
                            )
                        if locked.status in {PayoutStatus.FAILED, PayoutStatus.REVERSED}:
                            await emit_admin_alert_in_tx(
                                self.session,
                                event_type="alert.payout_failed",
                                idempotency_key=f"alert.payout_failed:{locked.id}",
                                context={
                                    "payout_id": str(locked.id),
                                    "driver_id": str(locked.driver_profile_id),
                                    "status": locked.status.value,
                                },
                                source_entity_type="driver_payout",
                                source_entity_id=str(locked.id),
                            )
                    out_literal = (
                        "paid"
                        if locked.status == PayoutStatus.PAID
                        else (
                            "reversed"
                            if locked.status == PayoutStatus.REVERSED
                            else (
                                "failed"
                                if locked.status == PayoutStatus.FAILED
                                else "processing"
                            )
                        )
                    )
                    final_res = PayoutReconcileResultRead(
                        payout=DriverPayoutRead.model_validate(locked),
                        outcome=out_literal,  # type: ignore[arg-type]
                        detail=detail,
                    )
            elif lookup_multiple:
                locked.reconcile_attempts += 1
                locked.manual_review_required = True
                locked.next_reconcile_at = None
                await self.payout_repo.create_attempt(
                    DriverPayoutAttempt(
                        payout_id=locked.id,
                        attempt_number=next_attempt_num,
                        status=PaymentAttemptStatus.UNCERTAIN,
                        error_code="MULTIPLE_GATEWAY_PAYOUTS",
                        error_description="Multiple gateway payouts matched deterministic reference.",
                    )
                )
                from app.modules.notifications.events import emit_admin_alert_in_tx

                await emit_admin_alert_in_tx(
                    self.session,
                    event_type="alert.payout_manual_review",
                    idempotency_key=f"alert.payout_manual_review:{locked.id}",
                    context={
                        "payout_id": str(locked.id),
                        "driver_id": str(locked.driver_profile_id),
                        "reason": "MULTIPLE_GATEWAY_PAYOUTS",
                    },
                    source_entity_type="driver_payout",
                    source_entity_id=str(locked.id),
                )
                final_res = PayoutReconcileResultRead(
                    payout=DriverPayoutRead.model_validate(locked),
                    outcome="manual_review",
                    detail="Multiple gateway payouts matched; manual review required.",
                )
            elif gw_rejected is not None:
                locked.reconcile_attempts += 1
                locked.manual_review_required = True
                locked.next_reconcile_at = None
                await self.payout_repo.create_attempt(
                    DriverPayoutAttempt(
                        payout_id=locked.id,
                        attempt_number=next_attempt_num,
                        status=PaymentAttemptStatus.FAILED,
                        error_code=gw_rejected.error_code,
                        error_description=gw_rejected.error_description,
                        raw_response_sanitized=gw_rejected.sanitized_response,
                    )
                )
                from app.modules.notifications.events import emit_admin_alert_in_tx

                await emit_admin_alert_in_tx(
                    self.session,
                    event_type="alert.payout_manual_review",
                    idempotency_key=f"alert.payout_manual_review:{locked.id}",
                    context={
                        "payout_id": str(locked.id),
                        "driver_id": str(locked.driver_profile_id),
                        "reason": gw_rejected.error_code or "GATEWAY_REJECTED",
                    },
                    source_entity_type="driver_payout",
                    source_entity_id=str(locked.id),
                )
                final_res = PayoutReconcileResultRead(
                    payout=DriverPayoutRead.model_validate(locked),
                    outcome="manual_review",
                    detail=gw_rejected.error_description,
                )
            else:
                locked.reconcile_attempts += 1
                err_code = (
                    "PAYOUT_LOOKUP_EMPTY"
                    if lookup_empty
                    else (gw_uncertain.error_code if gw_uncertain else "UNCERTAIN")
                )
                err_desc = (
                    "No matching payout found on gateway yet; reservation retained."
                    if lookup_empty
                    else (
                        gw_uncertain.error_description
                        if gw_uncertain
                        else "Gateway lookup outcome uncertain."
                    )
                )
                await self.payout_repo.create_attempt(
                    DriverPayoutAttempt(
                        payout_id=locked.id,
                        attempt_number=next_attempt_num,
                        status=PaymentAttemptStatus.UNCERTAIN,
                        error_code=err_code,
                        error_description=err_desc,
                        raw_response_sanitized=(
                            gw_uncertain.sanitized_response if gw_uncertain else None
                        ),
                    )
                )
                if locked.reconcile_attempts >= settings.PAYOUT_RECONCILE_MAX_ATTEMPTS:
                    locked.manual_review_required = True
                    locked.next_reconcile_at = None
                    from app.modules.notifications.events import emit_admin_alert_in_tx

                    await emit_admin_alert_in_tx(
                        self.session,
                        event_type="alert.payout_manual_review",
                        idempotency_key=f"alert.payout_manual_review:{locked.id}",
                        context={
                            "payout_id": str(locked.id),
                            "driver_id": str(locked.driver_profile_id),
                            "reason": "RECONCILE_MAX_ATTEMPTS_EXHAUSTED",
                        },
                        source_entity_type="driver_payout",
                        source_entity_id=str(locked.id),
                    )
                    final_res = PayoutReconcileResultRead(
                        payout=DriverPayoutRead.model_validate(locked),
                        outcome="manual_review",
                        detail="Maximum payout reconciliation attempts exhausted; manual review required.",
                    )
                else:
                    backoff_sec = min(
                        3600,
                        max(
                            settings.PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS,
                            60 * (2 ** min(locked.reconcile_attempts, 6)),
                        ),
                    )
                    locked.next_reconcile_at = pg_now + timedelta(seconds=backoff_sec)
                    final_res = PayoutReconcileResultRead(
                        payout=DriverPayoutRead.model_validate(locked),
                        outcome="uncertain",
                        detail=err_desc,
                    )

            if actor_user_id is not None:
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=actor_user_id,
                    action="admin_reconcile_payout",
                    entity_type="driver_payout",
                    entity_id=locked.id,
                    idempotency_key=f"admin_rec_po:{locked.id}:{lease_token}",
                    reason="Admin triggered manual payout gateway reconciliation",
                    before_state=before_state,
                    after_state={
                        "outcome": final_res.outcome,
                        "status": locked.status.value,
                        "gateway_payout_id": locked.gateway_payout_id,
                        "manual_review_required": locked.manual_review_required,
                    },
                )
            return final_res


async def reconcile_pending_payouts(
    session: AsyncSession,
    *,
    gateway: PayoutGateway | None = None,
) -> dict[str, int]:
    """
    Batch-reconcile eligible submitted `APPROVED`/`PROCESSING` payouts using
    `FOR UPDATE SKIP LOCKED` claims and strict lease fencing.
    """
    repo = PayoutRepository(session)
    pay_repo = PaymentRepository(session)

    try:
        pg_now = await pay_repo.get_db_now()
        claimed = await repo.claim_due_reconciliation_payouts(
            min_age_seconds=settings.PAYOUT_RECONCILE_MIN_AGE_SECONDS,
            uncertain_cooldown_seconds=settings.PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS,
            max_attempts=settings.PAYOUT_RECONCILE_MAX_ATTEMPTS,
            batch_size=settings.PAYOUT_RECONCILE_BATCH_SIZE,
            lease_ttl_seconds=settings.PAYOUT_RECONCILE_LEASE_TTL_SECONDS,
            pg_now=pg_now,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    counts: dict[str, int] = {
        "claimed": len(claimed),
        "paid": 0,
        "processing": 0,
        "failed": 0,
        "reversed": 0,
        "pending": 0,
        "uncertain": 0,
        "conflicting": 0,
        "manual_review": 0,
        "already_terminal": 0,
        "skipped": 0,
    }

    svc = PayoutReconciliationService(session, gateway=gateway)
    for payout_id, lease_token in claimed:
        try:
            res = await svc._reconcile_claimed_payout(
                payout_id=payout_id, lease_token=lease_token
            )
            counts[res.outcome] = counts.get(res.outcome, 0) + 1
        except PayoutLeaseError:
            counts["skipped"] += 1
        except Exception as exc:
            logger.warning(
                "Payout reconciliation failed for payout_id=%s: %s",
                payout_id,
                type(exc).__name__,
            )
            counts["skipped"] += 1

    return counts


def _build_cli_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="RideFlow Payment & Cross-System Financial Reconciliation CLI"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute read-only cross-system discrepancy detection with zero DB writes or gateway calls.",
    )
    parser.add_argument(
        "--audit-only",
        action="store_true",
        help="Run cross-system discrepancy detection only without gateway reconciliation workers.",
    )
    parser.add_argument(
        "--lookback-hours",
        type=int,
        default=None,
        help="Lookback window in hours for discrepancy detection.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Maximum items per detection query (1..1000).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = _build_cli_parser().parse_args(argv)
    try:
        summary = asyncio.run(
            run_reconcile_cli(
                dry_run=args.dry_run,
                audit_only=args.audit_only,
                lookback_hours=args.lookback_hours,
                batch_size=args.batch_size,
            )
        )
        print(json.dumps(summary, sort_keys=True))
        return 0
    except Exception as exc:
        logger.error("Payment reconciliation CLI failed: %s", type(exc).__name__)
        print(
            json.dumps(
                {
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "error": str(exc)[:300],
                },
                sort_keys=True,
            )
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
