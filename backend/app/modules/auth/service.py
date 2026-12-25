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

from fastapi import BackgroundTasks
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
from app.modules.auth.models import AuthTokenPurpose
from app.modules.auth.repository import (
    AuthActionTokenRepository,
    RefreshTokenRepository,
)
from app.modules.auth.schemas import (
    ChangePasswordRequest,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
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
from app.modules.notifications.email_provider import (
    EmailProvider,
    EmailSafetyConfigurationError,
    EmailSendRequest,
)
from app.modules.users.models import User, UserRole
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


class InvalidPasswordResetTokenError(AuthError):
    """Raised when a password reset token is invalid, expired, consumed, or wrong purpose."""


class PasswordReuseError(AuthError):
    """Raised when a new password matches the user's current password."""


class InvalidEmailVerificationTokenError(AuthError):
    """Raised when an email verification token is invalid, expired, consumed, or wrong purpose."""


class EmailNotVerifiedError(AuthError):
    """Raised when login requires verified email and the user has not verified."""


# ---------------------------------------------------------------------------
# AuthService
# ---------------------------------------------------------------------------
class AuthService:
    """Orchestrates user registration, login, token rotation, logout, and password lifecycle."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        email_provider: EmailProvider | None = None,
    ) -> None:
        self.session = session
        self.email_provider = email_provider
        self.user_repo = UserRepository(session)
        self.token_repo = RefreshTokenRepository(session)
        self.action_token_repo = AuthActionTokenRepository(session)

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

    async def register(
        self,
        payload: UserRegisterRequest,
        *,
        background_tasks: BackgroundTasks | None = None,
    ) -> UserRead:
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
        now = datetime.now(timezone.utc)
        raw_verify_token: str | None = None
        verify_token_id: uuid.UUID | None = None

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
                raw_verify_token, verify_token_hash = generate_refresh_token()
                verify_expires_at = now + timedelta(
                    minutes=settings.AUTH_EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES
                )
                verify_record = await self.action_token_repo.create(
                    user_id=user.id,
                    purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                    token_hash=verify_token_hash,
                    expires_at=verify_expires_at,
                )
                verify_token_id = verify_record.id
        except IntegrityError as exc:
            # Handles concurrent duplicate registrations racing past the pre-check
            raise EmailAlreadyExistsError("An account with this email already exists.") from exc

        if (
            raw_verify_token is not None
            and verify_token_id is not None
            and self.email_provider is not None
        ):
            email_req = self._build_verification_email_request(
                user_email=user.email,
                token_id=verify_token_id,
                raw_token=raw_verify_token,
            )
            if background_tasks is not None:
                background_tasks.add_task(
                    self._deliver_auth_email,
                    email_req,
                    user.id,
                    "email verification",
                )
            else:
                await self._deliver_auth_email(
                    email_req,
                    user.id,
                    "email verification",
                )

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

            if settings.AUTH_REQUIRE_EMAIL_VERIFICATION and user.email_verified_at is None:
                raise EmailNotVerifiedError(
                    "Email address must be verified before signing in."
                )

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
                token_version=user.token_version,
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

    async def _deliver_auth_email(
        self,
        email_req: EmailSendRequest,
        target_user_id: uuid.UUID | None,
        purpose_label: str,
    ) -> None:
        if self.email_provider is None:
            return
        try:
            await self.email_provider.send_email(email_req)
        except EmailSafetyConfigurationError as exc:
            logger.warning(
                "Auth %s email skipped for user_id=%s: %s",
                purpose_label,
                target_user_id,
                exc.__class__.__name__,
            )
        except Exception as exc:
            logger.warning(
                "Auth %s email delivery failed for user_id=%s: %s",
                purpose_label,
                target_user_id,
                exc.__class__.__name__,
            )

    def _build_verification_email_request(
        self,
        *,
        user_email: str,
        token_id: uuid.UUID,
        raw_token: str,
    ) -> EmailSendRequest:
        verify_link = f"{settings.FRONTEND_BASE_URL}/verify-email?token={raw_token}"
        ttl_hours = max(1, settings.AUTH_EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES // 60)
        return EmailSendRequest(
            delivery_id=uuid.uuid4(),
            notification_id=token_id,
            recipient_email=user_email,
            subject="Verify your RideFlow email address",
            body_text=(
                "Welcome to RideFlow! Please verify your email address.\n\n"
                f"Use this link within {ttl_hours} hours to verify your account:\n"
                f"{verify_link}\n\n"
                "If you did not create a RideFlow account, you can safely ignore this email."
            ),
            from_address=settings.NOTIFICATION_EMAIL_FROM_ADDRESS,
            idempotency_key=f"auth-email-verification:{token_id}",
        )

    async def forgot_password(
        self,
        payload: ForgotPasswordRequest,
        *,
        background_tasks: BackgroundTasks | None = None,
    ) -> ForgotPasswordResponse:
        """
        Issue a single-use password-reset token and email it to active accounts.

        Always returns an identical generic response regardless of whether the
        email exists or is active, and never logs raw tokens or reset links.
        """
        normalized_email = payload.email.strip().lower()
        now = datetime.now(timezone.utc)
        raw_token: str | None = None
        token_id: uuid.UUID | None = None
        recipient_email: str | None = None
        target_user_id: uuid.UUID | None = None

        async with self._transaction():
            user = await self.user_repo.get_by_email(normalized_email)
            if user is not None and user.is_active:
                await self.action_token_repo.invalidate_unused_for_user(
                    user.id,
                    AuthTokenPurpose.PASSWORD_RESET,
                    used_at=now,
                )
                raw_token, token_hash = generate_refresh_token()
                expires_at = now + timedelta(
                    minutes=settings.AUTH_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES
                )
                token_record = await self.action_token_repo.create(
                    user_id=user.id,
                    purpose=AuthTokenPurpose.PASSWORD_RESET,
                    token_hash=token_hash,
                    expires_at=expires_at,
                )
                token_id = token_record.id
                recipient_email = user.email
                target_user_id = user.id

        if (
            raw_token is not None
            and token_id is not None
            and recipient_email is not None
            and self.email_provider is not None
        ):
            reset_link = f"{settings.FRONTEND_BASE_URL}/reset-password?token={raw_token}"
            ttl_minutes = settings.AUTH_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES
            email_req = EmailSendRequest(
                delivery_id=uuid.uuid4(),
                notification_id=token_id,
                recipient_email=recipient_email,
                subject="Reset your RideFlow password",
                body_text=(
                    "We received a request to reset your RideFlow password.\n\n"
                    f"Use this link within {ttl_minutes} minutes to choose a new password:\n"
                    f"{reset_link}\n\n"
                    "If you did not request a password reset, you can safely ignore this email."
                ),
                from_address=settings.NOTIFICATION_EMAIL_FROM_ADDRESS,
                idempotency_key=f"auth-password-reset:{token_id}",
            )
            if background_tasks is not None:
                background_tasks.add_task(
                    self._deliver_auth_email,
                    email_req,
                    target_user_id,
                    "password reset",
                )
            else:
                await self._deliver_auth_email(
                    email_req,
                    target_user_id,
                    "password reset",
                )

        return ForgotPasswordResponse()

    async def reset_password(
        self, payload: ResetPasswordRequest
    ) -> PasswordResetResponse:
        """
        Atomically consume a single-use password-reset token, update the
        Argon2id password hash, and revoke all active refresh-token sessions.
        """
        if not payload.token or not isinstance(payload.token, str):
            raise InvalidPasswordResetTokenError(
                "Invalid or expired password reset token."
            )

        validate_password_policy(payload.new_password)
        token_hash = hash_token(payload.token)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            token_record = await self.action_token_repo.get_by_hash_for_update(
                token_hash
            )
            if (
                token_record is None
                or token_record.purpose != AuthTokenPurpose.PASSWORD_RESET
                or token_record.used_at is not None
                or token_record.expires_at <= now
            ):
                raise InvalidPasswordResetTokenError(
                    "Invalid or expired password reset token."
                )

            user = await self.user_repo.get_by_id_for_update(token_record.user_id)
            if user is None or not user.is_active:
                raise InactiveAccountError("Account is inactive.")

            token_record.used_at = now
            await self.action_token_repo.invalidate_unused_for_user(
                user.id,
                AuthTokenPurpose.PASSWORD_RESET,
                used_at=now,
            )
            user.hashed_password = hash_password(payload.new_password)
            user.password_changed_at = now
            user.token_version += 1
            await self.token_repo.revoke_all_for_user(user.id, revoked_at=now)
            await self.session.flush()

        logger.info("Password reset completed for user_id=%s", user.id)
        return PasswordResetResponse()

    async def change_password(
        self,
        current_user: User,
        payload: ChangePasswordRequest,
    ) -> PasswordChangeResponse:
        """
        Verify `current_password`, update the Argon2id hash with an 8+ char
        password, and revoke all refresh-token sessions requiring fresh login.
        """
        validate_password_policy(payload.new_password)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            user = await self.user_repo.get_by_id_for_update(current_user.id)
            if user is None or not user.is_active:
                raise InactiveAccountError("Account is inactive.")

            if not verify_password(payload.current_password, user.hashed_password):
                raise InvalidCredentialsError("Current password is incorrect.")

            if verify_password(payload.new_password, user.hashed_password):
                raise PasswordReuseError(
                    "New password must be different from your current password."
                )

            user.hashed_password = hash_password(payload.new_password)
            user.password_changed_at = now
            user.token_version += 1
            sessions_revoked = await self.token_repo.revoke_all_for_user(
                user.id,
                revoked_at=now,
            )
            await self.session.flush()

        logger.info(
            "Password changed for user_id=%s sessions_revoked=%s",
            user.id,
            sessions_revoked,
        )
        return PasswordChangeResponse(sessions_revoked=sessions_revoked)

    async def verify_email(
        self, payload: VerifyEmailRequest
    ) -> VerifyEmailResponse:
        """
        Atomically consume a single-use email-verification token and mark the
        user's email address as verified.
        """
        if not payload.token or not isinstance(payload.token, str):
            raise InvalidEmailVerificationTokenError(
                "Invalid or expired email verification token."
            )

        token_hash = hash_token(payload.token)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            token_record = await self.action_token_repo.get_by_hash_for_update(
                token_hash
            )
            if (
                token_record is None
                or token_record.purpose != AuthTokenPurpose.EMAIL_VERIFICATION
                or token_record.used_at is not None
                or token_record.expires_at <= now
            ):
                raise InvalidEmailVerificationTokenError(
                    "Invalid or expired email verification token."
                )

            user = await self.user_repo.get_by_id_for_update(token_record.user_id)
            if user is None or not user.is_active:
                raise InactiveAccountError("Account is inactive.")

            token_record.used_at = now
            await self.action_token_repo.invalidate_unused_for_user(
                user.id,
                AuthTokenPurpose.EMAIL_VERIFICATION,
                used_at=now,
            )
            if user.email_verified_at is None:
                user.email_verified_at = now
            verified_at = user.email_verified_at
            await self.session.flush()

        logger.info("Email verified for user_id=%s", user.id)
        return VerifyEmailResponse(email_verified_at=verified_at)

    async def resend_verification(
        self,
        payload: ResendVerificationRequest,
        *,
        background_tasks: BackgroundTasks | None = None,
    ) -> ResendVerificationResponse:
        """
        Re-issue an email-verification token for an active unverified account,
        enforcing a resend cooldown and returning a generic anti-enumeration response.
        """
        normalized_email = payload.email.strip().lower()
        now = datetime.now(timezone.utc)
        raw_token: str | None = None
        token_id: uuid.UUID | None = None
        recipient_email: str | None = None
        target_user_id: uuid.UUID | None = None

        async with self._transaction():
            user = await self.user_repo.get_by_email(normalized_email)
            if user is not None:
                # Lock target user row first so concurrent resend requests serialize
                # on the cooldown check and cannot emit duplicate tokens/emails.
                user = await self.user_repo.get_by_id_for_update(user.id)
            if (
                user is not None
                and user.is_active
                and user.email_verified_at is None
            ):
                cooldown_seconds = settings.AUTH_TOKEN_RESEND_COOLDOWN_SECONDS
                if cooldown_seconds > 0:
                    latest = await self.action_token_repo.get_latest_unused_for_user(
                        user.id,
                        AuthTokenPurpose.EMAIL_VERIFICATION,
                        now=now,
                    )
                    if (
                        latest is not None
                        and (now - latest.created_at).total_seconds() < cooldown_seconds
                    ):
                        return ResendVerificationResponse()

                await self.action_token_repo.invalidate_unused_for_user(
                    user.id,
                    AuthTokenPurpose.EMAIL_VERIFICATION,
                    used_at=now,
                )
                raw_token, token_hash = generate_refresh_token()
                expires_at = now + timedelta(
                    minutes=settings.AUTH_EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES
                )
                token_record = await self.action_token_repo.create(
                    user_id=user.id,
                    purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                    token_hash=token_hash,
                    expires_at=expires_at,
                )
                token_id = token_record.id
                recipient_email = user.email
                target_user_id = user.id

        if (
            raw_token is not None
            and token_id is not None
            and recipient_email is not None
            and self.email_provider is not None
        ):
            email_req = self._build_verification_email_request(
                user_email=recipient_email,
                token_id=token_id,
                raw_token=raw_token,
            )
            if background_tasks is not None:
                background_tasks.add_task(
                    self._deliver_auth_email,
                    email_req,
                    target_user_id,
                    "email verification",
                )
            else:
                await self._deliver_auth_email(
                    email_req,
                    target_user_id,
                    "email verification",
                )

        return ResendVerificationResponse()
