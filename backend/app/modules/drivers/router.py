"""
RideFlow — Drivers API Router (Milestone 4, Phase 4)

Provides a minimal protected endpoint to verify Driver-only RBAC enforcement.
Full driver management will be implemented in a later milestone.
"""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.modules.auth.dependencies import require_driver
from app.modules.users.models import User, UserRole

router = APIRouter()


class DriverAccessResponse(BaseModel):
    status: str
    user_id: uuid.UUID
    role: UserRole


@router.get(
    "/access",
    response_model=DriverAccessResponse,
    summary="Verify Driver role access",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
    },
)
async def driver_access_check(
    current_driver: User = Depends(require_driver),
) -> DriverAccessResponse:
    """Minimal protected endpoint accessible only to active Drivers."""
    return DriverAccessResponse(
        status="driver_access_granted",
        user_id=current_driver.id,
        role=current_driver.role,
    )
