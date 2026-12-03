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


class Settings(BaseSettings):
    # --- Application metadata ---
    APP_TITLE: str = "RideFlow API"
    APP_VERSION: str = "0.1.0"
    APP_ENV: str = "development"      # development | staging | production
    DEBUG: bool = True

    # --- API ---
    API_V1_PREFIX: str = "/api/v1"

    # --- Security & JWT (Milestone 4) ---
    SECRET_KEY: str = "change-me-before-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "rideflow"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # --- Database Settings (Milestone 3) ---
    # Default uses the placeholder credentials from .env.example.
    # Real credentials should be supplied via .env or environment variables.
    DATABASE_URL: str = (
        "postgresql+asyncpg://rideflow_user:change-me-strong-password@localhost:5436/rideflow"
    )
    DATABASE_URL_SYNC: str = (
        "postgresql://rideflow_user:change-me-strong-password@localhost:5436/rideflow"
    )
    DB_POOL_SIZE: int = 5
    DB_MAX_OVERFLOW: int = 10
    DB_POOL_TIMEOUT: int = 30
    DB_ECHO: bool = False

    # --- Redis (populated in infrastructure milestone) ---
    REDIS_URL: str = "redis://:@localhost:6380/0"

    # --- Ride Booking (Milestone 6) ---
    RIDE_REQUEST_TTL_MINUTES: int = 15
    RIDE_MIN_DISTANCE_METERS: float = 25.0
    RIDE_MAX_DISTANCE_METERS: float = 200_000.0

    # --- Driver Dispatch & Matching (Milestone 7) ---
    DISPATCH_SEARCH_RADIUS_METERS: float = 5000.0
    DISPATCH_LOCATION_MAX_AGE_MINUTES: int = 10
    DISPATCH_MAX_CANDIDATES: int = 10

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
        ):
            if getattr(self, positive_field) < 1:
                raise ValueError(f"{positive_field} must be >= 1.")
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
