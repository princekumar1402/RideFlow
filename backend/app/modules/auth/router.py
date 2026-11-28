"""
RideFlow — Authentication API Router (Milestone 4, Phase 4)

Exposes `/api/v1/auth` endpoints:
- POST /register
- POST /login
- POST /refresh
- POST /logout
"""

from fastapi import APIRouter, Depends, HTTPException, status

from app.modules.auth.dependencies import get_auth_service
from app.modules.auth.schemas import (
    LogoutRequest,
    LogoutResponse,
    RefreshTokenRequest,
    TokenPairResponse,
    UserLoginRequest,
    UserRegisterRequest,
)
from app.modules.auth.service import (
    AdminRegistrationForbiddenError,
    AuthService,
    EmailAlreadyExistsError,
    InactiveAccountError,
    InvalidCredentialsError,
    InvalidRefreshTokenError,
)
from app.modules.users.schemas import UserRead

router = APIRouter()


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new Passenger or Driver account",
    responses={
        403: {"description": "Admin registration is not permitted"},
        409: {"description": "Email is already registered"},
    },
)
async def register_user(
    payload: UserRegisterRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> UserRead:
    """Create a new Passenger or Driver account."""
    try:
        return await auth_service.register(payload)
    except EmailAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except AdminRegistrationForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/login",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate and obtain JWT access and refresh tokens",
    responses={
        401: {"description": "Invalid email or password"},
        403: {"description": "Account is inactive"},
    },
)
async def login_user(
    payload: UserLoginRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> TokenPairResponse:
    """Authenticate with email and password."""
    try:
        return await auth_service.login(payload)
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InactiveAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate refresh token and issue a new token pair",
    responses={
        401: {"description": "Invalid, expired, or reused refresh token"},
        403: {"description": "Account is inactive"},
    },
)
async def refresh_tokens(
    payload: RefreshTokenRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> TokenPairResponse:
    """Atomically rotate a valid refresh token and return a new token pair."""
    try:
        return await auth_service.refresh_tokens(payload.refresh_token)
    except InvalidRefreshTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except InactiveAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke refresh-token session family (idempotent)",
)
async def logout_user(
    payload: LogoutRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> LogoutResponse:
    """
    Revoke the refresh-token family associated with the supplied refresh token.
    Does not require an active access token and is idempotent.
    """
    return await auth_service.logout(payload.refresh_token)
