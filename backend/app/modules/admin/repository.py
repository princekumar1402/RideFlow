"""
RideFlow — Admin Repository (Milestone 5, Phase 4)

Encapsulates Admin read/queue queries, canonical row locking (`DriverProfile` -> `Vehicle`),
and append-only `AdminAuditLog` persistence. No UPDATE or DELETE methods exist for audit logs.
"""

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin.models import (
    AdminAuditAction,
    AdminAuditLog,
    AdminAuditTargetType,
)
from app.modules.dispatch.models import (
    DispatchStatus,
    RideDispatch,
    RideDispatchAttempt,
)
from app.modules.documents.models import (
    KycDocument,
    KycDocumentStatus,
    KycOwnerType,
)
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
from app.modules.payments.models import (
    DiscrepancyStatus,
    DriverPayout,
    FinancialDiscrepancy,
    Payment,
    PaymentStatus,
    PayoutStatus,
    Refund,
    RefundStatus,
)
from app.modules.rides.models import RideRequest, RideRequestStatus, RideType
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import PassengerProfile, User, UserRole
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
        target_user_id: uuid.UUID | None = None,
        target_driver_profile_id: uuid.UUID | None = None,
        target_vehicle_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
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
        if target_user_id is not None:
            filters.append(AdminAuditLog.target_user_id == target_user_id)
        if target_driver_profile_id is not None:
            filters.append(
                AdminAuditLog.target_driver_profile_id == target_driver_profile_id
            )
        if target_vehicle_id is not None:
            filters.append(AdminAuditLog.target_vehicle_id == target_vehicle_id)
        if created_from is not None:
            filters.append(AdminAuditLog.created_at >= created_from)
        if created_to is not None:
            filters.append(AdminAuditLog.created_at <= created_to)

        count_stmt = (
            select(func.count(AdminAuditLog.id))
            .select_from(AdminAuditLog)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = (
            select(AdminAuditLog)
            .where(*filters)
            .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).scalars().all())
        return rows, total

    # ------------------------------------------------------------------
    # Passenger Queries & Locks (M15.1)
    # ------------------------------------------------------------------
    async def list_passengers(
        self,
        *,
        is_active: bool | None = None,
        has_profile: bool | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[User, PassengerProfile | None, int]], int]:
        """Return paginated passenger directory rows with ride counts."""
        filters: list[Any] = [User.role == UserRole.PASSENGER]
        if is_active is not None:
            filters.append(User.is_active == is_active)
        if has_profile is True:
            filters.append(PassengerProfile.id.is_not(None))
        elif has_profile is False:
            filters.append(PassengerProfile.id.is_(None))
        if q and q.strip():
            escaped_q = _escape_like(q.strip())
            pattern = f"%{escaped_q}%"
            filters.append(
                or_(
                    User.email.ilike(pattern, escape="\\"),
                    User.full_name.ilike(pattern, escape="\\"),
                    PassengerProfile.full_name.ilike(pattern, escape="\\"),
                    PassengerProfile.phone_number.ilike(pattern, escape="\\"),
                )
            )

        count_stmt = (
            select(func.count(User.id))
            .select_from(User)
            .outerjoin(PassengerProfile, PassengerProfile.user_id == User.id)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        ride_counts_sq = (
            select(
                RideRequest.passenger_id.label("passenger_id"),
                func.count(RideRequest.id).label("ride_count"),
            )
            .group_by(RideRequest.passenger_id)
            .subquery()
        )

        stmt = (
            select(
                User,
                PassengerProfile,
                func.coalesce(ride_counts_sq.c.ride_count, 0),
            )
            .outerjoin(PassengerProfile, PassengerProfile.user_id == User.id)
            .outerjoin(ride_counts_sq, ride_counts_sq.c.passenger_id == User.id)
            .where(*filters)
            .order_by(User.created_at.desc(), User.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).all())
        return [(row[0], row[1], int(row[2])) for row in rows], total

    async def get_passenger_detail(
        self, user_id: uuid.UUID
    ) -> tuple[User, PassengerProfile | None, int, int, uuid.UUID | None] | None:
        """Fetch passenger user, optional profile, ride/trip counts, and active ride ID."""
        stmt = (
            select(User, PassengerProfile)
            .outerjoin(PassengerProfile, PassengerProfile.user_id == User.id)
            .where(User.id == user_id, User.role == UserRole.PASSENGER)
        )
        row = (await self.session.execute(stmt)).one_or_none()
        if row is None:
            return None
        user, profile = row[0], row[1]

        ride_count = int(
            (
                await self.session.execute(
                    select(func.count(RideRequest.id)).where(
                        RideRequest.passenger_id == user_id
                    )
                )
            ).scalar_one()
        )
        completed_trips_count = int(
            (
                await self.session.execute(
                    select(func.count(Trip.id)).where(
                        Trip.passenger_id == user_id,
                        Trip.status == TripStatus.COMPLETED,
                    )
                )
            ).scalar_one()
        )
        active_ride_id = (
            await self.session.execute(
                select(RideRequest.id)
                .where(
                    RideRequest.passenger_id == user_id,
                    RideRequest.status == RideRequestStatus.REQUESTED,
                )
                .order_by(RideRequest.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return user, profile, ride_count, completed_trips_count, active_ride_id

    async def get_user_by_id_for_update(self, user_id: uuid.UUID) -> User | None:
        """Lock a User row with FOR UPDATE."""
        stmt = select(User).where(User.id == user_id).with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def has_active_passenger_lifecycle(self, user_id: uuid.UUID) -> bool:
        """Return True if passenger has an active ride, dispatch, or trip."""
        active_ride = (
            await self.session.execute(
                select(RideRequest.id)
                .where(
                    RideRequest.passenger_id == user_id,
                    RideRequest.status == RideRequestStatus.REQUESTED,
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if active_ride is not None:
            return True

        active_dispatch = (
            await self.session.execute(
                select(RideDispatch.id)
                .join(RideRequest, RideDispatch.ride_request_id == RideRequest.id)
                .where(
                    RideRequest.passenger_id == user_id,
                    RideDispatch.status.in_(
                        [DispatchStatus.SEARCHING, DispatchStatus.MATCHED]
                    ),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if active_dispatch is not None:
            return True

        active_trip = (
            await self.session.execute(
                select(Trip.id)
                .where(
                    Trip.passenger_id == user_id,
                    Trip.status.in_(
                        [TripStatus.CREATED, TripStatus.ACCEPTED, TripStatus.IN_PROGRESS]
                    ),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        return active_trip is not None

    # ------------------------------------------------------------------
    # Global Operational Lists (M15.2 — Read-Only)
    # ------------------------------------------------------------------
    async def list_rides(
        self,
        *,
        status: RideRequestStatus | None = None,
        ride_type: RideType | None = None,
        passenger_id: uuid.UUID | None = None,
        q: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[RideRequest, str | None, uuid.UUID | None, uuid.UUID | None]], int]:
        """Return paginated global ride requests with safe passenger display name and latest trip/dispatch IDs."""
        filters: list[Any] = []
        if status is not None:
            filters.append(RideRequest.status == status)
        if ride_type is not None:
            filters.append(RideRequest.ride_type == ride_type)
        if passenger_id is not None:
            filters.append(RideRequest.passenger_id == passenger_id)
        if created_from is not None:
            filters.append(RideRequest.created_at >= created_from)
        if created_to is not None:
            filters.append(RideRequest.created_at <= created_to)
        if q and q.strip():
            escaped_q = _escape_like(q.strip())
            pattern = f"%{escaped_q}%"
            filters.append(
                or_(
                    RideRequest.pickup_address.ilike(pattern, escape="\\"),
                    RideRequest.dropoff_address.ilike(pattern, escape="\\"),
                    cast(RideRequest.id, String).ilike(pattern, escape="\\"),
                )
            )

        count_stmt = (
            select(func.count(RideRequest.id))
            .select_from(RideRequest)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        latest_trip_sq = (
            select(
                Trip.ride_request_id.label("ride_request_id"),
                Trip.id.label("trip_id"),
            )
            .distinct(Trip.ride_request_id)
            .order_by(Trip.ride_request_id, Trip.created_at.desc(), Trip.id.desc())
            .subquery()
        )
        latest_dispatch_sq = (
            select(
                RideDispatch.ride_request_id.label("ride_request_id"),
                RideDispatch.id.label("dispatch_id"),
            )
            .distinct(RideDispatch.ride_request_id)
            .order_by(
                RideDispatch.ride_request_id,
                RideDispatch.created_at.desc(),
                RideDispatch.id.desc(),
            )
            .subquery()
        )

        stmt = (
            select(
                RideRequest,
                func.coalesce(PassengerProfile.full_name, User.full_name),
                latest_trip_sq.c.trip_id,
                latest_dispatch_sq.c.dispatch_id,
            )
            .outerjoin(User, User.id == RideRequest.passenger_id)
            .outerjoin(PassengerProfile, PassengerProfile.user_id == RideRequest.passenger_id)
            .outerjoin(latest_trip_sq, latest_trip_sq.c.ride_request_id == RideRequest.id)
            .outerjoin(
                latest_dispatch_sq, latest_dispatch_sq.c.ride_request_id == RideRequest.id
            )
            .where(*filters)
            .order_by(RideRequest.created_at.desc(), RideRequest.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).all())
        return [(row[0], row[1], row[2], row[3]) for row in rows], total

    async def list_trips(
        self,
        *,
        status: TripStatus | None = None,
        passenger_id: uuid.UUID | None = None,
        driver_profile_id: uuid.UUID | None = None,
        q: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[
        list[tuple[Trip, str | None, str | None, str | None, str | None, int | None]],
        int,
    ]:
        """Return paginated global trips with participant display names, addresses, and fare total."""
        filters: list[Any] = []
        if status is not None:
            filters.append(Trip.status == status)
        if passenger_id is not None:
            filters.append(Trip.passenger_id == passenger_id)
        if driver_profile_id is not None:
            filters.append(Trip.driver_profile_id == driver_profile_id)
        if created_from is not None:
            filters.append(Trip.created_at >= created_from)
        if created_to is not None:
            filters.append(Trip.created_at <= created_to)
        if q and q.strip():
            escaped_q = _escape_like(q.strip())
            pattern = f"%{escaped_q}%"
            filters.append(
                or_(
                    RideRequest.pickup_address.ilike(pattern, escape="\\"),
                    RideRequest.dropoff_address.ilike(pattern, escape="\\"),
                    DriverProfile.full_name.ilike(pattern, escape="\\"),
                    PassengerProfile.full_name.ilike(pattern, escape="\\"),
                    User.full_name.ilike(pattern, escape="\\"),
                )
            )

        count_stmt = (
            select(func.count(Trip.id))
            .select_from(Trip)
            .outerjoin(RideRequest, RideRequest.id == Trip.ride_request_id)
            .outerjoin(DriverProfile, DriverProfile.id == Trip.driver_profile_id)
            .outerjoin(PassengerProfile, PassengerProfile.user_id == Trip.passenger_id)
            .outerjoin(User, User.id == Trip.passenger_id)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = (
            select(
                Trip,
                func.coalesce(PassengerProfile.full_name, User.full_name),
                DriverProfile.full_name,
                RideRequest.pickup_address,
                RideRequest.dropoff_address,
                TripFare.total_amount_paise,
            )
            .outerjoin(RideRequest, RideRequest.id == Trip.ride_request_id)
            .outerjoin(DriverProfile, DriverProfile.id == Trip.driver_profile_id)
            .outerjoin(PassengerProfile, PassengerProfile.user_id == Trip.passenger_id)
            .outerjoin(User, User.id == Trip.passenger_id)
            .outerjoin(TripFare, TripFare.trip_id == Trip.id)
            .where(*filters)
            .order_by(Trip.created_at.desc(), Trip.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).all())
        return [(row[0], row[1], row[2], row[3], row[4], row[5]) for row in rows], total

    async def list_dispatches(
        self,
        *,
        status: DispatchStatus | None = None,
        ride_request_id: uuid.UUID | None = None,
        driver_profile_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[tuple[RideDispatch, str | None, int, int | None]], int]:
        """Return paginated global dispatch queue with aggregated attempt stats."""
        filters: list[Any] = []
        if status is not None:
            filters.append(RideDispatch.status == status)
        if ride_request_id is not None:
            filters.append(RideDispatch.ride_request_id == ride_request_id)
        if driver_profile_id is not None:
            filters.append(RideDispatch.driver_profile_id == driver_profile_id)
        if created_from is not None:
            filters.append(RideDispatch.created_at >= created_from)
        if created_to is not None:
            filters.append(RideDispatch.created_at <= created_to)

        count_stmt = (
            select(func.count(RideDispatch.id))
            .select_from(RideDispatch)
            .where(*filters)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        attempt_stats_sq = (
            select(
                RideDispatchAttempt.dispatch_id.label("dispatch_id"),
                func.count(RideDispatchAttempt.id).label("attempt_count"),
                func.max(RideDispatchAttempt.attempt_number).label(
                    "latest_attempt_number"
                ),
            )
            .group_by(RideDispatchAttempt.dispatch_id)
            .subquery()
        )

        stmt = (
            select(
                RideDispatch,
                DriverProfile.full_name,
                func.coalesce(attempt_stats_sq.c.attempt_count, 0),
                attempt_stats_sq.c.latest_attempt_number,
            )
            .outerjoin(
                DriverProfile, DriverProfile.id == RideDispatch.driver_profile_id
            )
            .outerjoin(
                attempt_stats_sq, attempt_stats_sq.c.dispatch_id == RideDispatch.id
            )
            .where(*filters)
            .order_by(RideDispatch.created_at.desc(), RideDispatch.id.desc())
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(stmt)).all())
        return [(row[0], row[1], int(row[2]), row[3]) for row in rows], total

    # ------------------------------------------------------------------
    # Platform Analytics Aggregations (M15.3 — Read-Only)
    # ------------------------------------------------------------------
    async def get_platform_analytics_summary(
        self,
        *,
        cutoff: datetime,
    ) -> dict[str, dict[str, int]]:
        """Execute domain-isolated SQL aggregate queries without row multiplication."""
        passenger_row = (
            await self.session.execute(
                select(
                    func.count(User.id).label("total_passengers"),
                    func.count(User.id)
                    .filter(User.is_active.is_(True))
                    .label("active_passengers"),
                    func.count(User.id)
                    .filter(User.is_active.is_(False))
                    .label("suspended_passengers"),
                ).where(User.role == UserRole.PASSENGER)
            )
        ).one()

        driver_row = (
            await self.session.execute(
                select(
                    func.count(DriverProfile.id).label("total_drivers"),
                    func.count(DriverProfile.id)
                    .filter(DriverProfile.approval_status == DriverApprovalStatus.PENDING)
                    .label("pending_drivers"),
                    func.count(DriverProfile.id)
                    .filter(DriverProfile.approval_status == DriverApprovalStatus.APPROVED)
                    .label("approved_drivers"),
                    func.count(DriverProfile.id)
                    .filter(DriverProfile.approval_status == DriverApprovalStatus.REJECTED)
                    .label("rejected_drivers"),
                    func.count(DriverProfile.id)
                    .filter(
                        DriverProfile.approval_status == DriverApprovalStatus.SUSPENDED
                    )
                    .label("suspended_drivers"),
                    func.count(DriverProfile.id)
                    .filter(
                        DriverProfile.availability_status
                        == DriverAvailabilityStatus.ONLINE
                    )
                    .label("online_drivers"),
                    func.count(DriverProfile.id)
                    .filter(
                        DriverProfile.availability_status
                        == DriverAvailabilityStatus.ON_TRIP
                    )
                    .label("on_trip_drivers"),
                    func.count(DriverProfile.id)
                    .filter(
                        DriverProfile.availability_status
                        == DriverAvailabilityStatus.OFFLINE
                    )
                    .label("offline_drivers"),
                )
            )
        ).one()

        vehicle_row = (
            await self.session.execute(
                select(
                    func.count(Vehicle.id).label("total_vehicles"),
                    func.count(Vehicle.id)
                    .filter(
                        Vehicle.verification_status == VehicleVerificationStatus.PENDING
                    )
                    .label("pending_vehicles"),
                    func.count(Vehicle.id)
                    .filter(
                        Vehicle.verification_status == VehicleVerificationStatus.VERIFIED
                    )
                    .label("verified_vehicles"),
                    func.count(Vehicle.id)
                    .filter(
                        Vehicle.verification_status == VehicleVerificationStatus.REJECTED
                    )
                    .label("rejected_vehicles"),
                    func.count(Vehicle.id)
                    .filter(
                        Vehicle.verification_status
                        == VehicleVerificationStatus.SUSPENDED
                    )
                    .label("suspended_vehicles"),
                    func.count(Vehicle.id)
                    .filter(Vehicle.is_active.is_(True))
                    .label("active_vehicles"),
                )
            )
        ).one()

        ride_row = (
            await self.session.execute(
                select(
                    func.count(RideRequest.id).label("total_rides"),
                    func.count(RideRequest.id)
                    .filter(RideRequest.status == RideRequestStatus.REQUESTED)
                    .label("requested_rides"),
                    func.count(RideRequest.id)
                    .filter(RideRequest.status == RideRequestStatus.COMPLETED)
                    .label("completed_rides"),
                    func.count(RideRequest.id)
                    .filter(RideRequest.status == RideRequestStatus.CANCELLED)
                    .label("cancelled_rides"),
                    func.count(RideRequest.id)
                    .filter(RideRequest.status == RideRequestStatus.EXPIRED)
                    .label("expired_rides"),
                    func.count(RideRequest.id)
                    .filter(RideRequest.created_at >= cutoff)
                    .label("window_rides"),
                )
            )
        ).one()

        trip_row = (
            await self.session.execute(
                select(
                    func.count(Trip.id).label("total_trips"),
                    func.count(Trip.id)
                    .filter(Trip.status == TripStatus.CREATED)
                    .label("created_trips"),
                    func.count(Trip.id)
                    .filter(Trip.status == TripStatus.ACCEPTED)
                    .label("accepted_trips"),
                    func.count(Trip.id)
                    .filter(Trip.status == TripStatus.IN_PROGRESS)
                    .label("in_progress_trips"),
                    func.count(Trip.id)
                    .filter(Trip.status == TripStatus.COMPLETED)
                    .label("completed_trips"),
                    func.count(Trip.id)
                    .filter(Trip.status == TripStatus.CANCELLED)
                    .label("cancelled_trips"),
                    func.count(Trip.id)
                    .filter(Trip.created_at >= cutoff)
                    .label("window_trips"),
                    func.count(Trip.id)
                    .filter(
                        Trip.created_at >= cutoff,
                        Trip.status == TripStatus.COMPLETED,
                    )
                    .label("window_completed_trips"),
                )
            )
        ).one()

        dispatch_row = (
            await self.session.execute(
                select(
                    func.count(RideDispatch.id).label("total_dispatches"),
                    func.count(RideDispatch.id)
                    .filter(RideDispatch.status == DispatchStatus.SEARCHING)
                    .label("searching_dispatches"),
                    func.count(RideDispatch.id)
                    .filter(RideDispatch.status == DispatchStatus.MATCHED)
                    .label("matched_dispatches"),
                    func.count(RideDispatch.id)
                    .filter(RideDispatch.status == DispatchStatus.COMPLETED)
                    .label("completed_dispatches"),
                    func.count(RideDispatch.id)
                    .filter(RideDispatch.status == DispatchStatus.NO_DRIVERS_FOUND)
                    .label("no_drivers_found_dispatches"),
                    func.count(RideDispatch.id)
                    .filter(RideDispatch.status == DispatchStatus.CANCELLED)
                    .label("cancelled_dispatches"),
                    func.count(RideDispatch.id)
                    .filter(RideDispatch.status == DispatchStatus.EXPIRED)
                    .label("expired_dispatches"),
                )
            )
        ).one()

        captured_statuses = (
            PaymentStatus.CAPTURED,
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        )
        payment_row = (
            await self.session.execute(
                select(
                    func.count(Payment.id).label("total_payments"),
                    func.count(Payment.id)
                    .filter(Payment.status.in_(captured_statuses))
                    .label("captured_payments"),
                    func.count(Payment.id)
                    .filter(Payment.status == PaymentStatus.FAILED)
                    .label("failed_payments"),
                    func.coalesce(func.sum(Payment.captured_amount_paise), 0).label(
                        "total_captured_paise"
                    ),
                    func.coalesce(
                        func.sum(Payment.captured_amount_paise).filter(
                            Payment.created_at >= cutoff
                        ),
                        0,
                    ).label("window_captured_paise"),
                )
            )
        ).one()

        refund_row = (
            await self.session.execute(
                select(
                    func.count(Refund.id).label("total_refunds"),
                    func.count(Refund.id)
                    .filter(Refund.status == RefundStatus.SUCCEEDED)
                    .label("succeeded_refunds"),
                    func.count(Refund.id)
                    .filter(
                        Refund.status.in_(
                            (RefundStatus.PENDING, RefundStatus.PROCESSING)
                        )
                    )
                    .label("pending_refunds"),
                    func.count(Refund.id)
                    .filter(Refund.status == RefundStatus.FAILED)
                    .label("failed_refunds"),
                    func.coalesce(
                        func.sum(Refund.amount_paise).filter(
                            Refund.status == RefundStatus.SUCCEEDED
                        ),
                        0,
                    ).label("total_refunded_paise"),
                )
            )
        ).one()

        payout_row = (
            await self.session.execute(
                select(
                    func.count(DriverPayout.id).label("total_payouts"),
                    func.count(DriverPayout.id)
                    .filter(DriverPayout.status == PayoutStatus.PENDING)
                    .label("pending_payouts"),
                    func.count(DriverPayout.id)
                    .filter(DriverPayout.status == PayoutStatus.PAID)
                    .label("paid_payouts"),
                    func.count(DriverPayout.id)
                    .filter(DriverPayout.status == PayoutStatus.FAILED)
                    .label("failed_payouts"),
                    func.coalesce(
                        func.sum(DriverPayout.amount_paise).filter(
                            DriverPayout.status == PayoutStatus.PENDING
                        ),
                        0,
                    ).label("pending_payout_paise"),
                    func.coalesce(
                        func.sum(DriverPayout.amount_paise).filter(
                            DriverPayout.status == PayoutStatus.PAID
                        ),
                        0,
                    ).label("paid_payout_paise"),
                )
            )
        ).one()

        open_discrepancies = int(
            (
                await self.session.execute(
                    select(func.count(FinancialDiscrepancy.id)).where(
                        FinancialDiscrepancy.status == DiscrepancyStatus.OPEN
                    )
                )
            ).scalar_one()
        )

        return {
            "passengers": {k: int(v) for k, v in passenger_row._mapping.items()},
            "drivers": {k: int(v) for k, v in driver_row._mapping.items()},
            "vehicles": {k: int(v) for k, v in vehicle_row._mapping.items()},
            "rides": {k: int(v) for k, v in ride_row._mapping.items()},
            "trips": {k: int(v) for k, v in trip_row._mapping.items()},
            "dispatches": {k: int(v) for k, v in dispatch_row._mapping.items()},
            "payments": {k: int(v) for k, v in payment_row._mapping.items()},
            "refunds": {k: int(v) for k, v in refund_row._mapping.items()},
            "payouts": {k: int(v) for k, v in payout_row._mapping.items()},
            "reconciliation": {"open_discrepancies": open_discrepancies},
        }

    # ------------------------------------------------------------------
    # KYC Document Administration Queries & Locks (Milestone 16.3)
    # ------------------------------------------------------------------
    async def list_kyc_documents(
        self,
        *,
        owner_type: KycOwnerType | None = None,
        status: KycDocumentStatus | None = None,
        category: str | None = None,
        driver_profile_id: uuid.UUID | None = None,
        vehicle_id: uuid.UUID | None = None,
        is_current: bool | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[KycDocument], int]:
        filters: list[Any] = []
        if owner_type is not None:
            filters.append(KycDocument.owner_type == owner_type)
        if status is not None:
            filters.append(KycDocument.status == status)
        if category and category.strip():
            filters.append(KycDocument.document_category == category.strip().lower())
        if driver_profile_id is not None:
            filters.append(KycDocument.driver_profile_id == driver_profile_id)
        if vehicle_id is not None:
            filters.append(KycDocument.vehicle_id == vehicle_id)
        if is_current is not None:
            filters.append(KycDocument.is_current.is_(is_current))

        count_stmt = select(func.count(KycDocument.id)).select_from(KycDocument)
        if filters:
            count_stmt = count_stmt.where(*filters)
        total = int((await self.session.execute(count_stmt)).scalar_one())

        stmt = select(KycDocument)
        if filters:
            stmt = stmt.where(*filters)
        stmt = (
            stmt.order_by(
                KycDocument.created_at.desc(),
                KycDocument.version.desc(),
                KycDocument.id.desc(),
            )
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def get_driver_profile_by_id(
        self, driver_profile_id: uuid.UUID
    ) -> DriverProfile | None:
        stmt = select(DriverProfile).where(DriverProfile.id == driver_profile_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_vehicle_by_id(self, vehicle_id: uuid.UUID) -> Vehicle | None:
        stmt = select(Vehicle).where(Vehicle.id == vehicle_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_driver_kyc_documents(
        self,
        driver_profile_id: uuid.UUID,
        *,
        include_history: bool = False,
    ) -> list[KycDocument]:
        stmt = select(KycDocument).where(
            KycDocument.owner_type == KycOwnerType.DRIVER,
            KycDocument.driver_profile_id == driver_profile_id,
        )
        if not include_history:
            stmt = stmt.where(KycDocument.is_current.is_(True))
        stmt = stmt.order_by(
            KycDocument.document_category.asc(),
            KycDocument.version.desc(),
            KycDocument.created_at.desc(),
            KycDocument.id.desc(),
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_vehicle_kyc_documents(
        self,
        vehicle_id: uuid.UUID,
        *,
        include_history: bool = False,
    ) -> list[KycDocument]:
        stmt = select(KycDocument).where(
            KycDocument.owner_type == KycOwnerType.VEHICLE,
            KycDocument.vehicle_id == vehicle_id,
        )
        if not include_history:
            stmt = stmt.where(KycDocument.is_current.is_(True))
        stmt = stmt.order_by(
            KycDocument.document_category.asc(),
            KycDocument.version.desc(),
            KycDocument.created_at.desc(),
            KycDocument.id.desc(),
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def get_kyc_document_by_id(
        self, document_id: uuid.UUID
    ) -> KycDocument | None:
        stmt = select(KycDocument).where(KycDocument.id == document_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_kyc_document_by_id_for_update(
        self, document_id: uuid.UUID
    ) -> KycDocument | None:
        stmt = (
            select(KycDocument)
            .where(KycDocument.id == document_id)
            .with_for_update()
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_kyc_document_history(
        self, doc: KycDocument
    ) -> list[KycDocument]:
        stmt = select(KycDocument).where(
            KycDocument.owner_type == doc.owner_type,
            KycDocument.driver_profile_id == doc.driver_profile_id,
            KycDocument.document_category == doc.document_category,
        )
        if doc.vehicle_id is None:
            stmt = stmt.where(KycDocument.vehicle_id.is_(None))
        else:
            stmt = stmt.where(KycDocument.vehicle_id == doc.vehicle_id)
        stmt = stmt.order_by(
            KycDocument.version.desc(),
            KycDocument.created_at.desc(),
            KycDocument.id.desc(),
        )
        return list((await self.session.execute(stmt)).scalars().all())
