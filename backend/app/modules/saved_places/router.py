"""
RideFlow — Passenger Saved Places API Router (Milestone 20, API-009)
Mounted under `/api/v1/users/me/saved-places`.
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import require_passenger
from app.modules.saved_places.models import SavedPlaceType
from app.modules.saved_places.schemas import (
    SavedPlaceCreate,
    SavedPlacePage,
    SavedPlaceRead,
    SavedPlaceUpdate,
)
from app.modules.saved_places.service import (
    SavedPlaceConflictError,
    SavedPlaceLimitExceededError,
    SavedPlaceNotFoundError,
    SavedPlaceService,
)
from app.modules.users.models import User

router = APIRouter()


def get_saved_place_service(
    session: AsyncSession = Depends(get_db_session),
) -> SavedPlaceService:
    return SavedPlaceService(session)


@router.post(
    "",
    response_model=SavedPlaceRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a saved place for the authenticated passenger",
    responses={
        409: {"description": "Duplicate label or Home/Work place type conflict"},
        422: {"description": "Invalid payload or saved-place limit reached"},
    },
)
async def create_saved_place(
    payload: SavedPlaceCreate,
    current_user: User = Depends(require_passenger),
    service: SavedPlaceService = Depends(get_saved_place_service),
) -> SavedPlaceRead:
    try:
        return await service.create_saved_place(current_user, payload)
    except SavedPlaceConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except SavedPlaceLimitExceededError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get(
    "",
    response_model=SavedPlacePage,
    summary="List saved places for the authenticated passenger",
)
async def list_saved_places(
    place_type: SavedPlaceType | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_passenger),
    service: SavedPlaceService = Depends(get_saved_place_service),
) -> SavedPlacePage:
    return await service.list_saved_places(
        current_user,
        place_type=place_type,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{place_id}",
    response_model=SavedPlaceRead,
    summary="Retrieve a passenger-owned saved place",
    responses={404: {"description": "Saved place not found"}},
)
async def get_saved_place(
    place_id: uuid.UUID,
    current_user: User = Depends(require_passenger),
    service: SavedPlaceService = Depends(get_saved_place_service),
) -> SavedPlaceRead:
    try:
        return await service.get_saved_place(current_user, place_id)
    except SavedPlaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.patch(
    "/{place_id}",
    response_model=SavedPlaceRead,
    summary="Partially update a passenger-owned saved place",
    responses={
        404: {"description": "Saved place not found"},
        409: {"description": "Duplicate label or Home/Work place type conflict"},
    },
)
async def update_saved_place(
    place_id: uuid.UUID,
    payload: SavedPlaceUpdate,
    current_user: User = Depends(require_passenger),
    service: SavedPlaceService = Depends(get_saved_place_service),
) -> SavedPlaceRead:
    try:
        return await service.update_saved_place(current_user, place_id, payload)
    except SavedPlaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except SavedPlaceConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.delete(
    "/{place_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a passenger-owned saved place",
    responses={404: {"description": "Saved place not found"}},
)
async def delete_saved_place(
    place_id: uuid.UUID,
    current_user: User = Depends(require_passenger),
    service: SavedPlaceService = Depends(get_saved_place_service),
) -> Response:
    try:
        await service.delete_saved_place(current_user, place_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except SavedPlaceNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
