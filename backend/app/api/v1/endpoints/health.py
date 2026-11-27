"""
RideFlow — /health endpoint

Milestone 1: confirms only that the API process is running and the
configuration loaded successfully.

Future milestones will add:
  - PostgreSQL connectivity check (asyncpg ping)
  - Redis connectivity check (PING command)
  - Return 503 if any critical dependency is unreachable
"""

import logging

from fastapi import APIRouter
from pydantic import BaseModel

from app.core.config import settings

logger = logging.getLogger(__name__)

router = APIRouter()


class HealthResponse(BaseModel):
    status: str
    version: str
    environment: str


@router.get(
    "",
    response_model=HealthResponse,
    summary="Health check",
    description=(
        "Returns the current health status of the API. "
        "In Milestone 1 this only confirms the process is alive. "
        "Database and cache checks will be added in the infrastructure milestone."
    ),
)
async def health_check() -> HealthResponse:
    logger.debug("Health check requested")
    return HealthResponse(
        status="healthy",
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
    )
