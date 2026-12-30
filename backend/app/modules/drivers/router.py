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

from datetime import date
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.auth.dependencies import require_driver
from app.modules.drivers.schemas import (
    DriverAvailabilityRead,
    DriverAvailabilityUpdate,
    DriverLocationRead,
    DriverLocationUpdate,
    DriverOnlineHoursRead,
    DriverProfileCreate,
    DriverProfileRead,
    DriverProfileUpdate,
)
from app.modules.drivers.sessions import DriverOnlineHoursService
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
from app.modules.dispatch.router import _raise_dispatch_http_error, get_dispatch_service
from app.modules.dispatch.schemas import DriverOfferListResponse
from app.modules.dispatch.service import DispatchError, DispatchService
from app.modules.payments.analytics import DriverEarningsAnalyticsService
from app.modules.payments.schemas import (
    DriverEarningsAnalyticsRead,
    EarningsAnalyticsGranularity,
)
from app.modules.trips.models import TripStatus
from app.modules.trips.router import _raise_trip_http_error, get_trip_service
from app.modules.trips.schemas import TripListResponse, TripRead
from app.modules.trips.service import TripError, TripService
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


@router.get(
    "/me/active-trip",
    response_model=TripRead | None,
    summary="Retrieve authenticated driver's active trip",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
    },
)
async def get_driver_active_trip(
    current_driver: User = Depends(require_driver),
    trip_service: TripService = Depends(get_trip_service),
) -> TripRead | None:
    """Return the authenticated driver's active Trip (`created`, `accepted`, `in_progress`), or null."""
    try:
        return await trip_service.get_driver_active_trip(current_driver)
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/me/trips",
    response_model=TripListResponse,
    summary="List authenticated driver's trip history",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
    },
)
async def list_driver_trips(
    status_filter: TripStatus | None = Query(
        default=None,
        alias="status",
        description="Optional filter by trip status.",
    ),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_driver: User = Depends(require_driver),
    trip_service: TripService = Depends(get_trip_service),
) -> TripListResponse:
    """List all trips assigned to the authenticated driver newest-first."""
    try:
        return await trip_service.list_driver_trips(
            current_driver,
            status_filter=status_filter,
            limit=limit,
            offset=offset,
        )
    except TripError as exc:
        _raise_trip_http_error(exc)


@router.get(
    "/me/offers",
    response_model=DriverOfferListResponse,
    summary="List active unexpired dispatch offers for the authenticated driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
    },
)
async def list_driver_offers(
    current_driver: User = Depends(require_driver),
    dispatch_service: DispatchService = Depends(get_dispatch_service),
) -> DriverOfferListResponse:
    """Return active, unexpired MATCHED offers assigned to the authenticated driver."""
    try:
        return await dispatch_service.list_driver_offers(current_driver)
    except DispatchError as exc:
        _raise_dispatch_http_error(exc)


def get_driver_online_hours_service(
    session: AsyncSession = Depends(get_db_session),
) -> DriverOnlineHoursService:
    return DriverOnlineHoursService(session)


@router.get(
    "/me/analytics/online-hours",
    response_model=DriverOnlineHoursRead,
    summary="Get authenticated driver's online-hours analytics",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile not found"},
        422: {"description": "Invalid date range"},
    },
)
async def get_driver_online_hours(
    date_from: date | None = Query(
        default=None,
        description="Inclusive start date in Asia/Kolkata (YYYY-MM-DD).",
    ),
    date_to: date | None = Query(
        default=None,
        description="Inclusive end date in Asia/Kolkata (YYYY-MM-DD).",
    ),
    current_driver: User = Depends(require_driver),
    analytics_service: DriverOnlineHoursService = Depends(
        get_driver_online_hours_service
    ),
) -> DriverOnlineHoursRead:
    """Return authenticated driver's online hours broken down by Asia/Kolkata date."""
    try:
        return await analytics_service.get_driver_online_hours(
            current_user=current_driver,
            date_from=date_from,
            date_to=date_to,
        )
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
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def get_driver_earnings_analytics_service(
    session: AsyncSession = Depends(get_db_session),
) -> DriverEarningsAnalyticsService:
    return DriverEarningsAnalyticsService(session)


@router.get(
    "/me/analytics/earnings",
    response_model=DriverEarningsAnalyticsRead,
    summary="Get authenticated driver's earnings period breakdown",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires active driver account"},
        404: {"description": "Driver profile not found"},
        422: {"description": "Invalid granularity or date range"},
    },
)
async def get_driver_earnings_analytics(
    granularity: EarningsAnalyticsGranularity = Query(
        default=EarningsAnalyticsGranularity.DAILY,
        description="Reporting granularity: daily, weekly, or monthly.",
    ),
    date_from: date | None = Query(
        default=None,
        description="Inclusive start date in Asia/Kolkata (YYYY-MM-DD).",
    ),
    date_to: date | None = Query(
        default=None,
        description="Inclusive end date in Asia/Kolkata (YYYY-MM-DD).",
    ),
    current_driver: User = Depends(require_driver),
    analytics_service: DriverEarningsAnalyticsService = Depends(
        get_driver_earnings_analytics_service
    ),
) -> DriverEarningsAnalyticsRead:
    """Return authenticated driver's daily, weekly, or monthly earnings breakdown in Asia/Kolkata."""
    try:
        return await analytics_service.get_driver_earnings_analytics(
            current_user=current_driver,
            granularity=granularity,
            date_from=date_from,
            date_to=date_to,
        )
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
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
