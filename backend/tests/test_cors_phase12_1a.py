"""
RideFlow — M12.1A CORS Middleware & Configuration Tests
"""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from httpx import ASGITransport, AsyncClient
import pytest

from app.core.config import Settings, settings
from app.main import app


def _build_cors_app(cfg: Settings) -> FastAPI:
    test_app = FastAPI()
    test_app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.parsed_allowed_origins,
        allow_credentials=cfg.CORS_ALLOW_CREDENTIALS,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "Accept",
            "Origin",
            "X-Requested-With",
        ],
    )

    @test_app.get("/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    @test_app.post("/mutate")
    async def mutate() -> dict[str, bool]:
        return {"ok": True}

    return test_app


def test_cors_settings_parsing_trimming_dedup_and_empty_entries() -> None:
    cfg = Settings(
        ALLOWED_ORIGINS=" , http://localhost:5173/ , , http://localhost:3000 , http://localhost:5173 ",
        _env_file=None,
    )
    assert cfg.parsed_allowed_origins == [
        "http://localhost:5173",
        "http://localhost:3000",
    ]

    empty_cfg = Settings(ALLOWED_ORIGINS=" ,   , ", _env_file=None)
    assert empty_cfg.parsed_allowed_origins == []


def test_cors_settings_rejects_wildcard_with_credentials_and_in_prod() -> None:
    with pytest.raises(ValueError, match="CORS_ALLOW_CREDENTIALS"):
        Settings(
            ALLOWED_ORIGINS="*",
            CORS_ALLOW_CREDENTIALS=True,
            _env_file=None,
        )

    with pytest.raises(ValueError, match="production/staging"):
        Settings(
            APP_ENV="production",
            DEBUG=False,
            SECRET_KEY="a" * 40,
            PAYMENT_PROVIDER="razorpay",
            PAYMENT_FAKE_GATEWAY_ENABLED=False,
            PAYOUT_PROVIDER="bank_transfer",
            PAYOUT_FAKE_GATEWAY_ENABLED=False,
            NOTIFICATION_EMAIL_PROVIDER="disabled",
            NOTIFICATION_FAKE_EMAIL_ENABLED=False,
            ALLOWED_ORIGINS="*",
            _env_file=None,
        )

    with pytest.raises(ValueError, match="Invalid CORS origin"):
        Settings(ALLOWED_ORIGINS="not-a-valid-origin", _env_file=None)


@pytest.mark.asyncio
async def test_cors_allowed_and_disallowed_origins_and_preflight_headers() -> None:
    cfg = Settings(
        ALLOWED_ORIGINS="http://localhost:5173, http://localhost:3000",
        CORS_ALLOW_CREDENTIALS=False,
        _env_file=None,
    )
    cors_app = _build_cors_app(cfg)
    transport = ASGITransport(app=cors_app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Allowed origin receives exact Access-Control-Allow-Origin
        r_ok = await client.get(
            "/ping",
            headers={"Origin": "http://localhost:5173"},
        )
        assert r_ok.status_code == 200
        assert r_ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert "access-control-allow-credentials" not in r_ok.headers

        # 2. Second allowed origin also works
        r_ok2 = await client.get(
            "/ping",
            headers={"Origin": "http://localhost:3000"},
        )
        assert r_ok2.status_code == 200
        assert r_ok2.headers.get("access-control-allow-origin") == "http://localhost:3000"

        # 3. Disallowed origin receives no Allow-Origin header
        r_bad = await client.get(
            "/ping",
            headers={"Origin": "https://evil.example.com"},
        )
        assert r_bad.status_code == 200
        assert "access-control-allow-origin" not in r_bad.headers

        # 4. OPTIONS preflight succeeds for allowed origin + Authorization & Idempotency-Key
        r_pre = await client.options(
            "/mutate",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization, Content-Type, Idempotency-Key",
            },
        )
        assert r_pre.status_code == 200
        assert r_pre.headers.get("access-control-allow-origin") == "http://localhost:5173"
        allowed_headers = {
            h.strip().lower()
            for h in (r_pre.headers.get("access-control-allow-headers") or "").split(",")
            if h.strip()
        }
        assert {"authorization", "content-type", "idempotency-key"}.issubset(
            allowed_headers
        )

        # 5. OPTIONS preflight rejected for disallowed origin
        r_pre_bad = await client.options(
            "/mutate",
            headers={
                "Origin": "https://evil.example.com",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert r_pre_bad.status_code == 400
        assert "access-control-allow-origin" not in r_pre_bad.headers


@pytest.mark.asyncio
async def test_cors_credentials_policy_when_enabled() -> None:
    cfg = Settings(
        ALLOWED_ORIGINS="http://localhost:5173",
        CORS_ALLOW_CREDENTIALS=True,
        _env_file=None,
    )
    cors_app = _build_cors_app(cfg)
    transport = ASGITransport(app=cors_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/ping", headers={"Origin": "http://localhost:5173"})
        assert r.status_code == 200
        assert r.headers.get("access-control-allow-origin") == "http://localhost:5173"
        assert r.headers.get("access-control-allow-credentials") == "true"


@pytest.mark.asyncio
async def test_main_app_cors_middleware_on_health_and_preflight() -> None:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        if settings.parsed_allowed_origins:
            origin = settings.parsed_allowed_origins[0]
            r = await client.options(
                "/api/v1/auth/login",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Authorization, Content-Type, Idempotency-Key",
                },
            )
            assert r.status_code == 200
            assert r.headers.get("access-control-allow-origin") == origin
        r_bad = await client.get(
            "/api/v1/health",
            headers={"Origin": "https://disallowed.example.com"},
        )
        assert r_bad.status_code == 200
        assert "access-control-allow-origin" not in r_bad.headers
