"""
RideFlow — Refund Service & At-Most-Once Gateway Submission Orchestration
(Milestone 10, Phase 4B)

Enforces:
- Canonical lock ordering: Trip -> Payment -> Refund (never locks User)
- Reserved-balance accounting across PENDING, PROCESSING, and SUCCEEDED refunds
- Write-once durable submission marker `gateway_submission_started_at`
  (committed in Tx 1 before external HTTP; never reset by lease expiry,
  reconciliation, or webhooks)
- PostgreSQL `CURRENT_TIMESTAMP` lease-expiry fencing for both creation and reconciliation
- Single `Payment.refunded_amount_paise` increment on `PENDING|PROCESSING -> SUCCEEDED`
- ADMIN-only cash refund settlement without external gateway calls
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import logging
from typing import Literal
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.payments.gateway import (
    GatewayError,
    GatewayRefundResult,
    GatewayRejectedError,
    GatewayUncertainOutcomeError,
    PaymentGateway,
    get_payment_gateway,
)
from app.modules.payments.models import (
    Payment,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    Refund,
    RefundAttempt,
    RefundStatus,
)
from app.modules.payments.repository import PaymentRepository, RefundRepository
from app.modules.payments.schemas import (
    CashRefundRequest,
    RefundCreateRequest,
    RefundRead,
)
from app.schemas.pagination import PaginatedResponse
from app.modules.payments.service import (
    PaymentError,
    PaymentGatewayRejectedError,
    PaymentGatewayUncertainError,
    PaymentNotFoundError,
    PaymentStateConflictError,
    PaymentValidationError,
    UnauthorizedPaymentAccessError,
)
from app.modules.trips.repository import TripRepository
from app.modules.users.models import User, UserRole

logger = logging.getLogger(__name__)


class RefundLeaseError(PaymentError):
    """Raised when a refund creation or reconciliation lease is expired or superseded."""


def build_refund_reference(refund_id: uuid.UUID) -> str:
    """Deterministic RideFlow reference stored in Razorpay refund notes."""
    return f"rf_ref_{refund_id.hex}"


def apply_authoritative_refund_outcome(
    *,
    payment: Payment,
    refund: Refund,
    target_status: Literal["processing", "succeeded", "failed"],
    gateway_refund_id: str | None,
    gateway_payment_id: str | None,
    amount_paise: int | None,
    currency: str | None,
    pg_now: datetime,
    invalidate_creation_lease: bool = True,
    invalidate_reconcile_lease: bool = True,
) -> tuple[
    Literal["applied", "already_terminal", "ignored_out_of_order", "conflicting"],
    str | None,
]:
    """
    Shared state-transition helper for `Refund` & `Payment.refunded_amount_paise`.
    Must ONLY be called while holding `Trip -> Payment -> Refund (FOR UPDATE)`.
    Never resets `gateway_submission_started_at`.
    """
    if (
        gateway_payment_id is not None
        and payment.gateway_payment_id is not None
        and gateway_payment_id != payment.gateway_payment_id
    ):
        refund.manual_review_required = True
        return (
            "conflicting",
            f"Gateway payment_id mismatch ('{gateway_payment_id}' != '{payment.gateway_payment_id}').",
        )

    if amount_paise is not None and amount_paise != refund.amount_paise:
        refund.manual_review_required = True
        return (
            "conflicting",
            f"Gateway refund amount mismatch ({amount_paise} != {refund.amount_paise}).",
        )

    if currency is not None and currency.upper() != refund.currency.upper():
        refund.manual_review_required = True
        return (
            "conflicting",
            f"Gateway refund currency mismatch ('{currency}' != '{refund.currency}').",
        )

    if (
        gateway_refund_id is not None
        and refund.gateway_refund_id is not None
        and gateway_refund_id != refund.gateway_refund_id
    ):
        refund.manual_review_required = True
        return (
            "conflicting",
            f"Conflicting gateway_refund_id ('{gateway_refund_id}' != '{refund.gateway_refund_id}').",
        )

    if refund.status == RefundStatus.SUCCEEDED:
        return "already_terminal", "Refund is already SUCCEEDED."
    if refund.status in {RefundStatus.FAILED, RefundStatus.CANCELLED}:
        return (
            "ignored_out_of_order",
            f"Refund is already terminal in '{refund.status.value}' state.",
        )

    if target_status == "processing":
        if gateway_refund_id is not None and refund.gateway_refund_id is None:
            refund.gateway_refund_id = gateway_refund_id
        if refund.status == RefundStatus.PENDING:
            refund.transition_to(RefundStatus.PROCESSING)
        if invalidate_reconcile_lease:
            refund.reconcile_lease_token = None
            refund.reconcile_lease_expires_at = None
        return "applied", None

    if target_status == "failed":
        if gateway_refund_id is not None and refund.gateway_refund_id is None:
            refund.gateway_refund_id = gateway_refund_id
        refund.transition_to(RefundStatus.FAILED)
        refund.failed_at = pg_now
        refund.next_reconcile_at = None
        if invalidate_creation_lease:
            refund.creation_lease_token = None
            refund.creation_lease_expires_at = None
        if invalidate_reconcile_lease:
            refund.reconcile_lease_token = None
            refund.reconcile_lease_expires_at = None
        return "applied", None

    # target_status == "succeeded"
    if payment.refunded_amount_paise + refund.amount_paise > payment.captured_amount_paise:
        refund.manual_review_required = True
        return (
            "conflicting",
            "Refund amount would exceed captured payment balance.",
        )

    if gateway_refund_id is not None and refund.gateway_refund_id is None:
        refund.gateway_refund_id = gateway_refund_id
    refund.transition_to(RefundStatus.SUCCEEDED)
    refund.processed_at = pg_now
    refund.next_reconcile_at = None
    if invalidate_creation_lease:
        refund.creation_lease_token = None
        refund.creation_lease_expires_at = None
    if invalidate_reconcile_lease:
        refund.reconcile_lease_token = None
        refund.reconcile_lease_expires_at = None

    payment.refunded_amount_paise += refund.amount_paise
    target_payment_status = (
        PaymentStatus.REFUNDED
        if payment.refunded_amount_paise == payment.captured_amount_paise
        else PaymentStatus.PARTIALLY_REFUNDED
    )
    if payment.status != target_payment_status:
        payment.transition_to(target_payment_status)
    payment.reconcile_lease_token = None
    payment.reconcile_lease_expires_at = None

    return "applied", None


class RefundService:
    """
    Orchestrates online and cash refunds with at-most-once automated gateway
    submission and lease-fenced recovery.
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

    @staticmethod
    def _validate_idempotency_key(idempotency_key: str) -> str:
        cleaned = (idempotency_key or "").strip()
        if not cleaned or len(cleaned) > 128:
            raise PaymentValidationError(
                "Idempotency-Key header is required and must be 1..128 characters."
            )
        return cleaned

    @staticmethod
    def _creation_lease_ttl() -> timedelta:
        return timedelta(
            seconds=(
                settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                + 5.0
            )
        )

    async def create_online_refund(
        self,
        *,
        current_user: User,
        payment_id: uuid.UUID,
        idempotency_key: str,
        payload: RefundCreateRequest,
        simulate_crash_before_http: bool = False,
        simulate_crash_after_http: bool = False,
    ) -> tuple[RefundRead, bool]:
        """
        Initiate or recover an online gateway refund for a captured `Payment`.
        Returns `(RefundRead, created_newly)`.
        """
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required to initiate refunds.")
        idem_key = self._validate_idempotency_key(idempotency_key)

        payment_meta = await self.payment_repo.get_by_id(payment_id)
        if payment_meta is None:
            raise PaymentNotFoundError(f"Payment '{payment_id}' not found.")

        gw = self.gateway
        lease_token = uuid.uuid4()
        lease_ttl = self._creation_lease_ttl()

        action_mode: Literal["return", "submit_create", "recover_lookup"] = "submit_create"
        immediate_read: RefundRead | None = None
        refund_id: uuid.UUID | None = None
        gateway_payment_id: str | None = None
        amount_paise: int = 0
        currency: str = "INR"
        attempt_number: int = 1

        # ------------------------------------------------------------------
        # Tx 1: Canonical Lock (Trip -> Payment [-> Refund]), Reserve, Marker & Lease
        # ------------------------------------------------------------------
        async with self._transaction():
            await self.trip_repo.get_by_id_for_update(payment_meta.trip_id)
            payment = await self.payment_repo.get_by_id_for_update(payment_id)
            if payment is None:
                raise PaymentNotFoundError(f"Payment '{payment_id}' not found.")

            if payment.method != PaymentMethod.ONLINE_GATEWAY:
                raise PaymentStateConflictError(
                    "Use cash refund endpoint for cash payments."
                )
            if payment.status not in {
                PaymentStatus.CAPTURED,
                PaymentStatus.PARTIALLY_REFUNDED,
            }:
                raise PaymentStateConflictError(
                    f"Payment in '{payment.status.value}' state cannot be refunded."
                )
            if not payment.gateway_payment_id:
                raise PaymentStateConflictError(
                    "Payment has no gateway_payment_id for online refund."
                )

            pg_now = await self.payment_repo.get_db_now()
            existing = await self.refund_repo.get_by_actor_idempotency(
                current_user.id, idem_key
            )
            if existing is not None:
                if existing.payment_id != payment.id:
                    raise PaymentStateConflictError(
                        "Idempotency-Key was already used for a different payment."
                    )
                locked_refund = await self.refund_repo.get_by_id_for_update(existing.id)
                assert locked_refund is not None
                if locked_refund.status in {
                    RefundStatus.SUCCEEDED,
                    RefundStatus.FAILED,
                    RefundStatus.CANCELLED,
                } or (
                    locked_refund.status == RefundStatus.PROCESSING
                    and locked_refund.gateway_refund_id is not None
                ):
                    immediate_read = RefundRead.model_validate(locked_refund)
                    action_mode = "return"
                elif locked_refund.gateway_refund_id is not None:
                    immediate_read = RefundRead.model_validate(locked_refund)
                    action_mode = "return"
                else:
                    if (
                        locked_refund.creation_lease_token is not None
                        and locked_refund.creation_lease_expires_at is not None
                        and locked_refund.creation_lease_expires_at > pg_now
                    ):
                        raise PaymentStateConflictError(
                            "Refund creation or recovery is already in progress."
                        )
                    if (
                        locked_refund.reconcile_lease_token is not None
                        and locked_refund.reconcile_lease_expires_at is not None
                        and locked_refund.reconcile_lease_expires_at > pg_now
                    ):
                        raise PaymentStateConflictError(
                            "Refund reconciliation is currently in progress."
                        )

                    # Durable submission marker MUST NEVER be reset and blocks duplicate create_refund.
                    if locked_refund.gateway_submission_started_at is None:
                        raise PaymentStateConflictError(
                            "Refund missing submission marker; manual review required."
                        )

                    attempts = await self.refund_repo.list_attempts_for_refund(
                        locked_refund.id
                    )
                    if attempts:
                        cooldown_until = attempts[-1].created_at + timedelta(
                            seconds=settings.PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS
                        )
                        if pg_now < cooldown_until:
                            raise PaymentStateConflictError(
                                "Previous refund submission outcome is uncertain; "
                                "retry read-only lookup after cooldown."
                            )

                    attempt_number = (attempts[-1].attempt_number + 1) if attempts else 1
                    locked_refund.creation_lease_token = lease_token
                    locked_refund.creation_lease_expires_at = pg_now + lease_ttl
                    await self.refund_repo.create_attempt(
                        RefundAttempt(
                            refund_id=locked_refund.id,
                            attempt_number=attempt_number,
                            status=PaymentAttemptStatus.INITIATED,
                        )
                    )
                    refund_id = locked_refund.id
                    gateway_payment_id = payment.gateway_payment_id
                    amount_paise = locked_refund.amount_paise
                    currency = locked_refund.currency
                    action_mode = "recover_lookup"
            else:
                reserved_paise = await self.refund_repo.sum_reserved_paise_for_payment(
                    payment.id
                )
                remaining_paise = payment.captured_amount_paise - reserved_paise
                req_amount = (
                    payload.amount_paise
                    if payload.amount_paise is not None
                    else remaining_paise
                )
                if req_amount <= 0 or reserved_paise + req_amount > payment.captured_amount_paise:
                    raise PaymentStateConflictError(
                        "Requested refund amount exceeds remaining refundable balance."
                    )

                new_refund = Refund(
                    payment_id=payment.id,
                    trip_id=payment.trip_id,
                    passenger_id=payment.passenger_id,
                    initiated_by_user_id=current_user.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=payment.provider,
                    status=RefundStatus.PENDING,
                    amount_paise=req_amount,
                    currency=payment.currency,
                    reason=payload.reason,
                    idempotency_key=idem_key,
                    gateway_submission_started_at=pg_now,
                    creation_lease_token=lease_token,
                    creation_lease_expires_at=pg_now + lease_ttl,
                )
                try:
                    async with self.session.begin_nested():
                        await self.refund_repo.create_refund(new_refund)
                        await self.refund_repo.create_attempt(
                            RefundAttempt(
                                refund_id=new_refund.id,
                                attempt_number=1,
                                status=PaymentAttemptStatus.INITIATED,
                            )
                        )
                        from app.modules.notifications.events import (
                            emit_refund_event_in_tx,
                        )

                        await emit_refund_event_in_tx(
                            self.session,
                            passenger_id=new_refund.passenger_id,
                            refund_id=new_refund.id,
                            payment_id=new_refund.payment_id,
                            amount_paise=new_refund.amount_paise,
                            currency=new_refund.currency,
                            event_type="refund.initiated",
                        )
                        from app.modules.payments.audit import (
                            record_financial_audit_log_in_tx,
                        )

                        await record_financial_audit_log_in_tx(
                            self.session,
                            admin_user_id=current_user.id,
                            action="create_online_refund",
                            entity_type="refund",
                            entity_id=new_refund.id,
                            idempotency_key=f"online_refund:{current_user.id}:{idem_key}",
                            reason=payload.reason,
                            before_state={
                                "payment_id": str(payment.id),
                                "payment_status": payment.status.value,
                                "captured_amount_paise": payment.captured_amount_paise,
                                "refunded_amount_paise": payment.refunded_amount_paise,
                            },
                            after_state={
                                "refund_id": str(new_refund.id),
                                "amount_paise": new_refund.amount_paise,
                                "status": new_refund.status.value,
                            },
                        )
                except IntegrityError as exc:
                    raise PaymentStateConflictError(
                        "Concurrent refund creation conflict; retry request."
                    ) from exc

                refund_id = new_refund.id
                gateway_payment_id = payment.gateway_payment_id
                amount_paise = req_amount
                currency = payment.currency
                action_mode = "submit_create"

        if action_mode == "return":
            assert immediate_read is not None
            return immediate_read, False

        assert refund_id is not None and gateway_payment_id is not None
        rf_ref = build_refund_reference(refund_id)

        # ------------------------------------------------------------------
        # External Gateway Phase (Zero DB Locks Held)
        # ------------------------------------------------------------------
        gw_result: GatewayRefundResult | None = None
        gw_rejected: GatewayRejectedError | None = None
        gw_uncertain: GatewayUncertainOutcomeError | None = None
        lookup_multiple: bool = False
        lookup_empty: bool = False

        if action_mode == "submit_create":
            if simulate_crash_before_http:
                raise RuntimeError("Simulated crash after Tx 1 marker commit before HTTP.")
            try:
                gw_result = await gw.create_refund(
                    payment_id=gateway_payment_id,
                    amount_paise=amount_paise,
                    notes={"rideflow_refund_id": rf_ref},
                )
            except GatewayRejectedError as exc:
                gw_rejected = exc
            except GatewayUncertainOutcomeError as exc:
                gw_uncertain = exc
            if simulate_crash_after_http:
                raise RuntimeError("Simulated crash after HTTP create_refund before Tx 2.")
        else:
            # Read-only lookup ONLY; never call create_refund!
            try:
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

        # ------------------------------------------------------------------
        # Tx 2: Fenced Lease Validation & Atomic Persistence
        # ------------------------------------------------------------------
        post_tx_error: Exception | None = None
        result_tuple: tuple[RefundRead, bool] | None = None
        trip_meta = await self.trip_repo.get_by_id(payment_meta.trip_id)

        async with self._transaction():
            if trip_meta is not None and trip_meta.driver_profile_id is not None:
                await self.driver_repo.get_by_id_for_update(
                    trip_meta.driver_profile_id
                )
            await self.trip_repo.get_by_id_for_update(payment_meta.trip_id)
            payment = await self.payment_repo.get_by_id_for_update(payment_id)
            refund = await self.refund_repo.get_by_id_for_update(refund_id)
            assert payment is not None and refund is not None
            pg_now = await self.payment_repo.get_db_now()

            # Mandatory PostgreSQL time & token fence
            if (
                refund.creation_lease_token != lease_token
                or refund.creation_lease_expires_at is None
                or refund.creation_lease_expires_at <= pg_now
            ):
                if refund.status == RefundStatus.SUCCEEDED:
                    result_tuple = (RefundRead.model_validate(refund), False)
                else:
                    raise RefundLeaseError(
                        "Refund creation lease expired or was superseded before commit."
                    )
            else:
                refund.creation_lease_token = None
                refund.creation_lease_expires_at = None

                if gw_result is not None:
                    target_st: Literal["processing", "succeeded", "failed"] = (
                        "succeeded"
                        if gw_result.status == "processed"
                        else ("failed" if gw_result.status == "failed" else "processing")
                    )
                    outcome, detail = apply_authoritative_refund_outcome(
                        payment=payment,
                        refund=refund,
                        target_status=target_st,
                        gateway_refund_id=gw_result.refund_id,
                        gateway_payment_id=gw_result.payment_id,
                        amount_paise=gw_result.amount_paise,
                        currency=gw_result.currency,
                        pg_now=pg_now,
                    )
                    await self.refund_repo.create_attempt(
                        RefundAttempt(
                            refund_id=refund.id,
                            attempt_number=attempt_number + 1,
                            gateway_refund_id=gw_result.refund_id,
                            status=(
                                PaymentAttemptStatus.SUCCEEDED
                                if outcome in {"applied", "already_terminal"}
                                and target_st != "failed"
                                else PaymentAttemptStatus.FAILED
                            ),
                            error_code=None if outcome != "conflicting" else "REFUND_CONFLICT",
                            error_description=detail,
                            raw_response_sanitized=gw_result.sanitized_response,
                        )
                    )
                    if outcome == "conflicting":
                        post_tx_error = PaymentStateConflictError(
                            detail or "Refund conflict."
                        )
                    else:
                        await self.session.flush()
                        if refund.status == RefundStatus.SUCCEEDED:
                            from app.modules.payments.earnings import EarningsService

                            await EarningsService(self.session).record_refund_reversal_in_tx(
                                payment=payment, refund=refund
                            )
                        if refund.status in {
                            RefundStatus.SUCCEEDED,
                            RefundStatus.FAILED,
                        }:
                            from app.modules.notifications.events import (
                                emit_refund_event_in_tx,
                            )

                            await emit_refund_event_in_tx(
                                self.session,
                                passenger_id=refund.passenger_id,
                                refund_id=refund.id,
                                payment_id=refund.payment_id,
                                amount_paise=refund.amount_paise,
                                currency=refund.currency,
                                event_type=(
                                    "refund.succeeded"
                                    if refund.status == RefundStatus.SUCCEEDED
                                    else "refund.failed"
                                ),
                            )
                        result_tuple = (
                            RefundRead.model_validate(refund),
                            (action_mode == "submit_create"),
                        )
                elif gw_rejected is not None:
                    apply_authoritative_refund_outcome(
                        payment=payment,
                        refund=refund,
                        target_status="failed",
                        gateway_refund_id=None,
                        gateway_payment_id=None,
                        amount_paise=None,
                        currency=None,
                        pg_now=pg_now,
                    )
                    from app.modules.notifications.events import emit_refund_event_in_tx

                    await emit_refund_event_in_tx(
                        self.session,
                        passenger_id=refund.passenger_id,
                        refund_id=refund.id,
                        payment_id=refund.payment_id,
                        amount_paise=refund.amount_paise,
                        currency=refund.currency,
                        event_type="refund.failed",
                    )
                    await self.refund_repo.create_attempt(
                        RefundAttempt(
                            refund_id=refund.id,
                            attempt_number=attempt_number + 1,
                            status=PaymentAttemptStatus.FAILED,
                            error_code=gw_rejected.error_code,
                            error_description=gw_rejected.error_description,
                            raw_response_sanitized=gw_rejected.sanitized_response,
                        )
                    )
                    post_tx_error = PaymentGatewayRejectedError(
                        gw_rejected.error_description
                    )
                elif lookup_multiple:
                    refund.manual_review_required = True
                    refund.next_reconcile_at = None
                    from app.modules.notifications.events import emit_admin_alert_in_tx

                    await emit_admin_alert_in_tx(
                        self.session,
                        event_type="alert.refund_manual_review",
                        idempotency_key=f"alert.refund_mr:{refund.id}",
                        context={
                            "refund_id": str(refund.id),
                            "payment_id": str(refund.payment_id),
                        },
                        source_entity_type="refund",
                        source_entity_id=str(refund.id),
                    )
                    await self.refund_repo.create_attempt(
                        RefundAttempt(
                            refund_id=refund.id,
                            attempt_number=attempt_number + 1,
                            status=PaymentAttemptStatus.UNCERTAIN,
                            error_code="MULTIPLE_GATEWAY_REFUNDS",
                            error_description=(
                                "Multiple gateway refunds matched deterministic reference; "
                                "manual review required."
                            ),
                        )
                    )
                    post_tx_error = PaymentStateConflictError(
                        "Multiple gateway refunds matched; escalated for manual review."
                    )
                else:
                    # gw_uncertain or lookup_empty: retain reservation, schedule cooldown reconciliation
                    err_code = (
                        "REFUND_LOOKUP_EMPTY"
                        if lookup_empty
                        else (gw_uncertain.error_code if gw_uncertain else "UNCERTAIN")
                    )
                    err_desc = (
                        "No gateway refund found yet for submitted reference; retaining reservation."
                        if lookup_empty
                        else (
                            gw_uncertain.error_description
                            if gw_uncertain
                            else "Gateway outcome uncertain."
                        )
                    )
                    refund.next_reconcile_at = pg_now + timedelta(
                        seconds=settings.PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS
                    )
                    await self.refund_repo.create_attempt(
                        RefundAttempt(
                            refund_id=refund.id,
                            attempt_number=attempt_number + 1,
                            status=PaymentAttemptStatus.UNCERTAIN,
                            error_code=err_code,
                            error_description=err_desc,
                            raw_response_sanitized=(
                                gw_uncertain.sanitized_response if gw_uncertain else None
                            ),
                        )
                    )
                    post_tx_error = PaymentGatewayUncertainError(err_desc)

        if post_tx_error is not None:
            raise post_tx_error
        assert result_tuple is not None
        return result_tuple

    async def settle_cash_refund(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        idempotency_key: str,
        payload: CashRefundRequest,
    ) -> tuple[RefundRead, bool]:
        """
        ADMIN-only manual cash refund settlement.
        Never contacts Razorpay or any external payment gateway.
        """
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError(
                "Only ADMIN users may settle cash refunds."
            )
        idem_key = self._validate_idempotency_key(idempotency_key)
        trip_meta = await self.trip_repo.get_by_id(trip_id)

        async with self._transaction():
            if trip_meta is not None and trip_meta.driver_profile_id is not None:
                await self.driver_repo.get_by_id_for_update(
                    trip_meta.driver_profile_id
                )
            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

            payment = await self.payment_repo.get_active_or_captured_for_trip(
                trip_id, for_update=True
            )
            if payment is None:
                raise PaymentNotFoundError(
                    f"No captured payment found for trip '{trip_id}'."
                )
            if payment.method != PaymentMethod.CASH:
                raise PaymentStateConflictError(
                    "Cash refund endpoint can only be used for CASH payments."
                )
            if payment.status not in {
                PaymentStatus.CAPTURED,
                PaymentStatus.PARTIALLY_REFUNDED,
            }:
                raise PaymentStateConflictError(
                    f"Payment in '{payment.status.value}' state cannot be refunded."
                )

            existing = await self.refund_repo.get_by_actor_idempotency(
                current_user.id, idem_key
            )
            if existing is not None:
                if existing.payment_id != payment.id:
                    raise PaymentStateConflictError(
                        "Idempotency-Key was already used for a different payment."
                    )
                return RefundRead.model_validate(existing), False

            pg_now = await self.payment_repo.get_db_now()
            reserved_paise = await self.refund_repo.sum_reserved_paise_for_payment(
                payment.id
            )
            remaining_paise = payment.captured_amount_paise - reserved_paise
            req_amount = (
                payload.amount_paise
                if payload.amount_paise is not None
                else remaining_paise
            )
            if req_amount <= 0 or reserved_paise + req_amount > payment.captured_amount_paise:
                raise PaymentStateConflictError(
                    "Requested cash refund exceeds remaining refundable balance."
                )

            before_state = {
                "payment_id": str(payment.id),
                "payment_status": payment.status.value,
                "captured_amount_paise": payment.captured_amount_paise,
                "refunded_amount_paise": payment.refunded_amount_paise,
            }
            refund = Refund(
                payment_id=payment.id,
                trip_id=payment.trip_id,
                passenger_id=payment.passenger_id,
                initiated_by_user_id=current_user.id,
                settled_by_user_id=current_user.id,
                settlement_reference=payload.settlement_reference,
                method=PaymentMethod.CASH,
                provider=PaymentProvider.CASH,
                status=RefundStatus.PENDING,
                amount_paise=req_amount,
                currency=payment.currency,
                reason=payload.reason,
                idempotency_key=idem_key,
            )
            await self.refund_repo.create_refund(refund)
            apply_authoritative_refund_outcome(
                payment=payment,
                refund=refund,
                target_status="succeeded",
                gateway_refund_id=None,
                gateway_payment_id=None,
                amount_paise=req_amount,
                currency=payment.currency,
                pg_now=pg_now,
            )
            from app.modules.payments.earnings import EarningsService

            await EarningsService(self.session).record_refund_reversal_in_tx(
                payment=payment, refund=refund
            )
            from app.modules.notifications.events import emit_refund_event_in_tx

            await emit_refund_event_in_tx(
                self.session,
                passenger_id=refund.passenger_id,
                refund_id=refund.id,
                payment_id=refund.payment_id,
                amount_paise=refund.amount_paise,
                currency=refund.currency,
                event_type="refund.succeeded",
            )
            from app.modules.payments.audit import record_financial_audit_log_in_tx

            await record_financial_audit_log_in_tx(
                self.session,
                admin_user_id=current_user.id,
                action="settle_cash_refund",
                entity_type="refund",
                entity_id=refund.id,
                idempotency_key=f"cash_refund:{current_user.id}:{idem_key}",
                reason=payload.reason,
                before_state=before_state,
                after_state={
                    "refund_id": str(refund.id),
                    "amount_paise": refund.amount_paise,
                    "status": refund.status.value,
                    "payment_status": payment.status.value,
                    "refunded_amount_paise": payment.refunded_amount_paise,
                },
            )
            await self.session.flush()
            await self.session.refresh(refund)
            return RefundRead.model_validate(refund), True

    async def get_refund(
        self,
        *,
        current_user: User,
        refund_id: uuid.UUID,
    ) -> RefundRead:
        """Retrieve a `Refund` by ID (owning passenger or ADMIN only)."""
        refund = await self.refund_repo.get_by_id(refund_id)
        if refund is None:
            raise PaymentNotFoundError(f"Refund '{refund_id}' not found.")
        if (
            current_user.role != UserRole.ADMIN
            and refund.passenger_id != current_user.id
        ):
            raise UnauthorizedPaymentAccessError(
                "Not authorized to view this refund."
            )
        return RefundRead.model_validate(refund)

    async def list_payment_refunds(
        self,
        *,
        current_user: User,
        payment_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[RefundRead]:
        """List refunds for `payment_id` (owning passenger or ADMIN only)."""
        payment = await self.payment_repo.get_by_id(payment_id)
        if payment is None:
            raise PaymentNotFoundError(f"Payment '{payment_id}' not found.")
        if (
            current_user.role != UserRole.ADMIN
            and payment.passenger_id != current_user.id
        ):
            raise UnauthorizedPaymentAccessError(
                "Not authorized to view refunds for this payment."
            )
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.refund_repo.list_for_payment_with_total(
            payment_id, limit=bounded_limit, offset=bounded_offset
        )
        return PaginatedResponse[RefundRead](
            items=[RefundRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def list_passenger_refunds(
        self,
        *,
        current_user: User,
        status: RefundStatus | None = None,
        payment_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[RefundRead]:
        """List refunds associated with the authenticated passenger's payments."""
        if current_user.role != UserRole.PASSENGER:
            raise UnauthorizedPaymentAccessError(
                "Only passengers can access passenger refund history."
            )
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.refund_repo.list_refunds_paginated(
            passenger_id=current_user.id,
            status=status,
            payment_id=payment_id,
            created_from=created_from,
            created_to=created_to,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        return PaginatedResponse[RefundRead](
            items=[RefundRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def admin_list_refunds(
        self,
        *,
        current_user: User,
        status: RefundStatus | None = None,
        method: PaymentMethod | None = None,
        provider: PaymentProvider | None = None,
        payment_id: uuid.UUID | None = None,
        trip_id: uuid.UUID | None = None,
        passenger_id: uuid.UUID | None = None,
        manual_review_required: bool | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[RefundRead]:
        """Global Admin listing of `Refund` records with filters and pagination."""
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError(
                "Only ADMIN users can list global refunds."
            )
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.refund_repo.list_refunds_paginated(
            passenger_id=passenger_id,
            status=status,
            method=method,
            provider=provider,
            payment_id=payment_id,
            trip_id=trip_id,
            manual_review_required=manual_review_required,
            created_from=created_from,
            created_to=created_to,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        return PaginatedResponse[RefundRead](
            items=[RefundRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )
