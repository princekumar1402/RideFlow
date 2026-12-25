"""
RideFlow — Payments Domain Service (Milestone 10, Phase 2)

Orchestrates:
- Online payment initiation & receipt-based recovery (`POST /api/v1/trips/{trip_id}/payments`)
- Cash payment settlement (`POST /api/v1/trips/{trip_id}/payments/cash`)
- Authorized payment status retrieval (`GET /api/v1/trips/{trip_id}/payment`)
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Literal
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.fares.repository import FareRepository
from app.modules.payments.gateway import (
    GatewayError,
    GatewayOrderResult,
    GatewayRejectedError,
    GatewayUncertainOutcomeError,
    PaymentGateway,
    get_payment_gateway,
)
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    Payment,
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
)
from app.modules.payments.repository import (
    CancellationChargeRepository,
    PaymentRepository,
)
from app.modules.payments.schemas import (
    CancellationChargePayResponse,
    CancellationChargeRead,
    PaymentInitiateResponse,
    PaymentRead,
    PaymentVerifyRequest,
)
from app.modules.trips.models import Trip, TripStatus
from app.modules.trips.repository import TripRepository
from app.modules.users.models import User, UserRole
from app.schemas.pagination import PaginatedResponse

logger = logging.getLogger(__name__)


def build_payment_receipt(payment_id: uuid.UUID) -> str:
    """
    Build a deterministic, unique <=40-char gateway receipt derived from `Payment.id`.
    Reused across every retry/recovery attempt of the same logical Payment.
    """
    return f"rf_pay_{payment_id.hex}"


async def settle_cancellation_charge_on_payment_capture_in_tx(
    session: AsyncSession,
    *,
    trip: Trip,
    payment: Payment,
) -> CancellationCharge | None:
    """
    Mark a `PENDING` `CancellationCharge` as `SETTLED` atomically inside the
    caller's transaction once `payment` is `CAPTURED` on a `CANCELLED` Trip.

    Caller MUST already hold locks in canonical order:
    `DriverProfile -> Trip -> Payment`.
    Never credits driver earnings or emits `CANCELLATION_SHARE_CREDIT`.
    """
    if (
        trip.status != TripStatus.CANCELLED
        or payment.status != PaymentStatus.CAPTURED
        or payment.trip_id != trip.id
    ):
        return None

    charge = await CancellationChargeRepository(session).get_by_trip_id_for_update(
        trip.id
    )
    if charge is None:
        return None
    if charge.settlement_status != CancellationSettlementStatus.PENDING:
        return charge
    if (
        payment.captured_amount_paise != charge.fee_paise
        or payment.currency.upper() != charge.currency.upper()
    ):
        logger.warning(
            "Cancellation charge settlement skipped due to amount/currency mismatch trip_id=%s payment_id=%s",
            trip.id,
            payment.id,
        )
        return charge

    charge.payment_id = payment.id
    charge.settlement_status = CancellationSettlementStatus.SETTLED
    await session.flush()
    return charge


@dataclass(frozen=True)
class TransitionOutcome:
    """Result of applying an authoritative gateway outcome to a locked Payment."""

    kind: Literal["mutated", "idempotent_noop", "ignored", "conflict"]
    code: str | None = None
    detail: str | None = None


def apply_authoritative_payment_outcome(
    *,
    payment: Payment,
    target_outcome: Literal["authorized", "captured", "failed"],
    gateway_payment_id: str,
    gateway_order_id: str | None,
    amount_paise: int,
    currency: str,
    now: datetime,
) -> TransitionOutcome:
    """
    Enforce F3 state transition and race-protection rules on a locked `Payment`.
    Shared by `/verify` (Phase 3C) and webhook processing (Phase 3D).
    """
    if (
        gateway_order_id is not None
        and payment.gateway_order_id is not None
        and gateway_order_id != payment.gateway_order_id
    ):
        return TransitionOutcome(
            kind="conflict",
            code="ORDER_ID_MISMATCH",
            detail="Gateway order_id does not match stored Payment.gateway_order_id.",
        )
    if amount_paise != payment.amount_paise:
        return TransitionOutcome(
            kind="conflict",
            code="AMOUNT_MISMATCH",
            detail="Gateway payment amount does not match Payment.amount_paise.",
        )
    if currency.upper() != payment.currency.upper():
        return TransitionOutcome(
            kind="conflict",
            code="CURRENCY_MISMATCH",
            detail="Gateway payment currency does not match Payment.currency.",
        )
    if (
        payment.gateway_payment_id is not None
        and payment.gateway_payment_id != gateway_payment_id
    ):
        return TransitionOutcome(
            kind="conflict",
            code="CONFLICTING_PAYMENT_ID",
            detail="Gateway payment_id conflicts with existing Payment.gateway_payment_id.",
        )

    if target_outcome == "captured":
        if payment.status == PaymentStatus.CAPTURED:
            return TransitionOutcome(kind="idempotent_noop")
        if payment.status in {
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }:
            return TransitionOutcome(kind="ignored", code="ALREADY_REFUNDED")
        if payment.status in {PaymentStatus.FAILED, PaymentStatus.CANCELLED}:
            return TransitionOutcome(
                kind="conflict",
                code="TERMINAL_STATE_CONFLICT",
                detail="Cannot reopen terminal failed or cancelled payment.",
            )
        payment.transition_to(PaymentStatus.CAPTURED)
        payment.gateway_payment_id = gateway_payment_id
        if payment.gateway_order_id is None and gateway_order_id is not None:
            payment.gateway_order_id = gateway_order_id
        payment.captured_amount_paise = payment.amount_paise
        payment.paid_at = now
        payment.reconcile_lease_token = None
        payment.reconcile_lease_expires_at = None
        payment.next_reconcile_at = None
        return TransitionOutcome(kind="mutated")

    if target_outcome == "authorized":
        if payment.status in {
            PaymentStatus.CAPTURED,
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }:
            return TransitionOutcome(kind="ignored", code="ALREADY_CAPTURED")
        if payment.status in {PaymentStatus.FAILED, PaymentStatus.CANCELLED}:
            return TransitionOutcome(kind="ignored", code="TERMINAL_STATE")
        if payment.status == PaymentStatus.AUTHORIZED:
            return TransitionOutcome(kind="idempotent_noop")
        payment.transition_to(PaymentStatus.AUTHORIZED)
        payment.gateway_payment_id = gateway_payment_id
        if payment.gateway_order_id is None and gateway_order_id is not None:
            payment.gateway_order_id = gateway_order_id
        payment.reconcile_lease_token = None
        payment.reconcile_lease_expires_at = None
        payment.next_reconcile_at = None
        return TransitionOutcome(kind="mutated")

    # target_outcome == "failed"
    if payment.status in {
        PaymentStatus.CAPTURED,
        PaymentStatus.PARTIALLY_REFUNDED,
        PaymentStatus.REFUNDED,
    }:
        return TransitionOutcome(kind="ignored", code="ALREADY_CAPTURED")
    if payment.status in {PaymentStatus.FAILED, PaymentStatus.CANCELLED}:
        return TransitionOutcome(kind="idempotent_noop")
    payment.transition_to(PaymentStatus.FAILED)
    payment.failed_at = now
    payment.reconcile_lease_token = None
    payment.reconcile_lease_expires_at = None
    payment.next_reconcile_at = None
    return TransitionOutcome(kind="mutated")


class PaymentError(Exception):
    """Base exception for payment domain errors."""


class PaymentNotFoundError(PaymentError):
    """Raised when a Trip or Payment cannot be found."""


class UnauthorizedPaymentAccessError(PaymentError):
    """Raised when the caller is not authorized to access or mutate a Payment."""


class PaymentValidationError(PaymentError):
    """Raised on invalid payment request inputs (e.g. blank Idempotency-Key)."""


class PaymentStateConflictError(PaymentError):
    """Raised when Trip/TripFare/Payment state does not allow the operation."""


class PaymentGatewayRejectedError(PaymentError):
    """Raised when the gateway deterministically rejects order creation."""


class PaymentGatewayUncertainError(PaymentError):
    """Raised when the gateway times out or returns an uncertain outcome."""


class PaymentService:
    """Orchestrates online payment initiation, cash settlement, and status queries."""

    def __init__(
        self,
        session: AsyncSession,
        gateway: PaymentGateway | None = None,
    ) -> None:
        self.session = session
        self._gateway = gateway
        self.payment_repo = PaymentRepository(session)
        self.charge_repo = CancellationChargeRepository(session)
        self.trip_repo = TripRepository(session)
        self.fare_repo = FareRepository(session)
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
    def _normalize_idempotency_key(raw_key: str) -> str:
        cleaned = raw_key.strip()
        if not cleaned or len(cleaned) > 128:
            raise PaymentValidationError(
                "Idempotency-Key header must be 1 to 128 non-whitespace characters."
            )
        return cleaned

    @staticmethod
    def _validate_gateway_order(
        order: GatewayOrderResult,
        *,
        expected_amount_paise: int,
        expected_currency: str,
        expected_receipt: str,
    ) -> None:
        if not order.order_id or not order.order_id.strip():
            raise GatewayUncertainOutcomeError(
                "Gateway order missing order_id.",
                error_code="INVALID_GATEWAY_ORDER",
                sanitized_response=order.sanitized_response,
            )
        if order.amount_paise != expected_amount_paise:
            raise GatewayUncertainOutcomeError(
                "Gateway order amount mismatch.",
                error_code="GATEWAY_AMOUNT_MISMATCH",
                sanitized_response=order.sanitized_response,
            )
        if order.currency.upper() != expected_currency.upper():
            raise GatewayUncertainOutcomeError(
                "Gateway order currency mismatch.",
                error_code="GATEWAY_CURRENCY_MISMATCH",
                sanitized_response=order.sanitized_response,
            )
        if order.receipt is not None and order.receipt != expected_receipt:
            raise GatewayUncertainOutcomeError(
                "Gateway order receipt mismatch.",
                error_code="GATEWAY_RECEIPT_MISMATCH",
                sanitized_response=order.sanitized_response,
            )

    async def _authorize_trip_viewer(
        self, *, current_user: User, trip: Trip
    ) -> None:
        if current_user.role == UserRole.ADMIN:
            return
        if current_user.id == trip.passenger_id:
            return
        if current_user.role == UserRole.DRIVER:
            driver_profile = await self.driver_repo.get_by_user_id(current_user.id)
            if driver_profile is not None and driver_profile.id == trip.driver_profile_id:
                return
        raise UnauthorizedPaymentAccessError(
            "You are not authorized to access payment details for this trip."
        )

    async def initiate_online_payment(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        idempotency_key: str,
    ) -> tuple[PaymentInitiateResponse, bool]:
        """
        Initiate or safely recover an online gateway payment for a `COMPLETED` Trip.

        Uses a two-phase DB transaction pattern with a DB-backed `INITIATED` lease
        so no database lock or transaction is held across external HTTP calls.
        """
        idem_key = self._normalize_idempotency_key(idempotency_key)
        gw = self.gateway
        now = datetime.now(timezone.utc)
        lease_ttl = timedelta(
            seconds=(
                settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                + 5.0
            )
        )

        # ------------------------------------------------------------------
        # Phase 1: Short DB transaction — validate, claim lease, and release
        # ------------------------------------------------------------------
        immediate_response: PaymentInitiateResponse | None = None
        payment_id: uuid.UUID | None = None
        amount_paise: int = 0
        currency: str = ""
        should_lookup_first: bool = False
        is_new_payment: bool = False

        async with self._transaction():
            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

            if (
                current_user.role != UserRole.PASSENGER
                or trip.passenger_id != current_user.id
            ):
                raise UnauthorizedPaymentAccessError(
                    "Only the owning passenger can initiate online payment for this trip."
                )

            if trip.status != TripStatus.COMPLETED:
                raise PaymentStateConflictError(
                    "Online payment can only be initiated after the trip is completed."
                )

            trip_fare = await self.fare_repo.get_trip_fare_by_trip_id(trip.id)
            if trip_fare is None:
                raise PaymentStateConflictError(
                    "Final trip fare has not been finalized yet."
                )

            existing_idem = await self.payment_repo.get_by_passenger_idempotency(
                current_user.id, idem_key
            )
            if existing_idem is not None:
                if existing_idem.trip_id != trip.id:
                    raise PaymentStateConflictError(
                        "Idempotency-Key has already been used for a different trip."
                    )
                if existing_idem.method != PaymentMethod.ONLINE_GATEWAY:
                    raise PaymentStateConflictError(
                        "Idempotency-Key belongs to a non-online payment."
                    )

                locked_payment = await self.payment_repo.get_by_id_for_update(
                    existing_idem.id
                )
                assert locked_payment is not None

                if (
                    locked_payment.status != PaymentStatus.PENDING
                    or locked_payment.gateway_order_id is not None
                ):
                    immediate_response = PaymentInitiateResponse(
                        payment=PaymentRead.model_validate(locked_payment),
                        checkout_order_id=locked_payment.gateway_order_id,
                        checkout_key_id=gw.public_key_id,
                    )
                else:
                    attempts = await self.payment_repo.list_attempts_for_payment(
                        locked_payment.id
                    )
                    if attempts and attempts[-1].status == PaymentAttemptStatus.INITIATED:
                        if attempts[-1].created_at >= now - lease_ttl:
                            raise PaymentStateConflictError(
                                "Payment gateway request is currently in progress; please retry shortly."
                            )
                    next_num = (attempts[-1].attempt_number + 1) if attempts else 1
                    await self.payment_repo.create_attempt(
                        PaymentAttempt(
                            payment_id=locked_payment.id,
                            attempt_number=next_num,
                            status=PaymentAttemptStatus.INITIATED,
                        )
                    )
                    payment_id = locked_payment.id
                    amount_paise = locked_payment.amount_paise
                    currency = locked_payment.currency
                    should_lookup_first = len(attempts) > 0
                    is_new_payment = False
            else:
                active_payment = await self.payment_repo.get_active_or_captured_for_trip(
                    trip.id, for_update=True
                )
                if active_payment is not None:
                    raise PaymentStateConflictError(
                        "An active or captured payment already exists for this trip."
                    )

                payment = Payment(
                    id=uuid.uuid4(),
                    trip_id=trip.id,
                    passenger_id=trip.passenger_id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=gw.provider,
                    status=PaymentStatus.PENDING,
                    currency=trip_fare.currency,
                    amount_paise=trip_fare.total_amount_paise,
                    captured_amount_paise=0,
                    refunded_amount_paise=0,
                    idempotency_key=idem_key,
                )
                try:
                    async with self.session.begin_nested():
                        await self.payment_repo.create_payment(payment)
                except IntegrityError as exc:
                    raise PaymentStateConflictError(
                        "Concurrent or duplicate payment initiation detected."
                    ) from exc

                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=payment.id,
                        attempt_number=1,
                        status=PaymentAttemptStatus.INITIATED,
                    )
                )
                payment_id = payment.id
                amount_paise = payment.amount_paise
                currency = payment.currency
                should_lookup_first = False
                is_new_payment = True

        if immediate_response is not None:
            return immediate_response, False

        assert payment_id is not None
        return await self._complete_online_order_phase(
            gw=gw,
            trip_id=trip_id,
            payment_id=payment_id,
            amount_paise=amount_paise,
            currency=currency,
            should_lookup_first=should_lookup_first,
            is_new_payment=is_new_payment,
        )

    async def initiate_cancellation_charge_payment(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        idempotency_key: str,
    ) -> tuple[CancellationChargePayResponse, bool]:
        """
        Initiate or safely recover an online gateway payment for a `PENDING`
        `CancellationCharge` on a `CANCELLED` Trip.

        Preserves canonical lock order:
        `DriverProfile -> Trip -> Payment -> CancellationCharge`
        and marks the charge `SETTLED` only after confirmed payment capture.
        """
        idem_key = self._normalize_idempotency_key(idempotency_key)
        gw = self.gateway
        now = datetime.now(timezone.utc)
        lease_ttl = timedelta(
            seconds=(
                settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                + 5.0
            )
        )

        immediate_response: PaymentInitiateResponse | None = None
        immediate_charge: CancellationCharge | None = None
        payment_id: uuid.UUID | None = None
        amount_paise: int = 0
        currency: str = ""
        should_lookup_first: bool = False
        is_new_payment: bool = False

        trip_meta = await self.trip_repo.get_by_id(trip_id)
        if trip_meta is None:
            raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

        async with self._transaction():
            if trip_meta.driver_profile_id is not None:
                await self.driver_repo.get_by_id_for_update(
                    trip_meta.driver_profile_id
                )
            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

            if (
                current_user.role != UserRole.PASSENGER
                or trip.passenger_id != current_user.id
            ):
                raise UnauthorizedPaymentAccessError(
                    "Only the owning passenger can pay this trip's cancellation charge."
                )

            if trip.status != TripStatus.CANCELLED:
                raise PaymentStateConflictError(
                    "Cancellation charge payment is only valid for cancelled trips."
                )

            existing_idem = await self.payment_repo.get_by_passenger_idempotency(
                current_user.id, idem_key
            )
            active_payment = await self.payment_repo.get_active_or_captured_for_trip(
                trip.id, for_update=True
            )
            charge = await self.charge_repo.get_by_trip_id_for_update(trip.id)
            if charge is None:
                raise PaymentNotFoundError(
                    f"No cancellation charge found for trip '{trip_id}'."
                )

            if existing_idem is not None:
                if existing_idem.trip_id != trip.id:
                    raise PaymentStateConflictError(
                        "Idempotency-Key has already been used for a different trip."
                    )
                if existing_idem.method != PaymentMethod.ONLINE_GATEWAY:
                    raise PaymentStateConflictError(
                        "Idempotency-Key belongs to a non-online payment."
                    )
                locked_payment = await self.payment_repo.get_by_id_for_update(
                    existing_idem.id
                )
                assert locked_payment is not None

                if (
                    charge.settlement_status != CancellationSettlementStatus.PENDING
                    and not (
                        charge.settlement_status == CancellationSettlementStatus.SETTLED
                        and charge.payment_id == locked_payment.id
                    )
                ):
                    raise PaymentStateConflictError(
                        f"Cancellation charge is already '{charge.settlement_status.value}'."
                    )

                if (
                    locked_payment.status != PaymentStatus.PENDING
                    or locked_payment.gateway_order_id is not None
                ):
                    immediate_response = PaymentInitiateResponse(
                        payment=PaymentRead.model_validate(locked_payment),
                        checkout_order_id=locked_payment.gateway_order_id,
                        checkout_key_id=gw.public_key_id,
                    )
                    immediate_charge = charge
                else:
                    attempts = await self.payment_repo.list_attempts_for_payment(
                        locked_payment.id
                    )
                    if attempts and attempts[-1].status == PaymentAttemptStatus.INITIATED:
                        if attempts[-1].created_at >= now - lease_ttl:
                            raise PaymentStateConflictError(
                                "Payment gateway request is currently in progress; please retry shortly."
                            )
                    next_num = (attempts[-1].attempt_number + 1) if attempts else 1
                    await self.payment_repo.create_attempt(
                        PaymentAttempt(
                            payment_id=locked_payment.id,
                            attempt_number=next_num,
                            status=PaymentAttemptStatus.INITIATED,
                        )
                    )
                    payment_id = locked_payment.id
                    amount_paise = locked_payment.amount_paise
                    currency = locked_payment.currency
                    should_lookup_first = len(attempts) > 0
                    is_new_payment = False
            else:
                if charge.settlement_status != CancellationSettlementStatus.PENDING:
                    raise PaymentStateConflictError(
                        f"Cancellation charge is already '{charge.settlement_status.value}' and cannot be paid."
                    )
                if charge.fee_paise <= 0:
                    raise PaymentStateConflictError(
                        "Cancellation charge has zero fee and does not require payment."
                    )
                if active_payment is not None:
                    raise PaymentStateConflictError(
                        "An active or captured payment already exists for this cancellation charge."
                    )

                payment = Payment(
                    id=uuid.uuid4(),
                    trip_id=trip.id,
                    passenger_id=trip.passenger_id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=gw.provider,
                    status=PaymentStatus.PENDING,
                    currency=charge.currency,
                    amount_paise=charge.fee_paise,
                    captured_amount_paise=0,
                    refunded_amount_paise=0,
                    idempotency_key=idem_key,
                )
                try:
                    async with self.session.begin_nested():
                        await self.payment_repo.create_payment(payment)
                except IntegrityError as exc:
                    raise PaymentStateConflictError(
                        "Concurrent or duplicate cancellation payment initiation detected."
                    ) from exc

                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=payment.id,
                        attempt_number=1,
                        status=PaymentAttemptStatus.INITIATED,
                    )
                )
                payment_id = payment.id
                amount_paise = payment.amount_paise
                currency = payment.currency
                should_lookup_first = False
                is_new_payment = True

        if immediate_response is not None:
            assert immediate_charge is not None
            return (
                CancellationChargePayResponse(
                    cancellation_charge=CancellationChargeRead.model_validate(
                        immediate_charge
                    ),
                    payment=immediate_response.payment,
                    checkout_order_id=immediate_response.checkout_order_id,
                    checkout_key_id=immediate_response.checkout_key_id,
                ),
                False,
            )

        assert payment_id is not None
        init_res, created = await self._complete_online_order_phase(
            gw=gw,
            trip_id=trip_id,
            payment_id=payment_id,
            amount_paise=amount_paise,
            currency=currency,
            should_lookup_first=should_lookup_first,
            is_new_payment=is_new_payment,
        )
        refreshed_charge = await self.charge_repo.get_by_trip_id(trip_id)
        assert refreshed_charge is not None
        return (
            CancellationChargePayResponse(
                cancellation_charge=CancellationChargeRead.model_validate(
                    refreshed_charge
                ),
                payment=init_res.payment,
                checkout_order_id=init_res.checkout_order_id,
                checkout_key_id=init_res.checkout_key_id,
            ),
            created,
        )

    async def _complete_online_order_phase(
        self,
        *,
        gw: PaymentGateway,
        trip_id: uuid.UUID,
        payment_id: uuid.UUID,
        amount_paise: int,
        currency: str,
        should_lookup_first: bool,
        is_new_payment: bool,
    ) -> tuple[PaymentInitiateResponse, bool]:
        assert payment_id is not None
        receipt = build_payment_receipt(payment_id)

        # ------------------------------------------------------------------
        # Phase 2: External Gateway Call (no DB lock or transaction held)
        # ------------------------------------------------------------------
        order_res: GatewayOrderResult | None = None
        gateway_exc: GatewayError | None = None

        try:
            if should_lookup_first:
                matches = await gw.find_orders_by_receipt(receipt=receipt)
                if len(matches) == 1:
                    self._validate_gateway_order(
                        matches[0],
                        expected_amount_paise=amount_paise,
                        expected_currency=currency,
                        expected_receipt=receipt,
                    )
                    order_res = matches[0]
                elif len(matches) > 1:
                    gateway_exc = GatewayUncertainOutcomeError(
                        "Multiple gateway orders found for this payment receipt.",
                        error_code="MULTIPLE_GATEWAY_ORDERS",
                        sanitized_response={
                            "receipt": receipt,
                            "order_ids": [m.order_id for m in matches[:10]],
                        },
                    )
                else:
                    order_res = await gw.create_order(
                        amount_paise=amount_paise,
                        currency=currency,
                        receipt=receipt,
                        notes={"trip_id": str(trip_id), "payment_id": str(payment_id)},
                    )
                    self._validate_gateway_order(
                        order_res,
                        expected_amount_paise=amount_paise,
                        expected_currency=currency,
                        expected_receipt=receipt,
                    )
            else:
                order_res = await gw.create_order(
                    amount_paise=amount_paise,
                    currency=currency,
                    receipt=receipt,
                    notes={"trip_id": str(trip_id), "payment_id": str(payment_id)},
                )
                self._validate_gateway_order(
                    order_res,
                    expected_amount_paise=amount_paise,
                    expected_currency=currency,
                    expected_receipt=receipt,
                )
        except GatewayError as exc:
            gateway_exc = exc

        # ------------------------------------------------------------------
        # Phase 3: Short DB transaction — persist outcome cleanly
        # ------------------------------------------------------------------
        final_response: PaymentInitiateResponse | None = None
        outcome_time = datetime.now(timezone.utc)

        async with self._transaction():
            locked_payment = await self.payment_repo.get_by_id_for_update(payment_id)
            assert locked_payment is not None
            attempts = await self.payment_repo.list_attempts_for_payment(payment_id)
            next_num = (attempts[-1].attempt_number + 1) if attempts else 1

            if order_res is not None:
                if locked_payment.gateway_order_id is None:
                    locked_payment.gateway_order_id = order_res.order_id
                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=locked_payment.id,
                        attempt_number=next_num,
                        gateway_order_id=order_res.order_id,
                        status=PaymentAttemptStatus.SUCCEEDED,
                        raw_response_sanitized=order_res.sanitized_response,
                    )
                )
                await self.session.flush()
                await self.session.refresh(locked_payment)
                final_response = PaymentInitiateResponse(
                    payment=PaymentRead.model_validate(locked_payment),
                    checkout_order_id=locked_payment.gateway_order_id,
                    checkout_key_id=gw.public_key_id,
                )
            elif isinstance(gateway_exc, GatewayRejectedError):
                if locked_payment.status == PaymentStatus.PENDING:
                    locked_payment.transition_to(PaymentStatus.FAILED)
                    locked_payment.failed_at = outcome_time
                    from app.modules.notifications.events import emit_payment_outcome_in_tx

                    await emit_payment_outcome_in_tx(
                        self.session,
                        passenger_id=locked_payment.passenger_id,
                        payment_id=locked_payment.id,
                        trip_id=locked_payment.trip_id,
                        amount_paise=locked_payment.amount_paise,
                        currency=locked_payment.currency,
                        succeeded=False,
                        failure_suffix=f"init:{next_num}",
                    )
                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=locked_payment.id,
                        attempt_number=next_num,
                        status=PaymentAttemptStatus.FAILED,
                        error_code=gateway_exc.error_code,
                        error_description=gateway_exc.error_description,
                        raw_response_sanitized=gateway_exc.sanitized_response,
                    )
                )
            else:
                assert gateway_exc is not None
                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=locked_payment.id,
                        attempt_number=next_num,
                        status=PaymentAttemptStatus.UNCERTAIN,
                        error_code=gateway_exc.error_code,
                        error_description=gateway_exc.error_description,
                        raw_response_sanitized=gateway_exc.sanitized_response,
                    )
                )

        if final_response is not None:
            return final_response, is_new_payment
        if isinstance(gateway_exc, GatewayRejectedError):
            raise PaymentGatewayRejectedError(
                f"Payment gateway rejected order creation: {gateway_exc.error_description}"
            ) from gateway_exc
        assert gateway_exc is not None
        raise PaymentGatewayUncertainError(
            f"Payment gateway outcome uncertain ({gateway_exc.error_code}); retry safely with the same Idempotency-Key."
        ) from gateway_exc

    async def verify_online_payment(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        payload: PaymentVerifyRequest,
    ) -> PaymentRead:
        """
        Verify a client-reported Razorpay checkout completion using:
        1. Short DB tx (Trip -> Payment FOR UPDATE): validate ownership, order_id, signature, lease
        2. External gateway fetch_payment (zero DB locks held)
        3. Short DB tx (Trip -> Payment FOR UPDATE): revalidate state & apply F3 rules
        """
        gw = self.gateway
        now = datetime.now(timezone.utc)
        lease_ttl = timedelta(
            seconds=(
                settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                + 5.0
            )
        )

        # ------------------------------------------------------------------
        # Phase 1: Short DB transaction — lock Trip -> Payment, validate, lease
        # ------------------------------------------------------------------
        immediate_read: PaymentRead | None = None
        payment_id: uuid.UUID | None = None

        async with self._transaction():
            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

            if (
                current_user.role != UserRole.PASSENGER
                or trip.passenger_id != current_user.id
            ):
                raise UnauthorizedPaymentAccessError(
                    "Only the owning passenger can verify payment for this trip."
                )

            latest_payment = await self.payment_repo.get_latest_for_trip(trip.id)
            if latest_payment is None:
                raise PaymentNotFoundError(f"No payment found for trip '{trip_id}'.")

            locked_payment = await self.payment_repo.get_by_id_for_update(
                latest_payment.id
            )
            assert locked_payment is not None

            if locked_payment.method != PaymentMethod.ONLINE_GATEWAY:
                raise PaymentStateConflictError(
                    "Only online gateway payments can be verified."
                )
            if locked_payment.status in {PaymentStatus.FAILED, PaymentStatus.CANCELLED}:
                raise PaymentStateConflictError(
                    "Cannot verify a failed or cancelled payment."
                )
            if (
                locked_payment.gateway_order_id is None
                or locked_payment.gateway_order_id != payload.razorpay_order_id
            ):
                raise PaymentStateConflictError(
                    "Provided order ID does not match the trip's payment order."
                )
            if locked_payment.status == PaymentStatus.CAPTURED:
                if locked_payment.gateway_payment_id == payload.razorpay_payment_id:
                    immediate_read = PaymentRead.model_validate(locked_payment)
                else:
                    raise PaymentStateConflictError(
                        "Payment is already captured with a different gateway payment ID."
                    )
            else:
                if (
                    locked_payment.gateway_payment_id is not None
                    and locked_payment.gateway_payment_id != payload.razorpay_payment_id
                ):
                    raise PaymentStateConflictError(
                        "Provided payment ID conflicts with existing payment record."
                    )

                if not gw.verify_checkout_signature(
                    order_id=payload.razorpay_order_id,
                    payment_id=payload.razorpay_payment_id,
                    signature=payload.razorpay_signature,
                ):
                    raise PaymentValidationError("Invalid checkout payment signature.")

                attempts = await self.payment_repo.list_attempts_for_payment(
                    locked_payment.id
                )
                if attempts and attempts[-1].status == PaymentAttemptStatus.INITIATED:
                    if attempts[-1].created_at >= now - lease_ttl:
                        raise PaymentStateConflictError(
                            "Payment verification or gateway request is currently in progress; please retry shortly."
                        )

                next_num = (attempts[-1].attempt_number + 1) if attempts else 1
                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=locked_payment.id,
                        attempt_number=next_num,
                        gateway_order_id=payload.razorpay_order_id,
                        gateway_payment_id=payload.razorpay_payment_id,
                        status=PaymentAttemptStatus.INITIATED,
                    )
                )
                payment_id = locked_payment.id

        if immediate_read is not None:
            return immediate_read

        assert payment_id is not None

        # ------------------------------------------------------------------
        # Phase 2: External Gateway Fetch (no DB locks held)
        # ------------------------------------------------------------------
        gw_payment = None
        gateway_exc: GatewayError | None = None
        try:
            gw_payment = await gw.fetch_payment(payment_id=payload.razorpay_payment_id)
        except GatewayError as exc:
            gateway_exc = exc

        # ------------------------------------------------------------------
        # Phase 3: Short DB transaction — re-lock Trip -> Payment & apply outcome
        # ------------------------------------------------------------------
        outcome_time = datetime.now(timezone.utc)
        conflict_detail: str | None = None
        result_read: PaymentRead | None = None
        trip_meta = await self.trip_repo.get_by_id(trip_id)

        async with self._transaction():
            await self.driver_repo.get_by_id_for_update(
                trip_meta.driver_profile_id
            ) if (trip_meta is not None and trip_meta.driver_profile_id is not None) else None
            locked_trip = await self.trip_repo.get_by_id_for_update(trip_id)
            locked_payment = await self.payment_repo.get_by_id_for_update(payment_id)
            assert locked_payment is not None
            attempts = await self.payment_repo.list_attempts_for_payment(payment_id)
            next_num = (attempts[-1].attempt_number + 1) if attempts else 1

            if gw_payment is not None:
                if gw_payment.captured or gw_payment.status == "captured":
                    target_outcome: Literal["authorized", "captured", "failed"] = "captured"
                elif gw_payment.status == "authorized":
                    target_outcome = "authorized"
                elif gw_payment.status == "failed":
                    target_outcome = "failed"
                else:
                    # Non-terminal/created status on gateway: do not capture
                    await self.payment_repo.create_attempt(
                        PaymentAttempt(
                            payment_id=locked_payment.id,
                            attempt_number=next_num,
                            gateway_order_id=gw_payment.order_id,
                            gateway_payment_id=gw_payment.payment_id,
                            status=PaymentAttemptStatus.UNCERTAIN,
                            error_code="GATEWAY_PAYMENT_NOT_CAPTURED",
                            error_description=f"Gateway payment status is '{gw_payment.status}'.",
                            raw_response_sanitized=gw_payment.sanitized_response,
                        )
                    )
                    gateway_exc = GatewayUncertainOutcomeError(
                        f"Gateway payment is not captured yet (status={gw_payment.status}).",
                        error_code="GATEWAY_PAYMENT_NOT_CAPTURED",
                    )
                    target_outcome = None  # type: ignore[assignment]

                if gateway_exc is None:
                    outcome = apply_authoritative_payment_outcome(
                        payment=locked_payment,
                        target_outcome=target_outcome,
                        gateway_payment_id=gw_payment.payment_id,
                        gateway_order_id=gw_payment.order_id,
                        amount_paise=gw_payment.amount_paise,
                        currency=gw_payment.currency,
                        now=outcome_time,
                    )
                    if outcome.kind == "conflict":
                        await self.payment_repo.create_attempt(
                            PaymentAttempt(
                                payment_id=locked_payment.id,
                                attempt_number=next_num,
                                gateway_order_id=gw_payment.order_id,
                                gateway_payment_id=gw_payment.payment_id,
                                status=PaymentAttemptStatus.FAILED,
                                error_code=outcome.code,
                                error_description=outcome.detail,
                                raw_response_sanitized=gw_payment.sanitized_response,
                            )
                        )
                        conflict_detail = outcome.detail or "Payment verification conflict."
                    else:
                        await self.session.flush()
                        if locked_payment.status == PaymentStatus.CAPTURED:
                            if (
                                locked_trip is not None
                                and locked_trip.status == TripStatus.CANCELLED
                            ):
                                await settle_cancellation_charge_on_payment_capture_in_tx(
                                    self.session,
                                    trip=locked_trip,
                                    payment=locked_payment,
                                )
                            else:
                                from app.modules.payments.earnings import EarningsService

                                await EarningsService(self.session).record_trip_earning_in_tx(
                                    trip_id=trip_id
                                )
                        if locked_payment.status in {
                            PaymentStatus.CAPTURED,
                            PaymentStatus.FAILED,
                        }:
                            from app.modules.notifications.events import (
                                emit_payment_outcome_in_tx,
                            )

                            await emit_payment_outcome_in_tx(
                                self.session,
                                passenger_id=locked_payment.passenger_id,
                                payment_id=locked_payment.id,
                                trip_id=locked_payment.trip_id,
                                amount_paise=locked_payment.amount_paise,
                                currency=locked_payment.currency,
                                succeeded=(
                                    locked_payment.status == PaymentStatus.CAPTURED
                                ),
                                failure_suffix=f"verify:{next_num}",
                            )
                        attempt_status = (
                            PaymentAttemptStatus.FAILED
                            if target_outcome == "failed"
                            else PaymentAttemptStatus.SUCCEEDED
                        )
                        await self.payment_repo.create_attempt(
                            PaymentAttempt(
                                payment_id=locked_payment.id,
                                attempt_number=next_num,
                                gateway_order_id=gw_payment.order_id,
                                gateway_payment_id=gw_payment.payment_id,
                                status=attempt_status,
                                raw_response_sanitized=gw_payment.sanitized_response,
                            )
                        )
                        await self.session.flush()
                        await self.session.refresh(locked_payment)
                        result_read = PaymentRead.model_validate(locked_payment)
            elif isinstance(gateway_exc, GatewayRejectedError):
                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=locked_payment.id,
                        attempt_number=next_num,
                        gateway_order_id=payload.razorpay_order_id,
                        gateway_payment_id=payload.razorpay_payment_id,
                        status=PaymentAttemptStatus.FAILED,
                        error_code=gateway_exc.error_code,
                        error_description=gateway_exc.error_description,
                        raw_response_sanitized=gateway_exc.sanitized_response,
                    )
                )
            else:
                assert gateway_exc is not None
                await self.payment_repo.create_attempt(
                    PaymentAttempt(
                        payment_id=locked_payment.id,
                        attempt_number=next_num,
                        gateway_order_id=payload.razorpay_order_id,
                        gateway_payment_id=payload.razorpay_payment_id,
                        status=PaymentAttemptStatus.UNCERTAIN,
                        error_code=gateway_exc.error_code,
                        error_description=gateway_exc.error_description,
                        raw_response_sanitized=gateway_exc.sanitized_response,
                    )
                )

        if conflict_detail is not None:
            raise PaymentStateConflictError(conflict_detail)
        if result_read is not None:
            return result_read
        if isinstance(gateway_exc, GatewayRejectedError):
            raise PaymentGatewayRejectedError(
                f"Payment gateway rejected verification: {gateway_exc.error_description}"
            ) from gateway_exc
        assert gateway_exc is not None
        raise PaymentGatewayUncertainError(
            f"Payment gateway verification uncertain ({gateway_exc.error_code}); retry safely."
        ) from gateway_exc

    async def settle_cash_payment(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        idempotency_key: str | None = None,
    ) -> tuple[PaymentRead, bool]:
        """
        Mark a `COMPLETED` Trip's fare as collected in `CASH`.
        Permitted only for the assigned `DRIVER` or an `ADMIN`.
        """
        now = datetime.now(timezone.utc)
        explicit_idem = (
            self._normalize_idempotency_key(idempotency_key)
            if idempotency_key is not None
            else None
        )
        trip_meta = await self.trip_repo.get_by_id(trip_id)

        async with self._transaction():
            if trip_meta is not None and trip_meta.driver_profile_id is not None:
                await self.driver_repo.get_by_id_for_update(
                    trip_meta.driver_profile_id
                )
            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

            if current_user.role == UserRole.ADMIN:
                pass
            elif current_user.role == UserRole.DRIVER:
                driver_profile = await self.driver_repo.get_by_user_id(current_user.id)
                if (
                    driver_profile is None
                    or driver_profile.id != trip.driver_profile_id
                ):
                    raise UnauthorizedPaymentAccessError(
                        "Only the assigned driver or an admin can settle cash payment."
                    )
            else:
                raise UnauthorizedPaymentAccessError(
                    "Passengers cannot mark cash payments as collected."
                )

            if trip.status != TripStatus.COMPLETED:
                raise PaymentStateConflictError(
                    "Cash payment can only be settled after the trip is completed."
                )

            trip_fare = await self.fare_repo.get_trip_fare_by_trip_id(trip.id)
            if trip_fare is None:
                raise PaymentStateConflictError(
                    "Final trip fare has not been finalized yet."
                )

            active_payment = await self.payment_repo.get_active_or_captured_for_trip(
                trip.id, for_update=True
            )
            if active_payment is not None:
                if (
                    active_payment.method == PaymentMethod.CASH
                    and active_payment.status == PaymentStatus.CAPTURED
                ):
                    return PaymentRead.model_validate(active_payment), False
                raise PaymentStateConflictError(
                    "Another active or captured payment already exists for this trip."
                )

            idem_key = explicit_idem or f"cash:{trip.id}"
            payment = Payment(
                trip_id=trip.id,
                passenger_id=trip.passenger_id,
                settled_by_user_id=current_user.id,
                method=PaymentMethod.CASH,
                provider=PaymentProvider.CASH,
                status=PaymentStatus.CAPTURED,
                currency=trip_fare.currency,
                amount_paise=trip_fare.total_amount_paise,
                captured_amount_paise=trip_fare.total_amount_paise,
                refunded_amount_paise=0,
                idempotency_key=idem_key,
                paid_at=now,
            )
            try:
                async with self.session.begin_nested():
                    await self.payment_repo.create_payment(payment)
            except IntegrityError as exc:
                raise PaymentStateConflictError(
                    "Concurrent or duplicate cash settlement detected."
                ) from exc

            from app.modules.payments.earnings import EarningsService

            await EarningsService(self.session).record_trip_earning_in_tx(
                trip_id=trip.id
            )
            from app.modules.notifications.events import emit_payment_outcome_in_tx

            await emit_payment_outcome_in_tx(
                self.session,
                passenger_id=payment.passenger_id,
                payment_id=payment.id,
                trip_id=payment.trip_id,
                amount_paise=payment.amount_paise,
                currency=payment.currency,
                succeeded=True,
            )
            await self.session.refresh(payment)
            logger.info(
                "Cash payment settled id=%s trip_id=%s settled_by=%s amount_paise=%s",
                payment.id,
                trip.id,
                current_user.id,
                payment.amount_paise,
            )
            return PaymentRead.model_validate(payment), True

    async def get_trip_payment(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> PaymentRead:
        """
        Retrieve the latest `Payment` for `trip_id`.
        Enforces strict IDOR protection before checking payment existence.
        """
        trip = await self.trip_repo.get_by_id(trip_id)
        if trip is None:
            raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

        await self._authorize_trip_viewer(current_user=current_user, trip=trip)

        payment = await self.payment_repo.get_latest_for_trip(trip.id)
        if payment is None:
            raise PaymentNotFoundError(f"No payment found for trip '{trip_id}'.")

        return PaymentRead.model_validate(payment)

    async def get_payment_by_id(
        self,
        *,
        current_user: User,
        payment_id: uuid.UUID,
    ) -> PaymentRead:
        """
        Direct `Payment` lookup by ID.
        - `ADMIN` can inspect any payment.
        - `PASSENGER` can inspect only payments they own; another user's payment
          returns 404 (`PaymentNotFoundError`) so existence is never leaked.
        - Other roles receive 403 (`UnauthorizedPaymentAccessError`).
        """
        if current_user.role == UserRole.ADMIN:
            payment = await self.payment_repo.get_by_id(payment_id)
        elif current_user.role == UserRole.PASSENGER:
            payment = await self.payment_repo.get_by_id_for_passenger(
                payment_id, current_user.id
            )
        else:
            raise UnauthorizedPaymentAccessError(
                "Only passengers or admins can inspect payments by ID."
            )

        if payment is None:
            raise PaymentNotFoundError(f"Payment '{payment_id}' not found.")

        return PaymentRead.model_validate(payment)

    async def list_passenger_payments(
        self,
        *,
        current_user: User,
        status: PaymentStatus | None = None,
        method: PaymentMethod | None = None,
        trip_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[PaymentRead]:
        """List payments belonging to the authenticated passenger."""
        if current_user.role != UserRole.PASSENGER:
            raise UnauthorizedPaymentAccessError(
                "Only passengers can access passenger payment history."
            )
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.payment_repo.list_payments_paginated(
            passenger_id=current_user.id,
            status=status,
            method=method,
            trip_id=trip_id,
            created_from=created_from,
            created_to=created_to,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        return PaginatedResponse[PaymentRead](
            items=[PaymentRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def admin_list_payments(
        self,
        *,
        current_user: User,
        status: PaymentStatus | None = None,
        method: PaymentMethod | None = None,
        provider: PaymentProvider | None = None,
        trip_id: uuid.UUID | None = None,
        passenger_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[PaymentRead]:
        """Global Admin listing of `Payment` records with filters and pagination."""
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError(
                "Only ADMIN users can list global payments."
            )
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.payment_repo.list_payments_paginated(
            passenger_id=passenger_id,
            status=status,
            method=method,
            provider=provider,
            trip_id=trip_id,
            created_from=created_from,
            created_to=created_to,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        return PaginatedResponse[PaymentRead](
            items=[PaymentRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )
