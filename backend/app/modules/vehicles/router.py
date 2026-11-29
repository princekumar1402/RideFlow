"""
RideFlow — Vehicles API Router (Milestone 5, Phase 3)

Mounted under `/api/v1/drivers`:
- POST  /me/vehicles                      : Register a new vehicle
- GET   /me/vehicles                      : List driver's vehicles
- GET   /me/vehicles/{vehicle_id}         : Get single owned vehicle
- PATCH /me/vehicles/{vehicle_id}         : Partial update & compliance resets
- PATCH /me/vehicles/{vehicle_id}/primary : Switch primary vehicle atomically
- POST  /me/vehicles/{vehicle_id}/deactivate : Soft-deactivate vehicle
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import require_driver
from app.modules.users.models import User
from app.modules.vehicles.schemas import (
    VehicleCreate,
    VehicleListResponse,
    VehicleRead,
    VehicleUpdate,
)
from app.modules.vehicles.service import (
    DriverProfileMissingError,
    DuplicateVehicleIdentityError,
    InvalidVehicleStateError,
    UnauthorizedVehicleRoleError,
    VehicleNotFoundError,
    VehicleService,
)

router = APIRouter()


def get_vehicle_service(
    session: AsyncSession = Depends(get_db_session),
) -> VehicleService:
    """Provide a VehicleService bound to the current request's AsyncSession."""
    return VehicleService(session)


@router.post(
    "/me/vehicles",
    response_model=VehicleRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a vehicle for the authenticated driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile not found"},
        409: {"description": "Active registration number or VIN already registered"},
    },
)
async def register_vehicle(
    payload: VehicleCreate,
    current_driver: User = Depends(require_driver),
    vehicle_service: VehicleService = Depends(get_vehicle_service),
) -> VehicleRead:
    """Register a vehicle; the driver's first vehicle automatically becomes primary."""
    try:
        return await vehicle_service.register_vehicle(current_driver, payload)
    except UnauthorizedVehicleRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except DriverProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DuplicateVehicleIdentityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.get(
    "/me/vehicles",
    response_model=VehicleListResponse,
    summary="List authenticated driver's registered vehicles",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile not found"},
    },
)
async def list_vehicles(
    include_inactive: bool = Query(
        default=False,
        description="Include soft-deactivated historical vehicles when true.",
    ),
    current_driver: User = Depends(require_driver),
    vehicle_service: VehicleService = Depends(get_vehicle_service),
) -> VehicleListResponse:
    """List driver vehicles (active only by default)."""
    try:
        return await vehicle_service.list_vehicles(
            current_driver, include_inactive=include_inactive
        )
    except UnauthorizedVehicleRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except DriverProfileMissingError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.get(
    "/me/vehicles/{vehicle_id}",
    response_model=VehicleRead,
    summary="Get a single owned vehicle",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile or owned vehicle not found"},
    },
)
async def get_vehicle(
    vehicle_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    vehicle_service: VehicleService = Depends(get_vehicle_service),
) -> VehicleRead:
    """Return vehicle details strictly scoped to the authenticated driver."""
    try:
        return await vehicle_service.get_vehicle(current_driver, vehicle_id)
    except UnauthorizedVehicleRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except (DriverProfileMissingError, VehicleNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.patch(
    "/me/vehicles/{vehicle_id}",
    response_model=VehicleRead,
    summary="Partially update an owned vehicle",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile or owned vehicle not found"},
        409: {"description": "Duplicate registration/VIN or invalid vehicle/trip state"},
    },
)
async def update_vehicle(
    vehicle_id: uuid.UUID,
    payload: VehicleUpdate,
    current_driver: User = Depends(require_driver),
    vehicle_service: VehicleService = Depends(get_vehicle_service),
) -> VehicleRead:
    """Update vehicle specs; resets verified/rejected status back to pending."""
    try:
        return await vehicle_service.update_vehicle(
            current_driver, vehicle_id, payload
        )
    except UnauthorizedVehicleRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except (DriverProfileMissingError, VehicleNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (DuplicateVehicleIdentityError, InvalidVehicleStateError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.patch(
    "/me/vehicles/{vehicle_id}/primary",
    response_model=VehicleRead,
    summary="Set an active vehicle as the driver's primary vehicle",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile or owned vehicle not found"},
        409: {"description": "Vehicle inactive/suspended or driver currently on trip"},
    },
)
async def set_primary_vehicle(
    vehicle_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    vehicle_service: VehicleService = Depends(get_vehicle_service),
) -> VehicleRead:
    """Atomically promote this vehicle to primary and demote any previous primary."""
    try:
        return await vehicle_service.set_primary_vehicle(current_driver, vehicle_id)
    except UnauthorizedVehicleRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except (DriverProfileMissingError, VehicleNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except InvalidVehicleStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.post(
    "/me/vehicles/{vehicle_id}/deactivate",
    response_model=VehicleRead,
    status_code=status.HTTP_200_OK,
    summary="Soft-deactivate an owned vehicle",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile or owned vehicle not found"},
        409: {"description": "Cannot deactivate primary vehicle while on trip"},
    },
)
async def deactivate_vehicle(
    vehicle_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    vehicle_service: VehicleService = Depends(get_vehicle_service),
) -> VehicleRead:
    """Soft-retire a vehicle cleanly while preserving historical records."""
    try:
        return await vehicle_service.deactivate_vehicle(current_driver, vehicle_id)
    except UnauthorizedVehicleRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except (DriverProfileMissingError, VehicleNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except InvalidVehicleStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
