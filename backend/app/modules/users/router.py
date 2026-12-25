"""
RideFlow — Users API Router (Milestone 4 & Milestone 5 Phase 1)

Exposes `/api/v1/users` endpoints:
- GET   /me                    : Current authenticated user's safe identity
- POST  /me/deactivate         : Self-deactivate account and revoke all refresh tokens
- GET   /me/passenger-profile  : Retrieve authenticated passenger's profile
- PUT   /me/passenger-profile  : Create or completely replace passenger profile
- PATCH /me/passenger-profile  : Partially update existing passenger profile
"""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import get_current_user, require_passenger
from app.modules.users.models import User
from app.modules.users.schemas import (
    AccountDeactivateRequest,
    AccountDeactivateResponse,
    PassengerProfileRead,
    PassengerProfileUpdate,
    PassengerProfileUpsert,
    UserRead,
    UserSelfUpdateRequest,
)
from app.modules.users.service import (
    DeactivationConfirmationError,
    PassengerProfileNotFoundError,
    PhoneNumberAlreadyExistsError,
    UnauthorizedRoleError,
    UserService,
)

router = APIRouter()


def get_user_service(
    session: AsyncSession = Depends(get_db_session),
) -> UserService:
    """Provide a UserService bound to the current request's AsyncSession."""
    return UserService(session)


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
    """Return the authenticated user's safe identity without sensitive fields."""
    return UserRead.model_validate(current_user)


@router.patch(
    "/me",
    response_model=UserRead,
    summary="Update current authenticated user's display name",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Account is inactive"},
        422: {"description": "Validation error or protected field modification rejected"},
    },
)
async def patch_current_user(
    payload: UserSelfUpdateRequest,
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> UserRead:
    """Update only permitted self-service identity fields (`full_name`) for the caller."""
    return await user_service.update_current_user(current_user, payload)


@router.get(
    "/me/passenger-profile",
    response_model=PassengerProfileRead,
    summary="Get authenticated passenger profile",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires passenger role or active account"},
        404: {"description": "Passenger profile not found"},
    },
)
async def get_passenger_profile(
    current_passenger: User = Depends(require_passenger),
    user_service: UserService = Depends(get_user_service),
) -> PassengerProfileRead:
    """Retrieve the authenticated passenger's profile."""
    try:
        return await user_service.get_passenger_profile(current_passenger)
    except PassengerProfileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except UnauthorizedRoleError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.put(
    "/me/passenger-profile",
    response_model=PassengerProfileRead,
    status_code=status.HTTP_200_OK,
    summary="Create or replace authenticated passenger profile",
    responses={
        200: {"description": "Existing passenger profile replaced"},
        201: {"description": "New passenger profile created"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires passenger role or active account"},
        409: {"description": "Phone number already registered to another profile"},
    },
)
async def upsert_passenger_profile(
    payload: PassengerProfileUpsert,
    response: Response,
    current_passenger: User = Depends(require_passenger),
    user_service: UserService = Depends(get_user_service),
) -> PassengerProfileRead:
    """Create (201) or completely replace (200) the authenticated passenger's profile."""
    try:
        profile, created = await user_service.upsert_passenger_profile(
            current_passenger,
            payload,
        )
        response.status_code = (
            status.HTTP_201_CREATED if created else status.HTTP_200_OK
        )
        return profile
    except PhoneNumberAlreadyExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except UnauthorizedRoleError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.patch(
    "/me/passenger-profile",
    response_model=PassengerProfileRead,
    summary="Partially update authenticated passenger profile",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires passenger role or active account"},
        404: {"description": "Passenger profile not found"},
        409: {"description": "Phone number already registered to another profile"},
    },
)
async def patch_passenger_profile(
    payload: PassengerProfileUpdate,
    current_passenger: User = Depends(require_passenger),
    user_service: UserService = Depends(get_user_service),
) -> PassengerProfileRead:
    """Partially update an existing passenger profile without creating one if missing."""
    try:
        return await user_service.patch_passenger_profile(current_passenger, payload)
    except PassengerProfileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PhoneNumberAlreadyExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except UnauthorizedRoleError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post(
    "/me/deactivate",
    response_model=AccountDeactivateResponse,
    status_code=status.HTTP_200_OK,
    summary="Self-deactivate current user account",
    responses={
        400: {"description": "Deactivation confirmation required"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Account is already inactive"},
    },
)
async def deactivate_current_user(
    payload: AccountDeactivateRequest,
    current_user: User = Depends(get_current_user),
    user_service: UserService = Depends(get_user_service),
) -> AccountDeactivateResponse:
    """Deactivate the current user's account and revoke all active refresh tokens."""
    try:
        return await user_service.deactivate_account(current_user, payload)
    except DeactivationConfirmationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
