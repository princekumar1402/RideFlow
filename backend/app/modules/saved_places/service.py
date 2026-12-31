"""
RideFlow — Passenger Saved Places Service (Milestone 20, API-009)
"""

from contextlib import asynccontextmanager
from typing import AsyncIterator
import uuid

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.saved_places.models import SavedPlace, SavedPlaceType
from app.modules.saved_places.repository import SavedPlaceRepository
from app.modules.saved_places.schemas import (
    MAX_SAVED_PLACES_PER_USER,
    SavedPlaceCreate,
    SavedPlacePage,
    SavedPlaceRead,
    SavedPlaceUpdate,
)
from app.modules.users.models import User
from app.modules.users.repository import UserRepository


class SavedPlaceError(Exception):
    """Base domain error for saved places."""


class SavedPlaceNotFoundError(SavedPlaceError):
    """Raised when a saved place does not exist or is not owned by caller."""


class SavedPlaceConflictError(SavedPlaceError):
    """Raised on duplicate label or duplicate home/work place type."""


class SavedPlaceLimitExceededError(SavedPlaceError):
    """Raised when passenger exceeds MAX_SAVED_PLACES_PER_USER."""


class SavedPlaceService:
    """Business logic for passenger-scoped Saved Places CRUD."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = SavedPlaceRepository(session)
        self.user_repo = UserRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def create_saved_place(
        self,
        current_user: User,
        payload: SavedPlaceCreate,
    ) -> SavedPlaceRead:
        try:
            async with self._transaction():
                # Serialize concurrent inserts per passenger to enforce the 20-place cap.
                await self.user_repo.get_by_id_for_update(current_user.id)

                current_count = await self.repo.count_for_user(current_user.id)
                if current_count >= MAX_SAVED_PLACES_PER_USER:
                    raise SavedPlaceLimitExceededError(
                        f"Maximum of {MAX_SAVED_PLACES_PER_USER} saved places reached."
                    )

                if await self.repo.has_label_conflict(current_user.id, payload.label):
                    raise SavedPlaceConflictError(
                        "A saved place with this label already exists."
                    )

                if await self.repo.has_singleton_type_conflict(
                    current_user.id, payload.place_type
                ):
                    raise SavedPlaceConflictError(
                        f"A {payload.place_type.value} saved place already exists."
                    )

                place = SavedPlace(
                    user_id=current_user.id,
                    place_type=payload.place_type,
                    label=payload.label,
                    address=payload.address,
                    landmark=payload.landmark,
                    latitude=payload.latitude,
                    longitude=payload.longitude,
                )
                created = await self.repo.create(place)
                return SavedPlaceRead.model_validate(created)
        except IntegrityError as exc:
            raise SavedPlaceConflictError(
                "Saved place conflicts with an existing label or place type."
            ) from exc

    async def list_saved_places(
        self,
        current_user: User,
        *,
        place_type: SavedPlaceType | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> SavedPlacePage:
        items, total = await self.repo.list_for_user(
            current_user.id,
            place_type=place_type,
            limit=limit,
            offset=offset,
        )
        return SavedPlacePage(
            items=[SavedPlaceRead.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_saved_place(
        self,
        current_user: User,
        place_id: uuid.UUID,
    ) -> SavedPlaceRead:
        place = await self.repo.get_by_id_for_user(place_id, current_user.id)
        if place is None:
            raise SavedPlaceNotFoundError("Saved place not found.")
        return SavedPlaceRead.model_validate(place)

    async def update_saved_place(
        self,
        current_user: User,
        place_id: uuid.UUID,
        payload: SavedPlaceUpdate,
    ) -> SavedPlaceRead:
        try:
            async with self._transaction():
                await self.user_repo.get_by_id_for_update(current_user.id)
                place = await self.repo.get_by_id_for_user(
                    place_id, current_user.id, for_update=True
                )
                if place is None:
                    raise SavedPlaceNotFoundError("Saved place not found.")

                fields = payload.model_fields_set
                if "label" in fields and payload.label is not None:
                    if await self.repo.has_label_conflict(
                        current_user.id, payload.label, exclude_id=place.id
                    ):
                        raise SavedPlaceConflictError(
                            "A saved place with this label already exists."
                        )
                    place.label = payload.label

                if "place_type" in fields and payload.place_type is not None:
                    if await self.repo.has_singleton_type_conflict(
                        current_user.id, payload.place_type, exclude_id=place.id
                    ):
                        raise SavedPlaceConflictError(
                            f"A {payload.place_type.value} saved place already exists."
                        )
                    place.place_type = payload.place_type

                if "address" in fields and payload.address is not None:
                    place.address = payload.address
                if "landmark" in fields:
                    place.landmark = payload.landmark
                if "latitude" in fields and payload.latitude is not None:
                    place.latitude = payload.latitude
                if "longitude" in fields and payload.longitude is not None:
                    place.longitude = payload.longitude

                await self.session.flush()
                await self.session.refresh(place)
                return SavedPlaceRead.model_validate(place)
        except IntegrityError as exc:
            raise SavedPlaceConflictError(
                "Saved place conflicts with an existing label or place type."
            ) from exc

    async def delete_saved_place(
        self,
        current_user: User,
        place_id: uuid.UUID,
    ) -> None:
        async with self._transaction():
            place = await self.repo.get_by_id_for_user(
                place_id, current_user.id, for_update=True
            )
            if place is None:
                raise SavedPlaceNotFoundError("Saved place not found.")
            await self.repo.delete(place)
