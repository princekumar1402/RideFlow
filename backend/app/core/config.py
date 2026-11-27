"""
RideFlow — Application Configuration

All settings are read from environment variables (or a .env file at the
backend root).  Pydantic-settings validates types at startup, so a missing
required variable raises a clear error immediately rather than deep in a
request handler.
"""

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

    # --- Database (populated in infrastructure milestone) ---
    DATABASE_URL: str = ""             # e.g. postgresql+asyncpg://user:pass@localhost:5433/rideflow

    # --- Redis (populated in infrastructure milestone) ---
    REDIS_URL: str = ""                # e.g. redis://localhost:6379/0

    # Read from a .env file when present (never committed to git).
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",               # silently drop unknown env vars
    )


# Single, importable settings instance used throughout the app.
settings = Settings()
