"""
RideFlow — M11 Checkpoint 11E.1 Tests:
Email Safety Configuration, EmailProvider Protocol, FakeEmailProvider & HttpEmailProvider
"""

import asyncio
import json
import uuid

import httpx
import pytest

from app.core.config import Settings
from app.modules.notifications.email_provider import (
    EmailProvider,
    EmailRequestValidationError,
    EmailSafetyConfigurationError,
    EmailSendRequest,
    FakeEmailProvider,
    HttpEmailProvider,
    build_email_provider,
)


def _sample_request(**overrides) -> EmailSendRequest:
    defaults = {
        "delivery_id": uuid.uuid4(),
        "notification_id": uuid.uuid4(),
        "recipient_email": "User@Example.COM",
        "subject": "Trip Receipt",
        "body_text": "Your trip is complete.",
        "from_address": "no-reply@rideflow.example.com",
        "idempotency_key": f"notif-email:{uuid.uuid4()}",
        "metadata": {"trip_id": "t-1", "api_key": "secret-should-strip"},
    }
    defaults.update(overrides)
    return EmailSendRequest(**defaults)


def _prod_base_kwargs() -> dict:
    return {
        "APP_ENV": "production",
        "DEBUG": False,
        "SECRET_KEY": "a-very-strong-production-secret-key-for-tests",
        "DATABASE_URL": "postgresql+asyncpg://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
        "DATABASE_URL_SYNC": "postgresql://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
        "PAYMENT_PROVIDER": "razorpay",
        "RAZORPAY_KEY_ID": "rzp_test_123",
        "RAZORPAY_KEY_SECRET": "rzp_secret_123",
        "RAZORPAY_WEBHOOK_SECRET": "rzp_whsec_123",
        "_env_file": None,
    }


def test_email_safety_configuration_defaults_and_guards() -> None:
    dev_cfg = Settings(APP_ENV="development", _env_file=None)
    assert dev_cfg.NOTIFICATION_EMAIL_PROVIDER == "fake"
    assert dev_cfg.NOTIFICATION_FAKE_EMAIL_ENABLED is True
    assert dev_cfg.NOTIFICATION_EMAIL_DELIVERY_ENABLED is False
    assert dev_cfg.NOTIFICATION_EMAIL_ALLOW_REAL_SENDING is False
    assert dev_cfg.NOTIFICATION_EMAIL_SUPPORTS_IDEMPOTENCY is False
    assert dev_cfg.NOTIFICATION_EMAIL_MAX_ATTEMPTS == 6
    assert dev_cfg.NOTIFICATION_EMAIL_RETRY_BASE_SECONDS == 5
    assert dev_cfg.NOTIFICATION_EMAIL_RETRY_MAX_SECONDS == 300
    assert build_email_provider(dev_cfg) is None  # kill switch False by default

    dev_enabled = Settings(
        APP_ENV="development",
        NOTIFICATION_EMAIL_DELIVERY_ENABLED=True,
        _env_file=None,
    )
    assert isinstance(build_email_provider(dev_enabled), FakeEmailProvider)

    # Real sending blocked in dev/test even if flag manually set
    for env_name in ("development", "test", "testing"):
        with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_ALLOW_REAL_SENDING"):
            Settings(
                APP_ENV=env_name,
                NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=True,
                _env_file=None,
            )

    # Staging & production default to disabled, reject fake, and gate http until M14
    for env_name in ("staging", "production"):
        cfg = Settings(**{**_prod_base_kwargs(), "APP_ENV": env_name})
        assert cfg.NOTIFICATION_EMAIL_PROVIDER == "disabled"
        assert cfg.NOTIFICATION_EMAIL_ALLOW_REAL_SENDING is False
        assert build_email_provider(cfg) is None

        with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_PROVIDER"):
            Settings(
                **{
                    **_prod_base_kwargs(),
                    "APP_ENV": env_name,
                    "NOTIFICATION_EMAIL_PROVIDER": "fake",
                    "NOTIFICATION_FAKE_EMAIL_ENABLED": False,
                }
            )

    # Production HTTP without URL/API key rejected
    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_BASE_URL"):
        Settings(
            **{
                **_prod_base_kwargs(),
                "NOTIFICATION_EMAIL_PROVIDER": "http",
            }
        )

    # Production HTTP with URL/key still blocked by factory when ALLOW_REAL_SENDING=False
    prod_http_gated = Settings(
        **{
            **_prod_base_kwargs(),
            "NOTIFICATION_EMAIL_PROVIDER": "http",
            "NOTIFICATION_EMAIL_DELIVERY_ENABLED": True,
            "NOTIFICATION_EMAIL_BASE_URL": "https://email.example.com/v1/send",
            "NOTIFICATION_EMAIL_API_KEY": "test-api-key",
        }
    )
    with pytest.raises(EmailSafetyConfigurationError, match="M14"):
        build_email_provider(prod_http_gated)

    # Invalid retry/attempt/timeout bounds
    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_MAX_ATTEMPTS"):
        Settings(APP_ENV="development", NOTIFICATION_EMAIL_MAX_ATTEMPTS=21, _env_file=None)
    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_CONNECT_TIMEOUT_SECONDS"):
        Settings(
            APP_ENV="development",
            NOTIFICATION_EMAIL_CONNECT_TIMEOUT_SECONDS=0,
            _env_file=None,
        )


def test_email_send_request_validation_and_sanitization() -> None:
    req = _sample_request()
    assert req.recipient_email == "user@example.com"
    assert req.metadata == {"trip_id": "t-1"}

    with pytest.raises(EmailRequestValidationError, match="recipient_email"):
        _sample_request(recipient_email="not-an-email")
    with pytest.raises(EmailRequestValidationError, match="subject"):
        _sample_request(subject="   ")
    with pytest.raises(EmailRequestValidationError, match="body_text"):
        _sample_request(body_text="")


@pytest.mark.asyncio
async def test_fake_email_provider_outcomes_concurrency_and_clear() -> None:
    provider = FakeEmailProvider(supports_idempotency=True)
    assert isinstance(provider, EmailProvider)

    provider.set_next_outcomes(
        ["sent", "transient_failure", "permanent_failure", "uncertain"]
    )

    r1 = await provider.send_email(_sample_request())
    r2 = await provider.send_email(_sample_request())
    r3 = await provider.send_email(_sample_request())
    r4 = await provider.send_email(_sample_request())
    assert r1.outcome == "sent" and r1.provider_message_id is not None
    assert r2.outcome == "transient_failure" and r2.error_code == "FAKE_TRANSIENT"
    assert r3.outcome == "permanent_failure" and r3.error_code == "FAKE_PERMANENT"
    assert r4.outcome == "uncertain" and r4.error_code == "FAKE_UNCERTAIN"
    assert len(provider.captured_messages) == 4

    provider.clear()
    assert provider.captured_messages == []

    # Concurrent capture safety
    results = await asyncio.gather(
        *[provider.send_email(_sample_request()) for _ in range(15)]
    )
    assert all(res.outcome == "sent" for res in results)
    assert len(provider.captured_messages) == 15


@pytest.mark.asyncio
async def test_http_email_provider_mock_transport_and_m14_gate() -> None:
    secret_key = "super-secret-provider-key"
    captured_headers: list[dict[str, str]] = []
    captured_bodies: list[dict] = []

    def _make_provider(
        handler,
        *,
        supports_idempotency: bool = False,
        app_env: str = "production",
        allow_real_sending: bool = True,
    ) -> HttpEmailProvider:
        return HttpEmailProvider(
            base_url="https://api.email.invalid/v1/send",
            api_key=secret_key,
            supports_idempotency=supports_idempotency,
            app_env=app_env,
            allow_real_sending=allow_real_sending,
            transport=httpx.MockTransport(handler),
        )

    # 1. M14 gate blocks even mocked transport if allow_real_sending=False or dev/test env
    called = False

    def _should_not_run(_request: httpx.Request) -> httpx.Response:
        nonlocal called
        called = True
        return httpx.Response(200, json={"id": "msg-1"})

    gated_1 = _make_provider(_should_not_run, allow_real_sending=False)
    with pytest.raises(EmailSafetyConfigurationError, match="M14"):
        await gated_1.send_email(_sample_request())
    assert called is False

    gated_2 = _make_provider(_should_not_run, app_env="testing", allow_real_sending=True)
    with pytest.raises(EmailSafetyConfigurationError, match="staging/production"):
        await gated_2.send_email(_sample_request())
    assert called is False

    # Explicit environment allowlist matrix (F-M11P1E1-01)
    for blocked_env in ("development", "test", "testing", "local", "custom_env"):
        p_blocked = _make_provider(
            _should_not_run, app_env=blocked_env, allow_real_sending=True
        )
        with pytest.raises(EmailSafetyConfigurationError, match="staging/production"):
            await p_blocked.send_email(_sample_request())
    for allowed_env in ("staging", "production"):
        p_flag_off = _make_provider(
            _should_not_run, app_env=allowed_env, allow_real_sending=False
        )
        with pytest.raises(EmailSafetyConfigurationError, match="M14"):
            await p_flag_off.send_email(_sample_request())
        p_flag_on = _make_provider(
            lambda _r: httpx.Response(200, json={"id": "allowlist-ok"}),
            app_env=allowed_env,
            allow_real_sending=True,
        )
        assert (await p_flag_on.send_email(_sample_request())).outcome == "sent"
    assert called is False

    # 2. Valid 200/201/202 responses + Authorization + conditional Idempotency-Key
    for status_code in (200, 201, 202):
        def _ok_handler(request: httpx.Request, sc: int = status_code) -> httpx.Response:
            captured_headers.append(dict(request.headers))
            captured_bodies.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(sc, json={"id": f"prov-msg-{sc}"})

        p_no_idem = _make_provider(_ok_handler, supports_idempotency=False)
        res_no = await p_no_idem.send_email(_sample_request())
        assert res_no.outcome == "sent"
        assert res_no.provider_message_id == f"prov-msg-{status_code}"
        assert captured_headers[-1]["authorization"] == f"Bearer {secret_key}"
        assert "idempotency-key" not in captured_headers[-1]

        p_idem = _make_provider(_ok_handler, supports_idempotency=True)
        req = _sample_request()
        res_yes = await p_idem.send_email(req)
        assert res_yes.outcome == "sent"
        assert captured_headers[-1]["idempotency-key"] == req.idempotency_key

    # 3. Malformed / missing-id 2xx -> uncertain
    p_non_json = _make_provider(lambda _r: httpx.Response(200, text="OK"))
    assert (await p_non_json.send_email(_sample_request())).outcome == "uncertain"

    p_no_id = _make_provider(lambda _r: httpx.Response(202, json={"status": "ok"}))
    assert (await p_no_id.send_email(_sample_request())).outcome == "uncertain"

    # 4. 400/401/403/422 -> permanent_failure (no secret leak)
    for sc in (400, 401, 403, 422):
        p_perm = _make_provider(
            lambda _r, code=sc: httpx.Response(code, json={"error": "bad"})
        )
        res_p = await p_perm.send_email(_sample_request())
        assert res_p.outcome == "permanent_failure"
        assert res_p.error_code == f"HTTP_{sc}"
        assert secret_key not in (res_p.error_message or "")

    # 5. 408/429 -> transient_failure
    for sc in (408, 429):
        p_trans = _make_provider(lambda _r, code=sc: httpx.Response(code))
        res_t = await p_trans.send_email(_sample_request())
        assert res_t.outcome == "transient_failure"
        assert res_t.error_code == f"HTTP_{sc}"

    # 6. 5xx -> uncertain
    for sc in (500, 502, 503):
        p_5xx = _make_provider(lambda _r, code=sc: httpx.Response(code))
        res_5 = await p_5xx.send_email(_sample_request())
        assert res_5.outcome == "uncertain"

    # 7. Connection error & timeouts
    def _raise_connect_err(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused", request=req)

    def _raise_connect_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("Connect timed out", request=req)

    def _raise_read_timeout(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("Read timed out", request=req)

    assert (
        await _make_provider(_raise_connect_err).send_email(_sample_request())
    ).outcome == "transient_failure"
    assert (
        await _make_provider(_raise_connect_timeout).send_email(_sample_request())
    ).outcome == "transient_failure"
    assert (
        await _make_provider(_raise_read_timeout).send_email(_sample_request())
    ).outcome == "uncertain"
