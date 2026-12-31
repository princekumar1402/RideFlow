"""
RideFlow — Passenger Saved Places ORM Model (Milestone 20, API-009)
"""

import enum
import uuid

from sqlalchemy import (
    CheckConstraint,
    Enum,
    Float,
    ForeignKey,
    Index,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SavedPlaceType(str, enum.Enum):
    """Supported passenger saved place categories."""

    HOME = "home"
    WORK = "work"
    CUSTOM = "custom"


class SavedPlace(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Passenger-owned saved pickup/drop-off location."""

    __tablename__ = "saved_places"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="Owning passenger User ID; cascades on user deletion",
    )
    place_type: Mapped[SavedPlaceType] = mapped_column(
        Enum(
            SavedPlaceType,
            name="saved_place_type",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        nullable=False,
        default=SavedPlaceType.CUSTOM,
        comment="Saved place category: home, work, or custom",
    )
    label: Mapped[str] = mapped_column(
        String(60),
        nullable=False,
        comment="Display label (1-60 chars), unique case-insensitively per user",
    )
    address: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Formatted street/area address (3-255 chars)",
    )
    landmark: Mapped[str | None] = mapped_column(
        String(120),
        nullable=True,
        default=None,
        comment="Optional nearby landmark (up to 120 chars)",
    )
    latitude: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        comment="WGS84 latitude in [-90, 90]",
    )
    longitude: Mapped[float] = mapped_column(
        Float,
        nullable=False,
        comment="WGS84 longitude in [-180, 180]",
    )

    __table_args__ = (
        CheckConstraint(
            "length(btrim(label)) BETWEEN 1 AND 60",
            name="ck_saved_places_label_len",
        ),
        CheckConstraint(
            "length(btrim(address)) BETWEEN 3 AND 255",
            name="ck_saved_places_address_len",
        ),
        CheckConstraint(
            "latitude >= -90.0 AND latitude <= 90.0",
            name="ck_saved_places_latitude_range",
        ),
        CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0",
            name="ck_saved_places_longitude_range",
        ),
        Index("ix_saved_places_user_id_updated_at", "user_id", "updated_at"),
        Index(
            "uq_saved_places_user_label_lower",
            "user_id",
            text("lower(label)"),
            unique=True,
        ),
        Index(
            "uq_saved_places_user_home_work",
            "user_id",
            "place_type",
            unique=True,
            postgresql_where=text("place_type IN ('home', 'work')"),
        ),
    )
