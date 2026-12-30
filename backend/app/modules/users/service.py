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
from app.modules.dispatch.repository import DispatchRepository
from app.modules.drivers.models import DriverAvailabilityStatus
from app.modules.drivers.repository import DriverRepository
from app.modules.drivers.sessions import sync_availability_session_in_tx
from app.modules.rides.repository import RideRepository
from app.modules.users.models import User, UserRole
from app.modules.users.repository import PassengerProfileRepository, UserRepository
from app.modules.users.schemas import (
    AccountDeactivateRequest,
    AccountDeactivateResponse,
    PassengerProfileRead,
    PassengerProfileUpdate,
    PassengerProfileUpsert,
    UserRead,
    UserSelfUpdateRequest,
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
        self.ride_repo = RideRepository(session)
        self.dispatch_repo = DispatchRepository(session)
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

    async def update_current_user(
        self,
        user: User,
        payload: UserSelfUpdateRequest,
    ) -> UserRead:
        """Update permitted self-service user identity fields (`full_name` only)."""
        async with self._transaction():
            db_user = await self.user_repo.get_by_id_for_update(user.id)
            if db_user is None:
                raise UnauthorizedRoleError("User account not found.")
            if "full_name" in payload.model_fields_set:
                db_user.full_name = payload.full_name
            await self.session.flush()
            await self.session.refresh(db_user)

        logger.info("Updated user identity id=%s", user.id)
        return UserRead.model_validate(db_user)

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
        cancelled_trip_id: uuid.UUID | None = None
        cancelled_trip_reason: str | None = None
        async with self._transaction():
            # Lock User row first (canonical order: User -> DriverProfile / RideRequest)
            db_user = await self.user_repo.get_by_id_for_update(user.id)
            if db_user is not None and db_user.is_active:
                db_user.is_active = False
                db_user.token_version += 1
                await self.token_repo.revoke_all_for_user(db_user.id, revoked_at=now)
                if db_user.role == UserRole.DRIVER:
                    driver_meta = await self.driver_repo.get_by_user_id(db_user.id)
                    if driver_meta is not None:
                        from app.modules.trips.repository import TripRepository
                        from app.modules.trips.service import (
                            cancel_active_trip_for_cascade,
                        )

                        trip_repo = TripRepository(self.session)
                        disp_meta = await self.dispatch_repo.get_active_for_driver(
                            driver_meta.id
                        )
                        trip_meta = await trip_repo.get_active_for_driver(
                            driver_meta.id
                        )
                        ride_id = (
                            trip_meta.ride_request_id
                            if trip_meta is not None
                            else disp_meta.ride_request_id
                            if disp_meta is not None
                            else None
                        )
                        # Canonical lock order: RideRequest -> RideDispatch -> DriverProfile -> Trip
                        ride = (
                            await self.ride_repo.get_by_id_for_update(ride_id)
                            if ride_id is not None
                            else None
                        )
                        active_drv_disp = (
                            await self.dispatch_repo.get_active_for_ride_request_for_update(
                                ride_id
                            )
                            if ride_id is not None
                            else None
                        )
                        driver_profile = await self.driver_repo.get_by_id_for_update(
                            driver_meta.id
                        )
                        if driver_profile is not None:
                            previous_availability = driver_profile.availability_status
                            driver_profile.availability_status = (
                                DriverAvailabilityStatus.OFFLINE
                            )
                            await sync_availability_session_in_tx(
                                self.session,
                                driver_profile=driver_profile,
                                previous_status=previous_availability,
                                new_status=DriverAvailabilityStatus.OFFLINE,
                                at=now,
                                end_reason="account_deactivated",
                            )
                            await self.session.flush()
                        if (
                            active_drv_disp is not None
                            and active_drv_disp.driver_profile_id == driver_meta.id
                        ):
                            from app.modules.dispatch.models import DispatchAttemptOutcome

                            open_attempt = await self.dispatch_repo.get_open_offered_attempt_for_update(
                                active_drv_disp.id
                            )
                            if open_attempt is not None:
                                await self.dispatch_repo.mark_attempt_outcome(
                                    open_attempt,
                                    outcome=DispatchAttemptOutcome.CANCELLED,
                                    responded_at=now,
                                    reason="Driver account deactivated",
                                )
                            await self.dispatch_repo.mark_cancelled(
                                active_drv_disp,
                                cancelled_at=now,
                                cancellation_reason="Driver account deactivated",
                            )
                        if trip_meta is not None:
                            cancelled_trip = await cancel_active_trip_for_cascade(
                                self.session,
                                trip_id=trip_meta.id,
                                cancelled_at=now,
                                reason="Driver account deactivated",
                                force_driver_offline=True,
                            )
                            if cancelled_trip is not None:
                                cancelled_trip_id = cancelled_trip.id
                                cancelled_trip_reason = "Driver account deactivated"
                            if (
                                cancelled_trip is not None
                                and ride is not None
                                and ride.status.value == "requested"
                            ):
                                await self.ride_repo.mark_cancelled(
                                    ride,
                                    cancelled_at=now,
                                    cancellation_reason="Driver account deactivated",
                                )
                elif db_user.role == UserRole.PASSENGER:
                    active_ride = await self.ride_repo.get_active_for_passenger_for_update(
                        db_user.id
                    )
                    if active_ride is not None:
                        await self.ride_repo.mark_cancelled(
                            active_ride,
                            cancelled_at=now,
                            cancellation_reason="Passenger account deactivated",
                        )
                        active_disp = (
                            await self.dispatch_repo.get_active_for_ride_request_for_update(
                                active_ride.id
                            )
                        )
                        if active_disp is not None:
                            from app.modules.dispatch.models import DispatchAttemptOutcome

                            open_attempt = await self.dispatch_repo.get_open_offered_attempt_for_update(
                                active_disp.id
                            )
                            if open_attempt is not None:
                                await self.dispatch_repo.mark_attempt_outcome(
                                    open_attempt,
                                    outcome=DispatchAttemptOutcome.CANCELLED,
                                    responded_at=now,
                                    reason="Passenger account deactivated",
                                )
                            await self.dispatch_repo.mark_cancelled(
                                active_disp,
                                cancelled_at=now,
                                cancellation_reason="Passenger account deactivated",
                            )
                        from app.modules.trips.repository import TripRepository
                        from app.modules.trips.service import (
                            cancel_active_trip_for_cascade,
                        )

                        active_pax_trip = await TripRepository(
                            self.session
                        ).get_by_ride_request_id(active_ride.id)
                        if active_pax_trip is not None:
                            cancelled_pax_trip = await cancel_active_trip_for_cascade(
                                self.session,
                                trip_id=active_pax_trip.id,
                                cancelled_at=now,
                                reason="Passenger account deactivated",
                            )
                            if cancelled_pax_trip is not None:
                                cancelled_trip_id = cancelled_pax_trip.id
                                cancelled_trip_reason = "Passenger account deactivated"
                await self.session.flush()

        # Best-effort cache cleanup and Pub/Sub terminal event after DB commit
        if db_user.role == UserRole.DRIVER:
            driver_profile = await self.driver_repo.get_by_user_id(user.id)
            if driver_profile is not None:
                from app.core.redis import delete_driver_location_from_redis

                await delete_driver_location_from_redis(driver_profile.id)

        if cancelled_trip_id is not None:
            from app.core.redis import publish_trip_event

            await publish_trip_event(
                cancelled_trip_id,
                {
                    "type": "trip_status",
                    "trip_id": str(cancelled_trip_id),
                    "status": "cancelled",
                    "reason": cancelled_trip_reason,
                },
            )

        logger.info("User self-deactivated id=%s", user.id)
        return AccountDeactivateResponse()
