"""
RideFlow — Drivers Service (Milestone 5, Phase 2)

Implements driver profile draft creation, partial updates, compliance resets,
application submission/resubmission, and availability state management.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
from typing import Protocol
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.repository import DriverLocationRepository, DriverRepository
from app.modules.drivers.schemas import (
    DriverAvailabilityRead,
    DriverAvailabilityUpdate,
    DriverLocationRead,
    DriverLocationUpdate,
    DriverProfileCreate,
    DriverProfileRead,
    DriverProfileUpdate,
)
from app.modules.users.models import User, UserRole
from app.modules.users.repository import UserRepository

logger = logging.getLogger(__name__)

_LICENSE_COMPLIANCE_FIELDS = frozenset(
    {"license_number", "license_state", "license_country", "license_expiry_date"}
)
_MANDATORY_SUBMISSION_FIELDS = (
    "full_name",
    "phone_number",
    "license_number",
    "license_country",
    "license_expiry_date",
    "city",
)


# ---------------------------------------------------------------------------
# Vehicle Eligibility Dependency (Fail-Closed in Phase 2)
# ---------------------------------------------------------------------------
class VehicleEligibilityChecker(Protocol):
    """Port checked before allowing a driver to transition ONLINE."""

    async def has_eligible_vehicle(self, driver_id: uuid.UUID) -> bool:
        """Return True only when the driver owns an eligible active vehicle."""
        ...


class DefaultPhase2VehicleEligibilityChecker:
    """
    Fail-closed Phase 2 implementation.
    Vehicles are implemented in Phase 3, so runtime eligibility is always False.
    """

    async def has_eligible_vehicle(self, driver_id: uuid.UUID) -> bool:
        return False


# ---------------------------------------------------------------------------
# Domain Exceptions (mapped to HTTP status codes in drivers/router.py)
# ---------------------------------------------------------------------------
class DriverError(Exception):
    """Base exception for driver domain operations."""


class UnauthorizedDriverRoleError(DriverError):
    """Raised when a non-driver user accesses driver-only operations."""


class InactiveDriverAccountError(DriverError):
    """Raised when an inactive driver user attempts to go online."""


class DriverProfileAlreadyExistsError(DriverError):
    """Raised when creating a second profile for the same driver user."""


class DriverProfileNotFoundError(DriverError):
    """Raised when a DriverProfile does not exist."""


class DuplicatePhoneOrLicenseError(DriverError):
    """Raised on conflicting phone number or license identity."""


class IncompleteApplicationError(DriverError):
    """Raised when submitting an application missing mandatory fields."""


class ExpiredLicenseError(DriverError):
    """Raised when a license expiry date is not in the future."""


class InvalidOnboardingStateError(DriverError):
    """Raised when submission is invalid for the current onboarding/approval state."""


class DriverNotEligibleError(DriverError):
    """Raised when availability transition or location update violates operational rules."""


class DriverLocationNotFoundError(DriverError):
    """Raised when a driver's stored location has not been recorded yet."""


class DriverService:
    """Orchestrates driver profiles, onboarding, compliance resets, and availability."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        vehicle_checker: VehicleEligibilityChecker | None = None,
    ) -> None:
        self.session = session
        self.repo = DriverRepository(session)
        self.location_repo = DriverLocationRepository(session)
        self.user_repo = UserRepository(session)
        self.vehicle_checker: VehicleEligibilityChecker = (
            vehicle_checker or DefaultPhase2VehicleEligibilityChecker()
        )

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """
        Commit changes on clean exit and roll back on error.
        Safely commits even when `get_current_user` already opened an implicit
        read transaction on the request's AsyncSession.
        """
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _ensure_driver(user: User) -> None:
        if user.role != UserRole.DRIVER:
            raise UnauthorizedDriverRoleError(
                "Only driver accounts can access driver profile operations."
            )

    async def _check_uniqueness(
        self,
        *,
        owner_user_id: uuid.UUID,
        phone_number: str | None,
        license_country: str | None,
        license_state: str | None,
        license_number: str | None,
    ) -> None:
        if phone_number is not None:
            existing_phone = await self.repo.get_by_phone_number(phone_number)
            if existing_phone is not None and existing_phone.user_id != owner_user_id:
                raise DuplicatePhoneOrLicenseError(
                    "Phone number is already registered to another driver profile."
                )

        if license_country is not None and license_number is not None:
            existing_license = await self.repo.get_by_license_identity(
                license_country=license_country,
                license_state=license_state,
                license_number=license_number,
            )
            if existing_license is not None and existing_license.user_id != owner_user_id:
                raise DuplicatePhoneOrLicenseError(
                    "Driver license is already registered to another driver profile."
                )

    async def create_profile(
        self,
        user: User,
        payload: DriverProfileCreate,
    ) -> DriverProfileRead:
        """Create an initial incomplete DriverProfile draft."""
        self._ensure_driver(user)

        try:
            async with self._transaction():
                existing = await self.repo.get_by_user_id(user.id)
                if existing is not None:
                    raise DriverProfileAlreadyExistsError(
                        "Driver profile already exists for this account."
                    )

                await self._check_uniqueness(
                    owner_user_id=user.id,
                    phone_number=payload.phone_number,
                    license_country=payload.license_country,
                    license_state=payload.license_state,
                    license_number=payload.license_number,
                )

                profile = await self.repo.create(
                    user_id=user.id,
                    full_name=payload.full_name,
                    phone_number=payload.phone_number,
                    license_number=payload.license_number,
                    license_state=payload.license_state,
                    license_country=payload.license_country,
                    license_expiry_date=payload.license_expiry_date,
                    city=payload.city,
                    service_area=payload.service_area,
                )
                await self.session.refresh(profile)
        except IntegrityError as exc:
            msg = str(exc.orig).lower() if exc.orig else ""
            if "uq_driver_profiles_user_id" in msg:
                raise DriverProfileAlreadyExistsError(
                    "Driver profile already exists for this account."
                ) from exc
            raise DuplicatePhoneOrLicenseError(
                "Profile conflicts with an existing phone number or driver license."
            ) from exc

        logger.info("Created driver profile id=%s user_id=%s", profile.id, user.id)
        return DriverProfileRead.model_validate(profile)

    async def get_profile(self, user: User) -> DriverProfileRead:
        """Retrieve the authenticated driver's own profile."""
        self._ensure_driver(user)
        profile = await self.repo.get_by_user_id(user.id)
        if profile is None:
            raise DriverProfileNotFoundError("Driver profile not found.")
        return DriverProfileRead.model_validate(profile)

    async def patch_profile(
        self,
        user: User,
        payload: DriverProfileUpdate,
    ) -> DriverProfileRead:
        """
        Partially update an existing DriverProfile and enforce license
        compliance resets when an approved or submitted driver modifies license info.
        """
        self._ensure_driver(user)
        updates = payload.model_dump(exclude_unset=True)

        try:
            async with self._transaction():
                profile = await self.repo.get_by_user_id_for_update(user.id)
                if profile is None:
                    raise DriverProfileNotFoundError("Driver profile not found.")

                merged_phone = updates.get("phone_number", profile.phone_number)
                merged_country = updates.get("license_country", profile.license_country)
                merged_state = updates.get("license_state", profile.license_state)
                merged_number = updates.get("license_number", profile.license_number)

                await self._check_uniqueness(
                    owner_user_id=user.id,
                    phone_number=merged_phone if "phone_number" in updates else None,
                    license_country=merged_country,
                    license_state=merged_state,
                    license_number=merged_number,
                )

                license_changed = any(
                    field in updates and updates[field] != getattr(profile, field)
                    for field in _LICENSE_COMPLIANCE_FIELDS
                )

                if updates:
                    await self.repo.update(profile, **updates)

                # Enforce lifecycle rules for license changes
                if license_changed:
                    now = datetime.now(timezone.utc)
                    if profile.approval_status == DriverApprovalStatus.APPROVED:
                        profile.approval_status = DriverApprovalStatus.PENDING
                        profile.onboarding_status = DriverOnboardingStatus.SUBMITTED
                        profile.availability_status = DriverAvailabilityStatus.OFFLINE
                        profile.submitted_at = now
                    elif profile.onboarding_status == DriverOnboardingStatus.SUBMITTED:
                        profile.submitted_at = now

                await self.session.flush()
                await self.session.refresh(profile)
        except IntegrityError as exc:
            raise DuplicatePhoneOrLicenseError(
                "Phone number or driver license is already registered to another driver."
            ) from exc

        return DriverProfileRead.model_validate(profile)

    async def submit_application(self, user: User) -> DriverProfileRead:
        """
        Validate all mandatory onboarding fields and submit (or resubmit if rejected)
        the driver application for future Admin review.
        """
        self._ensure_driver(user)
        today_utc = datetime.now(timezone.utc).date()

        async with self._transaction():
            profile = await self.repo.get_by_user_id_for_update(user.id)
            if profile is None:
                raise DriverProfileNotFoundError("Driver profile not found.")

            if (
                profile.approval_status == DriverApprovalStatus.APPROVED
                or profile.onboarding_status == DriverOnboardingStatus.COMPLETED
            ):
                raise InvalidOnboardingStateError(
                    "Driver profile is already approved."
                )

            if profile.approval_status == DriverApprovalStatus.SUSPENDED:
                raise InvalidOnboardingStateError(
                    "Suspended driver profiles cannot be submitted."
                )

            if (
                profile.onboarding_status == DriverOnboardingStatus.SUBMITTED
                and profile.approval_status == DriverApprovalStatus.PENDING
            ):
                raise InvalidOnboardingStateError(
                    "Driver application has already been submitted and is pending review."
                )

            missing = [
                field
                for field in _MANDATORY_SUBMISSION_FIELDS
                if getattr(profile, field) is None
            ]
            if missing:
                raise IncompleteApplicationError(
                    f"Missing required onboarding fields: {', '.join(missing)}."
                )

            assert profile.license_expiry_date is not None
            if profile.license_expiry_date <= today_utc:
                raise ExpiredLicenseError(
                    "Cannot submit application with an expired driver license."
                )

            profile.onboarding_status = DriverOnboardingStatus.SUBMITTED
            profile.approval_status = DriverApprovalStatus.PENDING
            profile.availability_status = DriverAvailabilityStatus.OFFLINE
            profile.submitted_at = datetime.now(timezone.utc)
            profile.rejection_reason = None

            await self.session.flush()
            await self.session.refresh(profile)

        logger.info("Driver application submitted profile_id=%s", profile.id)
        return DriverProfileRead.model_validate(profile)

    async def _compute_blockers(
        self,
        user: User,
        profile: DriverProfile,
    ) -> list[str]:
        blockers: list[str] = []
        today_utc = datetime.now(timezone.utc).date()

        if not user.is_active:
            blockers.append("User account is inactive.")
        if profile.approval_status != DriverApprovalStatus.APPROVED:
            blockers.append(
                f"Driver approval status is '{profile.approval_status.value}' (must be 'approved')."
            )
        if profile.onboarding_status != DriverOnboardingStatus.COMPLETED:
            blockers.append(
                f"Driver onboarding status is '{profile.onboarding_status.value}' (must be 'completed')."
            )
        if profile.license_expiry_date is None or profile.license_expiry_date <= today_utc:
            blockers.append("Driver license is missing or expired.")
        if not await self.vehicle_checker.has_eligible_vehicle(profile.id):
            blockers.append("An eligible verified vehicle is required before going online.")

        return blockers

    async def get_availability(self, user: User) -> DriverAvailabilityRead:
        """Return the driver's availability state and server-computed blockers."""
        self._ensure_driver(user)
        profile = await self.repo.get_by_user_id(user.id)
        if profile is None:
            raise DriverProfileNotFoundError("Driver profile not found.")

        blockers = await self._compute_blockers(user, profile)
        return DriverAvailabilityRead(
            availability_status=profile.availability_status,
            approval_status=profile.approval_status,
            onboarding_status=profile.onboarding_status,
            can_go_online=len(blockers) == 0,
            blockers=blockers,
        )

    async def update_availability(
        self,
        user: User,
        payload: DriverAvailabilityUpdate,
    ) -> DriverProfileRead:
        """
        Atomically update operational availability (`online` or `offline`) using
        PostgreSQL `SELECT ... FOR UPDATE` row locking.
        """
        self._ensure_driver(user)

        async with self._transaction():
            profile = await self.repo.get_by_user_id_for_update(user.id)
            if profile is None:
                raise DriverProfileNotFoundError("Driver profile not found.")

            if profile.availability_status == DriverAvailabilityStatus.ON_TRIP:
                raise DriverNotEligibleError(
                    "Cannot change availability while on an active trip."
                )

            if payload.availability_status == DriverAvailabilityStatus.OFFLINE:
                from app.modules.trips.models import TripStatus
                from app.modules.trips.repository import TripRepository

                active_trip = await TripRepository(
                    self.session
                ).get_active_for_driver_for_update(profile.id)
                if active_trip is not None and active_trip.status in (
                    TripStatus.ACCEPTED,
                    TripStatus.IN_PROGRESS,
                ):
                    raise DriverNotEligibleError(
                        "Cannot go offline while assigned to an accepted or in-progress trip."
                    )
                profile.availability_status = DriverAvailabilityStatus.OFFLINE
            elif payload.availability_status == DriverAvailabilityStatus.ONLINE:
                if not user.is_active:
                    raise InactiveDriverAccountError("Account is inactive.")

                blockers = await self._compute_blockers(user, profile)
                if blockers:
                    raise DriverNotEligibleError(" ".join(blockers))

                profile.availability_status = DriverAvailabilityStatus.ONLINE

            await self.session.flush()
            await self.session.refresh(profile)

        return DriverProfileRead.model_validate(profile)

    async def get_location(self, user: User) -> DriverLocationRead:
        """Retrieve the authenticated driver's latest stored WGS84 location."""
        self._ensure_driver(user)
        profile = await self.repo.get_by_user_id(user.id)
        if profile is None:
            raise DriverProfileNotFoundError("Driver profile not found.")
        location = await self.location_repo.get_by_driver_profile_id(profile.id)
        if location is None:
            raise DriverLocationNotFoundError(
                "Driver location has not been recorded yet."
            )
        return DriverLocationRead.model_validate(location)

    async def update_location(
        self,
        user: User,
        payload: DriverLocationUpdate,
    ) -> DriverLocationRead:
        """
        Atomically UPSERT the driver's WGS84 location under canonical lock order
        (`User` -> `DriverProfile`), allowed only for active, eligible, online drivers.
        """
        self._ensure_driver(user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            db_user = await self.user_repo.get_by_id_for_update(user.id)
            if db_user is None or not db_user.is_active:
                raise InactiveDriverAccountError("Account is inactive.")

            profile = await self.repo.get_by_user_id_for_update(db_user.id)
            if profile is None:
                raise DriverProfileNotFoundError("Driver profile not found.")

            if profile.availability_status != DriverAvailabilityStatus.ONLINE:
                raise DriverNotEligibleError(
                    "Driver must be online to update location."
                )

            blockers = await self._compute_blockers(db_user, profile)
            if blockers:
                raise DriverNotEligibleError(" ".join(blockers))

            location = await self.location_repo.upsert(
                driver_profile_id=profile.id,
                latitude=payload.latitude,
                longitude=payload.longitude,
                updated_at=now,
            )

        logger.info("Updated driver location driver_profile_id=%s", profile.id)
        return DriverLocationRead.model_validate(location)
