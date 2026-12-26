"""
RideFlow — KYC Document SQLAlchemy Models (Milestone 16)

Stores metadata, storage references, checksums, and per-document review state
for Driver and Vehicle KYC documents. Binary payloads are never stored in DB.
"""

from datetime import date, datetime
import enum
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.dialects.postgresql import UUID

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class KycOwnerType(str, enum.Enum):
    """Domain entity kind owning a KYC document."""

    DRIVER = "driver"
    VEHICLE = "vehicle"


class KycDocumentStatus(str, enum.Enum):
    """Independent per-document review lifecycle state."""

    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class KycDocument(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Metadata and storage pointer for an uploaded Driver or Vehicle KYC document."""

    __tablename__ = "kyc_documents"

    owner_type: Mapped[KycOwnerType] = mapped_column(
        Enum(
            KycOwnerType,
            name="kyc_owner_type",
            values_callable=lambda enum_cls: [m.value for m in enum_cls],
            native_enum=True,
        ),
        nullable=False,
        index=True,
    )
    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    vehicle_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        index=True,
    )
    document_category: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default=text("1"),
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default=text("true"),
        index=True,
    )
    replaces_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("kyc_documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    storage_provider: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="local",
        server_default=text("'local'"),
    )
    storage_key: Mapped[str] = mapped_column(
        String(512),
        nullable=False,
        unique=True,
    )
    original_filename: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    content_type: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
    )
    file_size_bytes: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
    )
    sha256_checksum: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    status: Mapped[KycDocumentStatus] = mapped_column(
        Enum(
            KycDocumentStatus,
            name="kyc_document_status",
            values_callable=lambda enum_cls: [m.value for m in enum_cls],
            native_enum=True,
        ),
        nullable=False,
        default=KycDocumentStatus.PENDING_REVIEW,
        server_default=text("'pending_review'"),
        index=True,
    )
    expires_at: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
    )
    rejection_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    reviewed_by_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["vehicle_id", "driver_profile_id"],
            ["vehicles.id", "vehicles.driver_profile_id"],
            ondelete="CASCADE",
            name="fk_kyc_documents_vehicle_owner",
        ),
        CheckConstraint(
            "(owner_type = 'driver' AND vehicle_id IS NULL) "
            "OR (owner_type = 'vehicle' AND vehicle_id IS NOT NULL)",
            name="ck_kyc_documents_owner_vehicle_match",
        ),
        CheckConstraint("version >= 1", name="ck_kyc_documents_version_pos"),
        CheckConstraint("file_size_bytes > 0", name="ck_kyc_documents_size_pos"),
        CheckConstraint(
            "char_length(sha256_checksum) = 64",
            name="ck_kyc_documents_sha256_len",
        ),
        Index(
            "uq_kyc_docs_current_driver_cat",
            driver_profile_id,
            document_category,
            unique=True,
            postgresql_where=text("owner_type = 'driver' AND is_current = true"),
        ),
        Index(
            "uq_kyc_docs_current_vehicle_cat",
            vehicle_id,
            document_category,
            unique=True,
            postgresql_where=text("owner_type = 'vehicle' AND is_current = true"),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<KycDocument id={self.id} owner={self.owner_type.value} "
            f"category={self.document_category} v={self.version} status={self.status.value}>"
        )
