"""
RideFlow — Drivers Repository (Milestone 5, Phase 2)

Persistence-only data access layer for `DriverProfile` entities.
"""

from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.drivers.models import DriverProfile, normalize_license_number


class DriverRepository:
    """Data-access layer for DriverProfile records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_user_id(self, user_id: uuid.UUID) -> DriverProfile | None:
        """Fetch a DriverProfile by owning `user_id`."""
        stmt = select(DriverProfile).where(DriverProfile.user_id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_user_id_for_update(
        self, user_id: uuid.UUID
    ) -> DriverProfile | None:
        """
        Fetch a DriverProfile by `user_id` with a PostgreSQL row-level lock
        (`SELECT ... FOR UPDATE`) for concurrent-safe status transitions.
        """
        stmt = (
            select(DriverProfile)
            .where(DriverProfile.user_id == user_id)
            .with_for_update()
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_phone_number(self, phone_number: str) -> DriverProfile | None:
        """Fetch a DriverProfile by normalized E.164 phone number."""
        stmt = select(DriverProfile).where(
            DriverProfile.phone_number == phone_number.strip()
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_license_identity(
        self,
        *,
        license_country: str,
        license_state: str | None,
        license_number: str,
    ) -> DriverProfile | None:
        """
        Fetch a DriverProfile matching the normalized composite license identity
        (`uq_driver_profiles_license_identity`).
        """
        norm_country = license_country.strip().upper()
        norm_state = (
            license_state.strip().upper()
            if license_state and license_state.strip()
            else ""
        )
        norm_number = normalize_license_number(license_number)

        stmt = select(DriverProfile).where(
            func.upper(func.btrim(DriverProfile.license_country)) == norm_country,
            func.coalesce(func.upper(func.btrim(DriverProfile.license_state)), "")
            == norm_state,
            func.upper(func.btrim(DriverProfile.license_number)) == norm_number,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        full_name: str | None = None,
        phone_number: str | None = None,
        license_number: str | None = None,
        license_state: str | None = None,
        license_country: str | None = None,
        license_expiry_date=None,
        city: str | None = None,
        service_area: str | None = None,
    ) -> DriverProfile:
        """Create and flush a new DriverProfile record."""
        profile = DriverProfile(
            user_id=user_id,
            full_name=full_name,
            phone_number=phone_number,
            license_number=license_number,
            license_state=license_state,
            license_country=license_country,
            license_expiry_date=license_expiry_date,
            city=city,
            service_area=service_area,
        )
        self.session.add(profile)
        await self.session.flush()
        return profile

    async def update(
        self,
        profile: DriverProfile,
        **fields: Any,
    ) -> DriverProfile:
        """Apply field updates to an existing DriverProfile and flush."""
        for key, value in fields.items():
            setattr(profile, key, value)
        await self.session.flush()
        return profile
