"""
RideFlow — Rides API Router (Milestone 6, Phase 2)

Exposes `/api/v1/rides` endpoints strictly protected by `require_passenger`:
- POST /                  : Create a new ride request
- GET  /                  : List authenticated passenger's ride requests
- GET  /{ride_id}         : Retrieve single owned ride request detail
- POST /{ride_id}/cancel  : Cancel an active REQUESTED ride
"""

from datetime import datetime
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import require_passenger
from app.modules.dispatch.router import _raise_dispatch_http_error, get_dispatch_service
from app.modules.dispatch.schemas import DispatchCreateRequest, DispatchRead
from app.modules.dispatch.service import DispatchError, DispatchService
from app.modules.rides.models import RideRequestStatus, RideType
from app.modules.rides.schemas import (
    RideActiveRead,
    RideCancelRequest,
    RideRequestCreate,
    RideRequestListResponse,
    RideRequestRead,
)
from app.modules.rides.service import (
    ActiveRideAlreadyExistsError,
    FareQuoteConflictError,
    FareQuoteNotFoundError,
    InactiveRideAccountError,
    InvalidFareQuoteError,
    InvalidRideStateTransitionError,
    PassengerProfilePrerequisiteError,
    RideDistanceValidationError,
    RideError,
    RideRequestNotFoundError,
    RideService,
    UnauthorizedFareQuoteError,
    UnauthorizedRideRoleError,
)
from app.modules.users.models import User

router = APIRouter()


def get_ride_service(
    session: AsyncSession = Depends(get_db_session),
) -> RideService:
    """Provide a RideService bound to the current request's AsyncSession."""
    return RideService(session)


def _raise_ride_http_error(exc: RideError) -> None:
    if isinstance(
        exc,
        (
            UnauthorizedRideRoleError,
            InactiveRideAccountError,
            UnauthorizedFareQuoteError,
        ),
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    if isinstance(exc, (RideRequestNotFoundError, FareQuoteNotFoundError)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(
        exc,
        (
            PassengerProfilePrerequisiteError,
            ActiveRideAlreadyExistsError,
            InvalidRideStateTransitionError,
            FareQuoteConflictError,
        ),
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    if isinstance(exc, (RideDistanceValidationError, InvalidFareQuoteError)):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
    ) from exc


@router.post(
    "",
    response_model=RideRequestRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a passenger ride request",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active passenger account"},
        409: {"description": "Missing profile/phone prerequisite or active ride exists"},
        422: {"description": "Validation or distance constraint failure"},
    },
)
async def create_ride_request(
    payload: RideRequestCreate,
    current_passenger: User = Depends(require_passenger),
    ride_service: RideService = Depends(get_ride_service),
) -> RideRequestRead:
    """Create a ride request in `requested` state for the authenticated passenger."""
    try:
        return await ride_service.create_ride_request(current_passenger, payload)
    except RideError as exc:
        _raise_ride_http_error(exc)


@router.get(
    "",
    response_model=RideRequestListResponse,
    summary="List authenticated passenger's ride requests",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active passenger account"},
        422: {"description": "Invalid search or date-range filter"},
    },
)
async def list_ride_requests(
    status_filter: RideRequestStatus | None = Query(
        default=None,
        alias="status",
        description="Optional filter by ride request status.",
    ),
    q: str | None = Query(
        default=None,
        max_length=100,
        description="Optional case-insensitive text search across pickup/drop-off addresses (max 100 chars).",
    ),
    ride_type: RideType | None = Query(
        default=None,
        description="Optional filter by ride category (standard, premium, xl).",
    ),
    created_from: datetime | None = Query(
        default=None,
        description="Optional inclusive lower bound for ride creation timestamp.",
    ),
    created_to: datetime | None = Query(
        default=None,
        description="Optional inclusive upper bound for ride creation timestamp.",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_passenger: User = Depends(require_passenger),
    ride_service: RideService = Depends(get_ride_service),
) -> RideRequestListResponse:
    """List passenger ride requests newest-first with optional server-side filters."""
    try:
        return await ride_service.list_ride_requests(
            current_passenger,
            status_filter=status_filter,
            q=q,
            ride_type=ride_type,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
    except RideError as exc:
        _raise_ride_http_error(exc)


@router.get(
    "/active",
    response_model=RideActiveRead | None,
    summary="Retrieve authenticated passenger's active ride request",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active passenger account"},
    },
)
async def get_active_ride_request(
    current_passenger: User = Depends(require_passenger),
    ride_service: RideService = Depends(get_ride_service),
) -> RideActiveRead | None:
    """Return the passenger's current non-terminal ride with linked dispatch/trip IDs, or null."""
    try:
        return await ride_service.get_active_ride(current_passenger)
    except RideError as exc:
        _raise_ride_http_error(exc)


@router.get(
    "/{ride_id}",
    response_model=RideRequestRead,
    summary="Retrieve owned ride request details",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active passenger account"},
        404: {"description": "Ride request not found"},
    },
)
async def get_ride_request(
    ride_id: uuid.UUID,
    current_passenger: User = Depends(require_passenger),
    ride_service: RideService = Depends(get_ride_service),
) -> RideRequestRead:
    """Return owned ride request details (`404` for non-owned IDs)."""
    try:
        return await ride_service.get_ride_request(current_passenger, ride_id)
    except RideError as exc:
        _raise_ride_http_error(exc)


@router.post(
    "/{ride_id}/cancel",
    response_model=RideRequestRead,
    summary="Cancel an active ride request",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active passenger account"},
        404: {"description": "Ride request not found"},
        409: {"description": "Ride request already cancelled or expired"},
    },
)
async def cancel_ride_request(
    ride_id: uuid.UUID,
    payload: RideCancelRequest | None = Body(default=None),
    current_passenger: User = Depends(require_passenger),
    ride_service: RideService = Depends(get_ride_service),
) -> RideRequestRead:
    """Cancel an owned `requested` ride atomically with row locking."""
    try:
        return await ride_service.cancel_ride_request(
            current_passenger,
            ride_id,
            payload if payload is not None else RideCancelRequest(),
        )
    except RideError as exc:
        _raise_ride_http_error(exc)


@router.post(
    "/{ride_id}/dispatch",
    response_model=DispatchRead,
    status_code=status.HTTP_200_OK,
    summary="Initiate provisional driver dispatch for a ride request",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active passenger account"},
        404: {"description": "Ride request not found"},
        409: {"description": "Ride state invalid, expired, or active dispatch conflict"},
        422: {"description": "Validation error"},
    },
)
async def dispatch_ride_request(
    ride_id: uuid.UUID,
    payload: DispatchCreateRequest | None = None,
    current_passenger: User = Depends(require_passenger),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DispatchRead:
    """Initiate provisional candidate discovery and driver assignment for `ride_id`."""
    try:
        return await dispatch_service.request_dispatch(
            current_user=current_passenger,
            ride_id=ride_id,
            payload=payload,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)


@router.get(
    "/{ride_id}/dispatch",
    response_model=DispatchRead,
    summary="Retrieve active or latest dispatch for a ride request",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active passenger account"},
        404: {"description": "Dispatch or ride request not found"},
    },
)
async def get_ride_dispatch(
    ride_id: uuid.UUID,
    current_passenger: User = Depends(require_passenger),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DispatchRead:
    """Retrieve the current active or latest dispatch record for `ride_id`."""
    try:
        return await dispatch_service.get_dispatch_for_ride(
            current_user=current_passenger,
            ride_id=ride_id,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)
