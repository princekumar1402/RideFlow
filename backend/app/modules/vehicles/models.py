"""
RideFlow — Vehicles Domain Models (Milestone 5, Phase 3)

Defines:
- VehicleType: sedan | hatchback | suv | van
- VehicleVerificationStatus: pending | verified | rejected | suspended
- Vehicle: Separate vehicle entity linked 1:N to `driver_profiles.id` with
  database-level primary uniqueness, soft-deactivation support, and compliance checks.
"""

from datetime import datetime
import enum
import re
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.drivers.models import DriverProfile


class VehicleType(str, enum.Enum):
    """Supported MVP passenger vehicle categories."""

    SEDAN = "sedan"
    HATCHBACK = "hatchback"
    SUV = "suv"
    VAN = "van"


class VehicleVerificationStatus(str, enum.Enum):
    """Server-controlled trust-and-safety vehicle verification lifecycle."""

    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    SUSPENDED = "suspended"


def normalize_registration_number(value: str) -> str:
    """Remove internal/surrounding whitespace and uppercase plate numbers consistently."""
    return re.sub(r"\s+", "", value.strip().upper())


def normalize_vin(value: str) -> str:
    """Remove internal/surrounding whitespace and uppercase VIN consistently."""
    return re.sub(r"\s+", "", value.strip().upper())


class Vehicle(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Driver-owned vehicle entity (`N:1` with `driver_profiles`).

    Soft deactivation (`is_active = False`, `is_primary = False`) preserves
    historical audit/ride integrity while releasing active plate/VIN uniqueness slots.
    """

    __tablename__ = "vehicles"

    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Owning DriverProfile ID (cascades on driver profile deletion)",
    )

    # --- Vehicle specifications ---
    make: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="Vehicle manufacturer / make (e.g. Toyota)",
    )
    model: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="Vehicle model name (e.g. Camry)",
    )
    year: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        comment="Vehicle model year (1995-2100 at DB level; current_year+1 in schema)",
    )
    color: Mapped[str] = mapped_column(
        String(30),
        nullable=False,
        comment="Exterior color for rider identification",
    )
    vehicle_type: Mapped[VehicleType] = mapped_column(
        Enum(
            VehicleType,
            name="vehicle_type",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        nullable=False,
        index=True,
        comment="Supported ride-hailing vehicle category",
    )
    registration_number: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        comment="Normalized uppercase license plate / registration number",
    )
    vin: Mapped[str | None] = mapped_column(
        String(17),
        nullable=True,
        comment="Optional 17-character ISO 3779 Vehicle Identification Number",
    )
    seating_capacity: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
        comment="Passenger seating capacity (1-8)",
    )

    # --- Operational & verification state (server-controlled) ---
    is_primary: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
        comment="Indicates driver's active primary dispatch vehicle (at most 1 per driver)",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
        index=True,
        comment="Soft-active flag; deactivated vehicles retain historical rows",
    )
    verification_status: Mapped[VehicleVerificationStatus] = mapped_column(
        Enum(
            VehicleVerificationStatus,
            name="vehicle_verification_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=VehicleVerificationStatus.PENDING,
        server_default=text("'pending'"),
        nullable=False,
        index=True,
        comment="Admin trust-and-safety vehicle verification status",
    )
    rejection_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Admin-provided rejection explanation when verification_status is rejected",
    )
    suspension_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Admin-provided suspension explanation when verification_status is suspended",
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp of the latest Admin review action",
    )
    reviewed_by_admin_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        comment="Admin user ID responsible for the latest review action",
    )

    # Relationships
    driver_profile: Mapped["DriverProfile"] = relationship(
        "DriverProfile",
        back_populates="vehicles",
    )

    __table_args__ = (
        CheckConstraint(
            "NOT is_primary OR is_active",
            name="primary_requires_active",
        ),
        CheckConstraint(
            "year >= 1995 AND year <= 2100",
            name="year_range",
        ),
        CheckConstraint(
            "seating_capacity >= 1 AND seating_capacity <= 8",
            name="seating_capacity_range",
        ),
        CheckConstraint(
            "char_length(btrim(make)) >= 2",
            name="make_min_length",
        ),
        CheckConstraint(
            "char_length(btrim(model)) >= 2",
            name="model_min_length",
        ),
        CheckConstraint(
            "char_length(btrim(color)) >= 2",
            name="color_min_length",
        ),
        CheckConstraint(
            "char_length(btrim(registration_number)) >= 3",
            name="registration_min_length",
        ),
        CheckConstraint(
            "vin IS NULL OR vin ~ '^[A-HJ-NPR-Z0-9]{17}$'",
            name="vin_iso3779_format",
        ),
        Index(
            "uq_vehicles_one_primary_per_driver",
            driver_profile_id,
            unique=True,
            postgresql_where=text("is_primary = true"),
        ),
        Index(
            "uq_vehicles_active_registration_number",
            text("upper(btrim(registration_number))"),
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index(
            "uq_vehicles_active_vin",
            text("upper(btrim(vin))"),
            unique=True,
            postgresql_where=text("vin IS NOT NULL AND is_active = true"),
        ),
        UniqueConstraint(
            "id",
            "driver_profile_id",
            name="uq_vehicles_id_driver_profile",
        ),
    )

    @validates("make", "model", "color")
    def _strip_text(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("registration_number")
    def _normalize_reg(self, _key: str, value: str) -> str:
        return normalize_registration_number(value)

    @validates("vin")
    def _normalize_vin(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = normalize_vin(value)
        return cleaned if cleaned else None

    def __repr__(self) -> str:
        # Never expose registration_number or VIN in logs/repr
        return (
            f"<Vehicle id={self.id} driver_profile_id={self.driver_profile_id} "
            f"type={self.vehicle_type.value} is_primary={self.is_primary} "
            f"is_active={self.is_active} verification={self.verification_status.value}>"
        )
