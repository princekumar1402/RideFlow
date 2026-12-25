"""
RideFlow — Authentication & RBAC Dependencies (Milestone 4, Phase 4)

Provides reusable FastAPI dependencies for:
- AuthService injection (`get_auth_service`)
- Current authoritative user extraction (`get_current_user`)
- Role-based access control (`require_role`, `require_passenger`, `require_driver`, `require_admin`)

Security Notes:
- `get_current_user` validates the JWT signature, expiration, issuer, and type,
  then loads the User record from PostgreSQL so `role` and `is_active` reflect
  current database state (role changes and deactivations take effect immediately).
- FastAPI caches dependency results per request, avoiding duplicate DB queries
  when multiple dependencies inspect `current_user`.
"""

from collections.abc import Callable
import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import TokenError, decode_access_token
from app.database.session import get_db_session
from app.modules.auth.service import AuthService
from app.modules.notifications.email_provider import (
    EmailProvider,
    EmailSafetyConfigurationError,
    build_email_provider,
)
from app.modules.users.models import User, UserRole
from app.modules.users.repository import UserRepository

# auto_error=False ensures missing or non-Bearer headers consistently return 401
bearer_scheme = HTTPBearer(auto_error=False)

_BEARER_HEADERS = {"WWW-Authenticate": "Bearer"}


def get_auth_email_provider() -> EmailProvider | None:
    """Resolve the configured email provider safely for transactional auth emails."""
    try:
        return build_email_provider(settings)
    except EmailSafetyConfigurationError:
        return None


def get_auth_service(
    session: AsyncSession = Depends(get_db_session),
    email_provider: EmailProvider | None = Depends(get_auth_email_provider),
) -> AuthService:
    """Provide an AuthService bound to the current request's AsyncSession."""
    return AuthService(session, email_provider=email_provider)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    session: AsyncSession = Depends(get_db_session),
) -> User:
    """
    Authenticate the request via Bearer JWT access token and load the
    authoritative User record from PostgreSQL.

    Raises:
    - 401 Unauthorized: Missing/malformed header, invalid/expired/wrong-type JWT,
      invalid subject UUID, or user not found.
    - 403 Forbidden: User exists but `is_active` is False.
    """
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers=_BEARER_HEADERS,
        )

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = uuid.UUID(str(payload["sub"]))
    except (TokenError, KeyError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials.",
            headers=_BEARER_HEADERS,
        )

    user = await UserRepository(session).get_by_id(user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials.",
            headers=_BEARER_HEADERS,
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive.",
        )

    token_version = payload.get("tv")
    if (
        not isinstance(token_version, int)
        or isinstance(token_version, bool)
        or token_version != user.token_version
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials.",
            headers=_BEARER_HEADERS,
        )

    return user


def require_role(*allowed_roles: UserRole) -> Callable[[User], User]:
    """
    Dependency factory enforcing that the database-loaded `current_user.role`
    matches one of `allowed_roles`.
    """
    if not allowed_roles:
        raise ValueError("At least one allowed role must be specified.")
    allowed_set = frozenset(allowed_roles)

    def _role_guard(current_user: User = Depends(get_current_user)) -> User:
        if current_user.role not in allowed_set:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this resource.",
            )
        return current_user

    return _role_guard


# Reusable single-role dependencies for domain routers
require_passenger = require_role(UserRole.PASSENGER)
require_driver = require_role(UserRole.DRIVER)
require_admin = require_role(UserRole.ADMIN)
