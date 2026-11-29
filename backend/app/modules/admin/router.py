"""
RideFlow — Admin API Router (Milestone 4 & Milestone 5 Phase 4)

Exposes `/api/v1/admin` endpoints strictly protected by `require_admin`:
- GET  /status                           : Milestone 4 RBAC verification
- GET  /drivers                          : Paginated driver review queue
- GET  /drivers/{driver_id}              : Detailed driver review view
- POST /drivers/{driver_id}/approve      : Approve submitted driver application
- POST /drivers/{driver_id}/reject       : Reject submitted driver application
- POST /drivers/{driver_id}/suspend      : Suspend driver profile
- POST /drivers/{driver_id}/reinstate    : Reinstate suspended driver profile
- GET  /vehicles                         : Paginated vehicle review queue
- GET  /vehicles/{vehicle_id}            : Detailed vehicle review view
- POST /vehicles/{vehicle_id}/verify     : Verify pending active vehicle
- POST /vehicles/{vehicle_id}/reject     : Reject pending active vehicle
- POST /vehicles/{vehicle_id}/suspend    : Suspend active vehicle
- POST /vehicles/{vehicle_id}/reinstate  : Reinstate suspended vehicle to pending
- GET  /audit-logs                       : Query append-only AdminAuditLog
"""

import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.admin.models import AdminAuditAction, AdminAuditTargetType
from app.modules.admin.schemas import (
    AdminAuditLogListResponse,
    AdminDriverDetail,
    AdminDriverListResponse,
    AdminOptionalReasonRequest,
    AdminReasonRequest,
    AdminVehicleDetail,
    AdminVehicleListResponse,
)
from app.modules.admin.service import (
    AdminComplianceValidationError,
    AdminError,
    AdminService,
    AdminTargetNotFoundError,
    InvalidReviewTransitionError,
    SelfReviewForbiddenError,
    UnauthorizedAdminRoleError,
)
from app.modules.auth.dependencies import require_admin
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
)
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import VehicleType, VehicleVerificationStatus

router = APIRouter()


class AdminStatusResponse(BaseModel):
    status: str
    user_id: uuid.UUID
    role: UserRole


def get_admin_service(
    session: AsyncSession = Depends(get_db_session),
) -> AdminService:
    """Provide an AdminService bound to the current request's AsyncSession."""
    return AdminService(session)


def _raise_admin_http_error(exc: AdminError) -> None:
    if isinstance(exc, (UnauthorizedAdminRoleError, SelfReviewForbiddenError)):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if isinstance(exc, AdminTargetNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, InvalidReviewTransitionError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, AdminComplianceValidationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
    ) from exc


@router.get(
    "/status",
    response_model=AdminStatusResponse,
    summary="Verify Admin role access",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Requires admin role or active account"},
    },
)
async def admin_status_check(
    current_admin: User = Depends(require_admin),
) -> AdminStatusResponse:
    """Minimal protected endpoint accessible only to active Admins."""
    return AdminStatusResponse(
        status="admin_access_granted",
        user_id=current_admin.id,
        role=current_admin.role,
    )


# ---------------------------------------------------------------------------
# Driver Administration
# ---------------------------------------------------------------------------
@router.get(
    "/drivers",
    response_model=AdminDriverListResponse,
    summary="List driver profiles for administrative review",
)
async def list_drivers(
    approval_status: DriverApprovalStatus | None = Query(default=None),
    onboarding_status: DriverOnboardingStatus | None = Query(default=None),
    availability_status: DriverAvailabilityStatus | None = Query(default=None),
    city: str | None = Query(default=None, max_length=80),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminDriverListResponse:
    try:
        return await admin_service.list_drivers(
            current_admin,
            approval_status=approval_status,
            onboarding_status=onboarding_status,
            availability_status=availability_status,
            city=city,
            q=q,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/drivers/{driver_id}",
    response_model=AdminDriverDetail,
    summary="Get full driver detail for Admin review",
)
async def get_driver_detail(
    driver_id: uuid.UUID,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminDriverDetail:
    try:
        return await admin_service.get_driver_detail(current_admin, driver_id)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/drivers/{driver_id}/approve",
    response_model=AdminDriverDetail,
    summary="Approve a submitted driver application",
)
async def approve_driver(
    driver_id: uuid.UUID,
    payload: AdminOptionalReasonRequest = Body(
        default_factory=AdminOptionalReasonRequest
    ),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminDriverDetail:
    try:
        return await admin_service.approve_driver(current_admin, driver_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/drivers/{driver_id}/reject",
    response_model=AdminDriverDetail,
    summary="Reject a submitted driver application",
)
async def reject_driver(
    driver_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminDriverDetail:
    try:
        return await admin_service.reject_driver(current_admin, driver_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/drivers/{driver_id}/suspend",
    response_model=AdminDriverDetail,
    summary="Suspend a driver profile",
)
async def suspend_driver(
    driver_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminDriverDetail:
    try:
        return await admin_service.suspend_driver(current_admin, driver_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/drivers/{driver_id}/reinstate",
    response_model=AdminDriverDetail,
    summary="Reinstate a suspended driver profile",
)
async def reinstate_driver(
    driver_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminDriverDetail:
    try:
        return await admin_service.reinstate_driver(current_admin, driver_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


# ---------------------------------------------------------------------------
# Vehicle Administration
# ---------------------------------------------------------------------------
@router.get(
    "/vehicles",
    response_model=AdminVehicleListResponse,
    summary="List vehicles for administrative verification",
)
async def list_vehicles(
    verification_status: VehicleVerificationStatus | None = Query(default=None),
    vehicle_type: VehicleType | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    driver_profile_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminVehicleListResponse:
    try:
        return await admin_service.list_vehicles(
            current_admin,
            verification_status=verification_status,
            vehicle_type=vehicle_type,
            is_active=is_active,
            driver_profile_id=driver_profile_id,
            q=q,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/vehicles/{vehicle_id}",
    response_model=AdminVehicleDetail,
    summary="Get detailed vehicle and driver review information",
)
async def get_vehicle_detail(
    vehicle_id: uuid.UUID,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminVehicleDetail:
    try:
        return await admin_service.get_vehicle_detail(current_admin, vehicle_id)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/vehicles/{vehicle_id}/verify",
    response_model=AdminVehicleDetail,
    summary="Verify a pending active vehicle",
)
async def verify_vehicle(
    vehicle_id: uuid.UUID,
    payload: AdminOptionalReasonRequest = Body(
        default_factory=AdminOptionalReasonRequest
    ),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminVehicleDetail:
    try:
        return await admin_service.verify_vehicle(current_admin, vehicle_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/vehicles/{vehicle_id}/reject",
    response_model=AdminVehicleDetail,
    summary="Reject a pending active vehicle",
)
async def reject_vehicle(
    vehicle_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminVehicleDetail:
    try:
        return await admin_service.reject_vehicle(current_admin, vehicle_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/vehicles/{vehicle_id}/suspend",
    response_model=AdminVehicleDetail,
    summary="Suspend an active vehicle",
)
async def suspend_vehicle(
    vehicle_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminVehicleDetail:
    try:
        return await admin_service.suspend_vehicle(current_admin, vehicle_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/vehicles/{vehicle_id}/reinstate",
    response_model=AdminVehicleDetail,
    summary="Reinstate a suspended vehicle back to pending review",
)
async def reinstate_vehicle(
    vehicle_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminVehicleDetail:
    try:
        return await admin_service.reinstate_vehicle(current_admin, vehicle_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


# ---------------------------------------------------------------------------
# Audit Logs (Read-Only)
# ---------------------------------------------------------------------------
@router.get(
    "/audit-logs",
    response_model=AdminAuditLogListResponse,
    summary="Query immutable administrative audit logs",
)
async def list_audit_logs(
    action: AdminAuditAction | None = Query(default=None),
    target_type: AdminAuditTargetType | None = Query(default=None),
    admin_user_id: uuid.UUID | None = Query(default=None),
    target_driver_profile_id: uuid.UUID | None = Query(default=None),
    target_vehicle_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminAuditLogListResponse:
    try:
        return await admin_service.list_audit_logs(
            current_admin,
            action=action,
            target_type=target_type,
            admin_user_id=admin_user_id,
            target_driver_profile_id=target_driver_profile_id,
            target_vehicle_id=target_vehicle_id,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)
