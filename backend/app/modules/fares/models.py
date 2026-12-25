"""
RideFlow — Fare Domain Models (Milestone 10, Phase 1)

Defines:
- FareQuote (`fare_quotes`): Persisted pre-booking informational fare estimate
- TripFare (`trip_fares`): Immutable final fare snapshot for a completed Trip

Financial Safety:
- All monetary amounts are stored as integer minor units (`BIGINT`, INR paise).
- Foreign keys to `users` and `trips` use `ON DELETE RESTRICT` so financial
  history cannot disappear through accidental cascading deletion.
"""

from datetime import datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, UUIDPrimaryKeyMixin, utc_now
from app.modules.rides.models import RideType


class FareQuote(Base, UUIDPrimaryKeyMixin):
    """
    Persisted pre-booking fare estimate (`fare_quotes`).
    Informational only; expires after `expires_at` and is never treated as final fare.
    """

    __tablename__ = "fare_quotes"

    passenger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        comment="Requesting passenger (or admin) User ID",
    )
    ride_request_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ride_requests.id", ondelete="SET NULL"),
        nullable=True,
        comment="Optional linked RideRequest ID",
    )
    ride_type: Mapped[RideType] = mapped_column(
        Enum(
            RideType,
            name="ride_type",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
        comment="Snapshotted RideType for this quote",
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        comment="3-letter ISO currency code (e.g. INR)",
    )
    distance_source: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="Estimation distance method (e.g. straight_line_haversine)",
    )
    estimated_distance_meters: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
        comment="Estimated straight-line distance in meters",
    )
    estimated_duration_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        comment="Estimated trip duration in seconds",
    )
    base_fare_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    distance_fare_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    time_fare_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    platform_fee_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total_amount_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    surge_multiplier: Mapped[Decimal] = mapped_column(
        Numeric(4, 2),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="UTC timestamp when this estimate expires",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("estimated_distance_meters >= 0.0", name="est_distance_non_neg"),
        CheckConstraint("estimated_duration_seconds >= 0", name="est_duration_non_neg"),
        CheckConstraint("base_fare_paise >= 0", name="base_fare_non_neg"),
        CheckConstraint("distance_fare_paise >= 0", name="distance_fare_non_neg"),
        CheckConstraint("time_fare_paise >= 0", name="time_fare_non_neg"),
        CheckConstraint("platform_fee_paise >= 0", name="platform_fee_non_neg"),
        CheckConstraint("total_amount_paise >= 0", name="total_amount_non_neg"),
        CheckConstraint("surge_multiplier >= 1.00", name="surge_min"),
        Index("ix_fare_quotes_passenger_created_at", passenger_id, created_at),
        Index("ix_fare_quotes_ride_request_id", ride_request_id),
        Index(
            "uq_fare_quotes_ride_request_id",
            ride_request_id,
            unique=True,
            postgresql_where=text("ride_request_id IS NOT NULL"),
        ),
    )


class TripFare(Base, UUIDPrimaryKeyMixin):
    """
    Immutable final fare snapshot (`trip_fares`) finalized atomically on Trip completion.
    Enforces at most one final fare per Trip (`uq_trip_fares_trip_id`).
    """

    __tablename__ = "trip_fares"

    trip_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trips.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        comment="Owning Trip ID (1:1; RESTRICT prevents accidental financial deletion)",
    )
    fare_quote_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("fare_quotes.id", ondelete="SET NULL"),
        nullable=True,
        comment="Optional originating FareQuote ID",
    )
    ride_type: Mapped[RideType] = mapped_column(
        Enum(
            RideType,
            name="ride_type",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
        comment="Snapshotted RideType for this Trip",
    )
    currency: Mapped[str] = mapped_column(
        String(3),
        nullable=False,
        comment="3-letter ISO currency code (e.g. INR)",
    )
    distance_source: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        comment="'trip_location_history' or 'pickup_dropoff_fallback'",
    )
    waypoint_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        comment="Number of trip_location_history waypoints used",
    )
    actual_distance_meters: Mapped[float] = mapped_column(
        Float(precision=53),
        nullable=False,
    )
    actual_duration_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    base_fare_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    distance_fare_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    time_fare_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    platform_fee_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cancellation_fee_paise: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
    )
    total_amount_paise: Mapped[int] = mapped_column(BigInteger, nullable=False)
    surge_multiplier: Mapped[Decimal] = mapped_column(
        Numeric(4, 2),
        nullable=False,
    )
    pricing_snapshot: Mapped[dict] = mapped_column(
        JSONB,
        nullable=False,
        comment="Immutable JSONB snapshot of pricing rates and calculation inputs",
    )
    finalized_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        comment="UTC timestamp when the final fare was finalized",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint("char_length(currency) = 3", name="currency_len"),
        CheckConstraint("actual_distance_meters >= 0.0", name="act_distance_non_neg"),
        CheckConstraint("actual_duration_seconds >= 0", name="act_duration_non_neg"),
        CheckConstraint("waypoint_count >= 0", name="waypoint_count_non_neg"),
        CheckConstraint("base_fare_paise >= 0", name="base_fare_non_neg"),
        CheckConstraint("distance_fare_paise >= 0", name="distance_fare_non_neg"),
        CheckConstraint("time_fare_paise >= 0", name="time_fare_non_neg"),
        CheckConstraint("platform_fee_paise >= 0", name="platform_fee_non_neg"),
        CheckConstraint("cancellation_fee_paise >= 0", name="cancellation_fee_non_neg"),
        CheckConstraint("total_amount_paise >= 0", name="total_amount_non_neg"),
        CheckConstraint("surge_multiplier >= 1.00", name="surge_min"),
    )
