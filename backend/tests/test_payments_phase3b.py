"""
RideFlow — Milestone 10 Phase 3B Tests:
PaymentGateway Extensions (fetch_payment, fetch_order_payments, verify_webhook_signature)
"""

import hashlib
import hmac
from unittest.mock import patch

import httpx
import pytest

from app.modules.payments.gateway import (
    FakePaymentGatewayAdapter,
    GatewayPaymentResult,
    GatewayRejectedError,
    GatewayUncertainOutcomeError,
    PaymentGateway,
    RazorpayGatewayAdapter,
)


def _sign_webhook(secret: str, raw_body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


class TestRazorpayPhase3BExtensions:
    @pytest.mark.asyncio
    async def test_fetch_payment_success_malformed_and_http_errors(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/payments/pay_ok":
                return httpx.Response(
                    200,
                    json={
                        "id": "pay_ok",
                        "order_id": "order_123",
                        "amount": 15000,
                        "currency": "inr",
                        "status": "captured",
                        "captured": True,
                        "key_secret": "leak_attempt",
                    },
                )
            if request.url.path == "/v1/payments/pay_bad_shape":
                return httpx.Response(200, json={"id": "pay_bad_shape", "amount": "oops"})
            if request.url.path == "/v1/payments/pay_404":
                return httpx.Response(
                    404,
                    json={"error": {"code": "BAD_REQUEST_ERROR", "description": "Not found"}},
                )
            if request.url.path == "/v1/payments/pay_502":
                return httpx.Response(502, json={"error": {"description": "Upstream error"}})
            raise httpx.ReadTimeout("timeout", request=request)

        gw: PaymentGateway = RazorpayGatewayAdapter(
            key_id="rzp_test_id",
            key_secret="rzp_test_secret",
            webhook_secret="whsec_test",
            transport=httpx.MockTransport(_handler),
        )

        res = await gw.fetch_payment(payment_id="pay_ok")
        assert isinstance(res, GatewayPaymentResult)
        assert res.payment_id == "pay_ok"
        assert res.order_id == "order_123"
        assert res.amount_paise == 15000
        assert res.currency == "INR"
        assert res.status == "captured"
        assert res.captured is True
        assert res.sanitized_response["key_secret"] == "***REDACTED***"

        with pytest.raises(GatewayUncertainOutcomeError, match="missing required fields"):
            await gw.fetch_payment(payment_id="pay_bad_shape")

        with pytest.raises(GatewayRejectedError):
            await gw.fetch_payment(payment_id="pay_404")

        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_payment(payment_id="pay_502")

        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_payment(payment_id="pay_timeout")

    @pytest.mark.asyncio
    async def test_fetch_order_payments_empty_multiple_pagination_and_errors(self) -> None:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v1/orders/order_empty/payments":
                return httpx.Response(200, json={"entity": "collection", "count": 0, "items": []})
            if request.url.path == "/v1/orders/order_multi/payments":
                return httpx.Response(
                    200,
                    json={
                        "entity": "collection",
                        "count": 2,
                        "items": [
                            {
                                "id": "pay_1",
                                "order_id": "order_multi",
                                "amount": 12000,
                                "currency": "INR",
                                "status": "failed",
                                "captured": False,
                            },
                            {
                                "id": "pay_2",
                                "order_id": "order_multi",
                                "amount": 12000,
                                "currency": "INR",
                                "status": "captured",
                                "captured": True,
                            },
                        ],
                    },
                )
            if request.url.path == "/v1/orders/order_paged/payments":
                skip = int(request.url.params.get("skip", "0"))
                if skip == 0:
                    items = [
                        {
                            "id": f"pay_p1_{i}",
                            "order_id": "order_paged",
                            "amount": 5000,
                            "currency": "INR",
                            "status": "failed",
                            "captured": False,
                        }
                        for i in range(100)
                    ]
                    return httpx.Response(200, json={"items": items})
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": "pay_p2_0",
                                "order_id": "order_paged",
                                "amount": 5000,
                                "currency": "INR",
                                "status": "captured",
                                "captured": True,
                            }
                        ]
                    },
                )
            if request.url.path == "/v1/orders/order_malformed/payments":
                return httpx.Response(200, json={"unexpected": True})
            return httpx.Response(503, json={"error": {"description": "Unavailable"}})

        gw = RazorpayGatewayAdapter(
            key_id="rzp_test_id",
            key_secret="rzp_test_secret",
            webhook_secret="whsec_test",
            transport=httpx.MockTransport(_handler),
        )

        assert await gw.fetch_order_payments(order_id="order_empty") == []

        multi = await gw.fetch_order_payments(order_id="order_multi")
        assert len(multi) == 2
        assert [p.status for p in multi] == ["failed", "captured"]
        assert multi[0].captured is False and multi[1].captured is True

        paged = await gw.fetch_order_payments(order_id="order_paged")
        assert len(paged) == 101
        assert paged[-1].payment_id == "pay_p2_0"

        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_order_payments(order_id="order_malformed")

        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_order_payments(order_id="order_503")

    def test_verify_webhook_signature_uses_webhook_secret_and_compare_digest(self) -> None:
        key_secret = "api_key_secret_not_webhook"
        webhook_secret = "whsec_separate_secret"
        raw_body = b'{"event":"payment.captured","payload":{"payment":{"entity":{"id":"pay_1"}}}}'

        gw = RazorpayGatewayAdapter(
            key_id="rzp_test_id",
            key_secret=key_secret,
            webhook_secret=webhook_secret,
        )
        valid_sig = _sign_webhook(webhook_secret, raw_body)
        wrong_secret_sig = _sign_webhook(key_secret, raw_body)

        with patch("app.modules.payments.gateway.hmac.compare_digest", wraps=hmac.compare_digest) as spy:
            assert gw.verify_webhook_signature(raw_body=raw_body, signature=valid_sig) is True
            assert spy.called

        assert gw.verify_webhook_signature(raw_body=raw_body, signature=wrong_secret_sig) is False
        assert gw.verify_webhook_signature(raw_body=raw_body + b" ", signature=valid_sig) is False
        assert gw.verify_webhook_signature(raw_body=raw_body, signature="") is False
        assert gw.verify_webhook_signature(raw_body=b"", signature=valid_sig) is False

        gw_no_wh = RazorpayGatewayAdapter(
            key_id="rzp_test_id",
            key_secret=key_secret,
            webhook_secret="",
        )
        assert gw_no_wh.verify_webhook_signature(raw_body=raw_body, signature=valid_sig) is False


class TestFakeGatewayPhase3BExtensions:
    @pytest.mark.asyncio
    async def test_fake_gateway_payment_lookups_and_webhook_signature(self) -> None:
        gw: PaymentGateway = FakePaymentGatewayAdapter()
        assert isinstance(gw, FakePaymentGatewayAdapter)

        assert await gw.fetch_order_payments(order_id="order_none") == []
        with pytest.raises(GatewayRejectedError):
            await gw.fetch_payment(payment_id="pay_missing")

        gw.register_payment(
            payment_id="pay_auth",
            order_id="order_1",
            amount_paise=10000,
            status="authorized",
        )
        gw.register_payment(
            payment_id="pay_cap",
            order_id="order_1",
            amount_paise=10000,
            status="captured",
        )
        gw.register_payment(
            payment_id="pay_fail",
            order_id="order_2",
            amount_paise=10000,
            status="failed",
        )

        p_auth = await gw.fetch_payment(payment_id="pay_auth")
        assert p_auth.status == "authorized" and p_auth.captured is False
        p_cap = await gw.fetch_payment(payment_id="pay_cap")
        assert p_cap.status == "captured" and p_cap.captured is True
        p_fail = await gw.fetch_payment(payment_id="pay_fail")
        assert p_fail.status == "failed" and p_fail.captured is False

        order1_payments = await gw.fetch_order_payments(order_id="order_1")
        assert [p.payment_id for p in order1_payments] == ["pay_auth", "pay_cap"]

        gw.mode = "timeout"
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_payment(payment_id="pay_cap")
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_order_payments(order_id="order_1")

        gw.mode = "malformed"
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_payment(payment_id="pay_cap")
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_order_payments(order_id="order_1")

        gw.mode = "success"
        raw = b'{"event":"payment.captured"}'
        sig = _sign_webhook(FakePaymentGatewayAdapter._TEST_WEBHOOK_SECRET, raw)
        assert gw.verify_webhook_signature(raw_body=raw, signature=sig) is True
        assert gw.verify_webhook_signature(raw_body=raw, signature="bad") is False

        gw_missing = FakePaymentGatewayAdapter(webhook_secret="")
        assert gw_missing.verify_webhook_signature(raw_body=raw, signature=sig) is False
