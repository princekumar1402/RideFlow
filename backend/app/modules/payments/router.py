"""
RideFlow — Payments API Router (Milestone 10, Phases 2-5)

Exposes (mounted under `/api/v1/trips`):
- POST /api/v1/trips/{trip_id}/payments            : Initiate online payment (owning passenger)
- POST /api/v1/trips/{trip_id}/payments/cash       : Settle cash payment (assigned driver or admin)
- GET  /api/v1/trips/{trip_id}/payment             : Retrieve payment status (passenger/driver/admin)
- POST /api/v1/trips/{trip_id}/payments/verify     : Verify online checkout payment
- POST /api/v1/trips/{trip_id}/refunds/cash        : Settle cash refund (admin only)
- GET  /api/v1/trips/{trip_id}/cancellation-charge : Retrieve cancellation charge
"""

from datetime import datetime
import uuid

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.session import get_db_session
from app.modules.auth.dependencies import get_current_user, require_admin, require_driver
from app.modules.fares.cancellation import CancellationChargeService
from app.modules.payments.earnings import EarningsService
from app.modules.payments.models import (
    DiscrepancyCode,
    DiscrepancySeverity,
    DiscrepancyStatus,
    ReconciliationRunStatus,
    ReconciliationRunType,
)
from app.modules.payments.payouts import PayoutLeaseError, PayoutService
from app.modules.payments.reconcile import (
    PayoutReconciliationService,
    ReconciliationLeaseError,
    ReconciliationService,
    RefundReconciliationService,
)
from app.modules.payments.reconciliation_admin import FinancialReconciliationAdminService
from app.modules.payments.reconciliation_audit import (
    FinancialReconciliationDetectionService,
)
from app.modules.payments.refunds import RefundLeaseError, RefundService
from app.modules.payments.schemas import (
    AdminLedgerAdjustmentRequest,
    CancellationChargeRead,
    CashPaymentSettleRequest,
    CashRefundRequest,
    DetectedFindingRead,
    DiscrepancyResolveRequest,
    DriverEarningsSummaryRead,
    DriverLedgerEntryRead,
    DriverPayoutMethodRead,
    DriverPayoutRead,
    FinancialAuditLogRead,
    FinancialDiscrepancyDetailRead,
    FinancialDiscrepancyRead,
    FinancialReconciliationRunDetailRead,
    FinancialReconciliationRunRead,
    OnlinePaymentInitiateRequest,
    PaymentInitiateResponse,
    PaymentRead,
    PaymentVerifyRequest,
    PayoutCancelRequest,
    PayoutCreateRequest,
    PayoutMethodCreateRequest,
    PayoutMethodVerifyRequest,
    PayoutReconcileResultRead,
    ReconciliationResultRead,
    ReconciliationRunCreateRequest,
    ReconciliationRunExecuteResponse,
    RefundCreateRequest,
    RefundRead,
    RefundReconcileResultRead,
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
refunds_router = APIRouter()
driver_earnings_router = APIRouter()


def get_earnings_service(
    session: AsyncSession = Depends(get_db_session),
) -> EarningsService:
    """Provide an EarningsService bound to the request's AsyncSession."""
    return EarningsService(session)


def get_payout_service(
    session: AsyncSession = Depends(get_db_session),
) -> PayoutService:
    """Provide a PayoutService bound to the request's AsyncSession."""
    return PayoutService(session)


def get_payout_reconciliation_service(
    session: AsyncSession = Depends(get_db_session),
) -> PayoutReconciliationService:
    """Provide a PayoutReconciliationService bound to the request's AsyncSession."""
    return PayoutReconciliationService(session)


def get_reconciliation_detection_service(
    session: AsyncSession = Depends(get_db_session),
) -> FinancialReconciliationDetectionService:
    """Provide a FinancialReconciliationDetectionService bound to the request's AsyncSession."""
    return FinancialReconciliationDetectionService(session)


def get_reconciliation_admin_service(
    session: AsyncSession = Depends(get_db_session),
) -> FinancialReconciliationAdminService:
    """Provide a FinancialReconciliationAdminService bound to the request's AsyncSession."""
    return FinancialReconciliationAdminService(session)


def get_payment_service(
    session: AsyncSession = Depends(get_db_session),
) -> PaymentService:
    """Provide a PaymentService bound to the request's AsyncSession."""
    return PaymentService(session)


def get_refund_service(
    session: AsyncSession = Depends(get_db_session),
) -> RefundService:
    """Provide a RefundService bound to the request's AsyncSession."""
    return RefundService(session)


def get_cancellation_charge_service(
    session: AsyncSession = Depends(get_db_session),
) -> CancellationChargeService:
    """Provide a CancellationChargeService bound to the request's AsyncSession."""
    return CancellationChargeService(session)


def get_refund_reconciliation_service(
    session: AsyncSession = Depends(get_db_session),
) -> RefundReconciliationService:
    """Provide a RefundReconciliationService bound to the request's AsyncSession."""
    return RefundReconciliationService(session)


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
    if isinstance(exc, (PaymentStateConflictError, PayoutLeaseError)):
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


@admin_payment_router.post(
    "/refunds/{refund_id}/reconcile",
    response_model=RefundReconcileResultRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-triggered refund reconciliation against gateway",
    responses={
        200: {"description": "Refund reconciliation executed and safe result returned"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Refund not found"},
        409: {"description": "Active creation/reconciliation lease conflict"},
    },
)
async def admin_reconcile_refund(
    refund_id: uuid.UUID,
    _admin: User = Depends(require_admin),
    reconcile_service: RefundReconciliationService = Depends(
        get_refund_reconciliation_service
    ),
) -> RefundReconcileResultRead:
    """
    Trigger read-only lease-fenced reconciliation for a single `Refund` (`ADMIN` only).
    Never triggers duplicate `create_refund` calls.
    """
    try:
        return await reconcile_service.reconcile_refund(refund_id=refund_id)
    except RefundLeaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@refunds_router.post(
    "/payments/{payment_id}/refunds",
    response_model=RefundRead,
    status_code=status.HTTP_201_CREATED,
    summary="Initiate an online gateway refund for a captured Payment (ADMIN only)",
    responses={
        200: {"description": "Idempotent replay of existing refund"},
        201: {"description": "Refund created and submitted"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payment not found"},
        409: {"description": "Over-refund, invalid state, or active lease conflict"},
        422: {"description": "Invalid Idempotency-Key or payload"},
        502: {"description": "Gateway rejected refund"},
        504: {"description": "Gateway outcome uncertain; reservation retained"},
    },
)
async def create_online_refund(
    payment_id: uuid.UUID,
    payload: RefundCreateRequest,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    admin_user: User = Depends(require_admin),
    refund_service: RefundService = Depends(get_refund_service),
) -> RefundRead:
    try:
        refund, created = await refund_service.create_online_refund(
            current_user=admin_user,
            payment_id=payment_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        if not created:
            response.status_code = status.HTTP_200_OK
        return refund
    except RefundLeaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@refunds_router.get(
    "/payments/{payment_id}/refunds",
    response_model=list[RefundRead],
    status_code=status.HTTP_200_OK,
    summary="List refunds for a Payment",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to view refunds for this payment"},
        404: {"description": "Payment not found"},
    },
)
async def list_payment_refunds(
    payment_id: uuid.UUID,
    limit: int = 50,
    offset: int = 0,
    current_user: User = Depends(get_current_user),
    refund_service: RefundService = Depends(get_refund_service),
) -> list[RefundRead]:
    try:
        return await refund_service.list_payment_refunds(
            current_user=current_user,
            payment_id=payment_id,
            limit=limit,
            offset=offset,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@refunds_router.get(
    "/refunds/{refund_id}",
    response_model=RefundRead,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a Refund by ID",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to view this refund"},
        404: {"description": "Refund not found"},
    },
)
async def get_refund(
    refund_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    refund_service: RefundService = Depends(get_refund_service),
) -> RefundRead:
    try:
        return await refund_service.get_refund(
            current_user=current_user,
            refund_id=refund_id,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@router.post(
    "/{trip_id}/refunds/cash",
    response_model=RefundRead,
    status_code=status.HTTP_201_CREATED,
    summary="Settle a manual cash refund for a Trip (ADMIN only)",
    responses={
        200: {"description": "Idempotent replay of existing cash refund"},
        201: {"description": "Cash refund settled"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Trip or captured cash payment not found"},
        409: {"description": "Over-refund or invalid payment state"},
    },
)
async def settle_cash_refund(
    trip_id: uuid.UUID,
    payload: CashRefundRequest,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    admin_user: User = Depends(require_admin),
    refund_service: RefundService = Depends(get_refund_service),
) -> RefundRead:
    try:
        refund, created = await refund_service.settle_cash_refund(
            current_user=admin_user,
            trip_id=trip_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        if not created:
            response.status_code = status.HTTP_200_OK
        return refund
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@router.get(
    "/{trip_id}/cancellation-charge",
    response_model=CancellationChargeRead,
    status_code=status.HTTP_200_OK,
    summary="Retrieve cancellation charge for a Trip",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized to view this trip's cancellation charge"},
        404: {"description": "Trip or cancellation charge not found"},
    },
)
async def get_trip_cancellation_charge(
    trip_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    charge_service: CancellationChargeService = Depends(
        get_cancellation_charge_service
    ),
) -> CancellationChargeRead:
    try:
        return await charge_service.get_trip_cancellation_charge(
            current_user=current_user,
            trip_id=trip_id,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.get(
    "/me/earnings/summary",
    response_model=DriverEarningsSummaryRead,
    status_code=status.HTTP_200_OK,
    summary="Retrieve authenticated driver's earnings and balance summary",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required"},
        404: {"description": "Driver profile not found"},
    },
)
async def get_my_earnings_summary(
    current_driver: User = Depends(require_driver),
    earnings_service: EarningsService = Depends(get_earnings_service),
) -> DriverEarningsSummaryRead:
    try:
        return await earnings_service.get_driver_summary(current_user=current_driver)
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.get(
    "/me/earnings/ledger",
    response_model=list[DriverLedgerEntryRead],
    status_code=status.HTTP_200_OK,
    summary="List authenticated driver's immutable earnings ledger entries",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required"},
        404: {"description": "Driver profile not found"},
    },
)
async def list_my_earnings_ledger(
    limit: int = 50,
    offset: int = 0,
    current_driver: User = Depends(require_driver),
    earnings_service: EarningsService = Depends(get_earnings_service),
) -> list[DriverLedgerEntryRead]:
    try:
        return await earnings_service.list_driver_ledger(
            current_user=current_driver,
            limit=limit,
            offset=offset,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.post(
    "/drivers/{driver_profile_id}/adjustments",
    response_model=DriverLedgerEntryRead,
    status_code=status.HTTP_201_CREATED,
    summary="Admin-only manual driver balance adjustment",
    responses={
        200: {"description": "Idempotent replay of existing adjustment"},
        201: {"description": "Ledger adjustment recorded"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Driver profile not found"},
        422: {"description": "Invalid Idempotency-Key or adjustment payload"},
    },
)
async def admin_adjust_driver_balance(
    driver_profile_id: uuid.UUID,
    payload: AdminLedgerAdjustmentRequest,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key"),
    admin_user: User = Depends(require_admin),
    earnings_service: EarningsService = Depends(get_earnings_service),
) -> DriverLedgerEntryRead:
    try:
        entry, created = await earnings_service.admin_adjust_balance(
            current_user=admin_user,
            driver_profile_id=driver_profile_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        if not created:
            response.status_code = status.HTTP_200_OK
        return entry
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.post(
    "/me/payout-methods",
    response_model=DriverPayoutMethodRead,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new payout method for the authenticated driver",
    responses={
        201: {"description": "Payout method registered (pending verification)"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required"},
        404: {"description": "Driver profile not found"},
        422: {"description": "Invalid payout method details"},
    },
)
async def add_my_payout_method(
    payload: PayoutMethodCreateRequest,
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutMethodRead:
    try:
        return await payout_service.add_payout_method(
            current_user=current_driver,
            payload=payload,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.get(
    "/me/payout-methods",
    response_model=list[DriverPayoutMethodRead],
    status_code=status.HTTP_200_OK,
    summary="List payout methods for the authenticated driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required"},
        404: {"description": "Driver profile not found"},
    },
)
async def list_my_payout_methods(
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> list[DriverPayoutMethodRead]:
    try:
        return await payout_service.list_payout_methods(current_user=current_driver)
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.post(
    "/me/payout-methods/{method_id}/primary",
    response_model=DriverPayoutMethodRead,
    status_code=status.HTTP_200_OK,
    summary="Set a payout method as the authenticated driver's primary method",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required or not method owner"},
        404: {"description": "Driver profile or payout method not found"},
        409: {"description": "Payout method is inactive"},
    },
)
async def set_my_primary_payout_method(
    method_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutMethodRead:
    try:
        return await payout_service.set_primary_payout_method(
            current_user=current_driver,
            method_id=method_id,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.delete(
    "/me/payout-methods/{method_id}",
    response_model=DriverPayoutMethodRead,
    status_code=status.HTTP_200_OK,
    summary="Deactivate a payout method owned by the authenticated driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required or not method owner"},
        404: {"description": "Driver profile or payout method not found"},
        409: {"description": "Cannot deactivate method with active payouts"},
    },
)
async def deactivate_my_payout_method(
    method_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutMethodRead:
    try:
        return await payout_service.deactivate_payout_method(
            current_user=current_driver,
            method_id=method_id,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.post(
    "/me/payouts",
    response_model=DriverPayoutRead,
    status_code=status.HTTP_201_CREATED,
    summary="Request a driver payout and reserve funds atomically",
    responses={
        200: {"description": "Idempotent replay of existing payout request"},
        201: {"description": "Payout requested and funds reserved"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required or not payout method owner"},
        404: {"description": "Driver profile or payout method not found"},
        409: {"description": "Insufficient balance, unverified method, or duplicate active payout"},
        422: {"description": "Invalid Idempotency-Key or payout amount"},
    },
)
async def request_my_payout(
    payload: PayoutCreateRequest,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutRead:
    try:
        payout, created = await payout_service.request_payout(
            current_user=current_driver,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        if not created:
            response.status_code = status.HTTP_200_OK
        return payout
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.get(
    "/me/payouts",
    response_model=list[DriverPayoutRead],
    status_code=status.HTTP_200_OK,
    summary="List payouts for the authenticated driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required"},
        404: {"description": "Driver profile not found"},
    },
)
async def list_my_payouts(
    limit: int = 50,
    offset: int = 0,
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> list[DriverPayoutRead]:
    try:
        return await payout_service.list_driver_payouts(
            current_user=current_driver,
            limit=limit,
            offset=offset,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.get(
    "/me/payouts/{payout_id}",
    response_model=DriverPayoutRead,
    status_code=status.HTTP_200_OK,
    summary="Retrieve a specific payout owned by the authenticated driver",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required or not payout owner"},
        404: {"description": "Payout not found"},
    },
)
async def get_my_payout(
    payout_id: uuid.UUID,
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutRead:
    try:
        return await payout_service.get_payout(
            current_user=current_driver,
            payout_id=payout_id,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@driver_earnings_router.post(
    "/me/payouts/{payout_id}/cancel",
    response_model=DriverPayoutRead,
    status_code=status.HTTP_200_OK,
    summary="Cancel a pending driver payout and release reserved funds",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Driver role required or not payout owner"},
        404: {"description": "Payout not found"},
        409: {"description": "Payout cannot be cancelled in its current state"},
    },
)
async def cancel_my_payout(
    payout_id: uuid.UUID,
    payload: PayoutCancelRequest | None = Body(default=None),
    current_driver: User = Depends(require_driver),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutRead:
    try:
        return await payout_service.cancel_payout(
            current_user=current_driver,
            payout_id=payout_id,
            payload=payload,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.post(
    "/payout-methods/{method_id}/verify",
    response_model=DriverPayoutMethodRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-only verification or rejection of a driver payout method",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payout method not found"},
        409: {"description": "Payout method is inactive"},
    },
)
async def admin_verify_payout_method(
    method_id: uuid.UUID,
    payload: PayoutMethodVerifyRequest,
    admin_user: User = Depends(require_admin),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutMethodRead:
    try:
        return await payout_service.admin_verify_payout_method(
            current_user=admin_user,
            method_id=method_id,
            payload=payload,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.get(
    "/payouts/pending",
    response_model=list[DriverPayoutRead],
    status_code=status.HTTP_200_OK,
    summary="Admin-only listing of pending driver payouts awaiting approval",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
    },
)
async def admin_list_pending_payouts(
    limit: int = 50,
    offset: int = 0,
    admin_user: User = Depends(require_admin),
    payout_service: PayoutService = Depends(get_payout_service),
) -> list[DriverPayoutRead]:
    try:
        return await payout_service.admin_list_pending_payouts(
            current_user=admin_user,
            limit=limit,
            offset=offset,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.get(
    "/payouts/{payout_id}",
    response_model=DriverPayoutRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-only retrieval of any driver payout",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payout not found"},
    },
)
async def admin_get_payout(
    payout_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutRead:
    try:
        return await payout_service.get_payout(
            current_user=admin_user,
            payout_id=payout_id,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.post(
    "/payouts/{payout_id}/approve",
    response_model=DriverPayoutRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-only approval and at-most-once gateway submission for a driver payout",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payout not found"},
        409: {"description": "Payout already submitted, leased, or not pending"},
        502: {"description": "Gateway rejected payout creation"},
        504: {"description": "Gateway payout submission outcome uncertain"},
    },
)
async def admin_approve_and_submit_payout(
    payout_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutRead:
    try:
        return await payout_service.approve_and_submit_payout(
            current_user=admin_user,
            payout_id=payout_id,
        )
    except PayoutLeaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.post(
    "/payouts/{payout_id}/cancel",
    response_model=DriverPayoutRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-only cancellation of a pending/approved driver payout before gateway submission",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payout not found"},
        409: {"description": "Payout cannot be cancelled after gateway submission or terminal state"},
    },
)
async def admin_cancel_payout(
    payout_id: uuid.UUID,
    payload: PayoutCancelRequest | None = Body(default=None),
    admin_user: User = Depends(require_admin),
    payout_service: PayoutService = Depends(get_payout_service),
) -> DriverPayoutRead:
    try:
        return await payout_service.cancel_payout(
            current_user=admin_user,
            payout_id=payout_id,
            payload=payload,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.post(
    "/payouts/{payout_id}/reconcile",
    response_model=PayoutReconcileResultRead,
    status_code=status.HTTP_200_OK,
    summary="Admin-only manual reconciliation of a driver payout against the gateway",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Payout not found"},
        409: {"description": "Payout already leased for reconciliation"},
    },
)
async def admin_reconcile_payout(
    payout_id: uuid.UUID,
    _admin_user: User = Depends(require_admin),
    reconcile_service: PayoutReconciliationService = Depends(
        get_payout_reconciliation_service
    ),
) -> PayoutReconcileResultRead:
    try:
        return await reconcile_service.reconcile_payout(payout_id=payout_id)
    except (PayoutLeaseError, ReconciliationLeaseError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.post(
    "/reconciliation/runs",
    response_model=ReconciliationRunExecuteResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Trigger bounded cross-system financial reconciliation (supports dry_run)",
    responses={
        200: {"description": "Dry-run reconciliation completed with zero database writes"},
        201: {"description": "Persisted reconciliation run completed"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        422: {"description": "Invalid lookback_hours, batch_size, or grace_seconds"},
    },
)
async def admin_trigger_reconciliation_run(
    response: Response,
    payload: ReconciliationRunCreateRequest | None = Body(default=None),
    admin_user: User = Depends(require_admin),
    detection_service: FinancialReconciliationDetectionService = Depends(
        get_reconciliation_detection_service
    ),
) -> ReconciliationRunExecuteResponse:
    req = payload or ReconciliationRunCreateRequest()
    try:
        report = await detection_service.run_detection(
            run_type=ReconciliationRunType.MANUAL,
            triggered_by_user_id=admin_user.id,
            dry_run=req.dry_run,
            lookback_hours=req.lookback_hours,
            batch_size=req.batch_size,
            grace_seconds=req.grace_seconds,
        )
        if req.dry_run:
            response.status_code = status.HTTP_200_OK
        return ReconciliationRunExecuteResponse(
            run_id=report.run_id,
            run_type=report.run_type,
            dry_run=report.dry_run,
            status=report.status,
            lookback_hours=report.lookback_hours,
            batch_size=report.batch_size,
            summary_counts=report.summary_counts,
            findings=[
                DetectedFindingRead(
                    discrepancy_code=f.discrepancy_code,
                    severity=f.severity,
                    entity_type=f.entity_type,
                    entity_id=f.entity_id,
                    dedupe_key=f.dedupe_key,
                    expected_amount_paise=f.expected_amount_paise,
                    actual_amount_paise=f.actual_amount_paise,
                    currency=f.currency,
                    details_sanitized=f.details_sanitized,
                )
                for f in report.findings
            ],
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.get(
    "/reconciliation/runs",
    response_model=list[FinancialReconciliationRunRead],
    status_code=status.HTTP_200_OK,
    summary="List paginated financial reconciliation run history",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
    },
)
async def admin_list_reconciliation_runs(
    run_status: ReconciliationRunStatus | None = None,
    run_type: ReconciliationRunType | None = None,
    started_from: datetime | None = None,
    started_to: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
    admin_user: User = Depends(require_admin),
    admin_service: FinancialReconciliationAdminService = Depends(
        get_reconciliation_admin_service
    ),
) -> list[FinancialReconciliationRunRead]:
    try:
        return await admin_service.list_runs(
            current_user=admin_user,
            status=run_status,
            run_type=run_type,
            started_from=started_from,
            started_to=started_to,
            limit=limit,
            offset=offset,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.get(
    "/reconciliation/runs/{run_id}",
    response_model=FinancialReconciliationRunDetailRead,
    status_code=status.HTTP_200_OK,
    summary="Inspect a financial reconciliation run and its observed findings",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Reconciliation run not found"},
    },
)
async def admin_get_reconciliation_run(
    run_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    admin_service: FinancialReconciliationAdminService = Depends(
        get_reconciliation_admin_service
    ),
) -> FinancialReconciliationRunDetailRead:
    try:
        return await admin_service.get_run_detail(
            current_user=admin_user, run_id=run_id
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.get(
    "/reconciliation/discrepancies",
    response_model=list[FinancialDiscrepancyRead],
    status_code=status.HTTP_200_OK,
    summary="List and filter detected financial discrepancies",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
    },
)
async def admin_list_discrepancies(
    disc_status: DiscrepancyStatus | None = None,
    severity: DiscrepancySeverity | None = None,
    discrepancy_code: DiscrepancyCode | None = None,
    entity_type: str | None = None,
    limit: int = 50,
    offset: int = 0,
    admin_user: User = Depends(require_admin),
    admin_service: FinancialReconciliationAdminService = Depends(
        get_reconciliation_admin_service
    ),
) -> list[FinancialDiscrepancyRead]:
    try:
        return await admin_service.list_discrepancies(
            current_user=admin_user,
            status=disc_status,
            severity=severity,
            discrepancy_code=discrepancy_code,
            entity_type=entity_type,
            limit=limit,
            offset=offset,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.get(
    "/reconciliation/discrepancies/{discrepancy_id}",
    response_model=FinancialDiscrepancyDetailRead,
    status_code=status.HTTP_200_OK,
    summary="Inspect detailed discrepancy evidence, history, and resolution metadata",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
        404: {"description": "Discrepancy not found"},
    },
)
async def admin_get_discrepancy(
    discrepancy_id: uuid.UUID,
    admin_user: User = Depends(require_admin),
    admin_service: FinancialReconciliationAdminService = Depends(
        get_reconciliation_admin_service
    ),
) -> FinancialDiscrepancyDetailRead:
    try:
        return await admin_service.get_discrepancy_detail(
            current_user=admin_user, discrepancy_id=discrepancy_id
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.post(
    "/reconciliation/discrepancies/{discrepancy_id}/resolve",
    response_model=FinancialDiscrepancyRead,
    status_code=status.HTTP_200_OK,
    summary="Safely resolve or dismiss an OPEN financial discrepancy with audit logging",
    responses={
        200: {"description": "Discrepancy resolved/dismissed or idempotent replay"},
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required or separation-of-duties violation"},
        404: {"description": "Discrepancy not found"},
        409: {"description": "Underlying condition still exists, stale state, or idempotency mismatch"},
        422: {"description": "Invalid Idempotency-Key or reason (< 10 chars)"},
    },
)
async def admin_resolve_discrepancy(
    discrepancy_id: uuid.UUID,
    payload: DiscrepancyResolveRequest,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    admin_user: User = Depends(require_admin),
    admin_service: FinancialReconciliationAdminService = Depends(
        get_reconciliation_admin_service
    ),
) -> FinancialDiscrepancyRead:
    try:
        resolved, _created = await admin_service.resolve_discrepancy(
            current_user=admin_user,
            discrepancy_id=discrepancy_id,
            idempotency_key=idempotency_key,
            payload=payload,
        )
        return resolved
    except PaymentError as exc:
        _raise_payment_http_error(exc)


@admin_payment_router.get(
    "/reconciliation/audit-logs",
    response_model=list[FinancialAuditLogRead],
    status_code=status.HTTP_200_OK,
    summary="List append-only administrative financial audit logs",
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Admin role required"},
    },
)
async def admin_list_financial_audit_logs(
    action: str | None = None,
    entity_type: str | None = None,
    entity_id: str | None = None,
    admin_user_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
    admin_user: User = Depends(require_admin),
    admin_service: FinancialReconciliationAdminService = Depends(
        get_reconciliation_admin_service
    ),
) -> list[FinancialAuditLogRead]:
    try:
        return await admin_service.list_audit_logs(
            current_user=admin_user,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            admin_user_id=admin_user_id,
            limit=limit,
            offset=offset,
        )
    except PaymentError as exc:
        _raise_payment_http_error(exc)
