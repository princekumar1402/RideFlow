"""
RideFlow — Application Configuration

All settings are read from environment variables (or a .env file at the
backend root). Pydantic-settings validates types at startup, so a missing
required variable raises a clear error immediately rather than deep in a
request handler.
"""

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

    # Look for .env in current directory or parent directory (repo root).
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",               # silently drop unknown env vars
    )


# Single, importable settings instance used throughout the app.
settings = Settings()
