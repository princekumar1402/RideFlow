"""
RideFlow — Users & Passenger Profile Repositories (Milestone 4 & Milestone 5 Phase 1)

Encapsulates async SQLAlchemy persistence for `User` and `PassengerProfile` records.
"""

from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.users.models import PassengerProfile, User, UserRole


class UserRepository:
    """Data-access layer for User entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: uuid.UUID) -> User | None:
        """Fetch a user by primary key UUID."""
        stmt = select(User).where(User.id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_id_for_update(self, user_id: uuid.UUID) -> User | None:
        """
        Fetch a user by primary key UUID with a PostgreSQL row-level lock
        (`SELECT ... FOR UPDATE`), refreshing any cached identity-map attributes.
        """
        stmt = (
            select(User)
            .where(User.id == user_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        """
        Fetch a user by normalized email using the functional lowercase index.
        """
        normalized = email.strip().lower()
        stmt = select(User).where(func.lower(User.email) == normalized)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        email: str,
        hashed_password: str,
        role: UserRole = UserRole.PASSENGER,
        is_active: bool = True,
    ) -> User:
        """
        Create and flush a new User record within the active transaction.
        """
        user = User(
            email=email,
            hashed_password=hashed_password,
            role=role,
            is_active=is_active,
        )
        self.session.add(user)
        await self.session.flush()
        return user

    async def list_active_admin_ids(self) -> list[uuid.UUID]:
        """Return all active ADMIN user IDs ordered deterministically."""
        stmt = (
            select(User.id)
            .where(User.role == UserRole.ADMIN, User.is_active.is_(True))
            .order_by(User.created_at.asc())
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())


class PassengerProfileRepository:
    """Data-access layer for PassengerProfile entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_user_id(self, user_id: uuid.UUID) -> PassengerProfile | None:
        """Fetch a PassengerProfile by its owning `user_id`."""
        stmt = select(PassengerProfile).where(PassengerProfile.user_id == user_id)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_phone_number(self, phone_number: str) -> PassengerProfile | None:
        """Fetch a PassengerProfile by normalized E.164 phone number."""
        stmt = select(PassengerProfile).where(
            PassengerProfile.phone_number == phone_number.strip()
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        full_name: str,
        phone_number: str | None = None,
        emergency_contact_name: str | None = None,
        emergency_contact_phone: str | None = None,
        default_pickup_notes: str | None = None,
    ) -> PassengerProfile:
        """Create and flush a new PassengerProfile record."""
        profile = PassengerProfile(
            user_id=user_id,
            full_name=full_name,
            phone_number=phone_number,
            emergency_contact_name=emergency_contact_name,
            emergency_contact_phone=emergency_contact_phone,
            default_pickup_notes=default_pickup_notes,
        )
        self.session.add(profile)
        await self.session.flush()
        return profile

    async def update(
        self,
        profile: PassengerProfile,
        **fields: Any,
    ) -> PassengerProfile:
        """Apply validated field updates to an existing PassengerProfile and flush."""
        for key, value in fields.items():
            setattr(profile, key, value)
        await self.session.flush()
        return profile
