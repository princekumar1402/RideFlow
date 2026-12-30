"""
RideFlow Backend — Application Entry Point

Usage (from backend/ directory, inside .venv):
    uvicorn app.main:app --reload --host 0.0.0.0 --port 8001
"""

from contextlib import asynccontextmanager
import logging
import math

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.logging import configure_logging
from app.core.redis import close_redis, init_redis
from app.core.security_headers import (
    RequestCorrelationMiddleware,
    SecurityHeadersMiddleware,
)
from app.database.session import close_db_connection
from app.modules.notifications.manager import notification_connection_manager
from app.modules.tracking.chat_manager import trip_chat_connection_manager
from app.modules.tracking.manager import trip_connection_manager
from app.api.v1.router import api_router

logger = logging.getLogger(__name__)

# Configure structured logging before the app starts.
configure_logging(log_format=settings.LOG_FORMAT)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan manager for application startup and shutdown tasks.
    Ensures that database engine pools and background resources are
    cleanly disposed when the application stops.
    """
    # Startup
    logger.info(
        "Starting %s v%s (env: %s, db: %s)",
        settings.APP_TITLE,
        settings.APP_VERSION,
        settings.APP_ENV,
        settings.masked_database_url,
    )
    await init_redis()
    yield
    # Shutdown
    logger.info("Shutting down %s...", settings.APP_TITLE)
    await notification_connection_manager.shutdown()
    await trip_chat_connection_manager.shutdown()
    await trip_connection_manager.shutdown()
    await close_redis()
    await close_db_connection()
    logger.info("Shutdown completed successfully.")


app = FastAPI(
    title=settings.APP_TITLE,
    version=settings.APP_VERSION,
    description=(
        "RideFlow is a ride-hailing and driver-dispatch platform. "
        "This is the core backend REST API."
    ),
    docs_url="/docs" if settings.is_production_docs_enabled else None,
    redoc_url="/redoc" if settings.is_production_docs_enabled else None,
    openapi_url="/openapi.json" if settings.is_production_docs_enabled else None,
    lifespan=lifespan,
)

# Middleware wraps outermost-last:
# Request -> RequestCorrelation -> SecurityHeaders -> CORS -> TrustedHost -> App
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=settings.effective_allowed_hosts,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.parsed_allowed_origins,
    allow_credentials=settings.CORS_ALLOW_CREDENTIALS,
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
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestCorrelationMiddleware)

# ---------------------------------------------------------------------------
# Custom RequestValidationError handler: sanitize non-finite floats (NaN/Inf)
# so Starlette JSONResponse returns HTTP 422 rather than crashing with ValueError.
# ---------------------------------------------------------------------------
@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    _request: Request, exc: RequestValidationError
) -> JSONResponse:
    safe_errors = jsonable_encoder(
        exc.errors(),
        custom_encoder={float: lambda val: val if math.isfinite(val) else str(val)},
    )
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": safe_errors},
    )


# ---------------------------------------------------------------------------
# Include versioned API router
# ---------------------------------------------------------------------------
app.include_router(api_router, prefix="/api/v1")


# ---------------------------------------------------------------------------
# Root endpoint — API welcome / sanity probe
# ---------------------------------------------------------------------------
@app.get("/", tags=["root"], summary="API root")
async def root() -> dict:
    """
    Returns a simple welcome message confirming the API is reachable.
    Not versioned — lives at the root to make health probes trivial.
    """
    return {
        "service": settings.APP_TITLE,
        "version": settings.APP_VERSION,
        "status": "online",
        "docs": "/docs",
    }
