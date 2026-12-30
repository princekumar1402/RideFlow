"""
RideFlow — Drivers Domain Models (Milestone 5, Phase 2)

Defines:
- DriverOnboardingStatus: incomplete -> submitted -> completed
- DriverApprovalStatus: pending -> approved | rejected | suspended
- DriverAvailabilityStatus: offline | online | on_trip
- DriverProfile: Separate 1:1 driver profile entity linked to `users.id`.
  Supports progressive draft creation before application submission.
"""

from datetime import date, datetime
import enum
import re
from typing import TYPE_CHECKING, Any
import uuid

from geoalchemy2 import Geography, WKBElement, WKTElement
from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now
from app.modules.rides.models import make_wgs84_point

if TYPE_CHECKING:
    from app.modules.users.models import User
    from app.modules.vehicles.models import Vehicle


class DriverOnboardingStatus(str, enum.Enum):
    """Tracks progress through the driver onboarding workflow."""

    INCOMPLETE = "incomplete"
    SUBMITTED = "submitted"
    COMPLETED = "completed"


class DriverApprovalStatus(str, enum.Enum):
    """Tracks trust-and-safety review state controlled by Admins."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    SUSPENDED = "suspended"


class DriverAvailabilityStatus(str, enum.Enum):
    """Tracks real-time operational dispatch availability."""

    OFFLINE = "offline"
    ONLINE = "online"
    ON_TRIP = "on_trip"


def normalize_license_number(value: str) -> str:
    """Strip whitespace and uppercase license numbers consistently."""
    return re.sub(r"\s+", "", value.strip().upper())


class DriverProfile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Driver profile, onboarding, approval, and availability record (1:1 with `users`).

    Draft fields are nullable in PostgreSQL so drivers can progressively save
    incomplete drafts before calling `/submit`.
    """

    __tablename__ = "driver_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        comment="Owning User ID (1:1; cascades on user deletion)",
    )

    # --- Identity & contact (nullable for progressive draft creation) ---
    full_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="Driver display/full name",
    )
    phone_number: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="Unique E.164 driver contact phone number",
    )

    # --- Driver license information (nullable until completed) ---
    license_number: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
        comment="Normalized uppercase driver license number",
    )
    license_state: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="Optional issuing state or province",
    )
    license_country: Mapped[str | None] = mapped_column(
        String(2),
        nullable=True,
        comment="ISO 3166-1 alpha-2 uppercase issuing country code",
    )
    license_expiry_date: Mapped[date | None] = mapped_column(
        Date,
        nullable=True,
        comment="Driver license expiration date",
    )

    # --- Service area ---
    city: Mapped[str | None] = mapped_column(
        String(80),
        nullable=True,
        index=True,
        comment="Primary operating city",
    )
    service_area: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="Optional preferred operating zone within the city",
    )

    # --- Server-controlled lifecycle statuses ---
    onboarding_status: Mapped[DriverOnboardingStatus] = mapped_column(
        Enum(
            DriverOnboardingStatus,
            name="driver_onboarding_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=DriverOnboardingStatus.INCOMPLETE,
        server_default=text("'incomplete'"),
        nullable=False,
        index=True,
        comment="Onboarding workflow state",
    )
    approval_status: Mapped[DriverApprovalStatus] = mapped_column(
        Enum(
            DriverApprovalStatus,
            name="driver_approval_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=DriverApprovalStatus.PENDING,
        server_default=text("'pending'"),
        nullable=False,
        index=True,
        comment="Admin trust-and-safety approval state",
    )
    availability_status: Mapped[DriverAvailabilityStatus] = mapped_column(
        Enum(
            DriverAvailabilityStatus,
            name="driver_availability_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=DriverAvailabilityStatus.OFFLINE,
        server_default=text("'offline'"),
        nullable=False,
        index=True,
        comment="Operational dispatch availability state",
    )

    submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp of the latest application submission",
    )
    rejection_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Admin-provided reason when approval_status is rejected",
    )
    suspension_reason: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
        comment="Admin-provided reason when approval_status is suspended",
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
    user: Mapped["User"] = relationship(
        "User",
        back_populates="driver_profile",
        foreign_keys=[user_id],
    )
    vehicles: Mapped[list["Vehicle"]] = relationship(
        "Vehicle",
        back_populates="driver_profile",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    location: Mapped["DriverLocation | None"] = relationship(
        "DriverLocation",
        back_populates="driver_profile",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        CheckConstraint(
            "full_name IS NULL OR char_length(btrim(full_name)) >= 2",
            name="full_name_min_length",
        ),
        CheckConstraint(
            "license_number IS NULL OR char_length(btrim(license_number)) >= 4",
            name="license_number_min_length",
        ),
        CheckConstraint(
            "license_country IS NULL OR license_country ~ '^[A-Z]{2}$'",
            name="license_country_iso2",
        ),
        CheckConstraint(
            "city IS NULL OR char_length(btrim(city)) >= 2",
            name="city_min_length",
        ),
        # DB-level invariant: an ONLINE driver must be APPROVED and COMPLETED
        CheckConstraint(
            "availability_status <> 'online' OR "
            "(approval_status = 'approved' AND onboarding_status = 'completed')",
            name="online_requires_approved_and_completed",
        ),
        Index(
            "uq_driver_profiles_phone_number",
            phone_number,
            unique=True,
            postgresql_where=text("phone_number IS NOT NULL"),
        ),
        Index(
            "uq_driver_profiles_license_identity",
            text("upper(btrim(license_country))"),
            text("COALESCE(upper(btrim(license_state)), '')"),
            text("upper(btrim(license_number))"),
            unique=True,
            postgresql_where=text(
                "license_country IS NOT NULL AND license_number IS NOT NULL"
            ),
        ),
    )

    @validates("full_name", "city", "service_area")
    def _strip_optional_text(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    @validates("phone_number")
    def _strip_phone(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    @validates("license_number")
    def _normalize_license_number(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = normalize_license_number(value)
        return cleaned if cleaned else None

    @validates("license_country")
    def _normalize_country(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None

    @validates("license_state")
    def _normalize_state(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned if cleaned else None

    def __repr__(self) -> str:
        # Never expose phone_number or license_number in logs or repr
        return (
            f"<DriverProfile id={self.id} user_id={self.user_id} "
            f"onboarding={self.onboarding_status.value} "
            f"approval={self.approval_status.value} "
            f"availability={self.availability_status.value}>"
        )


class DriverLocation(Base):
    """
    Current operational WGS84 location for a DriverProfile (1:1 with `driver_profiles`).

    Scalar `latitude` / `longitude` columns remain the source of truth;
    `location` (`GEOGRAPHY(POINT, 4326)`) is derived strictly in `(longitude, latitude)`
    order and indexed with GIST for PostGIS `ST_DWithin` / `ST_Distance` dispatch queries.
    """

    __tablename__ = "driver_locations"

    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
        comment="Owning DriverProfile ID (1:1; cascades on profile deletion)",
    )
    latitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 driver latitude (-90 to 90)",
    )
    longitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 driver longitude (-180 to 180)",
    )
    location: Mapped[WKBElement | WKTElement] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False),
        nullable=False,
        comment="PostGIS WGS84 geography point (longitude, latitude) with GIST index",
    )
    accuracy_meters: Mapped[float | None] = mapped_column(
        Float(precision=53),
        nullable=True,
        comment="Reported horizontal GPS accuracy in meters (optional)",
    )
    speed_mps: Mapped[float | None] = mapped_column(
        Float(precision=53),
        nullable=True,
        comment="Reported device speed in meters/second (optional)",
    )
    heading_deg: Mapped[float | None] = mapped_column(
        Float(precision=53),
        nullable=True,
        comment="Reported bearing/heading in degrees [0, 360) (optional)",
    )
    recorded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="Device-reported UTC timestamp when coordinate was captured (optional)",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        onupdate=utc_now,
        nullable=False,
        comment="UTC timestamp of the latest driver location update",
    )

    # Relationships
    driver_profile: Mapped["DriverProfile"] = relationship(
        "DriverProfile",
        back_populates="location",
    )

    def __init__(self, **kwargs: Any) -> None:
        if (
            "location" not in kwargs
            and "longitude" in kwargs
            and "latitude" in kwargs
        ):
            try:
                kwargs["location"] = make_wgs84_point(
                    kwargs["longitude"], kwargs["latitude"]
                )
            except ValueError:
                pass
        super().__init__(**kwargs)

    __table_args__ = (
        CheckConstraint(
            "latitude >= -90.0 AND latitude <= 90.0",
            name="latitude_range",
        ),
        CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0",
            name="longitude_range",
        ),
        CheckConstraint(
            "accuracy_meters IS NULL OR accuracy_meters > 0.0",
            name="accuracy_positive",
        ),
        CheckConstraint(
            "speed_mps IS NULL OR speed_mps >= 0.0",
            name="speed_non_negative",
        ),
        CheckConstraint(
            "heading_deg IS NULL OR (heading_deg >= 0.0 AND heading_deg < 360.0)",
            name="heading_range",
        ),
        Index(
            "ix_driver_locations_location",
            location,
            postgresql_using="gist",
        ),
        Index(
            "ix_driver_locations_updated_at",
            updated_at,
        ),
    )

    def __repr__(self) -> str:
        # Never expose exact coordinates in logs or repr
        return (
            f"<DriverLocation driver_profile_id={self.driver_profile_id} "
            f"updated_at={self.updated_at}>"
        )


class DriverAvailabilitySession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Persistent driver online/on-trip availability session (`N:1` with `driver_profiles`).

    Both `ONLINE` and `ON_TRIP` count toward active availability (`D-M18B-4`).
    Enforces at most ONE open session (`ended_at IS NULL`) per driver via a partial
    unique PostgreSQL index.
    """

    __tablename__ = "driver_availability_sessions"

    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="CASCADE"),
        nullable=False,
        comment="Owning DriverProfile ID",
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="UTC timestamp when driver entered active availability",
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when driver returned offline (NULL while active)",
    )
    start_status: Mapped[DriverAvailabilityStatus] = mapped_column(
        Enum(
            DriverAvailabilityStatus,
            name="driver_availability_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
        comment="Availability status at session open ('online' or 'on_trip')",
    )
    end_status: Mapped[DriverAvailabilityStatus | None] = mapped_column(
        Enum(
            DriverAvailabilityStatus,
            name="driver_availability_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
            create_type=False,
        ),
        nullable=True,
        comment="Availability status at session close ('offline')",
    )
    end_reason: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        comment="Reason the session closed (e.g. driver_offline, user_deactivated)",
    )

    driver_profile: Mapped["DriverProfile"] = relationship(
        "DriverProfile",
        foreign_keys=[driver_profile_id],
    )

    __table_args__ = (
        CheckConstraint(
            "start_status IN ('online', 'on_trip')",
            name="availability_session_start_active",
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="availability_session_end_after_start",
        ),
        Index(
            "uq_driver_open_availability_session",
            driver_profile_id,
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index(
            "ix_driver_availability_sessions_driver_started",
            driver_profile_id,
            text("started_at DESC"),
        ),
        Index(
            "ix_driver_availability_sessions_driver_ended",
            driver_profile_id,
            ended_at,
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<DriverAvailabilitySession id={self.id} driver_profile_id={self.driver_profile_id} "
            f"started_at={self.started_at} ended_at={self.ended_at}>"
        )
