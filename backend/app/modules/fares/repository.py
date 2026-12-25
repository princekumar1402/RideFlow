"""
RideFlow — Fare Domain Repository (Milestone 10, Phase 1)
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.fares.models import FareQuote, TripFare


class FareRepository:
    """Data-access layer for `FareQuote` and `TripFare` entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create_quote(self, quote: FareQuote) -> FareQuote:
        """Persist and flush a new `FareQuote`."""
        self.session.add(quote)
        await self.session.flush()
        return quote

    async def get_quote_by_id(self, quote_id: uuid.UUID) -> FareQuote | None:
        """Fetch a `FareQuote` by primary key."""
        stmt = select(FareQuote).where(FareQuote.id == quote_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_quote_by_id_for_update(self, quote_id: uuid.UUID) -> FareQuote | None:
        """Lock and fetch a `FareQuote` by primary key."""
        stmt = (
            select(FareQuote)
            .where(FareQuote.id == quote_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_quote_by_ride_request_id(
        self, ride_request_id: uuid.UUID
    ) -> FareQuote | None:
        """Fetch the `FareQuote` linked to `ride_request_id`, if any."""
        stmt = (
            select(FareQuote)
            .where(FareQuote.ride_request_id == ride_request_id)
            .order_by(FareQuote.created_at.desc())
            .limit(1)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_quotes_by_ride_request_ids(
        self, ride_request_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, FareQuote]:
        """Batch-fetch linked `FareQuote` rows keyed by `ride_request_id`."""
        if not ride_request_ids:
            return {}
        stmt = select(FareQuote).where(FareQuote.ride_request_id.in_(ride_request_ids))
        quotes = (await self.session.execute(stmt)).scalars().all()
        return {q.ride_request_id: q for q in quotes if q.ride_request_id is not None}

    async def get_trip_fare_by_trip_id(
        self, trip_id: uuid.UUID
    ) -> TripFare | None:
        """Fetch the finalized `TripFare` for `trip_id`, if any."""
        stmt = (
            select(TripFare)
            .where(TripFare.trip_id == trip_id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_trip_fares_by_trip_ids(
        self, trip_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, TripFare]:
        """Batch-fetch finalized `TripFare` rows keyed by `trip_id`."""
        if not trip_ids:
            return {}
        stmt = select(TripFare).where(TripFare.trip_id.in_(trip_ids))
        fares = (await self.session.execute(stmt)).scalars().all()
        return {f.trip_id: f for f in fares}

    async def create_trip_fare(self, trip_fare: TripFare) -> TripFare:
        """Persist and flush a finalized `TripFare`."""
        self.session.add(trip_fare)
        await self.session.flush()
        return trip_fare
