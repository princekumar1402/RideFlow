"""
RideFlow — Trip Location History Repository (Milestone 9, Phase 4)
"""

from datetime import datetime
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.tracking.models import TripLocationHistory


class TripLocationHistoryRepository:
    """Data-access layer for sampled `trip_location_history` records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_latest_for_trip(
        self, trip_id: uuid.UUID
    ) -> TripLocationHistory | None:
        """Fetch the most recent sampled GPS record for `trip_id`."""
        stmt = (
            select(TripLocationHistory)
            .where(TripLocationHistory.trip_id == trip_id)
            .order_by(
                TripLocationHistory.recorded_at.desc(),
                TripLocationHistory.created_at.desc(),
            )
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def insert_sample(
        self,
        *,
        trip_id: uuid.UUID,
        driver_profile_id: uuid.UUID | None,
        latitude: float,
        longitude: float,
        accuracy_meters: float | None,
        speed_mps: float | None,
        heading_deg: float | None,
        recorded_at: datetime,
        created_at: datetime,
    ) -> TripLocationHistory:
        """Insert and flush a sampled GPS location history record."""
        row = TripLocationHistory(
            trip_id=trip_id,
            driver_profile_id=driver_profile_id,
            latitude=latitude,
            longitude=longitude,
            accuracy_meters=accuracy_meters,
            speed_mps=speed_mps,
            heading_deg=heading_deg,
            recorded_at=recorded_at,
            created_at=created_at,
        )
        self.session.add(row)
        await self.session.flush()
        return row

    async def list_for_trip(
        self,
        trip_id: uuid.UUID,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[TripLocationHistory], int]:
        """
        Return `(rows, total_count)` for `trip_id` ordered chronologically
        (`recorded_at ASC, created_at ASC`).
        """
        count_stmt = (
            select(func.count())
            .select_from(TripLocationHistory)
            .where(TripLocationHistory.trip_id == trip_id)
        )
        total = int((await self.session.execute(count_stmt)).scalar_one())

        rows_stmt = (
            select(TripLocationHistory)
            .where(TripLocationHistory.trip_id == trip_id)
            .order_by(
                TripLocationHistory.recorded_at.asc(),
                TripLocationHistory.created_at.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        rows = list((await self.session.execute(rows_stmt)).scalars().all())
        return rows, total

    async def purge_older_than_batch(
        self,
        cutoff: datetime,
        *,
        batch_size: int,
    ) -> int:
        """
        Delete at most `batch_size` expired history records with `created_at < cutoff`
        using a bounded primary-key subquery to avoid long table locks.
        """
        id_subq = (
            select(TripLocationHistory.id)
            .where(TripLocationHistory.created_at < cutoff)
            .order_by(TripLocationHistory.created_at.asc())
            .limit(batch_size)
        )
        stmt = delete(TripLocationHistory).where(TripLocationHistory.id.in_(id_subq))
        result = await self.session.execute(stmt)
        return int(result.rowcount or 0)
