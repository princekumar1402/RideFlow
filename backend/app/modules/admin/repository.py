"""
RideFlow — Admin Repository (Milestone 5, Phase 4)

Encapsulates Admin read/queue queries, canonical row locking (`DriverProfile` -> `Vehicle`),
and append-only `AdminAuditLog` persistence. No UPDATE or DELETE methods exist for audit logs.
"""

from typing import Any
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin.models import (
    AdminAuditAction,
    AdminAuditLog,
    AdminAuditTargetType,
)
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.users.models import User
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class AdminRepository:
    """Data-access layer for administrative queues, locks, and audit logs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    # ------------------------------------------------------------------
    # Driver Queries & Locks
    # ------------------------------------------------------------------
    async def list_drivers(
        self,
        *,
        approval_status: DriverApprovalStatus | None = None,
        onboarding_status: DriverOnboardingStatus | None = None,
        availability_status: DriverAvailabilityStatus | None = None,
        city: str | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[DriverProfile, User]], int]:
        """Return paginated driver review rows joined with safe User data."""
        filters: list[Any] = []
        if approval_status is not None:
            filters.append(DriverProfile.approval_status == approval_status)
        if onboarding_status is not None:
            filters.append(DriverProfile.onboarding_status == onboarding_status)
        if availability_status is not None:
            filters.append(DriverProfile.availability_status == availability_status)
        if city and city.strip():
            escaped_city = _escape_like(city.strip())
            filters.append(DriverProfile.city.ilike(f"%{escaped_city}%", escape="\\"))
        if q and q.strip():
            escaped_q = _escape_like(q.strip())
            pattern = f"%{escaped_q}%"
            filters.append(
                or_(
                    DriverProfile.full_name.ilike(pattern, escape="\\"),
                    DriverProfile.phone_number.ilike(pattern, escape="\\"),
                    User.email.ilike(pattern, escape="\\"),
                )
            )

        count_stmt = (
            select(func.count(DriverProfile.id))
            .select_from(DriverProfile)
            .join(User, DriverProfile.user_id == User.id)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = (
            select(DriverProfile, User)
            .join(User, DriverProfile.user_id == User.id)
            .where(*filters)
            .order_by(
                DriverProfile.submitted_at.asc().nulls_last(),
                DriverProfile.created_at.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).all())
        return [(row[0], row[1]) for row in rows], total

    async def get_driver_detail(
        self, driver_id: uuid.UUID
    ) -> tuple[DriverProfile, User, list[Vehicle]] | None:
        """Fetch a driver profile, owning User, and associated vehicles."""
        stmt = (
            select(DriverProfile, User)
            .join(User, DriverProfile.user_id == User.id)
            .where(DriverProfile.id == driver_id)
        )
        row = (await self.session.execute(stmt)).one_or_none()
        if row is None:
            return None
        profile, user = row[0], row[1]

        veh_stmt = (
            select(Vehicle)
            .where(Vehicle.driver_profile_id == profile.id)
            .order_by(
                Vehicle.is_primary.desc(),
                Vehicle.is_active.desc(),
                Vehicle.created_at.desc(),
            )
        )
        vehicles = list((await self.session.execute(veh_stmt)).scalars().all())
        return profile, user, vehicles

    async def get_driver_by_id_for_update(
        self, driver_id: uuid.UUID
    ) -> DriverProfile | None:
        """Lock a DriverProfile row by ID (`SELECT ... FOR UPDATE`)."""
        stmt = (
            select(DriverProfile)
            .where(DriverProfile.id == driver_id)
            .with_for_update()
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_user_by_id(self, user_id: uuid.UUID) -> User | None:
        """Load owning User record cleanly."""
        stmt = select(User).where(User.id == user_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    # ------------------------------------------------------------------
    # Vehicle Queries & Canonical Lock Helpers
    # ------------------------------------------------------------------
    async def list_vehicles(
        self,
        *,
        verification_status: VehicleVerificationStatus | None = None,
        vehicle_type: VehicleType | None = None,
        is_active: bool | None = None,
        driver_profile_id: uuid.UUID | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[Vehicle, DriverProfile, User]], int]:
        """Return paginated vehicle review rows joined with driver profile & user."""
        filters: list[Any] = []
        if verification_status is not None:
            filters.append(Vehicle.verification_status == verification_status)
        if vehicle_type is not None:
            filters.append(Vehicle.vehicle_type == vehicle_type)
        if is_active is not None:
            filters.append(Vehicle.is_active.is_(is_active))
        if driver_profile_id is not None:
            filters.append(Vehicle.driver_profile_id == driver_profile_id)
        if q and q.strip():
            escaped_q = _escape_like(q.strip())
            pattern = f"%{escaped_q}%"
            filters.append(
                or_(
                    Vehicle.registration_number.ilike(pattern, escape="\\"),
                    Vehicle.vin.ilike(pattern, escape="\\"),
                    Vehicle.make.ilike(pattern, escape="\\"),
                    Vehicle.model.ilike(pattern, escape="\\"),
                    DriverProfile.full_name.ilike(pattern, escape="\\"),
                )
            )

        count_stmt = (
            select(func.count(Vehicle.id))
            .select_from(Vehicle)
            .join(DriverProfile, Vehicle.driver_profile_id == DriverProfile.id)
            .join(User, DriverProfile.user_id == User.id)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = (
            select(Vehicle, DriverProfile, User)
            .join(DriverProfile, Vehicle.driver_profile_id == DriverProfile.id)
            .join(User, DriverProfile.user_id == User.id)
            .where(*filters)
            .order_by(Vehicle.created_at.asc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).all())
        return [(row[0], row[1], row[2]) for row in rows], total

    async def get_vehicle_detail(
        self, vehicle_id: uuid.UUID
    ) -> tuple[Vehicle, DriverProfile, User] | None:
        """Fetch a vehicle joined with owning DriverProfile and User."""
        stmt = (
            select(Vehicle, DriverProfile, User)
            .join(DriverProfile, Vehicle.driver_profile_id == DriverProfile.id)
            .join(User, DriverProfile.user_id == User.id)
            .where(Vehicle.id == vehicle_id)
        )
        row = (await self.session.execute(stmt)).one_or_none()
        return (row[0], row[1], row[2]) if row is not None else None

    async def get_vehicle_driver_id(self, vehicle_id: uuid.UUID) -> uuid.UUID | None:
        """Unlocked lookup of owning `driver_profile_id` prior to locking DriverProfile."""
        stmt = select(Vehicle.driver_profile_id).where(Vehicle.id == vehicle_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_vehicle_for_update(self, vehicle_id: uuid.UUID) -> Vehicle | None:
        """Lock a Vehicle row (`SELECT ... FOR UPDATE`). Call AFTER locking DriverProfile."""
        stmt = select(Vehicle).where(Vehicle.id == vehicle_id).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    # ------------------------------------------------------------------
    # Append-Only Audit Log Persistence
    # ------------------------------------------------------------------
    async def create_audit_log(
        self,
        *,
        admin_user_id: uuid.UUID,
        target_type: AdminAuditTargetType,
        target_user_id: uuid.UUID | None,
        target_driver_profile_id: uuid.UUID | None,
        target_vehicle_id: uuid.UUID | None,
        action: AdminAuditAction,
        previous_status: str,
        new_status: str,
        reason: str | None = None,
        audit_metadata: dict[str, Any] | None = None,
    ) -> AdminAuditLog:
        """Insert and flush an immutable audit log entry within the active transaction."""
        entry = AdminAuditLog(
            admin_user_id=admin_user_id,
            target_type=target_type,
            target_user_id=target_user_id,
            target_driver_profile_id=target_driver_profile_id,
            target_vehicle_id=target_vehicle_id,
            action=action,
            previous_status=previous_status,
            new_status=new_status,
            reason=reason,
            audit_metadata=audit_metadata,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def list_audit_logs(
        self,
        *,
        action: AdminAuditAction | None = None,
        target_type: AdminAuditTargetType | None = None,
        admin_user_id: uuid.UUID | None = None,
        target_driver_profile_id: uuid.UUID | None = None,
        target_vehicle_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[AdminAuditLog], int]:
        """Query immutable audit logs newest-first with optional filters."""
        filters: list[Any] = []
        if action is not None:
            filters.append(AdminAuditLog.action == action)
        if target_type is not None:
            filters.append(AdminAuditLog.target_type == target_type)
        if admin_user_id is not None:
            filters.append(AdminAuditLog.admin_user_id == admin_user_id)
        if target_driver_profile_id is not None:
            filters.append(
                AdminAuditLog.target_driver_profile_id == target_driver_profile_id
            )
        if target_vehicle_id is not None:
            filters.append(AdminAuditLog.target_vehicle_id == target_vehicle_id)

        count_stmt = (
            select(func.count(AdminAuditLog.id))
            .select_from(AdminAuditLog)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = (
            select(AdminAuditLog)
            .where(*filters)
            .order_by(AdminAuditLog.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows, total
