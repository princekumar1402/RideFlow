"""
RideFlow — Driver KYC Document Upload, Listing, Replacement & Streaming Router (M16.2)

Exposes `/api/v1/drivers/me/documents*` and `/api/v1/drivers/me/vehicles/{vehicle_id}/documents*`
strictly protected by `require_driver` and ownership checks.
"""

from datetime import date
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limit import make_rate_limiter
from app.database.session import get_db_session
from app.modules.auth.dependencies import require_driver
from app.modules.documents.schemas import KycDocumentListResponse, KycDocumentRead
from app.modules.documents.service import (
    DocumentBadRequestError,
    DocumentConflictError,
    DocumentNotFoundError,
    DocumentPayloadTooLargeError,
    DocumentServiceError,
    KycDocumentService,
)
from app.modules.users.models import User

router = APIRouter()

_kyc_upload_rate_limiter = make_rate_limiter(
    "kyc_upload",
    lambda: settings.RATE_LIMIT_KYC_UPLOAD_LIMIT,
    lambda: settings.RATE_LIMIT_KYC_UPLOAD_WINDOW_SECONDS,
)


def get_kyc_document_service(
    session: AsyncSession = Depends(get_db_session),
) -> KycDocumentService:
    return KycDocumentService(session)


def _raise_doc_http_error(exc: DocumentServiceError) -> None:
    if isinstance(exc, DocumentNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, DocumentConflictError):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    if isinstance(exc, DocumentPayloadTooLargeError):
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)
        ) from exc
    if isinstance(exc, DocumentBadRequestError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
    ) from exc


@router.post(
    "/me/documents",
    response_model=KycDocumentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a Driver KYC document",
    dependencies=[Depends(_kyc_upload_rate_limiter)],
)
async def upload_driver_document(
    category: str = Form(...),
    file: UploadFile = File(...),
    expires_at: date | None = Form(default=None),
    current_user: User = Depends(require_driver),
    doc_service: KycDocumentService = Depends(get_kyc_document_service),
) -> KycDocumentRead:
    try:
        return await doc_service.upload_driver_document(
            current_user,
            category=category,
            upload=file,
            expires_at=expires_at,
        )
    except DocumentServiceError as exc:
        _raise_doc_http_error(exc)


@router.get(
    "/me/documents",
    response_model=KycDocumentListResponse,
    summary="List the authenticated Driver's KYC documents",
)
async def list_driver_documents(
    include_history: bool = Query(default=False),
    current_user: User = Depends(require_driver),
    doc_service: KycDocumentService = Depends(get_kyc_document_service),
) -> KycDocumentListResponse:
    try:
        return await doc_service.list_driver_documents(
            current_user, include_history=include_history
        )
    except DocumentServiceError as exc:
        _raise_doc_http_error(exc)


@router.post(
    "/me/documents/{document_id}/replace",
    response_model=KycDocumentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Replace an existing Driver KYC document with a new version",
    dependencies=[Depends(_kyc_upload_rate_limiter)],
)
async def replace_driver_document(
    document_id: uuid.UUID,
    file: UploadFile = File(...),
    expires_at: date | None = Form(default=None),
    current_user: User = Depends(require_driver),
    doc_service: KycDocumentService = Depends(get_kyc_document_service),
) -> KycDocumentRead:
    try:
        return await doc_service.replace_driver_document(
            current_user,
            document_id=document_id,
            upload=file,
            expires_at=expires_at,
        )
    except DocumentServiceError as exc:
        _raise_doc_http_error(exc)


@router.post(
    "/me/vehicles/{vehicle_id}/documents",
    response_model=KycDocumentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Upload a compliance document for an owned Vehicle",
    dependencies=[Depends(_kyc_upload_rate_limiter)],
)
async def upload_vehicle_document(
    vehicle_id: uuid.UUID,
    category: str = Form(...),
    file: UploadFile = File(...),
    expires_at: date | None = Form(default=None),
    current_user: User = Depends(require_driver),
    doc_service: KycDocumentService = Depends(get_kyc_document_service),
) -> KycDocumentRead:
    try:
        return await doc_service.upload_vehicle_document(
            current_user,
            vehicle_id=vehicle_id,
            category=category,
            upload=file,
            expires_at=expires_at,
        )
    except DocumentServiceError as exc:
        _raise_doc_http_error(exc)


@router.get(
    "/me/vehicles/{vehicle_id}/documents",
    response_model=KycDocumentListResponse,
    summary="List compliance documents for an owned Vehicle",
)
async def list_vehicle_documents(
    vehicle_id: uuid.UUID,
    include_history: bool = Query(default=False),
    current_user: User = Depends(require_driver),
    doc_service: KycDocumentService = Depends(get_kyc_document_service),
) -> KycDocumentListResponse:
    try:
        return await doc_service.list_vehicle_documents(
            current_user,
            vehicle_id=vehicle_id,
            include_history=include_history,
        )
    except DocumentServiceError as exc:
        _raise_doc_http_error(exc)


@router.post(
    "/me/vehicles/{vehicle_id}/documents/{document_id}/replace",
    response_model=KycDocumentRead,
    status_code=status.HTTP_201_CREATED,
    summary="Replace an existing Vehicle compliance document with a new version",
    dependencies=[Depends(_kyc_upload_rate_limiter)],
)
async def replace_vehicle_document(
    vehicle_id: uuid.UUID,
    document_id: uuid.UUID,
    file: UploadFile = File(...),
    expires_at: date | None = Form(default=None),
    current_user: User = Depends(require_driver),
    doc_service: KycDocumentService = Depends(get_kyc_document_service),
) -> KycDocumentRead:
    try:
        return await doc_service.replace_vehicle_document(
            current_user,
            vehicle_id=vehicle_id,
            document_id=document_id,
            upload=file,
            expires_at=expires_at,
        )
    except DocumentServiceError as exc:
        _raise_doc_http_error(exc)


@router.get(
    "/me/documents/{document_id}/download",
    summary="Stream an owned Driver or Vehicle KYC document",
)
async def download_driver_document(
    document_id: uuid.UUID,
    current_user: User = Depends(require_driver),
    doc_service: KycDocumentService = Depends(get_kyc_document_service),
) -> StreamingResponse:
    try:
        doc, stream = await doc_service.open_driver_document_stream(
            current_user, document_id=document_id
        )
    except DocumentServiceError as exc:
        _raise_doc_http_error(exc)
    return StreamingResponse(
        stream,
        media_type=doc.content_type,
        headers={
            "Content-Disposition": f'inline; filename="{doc.original_filename}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )
