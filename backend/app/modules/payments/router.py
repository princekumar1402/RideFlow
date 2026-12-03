"""
RideFlow — Payments API Router (Milestone 10, Phase 2)

Exposes (mounted under `/api/v1/trips`):
- POST /api/v1/trips/{trip_id}/payments      : Initiate online payment (owning passenger)
- POST /api/v1/trips/{trip_id}/payments/cash : Settle cash payment (assigned driver or admin)
- GET  /api/v1/trips/{trip_id}/payment       : Retrieve payment status (passenger/driver/admin)
"""

import uuid

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_db_session
from app.modules.auth.dependencies import get_current_user, require_admin
from app.modules.payments.reconcile import ReconciliationLeaseError, ReconciliationService
from app.modules.payments.schemas import (
    CashPaymentSettleRequest,
    OnlinePaymentInitiateRequest,
    PaymentInitiateResponse,
    PaymentRead,
    PaymentVerifyRequest,
    ReconciliationResultRead,
    WebhookAckResponse,
)
from app.modules.payments.service import (
    PaymentError,
    PaymentGatewayRejectedError,
    PaymentGatewayUncertainError,
    PaymentNotFoundError,
    PaymentService,
    PaymentStateConflictError,
    PaymentValidationError,
    UnauthorizedPaymentAccessError,
)
from app.modules.payments.webhooks import (
    WebhookLeaseError,
    WebhookMalformedPayloadError,
    WebhookPayloadConflictError,
    WebhookService,
    WebhookSignatureError,
)
from app.modules.users.models import User

router = APIRouter()
webhook_router = APIRouter()
admin_payment_router = APIRouter()


def get_payment_service(
    session: AsyncSession = Depends(get_db_session),
) -> PaymentService:
    """Provide a PaymentService bound to the request's AsyncSession."""
    return PaymentService(session)


def get_webhook_service(
    session: AsyncSession = Depends(get_db_session),
) -> WebhookService:
    """Provide a WebhookService bound to the request's AsyncSession."""
    return WebhookService(session)


def get_reconciliation_service(
    session: AsyncSession = Depends(get_db_session),
) -> ReconciliationService:
    """Provide a ReconciliationService bound to the request's AsyncSession."""
    return ReconciliationService(session)


def _raise_payment_http_error(exc: PaymentError) -> None:
    if isinstance(exc, UnauthorizedPaymentAccessError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    if isinstance(exc, PaymentNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(exc, PaymentValidationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    if isinstance(exc, PaymentStateConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    if isinstance(exc, PaymentGatewayRejectedError):
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    if isinstance(exc, PaymentGatewayUncertainError):
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
    ) from exc


@router.post(
    "/{trip_id}/payments",
    response_model=PaymentInitiateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate an online gateway payment for a completed Trip",
    responses={
        200: {"description": "Idempotent replay of existing payment initiation"},
        201: {"description": "Payment and gateway order created"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Only the owning passenger may initiate payment"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip not completed, fare missing, or duplicate payment"},
        422: {"description": "Invalid Idempotency-Key or forbidden request fields"},
        502: {"description": "Gateway rejected order creation"},
        504: {"description": "Gateway outcome uncertain (timeout/transport error)"},
    },
)
async def initiate_online_payment(
    trip_id: uuid.UUID,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    _payload: OnlinePaymentInitiateRequest | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentInitiateResponse:
    """
    Create a `PENDING` online payment and gateway order for a `COMPLETED` Trip.
    Amount is always read server-side from `TripFare.total_amount_paise`.
    """
    try:
        result, created = await payment_service.initiate_online_payment(
            current_user=current_user,
            trip_id=trip_id,
            idempotency_key=idempotency_key,
        )
        if not created:
            response.status_code = status.HTTP_200_OK
        return result
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@router.post(
    "/{trip_id}/payments/verify",
    response_model=PaymentRead,
    status_code=status.HTTP_200_OK,
    summary="Verify an online checkout payment via gateway signature and authoritative fetch",
    responses={
        200: {"description": "Payment verified and updated (or idempotent replay)"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Only the owning passenger may verify payment"},
        404: {"description": "Trip or payment not found"},
        409: {"description": "Payment state, order ID, payment ID, or amount conflict"},
        422: {"description": "Invalid checkout signature or forbidden request fields"},
        502: {"description": "Gateway rejected payment lookup"},
        504: {"description": "Gateway lookup uncertain or payment not captured yet"},
    },
)
async def verify_online_payment(
    trip_id: uuid.UUID,
    payload: PaymentVerifyRequest,
    current_user: User = Depends(get_current_user),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentRead:
    """
    Verify Razorpay checkout callback signature and confirm authoritative
    gateway status/amount/currency before transitioning `Payment`.
    """
    try:
        return await payment_service.verify_online_payment(
            current_user=current_user,
            trip_id=trip_id,
            payload=payload,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@webhook_router.post(
    "/razorpay",
    response_model=WebhookAckResponse,
    status_code=status.HTTP_200_OK,
    summary="Ingest and process signed Razorpay webhook events",
    responses={
        200: {"description": "Webhook event persisted and processed/ignored idempotently"},
        400: {"description": "Malformed webhook JSON body"},
        401: {"description": "Invalid or missing Razorpay webhook signature"},
        409: {"description": "Event ID payload hash conflict or expired processing lease"},
    },
)
async def receive_razorpay_webhook(
    request: Request,
    signature: str = Header(default="", alias="X-Razorpay-Signature"),
    event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
    webhook_service: WebhookService = Depends(get_webhook_service),
) -> WebhookAckResponse:
    """
    Verify `X-Razorpay-Signature` over exact raw body bytes, durably persist
    `WebhookEvent`, and process supported payment lifecycle events safely.
    """
    raw_body = await request.body()
    if len(raw_body) > settings.PAYMENT_WEBHOOK_MAX_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Webhook payload exceeds maximum allowed size.",
        )
    try:
        return await webhook_service.handle_razorpay_webhook(
            raw_body=raw_body,
            signature=signature,
            header_event_id=event_id,
        )
    except WebhookSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
        ) from exc
    except WebhookMalformedPayloadError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except (WebhookPayloadConflictError, WebhookLeaseError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@admin_payment_router.post(
    "/payments/{payment_id}/reconcile",
    response_model=ReconciliationResultRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-triggered payment reconciliation against gateway",
    responses={
        200: {"description": "Reconciliation executed and safe result returned"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payment not found"},
        409: {"description": "Active reconciliation/checkout lease conflict"},
    },
)
async def admin_reconcile_payment(
    payment_id: uuid.UUID,
    _admin: User = Depends(require_admin),
    reconciliation_service: ReconciliationService = Depends(get_reconciliation_service),
) -> ReconciliationResultRead:
    """
    Trigger lease-fenced reconciliation for a single `Payment`.
    Restricted to `ADMIN` users.
    """
    try:
        return await reconciliation_service.reconcile_payment(payment_id=payment_id)
    except ReconciliationLeaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@router.post(
    "/{trip_id}/payments/cash",
    response_model=PaymentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Mark a completed Trip's fare as collected in cash",
    responses={
        200: {"description": "Idempotent replay of settled cash payment"},
        201: {"description": "Cash payment recorded as captured"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Only assigned driver or admin may settle cash"},
        404: {"description": "Trip not found"},
        409: {"description": "Trip not completed, fare missing, or conflicting payment"},
        422: {"description": "Forbidden request fields or invalid Idempotency-Key"},
    },
)
async def settle_cash_payment(
    trip_id: uuid.UUID,
    response: Response,
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", min_length=1, max_length=128
    ),
    _payload: CashPaymentSettleRequest | None = Body(default=None),
    current_user: User = Depends(get_current_user),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentRead:
    """
    Record cash collection for a `COMPLETED` Trip.
    Permitted only for the assigned driver or an admin.
    """
    try:
        result, created = await payment_service.settle_cash_payment(
            current_user=current_user,
            trip_id=trip_id,
            idempotency_key=idempotency_key,
        )
        if not created:
            response.status_code = status.HTTP_200_OK
        return result
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@router.post(
    "/{trip_id}/payments/verify",
    response_model=PaymentRead,
    status_code=status.HTTP_200_OK,
    summary="Verify an online checkout payment via gateway signature and authoritative fetch",
    responses={
        200: {"description": "Payment verified and updated (or idempotent replay)"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Only the owning passenger may verify payment"},
        404: {"description": "Trip or payment not found"},
        409: {"description": "Payment state, order ID, payment ID, or amount conflict"},
        422: {"description": "Invalid checkout signature or forbidden request fields"},
        502: {"description": "Gateway rejected payment lookup"},
        504: {"description": "Gateway lookup uncertain or payment not captured yet"},
    },
)
async def verify_online_payment(
    trip_id: uuid.UUID,
    payload: PaymentVerifyRequest,
    current_user: User = Depends(get_current_user),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentRead:
    """
    Verify Razorpay checkout callback signature and confirm authoritative
    gateway status/amount/currency before transitioning `Payment`.
    """
    try:
        return await payment_service.verify_online_payment(
            current_user=current_user,
            trip_id=trip_id,
            payload=payload,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@webhook_router.post(
    "/razorpay",
    response_model=WebhookAckResponse,
    status_code=status.HTTP_200_OK,
    summary="Ingest and process signed Razorpay webhook events",
    responses={
        200: {"description": "Webhook event persisted and processed/ignored idempotently"},
        400: {"description": "Malformed webhook JSON body"},
        401: {"description": "Invalid or missing Razorpay webhook signature"},
        409: {"description": "Event ID payload hash conflict or expired processing lease"},
    },
)
async def receive_razorpay_webhook(
    request: Request,
    signature: str = Header(default="", alias="X-Razorpay-Signature"),
    event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
    webhook_service: WebhookService = Depends(get_webhook_service),
) -> WebhookAckResponse:
    """
    Verify `X-Razorpay-Signature` over exact raw body bytes, durably persist
    `WebhookEvent`, and process supported payment lifecycle events safely.
    """
    raw_body = await request.body()
    if len(raw_body) > settings.PAYMENT_WEBHOOK_MAX_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Webhook payload exceeds maximum allowed size.",
        )
    try:
        return await webhook_service.handle_razorpay_webhook(
            raw_body=raw_body,
            signature=signature,
            header_event_id=event_id,
        )
    except WebhookSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
        ) from exc
    except WebhookMalformedPayloadError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except (WebhookPayloadConflictError, WebhookLeaseError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@admin_payment_router.post(
    "/payments/{payment_id}/reconcile",
    response_model=ReconciliationResultRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-triggered payment reconciliation against gateway",
    responses={
        200: {"description": "Reconciliation executed and safe result returned"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payment not found"},
        409: {"description": "Active reconciliation/checkout lease conflict"},
    },
)
async def admin_reconcile_payment(
    payment_id: uuid.UUID,
    _admin: User = Depends(require_admin),
    reconciliation_service: ReconciliationService = Depends(get_reconciliation_service),
) -> ReconciliationResultRead:
    """
    Trigger lease-fenced reconciliation for a single `Payment`.
    Restricted to `ADMIN` users.
    """
    try:
        return await reconciliation_service.reconcile_payment(payment_id=payment_id)
    except ReconciliationLeaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@router.get(
    "/{trip_id}/payment",
    response_model=PaymentRead,
    status_code=status.HTTP_200_OK,
    summary="Retrieve payment status and safe summary for a Trip",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to access this trip's payment"},
        404: {"description": "Trip or payment not found"},
    },
)
async def get_trip_payment(
    trip_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentRead:
    """
    Retrieve the latest `Payment` for `trip_id`.
    Permitted for owning passenger, assigned driver, or Admin.
    """
    try:
        return await payment_service.get_trip_payment(
            current_user=current_user,
            trip_id=trip_id,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@router.post(
    "/{trip_id}/payments/verify",
    response_model=PaymentRead,
    status_code=status.HTTP_200_OK,
    summary="Verify an online checkout payment via gateway signature and authoritative fetch",
    responses={
        200: {"description": "Payment verified and updated (or idempotent replay)"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Only the owning passenger may verify payment"},
        404: {"description": "Trip or payment not found"},
        409: {"description": "Payment state, order ID, payment ID, or amount conflict"},
        422: {"description": "Invalid checkout signature or forbidden request fields"},
        502: {"description": "Gateway rejected payment lookup"},
        504: {"description": "Gateway lookup uncertain or payment not captured yet"},
    },
)
async def verify_online_payment(
    trip_id: uuid.UUID,
    payload: PaymentVerifyRequest,
    current_user: User = Depends(get_current_user),
    payment_service: PaymentService = Depends(get_payment_service),
) -> PaymentRead:
    """
    Verify Razorpay checkout callback signature and confirm authoritative
    gateway status/amount/currency before transitioning `Payment`.
    """
    try:
        return await payment_service.verify_online_payment(
            current_user=current_user,
            trip_id=trip_id,
            payload=payload,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@webhook_router.post(
    "/razorpay",
    response_model=WebhookAckResponse,
    status_code=status.HTTP_200_OK,
    summary="Ingest and process signed Razorpay webhook events",
    responses={
        200: {"description": "Webhook event persisted and processed/ignored idempotently"},
        400: {"description": "Malformed webhook JSON body"},
        401: {"description": "Invalid or missing Razorpay webhook signature"},
        409: {"description": "Event ID payload hash conflict or expired processing lease"},
    },
)
async def receive_razorpay_webhook(
    request: Request,
    signature: str = Header(default="", alias="X-Razorpay-Signature"),
    event_id: str | None = Header(default=None, alias="X-Razorpay-Event-Id"),
    webhook_service: WebhookService = Depends(get_webhook_service),
) -> WebhookAckResponse:
    """
    Verify `X-Razorpay-Signature` over exact raw body bytes, durably persist
    `WebhookEvent`, and process supported payment lifecycle events safely.
    """
    raw_body = await request.body()
    if len(raw_body) > settings.PAYMENT_WEBHOOK_MAX_BODY_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Webhook payload exceeds maximum allowed size.",
        )
    try:
        return await webhook_service.handle_razorpay_webhook(
            raw_body=raw_body,
            signature=signature,
            header_event_id=event_id,
        )
    except WebhookSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
        ) from exc
    except WebhookMalformedPayloadError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except (WebhookPayloadConflictError, WebhookLeaseError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc


@admin_payment_router.post(
    "/payments/{payment_id}/reconcile",
    response_model=ReconciliationResultRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-triggered payment reconciliation against gateway",
    responses={
        200: {"description": "Reconciliation executed and safe result returned"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payment not found"},
        409: {"description": "Active reconciliation/checkout lease conflict"},
    },
)
async def admin_reconcile_payment(
    payment_id: uuid.UUID,
    _admin: User = Depends(require_admin),
    reconciliation_service: ReconciliationService = Depends(get_reconciliation_service),
) -> ReconciliationResultRead:
    """
    Trigger lease-fenced reconciliation for a single `Payment`.
    Restricted to `ADMIN` users.
    """
    try:
        return await reconciliation_service.reconcile_payment(payment_id=payment_id)
    except ReconciliationLeaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)
