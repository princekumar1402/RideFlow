"""RideFlow — KYC Document Pydantic Schemas (Milestone 16)."""

from datetime import date, datetime
import uuid

from pydantic import BaseModel, ConfigDict

from app.modules.documents.models import KycDocumentStatus, KycOwnerType


class KycDocumentRead(BaseModel):
    """Metadata representation of a KYC document (never exposes raw storage paths)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_type: KycOwnerType
    driver_profile_id: uuid.UUID
    vehicle_id: uuid.UUID | None
    document_category: str
    version: int
    is_current: bool
    replaces_document_id: uuid.UUID | None
    original_filename: str
    content_type: str
    file_size_bytes: int
    sha256_checksum: str
    status: KycDocumentStatus
    expires_at: date | None
    rejection_reason: str | None
    reviewed_by_admin_id: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class KycDocumentListResponse(BaseModel):
    """List of KYC documents returned for a driver or vehicle."""

    items: list[KycDocumentRead]
    total: int
