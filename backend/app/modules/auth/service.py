"""
RideFlow — Authentication Service (Milestone 4, Phase 3)

Implements core authentication business logic:
- Registration (Passenger & Driver only, race-safe duplicate handling)
- Login (generic anti-enumeration errors, constant-time Argon2id check, token pair issuance)
- Refresh Token Rotation (PostgreSQL SELECT FOR UPDATE locking, reuse detection, family revocation)
- Logout (idempotent refresh-token family revocation)
"""

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging
import uuid
from collections.abc import AsyncIterator

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    validate_password_policy,
    verify_password,
)
from app.modules.auth.repository import RefreshTokenRepository
from app.modules.auth.schemas import (
    LogoutResponse,
    TokenPairResponse,
    UserLoginRequest,
    UserRegisterRequest,
)
from app.modules.users.models import UserRole
from app.modules.users.repository import UserRepository
from app.modules.users.schemas import UserRead

logger = logging.getLogger(__name__)

# Pre-computed dummy Argon2id hash used to keep login timing uniform when an email
# does not exist (mitigates timing-based account enumeration).
_DUMMY_PASSWORD_HASH = hash_password("rideflow-constant-time-guard")


# ---------------------------------------------------------------------------
# Domain Exceptions (transport-agnostic; mapped to HTTP codes in Phase 4)
# ---------------------------------------------------------------------------
class AuthError(Exception):
    """Base authentication service error."""


class EmailAlreadyExistsError(AuthError):
    """Raised when registering an email that already exists."""


class AdminRegistrationForbiddenError(AuthError):
    """Raised if public registration attempts to create an admin account."""


class InvalidCredentialsError(AuthError):
    """Raised on login failure (generic message prevents account enumeration)."""


class InactiveAccountError(AuthError):
    """Raised when an inactive user attempts to authenticate or refresh."""


class InvalidRefreshTokenError(AuthError):
    """Raised when a refresh token is missing, malformed, expired, or revoked."""


class RefreshTokenReuseError(InvalidRefreshTokenError):
    """Raised when an already-revoked refresh token is replayed."""


# ---------------------------------------------------------------------------
# AuthService
# ---------------------------------------------------------------------------
class AuthService:
    """Orchestrates user registration, login, token rotation, and logout."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.user_repo = UserRepository(session)
        self.token_repo = RefreshTokenRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """
        Execute operations atomically. Uses a SAVEPOINT if the caller already
        opened an outer transaction (e.g. isolated tests), or starts a fresh
        database transaction otherwise.
        """
        if self.session.in_transaction():
            async with self.session.begin_nested():
                yield
        else:
            async with self.session.begin():
                yield

    async def register(self, payload: UserRegisterRequest) -> UserRead:
        """
        Register a new Passenger or Driver account safely.

        - Disallows public Admin registration.
        - Enforces password policy without silent truncation.
        - Relies on database unique index `uq_users_email_lower` + IntegrityError
          handling to prevent duplicate-registration race conditions.
        """
        if payload.role == UserRole.ADMIN:
            raise AdminRegistrationForbiddenError(
                "Admin registration is not permitted via public signup."
            )

        validate_password_policy(payload.password)
        normalized_email = payload.email.strip().lower()
        hashed_pw = hash_password(payload.password)

        try:
            async with self._transaction():
                existing = await self.user_repo.get_by_email(normalized_email)
                if existing is not None:
                    raise EmailAlreadyExistsError("An account with this email already exists.")

                user = await self.user_repo.create(
                    email=normalized_email,
                    hashed_password=hashed_pw,
                    role=payload.role,
                    is_active=True,
                )
        except IntegrityError as exc:
            # Handles concurrent duplicate registrations racing past the pre-check
            raise EmailAlreadyExistsError("An account with this email already exists.") from exc

        logger.info("Registered new user id=%s role=%s", user.id, user.role.value)
        return UserRead.model_validate(user)

    async def login(self, payload: UserLoginRequest) -> TokenPairResponse:
        """
        Authenticate a user via email and password and issue a JWT + refresh token pair.

        Uses generic error messages for invalid email/password to prevent account
        enumeration and never logs credentials or raw tokens.
        """
        normalized_email = payload.email.strip().lower()
        now = datetime.now(timezone.utc)

        async with self._transaction():
            user = await self.user_repo.get_by_email(normalized_email)
            if user is None:
                # Run constant-time Argon2id check against dummy hash to prevent timing leaks
                verify_password(payload.password, _DUMMY_PASSWORD_HASH)
                raise InvalidCredentialsError("Invalid email or password.")

            if not verify_password(payload.password, user.hashed_password):
                raise InvalidCredentialsError("Invalid email or password.")

            if not user.is_active:
                raise InactiveAccountError("Account is inactive.")

            raw_refresh_token, refresh_token_hash = generate_refresh_token()
            family_id = uuid.uuid4()
            expires_at = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

            await self.token_repo.create(
                user_id=user.id,
                token_hash=refresh_token_hash,
                family_id=family_id,
                expires_at=expires_at,
            )

            access_token = create_access_token(
                user_id=user.id,
                role=user.role.value,
            )

        logger.info("User login succeeded id=%s family_id=%s", user.id, family_id)
        return TokenPairResponse(
            access_token=access_token,
            refresh_token=raw_refresh_token,
            expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        )

    async def refresh_tokens(self, raw_refresh_token: str) -> TokenPairResponse:
        """
        Atomically rotate a refresh token using PostgreSQL `SELECT ... FOR UPDATE`.

        - Concurrent requests with the same token serialize on the row lock; only
          the first succeeds and subsequent requests detect token reuse.
        - Any reuse of an already-revoked token atomically revokes the entire
          token family (`revoked_at = now`) and commits that revocation before
          raising `RefreshTokenReuseError`.
        """
        if not raw_refresh_token or not isinstance(raw_refresh_token, str):
            raise InvalidRefreshTokenError("Invalid or expired refresh token.")

        token_hash = hash_token(raw_refresh_token)
        now = datetime.now(timezone.utc)

        reuse_detected = False
        revoked_family_id: uuid.UUID | None = None
        expired = False
        inactive_user = False
        token_pair: TokenPairResponse | None = None

        async with self._transaction():
            token_record = await self.token_repo.get_by_hash_for_update(token_hash)
            if token_record is None:
                raise InvalidRefreshTokenError("Invalid or expired refresh token.")

            if token_record.revoked_at is not None:
                # Reuse detected: revoke the entire family and let transaction COMMIT
                await self.token_repo.revoke_family(token_record.family_id, revoked_at=now)
                reuse_detected = True
                revoked_family_id = token_record.family_id
            elif token_record.expires_at <= now:
                expired = True
            else:
                user = await self.user_repo.get_by_id(token_record.user_id)
                if user is None or not user.is_active:
                    await self.token_repo.revoke_family(token_record.family_id, revoked_at=now)
                    inactive_user = True
                    revoked_family_id = token_record.family_id
                else:
                    new_raw_token, new_token_hash = generate_refresh_token()
                    new_expires_at = now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)

                    new_record = await self.token_repo.create(
                        user_id=user.id,
                        token_hash=new_token_hash,
                        family_id=token_record.family_id,
                        expires_at=new_expires_at,
                    )
                    token_record.revoked_at = now
                    token_record.replaced_by_id = new_record.id
                    await self.session.flush()

                    access_token = create_access_token(
                        user_id=user.id,
                        role=user.role.value,
                    )
                    token_pair = TokenPairResponse(
                        access_token=access_token,
                        refresh_token=new_raw_token,
                        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
                    )

        # Exceptions raised OUTSIDE the transaction block so family revocation commits
        if reuse_detected:
            logger.warning(
                "Refresh token reuse detected; revoked family_id=%s",
                revoked_family_id,
            )
            raise RefreshTokenReuseError("Invalid or expired refresh token.")
        if expired:
            raise InvalidRefreshTokenError("Invalid or expired refresh token.")
        if inactive_user:
            logger.info("Revoked family_id=%s for inactive/missing user", revoked_family_id)
            raise InactiveAccountError("Account is inactive.")

        assert token_pair is not None
        return token_pair

    async def logout(self, raw_refresh_token: str) -> LogoutResponse:
        """
        Idempotently revoke the refresh-token family associated with `raw_refresh_token`.

        Does not require an access token and never leaks whether the supplied
        token existed, was expired, or was already revoked.
        """
        if not raw_refresh_token or not isinstance(raw_refresh_token, str):
            return LogoutResponse()

        token_hash = hash_token(raw_refresh_token)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            token_record = await self.token_repo.get_by_hash_for_update(token_hash)
            if token_record is not None:
                await self.token_repo.revoke_family(token_record.family_id, revoked_at=now)

        return LogoutResponse()
