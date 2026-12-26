"""RideFlow — KYC Document Repository (Milestone 16)."""

from datetime import date
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.documents.models import (
    KycDocument,
    KycDocumentStatus,
    KycOwnerType,
)
from app.modules.drivers.models import DriverProfile
from app.modules.vehicles.models import Vehicle


class KycDocumentRepository:
    """Data-access layer for Driver and Vehicle KYC document metadata."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_driver_profile_by_user_id(
        self, user_id: uuid.UUID
    ) -> DriverProfile | None:
        stmt = select(DriverProfile).where(DriverProfile.user_id == user_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_owned_vehicle(
        self, vehicle_id: uuid.UUID, driver_profile_id: uuid.UUID
    ) -> Vehicle | None:
        stmt = select(Vehicle).where(
            Vehicle.id == vehicle_id,
            Vehicle.driver_profile_id == driver_profile_id,
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_current_document_for_update(
        self,
        *,
        owner_type: KycOwnerType,
        driver_profile_id: uuid.UUID,
        vehicle_id: uuid.UUID | None,
        category: str,
    ) -> KycDocument | None:
        stmt = select(KycDocument).where(
            KycDocument.owner_type == owner_type,
            KycDocument.driver_profile_id == driver_profile_id,
            KycDocument.document_category == category,
            KycDocument.is_current.is_(True),
        )
        if vehicle_id is None:
            stmt = stmt.where(KycDocument.vehicle_id.is_(None))
        else:
            stmt = stmt.where(KycDocument.vehicle_id == vehicle_id)
        stmt = stmt.with_for_update()
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_document_by_id_for_update(
        self, document_id: uuid.UUID
    ) -> KycDocument | None:
        stmt = (
            select(KycDocument)
            .where(KycDocument.id == document_id)
            .with_for_update()
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def get_document_by_id(
        self, document_id: uuid.UUID
    ) -> KycDocument | None:
        stmt = select(KycDocument).where(KycDocument.id == document_id)
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def list_driver_documents(
        self,
        *,
        driver_profile_id: uuid.UUID,
        vehicle_id: uuid.UUID | None = None,
        owner_type: KycOwnerType,
        include_history: bool = False,
    ) -> list[KycDocument]:
        stmt = select(KycDocument).where(
            KycDocument.driver_profile_id == driver_profile_id,
            KycDocument.owner_type == owner_type,
        )
        if vehicle_id is not None:
            stmt = stmt.where(KycDocument.vehicle_id == vehicle_id)
        if not include_history:
            stmt = stmt.where(KycDocument.is_current.is_(True))
        stmt = stmt.order_by(
            KycDocument.document_category.asc(),
            KycDocument.version.desc(),
            KycDocument.created_at.desc(),
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def create_document(
        self,
        *,
        owner_type: KycOwnerType,
        driver_profile_id: uuid.UUID,
        vehicle_id: uuid.UUID | None,
        document_category: str,
        version: int,
        replaces_document_id: uuid.UUID | None,
        storage_provider: str,
        storage_key: str,
        original_filename: str,
        content_type: str,
        file_size_bytes: int,
        sha256_checksum: str,
        expires_at: date | None,
    ) -> KycDocument:
        doc = KycDocument(
            owner_type=owner_type,
            driver_profile_id=driver_profile_id,
            vehicle_id=vehicle_id,
            document_category=document_category,
            version=version,
            is_current=True,
            replaces_document_id=replaces_document_id,
            storage_provider=storage_provider,
            storage_key=storage_key,
            original_filename=original_filename,
            content_type=content_type,
            file_size_bytes=file_size_bytes,
            sha256_checksum=sha256_checksum,
            status=KycDocumentStatus.PENDING_REVIEW,
            expires_at=expires_at,
        )
        self.session.add(doc)
        await self.session.flush()
        return doc

    @staticmethod
    def mark_superseded(doc: KycDocument) -> None:
        doc.is_current = False
        doc.status = KycDocumentStatus.SUPERSEDED
