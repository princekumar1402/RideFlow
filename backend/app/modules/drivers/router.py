"""
RideFlow — Drivers API Router (Milestone 4 & Milestone 5 Phase 2)

Exposes `/api/v1/drivers` endpoints:
- GET   /access          : Minimal Driver role access verification (Milestone 4)
- POST  /me/profile      : Create incomplete DriverProfile draft
- GET   /me/profile      : Retrieve authenticated driver's own profile
- PATCH /me/profile      : Partially update driver profile
- POST  /me/submit       : Validate and submit (or resubmit) application
- GET   /me/availability : Retrieve availability status and computed blockers
- PATCH /me/availability : Transition availability (`online` or `offline`)
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import require_driver
from app.modules.drivers.schemas import (
    DriverAvailabilityRead,
    DriverAvailabilityUpdate,
    DriverLocationRead,
    DriverLocationUpdate,
    DriverProfileCreate,
    DriverProfileRead,
    DriverProfileUpdate,
)
from app.modules.drivers.service import (
    DriverLocationNotFoundError,
    DriverNotEligibleError,
    DriverProfileAlreadyExistsError,
    DriverProfileNotFoundError,
    DriverService,
    DuplicatePhoneOrLicenseError,
    ExpiredLicenseError,
    InactiveDriverAccountError,
    IncompleteApplicationError,
    InvalidLocationTelemetryError,
    InvalidOnboardingStateError,
    UnauthorizedDriverRoleError,
    VehicleEligibilityChecker,
)
from app.modules.users.models import User, UserRole
from app.modules.vehicles.service import DatabaseVehicleEligibilityChecker

router = APIRouter()


class DriverAccessResponse(BaseModel):
    status: str
    user_id: uuid.UUID
    role: UserRole


def get_vehicle_eligibility_checker(
    session: AsyncSession = Depends(get_db_session),
) -> VehicleEligibilityChecker:
    """PostgreSQL-backed vehicle eligibility checker (Milestone 5 Phase 3)."""
    return DatabaseVehicleEligibilityChecker(session)


def get_driver_service(
    session: AsyncSession = Depends(get_db_session),
    vehicle_checker: VehicleEligibilityChecker = Depends(
        get_vehicle_eligibility_checker
    ),
) -> DriverService:
    """Provide a DriverService bound to the current request's AsyncSession."""
    return DriverService(session, vehicle_checker=vehicle_checker)


@router.get(
    "/access",
    response_model=DriverAccessResponse,
    summary="Verify Driver role access",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
    },
)
async def driver_access_check(
    current_driver: User = Depends(require_driver),
) -> DriverAccessResponse:
    """Minimal protected endpoint accessible only to active Drivers."""
    return DriverAccessResponse(
        status="driver_access_granted",
        user_id=current_driver.id,
        role=current_driver.role,
    )


@router.post(
    "/me/profile",
    response_model=DriverProfileRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create initial driver profile draft",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
        409: {"description": "Profile, phone number, or license already exists"},
    },
)
async def create_driver_profile(
    payload: DriverProfileCreate,
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverProfileRead:
    """Create a new DriverProfile draft in INCOMPLETE/PENDING/OFFLINE state."""
    try:
        return await driver_service.create_profile(current_driver, payload)
    except (DriverProfileAlreadyExistsError, DuplicatePhoneOrLicenseError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except UnauthorizedDriverRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.get(
    "/me/profile",
    response_model=DriverProfileRead,
    summary="Get authenticated driver profile",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
        404: {"description": "Driver profile not found"},
    },
)
async def get_driver_profile(
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverProfileRead:
    """Retrieve the authenticated driver's own profile."""
    try:
        return await driver_service.get_profile(current_driver)
    except DriverProfileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except UnauthorizedDriverRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.patch(
    "/me/profile",
    response_model=DriverProfileRead,
    summary="Partially update authenticated driver profile",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
        404: {"description": "Driver profile not found"},
        409: {"description": "Phone number or license already registered"},
    },
)
async def patch_driver_profile(
    payload: DriverProfileUpdate,
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverProfileRead:
    """Partially update driver profile; license changes on approved drivers reset approval."""
    try:
        return await driver_service.patch_profile(current_driver, payload)
    except DriverProfileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except DuplicatePhoneOrLicenseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except UnauthorizedDriverRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.post(
    "/me/submit",
    response_model=DriverProfileRead,
    status_code=status.HTTP_200_OK,
    summary="Submit or resubmit driver onboarding application",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
        404: {"description": "Driver profile not found"},
        409: {"description": "Invalid onboarding/approval state for submission"},
        422: {"description": "Incomplete application or expired license"},
    },
)
async def submit_driver_application(
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverProfileRead:
    """Validate complete onboarding requirements and submit application for review."""
    try:
        return await driver_service.submit_application(current_driver)
    except DriverProfileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except InvalidOnboardingStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except (IncompleteApplicationError, ExpiredLicenseError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except UnauthorizedDriverRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.get(
    "/me/availability",
    response_model=DriverAvailabilityRead,
    summary="Get driver operational availability and blockers",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
        404: {"description": "Driver profile not found"},
    },
)
async def get_driver_availability(
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverAvailabilityRead:
    """Return availability status, lifecycle states, and server-computed blockers."""
    try:
        return await driver_service.get_availability(current_driver)
    except DriverProfileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except UnauthorizedDriverRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.patch(
    "/me/availability",
    response_model=DriverProfileRead,
    summary="Update driver operational availability (online or offline)",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires driver role or active account"},
        404: {"description": "Driver profile not found"},
        409: {"description": "Driver not eligible to go online or currently on trip"},
    },
)
async def update_driver_availability(
    payload: DriverAvailabilityUpdate,
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverProfileRead:
    """Transition driver availability between `offline` and `online`."""
    try:
        return await driver_service.update_availability(current_driver, payload)
    except DriverProfileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (InactiveDriverAccountError, UnauthorizedDriverRoleError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except DriverNotEligibleError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except InvalidLocationTelemetryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get(
    "/me/location",
    response_model=DriverLocationRead,
    summary="Retrieve authenticated driver's latest stored location",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile or location not found"},
    },
)
async def get_driver_location(
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverLocationRead:
    """Retrieve the authenticated driver's latest stored WGS84 coordinates."""
    try:
        return await driver_service.get_location(current_driver)
    except (DriverProfileNotFoundError, DriverLocationNotFoundError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except UnauthorizedDriverRoleError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc


@router.put(
    "/me/location",
    response_model=DriverLocationRead,
    summary="Update authenticated online driver's WGS84 location",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile not found"},
        409: {"description": "Driver is offline, unapproved, suspended, or lacks eligible vehicle"},
        422: {"description": "Invalid coordinates"},
    },
)
async def update_driver_location(
    payload: DriverLocationUpdate,
    current_driver: User = Depends(require_driver),
    driver_service: DriverService = Depends(get_driver_service),
) -> DriverLocationRead:
    """Atomically UPSERT the online driver's WGS84 location."""
    try:
        return await driver_service.update_location(current_driver, payload)
    except DriverProfileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except (InactiveDriverAccountError, UnauthorizedDriverRoleError) as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except DriverNotEligibleError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except InvalidLocationTelemetryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
