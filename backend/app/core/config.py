"""
RideFlow — Application Configuration

All settings are read from environment variables (or a .env file at the
backend root). Pydantic-settings validates types at startup, so a missing
required variable raises a clear error immediately rather than deep in a
request handler.
"""

from decimal import Decimal
from urllib.parse import urlparse
from pydantic import computed_field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_UNSAFE_SECRET_KEYS = frozenset(
    {
        "change-me-before-production",
        "change-me-to-a-long-random-string-before-production",
        "dev-secret-key-replace-before-production",
    }
)


_LOCAL_TEST_DB_HOSTS = frozenset(
    {"localhost", "127.0.0.1", "::1", "postgres", "rideflow_postgres"}
)


def validate_test_database_url(
    url: str | None,
    *,
    dev_url: str | None = None,
) -> str:
    """
    Strictly validate that a test database URL is explicitly configured,
    targets a local dedicated test database (e.g. `rideflow_test`), and never
    points to development, staging, or production databases.
    """
    if not url or not url.strip():
        raise ValueError(
            "TEST_DATABASE_URL must be explicitly set for test execution; "
            "falling back to DATABASE_URL is forbidden."
        )
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if not parsed.scheme.startswith("postgresql"):
        raise ValueError("TEST_DATABASE_URL must use a PostgreSQL scheme.")
    host = (parsed.hostname or "").strip().lower()
    if host not in _LOCAL_TEST_DB_HOSTS:
        raise ValueError(
            f"TEST_DATABASE_URL host '{host}' is not an allowed local test host; "
            "remote/staging/production hosts are rejected."
        )
    db_name = parsed.path.lstrip("/")
    if not db_name or not db_name.endswith("_test") or db_name in {
        "rideflow",
        "prod",
        "production",
        "staging",
    }:
        raise ValueError(
            f"TEST_DATABASE_URL database '{db_name}' must be a dedicated '*_test' "
            "database (expected 'rideflow_test')."
        )
    if dev_url:
        dev_db = urlparse(dev_url.strip()).path.lstrip("/")
        if db_name == dev_db:
            raise ValueError(
                f"TEST_DATABASE_URL database '{db_name}' cannot match development DATABASE_URL."
            )
    return cleaned


class Settings(BaseSettings):
    # --- Application metadata ---
    APP_TITLE: str = "RideFlow API"
    APP_VERSION: str = "0.1.0"
    APP_ENV: str = "development"      # development | staging | production
    DEBUG: bool = True

    # --- API ---
    API_V1_PREFIX: str = "/api/v1"

    # --- Security & JWT (Milestone 4 / Milestone 14B.2 & 14B.3) ---
    SECRET_KEY: str = "change-me-before-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "rideflow"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    AUTH_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES: int = 30
    AUTH_EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 hours
    AUTH_TOKEN_RESEND_COOLDOWN_SECONDS: int = 60
    AUTH_REQUIRE_EMAIL_VERIFICATION: bool = False
    FRONTEND_BASE_URL: str = "http://localhost:5173"

    # --- Database Settings (Milestone 3) ---
    # Default uses the placeholder credentials from .env.example.
    # Real credentials should be supplied via .env or environment variables.
    DATABASE_URL: str = (
        "postgresql+asyncpg://rideflow_user:change-me-strong-password@localhost:5436/rideflow"
    )
    DATABASE_URL_SYNC: str = (
        "postgresql://rideflow_user:change-me-strong-password@localhost:5436/rideflow"
    )
    TEST_DATABASE_URL: str | None = None
    TEST_DATABASE_URL_SYNC: str | None = None
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30
    DB_ECHO: bool = False

    # --- Redis (populated in infrastructure milestone) ---
    REDIS_URL: str = "redis://:@localhost:6380/0"

    # --- CORS (Milestone 12) ---
    ALLOWED_ORIGINS: str = ""
    CORS_ALLOW_CREDENTIALS: bool = False

    # --- Security Hardening, Trusted Hosts & Rate Limiting (Milestone 14A) ---
    ALLOWED_HOSTS: str = "localhost,127.0.0.1"
    TRUSTED_PROXY_IPS: str = "127.0.0.1,::1"
    LOG_FORMAT: str = "text"  # "text" | "json"
    RATE_LIMIT_ENABLED: bool | None = None
    RATE_LIMIT_AUTH_LOGIN_LIMIT: int = 10
    RATE_LIMIT_AUTH_LOGIN_WINDOW_SECONDS: int = 60
    RATE_LIMIT_AUTH_REGISTER_LIMIT: int = 5
    RATE_LIMIT_AUTH_REGISTER_WINDOW_SECONDS: int = 60
    RATE_LIMIT_AUTH_REFRESH_LIMIT: int = 20
    RATE_LIMIT_AUTH_REFRESH_WINDOW_SECONDS: int = 60
    RATE_LIMIT_AUTH_FORGOT_PASSWORD_LIMIT: int = 5
    RATE_LIMIT_AUTH_FORGOT_PASSWORD_WINDOW_SECONDS: int = 300
    RATE_LIMIT_AUTH_FORGOT_PASSWORD_IP_LIMIT: int = 20
    RATE_LIMIT_AUTH_FORGOT_PASSWORD_IP_WINDOW_SECONDS: int = 300
    RATE_LIMIT_AUTH_RESET_PASSWORD_LIMIT: int = 10
    RATE_LIMIT_AUTH_RESET_PASSWORD_WINDOW_SECONDS: int = 300
    RATE_LIMIT_AUTH_CHANGE_PASSWORD_LIMIT: int = 5
    RATE_LIMIT_AUTH_CHANGE_PASSWORD_WINDOW_SECONDS: int = 300
    RATE_LIMIT_AUTH_VERIFY_EMAIL_LIMIT: int = 10
    RATE_LIMIT_AUTH_VERIFY_EMAIL_WINDOW_SECONDS: int = 300
    RATE_LIMIT_AUTH_RESEND_VERIFICATION_LIMIT: int = 5
    RATE_LIMIT_AUTH_RESEND_VERIFICATION_WINDOW_SECONDS: int = 300
    RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_LIMIT: int = 20
    RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_WINDOW_SECONDS: int = 300
    RATE_LIMIT_WS_TICKET_LIMIT: int = 30
    RATE_LIMIT_WS_TICKET_WINDOW_SECONDS: int = 60
    RATE_LIMIT_FARE_ESTIMATE_LIMIT: int = 30
    RATE_LIMIT_FARE_ESTIMATE_WINDOW_SECONDS: int = 60
    RATE_LIMIT_WEBHOOK_LIMIT: int = 120
    RATE_LIMIT_WEBHOOK_WINDOW_SECONDS: int = 60
    RATE_LIMIT_KYC_UPLOAD_LIMIT: int = 10
    RATE_LIMIT_KYC_UPLOAD_WINDOW_SECONDS: int = 60
    RATE_LIMIT_NOTIF_MARK_READ_LIMIT: int = 60
    RATE_LIMIT_NOTIF_MARK_READ_WINDOW_SECONDS: int = 60
    RATE_LIMIT_NOTIF_MARK_ALL_READ_LIMIT: int = 10
    RATE_LIMIT_NOTIF_MARK_ALL_READ_WINDOW_SECONDS: int = 60
    RATE_LIMIT_NOTIF_PREFERENCES_LIMIT: int = 20
    RATE_LIMIT_NOTIF_PREFERENCES_WINDOW_SECONDS: int = 60
    RATE_LIMIT_ADMIN_NOTIF_ACTION_LIMIT: int = 30
    RATE_LIMIT_ADMIN_NOTIF_ACTION_WINDOW_SECONDS: int = 60

    # --- KYC Document Storage (Milestone 16) ---
    KYC_STORAGE_PROVIDER: str = "local"
    KYC_LOCAL_STORAGE_DIR: str = "var/private_kyc_storage"
    KYC_MAX_FILE_SIZE_BYTES: int = 5 * 1024 * 1024  # 5 MB

    # --- Ride Booking (Milestone 6) ---
    RIDE_REQUEST_TTL_MINUTES: int = 15
    RIDE_MIN_DISTANCE_METERS: float = 25.0
    RIDE_MAX_DISTANCE_METERS: float = 200_000.0

    # --- Driver Dispatch & Matching (Milestone 7 & M14C.3) ---
    DISPATCH_SEARCH_RADIUS_METERS: float = 5000.0
    DISPATCH_LOCATION_MAX_AGE_MINUTES: int = 10
    DISPATCH_MAX_CANDIDATES: int = 10
    DISPATCH_OFFER_TTL_SECONDS: int = 30
    # Fixed database-enforced maximum is 5 (ck_ride_dispatch_attempts_attempt_number_range)
    DISPATCH_MAX_CANDIDATE_ATTEMPTS: int = 5
    DISPATCH_EXPIRY_WORKER_POLL_INTERVAL_SECONDS: float = 2.0
    DISPATCH_EXPIRY_WORKER_BATCH_SIZE: int = 25

    # --- GPS Tracking (Milestone 9) ---
    TRACKING_REDIS_TTL_SECONDS: int = 120
    TRACKING_STALE_THRESHOLD_SECONDS: int = 30
    TRACKING_WS_TICKET_TTL_SECONDS: int = 30
    TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS: float = 25.0
    TRACKING_WS_HEARTBEAT_TIMEOUT_SECONDS: float = 10.0
    TRACKING_MAX_ACCURACY_METERS: float = 200.0
    TRACKING_MAX_AGE_SECONDS: int = 60
    TRACKING_MAX_FUTURE_SKEW_SECONDS: int = 10
    TRACKING_MAX_PLAUSIBLE_SPEED_MPS: float = 60.0
    TRACKING_DUPLICATE_DISTANCE_METERS: float = 1.0
    TRACKING_DB_SYNC_INTERVAL_SECONDS: int = 10
    TRACKING_HISTORY_SAMPLE_SECONDS: int = 15
    TRACKING_HISTORY_SAMPLE_METERS: float = 50.0
    TRACKING_HISTORY_RETENTION_DAYS: int = 30
    TRACKING_HISTORY_PURGE_BATCH_SIZE: int = 1000

    # --- Fare Engine & Pricing Configuration (Milestone 10, Phase 1) ---
    FARE_CURRENCY: str = "INR"
    FARE_QUOTE_TTL_MINUTES: int = 15
    FARE_ESTIMATED_AVERAGE_SPEED_MPS: float = 8.33
    FARE_MIN_WAYPOINTS_FOR_ROUTE_DISTANCE: int = 2
    FARE_PLATFORM_FEE_PAISE: int = 1500
    FARE_DEFAULT_SURGE_MULTIPLIER: Decimal = Decimal("1.00")

    FARE_STANDARD_BASE_PAISE: int = 4000
    FARE_STANDARD_PER_KM_PAISE: int = 1200
    FARE_STANDARD_PER_MIN_PAISE: int = 150
    FARE_STANDARD_MIN_FARE_PAISE: int = 6000

    FARE_PREMIUM_BASE_PAISE: int = 7000
    FARE_PREMIUM_PER_KM_PAISE: int = 1800
    FARE_PREMIUM_PER_MIN_PAISE: int = 250
    FARE_PREMIUM_MIN_FARE_PAISE: int = 10000

    FARE_XL_BASE_PAISE: int = 9000
    FARE_XL_PER_KM_PAISE: int = 2200
    FARE_XL_PER_MIN_PAISE: int = 300
    FARE_XL_MIN_FARE_PAISE: int = 13000

    # --- Payments & Gateway Configuration (Milestone 10, Phase 2) ---
    PAYMENT_PROVIDER: str = "fake"  # "fake" | "razorpay"
    PAYMENT_FAKE_GATEWAY_ENABLED: bool | None = None
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    RAZORPAY_BASE_URL: str = "https://api.razorpay.com/v1"
    PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS: float = 5.0
    PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS: float = 10.0

    # --- Payment Verification, Webhooks & Reconciliation (Milestone 10, Phase 3) ---
    PAYMENT_RECONCILE_MIN_AGE_SECONDS: int = 120
    PAYMENT_RECONCILE_MAX_ATTEMPTS: int = 10
    PAYMENT_RECONCILE_BATCH_SIZE: int = 50
    PAYMENT_RECONCILE_LEASE_TTL_SECONDS: int = 60
    PAYMENT_WEBHOOK_MAX_ATTEMPTS: int = 10
    PAYMENT_WEBHOOK_BATCH_SIZE: int = 50
    PAYMENT_WEBHOOK_LEASE_TTL_SECONDS: int = 30
    PAYMENT_WEBHOOK_MAX_BODY_BYTES: int = 1_048_576

    # --- Refunds & Cancellation Charges (Milestone 10, Phase 4 / Approved M14D.2) ---
    PAYMENT_REFUND_MIN_AGE_SECONDS: int = 60
    PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS: int = 60
    PAYMENT_REFUND_RECONCILE_MAX_ATTEMPTS: int = 10
    PAYMENT_REFUND_RECONCILE_BATCH_SIZE: int = 50
    PAYMENT_REFUND_RECONCILE_LEASE_TTL_SECONDS: int = 60

    # APPROVED (M14D.2): 120s grace period; ₹50 / ₹80 / ₹100 cancellation fees.
    FARE_CANCEL_GRACE_SECONDS: int = 120
    FARE_STANDARD_CANCEL_FEE_PAISE: int = 5000
    FARE_PREMIUM_CANCEL_FEE_PAISE: int = 8000
    FARE_XL_CANCEL_FEE_PAISE: int = 10000

    # --- Driver Earnings Ledger & Payouts (Milestone 10, Phase 5 / M14D.2) ---
    # APPROVED (M14D.2): 20.00% platform commission (2000 bps).
    DRIVER_COMMISSION_BPS: int = 2000
    PAYOUT_CURRENCY: str = "INR"
    # PROVISIONAL / PENDING: Payout minimum (₹100) and cash-deficit threshold (₹1000)
    # remain under policy review; request_payout strictly rejects any deficit (> 0),
    # and cash-deficit dispatch gating is NOT enforced (FIN-008).
    PAYOUT_MIN_AMOUNT_PAISE: int = 10000
    PAYOUT_MAX_CASH_DEFICIT_PAISE: int = 100000
    PAYOUT_REQUIRE_ADMIN_APPROVAL: bool = True
    PAYOUT_PROVIDER: str | None = None  # None -> "fake" in dev/test, "disabled" in prod/staging
    PAYOUT_FAKE_GATEWAY_ENABLED: bool | None = None
    PAYOUT_RECONCILE_MIN_AGE_SECONDS: int = 60
    PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS: int = 60
    PAYOUT_RECONCILE_MAX_ATTEMPTS: int = 10
    PAYOUT_RECONCILE_BATCH_SIZE: int = 50
    PAYOUT_RECONCILE_LEASE_TTL_SECONDS: int = 60

    # --- Financial Reconciliation & Audit Hardening (Milestone 10, Phase 6) ---
    FIN_RECONCILE_DEFAULT_LOOKBACK_HOURS: int = 168
    FIN_RECONCILE_DEFAULT_BATCH_SIZE: int = 200
    FIN_RECONCILE_GRACE_SECONDS: int = 300
    FIN_RECONCILE_WORKER_ENABLED: bool = True
    FIN_RECONCILE_POLL_INTERVAL_SECONDS: float = 60.0
    FIN_RECONCILE_AUDIT_INTERVAL_SECONDS: float = 300.0
    FIN_RECONCILE_WORKER_LOCK_TTL_SECONDS: int = 120

    # --- Notifications System (Milestone 11 / Milestone 14B.1 SMTP) ---
    NOTIFICATION_EMAIL_PROVIDER: str | None = None  # None -> "fake" in dev/test, "disabled" in prod/staging
    NOTIFICATION_FAKE_EMAIL_ENABLED: bool | None = None
    NOTIFICATION_EMAIL_DELIVERY_ENABLED: bool = False  # Global kill switch; worker skips when False
    NOTIFICATION_EMAIL_ALLOW_REAL_SENDING: bool = False  # Explicit M14 activation gate
    NOTIFICATION_EMAIL_BASE_URL: str = ""
    NOTIFICATION_EMAIL_API_KEY: str = ""
    NOTIFICATION_EMAIL_SMTP_HOST: str = ""
    NOTIFICATION_EMAIL_SMTP_PORT: int = 587
    NOTIFICATION_EMAIL_SMTP_USERNAME: str = ""
    NOTIFICATION_EMAIL_SMTP_PASSWORD: str = ""
    NOTIFICATION_EMAIL_SMTP_USE_TLS: bool = True
    NOTIFICATION_EMAIL_SMTP_USE_SSL: bool = False
    NOTIFICATION_EMAIL_SMTP_TIMEOUT_SECONDS: float = 10.0
    NOTIFICATION_EMAIL_FROM_ADDRESS: str = "no-reply@rideflow.example.com"
    NOTIFICATION_EMAIL_CONNECT_TIMEOUT_SECONDS: float = 5.0
    NOTIFICATION_EMAIL_READ_TIMEOUT_SECONDS: float = 10.0
    NOTIFICATION_EMAIL_SUPPORTS_IDEMPOTENCY: bool = False
    NOTIFICATION_EMAIL_MAX_ATTEMPTS: int = 6
    NOTIFICATION_EMAIL_RETRY_BASE_SECONDS: int = 5
    NOTIFICATION_EMAIL_RETRY_MAX_SECONDS: int = 300
    NOTIFICATION_WS_OUTBOX_MAX_ATTEMPTS: int = 6
    NOTIFICATION_WS_OUTBOX_RETRY_BASE_SECONDS: int = 5
    NOTIFICATION_WS_OUTBOX_RETRY_MAX_SECONDS: int = 300
    NOTIFICATION_WORKER_BATCH_SIZE: int = 50
    NOTIFICATION_WORKER_LEASE_TTL_SECONDS: int = 60
    NOTIFICATION_RETENTION_DAYS: int = 90
    NOTIFICATION_UNREAD_MAX_AGE_DAYS: int = 365
    NOTIFICATION_FINANCIAL_AUDIT_RETENTION_DAYS: int = 2555
    NOTIFICATION_PURGE_BATCH_SIZE: int = 1000

    # --- In-Trip Chat (Milestone 18B.1 / API-039) ---
    TRIP_CHAT_MAX_MESSAGE_LENGTH: int = 500
    TRIP_CHAT_RETENTION_DAYS: int = 30
    TRIP_CHAT_PURGE_BATCH_SIZE: int = 1000

    @computed_field  # type: ignore[prop-decorator]
    @property
    def parsed_allowed_origins(self) -> list[str]:
        """
        Parse comma-separated `ALLOWED_ORIGINS` into a deduplicated list of
        trimmed, non-empty exact origin strings.
        """
        origins: list[str] = []
        seen: set[str] = set()
        for raw in (self.ALLOWED_ORIGINS or "").split(","):
            cleaned = raw.strip().rstrip("/")
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            origins.append(cleaned)
        return origins

    @model_validator(mode="after")
    def validate_cors_settings(self) -> "Settings":
        """Validate CORS allowed origins and credential safety rules."""
        origins = self.parsed_allowed_origins
        if "*" in origins:
            if self.CORS_ALLOW_CREDENTIALS:
                raise ValueError(
                    "Wildcard '*' in ALLOWED_ORIGINS cannot be combined with CORS_ALLOW_CREDENTIALS=True."
                )
            if self.APP_ENV.strip().lower() in {"production", "staging"}:
                raise ValueError(
                    "Wildcard '*' in ALLOWED_ORIGINS is forbidden in production/staging."
                )
        for origin in origins:
            if origin == "*":
                continue
            parsed_origin = urlparse(origin)
            if parsed_origin.scheme not in {"http", "https"} or not parsed_origin.netloc:
                raise ValueError(
                    f"Invalid CORS origin '{origin}' in ALLOWED_ORIGINS; expected http(s)://host[:port]."
                )
        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def masked_database_url(self) -> str:
        """
        Return the database URL with the password sanitized, safe for logs
        and diagnostics.
        """
        try:
            parsed = urlparse(self.DATABASE_URL)
            if parsed.password:
                sanitized_netloc = parsed.netloc.replace(f":{parsed.password}@", ":***@")
                return parsed._replace(netloc=sanitized_netloc).geturl()
            return self.DATABASE_URL
        except Exception:
            return "postgresql+asyncpg://***"

    @model_validator(mode="after")
    def validate_production_safety(self) -> "Settings":
        """Prevent known placeholder secrets or debug mode from running in production/staging."""
        if self.APP_ENV.lower() in {"production", "staging"}:
            if self.SECRET_KEY in _UNSAFE_SECRET_KEYS or len(self.SECRET_KEY) < 32:
                raise ValueError(
                    "Unsafe SECRET_KEY configured for production/staging; "
                    "must be a unique random secret of at least 32 characters."
                )
            if "change-me-strong-password" in self.DATABASE_URL:
                raise ValueError(
                    "Placeholder database password cannot be used in production/staging."
                )
            if self.APP_ENV.lower() == "production" and self.DEBUG:
                raise ValueError("DEBUG must be False in production.")
        if self.APP_ENV.strip().lower() in {"test", "testing"} and self.TEST_DATABASE_URL:
            validate_test_database_url(self.TEST_DATABASE_URL)

        return self

    @model_validator(mode="after")
    def validate_dispatch_settings(self) -> "Settings":
        """Enforce database-supported bounds for DISPATCH_MAX_CANDIDATE_ATTEMPTS (1..5)."""
        if (
            self.DISPATCH_MAX_CANDIDATE_ATTEMPTS < 1
            or self.DISPATCH_MAX_CANDIDATE_ATTEMPTS > 5
        ):
            raise ValueError(
                "DISPATCH_MAX_CANDIDATE_ATTEMPTS must be between 1 and 5 "
                "(bounded by ck_ride_dispatch_attempts_attempt_number_range)."
            )
        return self

    @model_validator(mode="after")
    def validate_fare_pricing_settings(self) -> "Settings":
        """Reject invalid or negative fare pricing configuration values."""
        if len(self.FARE_CURRENCY.strip()) != 3 or not self.FARE_CURRENCY.isalpha():
            raise ValueError("FARE_CURRENCY must be a 3-letter ISO currency code.")
        self.FARE_CURRENCY = self.FARE_CURRENCY.upper()
        if self.FARE_QUOTE_TTL_MINUTES < 1:
            raise ValueError("FARE_QUOTE_TTL_MINUTES must be >= 1.")
        if self.FARE_ESTIMATED_AVERAGE_SPEED_MPS <= 0:
            raise ValueError("FARE_ESTIMATED_AVERAGE_SPEED_MPS must be > 0.")
        if self.FARE_MIN_WAYPOINTS_FOR_ROUTE_DISTANCE < 2:
            raise ValueError("FARE_MIN_WAYPOINTS_FOR_ROUTE_DISTANCE must be >= 2.")
        if not self.FARE_DEFAULT_SURGE_MULTIPLIER.is_finite() or self.FARE_DEFAULT_SURGE_MULTIPLIER < Decimal("1.00"):
            raise ValueError("FARE_DEFAULT_SURGE_MULTIPLIER must be finite and >= 1.00.")

        non_neg_fields = (
            "FARE_PLATFORM_FEE_PAISE",
            "FARE_STANDARD_BASE_PAISE",
            "FARE_STANDARD_PER_KM_PAISE",
            "FARE_STANDARD_PER_MIN_PAISE",
            "FARE_STANDARD_MIN_FARE_PAISE",
            "FARE_PREMIUM_BASE_PAISE",
            "FARE_PREMIUM_PER_KM_PAISE",
            "FARE_PREMIUM_PER_MIN_PAISE",
            "FARE_PREMIUM_MIN_FARE_PAISE",
            "FARE_XL_BASE_PAISE",
            "FARE_XL_PER_KM_PAISE",
            "FARE_XL_PER_MIN_PAISE",
            "FARE_XL_MIN_FARE_PAISE",
        )
        for field_name in non_neg_fields:
            if getattr(self, field_name) < 0:
                raise ValueError(f"{field_name} must be >= 0.")
        if self.APP_ENV.strip().lower() in {"test", "testing"} and self.TEST_DATABASE_URL:
            validate_test_database_url(self.TEST_DATABASE_URL)

        return self

    @model_validator(mode="after")
    def validate_payment_settings(self) -> "Settings":
        """Validate payment gateway configuration and enforce production safety."""
        self.PAYMENT_PROVIDER = self.PAYMENT_PROVIDER.strip().lower()
        if self.PAYMENT_PROVIDER not in {"fake", "razorpay"}:
            raise ValueError("PAYMENT_PROVIDER must be 'fake' or 'razorpay'.")
        if self.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS <= 0:
            raise ValueError("PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS must be > 0.")
        if self.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS <= 0:
            raise ValueError("PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS must be > 0.")
        if not self.RAZORPAY_BASE_URL.strip().lower().startswith("https://"):
            raise ValueError("RAZORPAY_BASE_URL must use HTTPS.")
        if self.PAYMENT_RECONCILE_MIN_AGE_SECONDS < 0:
            raise ValueError("PAYMENT_RECONCILE_MIN_AGE_SECONDS must be >= 0.")
        for positive_field in (
            "PAYMENT_RECONCILE_MAX_ATTEMPTS",
            "PAYMENT_RECONCILE_BATCH_SIZE",
            "PAYMENT_RECONCILE_LEASE_TTL_SECONDS",
            "PAYMENT_WEBHOOK_MAX_ATTEMPTS",
            "PAYMENT_WEBHOOK_BATCH_SIZE",
            "PAYMENT_WEBHOOK_LEASE_TTL_SECONDS",
            "PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS",
            "PAYMENT_REFUND_RECONCILE_MAX_ATTEMPTS",
            "PAYMENT_REFUND_RECONCILE_BATCH_SIZE",
            "PAYMENT_REFUND_RECONCILE_LEASE_TTL_SECONDS",
        ):
            if getattr(self, positive_field) < 1:
                raise ValueError(f"{positive_field} must be >= 1.")
        if self.PAYMENT_REFUND_MIN_AGE_SECONDS < 0:
            raise ValueError("PAYMENT_REFUND_MIN_AGE_SECONDS must be >= 0.")
        if not (0 <= self.FARE_CANCEL_GRACE_SECONDS <= 3600):
            raise ValueError("FARE_CANCEL_GRACE_SECONDS must be between 0 and 3600.")
        for cancel_fee_field in (
            "FARE_STANDARD_CANCEL_FEE_PAISE",
            "FARE_PREMIUM_CANCEL_FEE_PAISE",
            "FARE_XL_CANCEL_FEE_PAISE",
        ):
            val = getattr(self, cancel_fee_field)
            if val < 0 or val > 1_000_000:
                raise ValueError(f"{cancel_fee_field} must be between 0 and 1000000 paise.")
        if self.PAYMENT_WEBHOOK_MAX_BODY_BYTES < 1024:
            raise ValueError("PAYMENT_WEBHOOK_MAX_BODY_BYTES must be >= 1024.")

        is_prod_like = self.APP_ENV.lower() in {"production", "staging"}
        if self.PAYMENT_FAKE_GATEWAY_ENABLED is None:
            self.PAYMENT_FAKE_GATEWAY_ENABLED = not is_prod_like

        if is_prod_like:
            if self.PAYMENT_FAKE_GATEWAY_ENABLED:
                raise ValueError(
                    "PAYMENT_FAKE_GATEWAY_ENABLED cannot be True in production/staging."
                )
            if self.PAYMENT_PROVIDER != "razorpay":
                raise ValueError(
                    "PAYMENT_PROVIDER must be 'razorpay' in production/staging."
                )
            if (
                not self.RAZORPAY_KEY_ID.strip()
                or not self.RAZORPAY_KEY_SECRET.strip()
                or not self.RAZORPAY_WEBHOOK_SECRET.strip()
            ):
                raise ValueError(
                    "RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, and RAZORPAY_WEBHOOK_SECRET must be set in production/staging."
                )
        elif self.PAYMENT_PROVIDER == "fake" and not self.PAYMENT_FAKE_GATEWAY_ENABLED:
            raise ValueError(
                "PAYMENT_FAKE_GATEWAY_ENABLED must be True when PAYMENT_PROVIDER is 'fake'."
            )
        if self.APP_ENV.strip().lower() in {"test", "testing"} and self.TEST_DATABASE_URL:
            validate_test_database_url(self.TEST_DATABASE_URL)

        return self

    @model_validator(mode="after")
    def validate_payout_settings(self) -> "Settings":
        """Validate Phase 5 driver earnings/payout settings and block fake payouts in prod/staging."""
        if not (0 <= self.DRIVER_COMMISSION_BPS <= 10000):
            raise ValueError("DRIVER_COMMISSION_BPS must be between 0 and 10000.")
        if len(self.PAYOUT_CURRENCY.strip()) != 3 or not self.PAYOUT_CURRENCY.isalpha():
            raise ValueError("PAYOUT_CURRENCY must be a 3-letter ISO currency code.")
        self.PAYOUT_CURRENCY = self.PAYOUT_CURRENCY.upper()
        if self.PAYOUT_MIN_AMOUNT_PAISE < 1:
            raise ValueError("PAYOUT_MIN_AMOUNT_PAISE must be >= 1.")
        if self.PAYOUT_MAX_CASH_DEFICIT_PAISE < 0:
            raise ValueError("PAYOUT_MAX_CASH_DEFICIT_PAISE must be >= 0.")
        is_prod_like = self.APP_ENV.lower() in {"production", "staging"}
        if self.PAYOUT_PROVIDER is None:
            self.PAYOUT_PROVIDER = "disabled" if is_prod_like else "fake"
        else:
            self.PAYOUT_PROVIDER = self.PAYOUT_PROVIDER.strip().lower()
        if self.PAYOUT_PROVIDER not in {"fake", "bank_transfer", "disabled"}:
            raise ValueError("PAYOUT_PROVIDER must be 'fake', 'bank_transfer', or 'disabled'.")
        if self.PAYOUT_RECONCILE_MIN_AGE_SECONDS < 0:
            raise ValueError("PAYOUT_RECONCILE_MIN_AGE_SECONDS must be >= 0.")
        for positive_field in (
            "PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS",
            "PAYOUT_RECONCILE_MAX_ATTEMPTS",
            "PAYOUT_RECONCILE_BATCH_SIZE",
            "PAYOUT_RECONCILE_LEASE_TTL_SECONDS",
            "FIN_RECONCILE_DEFAULT_LOOKBACK_HOURS",
            "FIN_RECONCILE_DEFAULT_BATCH_SIZE",
            "FIN_RECONCILE_GRACE_SECONDS",
        ):
            if getattr(self, positive_field) < 1:
                raise ValueError(f"{positive_field} must be >= 1.")
        if self.FIN_RECONCILE_POLL_INTERVAL_SECONDS < 1.0:
            raise ValueError("FIN_RECONCILE_POLL_INTERVAL_SECONDS must be >= 1.0.")
        if self.FIN_RECONCILE_AUDIT_INTERVAL_SECONDS < 1.0:
            raise ValueError("FIN_RECONCILE_AUDIT_INTERVAL_SECONDS must be >= 1.0.")
        if self.FIN_RECONCILE_WORKER_LOCK_TTL_SECONDS < 10:
            raise ValueError("FIN_RECONCILE_WORKER_LOCK_TTL_SECONDS must be >= 10.")

        if self.PAYOUT_FAKE_GATEWAY_ENABLED is None:
            self.PAYOUT_FAKE_GATEWAY_ENABLED = not is_prod_like
        if is_prod_like:
            if self.PAYOUT_FAKE_GATEWAY_ENABLED:
                raise ValueError(
                    "PAYOUT_FAKE_GATEWAY_ENABLED cannot be True in production/staging."
                )
            if self.PAYOUT_PROVIDER == "fake":
                raise ValueError(
                    "PAYOUT_PROVIDER cannot be 'fake' in production/staging."
                )
        elif self.PAYOUT_PROVIDER == "fake" and not self.PAYOUT_FAKE_GATEWAY_ENABLED:
            raise ValueError(
                "PAYOUT_FAKE_GATEWAY_ENABLED must be True when PAYOUT_PROVIDER is 'fake'."
            )
        if self.APP_ENV.strip().lower() in {"test", "testing"} and self.TEST_DATABASE_URL:
            validate_test_database_url(self.TEST_DATABASE_URL)

        return self

    @model_validator(mode="after")
    def validate_notification_settings(self) -> "Settings":
        """Validate Milestone 11 notification settings and block fake email in prod/staging."""
        is_prod_like = self.APP_ENV.lower() in {"production", "staging"}
        if self.NOTIFICATION_EMAIL_PROVIDER is None:
            self.NOTIFICATION_EMAIL_PROVIDER = "disabled" if is_prod_like else "fake"
        else:
            self.NOTIFICATION_EMAIL_PROVIDER = self.NOTIFICATION_EMAIL_PROVIDER.strip().lower()

        if self.NOTIFICATION_EMAIL_PROVIDER not in {"fake", "http", "smtp", "disabled"}:
            raise ValueError(
                "NOTIFICATION_EMAIL_PROVIDER must be 'fake', 'http', 'smtp', or 'disabled'."
            )

        if not (1 <= self.NOTIFICATION_EMAIL_SMTP_PORT <= 65535):
            raise ValueError("NOTIFICATION_EMAIL_SMTP_PORT must be between 1 and 65535.")
        if self.NOTIFICATION_EMAIL_SMTP_TIMEOUT_SECONDS <= 0:
            raise ValueError("NOTIFICATION_EMAIL_SMTP_TIMEOUT_SECONDS must be > 0.")
        if self.NOTIFICATION_EMAIL_SMTP_USE_TLS and self.NOTIFICATION_EMAIL_SMTP_USE_SSL:
            raise ValueError(
                "NOTIFICATION_EMAIL_SMTP_USE_TLS and NOTIFICATION_EMAIL_SMTP_USE_SSL cannot both be True."
            )
        if bool(self.NOTIFICATION_EMAIL_SMTP_USERNAME.strip()) != bool(
            self.NOTIFICATION_EMAIL_SMTP_PASSWORD.strip()
        ):
            raise ValueError(
                "NOTIFICATION_EMAIL_SMTP_USERNAME and NOTIFICATION_EMAIL_SMTP_PASSWORD must both be set together."
            )

        if self.NOTIFICATION_FAKE_EMAIL_ENABLED is None:
            self.NOTIFICATION_FAKE_EMAIL_ENABLED = not is_prod_like

        if is_prod_like:
            if self.NOTIFICATION_FAKE_EMAIL_ENABLED:
                raise ValueError(
                    "NOTIFICATION_FAKE_EMAIL_ENABLED cannot be True in production/staging."
                )
            if self.NOTIFICATION_EMAIL_PROVIDER == "fake":
                raise ValueError(
                    "NOTIFICATION_EMAIL_PROVIDER cannot be 'fake' in production/staging."
                )
            if self.NOTIFICATION_EMAIL_PROVIDER == "http":
                parsed_email_url = urlparse(self.NOTIFICATION_EMAIL_BASE_URL.strip())
                if (
                    parsed_email_url.scheme not in {"http", "https"}
                    or not parsed_email_url.netloc
                    or not self.NOTIFICATION_EMAIL_API_KEY.strip()
                ):
                    raise ValueError(
                        "NOTIFICATION_EMAIL_BASE_URL (valid http/https URL) and NOTIFICATION_EMAIL_API_KEY must be set when NOTIFICATION_EMAIL_PROVIDER is 'http' in production/staging."
                    )
            if self.NOTIFICATION_EMAIL_PROVIDER == "smtp":
                if not self.NOTIFICATION_EMAIL_SMTP_HOST.strip():
                    raise ValueError(
                        "NOTIFICATION_EMAIL_SMTP_HOST must be set when NOTIFICATION_EMAIL_PROVIDER is 'smtp' in production/staging."
                    )
                if not (
                    self.NOTIFICATION_EMAIL_SMTP_USE_TLS
                    or self.NOTIFICATION_EMAIL_SMTP_USE_SSL
                ):
                    raise ValueError(
                        "NOTIFICATION_EMAIL_SMTP_USE_TLS or NOTIFICATION_EMAIL_SMTP_USE_SSL must be True in production/staging."
                    )
        else:
            if self.NOTIFICATION_EMAIL_ALLOW_REAL_SENDING:
                raise ValueError(
                    "NOTIFICATION_EMAIL_ALLOW_REAL_SENDING cannot be True in development or testing environments."
                )
            if (
                self.NOTIFICATION_EMAIL_PROVIDER == "fake"
                and not self.NOTIFICATION_FAKE_EMAIL_ENABLED
            ):
                raise ValueError(
                    "NOTIFICATION_FAKE_EMAIL_ENABLED must be True when NOTIFICATION_EMAIL_PROVIDER is 'fake'."
                )

        if not (1 <= self.NOTIFICATION_EMAIL_MAX_ATTEMPTS <= 20):
            raise ValueError("NOTIFICATION_EMAIL_MAX_ATTEMPTS must be between 1 and 20.")

        for positive_float in (
            "NOTIFICATION_EMAIL_CONNECT_TIMEOUT_SECONDS",
            "NOTIFICATION_EMAIL_READ_TIMEOUT_SECONDS",
        ):
            if getattr(self, positive_float) <= 0:
                raise ValueError(f"{positive_float} must be > 0.")

        for positive_int in (
            "NOTIFICATION_EMAIL_MAX_ATTEMPTS",
            "NOTIFICATION_EMAIL_RETRY_BASE_SECONDS",
            "NOTIFICATION_EMAIL_RETRY_MAX_SECONDS",
            "NOTIFICATION_WS_OUTBOX_MAX_ATTEMPTS",
            "NOTIFICATION_WS_OUTBOX_RETRY_BASE_SECONDS",
            "NOTIFICATION_WS_OUTBOX_RETRY_MAX_SECONDS",
            "NOTIFICATION_WORKER_BATCH_SIZE",
            "NOTIFICATION_WORKER_LEASE_TTL_SECONDS",
            "NOTIFICATION_RETENTION_DAYS",
            "NOTIFICATION_UNREAD_MAX_AGE_DAYS",
            "NOTIFICATION_FINANCIAL_AUDIT_RETENTION_DAYS",
            "NOTIFICATION_PURGE_BATCH_SIZE",
        ):
            if getattr(self, positive_int) < 1:
                raise ValueError(f"{positive_int} must be >= 1.")

        if (
            self.NOTIFICATION_EMAIL_RETRY_MAX_SECONDS
            < self.NOTIFICATION_EMAIL_RETRY_BASE_SECONDS
        ):
            raise ValueError(
                "NOTIFICATION_EMAIL_RETRY_MAX_SECONDS must be >= NOTIFICATION_EMAIL_RETRY_BASE_SECONDS."
            )
        if (
            self.NOTIFICATION_WS_OUTBOX_RETRY_MAX_SECONDS
            < self.NOTIFICATION_WS_OUTBOX_RETRY_BASE_SECONDS
        ):
            raise ValueError(
                "NOTIFICATION_WS_OUTBOX_RETRY_MAX_SECONDS must be >= NOTIFICATION_WS_OUTBOX_RETRY_BASE_SECONDS."
            )
        if self.APP_ENV.strip().lower() in {"test", "testing"} and self.TEST_DATABASE_URL:
            validate_test_database_url(self.TEST_DATABASE_URL)

        return self

    @computed_field  # type: ignore[prop-decorator]
    @property
    def parsed_allowed_hosts(self) -> list[str]:
        """Parse comma-separated `ALLOWED_HOSTS` into deduplicated host entries."""
        hosts: list[str] = []
        seen: set[str] = set()
        for raw in (self.ALLOWED_HOSTS or "").split(","):
            cleaned = raw.strip().lower()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            hosts.append(cleaned)
        return hosts

    @computed_field  # type: ignore[prop-decorator]
    @property
    def effective_allowed_hosts(self) -> list[str]:
        """Include local test hosts automatically in development and test runs."""
        hosts = list(self.parsed_allowed_hosts)
        if self.APP_ENV.strip().lower() in {"development", "test", "testing"}:
            for test_host in ("testserver", "test"):
                if test_host not in hosts and "*" not in hosts:
                    hosts.append(test_host)
        return hosts

    @computed_field  # type: ignore[prop-decorator]
    @property
    def parsed_trusted_proxy_ips(self) -> frozenset[str]:
        """Parse comma-separated `TRUSTED_PROXY_IPS`."""
        return frozenset(
            raw.strip() for raw in (self.TRUSTED_PROXY_IPS or "").split(",") if raw.strip()
        )

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_rate_limit_enabled(self) -> bool:
        """Default rate limiting disabled under pytest unless explicitly enabled."""
        if self.RATE_LIMIT_ENABLED is not None:
            return self.RATE_LIMIT_ENABLED
        return self.APP_ENV.strip().lower() not in {"test", "testing"}

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production_docs_enabled(self) -> bool:
        """Disable OpenAPI/Swagger UI in production unless DEBUG is explicitly True."""
        if self.APP_ENV.strip().lower() == "production" and not self.DEBUG:
            return False
        return True

    @model_validator(mode="after")
    def validate_security_hardening_settings(self) -> "Settings":
        """Validate trusted hosts, logging format, and rate-limit configuration."""
        self.LOG_FORMAT = self.LOG_FORMAT.strip().lower()
        if self.LOG_FORMAT not in {"text", "json"}:
            raise ValueError("LOG_FORMAT must be 'text' or 'json'.")

        hosts = self.parsed_allowed_hosts
        if not hosts:
            raise ValueError("ALLOWED_HOSTS must contain at least one host.")
        if "*" in hosts and self.APP_ENV.strip().lower() in {"production", "staging"}:
            raise ValueError(
                "Wildcard '*' in ALLOWED_HOSTS is forbidden in production/staging."
            )

        if self.AUTH_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES < 1:
            raise ValueError("AUTH_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES must be >= 1.")
        if self.AUTH_EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES < 1:
            raise ValueError("AUTH_EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES must be >= 1.")
        if self.AUTH_TOKEN_RESEND_COOLDOWN_SECONDS < 0:
            raise ValueError("AUTH_TOKEN_RESEND_COOLDOWN_SECONDS must be >= 0.")
        if self.TRIP_CHAT_MAX_MESSAGE_LENGTH < 1:
            raise ValueError("TRIP_CHAT_MAX_MESSAGE_LENGTH must be >= 1.")
        if self.TRIP_CHAT_RETENTION_DAYS < 1:
            raise ValueError("TRIP_CHAT_RETENTION_DAYS must be >= 1.")
        if self.TRIP_CHAT_PURGE_BATCH_SIZE < 1:
            raise ValueError("TRIP_CHAT_PURGE_BATCH_SIZE must be >= 1.")

        parsed_frontend = urlparse((self.FRONTEND_BASE_URL or "").strip())
        if parsed_frontend.scheme not in {"http", "https"} or not parsed_frontend.netloc:
            raise ValueError(
                "FRONTEND_BASE_URL must be a valid http(s)://host[:port] URL."
            )
        self.FRONTEND_BASE_URL = self.FRONTEND_BASE_URL.strip().rstrip("/")

        for rl_field in (
            "RATE_LIMIT_AUTH_LOGIN_LIMIT",
            "RATE_LIMIT_AUTH_LOGIN_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_REGISTER_LIMIT",
            "RATE_LIMIT_AUTH_REGISTER_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_REFRESH_LIMIT",
            "RATE_LIMIT_AUTH_REFRESH_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_FORGOT_PASSWORD_LIMIT",
            "RATE_LIMIT_AUTH_FORGOT_PASSWORD_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_FORGOT_PASSWORD_IP_LIMIT",
            "RATE_LIMIT_AUTH_FORGOT_PASSWORD_IP_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_RESET_PASSWORD_LIMIT",
            "RATE_LIMIT_AUTH_RESET_PASSWORD_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_CHANGE_PASSWORD_LIMIT",
            "RATE_LIMIT_AUTH_CHANGE_PASSWORD_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_VERIFY_EMAIL_LIMIT",
            "RATE_LIMIT_AUTH_VERIFY_EMAIL_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_RESEND_VERIFICATION_LIMIT",
            "RATE_LIMIT_AUTH_RESEND_VERIFICATION_WINDOW_SECONDS",
            "RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_LIMIT",
            "RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_WINDOW_SECONDS",
            "RATE_LIMIT_WS_TICKET_LIMIT",
            "RATE_LIMIT_WS_TICKET_WINDOW_SECONDS",
            "RATE_LIMIT_FARE_ESTIMATE_LIMIT",
            "RATE_LIMIT_FARE_ESTIMATE_WINDOW_SECONDS",
            "RATE_LIMIT_WEBHOOK_LIMIT",
            "RATE_LIMIT_WEBHOOK_WINDOW_SECONDS",
            "RATE_LIMIT_NOTIF_MARK_READ_LIMIT",
            "RATE_LIMIT_NOTIF_MARK_READ_WINDOW_SECONDS",
            "RATE_LIMIT_NOTIF_MARK_ALL_READ_LIMIT",
            "RATE_LIMIT_NOTIF_MARK_ALL_READ_WINDOW_SECONDS",
            "RATE_LIMIT_NOTIF_PREFERENCES_LIMIT",
            "RATE_LIMIT_NOTIF_PREFERENCES_WINDOW_SECONDS",
            "RATE_LIMIT_ADMIN_NOTIF_ACTION_LIMIT",
            "RATE_LIMIT_ADMIN_NOTIF_ACTION_WINDOW_SECONDS",
        ):
            if getattr(self, rl_field) < 1:
                raise ValueError(f"{rl_field} must be >= 1.")

        return self

    # Look for .env in current directory or parent directory (repo root).
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",               # silently drop unknown env vars
    )


# Single, importable settings instance used throughout the app.
settings = Settings()
