"""
RideFlow — Trips API Router (Milestone 8, Phase 1)

Exposes foundational Trip initialization and retrieval endpoints:
- POST /api/v1/trips/from-dispatch/{dispatch_id} : Initialize a Trip from a MATCHED dispatch
- GET  /api/v1/trips/{trip_id}                    : Retrieve Trip by ID
- GET  /api/v1/trips/rides/{ride_id}              : Retrieve Trip by RideRequest ID
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import get_current_user, require_driver
from app.modules.fares.schemas import TripFareRead
from app.modules.fares.service import (
    FareError,
    FareNotFoundError,
    FareService,
    TripFareNotFinalizedError,
    UnauthorizedFareAccessError,
)
from app.modules.tracking.schemas import (
    TripDriverLocationRead,
    TripLocationHistoryPage,
)
from app.modules.tracking.service import (
    TripLocationHistoryService,
    TripTrackingService,
)
from app.modules.trips.models import TripStatus
from app.modules.trips.chat_service import TripChatService
from app.modules.trips.schemas import (
    TripCancelRequest,
    TripListResponse,
    TripMessageCreate,
    TripMessageListResponse,
    TripMessageRead,
    TripRead,
)
from app.modules.trips.service import (
    DispatchNotFoundForTripError,
    InvalidDispatchForTripError,
    InvalidRideStateForTripError,
    InvalidTripStateTransitionError,
    TripAlreadyExistsError,
    TripError,
    TripNotFoundError,
    TripService,
    TripTrackingUnavailableError,
    UnauthorizedTripAccessError,
)
from app.modules.users.models import User

router = APIRouter()


def get_trip_service(
    session: AsyncSession = Depends(get_db_session),
) -> TripService:
    """Provide a TripService instance bound to the request's AsyncSession."""
    return TripService(session)


def get_trip_tracking_service(
    session: AsyncSession = Depends(get_db_session),
) -> TripTrackingService:
    """Provide a TripTrackingService instance bound to the request's AsyncSession."""
    return TripTrackingService(session)


def get_trip_history_service(
    session: AsyncSession = Depends(get_db_session),
) -> TripLocationHistoryService:
    """Provide a TripLocationHistoryService instance bound to the request's AsyncSession."""
    return TripLocationHistoryService(session)


def get_trip_fare_service(
    session: AsyncSession = Depends(get_db_session),
) -> FareService:
    """Provide a FareService instance bound to the request's AsyncSession."""
    return FareService(session)


def get_trip_chat_service(
    session: AsyncSession = Depends(get_db_session),
) -> TripChatService:
    """Provide a TripChatService instance bound to the request's AsyncSession."""
    return TripChatService(session)


def _raise_trip_http_error(exc: TripError) -> None:
    if isinstance(exc, UnauthorizedTripAccessError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    if isinstance(exc, (TripNotFoundError, DispatchNotFoundForTripError)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(
        exc,
        (
            InvalidDispatchForTripError,
            InvalidRideStateForTripError,
            InvalidTripStateTransitionError,
            TripAlreadyExistsError,
            TripTrackingUnavailableError,
        ),
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
    ) from exc


@router.post(
    "/from-dispatch/{dispatch_id}",
    response_model=TripRead,
    status_code=status.HTTP_200_OK,
    summary="Initialize a Trip from a matched RideDispatch",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to initialize a trip for this dispatch"},
        404: {"description": "Dispatch not found"},
        409: {"description": "Dispatch/ride ineligible or conflicting trip exists"},
    },
)
async def create_trip_from_dispatch(
    dispatch_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead:
    """
    Initialize a Trip in `created` status from an eligible `matched` dispatch.
    Idempotent if a Trip already exists for the same `dispatch_id`.
    """
    try:
        return await trip_service.create_trip_from_dispatch(
            current_user=current_user,
            dispatch_id=dispatch_id,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "",
    response_model=TripListResponse,
    summary="List trips scoped to the authenticated user's role",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to list trips"},
    },
)
async def list_trips(
    status_filter: TripStatus | None = Query(
        default=None,
        alias="status",
        description="Optional filter by trip status.",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    trip_service: TripService = Depends(get_trip_service),
) -> TripListResponse:
    """List trips newest-first, scoped to passenger, driver, or all for admin."""
    try:
        return await trip_service.list_trips(
            current_user=current_user,
            status_filter=status_filter,
            limit=limit,
            offset=offset,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/active",
    response_model=TripRead | None,
    summary="Retrieve the authenticated user's active Trip",
    responses={
        401: {"description": "Missing or invalid access token"},
    },
)
async def get_active_trip(
    current_user: User = Depends(get_current_user),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead | None:
    """Return the caller's active non-terminal Trip (`created`, `accepted`, `in_progress`), or null."""
    try:
        return await trip_service.get_active_trip(current_user=current_user)
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/rides/{ride_id}",
    response_model=TripRead,
    summary="Retrieve a Trip by RideRequest ID",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to view this trip"},
        404: {"description": "Trip not found for this ride request"},
    },
)
async def get_trip_for_ride(
    ride_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead:
    """Retrieve the Trip associated with `ride_id`."""
    try:
        return await trip_service.get_trip_for_ride(
            current_user=current_user,
            ride_id=ride_id,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/{trip_id}",
    response_model=TripRead,
    summary="Retrieve a Trip by ID",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to view this trip"},
        404: {"description": "Trip not found"},
    },
)
async def get_trip(
    trip_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead:
    """Retrieve a Trip by `trip_id`."""
    try:
        return await trip_service.get_trip(
            current_user=current_user,
            trip_id=trip_id,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.post(
    "/{trip_id}/accept",
    response_model=TripRead,
    status_code=status.HTTP_200_OK,
    summary="Accept a CREATED Trip as the assigned driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active assigned driver"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip not in CREATED state or invalid dispatch/ride/driver state"},
    },
)
async def accept_trip(
    trip_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead:
    """
    Transition a `created` Trip to `accepted` as the assigned driver.
    Repeated acceptance attempts return `409 Conflict`.
    """
    try:
        return await trip_service.accept_trip(
            current_user=current_driver,
            trip_id=trip_id,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.post(
    "/{trip_id}/start",
    response_model=TripRead,
    status_code=status.HTTP_200_OK,
    summary="Start an ACCEPTED Trip as the assigned driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active assigned driver"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip not in ACCEPTED state or invalid dispatch/ride/driver/vehicle state"},
    },
)
async def start_trip(
    trip_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead:
    """
    Transition an `accepted` Trip to `in_progress` and transition the driver to `on_trip`.
    Repeated start attempts return `409 Conflict`.
    """
    try:
        return await trip_service.start_trip(
            current_user=current_driver,
            trip_id=trip_id,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.post(
    "/{trip_id}/complete",
    response_model=TripRead,
    status_code=status.HTTP_200_OK,
    summary="Complete an IN_PROGRESS Trip as the assigned driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active assigned driver"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip not in IN_PROGRESS state or invalid driver state"},
    },
)
async def complete_trip(
    trip_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead:
    """
    Transition an `in_progress` Trip to `completed`, restore the driver to `online`,
    and release the matched dispatch reservation.
    """
    try:
        return await trip_service.complete_trip(
            current_user=current_driver,
            trip_id=trip_id,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.post(
    "/{trip_id}/cancel",
    response_model=TripRead,
    status_code=status.HTTP_200_OK,
    summary="Cancel an active Trip",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to cancel this trip"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip already completed or cancelled"},
    },
)
async def cancel_trip(
    trip_id: uuid.UUID,
    payload: TripCancelRequest | None = None,
    current_user: User = Depends(get_current_user),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead:
    """
    Cancel a `created`, `accepted`, or `in_progress` Trip as the owning passenger,
    assigned driver, or Admin. Restores ON_TRIP driver availability to `online`
    and cancels associated active RideRequest and RideDispatch records.
    """
    try:
        return await trip_service.cancel_trip(
            current_user=current_user,
            trip_id=trip_id,
            payload=payload,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/{trip_id}/driver-location",
    response_model=TripDriverLocationRead,
    status_code=status.HTTP_200_OK,
    summary="Retrieve live driver location snapshot for an active Trip",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to track this trip"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip is not in ACCEPTED or IN_PROGRESS state"},
    },
)
async def get_trip_driver_location(
    trip_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    tracking_service: TripTrackingService = Depends(get_trip_tracking_service),
) -> TripDriverLocationRead:
    """
    Retrieve the assigned driver's latest GPS location for an `accepted` or
    `in_progress` Trip. Reads Redis first and falls back to PostgreSQL.
    """
    try:
        return await tracking_service.get_trip_driver_location(
            current_user=current_user,
            trip_id=trip_id,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/{trip_id}/location-history",
    response_model=TripLocationHistoryPage,
    status_code=status.HTTP_200_OK,
    summary="Retrieve chronological sampled GPS route history for a Trip",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to access this trip's route history"},
        404: {"description": "Trip not found"},
    },
)
async def get_trip_location_history(
    trip_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    history_service: TripLocationHistoryService = Depends(get_trip_history_service),
) -> TripLocationHistoryPage:
    """
    Retrieve paginated, chronologically ordered sampled GPS waypoints recorded
    during `trip_id`. Permitted for owning passenger, assigned driver, or Admin.
    """
    try:
        return await history_service.get_trip_location_history(
            current_user=current_user,
            trip_id=trip_id,
            limit=limit,
            offset=offset,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/{trip_id}/fare",
    response_model=TripFareRead,
    status_code=status.HTTP_200_OK,
    summary="Retrieve the finalized immutable fare breakdown for a Trip",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to access this trip's fare"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip fare has not been finalized yet"},
    },
)
async def get_trip_fare(
    trip_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    fare_service: FareService = Depends(get_trip_fare_service),
) -> TripFareRead:
    """
    Retrieve the finalized `TripFare` for `trip_id`.
    Permitted for owning passenger, assigned driver, or Admin.
    """
    try:
        return await fare_service.get_trip_fare(
            current_user=current_user,
            trip_id=trip_id,
        )
    except UnauthorizedFareAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except FareNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except TripFareNotFinalizedError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except FareError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.get(
    "/{trip_id}/messages",
    response_model=TripMessageListResponse,
    status_code=status.HTTP_200_OK,
    summary="Retrieve cursor-paginated in-trip chat history",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not an authorized participant of this trip"},
        404: {"description": "Trip not found"},
    },
)
async def list_trip_messages(
    trip_id: uuid.UUID,
    after_seq: int | None = Query(
        default=None,
        ge=0,
        description="Return messages with sequence number strictly greater than after_seq.",
    ),
    limit: int = Query(
        default=50,
        ge=1,
        le=100,
        description="Maximum number of messages to return (1-100).",
    ),
    current_user: User = Depends(get_current_user),
    chat_service: TripChatService = Depends(get_trip_chat_service),
) -> TripMessageListResponse:
    """Return deterministic ascending chat history for owning passenger or assigned driver."""
    try:
        return await chat_service.list_messages(
            current_user=current_user,
            trip_id=trip_id,
            after_seq=after_seq,
            limit=limit,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.post(
    "/{trip_id}/messages",
    response_model=TripMessageRead,
    status_code=status.HTTP_201_CREATED,
    summary="Send a plain-text in-trip chat message",
    responses={
        200: {"description": "Idempotent retry returned existing message"},
        201: {"description": "Message persisted and broadcast"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not an authorized participant of this trip"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip is not in ACCEPTED or IN_PROGRESS state"},
        422: {"description": "Message validation failure"},
    },
)
async def send_trip_message(
    trip_id: uuid.UUID,
    payload: TripMessageCreate,
    response: Response,
    current_user: User = Depends(get_current_user),
    chat_service: TripChatService = Depends(get_trip_chat_service),
) -> TripMessageRead:
    """Persist a plain-text message in PostgreSQL before broadcasting via Redis Pub/Sub."""
    try:
        msg_read, created_new = await chat_service.send_message(
            current_user=current_user,
            trip_id=trip_id,
            payload=payload,
        )
        if not created_new:
            response.status_code = status.HTTP_200_OK
        return msg_read
    except TripError as exc:
        _raise_trip_http_error(exc)
