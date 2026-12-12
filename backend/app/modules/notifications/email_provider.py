"""
RideFlow — Provider-Neutral Email Abstraction, FakeEmailProvider & HttpEmailProvider
(Milestone 11, Checkpoint 11E.1)

Important Safety Policy:
- Real email sending is deferred to Milestone 14.
- `HttpEmailProvider` enforces an independent pre-request safety gate requiring
  `allow_real_sending=True` AND a non-dev/non-test environment (`staging`/`production`).
- Development and automated testing must use `FakeEmailProvider` (zero external network I/O).
"""

import asyncio
from dataclasses import dataclass, field
import logging
from typing import Any, Literal, Protocol, runtime_checkable
from urllib.parse import urlparse
import uuid

from email_validator import EmailNotValidError, validate_email
import httpx

from app.core.config import Settings
from app.modules.notifications.templates import sanitize_notification_data

logger = logging.getLogger(__name__)

EmailOutcome = Literal["sent", "transient_failure", "permanent_failure", "uncertain"]

_ALLOWED_REAL_SEND_ENVS = frozenset({"staging", "production"})
_FAKE_ALLOWED_ENVS = frozenset({"development", "test", "testing"})


class EmailProviderError(Exception):
    """Base exception for email provider configuration and validation errors."""


class EmailSafetyConfigurationError(EmailProviderError):
    """Raised when unsafe or M14-gated email configuration is requested."""


class EmailRequestValidationError(EmailProviderError):
    """Raised when an EmailSendRequest has missing or malformed fields."""


def _sanitize_error_message(raw: str | None) -> str | None:
    if raw is None:
        return None
    cleaned = " ".join(str(raw).split())
    return cleaned[:500] if cleaned else None


@dataclass(frozen=True, slots=True)
class EmailSendRequest:
    """Immutable, validated email dispatch request."""

    delivery_id: uuid.UUID
    notification_id: uuid.UUID
    recipient_email: str
    subject: str
    body_text: str
    from_address: str
    idempotency_key: str
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.delivery_id, uuid.UUID):
            raise EmailRequestValidationError("delivery_id must be a UUID.")
        if not isinstance(self.notification_id, uuid.UUID):
            raise EmailRequestValidationError("notification_id must be a UUID.")

        try:
            validated_recipient = validate_email(
                (self.recipient_email or "").strip(),
                check_deliverability=False,
            )
            object.__setattr__(
                self, "recipient_email", validated_recipient.normalized.lower()
            )
        except EmailNotValidError as exc:
            raise EmailRequestValidationError(
                f"Invalid recipient_email: {exc}"
            ) from exc

        try:
            validated_from = validate_email(
                (self.from_address or "").strip(),
                check_deliverability=False,
            )
            object.__setattr__(
                self, "from_address", validated_from.normalized.lower()
            )
        except EmailNotValidError as exc:
            raise EmailRequestValidationError(f"Invalid from_address: {exc}") from exc

        subject_clean = (self.subject or "").strip()
        if not subject_clean or len(subject_clean) > 200:
            raise EmailRequestValidationError(
                "subject must be 1 to 200 non-whitespace characters."
            )
        object.__setattr__(self, "subject", subject_clean)

        body_clean = (self.body_text or "").strip()
        if not body_clean:
            raise EmailRequestValidationError("body_text must not be empty.")
        object.__setattr__(self, "body_text", body_clean)

        idem_clean = (self.idempotency_key or "").strip()
        if not idem_clean or len(idem_clean) > 160:
            raise EmailRequestValidationError(
                "idempotency_key must be 1 to 160 non-whitespace characters."
            )
        object.__setattr__(self, "idempotency_key", idem_clean)

        object.__setattr__(
            self,
            "metadata",
            sanitize_notification_data(dict(self.metadata or {})),
        )


@dataclass(frozen=True, slots=True)
class EmailSendResult:
    """Structured outcome returned by an EmailProvider."""

    outcome: EmailOutcome
    provider_name: str
    provider_message_id: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    supports_idempotency: bool = False

    def __post_init__(self) -> None:
        if self.outcome not in {
            "sent",
            "transient_failure",
            "permanent_failure",
            "uncertain",
        }:
            raise ValueError(f"Invalid EmailOutcome: {self.outcome!r}")
        object.__setattr__(
            self,
            "error_message",
            _sanitize_error_message(self.error_message),
        )


@runtime_checkable
class EmailProvider(Protocol):
    """Provider-neutral async email delivery interface."""

    provider_name: str
    supports_idempotency: bool

    async def send_email(self, request: EmailSendRequest) -> EmailSendResult:
        """Attempt to send `request` and return a classified `EmailSendResult`."""
        ...


@dataclass(frozen=True, slots=True)
class CapturedEmail:
    """In-memory record captured by FakeEmailProvider for test assertions."""

    delivery_id: uuid.UUID
    notification_id: uuid.UUID
    recipient_email: str
    from_address: str
    subject: str
    body_text: str
    idempotency_key: str
    metadata: dict[str, Any]
    outcome: EmailOutcome
    provider_message_id: str | None


class FakeEmailProvider:
    """
    Zero-network fake email provider for development and automated testing.

    Captures messages safely under an `asyncio.Lock` and supports deterministic
    success, transient, permanent, and uncertain outcome simulations.
    """

    provider_name: str = "fake"

    def __init__(
        self,
        *,
        default_outcome: EmailOutcome = "sent",
        supports_idempotency: bool = False,
    ) -> None:
        self.default_outcome: EmailOutcome = default_outcome
        self.supports_idempotency: bool = supports_idempotency
        self._lock = asyncio.Lock()
        self._captured: list[CapturedEmail] = []
        self._queued_outcomes: list[EmailOutcome] = []

    def set_next_outcomes(self, outcomes: list[EmailOutcome]) -> None:
        """Queue deterministic outcomes to be consumed FIFO by `send_email`."""
        self._queued_outcomes.extend(outcomes)

    def clear(self) -> None:
        """Reset captured messages and queued outcomes for test isolation."""
        self._captured.clear()
        self._queued_outcomes.clear()

    @property
    def captured_messages(self) -> list[CapturedEmail]:
        """Return a shallow copy of captured email records."""
        return list(self._captured)

    async def send_email(self, request: EmailSendRequest) -> EmailSendResult:
        async with self._lock:
            outcome = (
                self._queued_outcomes.pop(0)
                if self._queued_outcomes
                else self.default_outcome
            )
            msg_id = (
                f"fake-email-{uuid.uuid4().hex[:12]}" if outcome == "sent" else None
            )
            self._captured.append(
                CapturedEmail(
                    delivery_id=request.delivery_id,
                    notification_id=request.notification_id,
                    recipient_email=request.recipient_email,
                    from_address=request.from_address,
                    subject=request.subject,
                    body_text=request.body_text,
                    idempotency_key=request.idempotency_key,
                    metadata=dict(request.metadata),
                    outcome=outcome,
                    provider_message_id=msg_id,
                )
            )

        logger.debug(
            "FakeEmailProvider captured delivery_id=%s outcome=%s",
            request.delivery_id,
            outcome,
        )

        if outcome == "sent":
            return EmailSendResult(
                outcome="sent",
                provider_name=self.provider_name,
                provider_message_id=msg_id,
                supports_idempotency=self.supports_idempotency,
            )
        if outcome == "transient_failure":
            return EmailSendResult(
                outcome="transient_failure",
                provider_name=self.provider_name,
                error_code="FAKE_TRANSIENT",
                error_message="Simulated transient email failure.",
                supports_idempotency=self.supports_idempotency,
            )
        if outcome == "permanent_failure":
            return EmailSendResult(
                outcome="permanent_failure",
                provider_name=self.provider_name,
                error_code="FAKE_PERMANENT",
                error_message="Simulated permanent email rejection.",
                supports_idempotency=self.supports_idempotency,
            )
        return EmailSendResult(
            outcome="uncertain",
            provider_name=self.provider_name,
            error_code="FAKE_UNCERTAIN",
            error_message="Simulated uncertain email outcome.",
            supports_idempotency=self.supports_idempotency,
        )


class HttpEmailProvider:
    """
    Generic HTTP API email provider adapter (real sending gated until M14).

    Enforces an explicit M14 safety check immediately before any network call:
    real sending is blocked in `development`/`test`/`testing` environments and
    whenever `allow_real_sending` is False.
    """

    provider_name: str = "http"

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        connect_timeout_seconds: float = 5.0,
        read_timeout_seconds: float = 10.0,
        supports_idempotency: bool = False,
        app_env: str = "production",
        allow_real_sending: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        parsed = urlparse((base_url or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise EmailSafetyConfigurationError(
                "HttpEmailProvider requires a valid http/https base_url."
            )
        if not (api_key or "").strip():
            raise EmailSafetyConfigurationError(
                "HttpEmailProvider requires a non-empty api_key."
            )

        self._base_url = base_url.strip().rstrip("/")
        self._api_key = api_key.strip()
        self._timeout = httpx.Timeout(
            connect=connect_timeout_seconds,
            read=read_timeout_seconds,
            write=read_timeout_seconds,
            pool=connect_timeout_seconds,
        )
        self.supports_idempotency = supports_idempotency
        self._app_env = app_env.strip().lower()
        self._allow_real_sending = allow_real_sending
        self._transport = transport

    def _assert_real_sending_allowed(self) -> None:
        if self._app_env not in _ALLOWED_REAL_SEND_ENVS:
            raise EmailSafetyConfigurationError(
                f"Real email sending is blocked in '{self._app_env}' environment (allowed only in staging/production)."
            )
        if not self._allow_real_sending:
            raise EmailSafetyConfigurationError(
                "Real email sending is disabled (NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=False; deferred to M14)."
            )

    async def send_email(self, request: EmailSendRequest) -> EmailSendResult:
        self._assert_real_sending_allowed()

        headers: dict[str, str] = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        if self.supports_idempotency:
            headers["Idempotency-Key"] = request.idempotency_key

        payload = {
            "from": request.from_address,
            "to": [request.recipient_email],
            "subject": request.subject,
            "text": request.body_text,
            "metadata": request.metadata,
        }

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    self._base_url,
                    headers=headers,
                    json=payload,
                )
        except httpx.ConnectTimeout:
            return EmailSendResult(
                outcome="transient_failure",
                provider_name=self.provider_name,
                error_code="HTTP_CONNECT_TIMEOUT",
                error_message="Email provider connection timed out before transmission.",
                supports_idempotency=self.supports_idempotency,
            )
        except httpx.ConnectError:
            return EmailSendResult(
                outcome="transient_failure",
                provider_name=self.provider_name,
                error_code="HTTP_CONNECT_ERROR",
                error_message="Email provider connection failed before transmission.",
                supports_idempotency=self.supports_idempotency,
            )
        except (httpx.TimeoutException, httpx.NetworkError) as exc:
            return EmailSendResult(
                outcome="uncertain",
                provider_name=self.provider_name,
                error_code="HTTP_UNCERTAIN_IO",
                error_message=f"Ambiguous email transport failure: {type(exc).__name__}",
                supports_idempotency=self.supports_idempotency,
            )
        except httpx.HTTPError as exc:
            return EmailSendResult(
                outcome="uncertain",
                provider_name=self.provider_name,
                error_code="HTTP_TRANSPORT_ERROR",
                error_message=f"HTTP email client error: {type(exc).__name__}",
                supports_idempotency=self.supports_idempotency,
            )

        status_code = response.status_code
        if 200 <= status_code < 300:
            try:
                body = response.json()
            except ValueError:
                return EmailSendResult(
                    outcome="uncertain",
                    provider_name=self.provider_name,
                    error_code="HTTP_MALFORMED_2XX",
                    error_message=f"Provider returned non-JSON {status_code} response.",
                    supports_idempotency=self.supports_idempotency,
                )
            if not isinstance(body, dict):
                return EmailSendResult(
                    outcome="uncertain",
                    provider_name=self.provider_name,
                    error_code="HTTP_MALFORMED_2XX",
                    error_message=f"Provider returned non-object {status_code} JSON.",
                    supports_idempotency=self.supports_idempotency,
                )
            raw_msg_id = body.get("id") or body.get("message_id")
            if not isinstance(raw_msg_id, str) or not raw_msg_id.strip():
                return EmailSendResult(
                    outcome="uncertain",
                    provider_name=self.provider_name,
                    error_code="HTTP_MISSING_MESSAGE_ID",
                    error_message=f"Provider {status_code} response missing message ID.",
                    supports_idempotency=self.supports_idempotency,
                )
            return EmailSendResult(
                outcome="sent",
                provider_name=self.provider_name,
                provider_message_id=raw_msg_id.strip()[:160],
                supports_idempotency=self.supports_idempotency,
            )

        if status_code in {408, 429}:
            return EmailSendResult(
                outcome="transient_failure",
                provider_name=self.provider_name,
                error_code=f"HTTP_{status_code}",
                error_message=f"Provider temporarily rejected request with status {status_code}.",
                supports_idempotency=self.supports_idempotency,
            )

        if 400 <= status_code < 500:
            return EmailSendResult(
                outcome="permanent_failure",
                provider_name=self.provider_name,
                error_code=f"HTTP_{status_code}",
                error_message=f"Provider rejected email request with status {status_code}.",
                supports_idempotency=self.supports_idempotency,
            )

        return EmailSendResult(
            outcome="uncertain",
            provider_name=self.provider_name,
            error_code=f"HTTP_{status_code}",
            error_message=f"Provider returned ambiguous status {status_code}.",
            supports_idempotency=self.supports_idempotency,
        )


def build_email_provider(cfg: Settings) -> EmailProvider | None:
    """
    Construct the configured `EmailProvider` or return `None` when disabled.

    Distinction:
    - `NOTIFICATION_EMAIL_DELIVERY_ENABLED=False`: Global kill switch -> returns `None`.
    - `NOTIFICATION_EMAIL_PROVIDER="disabled"`: Provider explicitly disabled -> returns `None`.
    - `NOTIFICATION_EMAIL_PROVIDER="fake"`: Returns `FakeEmailProvider` (dev/test only).
    - `NOTIFICATION_EMAIL_PROVIDER="http"`: Returns `HttpEmailProvider` only when
      `NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=True` and `APP_ENV` is not dev/test.
    """
    if not cfg.NOTIFICATION_EMAIL_DELIVERY_ENABLED:
        return None

    provider = (cfg.NOTIFICATION_EMAIL_PROVIDER or "disabled").strip().lower()
    if provider == "disabled":
        return None

    env_lower = cfg.APP_ENV.strip().lower()
    if provider == "fake":
        if env_lower not in _FAKE_ALLOWED_ENVS or not cfg.NOTIFICATION_FAKE_EMAIL_ENABLED:
            raise EmailSafetyConfigurationError(
                "FakeEmailProvider is only permitted in development/testing with NOTIFICATION_FAKE_EMAIL_ENABLED=True."
            )
        return FakeEmailProvider(
            supports_idempotency=cfg.NOTIFICATION_EMAIL_SUPPORTS_IDEMPOTENCY
        )

    if provider == "http":
        if env_lower not in _ALLOWED_REAL_SEND_ENVS or not cfg.NOTIFICATION_EMAIL_ALLOW_REAL_SENDING:
            raise EmailSafetyConfigurationError(
                "HttpEmailProvider is blocked until M14 sets NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=True in staging/production."
            )
        return HttpEmailProvider(
            base_url=cfg.NOTIFICATION_EMAIL_BASE_URL,
            api_key=cfg.NOTIFICATION_EMAIL_API_KEY,
            connect_timeout_seconds=cfg.NOTIFICATION_EMAIL_CONNECT_TIMEOUT_SECONDS,
            read_timeout_seconds=cfg.NOTIFICATION_EMAIL_READ_TIMEOUT_SECONDS,
            supports_idempotency=cfg.NOTIFICATION_EMAIL_SUPPORTS_IDEMPOTENCY,
            app_env=cfg.APP_ENV,
            allow_real_sending=cfg.NOTIFICATION_EMAIL_ALLOW_REAL_SENDING,
        )

    raise EmailSafetyConfigurationError(
        f"Unsupported NOTIFICATION_EMAIL_PROVIDER: {provider!r}"
    )
