"""
RideFlow — Vehicles Service & Eligibility Adapter (Milestone 5, Phase 3)

Implements:
- Vehicle registration (first registered vehicle automatically becomes primary)
- Ownership-scoped retrieval and listing
- Partial updates with verification compliance resets
- Atomic primary vehicle switching (`DriverProfile` row locked first)
- Soft deactivation preserving historical records
- DatabaseVehicleEligibilityChecker implementing Phase 2's VehicleEligibilityChecker
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.drivers.models import DriverAvailabilityStatus, DriverProfile
from app.modules.drivers.repository import DriverRepository
from app.modules.drivers.sessions import sync_availability_session_in_tx
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleVerificationStatus,
)
from app.modules.vehicles.repository import VehicleRepository
from app.modules.vehicles.schemas import (
    VehicleCreate,
    VehicleListResponse,
    VehicleRead,
    VehicleUpdate,
)

logger = logging.getLogger(__name__)

_COMPLIANCE_FIELDS = frozenset(
    {
        "make",
        "model",
        "year",
        "color",
        "vehicle_type",
        "registration_number",
        "vin",
        "seating_capacity",
    }
)


# ---------------------------------------------------------------------------
# Domain Exceptions (mapped to HTTP responses in vehicles/router.py)
# ---------------------------------------------------------------------------
class VehicleError(Exception):
    """Base exception for vehicle domain operations."""


class UnauthorizedVehicleRoleError(VehicleError):
    """Raised when a non-driver user accesses vehicle operations."""


class DriverProfileMissingError(VehicleError):
    """Raised when a driver attempts vehicle operations before creating a profile."""


class VehicleNotFoundError(VehicleError):
    """Raised when a vehicle does not exist or is not owned by the driver."""


class DuplicateVehicleIdentityError(VehicleError):
    """Raised when an active registration number or VIN conflicts with another vehicle."""


class InvalidVehicleStateError(VehicleError):
    """Raised on invalid vehicle lifecycle or driver ON_TRIP state transitions."""


# ---------------------------------------------------------------------------
# Phase 3 Real Eligibility Checker (replaces Phase 2 fail-closed stub)
# ---------------------------------------------------------------------------
class DatabaseVehicleEligibilityChecker:
    """
    PostgreSQL-backed `VehicleEligibilityChecker` implementation.

    Fails closed (`False`) unless the `DriverProfile` owns an active,
    primary, and verified vehicle.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.repo = VehicleRepository(session)

    async def has_eligible_vehicle(self, driver_id: uuid.UUID) -> bool:
        """Return True iff the given `driver_profile_id` has an active verified primary vehicle."""
        return await self.repo.has_eligible_primary_vehicle(driver_id)


# ---------------------------------------------------------------------------
# Vehicle Service
# ---------------------------------------------------------------------------
class VehicleService:
    """Orchestrates driver-owned vehicles, primary switching, and compliance."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = VehicleRepository(session)
        self.driver_repo = DriverRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """Explicitly commit on clean exit and roll back on errors."""
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _ensure_driver(user: User) -> None:
        if user.role != UserRole.DRIVER:
            raise UnauthorizedVehicleRoleError(
                "Only driver accounts can access vehicle operations."
            )

    async def _require_driver_profile(self, user: User) -> DriverProfile:
        self._ensure_driver(user)
        profile = await self.driver_repo.get_by_user_id(user.id)
        if profile is None:
            raise DriverProfileMissingError(
                "Driver profile not found. Create a driver profile first."
            )
        return profile

    async def _lock_driver_profile(self, user: User) -> DriverProfile:
        self._ensure_driver(user)
        profile = await self.driver_repo.get_by_user_id_for_update(user.id)
        if profile is None:
            raise DriverProfileMissingError(
                "Driver profile not found. Create a driver profile first."
            )
        return profile

    async def _ensure_active_uniqueness(
        self,
        *,
        registration_number: str | None = None,
        vin: str | None = None,
        exclude_vehicle_id: uuid.UUID | None = None,
    ) -> None:
        if registration_number is not None:
            existing_reg = await self.repo.get_active_by_registration(
                registration_number
            )
            if existing_reg is not None and existing_reg.id != exclude_vehicle_id:
                raise DuplicateVehicleIdentityError(
                    "An active vehicle with this registration number is already registered."
                )

        if vin is not None:
            existing_vin = await self.repo.get_active_by_vin(vin)
            if existing_vin is not None and existing_vin.id != exclude_vehicle_id:
                raise DuplicateVehicleIdentityError(
                    "An active vehicle with this VIN is already registered."
                )

    async def register_vehicle(
        self,
        user: User,
        payload: VehicleCreate,
    ) -> VehicleRead:
        """
        Register a new vehicle owned by the driver.
        The first registered vehicle automatically becomes primary (`is_primary=True`),
        while additional vehicles default to `is_primary=False`.
        """
        self._ensure_driver(user)

        try:
            async with self._transaction():
                # Lock parent DriverProfile first so first-vehicle primary check is race-free
                driver_profile = await self._lock_driver_profile(user)

                await self._ensure_active_uniqueness(
                    registration_number=payload.registration_number,
                    vin=payload.vin,
                )

                is_first_vehicle = not await self.repo.has_any_vehicle(
                    driver_profile.id
                )

                vehicle = await self.repo.create(
                    driver_profile_id=driver_profile.id,
                    make=payload.make,
                    model=payload.model,
                    year=payload.year,
                    color=payload.color,
                    vehicle_type=payload.vehicle_type,
                    registration_number=payload.registration_number,
                    vin=payload.vin,
                    seating_capacity=payload.seating_capacity,
                    is_primary=is_first_vehicle,
                    is_active=True,
                    verification_status=VehicleVerificationStatus.PENDING,
                )
                await self.session.refresh(vehicle)
        except IntegrityError as exc:
            raise DuplicateVehicleIdentityError(
                "Vehicle registration conflicts with an existing active vehicle or primary slot."
            ) from exc

        logger.info(
            "Registered vehicle id=%s driver_profile_id=%s is_primary=%s",
            vehicle.id,
            driver_profile.id,
            vehicle.is_primary,
        )
        return VehicleRead.model_validate(vehicle)

    async def list_vehicles(
        self,
        user: User,
        *,
        include_inactive: bool = False,
    ) -> VehicleListResponse:
        """List vehicles belonging strictly to the authenticated driver."""
        driver_profile = await self._require_driver_profile(user)
        vehicles = await self.repo.list_by_driver(
            driver_profile.id,
            include_inactive=include_inactive,
        )
        items = [VehicleRead.model_validate(v) for v in vehicles]
        primary_id = next((v.id for v in items if v.is_primary), None)
        return VehicleListResponse(
            items=items,
            total=len(items),
            primary_vehicle_id=primary_id,
        )

    async def get_vehicle(
        self,
        user: User,
        vehicle_id: uuid.UUID,
    ) -> VehicleRead:
        """Fetch a single vehicle scoped to the authenticated driver."""
        driver_profile = await self._require_driver_profile(user)
        vehicle = await self.repo.get_owned_by_id(vehicle_id, driver_profile.id)
        if vehicle is None:
            raise VehicleNotFoundError("Vehicle not found.")
        return VehicleRead.model_validate(vehicle)

    async def update_vehicle(
        self,
        user: User,
        vehicle_id: uuid.UUID,
        payload: VehicleUpdate,
    ) -> VehicleRead:
        """
        Partially update an active, non-suspended vehicle.
        Enforces verification compliance resets and driver availability consistency.
        """
        self._ensure_driver(user)
        updates = payload.model_dump(exclude_unset=True)

        try:
            async with self._transaction():
                # Always lock DriverProfile first to preserve canonical lock hierarchy
                driver_profile = await self._lock_driver_profile(user)
                vehicle = await self.repo.get_owned_for_update(
                    vehicle_id, driver_profile.id
                )
                if vehicle is None:
                    raise VehicleNotFoundError("Vehicle not found.")

                if not vehicle.is_active:
                    raise InvalidVehicleStateError(
                        "Inactive vehicles cannot be modified."
                    )
                if vehicle.verification_status == VehicleVerificationStatus.SUSPENDED:
                    raise InvalidVehicleStateError(
                        "Suspended vehicles cannot be modified."
                    )

                if (
                    vehicle.is_primary
                    and updates
                    and driver_profile.availability_status
                    == DriverAvailabilityStatus.ON_TRIP
                ):
                    raise InvalidVehicleStateError(
                        "Cannot modify primary vehicle while on an active trip."
                    )

                await self._ensure_active_uniqueness(
                    registration_number=updates.get("registration_number"),
                    vin=updates.get("vin"),
                    exclude_vehicle_id=vehicle.id,
                )

                compliance_changed = any(
                    field in updates and updates[field] != getattr(vehicle, field)
                    for field in _COMPLIANCE_FIELDS
                )

                if updates:
                    await self.repo.update(vehicle, **updates)

                if compliance_changed and (
                    vehicle.verification_status == VehicleVerificationStatus.VERIFIED
                ):
                    vehicle.verification_status = VehicleVerificationStatus.PENDING
                    vehicle.rejection_reason = None
                    if (
                        vehicle.is_primary
                        and driver_profile.availability_status
                        == DriverAvailabilityStatus.ONLINE
                    ):
                        driver_profile.availability_status = (
                            DriverAvailabilityStatus.OFFLINE
                        )
                        await sync_availability_session_in_tx(
                            self.session,
                            driver_profile=driver_profile,
                            previous_status=DriverAvailabilityStatus.ONLINE,
                            new_status=DriverAvailabilityStatus.OFFLINE,
                            at=datetime.now(timezone.utc),
                            end_reason="vehicle_compliance_updated",
                        )
                elif (
                    updates
                    and vehicle.verification_status
                    == VehicleVerificationStatus.REJECTED
                ):
                    vehicle.verification_status = VehicleVerificationStatus.PENDING
                    vehicle.rejection_reason = None

                await self.session.flush()
                await self.session.refresh(vehicle)
        except IntegrityError as exc:
            raise DuplicateVehicleIdentityError(
                "Registration number or VIN conflicts with another active vehicle."
            ) from exc

        return VehicleRead.model_validate(vehicle)

    async def set_primary_vehicle(
        self,
        user: User,
        vehicle_id: uuid.UUID,
    ) -> VehicleRead:
        """
        Atomically promote an active, non-suspended vehicle to primary,
        demoting any previous primary vehicle and maintaining ONLINE consistency.
        """
        self._ensure_driver(user)

        async with self._transaction():
            # Step 1: Lock DriverProfile first
            driver_profile = await self._lock_driver_profile(user)

            # Step 2: Reject while ON_TRIP
            if (
                driver_profile.availability_status
                == DriverAvailabilityStatus.ON_TRIP
            ):
                raise InvalidVehicleStateError(
                    "Cannot switch primary vehicle while on an active trip."
                )

            # Step 3-4: Lock target vehicle and verify ownership
            target = await self.repo.get_owned_for_update(
                vehicle_id, driver_profile.id
            )
            if target is None:
                raise VehicleNotFoundError("Vehicle not found.")

            # Step 5: Reject inactive or suspended vehicles
            if not target.is_active:
                raise InvalidVehicleStateError(
                    "Inactive vehicles cannot be set as primary."
                )
            if target.verification_status == VehicleVerificationStatus.SUSPENDED:
                raise InvalidVehicleStateError(
                    "Suspended vehicles cannot be set as primary."
                )

            # Step 6-8: Demote existing primary vehicle and flush before promotion
            current_primary = await self.repo.get_primary_for_update(
                driver_profile.id
            )
            if current_primary is not None and current_primary.id != target.id:
                current_primary.is_primary = False
                await self.session.flush()

            # Step 9-10: Promote target and flush
            if not target.is_primary:
                target.is_primary = True
                await self.session.flush()

            # Step 11: Apply availability consistency rules
            if (
                driver_profile.availability_status == DriverAvailabilityStatus.ONLINE
                and target.verification_status != VehicleVerificationStatus.VERIFIED
            ):
                driver_profile.availability_status = DriverAvailabilityStatus.OFFLINE
                await sync_availability_session_in_tx(
                    self.session,
                    driver_profile=driver_profile,
                    previous_status=DriverAvailabilityStatus.ONLINE,
                    new_status=DriverAvailabilityStatus.OFFLINE,
                    at=datetime.now(timezone.utc),
                    end_reason="unverified_primary_vehicle",
                )
                await self.session.flush()

            await self.session.refresh(target)

        logger.info(
            "Set primary vehicle id=%s driver_profile_id=%s",
            target.id,
            driver_profile.id,
        )
        return VehicleRead.model_validate(target)

    async def deactivate_vehicle(
        self,
        user: User,
        vehicle_id: uuid.UUID,
    ) -> VehicleRead:
        """
        Idempotently soft-deactivate an owned vehicle without auto-promoting others.
        Forces an ONLINE driver OFFLINE when deactivating the primary vehicle, and
        rejects deactivation of the primary vehicle while ON_TRIP.
        """
        self._ensure_driver(user)

        async with self._transaction():
            driver_profile = await self._lock_driver_profile(user)
            vehicle = await self.repo.get_owned_for_update(
                vehicle_id, driver_profile.id
            )
            if vehicle is None:
                raise VehicleNotFoundError("Vehicle not found.")

            # Idempotent for already inactive vehicles
            if not vehicle.is_active:
                return VehicleRead.model_validate(vehicle)

            if (
                vehicle.is_primary
                and driver_profile.availability_status
                == DriverAvailabilityStatus.ON_TRIP
            ):
                raise InvalidVehicleStateError(
                    "Cannot deactivate primary vehicle while on an active trip."
                )

            was_primary = vehicle.is_primary
            vehicle.is_active = False
            vehicle.is_primary = False

            if (
                was_primary
                and driver_profile.availability_status
                == DriverAvailabilityStatus.ONLINE
            ):
                driver_profile.availability_status = DriverAvailabilityStatus.OFFLINE
                await sync_availability_session_in_tx(
                    self.session,
                    driver_profile=driver_profile,
                    previous_status=DriverAvailabilityStatus.ONLINE,
                    new_status=DriverAvailabilityStatus.OFFLINE,
                    at=datetime.now(timezone.utc),
                    end_reason="primary_vehicle_deactivated",
                )

            await self.session.flush()
            await self.session.refresh(vehicle)

        logger.info(
            "Deactivated vehicle id=%s driver_profile_id=%s was_primary=%s",
            vehicle.id,
            driver_profile.id,
            was_primary,
        )
        return VehicleRead.model_validate(vehicle)
