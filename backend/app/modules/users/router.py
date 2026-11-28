"""
RideFlow — Users API Router (Milestone 4, Phase 4)

Exposes `/api/v1/users` endpoints:
- GET /me: Current authenticated user's safe profile
"""

from fastapi import APIRouter, Depends

from app.modules.auth.dependencies import get_current_user
from app.modules.users.models import User
from app.modules.users.schemas import UserRead

router = APIRouter()


@router.get(
    "/me",
    response_model=UserRead,
    summary="Get current authenticated user profile",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Account is inactive"},
    },
)
async def read_current_user(
    current_user: User = Depends(get_current_user),
) -> UserRead:
    """Return the authenticated user's safe profile without sensitive fields."""
    return UserRead.model_validate(current_user)
