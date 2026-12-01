"""
RideFlow — Rides Domain Models (Milestone 6, Phase 1)

Defines:
- RideType: PostgreSQL enum ('standard', 'premium', 'xl')
- RideRequestStatus: PostgreSQL enum ('requested', 'cancelled', 'expired')
- make_wgs84_point: Constructs SRID 4326 WKTElement in (longitude, latitude) order
- RideRequest: Core ride-booking entity with validated coordinates,
  PostGIS GEOGRAPHY(POINT, 4326) spatial columns, GIST pickup index,
  category capacity limits, and one-active-request partial unique index.
"""

from datetime import datetime
import enum
import math
from typing import TYPE_CHECKING, Any
import uuid

from geoalchemy2 import Geography, WKBElement, WKTElement
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now
from app.modules.users.models import User


class RideType(str, enum.Enum):
    """Supported MVP ride categories mapping to vehicle capacities."""

    STANDARD = "standard"
    PREMIUM = "premium"
    XL = "xl"


class RideRequestStatus(str, enum.Enum):
    """Ride booking request lifecycle states."""

    REQUESTED = "requested"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


def make_wgs84_point(longitude: float, latitude: float) -> WKTElement:
    """
    Construct a WGS84 (SRID 4326) PostGIS point element.
    Enforces strict PostGIS coordinate order: longitude (X) first, latitude (Y) second.
    """
    if (
        isinstance(longitude, bool)
        or isinstance(latitude, bool)
        or not isinstance(longitude, (int, float))
        or not isinstance(latitude, (int, float))
        or not math.isfinite(float(longitude))
        or not math.isfinite(float(latitude))
    ):
        raise ValueError("Longitude and latitude must be finite numbers.")
    return WKTElement(f"POINT({float(longitude)} {float(latitude)})", srid=4326)


class RideRequest(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Passenger ride booking request (`N:1` linked to `users.id`).

    Scalar `latitude` / `longitude` columns remain the source of truth;
    `pickup_location` and `dropoff_location` (`GEOGRAPHY(POINT, 4326)`) are derived
    strictly in `(longitude, latitude)` order for PostGIS distance/dispatch queries.
    """

    __tablename__ = "ride_requests"

    passenger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        comment="Owning passenger User ID",
    )

    # --- Pickup location (scalar truth + PostGIS geography point) ---
    pickup_address: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Human-readable pickup street or place description",
    )
    pickup_latitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 pickup latitude (-90 to 90)",
    )
    pickup_longitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 pickup longitude (-180 to 180)",
    )
    pickup_location: Mapped[WKBElement | WKTElement] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False),
        nullable=False,
        comment="PostGIS WGS84 geography point (longitude, latitude) with GIST index",
    )

    # --- Drop-off location (scalar truth + PostGIS geography point) ---
    dropoff_address: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Human-readable drop-off destination description",
    )
    dropoff_latitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 drop-off latitude (-90 to 90)",
    )
    dropoff_longitude: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="WGS84 drop-off longitude (-180 to 180)",
    )
    dropoff_location: Mapped[WKBElement | WKTElement] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False),
        nullable=False,
        comment="PostGIS WGS84 geography point (longitude, latitude)",
    )

    # --- Ride specification ---
    ride_type: Mapped[RideType] = mapped_column(
        Enum(
            RideType,
            name="ride_type",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=RideType.STANDARD,
        server_default=text("'standard'"),
        nullable=False,
        comment="Requested ride category (standard, premium, xl)",
    )
    passenger_count: Mapped[int] = mapped_column(
        SmallInteger,
        default=1,
        server_default=text("1"),
        nullable=False,
        comment="Requested number of passengers (1-4 standard/premium, 1-6 xl)",
    )

    # --- Lifecycle state & timestamps ---
    status: Mapped[RideRequestStatus] = mapped_column(
        Enum(
            RideRequestStatus,
            name="ride_request_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=RideRequestStatus.REQUESTED,
        server_default=text("'requested'"),
        nullable=False,
        comment="Ride request lifecycle status (requested, cancelled, expired)",
    )
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        comment="UTC timestamp when the ride request was submitted",
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="UTC expiration deadline after which unaccepted requests expire",
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when passenger cancelled the request",
    )
    cancellation_reason: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Optional passenger-supplied cancellation reason",
    )
    expired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when the request transitioned to expired",
    )

    # Relationships
    passenger: Mapped[User] = relationship("User")

    def __init__(self, **kwargs: Any) -> None:
        if (
            "pickup_location" not in kwargs
            and "pickup_longitude" in kwargs
            and "pickup_latitude" in kwargs
        ):
            try:
                kwargs["pickup_location"] = make_wgs84_point(
                    kwargs["pickup_longitude"], kwargs["pickup_latitude"]
                )
            except ValueError:
                pass
        if (
            "dropoff_location" not in kwargs
            and "dropoff_longitude" in kwargs
            and "dropoff_latitude" in kwargs
        ):
            try:
                kwargs["dropoff_location"] = make_wgs84_point(
                    kwargs["dropoff_longitude"], kwargs["dropoff_latitude"]
                )
            except ValueError:
                pass
        super().__init__(**kwargs)

    __table_args__ = (
        # Coordinate bounds
        CheckConstraint(
            "pickup_latitude >= -90.0 AND pickup_latitude <= 90.0",
            name="pickup_latitude_range",
        ),
        CheckConstraint(
            "pickup_longitude >= -180.0 AND pickup_longitude <= 180.0",
            name="pickup_longitude_range",
        ),
        CheckConstraint(
            "dropoff_latitude >= -90.0 AND dropoff_latitude <= 90.0",
            name="dropoff_latitude_range",
        ),
        CheckConstraint(
            "dropoff_longitude >= -180.0 AND dropoff_longitude <= 180.0",
            name="dropoff_longitude_range",
        ),
        # Non-empty trimmed addresses
        CheckConstraint(
            "char_length(btrim(pickup_address)) >= 3",
            name="pickup_address_min_length",
        ),
        CheckConstraint(
            "char_length(btrim(dropoff_address)) >= 3",
            name="dropoff_address_min_length",
        ),
        # Passenger count & category-specific capacity
        CheckConstraint(
            "passenger_count >= 1 AND passenger_count <= 6",
            name="passenger_count_bounds",
        ),
        CheckConstraint(
            "(ride_type IN ('standard', 'premium') AND passenger_count <= 4) "
            "OR (ride_type = 'xl' AND passenger_count <= 6)",
            name="category_passenger_capacity",
        ),
        # Temporal, coordinate-distinctness, and status-timestamp invariants
        CheckConstraint(
            "expires_at > requested_at",
            name="expires_after_requested",
        ),
        CheckConstraint(
            "pickup_latitude <> dropoff_latitude OR pickup_longitude <> dropoff_longitude",
            name="distinct_pickup_dropoff",
        ),
        CheckConstraint(
            "(status = 'cancelled' AND cancelled_at IS NOT NULL AND expired_at IS NULL) "
            "OR (status <> 'cancelled' AND cancelled_at IS NULL)",
            name="cancellation_timestamp_consistency",
        ),
        CheckConstraint(
            "(status = 'expired' AND expired_at IS NOT NULL AND cancelled_at IS NULL) "
            "OR (status <> 'expired' AND expired_at IS NULL)",
            name="expiration_timestamp_consistency",
        ),
        # Indexes
        Index(
            "ix_ride_requests_passenger_created_at",
            passenger_id,
            text("created_at DESC"),
        ),
        Index(
            "ix_ride_requests_status_expires_at",
            status,
            expires_at,
        ),
        Index(
            "ix_ride_requests_pickup_location",
            pickup_location,
            postgresql_using="gist",
        ),
        # At most one active 'requested' ride per passenger
        Index(
            "uq_ride_requests_one_active_per_passenger",
            passenger_id,
            unique=True,
            postgresql_where=text("status = 'requested'"),
        ),
    )

    @validates("pickup_address", "dropoff_address")
    def _strip_address(self, _key: str, value: str) -> str:
        return value.strip()

    @validates("cancellation_reason")
    def _strip_optional_reason(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None

    def __repr__(self) -> str:
        # Omit exact addresses and coordinates from logs/repr
        return (
            f"<RideRequest id={self.id} passenger_id={self.passenger_id} "
            f"ride_type={self.ride_type.value} passengers={self.passenger_count} "
            f"status={self.status.value}>"
        )
