"""
RideFlow — Application Configuration

All settings are read from environment variables (or a .env file at the
backend root). Pydantic-settings validates types at startup, so a missing
required variable raises a clear error immediately rather than deep in a
request handler.
"""

from urllib.parse import urlparse
from pydantic import computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # --- Application metadata ---
    APP_TITLE: str = "RideFlow API"
    APP_VERSION: str = "0.1.0"
    APP_ENV: str = "development"      # development | staging | production
    DEBUG: bool = True

    # --- API ---
    API_V1_PREFIX: str = "/api/v1"

    # --- Security (placeholders — values required in later milestones) ---
    SECRET_KEY: str = "change-me-before-production"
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

    # Look for .env in current directory or parent directory (repo root).
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",               # silently drop unknown env vars
    )


# Single, importable settings instance used throughout the app.
settings = Settings()
