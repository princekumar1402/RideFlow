"""
RideFlow — Users Service (Milestone 5, Phase 1)

Implements business logic for:
- Passenger profile retrieval, PUT upsert, and PATCH partial updates
- Phone-number uniqueness checks and conflict mapping
- Atomic user self-deactivation with full refresh-token revocation

NOTE (Phase 2 dependency):
When DriverProfile and DriverAvailabilityStatus are introduced in Phase 2,
self-deactivation should also ensure any active driver profile transitions to
`offline` within the same transaction.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.repository import RefreshTokenRepository
from app.modules.drivers.models import DriverAvailabilityStatus
from app.modules.drivers.repository import DriverRepository
from app.modules.users.models import User, UserRole
from app.modules.users.repository import PassengerProfileRepository, UserRepository
from app.modules.users.schemas import (
    AccountDeactivateRequest,
    AccountDeactivateResponse,
    PassengerProfileRead,
    PassengerProfileUpdate,
    PassengerProfileUpsert,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain Exceptions (mapped to HTTP status codes in users/router.py)
# ---------------------------------------------------------------------------
class UserError(Exception):
    """Base exception for user domain operations."""


class UnauthorizedRoleError(UserError):
    """Raised when a user lacks the required role for an operation."""


class PassengerProfileNotFoundError(UserError):
    """Raised when a PassengerProfile does not exist."""


class PhoneNumberAlreadyExistsError(UserError):
    """Raised when a phone number is already claimed by another profile."""


class DeactivationConfirmationError(UserError):
    """Raised when account deactivation is attempted without explicit confirmation."""


class UserService:
    """Orchestrates passenger profile management and account self-deactivation."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.user_repo = UserRepository(session)
        self.profile_repo = PassengerProfileRepository(session)
        self.driver_repo = DriverRepository(session)
        self.token_repo = RefreshTokenRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """
        Commit changes on clean exit and roll back on error.
        Works even when `get_current_user` already started an implicit read
        transaction on the shared request AsyncSession.
        """
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _ensure_passenger(user: User) -> None:
        if user.role != UserRole.PASSENGER:
            raise UnauthorizedRoleError("Only passenger accounts have a passenger profile.")

    async def _ensure_phone_available(
        self,
        phone_number: str | None,
        *,
        owner_user_id,
    ) -> None:
        if phone_number is None:
            return
        existing = await self.profile_repo.get_by_phone_number(phone_number)
        if existing is not None and existing.user_id != owner_user_id:
            raise PhoneNumberAlreadyExistsError(
                "Phone number is already registered to another profile."
            )

    async def get_passenger_profile(self, user: User) -> PassengerProfileRead:
        """Retrieve the authenticated passenger's profile."""
        self._ensure_passenger(user)
        profile = await self.profile_repo.get_by_user_id(user.id)
        if profile is None:
            raise PassengerProfileNotFoundError("Passenger profile not found.")
        return PassengerProfileRead.model_validate(profile)

    async def upsert_passenger_profile(
        self,
        user: User,
        payload: PassengerProfileUpsert,
    ) -> tuple[PassengerProfileRead, bool]:
        """
        Create or completely replace the authenticated passenger's profile (PUT semantics).
        Returns `(profile_read, created)`.
        """
        self._ensure_passenger(user)
        created = False

        try:
            async with self._transaction():
                await self._ensure_phone_available(
                    payload.phone_number,
                    owner_user_id=user.id,
                )
                profile = await self.profile_repo.get_by_user_id(user.id)
                if profile is None:
                    profile = await self.profile_repo.create(
                        user_id=user.id,
                        full_name=payload.full_name,
                        phone_number=payload.phone_number,
                        emergency_contact_name=payload.emergency_contact_name,
                        emergency_contact_phone=payload.emergency_contact_phone,
                        default_pickup_notes=payload.default_pickup_notes,
                    )
                    created = True
                else:
                    profile = await self.profile_repo.update(
                        profile,
                        full_name=payload.full_name,
                        phone_number=payload.phone_number,
                        emergency_contact_name=payload.emergency_contact_name,
                        emergency_contact_phone=payload.emergency_contact_phone,
                        default_pickup_notes=payload.default_pickup_notes,
                    )
                await self.session.refresh(profile)
        except IntegrityError as exc:
            raise PhoneNumberAlreadyExistsError(
                "Profile conflicts with an existing record (duplicate phone number or profile)."
            ) from exc

        return PassengerProfileRead.model_validate(profile), created

    async def patch_passenger_profile(
        self,
        user: User,
        payload: PassengerProfileUpdate,
    ) -> PassengerProfileRead:
        """
        Partially update an existing passenger profile (PATCH semantics).
        Does not create a profile if none exists.
        """
        self._ensure_passenger(user)
        updates = payload.model_dump(exclude_unset=True)

        try:
            async with self._transaction():
                profile = await self.profile_repo.get_by_user_id(user.id)
                if profile is None:
                    raise PassengerProfileNotFoundError(
                        "Passenger profile not found. Create one first with PUT."
                    )

                if "phone_number" in updates:
                    await self._ensure_phone_available(
                        updates["phone_number"],
                        owner_user_id=user.id,
                    )

                if updates:
                    profile = await self.profile_repo.update(profile, **updates)
                await self.session.refresh(profile)
        except IntegrityError as exc:
            raise PhoneNumberAlreadyExistsError(
                "Phone number is already registered to another profile."
            ) from exc

        return PassengerProfileRead.model_validate(profile)

    async def deactivate_account(
        self,
        user: User,
        payload: AccountDeactivateRequest,
    ) -> AccountDeactivateResponse:
        """
        Atomically deactivate the authenticated user's account and revoke all of
        their active refresh tokens.
        """
        if payload.confirm is not True:
            raise DeactivationConfirmationError(
                "Account deactivation requires confirm=true."
            )

        now = datetime.now(timezone.utc)
        async with self._transaction():
            db_user = await self.user_repo.get_by_id(user.id)
            if db_user is not None:
                db_user.is_active = False
                await self.token_repo.revoke_all_for_user(db_user.id, revoked_at=now)
                if db_user.role == UserRole.DRIVER:
                    driver_profile = await self.driver_repo.get_by_user_id_for_update(
                        db_user.id
                    )
                    if driver_profile is not None:
                        driver_profile.availability_status = (
                            DriverAvailabilityStatus.OFFLINE
                        )
                await self.session.flush()

        logger.info("User self-deactivated id=%s", user.id)
        return AccountDeactivateResponse()
