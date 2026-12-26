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

from datetime import datetime
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_db_session
from app.modules.admin.models import AdminAuditAction, AdminAuditTargetType
from app.modules.admin.schemas import (
    AdminAnalyticsSummaryResponse,
    AdminAuditLogListResponse,
    AdminDispatchListResponse,
    AdminDriverDetail,
    AdminDriverListResponse,
    AdminKycDocumentDetail,
    AdminKycDocumentListResponse,
    AdminOptionalReasonRequest,
    AdminPassengerDetail,
    AdminPassengerListResponse,
    AdminReasonRequest,
    AdminRideListResponse,
    AdminTripListResponse,
    AdminVehicleDetail,
    AdminVehicleListResponse,
)
from app.modules.dispatch.models import DispatchStatus
from app.modules.documents.models import KycDocumentStatus, KycOwnerType
from app.modules.documents.schemas import KycDocumentListResponse, KycDocumentRead
from app.modules.rides.models import RideRequestStatus, RideType
from app.modules.trips.models import TripStatus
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
    "/analytics/summary",
    response_model=AdminAnalyticsSummaryResponse,
    summary="Platform-wide operational and financial analytics summary (API-044)",
)
async def get_analytics_summary(
    lookback_hours: int = Query(default=24, ge=1, le=720),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminAnalyticsSummaryResponse:
    try:
        return await admin_service.get_analytics_summary(
            current_admin,
            lookback_hours=lookback_hours,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/audit-logs",
    response_model=AdminAuditLogListResponse,
    summary="Query immutable administrative audit logs",
)
async def list_audit_logs(
    action: AdminAuditAction | None = Query(default=None),
    target_type: AdminAuditTargetType | None = Query(default=None),
    admin_user_id: uuid.UUID | None = Query(default=None),
    target_user_id: uuid.UUID | None = Query(default=None),
    target_driver_profile_id: uuid.UUID | None = Query(default=None),
    target_vehicle_id: uuid.UUID | None = Query(default=None),
    created_from: datetime | None = Query(default=None),
    created_to: datetime | None = Query(default=None),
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
            target_user_id=target_user_id,
            target_driver_profile_id=target_driver_profile_id,
            target_vehicle_id=target_vehicle_id,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


# ---------------------------------------------------------------------------
# Passenger Governance (M15.1)
# ---------------------------------------------------------------------------
@router.get(
    "/passengers",
    response_model=AdminPassengerListResponse,
    summary="List passenger accounts with optional status, profile, and search filters",
)
async def list_passengers(
    is_active: bool | None = Query(default=None),
    has_profile: bool | None = Query(default=None),
    q: str | None = Query(default=None, min_length=1, max_length=100),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminPassengerListResponse:
    try:
        return await admin_service.list_passengers(
            current_admin,
            is_active=is_active,
            has_profile=has_profile,
            q=q,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/passengers/{user_id}",
    response_model=AdminPassengerDetail,
    summary="Inspect passenger account details and operational ride summary",
)
async def get_passenger_detail(
    user_id: uuid.UUID,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminPassengerDetail:
    try:
        return await admin_service.get_passenger_detail(current_admin, user_id)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/passengers/{user_id}/suspend",
    response_model=AdminPassengerDetail,
    summary="Suspend a passenger account and revoke all active sessions",
)
async def suspend_passenger(
    user_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminPassengerDetail:
    try:
        return await admin_service.suspend_passenger(current_admin, user_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/passengers/{user_id}/activate",
    response_model=AdminPassengerDetail,
    summary="Reactivate a suspended passenger account",
)
async def activate_passenger(
    user_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminPassengerDetail:
    try:
        return await admin_service.activate_passenger(current_admin, user_id, payload)
    except AdminError as exc:
        _raise_admin_http_error(exc)


# ---------------------------------------------------------------------------
# Global Operational Lists (M15.2 — Read-Only)
# ---------------------------------------------------------------------------
@router.get(
    "/rides",
    response_model=AdminRideListResponse,
    summary="Global paginated ride request list (API-040)",
)
async def list_admin_rides(
    status: RideRequestStatus | None = Query(default=None),
    ride_type: RideType | None = Query(default=None),
    passenger_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None, min_length=1, max_length=100),
    created_from: datetime | None = Query(default=None),
    created_to: datetime | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminRideListResponse:
    try:
        return await admin_service.list_rides(
            current_admin,
            status=status,
            ride_type=ride_type,
            passenger_id=passenger_id,
            q=q,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/trips",
    response_model=AdminTripListResponse,
    summary="Global paginated trip list (API-041)",
)
async def list_admin_trips(
    status: TripStatus | None = Query(default=None),
    passenger_id: uuid.UUID | None = Query(default=None),
    driver_profile_id: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None, min_length=1, max_length=100),
    created_from: datetime | None = Query(default=None),
    created_to: datetime | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminTripListResponse:
    try:
        return await admin_service.list_trips(
            current_admin,
            status=status,
            passenger_id=passenger_id,
            driver_profile_id=driver_profile_id,
            q=q,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/dispatches",
    response_model=AdminDispatchListResponse,
    summary="Global paginated dispatch queue (API-042)",
)
async def list_admin_dispatches(
    status: DispatchStatus | None = Query(default=None),
    ride_request_id: uuid.UUID | None = Query(default=None),
    driver_profile_id: uuid.UUID | None = Query(default=None),
    created_from: datetime | None = Query(default=None),
    created_to: datetime | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminDispatchListResponse:
    try:
        return await admin_service.list_dispatches(
            current_admin,
            status=status,
            ride_request_id=ride_request_id,
            driver_profile_id=driver_profile_id,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


# ---------------------------------------------------------------------------
# KYC Document Review & Audit (Milestone 16.3)
# ---------------------------------------------------------------------------
@router.get(
    "/documents",
    response_model=AdminKycDocumentListResponse,
    summary="Paginated KYC document review queue",
)
async def list_admin_kyc_documents(
    owner_type: KycOwnerType | None = Query(default=None),
    status: KycDocumentStatus | None = Query(default=None),
    category: str | None = Query(default=None, min_length=1, max_length=64),
    driver_profile_id: uuid.UUID | None = Query(default=None),
    vehicle_id: uuid.UUID | None = Query(default=None),
    is_current: bool | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminKycDocumentListResponse:
    try:
        return await admin_service.list_kyc_documents(
            current_admin,
            owner_type=owner_type,
            status=status,
            category=category,
            driver_profile_id=driver_profile_id,
            vehicle_id=vehicle_id,
            is_current=is_current,
            limit=limit,
            offset=offset,
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/drivers/{driver_id}/documents",
    response_model=KycDocumentListResponse,
    summary="List KYC documents for a driver",
)
async def list_admin_driver_kyc_documents(
    driver_id: uuid.UUID,
    include_history: bool = Query(default=False),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> KycDocumentListResponse:
    try:
        return await admin_service.list_driver_kyc_documents(
            current_admin, driver_id, include_history=include_history
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/vehicles/{vehicle_id}/documents",
    response_model=KycDocumentListResponse,
    summary="List KYC documents for a vehicle",
)
async def list_admin_vehicle_kyc_documents(
    vehicle_id: uuid.UUID,
    include_history: bool = Query(default=False),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> KycDocumentListResponse:
    try:
        return await admin_service.list_vehicle_kyc_documents(
            current_admin, vehicle_id, include_history=include_history
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/documents/{document_id}",
    response_model=AdminKycDocumentDetail,
    summary="Get KYC document metadata and version history",
)
async def get_admin_kyc_document_detail(
    document_id: uuid.UUID,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> AdminKycDocumentDetail:
    try:
        return await admin_service.get_kyc_document_detail(current_admin, document_id)
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.get(
    "/documents/{document_id}/download",
    summary="Authorized Admin streaming download of a KYC document",
)
async def download_admin_kyc_document(
    document_id: uuid.UUID,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> StreamingResponse:
    try:
        doc, stream = await admin_service.open_kyc_document_stream(
            current_admin, document_id
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)
    return StreamingResponse(
        stream,
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f'inline; filename="{doc.original_filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post(
    "/documents/{document_id}/approve",
    response_model=KycDocumentRead,
    summary="Approve a pending KYC document",
)
async def approve_admin_kyc_document(
    document_id: uuid.UUID,
    payload: AdminOptionalReasonRequest = Body(
        default_factory=AdminOptionalReasonRequest
    ),
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> KycDocumentRead:
    try:
        return await admin_service.approve_kyc_document(
            current_admin, document_id, payload
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)


@router.post(
    "/documents/{document_id}/reject",
    response_model=KycDocumentRead,
    summary="Reject a pending KYC document with mandatory reason",
)
async def reject_admin_kyc_document(
    document_id: uuid.UUID,
    payload: AdminReasonRequest,
    current_admin: User = Depends(require_admin),
    admin_service: AdminService = Depends(get_admin_service),
) -> KycDocumentRead:
    try:
        return await admin_service.reject_kyc_document(
            current_admin, document_id, payload
        )
    except AdminError as exc:
        _raise_admin_http_error(exc)
