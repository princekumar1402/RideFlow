"""
RideFlow — Admin API Router (Milestone 4, Phase 4)

Provides a minimal protected endpoint to verify Admin-only RBAC enforcement.
Full admin operations will be implemented in a later milestone.
"""

import uuid

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.modules.auth.dependencies import require_admin
from app.modules.users.models import User, UserRole

router = APIRouter()


class AdminStatusResponse(BaseModel):
    status: str
    user_id: uuid.UUID
    role: UserRole


@router.get(
    "/status",
    response_model=AdminStatusResponse,
    summary="Verify Admin role access",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires admin role or active account"},
    },
)
async def admin_status_check(
    current_admin: User = Depends(require_admin),
) -> AdminStatusResponse:
    """Minimal protected endpoint accessible only to active Admins."""
    return AdminStatusResponse(
        status="admin_access_granted",
        user_id=current_admin.id,
        role=current_admin.role,
    )
