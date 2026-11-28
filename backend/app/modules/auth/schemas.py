"""
RideFlow — Authentication Domain Schemas (Milestone 4, Phase 3)
"""

from pydantic import BaseModel, EmailStr, Field, field_validator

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
