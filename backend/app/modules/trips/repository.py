"""
RideFlow — Trips Repository (Milestone 8, Phase 1)
"""

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.drivers.models import DriverProfile
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import User


def _trip_hydration_options() -> tuple[Any, ...]:
    """Eager-load relationships needed to hydrate TripRead without N+1 queries."""
    return (
        selectinload(Trip.ride_request),
        selectinload(Trip.passenger).selectinload(User.passenger_profile),
        selectinload(Trip.driver_profile).selectinload(DriverProfile.vehicles),
    )


class TripRepository:
    """Data-access layer for Trip entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_trip(
        self,
        *,
        ride_request_id: uuid.UUID,
        dispatch_id: uuid.UUID,
        passenger_id: uuid.UUID,
        driver_profile_id: uuid.UUID,
        status: TripStatus = TripStatus.CREATED,
    ) -> Trip:
        """Create and flush a new Trip record."""
        trip = Trip(
            ride_request_id=ride_request_id,
            dispatch_id=dispatch_id,
            passenger_id=passenger_id,
            driver_profile_id=driver_profile_id,
            status=status,
        )
        self.session.add(trip)
        await self.session.flush()
        return trip

    async def get_by_id(self, trip_id: uuid.UUID) -> Trip | None:
        """Fetch a Trip by primary key ID."""
        stmt = (
            select(Trip)
            .where(Trip.id == trip_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_hydrated(self, trip_id: uuid.UUID) -> Trip | None:
        """Fetch a Trip by primary key ID with hydration relationships."""
        stmt = (
            select(Trip)
            .options(*_trip_hydration_options())
            .where(Trip.id == trip_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, trip_id: uuid.UUID) -> Trip | None:
        """Lock and fetch a Trip by primary key ID."""
        stmt = (
            select(Trip)
            .where(Trip.id == trip_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_ride_request_id(
        self, ride_request_id: uuid.UUID
    ) -> Trip | None:
        """Fetch the primary (non-cancelled preferred) Trip associated with a RideRequest, if any."""
        stmt = (
            select(Trip)
            .options(*_trip_hydration_options())
            .where(Trip.ride_request_id == ride_request_id)
            .order_by(
                (Trip.status == TripStatus.CANCELLED).asc(),
                Trip.created_at.desc(),
                Trip.id.desc(),
            )
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_dispatch_id(self, dispatch_id: uuid.UUID) -> Trip | None:
        """Fetch the primary (non-cancelled preferred) Trip associated with a RideDispatch, if any."""
        stmt = (
            select(Trip)
            .options(*_trip_hydration_options())
            .where(Trip.dispatch_id == dispatch_id)
            .order_by(
                (Trip.status == TripStatus.CANCELLED).asc(),
                Trip.created_at.desc(),
                Trip.id.desc(),
            )
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_non_cancelled_by_ride_request_id_for_update(
        self, ride_request_id: uuid.UUID
    ) -> Trip | None:
        """Lock and fetch the non-cancelled Trip for a RideRequest, if any."""
        stmt = (
            select(Trip)
            .where(
                Trip.ride_request_id == ride_request_id,
                Trip.status != TripStatus.CANCELLED,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_non_cancelled_by_dispatch_id_for_update(
        self, dispatch_id: uuid.UUID
    ) -> Trip | None:
        """Lock and fetch the non-cancelled Trip for a RideDispatch, if any."""
        stmt = (
            select(Trip)
            .where(
                Trip.dispatch_id == dispatch_id,
                Trip.status != TripStatus.CANCELLED,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_passenger(
        self, passenger_id: uuid.UUID
    ) -> Trip | None:
        """Fetch the passenger's active non-terminal Trip with hydration relationships."""
        stmt = (
            select(Trip)
            .options(*_trip_hydration_options())
            .where(
                Trip.passenger_id == passenger_id,
                Trip.status.in_([
                    TripStatus.CREATED,
                    TripStatus.ACCEPTED,
                    TripStatus.IN_PROGRESS,
                ]),
            )
            .order_by(Trip.created_at.desc(), Trip.id.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_driver(
        self, driver_profile_id: uuid.UUID
    ) -> Trip | None:
        """Fetch the driver's active non-terminal Trip without locking, if any."""
        stmt = (
            select(Trip)
            .where(
                Trip.driver_profile_id == driver_profile_id,
                Trip.status.in_([
                    TripStatus.CREATED,
                    TripStatus.ACCEPTED,
                    TripStatus.IN_PROGRESS,
                ]),
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_driver_hydrated(
        self, driver_profile_id: uuid.UUID
    ) -> Trip | None:
        """Fetch the driver's active non-terminal Trip with hydration relationships."""
        stmt = (
            select(Trip)
            .options(*_trip_hydration_options())
            .where(
                Trip.driver_profile_id == driver_profile_id,
                Trip.status.in_([
                    TripStatus.CREATED,
                    TripStatus.ACCEPTED,
                    TripStatus.IN_PROGRESS,
                ]),
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_trips(
        self,
        *,
        passenger_id: uuid.UUID | None = None,
        driver_profile_id: uuid.UUID | None = None,
        status: TripStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[Trip], int]:
        """List paginated trips with optional role/status filters, newest first."""
        filters: list[Any] = []
        if passenger_id is not None:
            filters.append(Trip.passenger_id == passenger_id)
        if driver_profile_id is not None:
            filters.append(Trip.driver_profile_id == driver_profile_id)
        if status is not None:
            filters.append(Trip.status == status)

        total = int(
            (
                await self.session.execute(
                    select(func.count(Trip.id)).select_from(Trip).where(*filters)
                )
            ).scalar_one()
        )
        stmt = (
            select(Trip)
            .options(*_trip_hydration_options())
            .where(*filters)
            .order_by(Trip.created_at.desc(), Trip.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def get_active_for_driver_for_update(
        self, driver_profile_id: uuid.UUID
    ) -> Trip | None:
        """Lock and return the driver's active non-terminal Trip, if any."""
        stmt = (
            select(Trip)
            .where(
                Trip.driver_profile_id == driver_profile_id,
                Trip.status.in_([
                    TripStatus.CREATED,
                    TripStatus.ACCEPTED,
                    TripStatus.IN_PROGRESS,
                ]),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def mark_accepted(
        self,
        trip: Trip,
        *,
        accepted_at: datetime,
    ) -> Trip:
        """Transition a Trip to ACCEPTED and record acceptance timestamp."""
        trip.status = TripStatus.ACCEPTED
        trip.accepted_at = accepted_at
        await self.session.flush()
        return trip

    async def mark_started(
        self,
        trip: Trip,
        *,
        started_at: datetime,
    ) -> Trip:
        """Transition a Trip to IN_PROGRESS and record start timestamp."""
        trip.status = TripStatus.IN_PROGRESS
        trip.started_at = started_at
        await self.session.flush()
        return trip

    async def mark_completed(
        self,
        trip: Trip,
        *,
        completed_at: datetime,
    ) -> Trip:
        """Transition a Trip to COMPLETED and record completion timestamp."""
        trip.status = TripStatus.COMPLETED
        trip.completed_at = completed_at
        await self.session.flush()
        return trip

    async def mark_cancelled(
        self,
        trip: Trip,
        *,
        cancelled_at: datetime,
        cancellation_reason: str | None = None,
    ) -> Trip:
        """Transition a Trip to CANCELLED and record timestamp/reason."""
        trip.status = TripStatus.CANCELLED
        trip.cancelled_at = cancelled_at
        trip.cancellation_reason = cancellation_reason
        await self.session.flush()
        return trip

    async def get_by_ride_request_id_for_update(
        self, ride_request_id: uuid.UUID
    ) -> Trip | None:
        """Lock and fetch the Trip associated with a RideRequest, if any."""
        stmt = (
            select(Trip)
            .where(Trip.ride_request_id == ride_request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_dispatch_id_for_update(
        self, dispatch_id: uuid.UUID
    ) -> Trip | None:
        """Lock and fetch the Trip associated with a RideDispatch, if any."""
        stmt = (
            select(Trip)
            .where(Trip.dispatch_id == dispatch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()
