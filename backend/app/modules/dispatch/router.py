"""
RideFlow — Dispatch API Router (Milestone 7, Phase 3)

Exposes provisional driver dispatch endpoints:
- POST /api/v1/dispatch/rides/{ride_id}        : Initiate dispatch for a ride request
- GET  /api/v1/dispatch/rides/{ride_id}        : Retrieve latest/active dispatch for a ride request
- GET  /api/v1/dispatch/{dispatch_id}          : Retrieve dispatch detail by ID
- POST /api/v1/dispatch/{dispatch_id}/cancel   : Cancel an active dispatch
"""

import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import get_current_user, require_driver
from app.modules.dispatch.schemas import (
    DispatchCancelRequest,
    DispatchCreateRequest,
    DispatchDeclineRequest,
    DispatchDeclineResponse,
    DispatchRead,
)
from app.modules.trips.schemas import TripRead
from app.modules.dispatch.service import (
    ActiveDispatchAlreadyExistsError,
    DispatchError,
    DispatchNotFoundError,
    DispatchService,
    DriverNotEligibleForAssignmentError,
    InvalidDispatchStateTransitionError,
    InvalidRideStateForDispatchError,
    RideRequestNotFoundError,
    UnauthorizedDispatchAccessError,
)
from app.modules.users.models import User

router = APIRouter()


def get_dispatch_service(
    session: AsyncSession = Depends(get_db_session),
) -> DispatchService:
    """Provide a DispatchService instance bound to the request's AsyncSession."""
    return DispatchService(session)


def _raise_dispatch_http_error(exc: DispatchError) -> None:
    if isinstance(exc, UnauthorizedDispatchAccessError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    if isinstance(exc, (DispatchNotFoundError, RideRequestNotFoundError)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(
        exc,
        (
            ActiveDispatchAlreadyExistsError,
            InvalidRideStateForDispatchError,
            InvalidDispatchStateTransitionError,
            DriverNotEligibleForAssignmentError,
        ),
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
    ) from exc


@router.post(
    "/rides/{ride_id}",
    response_model=DispatchRead,
    status_code=status.HTTP_200_OK,
    summary="Initiate provisional driver dispatch for a ride request",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to dispatch this ride"},
        404: {"description": "Ride request not found"},
        409: {"description": "Ride state invalid, expired, or active dispatch conflict"},
        422: {"description": "Validation error"},
    },
)
async def request_dispatch(
    ride_id: uuid.UUID,
    payload: DispatchCreateRequest | None = None,
    current_user: User = Depends(get_current_user),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DispatchRead:
    """
    Initiate provisional candidate discovery and driver assignment for `ride_id`.
    Returns MATCHED if a driver was provisionally assigned, or NO_DRIVERS_FOUND.
    """
    try:
        return await dispatch_service.request_dispatch(
            current_user=current_user,
            ride_id=ride_id,
            payload=payload,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)


@router.get(
    "/rides/{ride_id}",
    response_model=DispatchRead,
    summary="Retrieve active or latest dispatch for a ride request",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to view this dispatch"},
        404: {"description": "Dispatch or ride request not found"},
    },
)
async def get_dispatch_for_ride(
    ride_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DispatchRead:
    """Retrieve the current active or latest dispatch record for `ride_id`."""
    try:
        return await dispatch_service.get_dispatch_for_ride(
            current_user=current_user,
            ride_id=ride_id,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)


@router.get(
    "/{dispatch_id}",
    response_model=DispatchRead,
    summary="Retrieve single dispatch by ID",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to view this dispatch"},
        404: {"description": "Dispatch not found"},
    },
)
async def get_dispatch(
    dispatch_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DispatchRead:
    """Retrieve dispatch status and provisional assignment details by `dispatch_id`."""
    try:
        return await dispatch_service.get_dispatch(
            current_user=current_user,
            dispatch_id=dispatch_id,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)


@router.post(
    "/{dispatch_id}/cancel",
    response_model=DispatchRead,
    summary="Cancel an active provisional dispatch",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to cancel this dispatch"},
        404: {"description": "Dispatch not found"},
        409: {"description": "Dispatch not in cancellable state"},
    },
)
async def cancel_dispatch(
    dispatch_id: uuid.UUID,
    payload: DispatchCancelRequest | None = None,
    current_user: User = Depends(get_current_user),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DispatchRead:
    """
    Cancel an active provisional dispatch (SEARCHING or MATCHED), safely releasing
    the driver reservation. Idempotent if already cancelled.
    """
    try:
        return await dispatch_service.cancel_dispatch(
            current_user=current_user,
            dispatch_id=dispatch_id,
            payload=payload,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)


@router.post(
    "/{dispatch_id}/decline",
    response_model=DispatchDeclineResponse,
    status_code=status.HTTP_200_OK,
    summary="Decline an active dispatch offer as the assigned driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active assigned driver"},
        404: {"description": "Dispatch not found"},
        409: {"description": "Offer expired, already responded, or unavailable"},
    },
)
async def decline_dispatch_offer(
    dispatch_id: uuid.UUID,
    payload: DispatchDeclineRequest | None = Body(default=None),
    current_driver: User = Depends(require_driver),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DispatchDeclineResponse:
    """Decline a matched offer and immediately cascade to the next eligible driver."""
    try:
        return await dispatch_service.decline_offer(
            current_driver=current_driver,
            dispatch_id=dispatch_id,
            payload=payload,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)


@router.post(
    "/{dispatch_id}/accept",
    response_model=TripRead,
    status_code=status.HTTP_200_OK,
    summary="Atomically accept an active dispatch offer as the assigned driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active assigned driver"},
        404: {"description": "Dispatch not found"},
        409: {"description": "Offer expired, already accepted/declined, or driver ineligible"},
    },
)
async def accept_dispatch_offer(
    dispatch_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> TripRead:
    """Atomically create and accept a Trip from an active MATCHED dispatch offer."""
    try:
        return await dispatch_service.accept_offer(
            current_driver=current_driver,
            dispatch_id=dispatch_id,
        )
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)
