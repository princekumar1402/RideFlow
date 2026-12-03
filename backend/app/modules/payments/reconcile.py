"""
RideFlow — Payment Reconciliation Service & CLI (Milestone 10, Phase 3E)

Usage (from `backend/`):
    python -m app.modules.payments.reconcile
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
import logging
import sys
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import configure_logging
from app.database.session import async_session_factory, close_db_connection
from app.modules.payments.gateway import (
    GatewayError,
    GatewayPaymentResult,
    GatewayRejectedError,
    PaymentGateway,
    get_payment_gateway,
)
from app.modules.payments.models import (
    Payment,
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentStatus,
)
from app.modules.payments.repository import PaymentRepository
from app.modules.payments.schemas import PaymentRead, ReconciliationResultRead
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
        self, *, payment_id: uuid.UUID
    ) -> ReconciliationResultRead:
        """
        Claim and reconcile a single `Payment` (used by Admin API and tests).
        """
        lease_token = uuid.uuid4()
        immediate_res: ReconciliationResultRead | None = None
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
            if payment.status not in {PaymentStatus.PENDING, PaymentStatus.AUTHORIZED}:
                immediate_res = ReconciliationResultRead(
                    payment=PaymentRead.model_validate(payment),
                    outcome="already_terminal",
                    detail=f"Payment is already in '{payment.status.value}' state.",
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
        )

    async def _reconcile_claimed_payment(
        self,
        *,
        payment_id: uuid.UUID,
        lease_token: uuid.UUID,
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


async def run_reconcile_cli() -> dict[str, int]:
    import app.modules.auth.models  # noqa: F401
    import app.modules.trips.models  # noqa: F401

    try:
        async with async_session_factory() as session:
            counts = await reconcile_pending_payments(session)
            logger.info("Payment reconciliation batch completed: %s", counts)
            return counts
    finally:
        await close_db_connection()


def main() -> int:
    configure_logging()
    try:
        asyncio.run(run_reconcile_cli())
        return 0
    except Exception as exc:
        logger.error("Payment reconciliation CLI failed: %s", type(exc).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
