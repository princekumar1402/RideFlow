"""
RideFlow — /health endpoint

Milestone 3: performs actual PostgreSQL connectivity checks using SQLAlchemy
async engine (SELECT 1).

If database is unreachable, returns 503 Service Unavailable with a sanitized
status message without leaking connection credentials, hostnames, or tracebacks.
"""

import logging

from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_db_session

logger = logging.getLogger(__name__)

router = APIRouter()


class ServiceStatus(BaseModel):
    database: str = Field(description="Database connectivity status: connected or unreachable")


class HealthResponse(BaseModel):
    status: str = Field(description="Overall service health: healthy or degraded")
    version: str = Field(description="Application version")
    environment: str = Field(description="Application deployment environment")
    services: ServiceStatus = Field(description="Subsystem health details")


@router.get(
    "",
    response_model=HealthResponse,
    summary="Health check",
    description=(
        "Returns the health status of the API and connected database infrastructure. "
        "Performs a lightweight async query (SELECT 1) to verify database connectivity. "
        "Returns HTTP 503 if the database is unreachable."
    ),
    responses={
        200: {"description": "All systems operational"},
        503: {"description": "One or more critical services are unreachable"},
    },
)
async def health_check(
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> HealthResponse:
    logger.debug("Health check requested")
    db_status = "unreachable"
    overall_status = "healthy"

    try:
        # Perform lightweight check
        result = await session.execute(text("SELECT 1"))
        if result.scalar_one_or_none() == 1:
            db_status = "connected"
    except Exception as exc:
        logger.error(
            "Database health probe failed: %s",
            exc.__class__.__name__,
        )
        db_status = "unreachable"
        overall_status = "degraded"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status=overall_status,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        services=ServiceStatus(database=db_status),
    )
