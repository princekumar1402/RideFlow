"""
RideFlow — Rides Repository (Milestone 6, Phase 2)

Persistence-only data access layer for `RideRequest` entities and PostGIS spatial checks.
All passenger queries strictly scope by `passenger_id`.
"""

from datetime import datetime
from typing import Any
import uuid

from geoalchemy2 import Geography
from sqlalchemy import cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)


class RideRepository:
    """Data-access layer for RideRequest persistence and PostGIS distance queries."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def calculate_distance_meters(
        self,
        *,
        pickup_latitude: float,
        pickup_longitude: float,
        dropoff_latitude: float,
        dropoff_longitude: float,
    ) -> float:
        """
        Compute spheroidal surface distance in meters between pickup and drop-off
        using PostGIS `ST_Distance` on `GEOGRAPHY(POINT, 4326)` in `(longitude, latitude)` order.
        """
        pickup_pt = cast(
            func.ST_SetSRID(func.ST_MakePoint(pickup_longitude, pickup_latitude), 4326),
            Geography(geometry_type="POINT", srid=4326),
        )
        dropoff_pt = cast(
            func.ST_SetSRID(func.ST_MakePoint(dropoff_longitude, dropoff_latitude), 4326),
            Geography(geometry_type="POINT", srid=4326),
        )
        stmt = select(func.ST_Distance(pickup_pt, dropoff_pt))
        distance = (await self.session.execute(stmt)).scalar_one()
        return float(distance)

    async def create(
        self,
        *,
        passenger_id: uuid.UUID,
        pickup_address: str,
        pickup_latitude: float,
        pickup_longitude: float,
        dropoff_address: str,
        dropoff_latitude: float,
        dropoff_longitude: float,
        ride_type: RideType,
        passenger_count: int,
        requested_at: datetime,
        expires_at: datetime,
    ) -> RideRequest:
        """Create and flush a new RideRequest with derived WGS84 geography points."""
        ride = RideRequest(
            passenger_id=passenger_id,
            pickup_address=pickup_address,
            pickup_latitude=pickup_latitude,
            pickup_longitude=pickup_longitude,
            pickup_location=make_wgs84_point(pickup_longitude, pickup_latitude),
            dropoff_address=dropoff_address,
            dropoff_latitude=dropoff_latitude,
            dropoff_longitude=dropoff_longitude,
            dropoff_location=make_wgs84_point(dropoff_longitude, dropoff_latitude),
            ride_type=ride_type,
            passenger_count=passenger_count,
            status=RideRequestStatus.REQUESTED,
            requested_at=requested_at,
            expires_at=expires_at,
        )
        self.session.add(ride)
        await self.session.flush()
        return ride

    async def get_by_id(self, ride_id: uuid.UUID) -> RideRequest | None:
        """Fetch a RideRequest by primary key ID."""
        stmt = select(RideRequest).where(RideRequest.id == ride_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_by_id_for_update(self, ride_id: uuid.UUID) -> RideRequest | None:
        """Fetch a RideRequest by primary key ID with a PostgreSQL row-level lock."""
        stmt = (
            select(RideRequest)
            .where(RideRequest.id == ride_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_owned_by_id(
        self,
        ride_id: uuid.UUID,
        passenger_id: uuid.UUID,
    ) -> RideRequest | None:
        """Fetch a RideRequest strictly scoped to both `ride_id` and `passenger_id`."""
        stmt = select(RideRequest).where(
            RideRequest.id == ride_id,
            RideRequest.passenger_id == passenger_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_owned_for_update(
        self,
        ride_id: uuid.UUID,
        passenger_id: uuid.UUID,
    ) -> RideRequest | None:
        """Fetch an owned RideRequest with a PostgreSQL row-level lock (`SELECT ... FOR UPDATE`)."""
        stmt = (
            select(RideRequest)
            .where(
                RideRequest.id == ride_id,
                RideRequest.passenger_id == passenger_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_passenger(
        self, passenger_id: uuid.UUID
    ) -> RideRequest | None:
        """Return the passenger's currently open `REQUESTED` ride, if any."""
        stmt = (
            select(RideRequest)
            .where(
                RideRequest.passenger_id == passenger_id,
                RideRequest.status == RideRequestStatus.REQUESTED,
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_active_for_passenger_for_update(
        self, passenger_id: uuid.UUID
    ) -> RideRequest | None:
        """Lock and return the passenger's active `REQUESTED` ride, if any."""
        stmt = (
            select(RideRequest)
            .where(
                RideRequest.passenger_id == passenger_id,
                RideRequest.status == RideRequestStatus.REQUESTED,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def expire_stale_for_passenger(
        self,
        passenger_id: uuid.UUID,
        *,
        now: datetime,
    ) -> int:
        """
        Lock and transition any stale `REQUESTED` ride (`expires_at <= now`)
        belonging to `passenger_id` to `EXPIRED`, recording `expired_at = now`.
        Returns the number of newly expired records.
        """
        stmt = (
            select(RideRequest)
            .where(
                RideRequest.passenger_id == passenger_id,
                RideRequest.status == RideRequestStatus.REQUESTED,
                RideRequest.expires_at <= now,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        stale_rides = list((await self.session.execute(stmt)).scalars().all())
        for ride in stale_rides:
            await self.mark_expired(ride, expired_at=now)
        return len(stale_rides)

    async def list_by_passenger(
        self,
        passenger_id: uuid.UUID,
        *,
        status: RideRequestStatus | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[RideRequest], int]:
        """List paginated rides owned by `passenger_id`, newest first."""
        filters: list[Any] = [RideRequest.passenger_id == passenger_id]
        if status is not None:
            filters.append(RideRequest.status == status)

        total = int(
            (
                await self.session.execute(
                    select(func.count(RideRequest.id))
                    .select_from(RideRequest)
                    .where(*filters)
                )
            ).scalar_one()
        )

        stmt = (
            select(RideRequest)
            .where(*filters)
            .order_by(RideRequest.created_at.desc(), RideRequest.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(stmt)).scalars().all())
        return items, total

    async def mark_cancelled(
        self,
        ride: RideRequest,
        *,
        cancelled_at: datetime,
        cancellation_reason: str | None = None,
    ) -> RideRequest:
        """Transition a `RideRequest` to `CANCELLED` and flush."""
        ride.status = RideRequestStatus.CANCELLED
        ride.cancelled_at = cancelled_at
        ride.cancellation_reason = cancellation_reason
        ride.expired_at = None
        await self.session.flush()
        return ride

    async def mark_completed(
        self,
        ride: RideRequest,
    ) -> RideRequest:
        """Transition a `RideRequest` to `COMPLETED` when its Trip finishes."""
        ride.status = RideRequestStatus.COMPLETED
        await self.session.flush()
        return ride

    async def mark_expired(
        self,
        ride: RideRequest,
        *,
        expired_at: datetime,
    ) -> RideRequest:
        """Transition a `RideRequest` to `EXPIRED` recording processing timestamp `expired_at`."""
        ride.status = RideRequestStatus.EXPIRED
        ride.expired_at = expired_at
        ride.cancelled_at = None
        await self.session.flush()
        return ride
