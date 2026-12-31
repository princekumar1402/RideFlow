"""
RideFlow — Passenger Saved Places Repository (Milestone 20, API-009)
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.saved_places.models import SavedPlace, SavedPlaceType


class SavedPlaceRepository:
    """Data-access layer strictly scoped to `user_id`."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def count_for_user(self, user_id: uuid.UUID) -> int:
        stmt = select(func.count(SavedPlace.id)).where(SavedPlace.user_id == user_id)
        return int((await self.session.execute(stmt)).scalar_one())

    async def list_for_user(
        self,
        user_id: uuid.UUID,
        *,
        place_type: SavedPlaceType | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> tuple[list[SavedPlace], int]:
        filters = [SavedPlace.user_id == user_id]
        if place_type is not None:
            filters.append(SavedPlace.place_type == place_type)

        total = int(
            (
                await self.session.execute(
                    select(func.count(SavedPlace.id)).where(*filters)
                )
            ).scalar_one()
        )

        items_stmt = (
            select(SavedPlace)
            .where(*filters)
            .order_by(SavedPlace.updated_at.desc(), SavedPlace.id.desc())
            .limit(limit)
            .offset(offset)
        )
        items = list((await self.session.execute(items_stmt)).scalars().all())
        return items, total

    async def get_by_id_for_user(
        self,
        place_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> SavedPlace | None:
        stmt = select(SavedPlace).where(
            SavedPlace.id == place_id,
            SavedPlace.user_id == user_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def has_label_conflict(
        self,
        user_id: uuid.UUID,
        label: str,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> bool:
        stmt = select(SavedPlace.id).where(
            SavedPlace.user_id == user_id,
            func.lower(SavedPlace.label) == label.strip().lower(),
        )
        if exclude_id is not None:
            stmt = stmt.where(SavedPlace.id != exclude_id)
        return (await self.session.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def has_singleton_type_conflict(
        self,
        user_id: uuid.UUID,
        place_type: SavedPlaceType,
        *,
        exclude_id: uuid.UUID | None = None,
    ) -> bool:
        if place_type not in (SavedPlaceType.HOME, SavedPlaceType.WORK):
            return False
        stmt = select(SavedPlace.id).where(
            SavedPlace.user_id == user_id,
            SavedPlace.place_type == place_type,
        )
        if exclude_id is not None:
            stmt = stmt.where(SavedPlace.id != exclude_id)
        return (await self.session.execute(stmt.limit(1))).scalar_one_or_none() is not None

    async def create(self, place: SavedPlace) -> SavedPlace:
        self.session.add(place)
        await self.session.flush()
        await self.session.refresh(place)
        return place

    async def delete(self, place: SavedPlace) -> None:
        await self.session.delete(place)
        await self.session.flush()
