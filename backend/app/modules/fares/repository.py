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

    async def create_trip_fare(self, trip_fare: TripFare) -> TripFare:
        """Persist and flush a finalized `TripFare`."""
        self.session.add(trip_fare)
        await self.session.flush()
        return trip_fare
