"""RideFlow — KYC Document Service (Milestone 16)."""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date
import logging
import uuid

from fastapi import UploadFile
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.documents.models import KycDocument, KycOwnerType
from app.modules.documents.registry import resolve_enabled_category
from app.modules.documents.repository import KycDocumentRepository
from app.modules.documents.schemas import KycDocumentListResponse, KycDocumentRead
from app.modules.documents.storage import (
    DocumentScanner,
    DocumentStorageError,
    DocumentStorageProvider,
    NoOpDocumentScanner,
    build_storage_key,
    get_document_storage,
)
from app.modules.documents.validation import (
    DocumentTooLargeError,
    DocumentValidationError,
    read_and_validate_upload,
)
from app.modules.users.models import User

logger = logging.getLogger(__name__)


class DocumentServiceError(Exception):
    """Base domain error for KYC document operations."""


class DocumentNotFoundError(DocumentServiceError):
    """Raised when a driver profile, vehicle, or document is not found/owned."""


class DocumentConflictError(DocumentServiceError):
    """Raised when uploading a duplicate active document or replacing non-current."""


class DocumentBadRequestError(DocumentServiceError):
    """Raised when category or file content validation fails."""


class DocumentPayloadTooLargeError(DocumentServiceError):
    """Raised when uploaded file exceeds max configured bytes."""


class KycDocumentService:
    """Service orchestrating Driver & Vehicle KYC uploads, replacements, and streaming."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        storage: DocumentStorageProvider | None = None,
        scanner: DocumentScanner | None = None,
    ) -> None:
        self.session = session
        self.repo = KycDocumentRepository(session)
        self.storage = storage or get_document_storage()
        self.scanner = scanner or NoOpDocumentScanner()

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        if self.session.in_transaction():
            async with self.session.begin_nested():
                yield
            await self.session.commit()
        else:
            async with self.session.begin():
                yield

    async def _require_driver_profile_id(self, user: User) -> uuid.UUID:
        profile = await self.repo.get_driver_profile_by_user_id(user.id)
        if profile is None:
            raise DocumentNotFoundError("Driver profile not found.")
        return profile.id

    async def upload_driver_document(
        self,
        user: User,
        *,
        category: str,
        upload: UploadFile,
        expires_at: date | None = None,
    ) -> KycDocumentRead:
        driver_profile_id = await self._require_driver_profile_id(user)
        return await self._upload_document(
            owner_type=KycOwnerType.DRIVER,
            driver_profile_id=driver_profile_id,
            vehicle_id=None,
            category=category,
            upload=upload,
            expires_at=expires_at,
        )

    async def upload_vehicle_document(
        self,
        user: User,
        *,
        vehicle_id: uuid.UUID,
        category: str,
        upload: UploadFile,
        expires_at: date | None = None,
    ) -> KycDocumentRead:
        driver_profile_id = await self._require_driver_profile_id(user)
        vehicle = await self.repo.get_owned_vehicle(vehicle_id, driver_profile_id)
        if vehicle is None:
            raise DocumentNotFoundError("Vehicle not found.")
        return await self._upload_document(
            owner_type=KycOwnerType.VEHICLE,
            driver_profile_id=driver_profile_id,
            vehicle_id=vehicle.id,
            category=category,
            upload=upload,
            expires_at=expires_at,
        )

    async def _upload_document(
        self,
        *,
        owner_type: KycOwnerType,
        driver_profile_id: uuid.UUID,
        vehicle_id: uuid.UUID | None,
        category: str,
        upload: UploadFile,
        expires_at: date | None,
    ) -> KycDocumentRead:
        try:
            spec = resolve_enabled_category(category, expected_owner_type=owner_type)
        except ValueError as exc:
            raise DocumentBadRequestError(str(exc)) from exc

        if expires_at is not None and not spec.supports_expiry:
            raise DocumentBadRequestError(
                f"Document category '{spec.key}' does not accept expires_at."
            )

        try:
            validated = await read_and_validate_upload(
                upload,
                allowed_mime_types=spec.allowed_mime_types,
                max_size_bytes=settings.KYC_MAX_FILE_SIZE_BYTES,
            )
        except DocumentTooLargeError as exc:
            raise DocumentPayloadTooLargeError(str(exc)) from exc
        except DocumentValidationError as exc:
            raise DocumentBadRequestError(str(exc)) from exc

        await self.scanner.scan(validated.content, validated.content_type)

        owner_id = vehicle_id if vehicle_id is not None else driver_profile_id
        storage_key = build_storage_key(
            owner_type=owner_type.value,
            owner_id=owner_id,
            category=spec.key,
            extension=validated.extension,
        )

        self.storage.put_object(storage_key, validated.content, validated.content_type)
        try:
            async with self._transaction():
                existing = await self.repo.get_current_document_for_update(
                    owner_type=owner_type,
                    driver_profile_id=driver_profile_id,
                    vehicle_id=vehicle_id,
                    category=spec.key,
                )
                if existing is not None:
                    raise DocumentConflictError(
                        f"An active '{spec.key}' document already exists; use the replace endpoint."
                    )
                doc = await self.repo.create_document(
                    owner_type=owner_type,
                    driver_profile_id=driver_profile_id,
                    vehicle_id=vehicle_id,
                    document_category=spec.key,
                    version=1,
                    replaces_document_id=None,
                    storage_provider=self.storage.provider_name,
                    storage_key=storage_key,
                    original_filename=validated.sanitized_filename,
                    content_type=validated.content_type,
                    file_size_bytes=validated.file_size_bytes,
                    sha256_checksum=validated.sha256_checksum,
                    expires_at=expires_at,
                )
                await self.session.refresh(doc)
        except IntegrityError as exc:
            self.storage.delete_object(storage_key)
            raise DocumentConflictError(
                f"An active '{spec.key}' document already exists; use the replace endpoint."
            ) from exc
        except Exception:
            self.storage.delete_object(storage_key)
            raise

        logger.info(
            "Uploaded KYC document id=%s owner=%s category=%s",
            doc.id,
            owner_type.value,
            spec.key,
        )
        return KycDocumentRead.model_validate(doc)

    async def replace_driver_document(
        self,
        user: User,
        *,
        document_id: uuid.UUID,
        upload: UploadFile,
        expires_at: date | None = None,
    ) -> KycDocumentRead:
        driver_profile_id = await self._require_driver_profile_id(user)
        return await self._replace_document(
            owner_type=KycOwnerType.DRIVER,
            driver_profile_id=driver_profile_id,
            vehicle_id=None,
            document_id=document_id,
            upload=upload,
            expires_at=expires_at,
        )

    async def replace_vehicle_document(
        self,
        user: User,
        *,
        vehicle_id: uuid.UUID,
        document_id: uuid.UUID,
        upload: UploadFile,
        expires_at: date | None = None,
    ) -> KycDocumentRead:
        driver_profile_id = await self._require_driver_profile_id(user)
        vehicle = await self.repo.get_owned_vehicle(vehicle_id, driver_profile_id)
        if vehicle is None:
            raise DocumentNotFoundError("Vehicle not found.")
        return await self._replace_document(
            owner_type=KycOwnerType.VEHICLE,
            driver_profile_id=driver_profile_id,
            vehicle_id=vehicle.id,
            document_id=document_id,
            upload=upload,
            expires_at=expires_at,
        )

    async def _replace_document(
        self,
        *,
        owner_type: KycOwnerType,
        driver_profile_id: uuid.UUID,
        vehicle_id: uuid.UUID | None,
        document_id: uuid.UUID,
        upload: UploadFile,
        expires_at: date | None,
    ) -> KycDocumentRead:
        existing_meta = await self.repo.get_document_by_id(document_id)
        if (
            existing_meta is None
            or existing_meta.driver_profile_id != driver_profile_id
            or existing_meta.owner_type != owner_type
            or existing_meta.vehicle_id != vehicle_id
        ):
            raise DocumentNotFoundError("Document not found.")

        try:
            spec = resolve_enabled_category(
                existing_meta.document_category,
                expected_owner_type=owner_type,
            )
        except ValueError as exc:
            raise DocumentBadRequestError(str(exc)) from exc

        try:
            validated = await read_and_validate_upload(
                upload,
                allowed_mime_types=spec.allowed_mime_types,
                max_size_bytes=settings.KYC_MAX_FILE_SIZE_BYTES,
            )
        except DocumentTooLargeError as exc:
            raise DocumentPayloadTooLargeError(str(exc)) from exc
        except DocumentValidationError as exc:
            raise DocumentBadRequestError(str(exc)) from exc

        await self.scanner.scan(validated.content, validated.content_type)

        owner_id = vehicle_id if vehicle_id is not None else driver_profile_id
        storage_key = build_storage_key(
            owner_type=owner_type.value,
            owner_id=owner_id,
            category=spec.key,
            extension=validated.extension,
        )

        self.storage.put_object(storage_key, validated.content, validated.content_type)
        try:
            async with self._transaction():
                locked = await self.repo.get_document_by_id_for_update(document_id)
                if (
                    locked is None
                    or locked.driver_profile_id != driver_profile_id
                    or locked.owner_type != owner_type
                    or locked.vehicle_id != vehicle_id
                ):
                    raise DocumentNotFoundError("Document not found.")
                if not locked.is_current:
                    raise DocumentConflictError(
                        "Only the current document version can be replaced."
                    )

                self.repo.mark_superseded(locked)
                await self.session.flush()

                new_doc = await self.repo.create_document(
                    owner_type=owner_type,
                    driver_profile_id=driver_profile_id,
                    vehicle_id=vehicle_id,
                    document_category=spec.key,
                    version=locked.version + 1,
                    replaces_document_id=locked.id,
                    storage_provider=self.storage.provider_name,
                    storage_key=storage_key,
                    original_filename=validated.sanitized_filename,
                    content_type=validated.content_type,
                    file_size_bytes=validated.file_size_bytes,
                    sha256_checksum=validated.sha256_checksum,
                    expires_at=expires_at,
                )
                await self.session.refresh(new_doc)
        except IntegrityError as exc:
            self.storage.delete_object(storage_key)
            raise DocumentConflictError(
                "Concurrent document replacement conflict; please retry."
            ) from exc
        except Exception:
            self.storage.delete_object(storage_key)
            raise

        logger.info(
            "Replaced KYC document old_id=%s new_id=%s version=%s",
            document_id,
            new_doc.id,
            new_doc.version,
        )
        return KycDocumentRead.model_validate(new_doc)

    async def list_driver_documents(
        self, user: User, *, include_history: bool = False
    ) -> KycDocumentListResponse:
        driver_profile_id = await self._require_driver_profile_id(user)
        docs = await self.repo.list_driver_documents(
            driver_profile_id=driver_profile_id,
            owner_type=KycOwnerType.DRIVER,
            include_history=include_history,
        )
        return KycDocumentListResponse(
            items=[KycDocumentRead.model_validate(d) for d in docs],
            total=len(docs),
        )

    async def list_vehicle_documents(
        self,
        user: User,
        *,
        vehicle_id: uuid.UUID,
        include_history: bool = False,
    ) -> KycDocumentListResponse:
        driver_profile_id = await self._require_driver_profile_id(user)
        vehicle = await self.repo.get_owned_vehicle(vehicle_id, driver_profile_id)
        if vehicle is None:
            raise DocumentNotFoundError("Vehicle not found.")
        docs = await self.repo.list_driver_documents(
            driver_profile_id=driver_profile_id,
            vehicle_id=vehicle.id,
            owner_type=KycOwnerType.VEHICLE,
            include_history=include_history,
        )
        return KycDocumentListResponse(
            items=[KycDocumentRead.model_validate(d) for d in docs],
            total=len(docs),
        )

    async def open_driver_document_stream(
        self, user: User, *, document_id: uuid.UUID
    ) -> tuple[KycDocument, Iterator[bytes]]:
        driver_profile_id = await self._require_driver_profile_id(user)
        doc = await self.repo.get_document_by_id(document_id)
        if doc is None or doc.driver_profile_id != driver_profile_id:
            raise DocumentNotFoundError("Document not found.")
        try:
            stream = self.storage.open_stream(doc.storage_key)
        except DocumentStorageError as exc:
            raise DocumentNotFoundError("Stored document file not found.") from exc
        return doc, stream
