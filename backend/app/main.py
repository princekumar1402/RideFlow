"""
RideFlow Backend — Application Entry Point

Usage (from backend/ directory, inside .venv):
    uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
"""

from fastapi import FastAPI

from app.core.config import settings
from app.core.logging import configure_logging
from app.api.v1.router import api_router

# Configure structured logging before the app starts.
configure_logging()

app = FastAPI(
    title=settings.APP_TITLE,
    version=settings.APP_VERSION,
    description=(
        "RideFlow is a ride-hailing and driver-dispatch platform. "
        "This is the core backend REST API."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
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
