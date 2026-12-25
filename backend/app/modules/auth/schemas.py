"""
RideFlow — Authentication Domain Schemas (Milestone 4, Phase 3)
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.security import PASSWORD_MAX_LENGTH, validate_password_policy
from app.modules.users.models import UserRole


def _normalize_email_input(value: object) -> object:
    if isinstance(value, str):
        return value.strip().lower()
    return value


class UserRegisterRequest(BaseModel):
    """Registration payload for Passenger or Driver accounts."""

    email: EmailStr
    password: str
    role: UserRole = Field(
        default=UserRole.PASSENGER,
        description="Account role: passenger or driver only",
    )

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email_input(value)

    @field_validator("password")
    @classmethod
    def check_password_policy(cls, value: str) -> str:
        return validate_password_policy(value)

    @field_validator("role")
    @classmethod
    def disallow_admin_registration(cls, value: UserRole) -> UserRole:
        if value == UserRole.ADMIN:
            raise ValueError("Admin registration is not permitted via public signup.")
        return value


class UserLoginRequest(BaseModel):
    """Login credentials payload."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email_input(value)


class TokenPairResponse(BaseModel):
    """Issued JWT access token and opaque refresh token pair."""

    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds")


class RefreshTokenRequest(BaseModel):
    """Payload for rotating a refresh token."""

    refresh_token: str = Field(min_length=1)


class LogoutRequest(BaseModel):
    """Payload for revoking a refresh-token session family."""

    refresh_token: str = Field(min_length=1)


class LogoutResponse(BaseModel):
    """Idempotent logout response."""

    message: str = "Logged out successfully."


class ForgotPasswordRequest(BaseModel):
    """Payload to request a password reset email."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email_input(value)


class ForgotPasswordResponse(BaseModel):
    """Generic anti-enumeration response for password reset requests."""

    message: str = (
        "If an active account exists for that email, password reset instructions have been sent."
    )


class ResetPasswordRequest(BaseModel):
    """Payload to complete a password reset using a single-use token."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def check_new_password_policy(cls, value: str) -> str:
        return validate_password_policy(value)


class PasswordResetResponse(BaseModel):
    """Response returned after a successful password reset."""

    message: str = "Password has been reset successfully. Please sign in again."


class ChangePasswordRequest(BaseModel):
    """Authenticated password change payload."""

    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def check_new_password_policy(cls, value: str) -> str:
        return validate_password_policy(value)


class PasswordChangeResponse(BaseModel):
    """Response returned after an authenticated password change."""

    message: str = "Password updated successfully. Please sign in again."
    sessions_revoked: int


class VerifyEmailRequest(BaseModel):
    """Payload to verify a user's email address using a single-use token."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=256)


class VerifyEmailResponse(BaseModel):
    """Response returned after successful email verification."""

    message: str = "Email verified successfully."
    email_verified_at: datetime


class ResendVerificationRequest(BaseModel):
    """Payload to request a new email verification link."""

    model_config = ConfigDict(extra="forbid")

    email: EmailStr

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email_input(value)


class ResendVerificationResponse(BaseModel):
    """Generic anti-enumeration response for verification resend requests."""

    message: str = (
        "If an active unverified account exists for that email, a verification email has been sent."
    )
