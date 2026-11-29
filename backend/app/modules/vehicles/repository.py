"""
RideFlow — Vehicles Repository (Milestone 5, Phase 3)

Persistence-only data access layer for `Vehicle` entities.
All ownership queries strictly scope by `(vehicle_id, driver_profile_id)`.
"""

from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
    normalize_registration_number,
    normalize_vin,
)


class VehicleRepository:
    """Data-access layer for Vehicle records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        driver_profile_id: uuid.UUID,
        make: str,
        model: str,
        year: int,
        color: str,
        vehicle_type: VehicleType,
        registration_number: str,
        seating_capacity: int,
        vin: str | None = None,
        is_primary: bool = False,
        is_active: bool = True,
        verification_status: VehicleVerificationStatus = VehicleVerificationStatus.PENDING,
    ) -> Vehicle:
        """Create and flush a new Vehicle record."""
        vehicle = Vehicle(
            driver_profile_id=driver_profile_id,
            make=make,
            model=model,
            year=year,
            color=color,
            vehicle_type=vehicle_type,
            registration_number=registration_number,
            vin=vin,
            seating_capacity=seating_capacity,
            is_primary=is_primary,
            is_active=is_active,
            verification_status=verification_status,
        )
        self.session.add(vehicle)
        await self.session.flush()
        return vehicle

    async def get_owned_by_id(
        self,
        vehicle_id: uuid.UUID,
        driver_profile_id: uuid.UUID,
    ) -> Vehicle | None:
        """Fetch a vehicle scoped strictly to both `vehicle_id` and `driver_profile_id`."""
        stmt = select(Vehicle).where(
            Vehicle.id == vehicle_id,
            Vehicle.driver_profile_id == driver_profile_id,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_owned_for_update(
        self,
        vehicle_id: uuid.UUID,
        driver_profile_id: uuid.UUID,
    ) -> Vehicle | None:
        """
        Fetch an owned vehicle with a PostgreSQL row-level lock (`SELECT ... FOR UPDATE`).
        Callers must lock the parent `DriverProfile` row first to prevent deadlocks.
        """
        stmt = (
            select(Vehicle)
            .where(
                Vehicle.id == vehicle_id,
                Vehicle.driver_profile_id == driver_profile_id,
            )
            .with_for_update()
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_by_driver(
        self,
        driver_profile_id: uuid.UUID,
        *,
        include_inactive: bool = False,
    ) -> list[Vehicle]:
        """List vehicles owned by a driver ordered by primary, active, and recency."""
        stmt = select(Vehicle).where(Vehicle.driver_profile_id == driver_profile_id)
        if not include_inactive:
            stmt = stmt.where(Vehicle.is_active.is_(True))
        stmt = stmt.order_by(
            Vehicle.is_primary.desc(),
            Vehicle.is_active.desc(),
            Vehicle.created_at.desc(),
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def has_any_vehicle(self, driver_profile_id: uuid.UUID) -> bool:
        """Return True if the driver has ever registered at least one vehicle."""
        stmt = select(Vehicle.id).where(
            Vehicle.driver_profile_id == driver_profile_id
        ).limit(1)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def get_primary_for_update(
        self, driver_profile_id: uuid.UUID
    ) -> Vehicle | None:
        """Lock and return the driver's current primary vehicle, if any."""
        stmt = (
            select(Vehicle)
            .where(
                Vehicle.driver_profile_id == driver_profile_id,
                Vehicle.is_primary.is_(True),
            )
            .with_for_update()
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_active_by_registration(
        self, registration_number: str
    ) -> Vehicle | None:
        """Fetch an active vehicle matching the normalized registration number."""
        normalized = normalize_registration_number(registration_number)
        stmt = select(Vehicle).where(
            Vehicle.is_active.is_(True),
            func.upper(func.btrim(Vehicle.registration_number)) == normalized,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_active_by_vin(self, vin: str) -> Vehicle | None:
        """Fetch an active vehicle matching the normalized VIN."""
        normalized = normalize_vin(vin)
        stmt = select(Vehicle).where(
            Vehicle.is_active.is_(True),
            Vehicle.vin.is_not(None),
            func.upper(func.btrim(Vehicle.vin)) == normalized,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def has_eligible_primary_vehicle(
        self, driver_profile_id: uuid.UUID
    ) -> bool:
        """
        Return True only when the driver owns an active, primary, verified vehicle.
        """
        stmt = (
            select(Vehicle.id)
            .where(
                Vehicle.driver_profile_id == driver_profile_id,
                Vehicle.is_primary.is_(True),
                Vehicle.is_active.is_(True),
                Vehicle.verification_status == VehicleVerificationStatus.VERIFIED,
            )
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none() is not None

    async def update(self, vehicle: Vehicle, **fields: Any) -> Vehicle:
        """Apply field updates to an existing Vehicle and flush."""
        for key, value in fields.items():
            setattr(vehicle, key, value)
        await self.session.flush()
        return vehicle
