"""
RideFlow — Drivers Service (Milestone 5, Phase 2)

Implements driver profile draft creation, partial updates, compliance resets,
application submission/resubmission, and availability state management.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging
import math
from typing import Protocol
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import atomic_upsert_driver_location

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
from app.modules.drivers.sessions import sync_availability_session_in_tx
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


class InvalidLocationTelemetryError(DriverError):
    """Raised when GPS telemetry fails accuracy, freshness, ordering, or speed checks."""


def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute approximate WGS84 surface distance in meters between two coordinates."""
    radius_m = 6_371_000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(d_lambda / 2.0) ** 2)
    )
    return 2.0 * radius_m * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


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
                        previous_availability = profile.availability_status
                        profile.approval_status = DriverApprovalStatus.PENDING
                        profile.onboarding_status = DriverOnboardingStatus.SUBMITTED
                        profile.availability_status = DriverAvailabilityStatus.OFFLINE
                        profile.submitted_at = now
                        await sync_availability_session_in_tx(
                            self.session,
                            driver_profile=profile,
                            previous_status=previous_availability,
                            new_status=DriverAvailabilityStatus.OFFLINE,
                            at=now,
                            end_reason="driver_license_compliance_reset",
                        )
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

            prev_status = profile.availability_status
            now = datetime.now(timezone.utc)
            end_reason: str | None = None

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
                end_reason = "driver_offline"
            elif payload.availability_status == DriverAvailabilityStatus.ONLINE:
                if not user.is_active:
                    raise InactiveDriverAccountError("Account is inactive.")

                blockers = await self._compute_blockers(user, profile)
                if blockers:
                    raise DriverNotEligibleError(" ".join(blockers))

                profile.availability_status = DriverAvailabilityStatus.ONLINE

            from app.modules.drivers.sessions import sync_availability_session_in_tx

            await sync_availability_session_in_tx(
                self.session,
                driver_profile=profile,
                previous_status=prev_status,
                new_status=profile.availability_status,
                at=now,
                end_reason=end_reason,
            )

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

    @staticmethod
    def validate_telemetry_bounds(
        payload: DriverLocationUpdate, now: datetime
    ) -> datetime:
        """
        Validate GPS accuracy and temporal bounds (`recorded_at` age & future skew).
        Returns the effective UTC timestamp (`payload.recorded_at or now`).
        """
        if payload.accuracy_meters is not None and (
            payload.accuracy_meters > settings.TRACKING_MAX_ACCURACY_METERS
        ):
            raise InvalidLocationTelemetryError(
                f"GPS accuracy {payload.accuracy_meters}m exceeds maximum threshold "
                f"({settings.TRACKING_MAX_ACCURACY_METERS}m)."
            )

        if payload.recorded_at is not None:
            if payload.recorded_at < now - timedelta(
                seconds=settings.TRACKING_MAX_AGE_SECONDS
            ):
                raise InvalidLocationTelemetryError(
                    "Location timestamp is stale."
                )
            if payload.recorded_at > now + timedelta(
                seconds=settings.TRACKING_MAX_FUTURE_SKEW_SECONDS
            ):
                raise InvalidLocationTelemetryError(
                    "Location timestamp is too far in the future."
                )

        return payload.recorded_at or now

    @staticmethod
    def evaluate_location_delta(
        *,
        prev_lat: float,
        prev_lon: float,
        prev_recorded_at: datetime | None,
        prev_updated_at: datetime,
        payload: DriverLocationUpdate,
        effective_recorded_at: datetime,
        driver_profile_id: uuid.UUID,
    ) -> bool:
        """
        Check monotonic timestamp order, duplicate jitter suppression, and
        plausible speed between consecutive readings. Returns `True` if duplicate.
        """
        if (
            payload.recorded_at is not None
            and prev_recorded_at is not None
            and payload.recorded_at < prev_recorded_at
        ):
            raise InvalidLocationTelemetryError(
                "Out-of-order location update rejected."
            )

        dist_m = _haversine_meters(
            prev_lat, prev_lon, payload.latitude, payload.longitude
        )
        if (
            payload.recorded_at is not None
            and prev_recorded_at is not None
            and payload.recorded_at == prev_recorded_at
            and dist_m <= settings.TRACKING_DUPLICATE_DISTANCE_METERS
        ):
            return True

        prev_ts = prev_recorded_at or prev_updated_at
        dt_seconds = (effective_recorded_at - prev_ts).total_seconds()
        if dt_seconds >= 1.0:
            implied_speed = dist_m / dt_seconds
            if implied_speed > settings.TRACKING_MAX_PLAUSIBLE_SPEED_MPS:
                logger.warning(
                    "Rejected implausible GPS jump driver_profile_id=%s speed_mps=%.2f",
                    driver_profile_id,
                    implied_speed,
                )
                raise InvalidLocationTelemetryError(
                    "Implausible location jump rejected."
                )
        return False

    async def update_location(
        self,
        user: User,
        payload: DriverLocationUpdate,
    ) -> DriverLocationRead:
        """
        Atomically UPSERT the driver's WGS84 location in PostgreSQL under canonical lock
        order (`User` -> `DriverProfile`), allowed for active, eligible `ONLINE` or
        `ON_TRIP` drivers, then atomically sync latest live state to Redis via Lua.
        """
        self._ensure_driver(user)
        now = datetime.now(timezone.utc)
        effective_recorded_at = self.validate_telemetry_bounds(payload, now)
        is_duplicate = False

        async with self._transaction():
            db_user = await self.user_repo.get_by_id_for_update(user.id)
            if db_user is None or not db_user.is_active:
                raise InactiveDriverAccountError("Account is inactive.")

            profile = await self.repo.get_by_user_id_for_update(db_user.id)
            if profile is None:
                raise DriverProfileNotFoundError("Driver profile not found.")

            if profile.availability_status not in (
                DriverAvailabilityStatus.ONLINE,
                DriverAvailabilityStatus.ON_TRIP,
            ):
                raise DriverNotEligibleError(
                    "Driver must be online or on_trip to update location."
                )

            blockers = await self._compute_blockers(db_user, profile)
            if blockers:
                raise DriverNotEligibleError(" ".join(blockers))

            prev = await self.location_repo.get_by_driver_profile_id(profile.id)
            if prev is not None:
                is_duplicate = self.evaluate_location_delta(
                    prev_lat=prev.latitude,
                    prev_lon=prev.longitude,
                    prev_recorded_at=prev.recorded_at,
                    prev_updated_at=prev.updated_at,
                    payload=payload,
                    effective_recorded_at=effective_recorded_at,
                    driver_profile_id=profile.id,
                )
                if is_duplicate:
                    location = prev

            if not is_duplicate:
                location = await self.location_repo.upsert(
                    driver_profile_id=profile.id,
                    latitude=payload.latitude,
                    longitude=payload.longitude,
                    accuracy_meters=payload.accuracy_meters,
                    speed_mps=payload.speed_mps,
                    heading_deg=payload.heading_deg,
                    recorded_at=payload.recorded_at,
                    updated_at=now,
                )
                if profile.availability_status == DriverAvailabilityStatus.ON_TRIP:
                    from app.modules.tracking.service import TripLocationHistoryService
                    from app.modules.trips.models import TripStatus
                    from app.modules.trips.repository import TripRepository

                    active_trip = await TripRepository(self.session).get_active_for_driver(
                        profile.id
                    )
                    if (
                        active_trip is not None
                        and active_trip.status == TripStatus.IN_PROGRESS
                    ):
                        try:
                            async with self.session.begin_nested():
                                await TripLocationHistoryService(
                                    self.session
                                ).maybe_record_sample(
                                    trip_id=active_trip.id,
                                    driver_profile_id=profile.id,
                                    latitude=payload.latitude,
                                    longitude=payload.longitude,
                                    accuracy_meters=payload.accuracy_meters,
                                    speed_mps=payload.speed_mps,
                                    heading_deg=payload.heading_deg,
                                    recorded_at=effective_recorded_at,
                                    created_at=now,
                                )
                        except Exception as exc:
                            logger.warning(
                                "Failed to persist REST trip_location_history for trip_id=%s: %s",
                                active_trip.id,
                                exc,
                            )

        redis_synced, _ = await atomic_upsert_driver_location(
            driver_profile_id=profile.id,
            latitude=location.latitude,
            longitude=location.longitude,
            accuracy_meters=location.accuracy_meters,
            speed_mps=location.speed_mps,
            heading_deg=location.heading_deg,
            recorded_at_ms=int(effective_recorded_at.timestamp() * 1000),
            updated_at_ms=int(location.updated_at.timestamp() * 1000),
        )

        logger.info(
            "Updated driver location driver_profile_id=%s redis_synced=%s",
            profile.id,
            redis_synced,
        )
        result = DriverLocationRead.model_validate(location)
        result.redis_synced = redis_synced
        result.live_broadcast_sent = False
        return result
