"""
RideFlow — Razorpay Webhook Ingestion & Lease-Fenced Processor (Milestone 10, Phase 3D)

Implements:
- Raw-body HMAC-SHA256 verification via `PaymentGateway.verify_webhook_signature`
- Tx 1: Durable `WebhookEvent` persistence (`RECEIVED`) + `payload_sha256` conflict check
- Tx 2: Atomic processing lease claim (`PROCESSING`, `processing_lease_token`, `processing_lease_expires_at`)
- Tx 3: Canonical `Trip -> Payment -> WebhookEvent` locking + PostgreSQL `CURRENT_TIMESTAMP`
        lease expiry fencing + F3 payment state transitions
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
import hashlib
import json
import logging
from typing import Any, Literal
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.payments.gateway import (
    PaymentGateway,
    get_payment_gateway,
    sanitize_gateway_payload,
)
from app.modules.payments.models import (
    DriverPayout,
    Payment,
    PaymentStatus,
    PayoutStatus,
    Refund,
    RefundStatus,
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.modules.payments.payouts import apply_authoritative_payout_outcome_in_tx
from app.modules.payments.refunds import apply_authoritative_refund_outcome
from app.modules.payments.repository import (
    EarningsRepository,
    PaymentRepository,
    PayoutRepository,
    RefundRepository,
)
from app.modules.payments.schemas import WebhookAckResponse
from app.modules.payments.service import (
    PaymentError,
    apply_authoritative_payment_outcome,
)
from app.modules.trips.repository import TripRepository

logger = logging.getLogger(__name__)

SUPPORTED_WEBHOOK_EVENTS: frozenset[str] = frozenset(
    {
        "payment.authorized",
        "payment.captured",
        "order.paid",
        "payment.failed",
        "refund.created",
        "refund.processed",
        "refund.failed",
        "payout.processed",
        "payout.failed",
        "payout.reversed",
    }
)


class WebhookSignatureError(PaymentError):
    """Raised when webhook HMAC-SHA256 signature verification fails."""


class WebhookMalformedPayloadError(PaymentError):
    """Raised when the raw webhook body is not valid JSON or lacks event metadata."""


class WebhookPayloadConflictError(PaymentError):
    """Raised when an existing event_id arrives with a different payload SHA-256."""


class WebhookLeaseError(PaymentError):
    """Raised when a processing lease is expired or superseded before commit."""


@dataclass(frozen=True)
class _ParsedWebhookAction:
    kind: Literal["apply", "ignore", "permanent_fail"]
    entity_type: Literal["payment", "refund", "payout"] = "payment"
    target_outcome: Literal["authorized", "captured", "failed"] | None = None
    target_refund_outcome: Literal["processing", "succeeded", "failed"] | None = None
    target_payout_outcome: Literal["processing", "paid", "failed", "reversed"] | None = None
    gateway_payment_id: str | None = None
    gateway_order_id: str | None = None
    gateway_refund_id: str | None = None
    gateway_payout_id: str | None = None
    rideflow_refund_ref: str | None = None
    rideflow_payout_ref: str | None = None
    amount_paise: int | None = None
    currency: str | None = None
    receipt: str | None = None
    reason: str | None = None


def _derive_event_id(
    *,
    header_event_id: str | None,
    event_type: str,
    payload: dict[str, Any],
    payload_sha256: str,
) -> str:
    if header_event_id and header_event_id.strip():
        return header_event_id.strip()[:128]
    payload_obj = payload.get("payload", {})
    entity_id = ""
    if isinstance(payload_obj, dict):
        pay_ent = (payload_obj.get("payment") or {}).get("entity")
        ord_ent = (payload_obj.get("order") or {}).get("entity")
        ref_ent = (payload_obj.get("refund") or {}).get("entity")
        pout_ent = (payload_obj.get("payout") or {}).get("entity")
        if isinstance(pout_ent, dict) and pout_ent.get("id") and event_type.startswith("payout."):
            entity_id = str(pout_ent["id"])
        elif isinstance(ref_ent, dict) and ref_ent.get("id") and event_type.startswith("refund."):
            entity_id = str(ref_ent["id"])
        elif isinstance(pay_ent, dict) and pay_ent.get("id"):
            entity_id = str(pay_ent["id"])
        elif isinstance(ord_ent, dict) and ord_ent.get("id"):
            entity_id = str(ord_ent["id"])
    created_at = str(payload.get("created_at") or "")
    if entity_id:
        digest = hashlib.sha256(
            f"{event_type}|{entity_id}|{created_at}".encode("utf-8")
        ).hexdigest()
        return f"auto_{digest[:56]}"
    return f"sha_{payload_sha256[:56]}"


def _parse_razorpay_event(
    event_type: str, payload: dict[str, Any]
) -> _ParsedWebhookAction:
    if event_type not in SUPPORTED_WEBHOOK_EVENTS:
        return _ParsedWebhookAction(
            kind="ignore",
            reason=f"Unsupported webhook event type '{event_type}'.",
        )

    payload_obj = payload.get("payload")
    if not isinstance(payload_obj, dict):
        return _ParsedWebhookAction(
            kind="permanent_fail",
            reason="Webhook payload missing 'payload' object.",
        )

    if event_type.startswith("payout."):
        payout_wrap = payload_obj.get("payout")
        payout_entity = (
            payout_wrap.get("entity") if isinstance(payout_wrap, dict) else None
        )
        if not isinstance(payout_entity, dict):
            return _ParsedWebhookAction(
                kind="permanent_fail",
                entity_type="payout",
                reason=f"Webhook event '{event_type}' missing payout.entity.",
            )
        pout_id = payout_entity.get("id")
        amount = payout_entity.get("amount")
        currency = payout_entity.get("currency")
        ref_id = payout_entity.get("reference_id")
        if (
            not isinstance(pout_id, str)
            or not pout_id.strip()
            or isinstance(amount, bool)
            or not isinstance(amount, int)
            or not isinstance(currency, str)
            or not currency.strip()
        ):
            return _ParsedWebhookAction(
                kind="permanent_fail",
                entity_type="payout",
                reason=f"Webhook event '{event_type}' has invalid payout.entity fields.",
            )
        payout_outcome_map: dict[str, Literal["processing", "paid", "failed", "reversed"]] = {
            "payout.processed": "paid",
            "payout.failed": "failed",
            "payout.reversed": "reversed",
        }
        return _ParsedWebhookAction(
            kind="apply",
            entity_type="payout",
            target_payout_outcome=payout_outcome_map[event_type],
            gateway_payout_id=pout_id.strip(),
            rideflow_payout_ref=(
                ref_id.strip() if isinstance(ref_id, str) and ref_id.strip() else None
            ),
            amount_paise=amount,
            currency=currency.strip().upper(),
        )

    if event_type.startswith("refund."):
        refund_wrap = payload_obj.get("refund")
        refund_entity = (
            refund_wrap.get("entity") if isinstance(refund_wrap, dict) else None
        )
        if not isinstance(refund_entity, dict):
            return _ParsedWebhookAction(
                kind="permanent_fail",
                entity_type="refund",
                reason=f"Webhook event '{event_type}' missing refund.entity.",
            )
        ref_id = refund_entity.get("id")
        pay_id = refund_entity.get("payment_id")
        amount = refund_entity.get("amount")
        currency = refund_entity.get("currency")
        if (
            not isinstance(ref_id, str)
            or not ref_id.strip()
            or not isinstance(pay_id, str)
            or not pay_id.strip()
            or isinstance(amount, bool)
            or not isinstance(amount, int)
            or not isinstance(currency, str)
            or not currency.strip()
        ):
            return _ParsedWebhookAction(
                kind="permanent_fail",
                entity_type="refund",
                reason=f"Webhook event '{event_type}' has invalid refund.entity fields.",
            )
        notes_raw = refund_entity.get("notes")
        rf_ref: str | None = None
        if isinstance(notes_raw, dict) and isinstance(
            notes_raw.get("rideflow_refund_id"), str
        ):
            val = notes_raw["rideflow_refund_id"].strip()
            if val:
                rf_ref = val
        refund_outcome_map: dict[str, Literal["processing", "succeeded", "failed"]] = {
            "refund.created": "processing",
            "refund.processed": "succeeded",
            "refund.failed": "failed",
        }
        return _ParsedWebhookAction(
            kind="apply",
            entity_type="refund",
            target_refund_outcome=refund_outcome_map[event_type],
            gateway_refund_id=ref_id.strip(),
            gateway_payment_id=pay_id.strip(),
            rideflow_refund_ref=rf_ref,
            amount_paise=amount,
            currency=currency.strip().upper(),
        )

    payment_wrap = payload_obj.get("payment")
    order_wrap = payload_obj.get("order")
    payment_entity = (
        payment_wrap.get("entity") if isinstance(payment_wrap, dict) else None
    )
    order_entity = order_wrap.get("entity") if isinstance(order_wrap, dict) else None

    if not isinstance(payment_entity, dict):
        return _ParsedWebhookAction(
            kind="permanent_fail",
            reason=f"Webhook event '{event_type}' missing payment.entity.",
        )

    pay_id = payment_entity.get("id")
    amount = payment_entity.get("amount")
    currency = payment_entity.get("currency")
    order_id = payment_entity.get("order_id")
    receipt = payment_entity.get("receipt")

    if isinstance(order_entity, dict):
        if not order_id and order_entity.get("id"):
            order_id = order_entity.get("id")
        if not receipt and order_entity.get("receipt"):
            receipt = order_entity.get("receipt")

    if (
        not isinstance(pay_id, str)
        or not pay_id.strip()
        or isinstance(amount, bool)
        or not isinstance(amount, int)
        or not isinstance(currency, str)
        or not currency.strip()
    ):
        return _ParsedWebhookAction(
            kind="permanent_fail",
            reason=f"Webhook event '{event_type}' has invalid payment.entity fields.",
        )

    outcome_map: dict[str, Literal["authorized", "captured", "failed"]] = {
        "payment.authorized": "authorized",
        "payment.captured": "captured",
        "order.paid": "captured",
        "payment.failed": "failed",
    }
    return _ParsedWebhookAction(
        kind="apply",
        target_outcome=outcome_map[event_type],
        gateway_payment_id=pay_id.strip(),
        gateway_order_id=(
            order_id.strip()
            if isinstance(order_id, str) and order_id.strip()
            else None
        ),
        amount_paise=amount,
        currency=currency.strip().upper(),
        receipt=(
            receipt.strip() if isinstance(receipt, str) and receipt.strip() else None
        ),
    )


class WebhookService:
    """Handles durable Razorpay webhook ingestion and lease-fenced event processing."""

    def __init__(
        self,
        session: AsyncSession,
        gateway: PaymentGateway | None = None,
    ) -> None:
        self.session = session
        self._gateway = gateway
        self.payment_repo = PaymentRepository(session)
        self.refund_repo = RefundRepository(session)
        self.payout_repo = PayoutRepository(session)
        self.earnings_repo = EarningsRepository(session)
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

    async def handle_razorpay_webhook(
        self,
        *,
        raw_body: bytes,
        signature: str,
        header_event_id: str | None = None,
    ) -> WebhookAckResponse:
        """
        Verify signature, durably persist `WebhookEvent` (Tx 1), claim lease (Tx 2),
        and apply fenced payment state transitions (Tx 3).
        """
        gw = self.gateway
        if not gw.verify_webhook_signature(raw_body=raw_body, signature=signature):
            raise WebhookSignatureError("Invalid webhook signature.")

        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebhookMalformedPayloadError("Webhook body must be valid JSON.") from exc

        if not isinstance(parsed, dict) or not isinstance(parsed.get("event"), str) or not parsed["event"].strip():
            raise WebhookMalformedPayloadError("Webhook JSON must include a non-empty 'event' string.")

        event_type = parsed["event"].strip()[:128]
        payload_sha256 = hashlib.sha256(raw_body).hexdigest()
        event_id = _derive_event_id(
            header_event_id=header_event_id,
            event_type=event_type,
            payload=parsed,
            payload_sha256=payload_sha256,
        )
        sanitized = sanitize_gateway_payload(parsed)

        # ------------------------------------------------------------------
        # Tx 1: Durable WebhookEvent Ingestion (commit before processing)
        # ------------------------------------------------------------------
        webhook_event_id: uuid.UUID | None = None
        immediate_ack: WebhookAckResponse | None = None

        async with self._transaction():
            new_event = WebhookEvent(
                provider=gw.provider,
                event_id=event_id,
                event_type=event_type,
                payload_sha256=payload_sha256,
                signature_verified=True,
                processing_status=WebhookProcessingStatus.RECEIVED,
                processing_attempts=0,
                is_retryable=True,
                payload_sanitized=sanitized,
            )
            try:
                async with self.session.begin_nested():
                    await self.payment_repo.create_webhook_event(new_event)
                webhook_event_id = new_event.id
            except IntegrityError:
                existing = await self.payment_repo.get_webhook_event_by_provider_event_id(
                    gw.provider, event_id
                )
                assert existing is not None
                if existing.payload_sha256 != payload_sha256:
                    raise WebhookPayloadConflictError(
                        "Webhook event_id already exists with a conflicting payload hash."
                    )
                if existing.processing_status in {
                    WebhookProcessingStatus.PROCESSED,
                    WebhookProcessingStatus.IGNORED,
                } or (
                    existing.processing_status == WebhookProcessingStatus.FAILED
                    and not existing.is_retryable
                ):
                    immediate_ack = WebhookAckResponse(
                        status="ok",
                        event_id=event_id,
                        processing_status=existing.processing_status.value,
                    )
                else:
                    webhook_event_id = existing.id

        if immediate_ack is not None:
            return immediate_ack

        assert webhook_event_id is not None
        return await self.process_webhook_event_by_id(
            webhook_event_id=webhook_event_id,
            parsed_payload=parsed,
        )

    async def process_webhook_event_by_id(
        self,
        *,
        webhook_event_id: uuid.UUID,
        parsed_payload: dict[str, Any] | None = None,
    ) -> WebhookAckResponse:
        """
        Claim a `WebhookEvent` (Tx 2) and apply its result under canonical locking
        and PostgreSQL `CURRENT_TIMESTAMP` lease expiry fencing (Tx 3).
        """
        # ------------------------------------------------------------------
        # Tx 2: Atomic Processing Claim
        # ------------------------------------------------------------------
        lease_token = uuid.uuid4()
        claim_ack: WebhookAckResponse | None = None
        event_type: str = ""
        event_id: str = ""
        event_payload: dict[str, Any] = {}

        async with self._transaction():
            ev = await self.payment_repo.get_webhook_event_by_id_for_update(
                webhook_event_id
            )
            assert ev is not None
            pg_now = await self.payment_repo.get_db_now()
            event_id = ev.event_id
            event_type = ev.event_type
            event_payload = parsed_payload if parsed_payload is not None else (ev.payload_sanitized or {})

            if ev.processing_status in {
                WebhookProcessingStatus.PROCESSED,
                WebhookProcessingStatus.IGNORED,
            } or (
                ev.processing_status == WebhookProcessingStatus.FAILED
                and not ev.is_retryable
            ):
                claim_ack = WebhookAckResponse(
                    status="ok",
                    event_id=ev.event_id,
                    processing_status=ev.processing_status.value,
                )
            elif (
                ev.processing_status == WebhookProcessingStatus.PROCESSING
                and ev.processing_lease_expires_at is not None
                and ev.processing_lease_expires_at > pg_now
            ):
                claim_ack = WebhookAckResponse(
                    status="ok",
                    event_id=ev.event_id,
                    processing_status=WebhookProcessingStatus.PROCESSING.value,
                )
            elif ev.processing_attempts >= settings.PAYMENT_WEBHOOK_MAX_ATTEMPTS:
                ev.processing_status = WebhookProcessingStatus.FAILED
                ev.is_retryable = False
                ev.processing_lease_token = None
                ev.processing_lease_expires_at = None
                ev.error_description = (
                    "Maximum webhook processing attempts exhausted; manual review required."
                )
                claim_ack = WebhookAckResponse(
                    status="ok",
                    event_id=ev.event_id,
                    processing_status=WebhookProcessingStatus.FAILED.value,
                )
            else:
                ev.processing_status = WebhookProcessingStatus.PROCESSING
                ev.processing_lease_token = lease_token
                ev.processing_lease_expires_at = pg_now + timedelta(
                    seconds=settings.PAYMENT_WEBHOOK_LEASE_TTL_SECONDS
                )
                ev.processing_attempts += 1

        if claim_ack is not None:
            return claim_ack

        return await self.process_claimed_webhook_event(
            webhook_event_id=webhook_event_id,
            lease_token=lease_token,
            event_id=event_id,
            event_type=event_type,
            event_payload=event_payload,
        )

    async def process_claimed_webhook_event(
        self,
        *,
        webhook_event_id: uuid.UUID,
        lease_token: uuid.UUID,
        event_id: str | None = None,
        event_type: str | None = None,
        event_payload: dict[str, Any] | None = None,
    ) -> WebhookAckResponse:
        """
        Execute payload parsing and fenced Tx 3 (`Trip -> Payment -> WebhookEvent`)
        for an already-claimed `WebhookEvent`.
        """
        if event_type is None or event_payload is None or event_id is None:
            async with self._transaction():
                ev = await self.payment_repo.get_webhook_event_by_id_for_update(
                    webhook_event_id
                )
                assert ev is not None
                event_id = ev.event_id
                event_type = ev.event_type
                event_payload = ev.payload_sanitized or {}

        # ------------------------------------------------------------------
        # Processing Phase (no DB locks held)
        # ------------------------------------------------------------------
        action = _parse_razorpay_event(event_type, event_payload)

        # ------------------------------------------------------------------
        # Tx 3: Canonical Locking (Trip -> Payment [-> Refund] -> WebhookEvent) & Fence
        # ------------------------------------------------------------------
        final_status: WebhookProcessingStatus = WebhookProcessingStatus.IGNORED

        async with self._transaction():
            target_payment_ref: Payment | None = None
            target_refund_ref: Refund | None = None
            target_payout_ref: DriverPayout | None = None
            if action.kind == "apply" and action.entity_type == "payout":
                if action.gateway_payout_id:
                    target_payout_ref = await self.payout_repo.get_by_gateway_payout_id(
                        action.gateway_payout_id
                    )
                if (
                    target_payout_ref is None
                    and action.rideflow_payout_ref
                    and action.rideflow_payout_ref.startswith("rf_payout_")
                ):
                    try:
                        parsed_poid = uuid.UUID(
                            action.rideflow_payout_ref[len("rf_payout_") :]
                        )
                        target_payout_ref = await self.payout_repo.get_payout_by_id(
                            parsed_poid
                        )
                    except ValueError:
                        target_payout_ref = None
            elif action.kind == "apply" and action.entity_type == "refund":
                if action.gateway_refund_id:
                    target_refund_ref = await self.refund_repo.get_by_gateway_refund_id(
                        action.gateway_refund_id
                    )
                if (
                    target_refund_ref is None
                    and action.rideflow_refund_ref
                    and action.rideflow_refund_ref.startswith("rf_ref_")
                ):
                    try:
                        parsed_rid = uuid.UUID(action.rideflow_refund_ref[len("rf_ref_") :])
                        target_refund_ref = await self.refund_repo.get_by_id(parsed_rid)
                    except ValueError:
                        target_refund_ref = None
            elif action.kind == "apply":
                if action.gateway_payment_id:
                    target_payment_ref = await self.payment_repo.get_by_gateway_payment_id(
                        action.gateway_payment_id
                    )
                if target_payment_ref is None and action.gateway_order_id:
                    target_payment_ref = await self.payment_repo.get_by_gateway_order_id(
                        action.gateway_order_id
                    )
                if (
                    target_payment_ref is None
                    and action.receipt
                    and action.receipt.startswith("rf_pay_")
                ):
                    try:
                        parsed_pid = uuid.UUID(action.receipt[len("rf_pay_") :])
                        target_payment_ref = await self.payment_repo.get_by_id(parsed_pid)
                    except ValueError:
                        target_payment_ref = None

            locked_payment: Payment | None = None
            locked_refund: Refund | None = None
            locked_payout: DriverPayout | None = None
            if target_payout_ref is not None:
                await self.driver_repo.get_by_id_for_update(
                    target_payout_ref.driver_profile_id
                )
                locked_payout = await self.payout_repo.get_payout_by_id_for_update(
                    target_payout_ref.id
                )
            elif target_refund_ref is not None:
                t_meta = await self.trip_repo.get_by_id(target_refund_ref.trip_id)
                if t_meta is not None and t_meta.driver_profile_id is not None:
                    await self.driver_repo.get_by_id_for_update(t_meta.driver_profile_id)
                await self.trip_repo.get_by_id_for_update(target_refund_ref.trip_id)
                locked_payment = await self.payment_repo.get_by_id_for_update(
                    target_refund_ref.payment_id
                )
                locked_refund = await self.refund_repo.get_by_id_for_update(
                    target_refund_ref.id
                )
            elif target_payment_ref is not None:
                t_meta = await self.trip_repo.get_by_id(target_payment_ref.trip_id)
                if t_meta is not None and t_meta.driver_profile_id is not None:
                    await self.driver_repo.get_by_id_for_update(t_meta.driver_profile_id)
                await self.trip_repo.get_by_id_for_update(target_payment_ref.trip_id)
                locked_payment = await self.payment_repo.get_by_id_for_update(
                    target_payment_ref.id
                )

            locked_ev = await self.payment_repo.get_webhook_event_by_id_for_update(
                webhook_event_id
            )
            assert locked_ev is not None
            pg_now = await self.payment_repo.get_db_now()

            # Mandatory PostgreSQL time & token fence
            if (
                locked_ev.processing_lease_token != lease_token
                or locked_ev.processing_lease_expires_at is None
                or locked_ev.processing_lease_expires_at <= pg_now
            ):
                raise WebhookLeaseError(
                    "Webhook processing lease expired or was superseded before commit."
                )

            if action.kind == "ignore":
                locked_ev.processing_status = WebhookProcessingStatus.IGNORED
                locked_ev.error_description = (action.reason or "")[:500] or None
                locked_ev.processed_at = pg_now
            elif action.kind == "permanent_fail":
                locked_ev.processing_status = WebhookProcessingStatus.FAILED
                locked_ev.is_retryable = False
                locked_ev.error_description = (action.reason or "")[:500] or None
                locked_ev.processed_at = pg_now
            elif action.entity_type == "payout":
                if locked_payout is None:
                    locked_ev.processing_status = WebhookProcessingStatus.IGNORED
                    locked_ev.error_description = "No matching RideFlow payout found."
                    locked_ev.processed_at = pg_now
                else:
                    assert action.target_payout_outcome is not None
                    p_balance = await self.earnings_repo.get_or_create_balance_for_update(
                        locked_payout.driver_profile_id,
                        currency=locked_payout.currency,
                    )
                    p_outcome, p_detail = await apply_authoritative_payout_outcome_in_tx(
                        session=self.session,
                        earnings_repo=self.earnings_repo,
                        balance=p_balance,
                        payout=locked_payout,
                        target_status=action.target_payout_outcome,
                        gateway_payout_id=action.gateway_payout_id,
                        amount_paise=action.amount_paise,
                        currency=action.currency,
                        failure_reason=(
                            f"Webhook {event_type}"
                            if action.target_payout_outcome in {"failed", "reversed"}
                            else None
                        ),
                        pg_now=pg_now,
                        invalidate_submission_lease=True,
                        invalidate_reconcile_lease=True,
                    )
                    if p_outcome == "conflicting":
                        locked_ev.processing_status = WebhookProcessingStatus.FAILED
                        locked_ev.is_retryable = False
                        locked_ev.error_description = (p_detail or "Payout conflict")[:500]
                        from app.modules.notifications.events import emit_admin_alert_in_tx

                        await emit_admin_alert_in_tx(
                            self.session,
                            event_type="alert.payout_manual_review",
                            idempotency_key=f"alert.payout_mr:{locked_payout.id}",
                            context={"payout_id": str(locked_payout.id)},
                            source_entity_type="driver_payout",
                            source_entity_id=str(locked_payout.id),
                        )
                    elif p_outcome in {"already_terminal", "ignored_out_of_order"}:
                        locked_ev.processing_status = WebhookProcessingStatus.IGNORED
                        locked_ev.error_description = p_detail[:500] if p_detail else None
                    else:
                        if locked_payout.status in {
                            PayoutStatus.PAID,
                            PayoutStatus.FAILED,
                            PayoutStatus.REVERSED,
                        }:
                            from app.modules.notifications.events import (
                                emit_admin_alert_in_tx,
                                emit_payout_event_in_tx,
                            )

                            drv_wh = await self.driver_repo.get_by_id(
                                locked_payout.driver_profile_id
                            )
                            if drv_wh is not None:
                                await emit_payout_event_in_tx(
                                    self.session,
                                    driver_user_id=drv_wh.user_id,
                                    payout_id=locked_payout.id,
                                    amount_paise=locked_payout.amount_paise,
                                    currency=locked_payout.currency,
                                    event_type=(
                                        "payout.paid"
                                        if locked_payout.status == PayoutStatus.PAID
                                        else "payout.failed"
                                    ),
                                )
                            if locked_payout.status in {
                                PayoutStatus.FAILED,
                                PayoutStatus.REVERSED,
                            }:
                                await emit_admin_alert_in_tx(
                                    self.session,
                                    event_type="alert.payout_failed",
                                    idempotency_key=f"alert.payout_failed:{locked_payout.id}",
                                    context={"payout_id": str(locked_payout.id)},
                                    source_entity_type="driver_payout",
                                    source_entity_id=str(locked_payout.id),
                                )
                        locked_ev.processing_status = WebhookProcessingStatus.PROCESSED
                        locked_ev.error_description = None
                    locked_ev.processed_at = pg_now
            elif action.entity_type == "refund":
                if locked_refund is None or locked_payment is None:
                    locked_ev.processing_status = WebhookProcessingStatus.IGNORED
                    locked_ev.error_description = "No matching RideFlow refund found."
                    locked_ev.processed_at = pg_now
                else:
                    assert action.target_refund_outcome is not None
                    locked_ev.payment_id = locked_payment.id
                    locked_ev.refund_id = locked_refund.id
                    r_outcome, r_detail = apply_authoritative_refund_outcome(
                        payment=locked_payment,
                        refund=locked_refund,
                        target_status=action.target_refund_outcome,
                        gateway_refund_id=action.gateway_refund_id,
                        gateway_payment_id=action.gateway_payment_id,
                        amount_paise=action.amount_paise,
                        currency=action.currency,
                        pg_now=pg_now,
                        invalidate_creation_lease=True,
                        invalidate_reconcile_lease=True,
                    )
                    if r_outcome == "conflicting":
                        locked_ev.processing_status = WebhookProcessingStatus.FAILED
                        locked_ev.is_retryable = False
                        locked_ev.error_description = (r_detail or "Refund conflict")[:500]
                    elif r_outcome in {"already_terminal", "ignored_out_of_order"}:
                        locked_ev.processing_status = WebhookProcessingStatus.IGNORED
                        locked_ev.error_description = r_detail[:500] if r_detail else None
                    else:
                        await self.session.flush()
                        if locked_refund.status == RefundStatus.SUCCEEDED:
                            from app.modules.payments.earnings import EarningsService

                            await EarningsService(self.session).record_refund_reversal_in_tx(
                                payment=locked_payment, refund=locked_refund
                            )
                        if locked_refund.status in {
                            RefundStatus.SUCCEEDED,
                            RefundStatus.FAILED,
                        }:
                            from app.modules.notifications.events import (
                                emit_refund_event_in_tx,
                            )

                            await emit_refund_event_in_tx(
                                self.session,
                                passenger_id=locked_refund.passenger_id,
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
                        locked_ev.processing_status = WebhookProcessingStatus.PROCESSED
                        locked_ev.error_description = None
                    locked_ev.processed_at = pg_now
            elif locked_payment is None:
                locked_ev.processing_status = WebhookProcessingStatus.IGNORED
                locked_ev.error_description = "No matching RideFlow payment found."
                locked_ev.processed_at = pg_now
            else:
                assert (
                    action.target_outcome is not None
                    and action.gateway_payment_id is not None
                    and action.amount_paise is not None
                    and action.currency is not None
                )
                locked_ev.payment_id = locked_payment.id
                outcome = apply_authoritative_payment_outcome(
                    payment=locked_payment,
                    target_outcome=action.target_outcome,
                    gateway_payment_id=action.gateway_payment_id,
                    gateway_order_id=action.gateway_order_id,
                    amount_paise=action.amount_paise,
                    currency=action.currency,
                    now=pg_now,
                )
                if outcome.kind == "conflict":
                    locked_ev.processing_status = WebhookProcessingStatus.FAILED
                    locked_ev.is_retryable = False
                    locked_ev.error_description = (outcome.detail or outcome.code or "Conflict")[:500]
                elif outcome.kind in {"idempotent_noop", "ignored"}:
                    locked_ev.processing_status = WebhookProcessingStatus.IGNORED
                    locked_ev.error_description = outcome.code
                else:
                    await self.session.flush()
                    if locked_payment.status == PaymentStatus.CAPTURED:
                        locked_trip = await self.trip_repo.get_by_id(
                            locked_payment.trip_id
                        )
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
                                payment=locked_payment,
                            )
                        else:
                            from app.modules.payments.earnings import EarningsService

                            await EarningsService(self.session).record_trip_earning_in_tx(
                                trip_id=locked_payment.trip_id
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
                            failure_suffix=f"wh:{locked_ev.id}",
                        )
                    locked_ev.processing_status = WebhookProcessingStatus.PROCESSED
                    locked_ev.error_description = None
                locked_ev.processed_at = pg_now

            locked_ev.processing_lease_token = None
            locked_ev.processing_lease_expires_at = None
            final_status = locked_ev.processing_status

        return WebhookAckResponse(
            status="ok",
            event_id=event_id,
            processing_status=final_status.value,
        )
