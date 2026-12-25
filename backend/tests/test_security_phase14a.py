"""
RideFlow — M14A Security Hardening & Shared Pagination Tests
"""

import json
import logging
import uuid

from fastapi import Depends, FastAPI
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete
from starlette.requests import Request

from app.core import rate_limit as rl_module
from app.core.config import Settings
from app.core.logging import JsonLogFormatter, bind_request_id, reset_request_id
from app.core.security import create_access_token, hash_password
from app.core.security_headers import (
    RequestCorrelationMiddleware,
    SecurityHeadersMiddleware,
)
from app.database.session import async_session_factory
from app.main import app
from app.modules.users.models import User, UserRole
from app.schemas.pagination import PaginatedResponse


class _InMemoryEvalRedis:
    """Minimal async Redis stub implementing atomic eval for rate-limit tests."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = {}

    async def eval(self, _script: str, _numkeys: int, key: str, window_seconds: int):
        nxt = self.counts.get(key, 0) + 1
        self.counts[key] = nxt
        return [nxt, int(window_seconds)]


def test_paginated_response_schema_and_validation() -> None:
    page = PaginatedResponse[int](items=[1, 2, 3], total=10, limit=50, offset=0)
    assert page.items == [1, 2, 3]
    assert page.total == 10
    assert page.limit == 50
    assert page.offset == 0

    with pytest.raises(ValueError):
        PaginatedResponse[int](items=[], total=-1, limit=50, offset=0)
    with pytest.raises(ValueError):
        PaginatedResponse[int](items=[], total=0, limit=101, offset=0)


def test_security_hardening_settings_validators() -> None:
    cfg = Settings(ALLOWED_HOSTS="api.rideflow.in, localhost", LOG_FORMAT="JSON", _env_file=None)
    assert cfg.parsed_allowed_hosts == ["api.rideflow.in", "localhost"]
    assert cfg.LOG_FORMAT == "json"
    assert cfg.is_production_docs_enabled is True

    prod_cfg = Settings(
        APP_ENV="production",
        DEBUG=False,
        SECRET_KEY="a" * 40,
        DATABASE_URL="postgresql+asyncpg://rideflow_user:ProdStrongPass99!@localhost:5436/rideflow",
        PAYMENT_PROVIDER="razorpay",
        PAYMENT_FAKE_GATEWAY_ENABLED=False,
        RAZORPAY_KEY_ID="rzp_test_123",
        RAZORPAY_KEY_SECRET="sec_test_123",
        RAZORPAY_WEBHOOK_SECRET="whsec_test_123",
        PAYOUT_PROVIDER="bank_transfer",
        PAYOUT_FAKE_GATEWAY_ENABLED=False,
        NOTIFICATION_EMAIL_PROVIDER="disabled",
        NOTIFICATION_FAKE_EMAIL_ENABLED=False,
        ALLOWED_HOSTS="api.rideflow.in",
        _env_file=None,
    )
    assert prod_cfg.is_production_docs_enabled is False
    assert prod_cfg.is_rate_limit_enabled is True
    assert prod_cfg.effective_allowed_hosts == ["api.rideflow.in"]

    with pytest.raises(ValueError, match="ALLOWED_HOSTS"):
        Settings(ALLOWED_HOSTS=" , ", _env_file=None)

    with pytest.raises(ValueError, match="Wildcard '\\*' in ALLOWED_HOSTS"):
        Settings(
            APP_ENV="production",
            DEBUG=False,
            SECRET_KEY="a" * 40,
            DATABASE_URL="postgresql+asyncpg://rideflow_user:ProdStrongPass99!@localhost:5436/rideflow",
            PAYMENT_PROVIDER="razorpay",
            PAYMENT_FAKE_GATEWAY_ENABLED=False,
            RAZORPAY_KEY_ID="rzp_test_123",
            RAZORPAY_KEY_SECRET="sec_test_123",
            RAZORPAY_WEBHOOK_SECRET="whsec_test_123",
            PAYOUT_PROVIDER="bank_transfer",
            PAYOUT_FAKE_GATEWAY_ENABLED=False,
            NOTIFICATION_EMAIL_PROVIDER="disabled",
            NOTIFICATION_FAKE_EMAIL_ENABLED=False,
            ALLOWED_HOSTS="*",
            _env_file=None,
        )

    with pytest.raises(ValueError, match="LOG_FORMAT"):
        Settings(LOG_FORMAT="xml", _env_file=None)

    with pytest.raises(ValueError, match="RATE_LIMIT_AUTH_LOGIN_LIMIT"):
        Settings(RATE_LIMIT_AUTH_LOGIN_LIMIT=0, _env_file=None)


def test_trusted_proxy_client_ip_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        rl_module.settings,
        "TRUSTED_PROXY_IPS",
        "127.0.0.1,10.0.0.1",
    )

    def _make_req(peer_host: str, xff: str | None = None) -> Request:
        headers = []
        if xff is not None:
            headers.append((b"x-forwarded-for", xff.encode("latin-1")))
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
            "client": (peer_host, 12345),
        }
        return Request(scope)

    # Direct peer NOT in trusted proxies ignores spoofed X-Forwarded-For
    req_untrusted = _make_req("198.51.100.20", "203.0.113.99")
    assert rl_module.extract_client_ip(req_untrusted) == "198.51.100.20"

    # Trusted proxy peer strips client-spoofed left entry and extracts edge IP
    req_trusted = _make_req("127.0.0.1", "9.9.9.9, 203.0.113.5, 10.0.0.1")
    assert rl_module.extract_client_ip(req_trusted) == "203.0.113.5"


def test_json_log_formatter_includes_request_id() -> None:
    formatter = JsonLogFormatter()
    token = bind_request_id("req-abc-123")
    try:
        record = logging.LogRecord(
            name="rideflow.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="hello %s",
            args=("world",),
            exc_info=None,
        )
        record.request_id = rl_module.extract_client_ip.__name__  # overwritten below
        from app.core.logging import RequestIdFilter

        assert RequestIdFilter().filter(record) is True
        parsed = json.loads(formatter.format(record))
        assert parsed["request_id"] == "req-abc-123"
        assert parsed["message"] == "hello world"
        assert parsed["level"] == "INFO"
    finally:
        reset_request_id(token)


@pytest.mark.asyncio
async def test_security_headers_correlation_id_and_trusted_hosts() -> None:
    test_app = FastAPI()
    test_app.add_middleware(TrustedHostMiddleware, allowed_hosts=["api.rideflow.in"])
    test_app.add_middleware(SecurityHeadersMiddleware)
    test_app.add_middleware(RequestCorrelationMiddleware)

    @test_app.get("/api/v1/auth/probe")
    async def auth_probe() -> dict[str, bool]:
        return {"ok": True}

    @test_app.get("/api/v1/health")
    async def health_probe() -> dict[str, bool]:
        return {"ok": True}

    sensitive_financial_paths = (
        "/api/v1/trips/trip-1/payment",
        "/api/v1/trips/trip-1/payments",
        "/api/v1/refunds/ref-1",
        "/api/v1/payments/pay-1/refunds",
        "/api/v1/drivers/me/payouts",
        "/api/v1/drivers/me/payout-methods",
        "/api/v1/admin/payouts/pending",
    )
    for financial_path in sensitive_financial_paths:
        test_app.add_api_route(financial_path, health_probe, methods=["GET"])

    unrelated_paths = (
        "/api/v1/payment-info",
        "/api/v1/repayment",
        "/public/refunds",
        "/public/payments",
    )
    for unrelated_path in unrelated_paths:
        test_app.add_api_route(unrelated_path, health_probe, methods=["GET"])

    transport = ASGITransport(app=test_app)
    async with AsyncClient(transport=transport, base_url="http://api.rideflow.in") as client:
        r_health = await client.get("/api/v1/health", headers={"X-Request-ID": "trace-42"})
        assert r_health.status_code == 200
        assert r_health.headers["x-request-id"] == "trace-42"
        assert r_health.headers["x-content-type-options"] == "nosniff"
        assert r_health.headers["x-frame-options"] == "DENY"
        assert r_health.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert "cache-control" not in r_health.headers

        # Unsafe request ID characters are replaced with generated UUID hex
        r_auth = await client.get(
            "/api/v1/auth/probe",
            headers={"X-Request-ID": "bad\r\nheader!"},
        )
        assert r_auth.status_code == 200
        assert r_auth.headers["cache-control"] == "no-store"
        assert r_auth.headers["x-request-id"] != "bad\r\nheader!"

        # Untrusted Host rejected with 400 while still receiving security headers
        r_bad_host = await client.get(
            "/api/v1/health",
            headers={"Host": "evil.example.com"},
        )
        assert r_bad_host.status_code == 400
        assert r_bad_host.headers["x-content-type-options"] == "nosniff"

        # Sensitive financial routes under /api/v1/ receive Cache-Control: no-store
        for financial_path in sensitive_financial_paths:
            r_fin = await client.get(financial_path)
            assert r_fin.status_code == 200
            assert r_fin.headers.get("cache-control") == "no-store", financial_path

        # Unrelated routes or substring lookalikes do not get Cache-Control: no-store
        for unrelated_path in unrelated_paths:
            r_other = await client.get(unrelated_path)
            assert r_other.status_code == 200
            assert "cache-control" not in r_other.headers, unrelated_path


@pytest.mark.asyncio
async def test_rate_limiter_enforces_429_and_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_redis = _InMemoryEvalRedis()
    monkeypatch.setattr(rl_module, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(rl_module.settings, "RATE_LIMIT_ENABLED", True)

    limiter = rl_module.make_rate_limiter(
        "test_login",
        lambda: 2,
        lambda: 60,
        include_login_email=True,
    )
    limited_app = FastAPI()

    @limited_app.post("/login", dependencies=[Depends(limiter)])
    async def _login() -> dict[str, bool]:
        return {"ok": True}

    transport = ASGITransport(app=limited_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        for _ in range(2):
            r = await client.post("/login", json={"email": "Alice@Example.com"})
            assert r.status_code == 200

        # 3rd request for same IP + email triggers 429
        r_blocked = await client.post("/login", json={"email": "alice@example.com"})
        assert r_blocked.status_code == 429
        assert r_blocked.headers["retry-after"] == "60"
        assert r_blocked.headers["x-ratelimit-limit"] == "2"
        assert r_blocked.headers["x-ratelimit-remaining"] == "0"

        # Different email gets independent bucket
        r_other = await client.post("/login", json={"email": "bob@example.com"})
        assert r_other.status_code == 200


@pytest.mark.asyncio
async def test_main_app_security_headers_and_pagination_query_bounds() -> None:
    admin_email = f"m14a_admin_{uuid.uuid4().hex[:10]}@rideflow.example.com"
    admin_id: uuid.UUID | None = None

    async with async_session_factory() as session:
        async with session.begin():
            user = User(
                email=admin_email,
                hashed_password=hash_password("AdminTestPass123!"),
                role=UserRole.ADMIN,
                is_active=True,
            )
            session.add(user)
            await session.flush()
            admin_id = user.id

    try:
        token = create_access_token(user_id=admin_id, role=UserRole.ADMIN.value)
        admin_headers = {"Authorization": f"Bearer {token}"}
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Existing /api/v1/health returns hardened headers + X-Request-ID
            r_health = await client.get("/api/v1/health")
            assert r_health.status_code == 200
            assert r_health.headers.get("x-content-type-options") == "nosniff"
            assert r_health.headers.get("x-frame-options") == "DENY"
            assert r_health.headers.get("x-request-id")

            # Existing flat-array admin endpoints reject out-of-range limit/offset (422)
            # while keeping exact list response shape when valid
            r_bad_limit = await client.get(
                "/api/v1/admin/payouts/pending?limit=101",
                headers=admin_headers,
            )
            assert r_bad_limit.status_code == 422

            r_bad_offset = await client.get(
                "/api/v1/admin/reconciliation/runs?offset=-1",
                headers=admin_headers,
            )
            assert r_bad_offset.status_code == 422

            r_valid = await client.get(
                "/api/v1/admin/payouts/pending?limit=20&offset=0",
                headers=admin_headers,
            )
            assert r_valid.status_code == 200
            valid_body = r_valid.json()
            assert isinstance(valid_body, dict)
            assert isinstance(valid_body["items"], list)
            assert valid_body["limit"] == 20
            assert valid_body["offset"] == 0
    finally:
        if admin_id is not None:
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(delete(User).where(User.id == admin_id))
