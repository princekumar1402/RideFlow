"""
RideFlow — Trip Location History Model (Milestone 9, Phase 4)

Stores sampled WGS84 GPS coordinates recorded during `TripStatus.IN_PROGRESS`
for route reconstruction, dispute resolution, and retention-bounded auditing.
"""

from datetime import datetime
import uuid

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, UUIDPrimaryKeyMixin, utc_now


class TripLocationHistory(Base, UUIDPrimaryKeyMixin):
    """
    Sampled GPS waypoint associated with an active `IN_PROGRESS` Trip.
    Ordered chronologically via composite index `(trip_id, recorded_at)`.
    """

    __tablename__ = "trip_location_history"

    trip_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trips.id", ondelete="CASCADE"),
        nullable=False,
        comment="Owning Trip ID",
    )
    driver_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="SET NULL"),
        nullable=True,
        comment="Assigned DriverProfile ID at sample time",
    )
    latitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 latitude (-90 to 90)",
    )
    longitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 longitude (-180 to 180)",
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
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="UTC timestamp when coordinate was recorded",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        comment="Server-side UTC insertion timestamp used for retention purge",
    )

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
            "ix_trip_location_history_trip_recorded_at",
            trip_id,
            recorded_at,
        ),
        Index(
            "ix_trip_location_history_created_at",
            created_at,
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<TripLocationHistory id={self.id} trip_id={self.trip_id} "
            f"recorded_at={self.recorded_at.isoformat()}>"
        )
