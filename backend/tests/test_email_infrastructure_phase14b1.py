"""
RideFlow — M14B.1 Tests:
SMTP Email Provider, Configuration Validation, Safety Guards & Worker CLI Compatibility
"""

import smtplib
import socket
import uuid

import pytest

from app.core.config import Settings
from app.modules.notifications.email_provider import (
    EmailProvider,
    EmailRequestValidationError,
    EmailSafetyConfigurationError,
    EmailSendRequest,
    FakeEmailProvider,
    SmtpEmailProvider,
    build_email_provider,
)
from app.modules.notifications.email_worker import email_worker_cli_main
from app.modules.notifications.outbox_relay import relay_cli_main
from app.modules.notifications.retention_worker import retention_cli_main


def _sample_request(**overrides) -> EmailSendRequest:
    defaults = {
        "delivery_id": uuid.uuid4(),
        "notification_id": uuid.uuid4(),
        "recipient_email": "Passenger@Example.COM",
        "subject": "RideFlow Receipt",
        "body_text": "Your trip is complete. Fare: INR 150.00.",
        "from_address": "no-reply@rideflow.example.com",
        "idempotency_key": f"notif-email:{uuid.uuid4()}",
        "metadata": {"trip_id": "trip-123"},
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


class _FakeSmtpClient:
    """In-memory mock SMTP transport for deterministic unit testing."""

    def __init__(
        self,
        *,
        on_starttls=None,
        on_login=None,
        on_send=None,
    ) -> None:
        self.ehlo_calls = 0
        self.starttls_calls = 0
        self.login_args: tuple[str, str] | None = None
        self.sent_messages: list = []
        self.quit_calls = 0
        self.close_calls = 0
        self._on_starttls = on_starttls
        self._on_login = on_login
        self._on_send = on_send

    def ehlo(self) -> tuple[int, bytes]:
        self.ehlo_calls += 1
        return (250, b"ok")

    def starttls(self, context=None) -> tuple[int, bytes]:
        self.starttls_calls += 1
        if self._on_starttls is not None:
            self._on_starttls(context)
        return (220, b"Ready to start TLS")

    def login(self, user: str, password: str) -> tuple[int, bytes]:
        self.login_args = (user, password)
        if self._on_login is not None:
            self._on_login(user, password)
        return (235, b"Authentication successful")

    def send_message(self, msg) -> dict:
        if self._on_send is not None:
            self._on_send(msg)
        self.sent_messages.append(msg)
        return {}

    def quit(self) -> tuple[int, bytes]:
        self.quit_calls += 1
        return (221, b"Bye")

    def close(self) -> None:
        self.close_calls += 1


def test_smtp_configuration_validation_and_safety_guards() -> None:
    # Cannot enable both STARTTLS and SMTP_SSL
    with pytest.raises(ValueError, match="cannot both be True"):
        Settings(
            APP_ENV="development",
            NOTIFICATION_EMAIL_SMTP_USE_TLS=True,
            NOTIFICATION_EMAIL_SMTP_USE_SSL=True,
            _env_file=None,
        )

    # Port and timeout validation
    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_SMTP_PORT"):
        Settings(
            APP_ENV="development",
            NOTIFICATION_EMAIL_SMTP_PORT=70000,
            _env_file=None,
        )
    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_SMTP_TIMEOUT_SECONDS"):
        Settings(
            APP_ENV="development",
            NOTIFICATION_EMAIL_SMTP_TIMEOUT_SECONDS=0,
            _env_file=None,
        )

    # Username/password must be paired
    with pytest.raises(ValueError, match="must both be set together"):
        Settings(
            APP_ENV="development",
            NOTIFICATION_EMAIL_SMTP_USERNAME="mailer",
            NOTIFICATION_EMAIL_SMTP_PASSWORD="",
            _env_file=None,
        )

    # Production SMTP requires host and TLS/SSL
    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_SMTP_HOST"):
        Settings(
            **{
                **_prod_base_kwargs(),
                "NOTIFICATION_EMAIL_PROVIDER": "smtp",
            }
        )
    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_SMTP_USE_TLS"):
        Settings(
            **{
                **_prod_base_kwargs(),
                "NOTIFICATION_EMAIL_PROVIDER": "smtp",
                "NOTIFICATION_EMAIL_SMTP_HOST": "smtp.example.com",
                "NOTIFICATION_EMAIL_SMTP_USE_TLS": False,
                "NOTIFICATION_EMAIL_SMTP_USE_SSL": False,
            }
        )

    # Production SMTP still blocked by factory when NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=False
    prod_smtp_gated = Settings(
        **{
            **_prod_base_kwargs(),
            "NOTIFICATION_EMAIL_PROVIDER": "smtp",
            "NOTIFICATION_EMAIL_DELIVERY_ENABLED": True,
            "NOTIFICATION_EMAIL_SMTP_HOST": "smtp.example.com",
            "NOTIFICATION_EMAIL_SMTP_PORT": 587,
            "NOTIFICATION_EMAIL_SMTP_USE_TLS": True,
        }
    )
    with pytest.raises(EmailSafetyConfigurationError, match="M14"):
        build_email_provider(prod_smtp_gated)

    # Testing environment unconditionally blocks SMTP provider even if host is localhost
    testing_smtp = Settings(
        APP_ENV="testing",
        NOTIFICATION_EMAIL_PROVIDER="smtp",
        NOTIFICATION_EMAIL_DELIVERY_ENABLED=True,
        NOTIFICATION_EMAIL_SMTP_HOST="localhost",
        NOTIFICATION_EMAIL_SMTP_PORT=1025,
        NOTIFICATION_EMAIL_SMTP_USE_TLS=False,
        _env_file=None,
    )
    with pytest.raises(EmailSafetyConfigurationError, match="blocked"):
        build_email_provider(testing_smtp)

    # Development allows local Mailpit host when explicitly enabled
    dev_mailpit = Settings(
        APP_ENV="development",
        NOTIFICATION_EMAIL_PROVIDER="smtp",
        NOTIFICATION_EMAIL_DELIVERY_ENABLED=True,
        NOTIFICATION_EMAIL_SMTP_HOST="mailpit",
        NOTIFICATION_EMAIL_SMTP_PORT=1025,
        NOTIFICATION_EMAIL_SMTP_USE_TLS=False,
        _env_file=None,
    )
    mailpit_provider = build_email_provider(dev_mailpit)
    assert isinstance(mailpit_provider, SmtpEmailProvider)
    assert isinstance(mailpit_provider, EmailProvider)

    # Development blocks non-local SMTP host
    dev_remote_smtp = Settings(
        APP_ENV="development",
        NOTIFICATION_EMAIL_PROVIDER="smtp",
        NOTIFICATION_EMAIL_DELIVERY_ENABLED=True,
        NOTIFICATION_EMAIL_SMTP_HOST="smtp.gmail.com",
        NOTIFICATION_EMAIL_SMTP_PORT=587,
        NOTIFICATION_EMAIL_SMTP_USE_TLS=True,
        _env_file=None,
    )
    with pytest.raises(EmailSafetyConfigurationError, match="blocked"):
        build_email_provider(dev_remote_smtp)

    # Existing fake/disabled compatibility preserved
    dev_fake = Settings(
        APP_ENV="development",
        NOTIFICATION_EMAIL_DELIVERY_ENABLED=True,
        _env_file=None,
    )
    assert isinstance(build_email_provider(dev_fake), FakeEmailProvider)
    dev_disabled = Settings(
        APP_ENV="development",
        NOTIFICATION_EMAIL_PROVIDER="disabled",
        NOTIFICATION_EMAIL_DELIVERY_ENABLED=True,
        _env_file=None,
    )
    assert build_email_provider(dev_disabled) is None


@pytest.mark.asyncio
async def test_smtp_provider_success_starttls_ssl_and_mailpit() -> None:
    created_clients: list[tuple[str, int, float, bool, _FakeSmtpClient]] = []

    def _make_factory(client: _FakeSmtpClient):
        def _factory(host: str, port: int, *, timeout: float, use_ssl: bool, context):
            created_clients.append((host, port, timeout, use_ssl, client))
            return client

        return _factory

    # 1. Production STARTTLS with credentials
    tls_client = _FakeSmtpClient()
    tls_provider = SmtpEmailProvider(
        host="smtp.example.com",
        port=587,
        username="apikey",
        password="super-secret-smtp-password",
        use_tls=True,
        use_ssl=False,
        timeout_seconds=12.0,
        app_env="production",
        allow_real_sending=True,
        smtp_factory=_make_factory(tls_client),
    )
    res_tls = await tls_provider.send_email(_sample_request())
    assert res_tls.outcome == "sent"
    assert res_tls.provider_name == "smtp"
    assert res_tls.provider_message_id is not None
    assert tls_client.ehlo_calls == 2
    assert tls_client.starttls_calls == 1
    assert tls_client.login_args == ("apikey", "super-secret-smtp-password")
    assert len(tls_client.sent_messages) == 1
    assert tls_client.quit_calls == 1
    assert created_clients[-1][3] is False

    # 2. Staging SMTP_SSL
    ssl_client = _FakeSmtpClient()
    ssl_provider = SmtpEmailProvider(
        host="smtp.example.com",
        port=465,
        use_tls=False,
        use_ssl=True,
        app_env="staging",
        allow_real_sending=True,
        smtp_factory=_make_factory(ssl_client),
    )
    res_ssl = await ssl_provider.send_email(_sample_request())
    assert res_ssl.outcome == "sent"
    assert ssl_client.starttls_calls == 0
    assert ssl_client.login_args is None
    assert created_clients[-1][3] is True

    # 3. Local Mailpit in development (no TLS, no auth)
    mailpit_client = _FakeSmtpClient()
    mailpit_provider = SmtpEmailProvider(
        host="localhost",
        port=1025,
        use_tls=False,
        use_ssl=False,
        app_env="development",
        allow_real_sending=False,
        smtp_factory=_make_factory(mailpit_client),
    )
    res_mailpit = await mailpit_provider.send_email(_sample_request())
    assert res_mailpit.outcome == "sent"
    assert mailpit_client.starttls_calls == 0
    assert len(mailpit_client.sent_messages) == 1


@pytest.mark.asyncio
async def test_smtp_provider_error_classifications_and_safety_gate() -> None:
    secret_pw = "smtp-secret-never-leak"

    # 1. Safety gate blocks testing env before opening SMTP transport
    called = False

    def _never_open(*_args, **_kwargs):
        nonlocal called
        called = True
        return _FakeSmtpClient()

    blocked_provider = SmtpEmailProvider(
        host="localhost",
        port=1025,
        use_tls=False,
        app_env="testing",
        allow_real_sending=True,
        smtp_factory=_never_open,
    )
    with pytest.raises(EmailSafetyConfigurationError, match="testing"):
        await blocked_provider.send_email(_sample_request())
    assert called is False

    # 2. Authentication error -> permanent_failure, no secret leaked
    auth_client = _FakeSmtpClient(
        on_login=lambda _u, _p: (_ for _ in ()).throw(
            smtplib.SMTPAuthenticationError(535, b"5.7.8 Authentication credentials invalid")
        )
    )
    auth_provider = SmtpEmailProvider(
        host="smtp.example.com",
        port=587,
        username="user",
        password=secret_pw,
        use_tls=True,
        app_env="production",
        allow_real_sending=True,
        smtp_factory=lambda *a, **kw: auth_client,
    )
    res_auth = await auth_provider.send_email(_sample_request())
    assert res_auth.outcome == "permanent_failure"
    assert res_auth.error_code == "SMTP_AUTH_ERROR"
    assert secret_pw not in (res_auth.error_message or "")

    # 3. Connection timeout / connection refused -> transient_failure
    def _raise_connect_timeout(*_args, **_kwargs):
        raise socket.timeout("timed out")

    timeout_connect_provider = SmtpEmailProvider(
        host="smtp.example.com",
        port=587,
        use_tls=True,
        app_env="production",
        allow_real_sending=True,
        smtp_factory=_raise_connect_timeout,
    )
    res_conn_to = await timeout_connect_provider.send_email(_sample_request())
    assert res_conn_to.outcome == "transient_failure"
    assert res_conn_to.error_code == "SMTP_CONNECT_TIMEOUT"

    def _raise_connect_refused(*_args, **_kwargs):
        raise ConnectionRefusedError("connection refused")

    refused_provider = SmtpEmailProvider(
        host="smtp.example.com",
        port=587,
        use_tls=True,
        app_env="production",
        allow_real_sending=True,
        smtp_factory=_raise_connect_refused,
    )
    res_refused = await refused_provider.send_email(_sample_request())
    assert res_refused.outcome == "transient_failure"
    assert res_refused.error_code == "SMTP_CONNECT_ERROR"

    # 4. Timeout / disconnect during send_message -> uncertain
    uncertain_client = _FakeSmtpClient(
        on_send=lambda _m: (_ for _ in ()).throw(
            smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
        )
    )
    uncertain_provider = SmtpEmailProvider(
        host="smtp.example.com",
        port=587,
        use_tls=True,
        app_env="production",
        allow_real_sending=True,
        smtp_factory=lambda *a, **kw: uncertain_client,
    )
    res_uncertain = await uncertain_provider.send_email(_sample_request())
    assert res_uncertain.outcome == "uncertain"
    assert res_uncertain.error_code == "SMTP_UNCERTAIN_IO"

    # 5. Recipient refused 550 -> permanent_failure; 450 -> transient_failure
    refused_550 = _FakeSmtpClient(
        on_send=lambda _m: (_ for _ in ()).throw(
            smtplib.SMTPRecipientsRefused({"bad@example.com": (550, b"User unknown")})
        )
    )
    p_550 = SmtpEmailProvider(
        host="smtp.example.com",
        port=587,
        use_tls=True,
        app_env="production",
        allow_real_sending=True,
        smtp_factory=lambda *a, **kw: refused_550,
    )
    assert (await p_550.send_email(_sample_request())).outcome == "permanent_failure"

    refused_450 = _FakeSmtpClient(
        on_send=lambda _m: (_ for _ in ()).throw(
            smtplib.SMTPRecipientsRefused({"temp@example.com": (450, b"Try again later")})
        )
    )
    p_450 = SmtpEmailProvider(
        host="smtp.example.com",
        port=587,
        use_tls=True,
        app_env="production",
        allow_real_sending=True,
        smtp_factory=lambda *a, **kw: refused_450,
    )
    assert (await p_450.send_email(_sample_request())).outcome == "transient_failure"


@pytest.mark.asyncio
async def test_smtp_header_injection_rejected() -> None:
    with pytest.raises(EmailRequestValidationError, match="CR, LF"):
        _sample_request(subject="Receipt\r\nBcc: attacker@evil.com")

    with pytest.raises(EmailRequestValidationError, match="CR, LF"):
        _sample_request(subject="Receipt\nInjected: yes")

    # Also verify SmtpEmailProvider._build_mime_message rejects mutated/crafted objects
    provider = SmtpEmailProvider(
        host="localhost",
        port=1025,
        use_tls=False,
        app_env="development",
        allow_real_sending=False,
        smtp_factory=lambda *a, **kw: _FakeSmtpClient(),
    )
    req = _sample_request()
    object.__setattr__(req, "subject", "Tampered\r\nX-Evil: 1")
    with pytest.raises(EmailRequestValidationError, match="CR, LF"):
        await provider.send_email(req)


def test_worker_clis_dry_run_compatibility(capsys: pytest.CaptureFixture[str]) -> None:
    assert email_worker_cli_main(["--once", "--dry-run", "--batch-size", "5"]) == 0
    assert relay_cli_main(["--once", "--dry-run", "--batch-size", "5"]) == 0
    assert retention_cli_main(["--once", "--dry-run", "--batch-size", "5"]) == 0
    captured = capsys.readouterr().out
    assert '"dry_run": true' in captured
