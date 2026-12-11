"""
RideFlow — Payment Gateway Abstraction & Adapters (Milestone 10, Phase 2)

Defines:
- PaymentGateway Protocol (provider-neutral)
- RazorpayGatewayAdapter (async httpx over HTTPS, bounded timeouts, HMAC-SHA256)
- FakePaymentGatewayAdapter (deterministic offline test/dev adapter)
- GatewayError / GatewayRejectedError / GatewayUncertainOutcomeError
"""

from dataclasses import dataclass
import hashlib
import hmac
import logging
from typing import Any, Literal, Protocol
import uuid

import httpx

from app.core.config import Settings, settings
from app.modules.payments.models import PaymentProvider

logger = logging.getLogger(__name__)

_SENSITIVE_KEYS = frozenset(
    {
        "secret",
        "key_secret",
        "razorpay_key_secret",
        "authorization",
        "password",
        "token",
        "card",
        "card_number",
        "cvv",
        "pin",
        "upi_pin",
    }
)


def sanitize_gateway_payload(payload: Any) -> dict[str, Any] | None:
    """
    Strip potentially sensitive keys from gateway responses before persistence
    or logging.
    """
    if payload is None:
        return None
    if not isinstance(payload, dict):
        return {"value_type": type(payload).__name__}

    cleaned: dict[str, Any] = {}
    for key, val in payload.items():
        key_str = str(key)
        if key_str.lower() in _SENSITIVE_KEYS:
            cleaned[key_str] = "***REDACTED***"
        elif isinstance(val, dict):
            cleaned[key_str] = sanitize_gateway_payload(val)
        elif isinstance(val, list):
            cleaned[key_str] = [
                sanitize_gateway_payload(item) if isinstance(item, dict) else item
                for item in val[:20]
            ]
        else:
            cleaned[key_str] = val
    return cleaned


class GatewayError(Exception):
    """Base exception for payment gateway operations."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "GATEWAY_ERROR",
        sanitized_response: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.error_description = message[:500]
        self.sanitized_response = sanitized_response


class GatewayRejectedError(GatewayError):
    """
    Deterministic gateway rejection (e.g. HTTP 4xx validation/business failure).
    Safe to mark the Payment as FAILED.
    """


class GatewayUncertainOutcomeError(GatewayError):
    """
    Timeout, network transport failure, 5xx, or malformed response where the
    gateway state is unknown. Payment must remain PENDING for safe retry/reconciliation.
    """


@dataclass(frozen=True)
class GatewayOrderResult:
    """Normalized response from creating or looking up a gateway order."""

    order_id: str
    amount_paise: int
    currency: str
    status: str
    sanitized_response: dict[str, Any]
    receipt: str | None = None


@dataclass(frozen=True)
class GatewayPaymentStatusResult:
    """Normalized response from querying a gateway order/payment status."""

    order_id: str | None
    payment_id: str | None
    status: str
    amount_paise: int | None
    sanitized_response: dict[str, Any]


@dataclass(frozen=True)
class GatewayPaymentResult:
    """Normalized response for a single gateway payment entity."""

    payment_id: str
    order_id: str | None
    amount_paise: int
    currency: str
    status: str
    captured: bool
    sanitized_response: dict[str, Any]


@dataclass(frozen=True)
class GatewayRefundResult:
    """Normalized response for a single gateway refund entity."""

    refund_id: str
    payment_id: str
    amount_paise: int
    currency: str
    status: str
    sanitized_response: dict[str, Any]
    rideflow_refund_ref: str | None = None


class PaymentGateway(Protocol):
    """Provider-neutral interface for online payment gateway operations."""

    provider: PaymentProvider
    public_key_id: str | None

    async def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: dict[str, str] | None = None,
    ) -> GatewayOrderResult:
        """Create a payment order on the external gateway."""
        ...

    async def fetch_order_status(
        self,
        *,
        order_id: str,
    ) -> GatewayPaymentStatusResult:
        """Fetch current order/payment status from the gateway."""
        ...

    async def find_orders_by_receipt(
        self,
        *,
        receipt: str,
    ) -> list[GatewayOrderResult]:
        """Look up existing gateway orders matching a stable `receipt`."""
        ...

    def verify_checkout_signature(
        self,
        *,
        order_id: str,
        payment_id: str,
        signature: str,
    ) -> bool:
        """Verify checkout callback HMAC-SHA256 signature in constant time."""
        ...

    async def fetch_payment(
        self,
        *,
        payment_id: str,
    ) -> GatewayPaymentResult:
        """Fetch and normalize a payment by gateway payment ID."""
        ...

    async def fetch_order_payments(
        self,
        *,
        order_id: str,
    ) -> list[GatewayPaymentResult]:
        """Fetch all payments associated with a gateway order ID."""
        ...

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str,
    ) -> bool:
        """Verify webhook HMAC-SHA256 signature over exact raw body bytes."""
        ...

    async def create_refund(
        self,
        *,
        payment_id: str,
        amount_paise: int,
        notes: dict[str, str] | None = None,
        speed: str = "normal",
    ) -> GatewayRefundResult:
        """Create a full or partial refund on the external gateway."""
        ...

    async def fetch_refund(
        self,
        *,
        payment_id: str,
        refund_id: str,
    ) -> GatewayRefundResult:
        """Fetch a single refund by gateway payment ID and refund ID."""
        ...

    async def fetch_payment_refunds(
        self,
        *,
        payment_id: str,
    ) -> list[GatewayRefundResult]:
        """Fetch all refunds associated with a gateway payment ID."""
        ...


class RazorpayGatewayAdapter:
    """
    Async Razorpay Orders & Signature Verification adapter using `httpx.AsyncClient`.
    Never logs `key_secret` or raw authorization headers.
    """

    provider = PaymentProvider.RAZORPAY

    def __init__(
        self,
        *,
        key_id: str,
        key_secret: str,
        webhook_secret: str = "",
        base_url: str = "https://api.razorpay.com/v1",
        connect_timeout_seconds: float = 5.0,
        read_timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not key_id.strip() or not key_secret.strip():
            raise ValueError("Razorpay key_id and key_secret must be non-empty.")
        normalized_base = base_url.strip().rstrip("/")
        if not normalized_base.lower().startswith("https://"):
            raise ValueError("Razorpay base_url must use HTTPS.")

        self.public_key_id = key_id.strip()
        self._key_secret = key_secret
        self._webhook_secret = webhook_secret
        self._base_url = normalized_base
        self._timeout = httpx.Timeout(
            connect=connect_timeout_seconds,
            read=read_timeout_seconds,
            write=read_timeout_seconds,
            pool=connect_timeout_seconds,
        )
        self._transport = transport

    def _build_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self._base_url,
            auth=(self.public_key_id, self._key_secret),
            timeout=self._timeout,
            transport=self._transport,
            headers={"Content-Type": "application/json"},
        )

    async def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: dict[str, str] | None = None,
    ) -> GatewayOrderResult:
        payload: dict[str, Any] = {
            "amount": amount_paise,
            "currency": currency,
            "receipt": receipt[:40],
        }
        if notes:
            payload["notes"] = notes

        try:
            async with self._build_client() as client:
                response = await client.post("/orders", json=payload)
        except httpx.TimeoutException as exc:
            logger.warning("Razorpay create_order timed out for receipt=%s", receipt)
            raise GatewayUncertainOutcomeError(
                "Gateway request timed out while creating order.",
                error_code="GATEWAY_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "Razorpay create_order transport error for receipt=%s: %s",
                receipt,
                type(exc).__name__,
            )
            raise GatewayUncertainOutcomeError(
                "Gateway transport error while creating order.",
                error_code="GATEWAY_TRANSPORT_ERROR",
            ) from exc

        try:
            raw_json = response.json()
        except ValueError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway returned a malformed JSON response.",
                error_code="MALFORMED_RESPONSE",
            ) from exc

        sanitized = sanitize_gateway_payload(raw_json)

        if response.status_code >= 500:
            raise GatewayUncertainOutcomeError(
                f"Gateway server error (HTTP {response.status_code}).",
                error_code=f"HTTP_{response.status_code}",
                sanitized_response=sanitized,
            )
        if response.status_code >= 400:
            err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
            code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
            desc = str(
                err_obj.get("description")
                or f"Gateway rejected order creation (HTTP {response.status_code})."
            )[:500]
            raise GatewayRejectedError(
                desc,
                error_code=code,
                sanitized_response=sanitized,
            )

        if not isinstance(raw_json, dict) or not raw_json.get("id"):
            raise GatewayUncertainOutcomeError(
                "Gateway response missing required order 'id'.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response=sanitized,
            )

        return GatewayOrderResult(
            order_id=str(raw_json["id"]),
            amount_paise=int(raw_json.get("amount", amount_paise)),
            currency=str(raw_json.get("currency", currency)),
            status=str(raw_json.get("status", "created")),
            receipt=str(raw_json["receipt"]) if raw_json.get("receipt") is not None else None,
            sanitized_response=sanitized or {},
        )

    async def find_orders_by_receipt(
        self,
        *,
        receipt: str,
    ) -> list[GatewayOrderResult]:
        try:
            async with self._build_client() as client:
                response = await client.get("/orders", params={"receipt": receipt[:40]})
        except httpx.TimeoutException as exc:
            logger.warning("Razorpay find_orders_by_receipt timed out for receipt=%s", receipt)
            raise GatewayUncertainOutcomeError(
                "Gateway request timed out while looking up order by receipt.",
                error_code="GATEWAY_LOOKUP_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "Razorpay find_orders_by_receipt transport error for receipt=%s: %s",
                receipt,
                type(exc).__name__,
            )
            raise GatewayUncertainOutcomeError(
                "Gateway transport error while looking up order by receipt.",
                error_code="GATEWAY_LOOKUP_TRANSPORT_ERROR",
            ) from exc

        try:
            raw_json = response.json()
        except ValueError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway returned a malformed JSON response during receipt lookup.",
                error_code="MALFORMED_LOOKUP_RESPONSE",
            ) from exc

        sanitized = sanitize_gateway_payload(raw_json)
        if response.status_code >= 500:
            raise GatewayUncertainOutcomeError(
                f"Gateway server error during receipt lookup (HTTP {response.status_code}).",
                error_code=f"HTTP_{response.status_code}",
                sanitized_response=sanitized,
            )
        if response.status_code >= 400:
            err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
            code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
            desc = str(
                err_obj.get("description")
                or f"Gateway rejected receipt lookup (HTTP {response.status_code})."
            )[:500]
            raise GatewayRejectedError(
                desc,
                error_code=code,
                sanitized_response=sanitized,
            )

        if not isinstance(raw_json, dict) or not isinstance(raw_json.get("items"), list):
            raise GatewayUncertainOutcomeError(
                "Gateway receipt lookup response missing 'items' list.",
                error_code="MALFORMED_LOOKUP_RESPONSE",
                sanitized_response=sanitized,
            )

        results: list[GatewayOrderResult] = []
        for item in raw_json["items"]:
            if not isinstance(item, dict) or not item.get("id"):
                raise GatewayUncertainOutcomeError(
                    "Gateway receipt lookup item missing required 'id'.",
                    error_code="MALFORMED_LOOKUP_RESPONSE",
                    sanitized_response=sanitized,
                )
            item_sanitized = sanitize_gateway_payload(item) or {}
            results.append(
                GatewayOrderResult(
                    order_id=str(item["id"]),
                    amount_paise=int(item["amount"]) if item.get("amount") is not None else -1,
                    currency=str(item.get("currency", "")),
                    status=str(item.get("status", "created")),
                    receipt=str(item["receipt"]) if item.get("receipt") is not None else None,
                    sanitized_response=item_sanitized,
                )
            )
        return results

    async def fetch_order_status(
        self,
        *,
        order_id: str,
    ) -> GatewayPaymentStatusResult:
        try:
            async with self._build_client() as client:
                response = await client.get(f"/orders/{order_id}")
        except httpx.TimeoutException as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway request timed out while fetching order status.",
                error_code="GATEWAY_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway transport error while fetching order status.",
                error_code="GATEWAY_TRANSPORT_ERROR",
            ) from exc

        try:
            raw_json = response.json()
        except ValueError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway returned a malformed JSON response.",
                error_code="MALFORMED_RESPONSE",
            ) from exc

        sanitized = sanitize_gateway_payload(raw_json)
        if response.status_code >= 500:
            raise GatewayUncertainOutcomeError(
                f"Gateway server error (HTTP {response.status_code}).",
                error_code=f"HTTP_{response.status_code}",
                sanitized_response=sanitized,
            )
        if response.status_code >= 400:
            err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
            code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
            desc = str(
                err_obj.get("description")
                or f"Gateway rejected order fetch (HTTP {response.status_code})."
            )[:500]
            raise GatewayRejectedError(
                desc,
                error_code=code,
                sanitized_response=sanitized,
            )

        if not isinstance(raw_json, dict) or not raw_json.get("id"):
            raise GatewayUncertainOutcomeError(
                "Gateway response missing required order 'id'.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response=sanitized,
            )

        amount_val = raw_json.get("amount")
        return GatewayPaymentStatusResult(
            order_id=str(raw_json["id"]),
            payment_id=None,
            status=str(raw_json.get("status", "created")),
            amount_paise=int(amount_val) if amount_val is not None else None,
            sanitized_response=sanitized or {},
        )

    def verify_checkout_signature(
        self,
        *,
        order_id: str,
        payment_id: str,
        signature: str,
    ) -> bool:
        if not order_id or not payment_id or not signature:
            return False
        message = f"{order_id}|{payment_id}".encode("utf-8")
        expected = hmac.new(
            self._key_secret.encode("utf-8"),
            message,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    @staticmethod
    def _parse_payment_item(
        raw: Any, sanitized: dict[str, Any] | None
    ) -> GatewayPaymentResult:
        if not isinstance(raw, dict):
            raise GatewayUncertainOutcomeError(
                "Gateway payment payload is not a JSON object.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response=sanitized,
            )
        payment_id = raw.get("id")
        amount = raw.get("amount")
        currency = raw.get("currency")
        status_val = raw.get("status")
        if (
            not isinstance(payment_id, str)
            or not payment_id.strip()
            or isinstance(amount, bool)
            or not isinstance(amount, int)
            or not isinstance(currency, str)
            or not currency.strip()
            or not isinstance(status_val, str)
            or not status_val.strip()
        ):
            raise GatewayUncertainOutcomeError(
                "Gateway payment payload missing required fields.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response=sanitized,
            )
        order_id = raw.get("order_id")
        captured_raw = raw.get("captured")
        captured = (
            captured_raw
            if isinstance(captured_raw, bool)
            else (status_val.strip().lower() == "captured")
        )
        return GatewayPaymentResult(
            payment_id=payment_id.strip(),
            order_id=order_id.strip() if isinstance(order_id, str) and order_id.strip() else None,
            amount_paise=amount,
            currency=currency.strip().upper(),
            status=status_val.strip().lower(),
            captured=captured,
            sanitized_response=sanitized or {},
        )

    async def fetch_payment(
        self,
        *,
        payment_id: str,
    ) -> GatewayPaymentResult:
        try:
            async with self._build_client() as client:
                response = await client.get(f"/payments/{payment_id}")
        except httpx.TimeoutException as exc:
            logger.warning("Razorpay fetch_payment timed out for payment_id=%s", payment_id)
            raise GatewayUncertainOutcomeError(
                "Gateway request timed out while fetching payment.",
                error_code="GATEWAY_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "Razorpay fetch_payment transport error for payment_id=%s: %s",
                payment_id,
                type(exc).__name__,
            )
            raise GatewayUncertainOutcomeError(
                "Gateway transport error while fetching payment.",
                error_code="GATEWAY_TRANSPORT_ERROR",
            ) from exc

        try:
            raw_json = response.json()
        except ValueError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway returned a malformed JSON response while fetching payment.",
                error_code="MALFORMED_RESPONSE",
            ) from exc

        sanitized = sanitize_gateway_payload(raw_json)
        if response.status_code >= 500:
            raise GatewayUncertainOutcomeError(
                f"Gateway server error (HTTP {response.status_code}).",
                error_code=f"HTTP_{response.status_code}",
                sanitized_response=sanitized,
            )
        if response.status_code >= 400:
            err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
            code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
            desc = str(
                err_obj.get("description")
                or f"Gateway rejected payment fetch (HTTP {response.status_code})."
            )[:500]
            raise GatewayRejectedError(
                desc,
                error_code=code,
                sanitized_response=sanitized,
            )

        return self._parse_payment_item(raw_json, sanitized)

    async def fetch_order_payments(
        self,
        *,
        order_id: str,
    ) -> list[GatewayPaymentResult]:
        results: list[GatewayPaymentResult] = []
        page_size = 100
        max_pages = 5

        for page in range(max_pages):
            skip = page * page_size
            try:
                async with self._build_client() as client:
                    response = await client.get(
                        f"/orders/{order_id}/payments",
                        params={"count": page_size, "skip": skip},
                    )
            except httpx.TimeoutException as exc:
                logger.warning(
                    "Razorpay fetch_order_payments timed out for order_id=%s", order_id
                )
                raise GatewayUncertainOutcomeError(
                    "Gateway request timed out while fetching order payments.",
                    error_code="GATEWAY_TIMEOUT",
                ) from exc
            except httpx.HTTPError as exc:
                logger.warning(
                    "Razorpay fetch_order_payments transport error for order_id=%s: %s",
                    order_id,
                    type(exc).__name__,
                )
                raise GatewayUncertainOutcomeError(
                    "Gateway transport error while fetching order payments.",
                    error_code="GATEWAY_TRANSPORT_ERROR",
                ) from exc

            try:
                raw_json = response.json()
            except ValueError as exc:
                raise GatewayUncertainOutcomeError(
                    "Gateway returned a malformed JSON response while fetching order payments.",
                    error_code="MALFORMED_RESPONSE",
                ) from exc

            sanitized = sanitize_gateway_payload(raw_json)
            if response.status_code >= 500:
                raise GatewayUncertainOutcomeError(
                    f"Gateway server error (HTTP {response.status_code}).",
                    error_code=f"HTTP_{response.status_code}",
                    sanitized_response=sanitized,
                )
            if response.status_code >= 400:
                err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
                code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
                desc = str(
                    err_obj.get("description")
                    or f"Gateway rejected order payments fetch (HTTP {response.status_code})."
                )[:500]
                raise GatewayRejectedError(
                    desc,
                    error_code=code,
                    sanitized_response=sanitized,
                )

            if not isinstance(raw_json, dict) or not isinstance(
                raw_json.get("items"), list
            ):
                raise GatewayUncertainOutcomeError(
                    "Gateway order payments response missing 'items' list.",
                    error_code="MALFORMED_RESPONSE",
                    sanitized_response=sanitized,
                )

            items = raw_json["items"]
            for item in items:
                item_sanitized = sanitize_gateway_payload(item)
                results.append(self._parse_payment_item(item, item_sanitized))

            if len(items) < page_size:
                break

        return results

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str,
    ) -> bool:
        if (
            not self._webhook_secret
            or not isinstance(raw_body, (bytes, bytearray))
            or not raw_body
            or not signature
        ):
            return False
        expected = hmac.new(
            self._webhook_secret.encode("utf-8"),
            bytes(raw_body),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    @staticmethod
    def _parse_refund_item(
        raw: Any, sanitized: dict[str, Any] | None
    ) -> GatewayRefundResult:
        if not isinstance(raw, dict):
            raise GatewayUncertainOutcomeError(
                "Gateway refund payload is not a JSON object.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response=sanitized,
            )
        refund_id = raw.get("id")
        payment_id = raw.get("payment_id")
        amount = raw.get("amount")
        currency = raw.get("currency")
        status_val = raw.get("status")
        if (
            not isinstance(refund_id, str)
            or not refund_id.strip()
            or not isinstance(payment_id, str)
            or not payment_id.strip()
            or isinstance(amount, bool)
            or not isinstance(amount, int)
            or not isinstance(currency, str)
            or not currency.strip()
            or not isinstance(status_val, str)
            or not status_val.strip()
        ):
            raise GatewayUncertainOutcomeError(
                "Gateway refund payload missing required fields.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response=sanitized,
            )
        notes_raw = raw.get("notes")
        rf_ref: str | None = None
        if isinstance(notes_raw, dict) and isinstance(
            notes_raw.get("rideflow_refund_id"), str
        ):
            val = notes_raw["rideflow_refund_id"].strip()
            if val:
                rf_ref = val
        return GatewayRefundResult(
            refund_id=refund_id.strip(),
            payment_id=payment_id.strip(),
            amount_paise=amount,
            currency=currency.strip().upper(),
            status=status_val.strip().lower(),
            rideflow_refund_ref=rf_ref,
            sanitized_response=sanitized or {},
        )

    async def create_refund(
        self,
        *,
        payment_id: str,
        amount_paise: int,
        notes: dict[str, str] | None = None,
        speed: str = "normal",
    ) -> GatewayRefundResult:
        payload: dict[str, Any] = {"amount": amount_paise, "speed": speed}
        if notes:
            payload["notes"] = notes
        try:
            async with self._build_client() as client:
                response = await client.post(
                    f"/payments/{payment_id}/refund", json=payload
                )
        except httpx.TimeoutException as exc:
            logger.warning("Razorpay create_refund timed out for payment_id=%s", payment_id)
            raise GatewayUncertainOutcomeError(
                "Gateway request timed out while creating refund.",
                error_code="GATEWAY_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning(
                "Razorpay create_refund transport error for payment_id=%s: %s",
                payment_id,
                type(exc).__name__,
            )
            raise GatewayUncertainOutcomeError(
                "Gateway transport error while creating refund.",
                error_code="GATEWAY_TRANSPORT_ERROR",
            ) from exc

        try:
            raw_json = response.json()
        except ValueError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway returned a malformed JSON response while creating refund.",
                error_code="MALFORMED_RESPONSE",
            ) from exc

        sanitized = sanitize_gateway_payload(raw_json)
        if response.status_code >= 500:
            raise GatewayUncertainOutcomeError(
                f"Gateway server error (HTTP {response.status_code}).",
                error_code=f"HTTP_{response.status_code}",
                sanitized_response=sanitized,
            )
        if response.status_code >= 400:
            err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
            code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
            desc = str(
                err_obj.get("description")
                or f"Gateway rejected refund creation (HTTP {response.status_code})."
            )[:500]
            raise GatewayRejectedError(
                desc,
                error_code=code,
                sanitized_response=sanitized,
            )
        return self._parse_refund_item(raw_json, sanitized)

    async def fetch_refund(
        self,
        *,
        payment_id: str,
        refund_id: str,
    ) -> GatewayRefundResult:
        try:
            async with self._build_client() as client:
                response = await client.get(
                    f"/payments/{payment_id}/refunds/{refund_id}"
                )
        except httpx.TimeoutException as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway request timed out while fetching refund.",
                error_code="GATEWAY_TIMEOUT",
            ) from exc
        except httpx.HTTPError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway transport error while fetching refund.",
                error_code="GATEWAY_TRANSPORT_ERROR",
            ) from exc

        try:
            raw_json = response.json()
        except ValueError as exc:
            raise GatewayUncertainOutcomeError(
                "Gateway returned a malformed JSON response while fetching refund.",
                error_code="MALFORMED_RESPONSE",
            ) from exc

        sanitized = sanitize_gateway_payload(raw_json)
        if response.status_code >= 500:
            raise GatewayUncertainOutcomeError(
                f"Gateway server error (HTTP {response.status_code}).",
                error_code=f"HTTP_{response.status_code}",
                sanitized_response=sanitized,
            )
        if response.status_code >= 400:
            err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
            code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
            desc = str(
                err_obj.get("description")
                or f"Gateway rejected refund fetch (HTTP {response.status_code})."
            )[:500]
            raise GatewayRejectedError(
                desc,
                error_code=code,
                sanitized_response=sanitized,
            )
        return self._parse_refund_item(raw_json, sanitized)

    async def fetch_payment_refunds(
        self,
        *,
        payment_id: str,
    ) -> list[GatewayRefundResult]:
        results: list[GatewayRefundResult] = []
        page_size = 100
        max_pages = 5

        for page in range(max_pages):
            skip = page * page_size
            try:
                async with self._build_client() as client:
                    response = await client.get(
                        f"/payments/{payment_id}/refunds",
                        params={"count": page_size, "skip": skip},
                    )
            except httpx.TimeoutException as exc:
                raise GatewayUncertainOutcomeError(
                    "Gateway request timed out while fetching payment refunds.",
                    error_code="GATEWAY_LOOKUP_TIMEOUT",
                ) from exc
            except httpx.HTTPError as exc:
                raise GatewayUncertainOutcomeError(
                    "Gateway transport error while fetching payment refunds.",
                    error_code="GATEWAY_LOOKUP_TRANSPORT_ERROR",
                ) from exc

            try:
                raw_json = response.json()
            except ValueError as exc:
                raise GatewayUncertainOutcomeError(
                    "Gateway returned malformed JSON while fetching payment refunds.",
                    error_code="MALFORMED_LOOKUP_RESPONSE",
                ) from exc

            sanitized = sanitize_gateway_payload(raw_json)
            if response.status_code >= 500:
                raise GatewayUncertainOutcomeError(
                    f"Gateway server error (HTTP {response.status_code}).",
                    error_code=f"HTTP_{response.status_code}",
                    sanitized_response=sanitized,
                )
            if response.status_code >= 400:
                err_obj = raw_json.get("error", {}) if isinstance(raw_json, dict) else {}
                code = str(err_obj.get("code") or f"HTTP_{response.status_code}")[:64]
                desc = str(
                    err_obj.get("description")
                    or f"Gateway rejected payment refunds fetch (HTTP {response.status_code})."
                )[:500]
                raise GatewayRejectedError(
                    desc,
                    error_code=code,
                    sanitized_response=sanitized,
                )

            if not isinstance(raw_json, dict) or not isinstance(
                raw_json.get("items"), list
            ):
                raise GatewayUncertainOutcomeError(
                    "Gateway payment refunds response missing 'items' list.",
                    error_code="MALFORMED_LOOKUP_RESPONSE",
                    sanitized_response=sanitized,
                )

            items = raw_json["items"]
            for item in items:
                results.append(
                    self._parse_refund_item(item, sanitize_gateway_payload(item))
                )
            if len(items) < page_size:
                break
        return results


FakeSimulationMode = Literal[
    "success",
    "failure",
    "timeout",
    "malformed",
    "lost_response",
    "lookup_timeout",
    "multiple_orders",
    "lookup_malformed",
]


class FakePaymentGatewayAdapter:
    """
    Deterministic offline payment gateway adapter for local development and tests.
    Never performs real network calls and refuses to initialize in production/staging.
    """

    provider = PaymentProvider.FAKE
    public_key_id = "rzp_test_fake_key_id"
    _TEST_SECRET = "fake_test_secret"
    _TEST_WEBHOOK_SECRET = "fake_test_webhook_secret"

    def __init__(
        self,
        *,
        mode: FakeSimulationMode = "success",
        webhook_secret: str | None = None,
        app_env: str | None = None,
        enabled: bool | None = None,
    ) -> None:
        env = (app_env if app_env is not None else settings.APP_ENV).lower()
        is_enabled = (
            enabled if enabled is not None else settings.PAYMENT_FAKE_GATEWAY_ENABLED
        )
        if env in {"production", "staging"} or not is_enabled:
            raise RuntimeError(
                "FakePaymentGatewayAdapter is disabled in production/staging or by configuration."
            )
        self.mode: FakeSimulationMode = mode
        self._webhook_secret = (
            webhook_secret if webhook_secret is not None else self._TEST_WEBHOOK_SECRET
        )
        self._orders: dict[str, GatewayOrderResult] = {}
        self._payments: dict[str, GatewayPaymentResult] = {}
        self._order_payments: dict[str, list[str]] = {}
        self._refunds: dict[str, GatewayRefundResult] = {}
        self._payment_refunds: dict[str, list[str]] = {}

    def register_payment(
        self,
        *,
        payment_id: str,
        order_id: str | None,
        amount_paise: int,
        currency: str = "INR",
        status: str = "captured",
        captured: bool | None = None,
    ) -> GatewayPaymentResult:
        """Deterministically register a fake payment for test/dev lookups."""
        norm_status = status.strip().lower()
        is_captured = captured if captured is not None else (norm_status == "captured")
        res = GatewayPaymentResult(
            payment_id=payment_id,
            order_id=order_id,
            amount_paise=amount_paise,
            currency=currency.strip().upper(),
            status=norm_status,
            captured=is_captured,
            sanitized_response={
                "id": payment_id,
                "entity": "payment",
                "order_id": order_id,
                "amount": amount_paise,
                "currency": currency.strip().upper(),
                "status": norm_status,
                "captured": is_captured,
            },
        )
        self._payments[payment_id] = res
        if order_id:
            self._order_payments.setdefault(order_id, []).append(payment_id)
        return res

    async def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: dict[str, str] | None = None,
    ) -> GatewayOrderResult:
        if self.mode == "failure":
            raise GatewayRejectedError(
                "Simulated fake gateway rejection.",
                error_code="FAKE_GATEWAY_REJECTED",
                sanitized_response={"error": {"code": "FAKE_GATEWAY_REJECTED"}},
            )
        if self.mode == "timeout":
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway timeout.",
                error_code="FAKE_GATEWAY_TIMEOUT",
            )
        if self.mode == "malformed":
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake gateway response.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response={"unexpected": "payload"},
            )

        order_id = f"order_fake_{uuid.uuid4().hex[:14]}"
        norm_receipt = receipt[:40]
        result = GatewayOrderResult(
            order_id=order_id,
            amount_paise=amount_paise,
            currency=currency,
            status="created",
            receipt=norm_receipt,
            sanitized_response={
                "id": order_id,
                "entity": "order",
                "amount": amount_paise,
                "currency": currency,
                "receipt": norm_receipt,
                "status": "created",
            },
        )
        self._orders[order_id] = result
        if self.mode == "lost_response":
            raise GatewayUncertainOutcomeError(
                "Simulated lost response after fake gateway created order.",
                error_code="FAKE_GATEWAY_LOST_RESPONSE",
            )
        return result

    async def find_orders_by_receipt(
        self,
        *,
        receipt: str,
    ) -> list[GatewayOrderResult]:
        if self.mode == "lookup_timeout":
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway timeout during receipt lookup.",
                error_code="FAKE_GATEWAY_LOOKUP_TIMEOUT",
            )
        if self.mode == "lookup_malformed":
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake gateway receipt lookup response.",
                error_code="MALFORMED_LOOKUP_RESPONSE",
                sanitized_response={"unexpected": "lookup_payload"},
            )
        norm_receipt = receipt[:40]
        matches = [o for o in self._orders.values() if o.receipt == norm_receipt]
        if self.mode == "multiple_orders":
            if len(matches) >= 2:
                return matches
            base = matches[0] if matches else GatewayOrderResult(
                order_id=f"order_fake_dup1_{uuid.uuid4().hex[:8]}",
                amount_paise=10000,
                currency="INR",
                status="created",
                receipt=norm_receipt,
                sanitized_response={"receipt": norm_receipt},
            )
            dup = GatewayOrderResult(
                order_id=f"order_fake_dup2_{uuid.uuid4().hex[:8]}",
                amount_paise=base.amount_paise,
                currency=base.currency,
                status="created",
                receipt=norm_receipt,
                sanitized_response={"receipt": norm_receipt},
            )
            return [base, dup]
        return matches

    async def fetch_order_status(
        self,
        *,
        order_id: str,
    ) -> GatewayPaymentStatusResult:
        if self.mode == "timeout":
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway timeout.",
                error_code="FAKE_GATEWAY_TIMEOUT",
            )
        order = self._orders.get(order_id)
        if order is None:
            raise GatewayRejectedError(
                f"Fake order '{order_id}' not found.",
                error_code="ORDER_NOT_FOUND",
            )
        return GatewayPaymentStatusResult(
            order_id=order.order_id,
            payment_id=None,
            status=order.status,
            amount_paise=order.amount_paise,
            sanitized_response=order.sanitized_response,
        )

    def verify_checkout_signature(
        self,
        *,
        order_id: str,
        payment_id: str,
        signature: str,
    ) -> bool:
        if not order_id or not payment_id or not signature:
            return False
        message = f"{order_id}|{payment_id}".encode("utf-8")
        expected = hmac.new(
            self._TEST_SECRET.encode("utf-8"),
            message,
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    async def fetch_payment(
        self,
        *,
        payment_id: str,
    ) -> GatewayPaymentResult:
        if self.mode in {"timeout", "lookup_timeout"}:
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway timeout while fetching payment.",
                error_code="FAKE_GATEWAY_TIMEOUT",
            )
        if self.mode in {"malformed", "lookup_malformed"}:
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake gateway payment response.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response={"unexpected": "payment_payload"},
            )
        payment = self._payments.get(payment_id)
        if payment is None:
            raise GatewayRejectedError(
                f"Fake payment '{payment_id}' not found.",
                error_code="PAYMENT_NOT_FOUND",
            )
        return payment

    async def fetch_order_payments(
        self,
        *,
        order_id: str,
    ) -> list[GatewayPaymentResult]:
        if self.mode in {"timeout", "lookup_timeout"}:
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway timeout while fetching order payments.",
                error_code="FAKE_GATEWAY_TIMEOUT",
            )
        if self.mode in {"malformed", "lookup_malformed"}:
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake gateway order payments response.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response={"unexpected": "order_payments_payload"},
            )
        payment_ids = self._order_payments.get(order_id, [])
        return [self._payments[pid] for pid in payment_ids if pid in self._payments]

    def register_refund(
        self,
        *,
        refund_id: str,
        payment_id: str,
        amount_paise: int,
        currency: str = "INR",
        status: str = "processed",
        rideflow_refund_ref: str | None = None,
    ) -> GatewayRefundResult:
        """Deterministically register a fake refund for test/dev lookups."""
        norm_status = status.strip().lower()
        res = GatewayRefundResult(
            refund_id=refund_id,
            payment_id=payment_id,
            amount_paise=amount_paise,
            currency=currency.strip().upper(),
            status=norm_status,
            rideflow_refund_ref=rideflow_refund_ref,
            sanitized_response={
                "id": refund_id,
                "entity": "refund",
                "payment_id": payment_id,
                "amount": amount_paise,
                "currency": currency.strip().upper(),
                "status": norm_status,
                "notes": (
                    {"rideflow_refund_id": rideflow_refund_ref}
                    if rideflow_refund_ref
                    else {}
                ),
            },
        )
        self._refunds[refund_id] = res
        self._payment_refunds.setdefault(payment_id, []).append(refund_id)
        return res

    async def create_refund(
        self,
        *,
        payment_id: str,
        amount_paise: int,
        notes: dict[str, str] | None = None,
        speed: str = "normal",
    ) -> GatewayRefundResult:
        if self.mode == "failure":
            raise GatewayRejectedError(
                "Simulated fake gateway refund rejection.",
                error_code="FAKE_REFUND_REJECTED",
                sanitized_response={"error": {"code": "FAKE_REFUND_REJECTED"}},
            )
        if self.mode == "timeout":
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway refund timeout.",
                error_code="FAKE_GATEWAY_TIMEOUT",
            )
        if self.mode == "malformed":
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake gateway refund response.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response={"unexpected": "refund_payload"},
            )

        refund_id = f"rfnd_fake_{uuid.uuid4().hex[:14]}"
        rf_ref = (notes or {}).get("rideflow_refund_id")
        res = self.register_refund(
            refund_id=refund_id,
            payment_id=payment_id,
            amount_paise=amount_paise,
            currency="INR",
            status="processed",
            rideflow_refund_ref=rf_ref,
        )
        if self.mode == "lost_response":
            raise GatewayUncertainOutcomeError(
                "Simulated lost response after fake gateway created refund.",
                error_code="FAKE_GATEWAY_LOST_RESPONSE",
            )
        return res

    async def fetch_refund(
        self,
        *,
        payment_id: str,
        refund_id: str,
    ) -> GatewayRefundResult:
        if self.mode in {"timeout", "lookup_timeout"}:
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway timeout while fetching refund.",
                error_code="FAKE_GATEWAY_TIMEOUT",
            )
        if self.mode in {"malformed", "lookup_malformed"}:
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake gateway refund response.",
                error_code="MALFORMED_RESPONSE",
            )
        refund = self._refunds.get(refund_id)
        if refund is None or refund.payment_id != payment_id:
            raise GatewayRejectedError(
                f"Fake refund '{refund_id}' not found.",
                error_code="REFUND_NOT_FOUND",
            )
        return refund

    async def fetch_payment_refunds(
        self,
        *,
        payment_id: str,
    ) -> list[GatewayRefundResult]:
        if self.mode in {"timeout", "lookup_timeout"}:
            raise GatewayUncertainOutcomeError(
                "Simulated fake gateway timeout while fetching payment refunds.",
                error_code="FAKE_GATEWAY_LOOKUP_TIMEOUT",
            )
        if self.mode in {"malformed", "lookup_malformed"}:
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake gateway payment refunds response.",
                error_code="MALFORMED_LOOKUP_RESPONSE",
            )
        refund_ids = self._payment_refunds.get(payment_id, [])
        return [self._refunds[rid] for rid in refund_ids if rid in self._refunds]

    def verify_webhook_signature(
        self,
        *,
        raw_body: bytes,
        signature: str,
    ) -> bool:
        if (
            not self._webhook_secret
            or not isinstance(raw_body, (bytes, bytearray))
            or not raw_body
            or not signature
        ):
            return False
        expected = hmac.new(
            self._webhook_secret.encode("utf-8"),
            bytes(raw_body),
            hashlib.sha256,
        ).hexdigest()
        return hmac.compare_digest(expected, signature)


def get_payment_gateway(settings_obj: Settings = settings) -> PaymentGateway:
    """Construct the configured PaymentGateway adapter from application Settings."""
    provider = settings_obj.PAYMENT_PROVIDER.strip().lower()
    if provider == "razorpay":
        return RazorpayGatewayAdapter(
            key_id=settings_obj.RAZORPAY_KEY_ID,
            key_secret=settings_obj.RAZORPAY_KEY_SECRET,
            webhook_secret=settings_obj.RAZORPAY_WEBHOOK_SECRET,
            base_url=settings_obj.RAZORPAY_BASE_URL,
            connect_timeout_seconds=settings_obj.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS,
            read_timeout_seconds=settings_obj.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS,
        )
    if provider == "fake":
        wh_secret = (
            settings_obj.RAZORPAY_WEBHOOK_SECRET
            if settings_obj.RAZORPAY_WEBHOOK_SECRET
            else None
        )
        return FakePaymentGatewayAdapter(
            webhook_secret=wh_secret,
            app_env=settings_obj.APP_ENV,
            enabled=settings_obj.PAYMENT_FAKE_GATEWAY_ENABLED,
        )
    raise ValueError(f"Unsupported PAYMENT_PROVIDER: {provider}")
