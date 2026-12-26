"""
RideFlow — Admin Domain Models (Milestone 5, Phase 4)

Defines:
- AdminAuditTargetType: driver_profile | vehicle
- AdminAuditAction: Administrative review actions across drivers and vehicles
- AdminAuditLog: Append-only audit log recording all Admin state transitions
"""

from datetime import datetime
import enum
from typing import Any
import uuid

from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, UUIDPrimaryKeyMixin, utc_now


class AdminAuditTargetType(str, enum.Enum):
    """Domain entity kind targeted by an administrative action."""

    DRIVER_PROFILE = "driver_profile"
    VEHICLE = "vehicle"
    PASSENGER_USER = "passenger_user"
    KYC_DOCUMENT = "kyc_document"


class AdminAuditAction(str, enum.Enum):
    """Supported administrative review and enforcement actions."""

    DRIVER_APPROVED = "driver_approved"
    DRIVER_REJECTED = "driver_rejected"
    DRIVER_SUSPENDED = "driver_suspended"
    DRIVER_REINSTATED = "driver_reinstated"
    VEHICLE_VERIFIED = "vehicle_verified"
    VEHICLE_REJECTED = "vehicle_rejected"
    VEHICLE_SUSPENDED = "vehicle_suspended"
    VEHICLE_REINSTATED = "vehicle_reinstated"
    PASSENGER_SUSPENDED = "passenger_suspended"
    PASSENGER_ACTIVATED = "passenger_activated"
    KYC_DOCUMENT_APPROVED = "kyc_document_approved"
    KYC_DOCUMENT_REJECTED = "kyc_document_rejected"


class AdminAuditLog(Base, UUIDPrimaryKeyMixin):
    """
    Append-only administrative audit log entry.

    Created atomically in the same database transaction as the Admin action.
    Contains `created_at` only (no `updated_at`) to preserve immutability.
    """

    __tablename__ = "admin_audit_logs"

    admin_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Acting Admin user ID (SET NULL on account deletion)",
    )
    target_type: Mapped[AdminAuditTargetType] = mapped_column(
        Enum(
            AdminAuditTargetType,
            name="admin_audit_target_type",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        nullable=False,
        index=True,
        comment="Target domain entity type",
    )
    target_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Owning User ID of the targeted driver or vehicle",
    )
    target_driver_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Targeted or owning DriverProfile ID",
    )
    target_vehicle_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("vehicles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="Targeted Vehicle ID (null for driver profile actions)",
    )
    action: Mapped[AdminAuditAction] = mapped_column(
        Enum(
            AdminAuditAction,
            name="admin_audit_action",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        nullable=False,
        index=True,
        comment="Administrative review action performed",
    )
    previous_status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="Entity lifecycle status prior to the Admin action",
    )
    new_status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="Entity lifecycle status after the Admin action",
    )
    reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Mandatory rejection/suspension/reinstatement reason or review note",
    )
    audit_metadata: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB,
        nullable=True,
        comment="Optional structured context (e.g. availability_forced_offline)",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        index=True,
        comment="UTC timestamp when audit entry was recorded",
    )

    __table_args__ = (
        Index(
            "ix_admin_audit_logs_target_driver_created_at",
            target_driver_profile_id,
            created_at.desc(),
        ),
        Index(
            "ix_admin_audit_logs_target_vehicle_created_at",
            target_vehicle_id,
            created_at.desc(),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<AdminAuditLog id={self.id} action={self.action.value} "
            f"target={self.target_type.value} {self.previous_status}->{self.new_status}>"
        )
