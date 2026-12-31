"""
RideFlow — Notifications REST API Router (Milestone 11, Checkpoint 11C)

Exposes (mounted under `/api/v1/notifications`):
- GET  /api/v1/notifications                        : Paginated user inbox
- GET  /api/v1/notifications/unread-count           : Unread count for caller
- POST /api/v1/notifications/{notification_id}/read : Mark one notification read
- POST /api/v1/notifications/read-all               : Mark all eligible read
- GET  /api/v1/notifications/preferences            : Effective user preferences
- PUT  /api/v1/notifications/preferences            : Update user preferences
"""

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import (
    rate_limit_admin_notif_action,
    rate_limit_notif_mark_all_read,
    rate_limit_notif_mark_read,
    rate_limit_notif_preferences,
)
from app.database.session import get_db_session
from app.modules.auth.dependencies import get_current_user, require_admin
from app.modules.notifications.admin_service import (
    NotificationAdminService,
    NotificationDeliveryConflictError,
)
from app.modules.notifications.models import (
    NotificationAttemptEventType,
    NotificationCategory,
    NotificationChannel,
    NotificationDeliveryStatus,
)
from app.modules.notifications.schemas import (
    AdminDeliveryActionResponse,
    AdminDeliveryAttemptPage,
    AdminDeliveryDetailRead,
    AdminDeliveryPage,
    AdminDeliveryRetryRequest,
    AdminDeliverySummaryStats,
    AdminUncertainResolveRequest,
    MarkAllReadResponse,
    NotificationEffectivePreferenceRead,
    NotificationPage,
    NotificationPreferenceRead,
    NotificationPreferencesUpdateRequest,
    NotificationRead,
    UnreadCountResponse,
)
from app.modules.notifications.service import (
    NotificationNotFoundError,
    NotificationPreferenceLockedError,
    NotificationService,
    NotificationValidationError,
)
from app.modules.users.models import User

router = APIRouter()
admin_notifications_router = APIRouter()


def get_notification_service(
    session: AsyncSession = Depends(get_db_session),
) -> NotificationService:
    """Provide a NotificationService bound to the current request's AsyncSession."""
    return NotificationService(session)


@router.get(
    "",
    response_model=NotificationPage,
    summary="List authenticated user's notifications",
)
async def list_notifications(
    unread_only: bool = Query(default=False),
    category: NotificationCategory | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
) -> NotificationPage:
    return await service.list_my_notifications(
        current_user=current_user,
        unread_only=unread_only,
        category=category,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/unread-count",
    response_model=UnreadCountResponse,
    summary="Get unread notification count for authenticated user",
)
async def get_unread_count(
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
) -> UnreadCountResponse:
    return await service.get_unread_count(current_user=current_user)


@router.post(
    "/{notification_id}/read",
    response_model=NotificationRead,
    summary="Mark a single notification as read",
    responses={
        404: {"description": "Notification not found"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def mark_notification_read(
    notification_id: uuid.UUID,
    current_user: User = Depends(rate_limit_notif_mark_read),
    service: NotificationService = Depends(get_notification_service),
) -> NotificationRead:
    try:
        return await service.mark_as_read(
            current_user=current_user,
            notification_id=notification_id,
        )
    except NotificationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@router.post(
    "/read-all",
    response_model=MarkAllReadResponse,
    summary="Mark all eligible unread notifications as read",
    responses={429: {"description": "Rate limit exceeded"}},
)
async def mark_all_notifications_read(
    category: NotificationCategory | None = Query(default=None),
    current_user: User = Depends(rate_limit_notif_mark_all_read),
    service: NotificationService = Depends(get_notification_service),
) -> MarkAllReadResponse:
    return await service.mark_all_as_read(
        current_user=current_user,
        category=category,
    )


@router.get(
    "/preferences",
    response_model=list[NotificationEffectivePreferenceRead],
    summary="Get effective notification preferences for authenticated user",
)
async def get_notification_preferences(
    current_user: User = Depends(get_current_user),
    service: NotificationService = Depends(get_notification_service),
) -> list[NotificationEffectivePreferenceRead]:
    return await service.get_effective_preferences(current_user=current_user)


@router.put(
    "/preferences",
    response_model=list[NotificationPreferenceRead],
    summary="Update notification preferences for authenticated user",
    responses={
        422: {"description": "Mandatory/locked preference cannot be disabled"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def update_notification_preferences(
    payload: NotificationPreferencesUpdateRequest,
    current_user: User = Depends(rate_limit_notif_preferences),
    service: NotificationService = Depends(get_notification_service),
) -> list[NotificationPreferenceRead]:
    try:
        return await service.update_preferences(
            current_user=current_user,
            payload=payload,
        )
    except NotificationPreferenceLockedError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


def get_notification_admin_service(
    session: AsyncSession = Depends(get_db_session),
) -> NotificationAdminService:
    return NotificationAdminService(session)


@admin_notifications_router.get(
    "/deliveries",
    response_model=AdminDeliveryPage,
    summary="List notification deliveries (Admin)",
)
async def admin_list_deliveries(
    notification_id: uuid.UUID | None = Query(default=None),
    recipient_user_id: uuid.UUID | None = Query(default=None),
    category: NotificationCategory | None = Query(default=None),
    channel: NotificationChannel | None = Query(default=None),
    delivery_status: NotificationDeliveryStatus | None = Query(default=None, alias="status"),
    provider_name: str | None = Query(default=None),
    created_from: str | None = Query(default=None),
    created_to: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_admin),
    service: NotificationAdminService = Depends(get_notification_admin_service),
) -> AdminDeliveryPage:
    from datetime import datetime as dt

    parsed_from = None
    parsed_to = None
    try:
        if created_from:
            parsed_from = dt.fromisoformat(created_from)
        if created_to:
            parsed_to = dt.fromisoformat(created_to)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid ISO datetime filter.",
        ) from exc
    return await service.list_deliveries(
        current_user=current_user,
        notification_id=notification_id,
        recipient_user_id=recipient_user_id,
        category=category,
        channel=channel,
        status=delivery_status,
        provider_name=provider_name,
        created_from=parsed_from,
        created_to=parsed_to,
        limit=limit,
        offset=offset,
    )


@admin_notifications_router.get(
    "/deliveries/{delivery_id}",
    response_model=AdminDeliveryDetailRead,
    summary="Inspect single notification delivery and attempt history (Admin)",
)
async def admin_get_delivery_detail(
    delivery_id: uuid.UUID,
    current_user: User = Depends(require_admin),
    service: NotificationAdminService = Depends(get_notification_admin_service),
) -> AdminDeliveryDetailRead:
    try:
        return await service.get_delivery_detail(
            current_user=current_user,
            delivery_id=delivery_id,
        )
    except NotificationNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc


@admin_notifications_router.get(
    "/attempts",
    response_model=AdminDeliveryAttemptPage,
    summary="List immutable delivery attempt history (Admin)",
)
async def admin_list_attempts(
    delivery_id: uuid.UUID | None = Query(default=None),
    notification_id: uuid.UUID | None = Query(default=None),
    category: NotificationCategory | None = Query(default=None),
    event_type: NotificationAttemptEventType | None = Query(default=None),
    provider_name: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(require_admin),
    service: NotificationAdminService = Depends(get_notification_admin_service),
) -> AdminDeliveryAttemptPage:
    return await service.list_attempts(
        current_user=current_user,
        delivery_id=delivery_id,
        notification_id=notification_id,
        category=category,
        event_type=event_type,
        provider_name=provider_name,
        limit=limit,
        offset=offset,
    )


@admin_notifications_router.get(
    "/summary",
    response_model=AdminDeliverySummaryStats,
    summary="Get SQL-aggregated notification delivery summary (Admin)",
)
async def admin_delivery_summary(
    lookback_hours: int = Query(default=24, ge=1, le=8760),
    current_user: User = Depends(require_admin),
    service: NotificationAdminService = Depends(get_notification_admin_service),
) -> AdminDeliverySummaryStats:
    return await service.get_summary_stats(
        current_user=current_user,
        lookback_hours=lookback_hours,
    )


@admin_notifications_router.post(
    "/deliveries/{delivery_id}/retry",
    response_model=AdminDeliveryActionResponse,
    summary="Manually retry an eligible failed or dead-letter delivery (Admin)",
    responses={429: {"description": "Rate limit exceeded"}},
)
async def admin_retry_delivery(
    delivery_id: uuid.UUID,
    payload: AdminDeliveryRetryRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    current_user: User = Depends(rate_limit_admin_notif_action),
    service: NotificationAdminService = Depends(get_notification_admin_service),
) -> AdminDeliveryActionResponse:
    try:
        return await service.manual_retry_delivery(
            current_user=current_user,
            delivery_id=delivery_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
    except NotificationNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except NotificationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except NotificationDeliveryConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@admin_notifications_router.post(
    "/deliveries/{delivery_id}/resolve-uncertain",
    response_model=AdminDeliveryActionResponse,
    summary="Resolve an UNCERTAIN_MANUAL_REVIEW delivery (Admin)",
    responses={429: {"description": "Rate limit exceeded"}},
)
async def admin_resolve_uncertain_delivery(
    delivery_id: uuid.UUID,
    payload: AdminUncertainResolveRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    current_user: User = Depends(rate_limit_admin_notif_action),
    service: NotificationAdminService = Depends(get_notification_admin_service),
) -> AdminDeliveryActionResponse:
    try:
        return await service.resolve_uncertain_delivery(
            current_user=current_user,
            delivery_id=delivery_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
    except NotificationNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except NotificationValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except NotificationDeliveryConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
