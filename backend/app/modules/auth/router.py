"""
RideFlow — Authentication API Router (Milestone 4, Phase 4)

Exposes `/api/v1/auth` endpoints:
- POST /register
- POST /login
- POST /refresh
- POST /logout
"""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status

from app.core.rate_limit import (
    rate_limit_change_password,
    rate_limit_forgot_password,
    rate_limit_forgot_password_ip,
    rate_limit_login,
    rate_limit_refresh,
    rate_limit_register,
    rate_limit_resend_verification,
    rate_limit_resend_verification_ip,
    rate_limit_reset_password,
    rate_limit_verify_email,
)
from app.modules.auth.dependencies import get_auth_service, get_current_user
from app.modules.auth.schemas import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LogoutRequest,
    LogoutResponse,
    PasswordChangeResponse,
    PasswordResetResponse,
    RefreshTokenRequest,
    ResendVerificationRequest,
    ResendVerificationResponse,
    ResetPasswordRequest,
    TokenPairResponse,
    UserLoginRequest,
    UserRegisterRequest,
    VerifyEmailRequest,
    VerifyEmailResponse,
)
from app.modules.auth.service import (
    AdminRegistrationForbiddenError,
    AuthService,
    EmailAlreadyExistsError,
    EmailNotVerifiedError,
    InactiveAccountError,
    InvalidCredentialsError,
    InvalidEmailVerificationTokenError,
    InvalidPasswordResetTokenError,
    InvalidRefreshTokenError,
    PasswordReuseError,
)
from app.modules.users.models import User
from app.modules.users.schemas import UserRead

router = APIRouter()


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new Passenger or Driver account",
    dependencies=[Depends(rate_limit_register)],
    responses={
        403: {"description": "Admin registration is not permitted"},
        409: {"description": "Email is already registered"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def register_user(
    payload: UserRegisterRequest,
    background_tasks: BackgroundTasks,
    auth_service: AuthService = Depends(get_auth_service),
) -> UserRead:
    """Create a new Passenger or Driver account."""
    try:
        return await auth_service.register(payload, background_tasks=background_tasks)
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
    dependencies=[Depends(rate_limit_login)],
    responses={
        401: {"description": "Invalid email or password"},
        403: {"description": "Account is inactive"},
        429: {"description": "Rate limit exceeded"},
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
    except (InactiveAccountError, EmailNotVerifiedError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/refresh",
    response_model=TokenPairResponse,
    status_code=status.HTTP_200_OK,
    summary="Rotate refresh token and issue a new token pair",
    dependencies=[Depends(rate_limit_refresh)],
    responses={
        401: {"description": "Invalid, expired, or reused refresh token"},
        403: {"description": "Account is inactive"},
        429: {"description": "Rate limit exceeded"},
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


@router.post(
    "/forgot-password",
    response_model=ForgotPasswordResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a single-use password reset link via email",
    dependencies=[
        Depends(rate_limit_forgot_password_ip),
        Depends(rate_limit_forgot_password),
    ],
    responses={
        202: {"description": "Generic password reset acknowledgement"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def forgot_password(
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    auth_service: AuthService = Depends(get_auth_service),
) -> ForgotPasswordResponse:
    """Issue a password-reset token if an active account exists (anti-enumeration)."""
    return await auth_service.forgot_password(
        payload,
        background_tasks=background_tasks,
    )


@router.post(
    "/reset-password",
    response_model=PasswordResetResponse,
    status_code=status.HTTP_200_OK,
    summary="Reset password using a single-use password reset token",
    dependencies=[Depends(rate_limit_reset_password)],
    responses={
        400: {"description": "Invalid or expired password reset token"},
        403: {"description": "Account is inactive"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def reset_password(
    payload: ResetPasswordRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> PasswordResetResponse:
    """Atomically consume reset token, update password, and revoke refresh sessions."""
    try:
        return await auth_service.reset_password(payload)
    except InvalidPasswordResetTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except InactiveAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/change-password",
    response_model=PasswordChangeResponse,
    status_code=status.HTTP_200_OK,
    summary="Change password for the authenticated user",
    dependencies=[Depends(rate_limit_change_password)],
    responses={
        400: {"description": "New password cannot match current password"},
        401: {"description": "Missing/invalid access token or incorrect current password"},
        403: {"description": "Account is inactive"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def change_password(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    auth_service: AuthService = Depends(get_auth_service),
) -> PasswordChangeResponse:
    """Verify current password, update password, and revoke all refresh sessions."""
    try:
        result = await auth_service.change_password(current_user, payload)
        if auth_service.session.in_transaction():
            await auth_service.session.commit()
        return result
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except PasswordReuseError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except InactiveAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/verify-email",
    response_model=VerifyEmailResponse,
    status_code=status.HTTP_200_OK,
    summary="Verify email address using a single-use verification token",
    dependencies=[Depends(rate_limit_verify_email)],
    responses={
        400: {"description": "Invalid or expired email verification token"},
        403: {"description": "Account is inactive"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def verify_email(
    payload: VerifyEmailRequest,
    auth_service: AuthService = Depends(get_auth_service),
) -> VerifyEmailResponse:
    """Atomically consume a verification token and mark the user's email verified."""
    try:
        return await auth_service.verify_email(payload)
    except InvalidEmailVerificationTokenError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except InactiveAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/resend-verification",
    response_model=ResendVerificationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Resend email verification link (anti-enumeration with cooldown)",
    dependencies=[
        Depends(rate_limit_resend_verification_ip),
        Depends(rate_limit_resend_verification),
    ],
    responses={
        202: {"description": "Generic email verification acknowledgement"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def resend_verification(
    payload: ResendVerificationRequest,
    background_tasks: BackgroundTasks,
    auth_service: AuthService = Depends(get_auth_service),
) -> ResendVerificationResponse:
    """Re-issue a verification token if an active unverified account exists."""
    return await auth_service.resend_verification(
        payload,
        background_tasks=background_tasks,
    )
