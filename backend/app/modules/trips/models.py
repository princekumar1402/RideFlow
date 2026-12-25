"""
RideFlow — Trips Domain Models (Milestone 8, Phase 1)

Defines:
- TripStatus: PostgreSQL enum ('created', 'accepted', 'in_progress', 'completed', 'cancelled')
- VALID_TRIP_TRANSITIONS: Explicit state machine transition table
- Trip: Core trip lifecycle entity linked 1:1 to RideRequest and RideDispatch
"""

from datetime import datetime
import enum
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.dispatch.models import RideDispatch
    from app.modules.drivers.models import DriverProfile
    from app.modules.rides.models import RideRequest
    from app.modules.users.models import User


class TripStatus(str, enum.Enum):
    """Explicit lifecycle states for a RideFlow Trip."""

    CREATED = "created"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


VALID_TRIP_TRANSITIONS: dict[TripStatus, frozenset[TripStatus]] = {
    TripStatus.CREATED: frozenset({TripStatus.ACCEPTED, TripStatus.CANCELLED}),
    TripStatus.ACCEPTED: frozenset({TripStatus.IN_PROGRESS, TripStatus.CANCELLED}),
    TripStatus.IN_PROGRESS: frozenset({TripStatus.COMPLETED, TripStatus.CANCELLED}),
    TripStatus.COMPLETED: frozenset(),
    TripStatus.CANCELLED: frozenset(),
}


def can_transition_trip(current: TripStatus, target: TripStatus) -> bool:
    """Return True if transitioning a Trip from `current` to `target` is valid."""
    return target in VALID_TRIP_TRANSITIONS.get(current, frozenset())


class Trip(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Operational Trip entity initialized from a matched RideDispatch.

    Distinguishes provisional driver matching (RideDispatch) from the actual
    trip lifecycle (created -> accepted -> in_progress -> completed/cancelled).

    Database-Level Integrity Protections:
    - `uq_trips_ride_request_id`: At most ONE Trip per RideRequest.
    - `uq_trips_dispatch_id`: At most ONE Trip per RideDispatch.
    - `uq_trips_active_driver`: At most ONE active (non-terminal) Trip per driver.
    """

    __tablename__ = "trips"

    ride_request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ride_requests.id", ondelete="CASCADE"),
        nullable=False,
        comment="Originating RideRequest ID (1:1; cascades on ride deletion)",
    )
    dispatch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ride_dispatches.id", ondelete="CASCADE"),
        nullable=False,
        comment="Originating MATCHED RideDispatch ID (1:1; cascades on dispatch deletion)",
    )
    passenger_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Owning passenger User ID",
    )
    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Assigned DriverProfile ID",
    )
    status: Mapped[TripStatus] = mapped_column(
        Enum(
            TripStatus,
            name="trip_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=TripStatus.CREATED,
        server_default=text("'created'"),
        nullable=False,
        index=True,
        comment="Explicit Trip lifecycle state",
    )

    # Lifecycle timestamps (populated as transitions occur in M8 phases)
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when driver accepted the trip",
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when trip started (in_progress)",
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when trip completed",
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when trip was cancelled",
    )
    cancellation_reason: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Optional reason for trip cancellation",
    )

    # Relationships
    ride_request: Mapped["RideRequest"] = relationship(
        "RideRequest",
        foreign_keys=[ride_request_id],
    )
    dispatch: Mapped["RideDispatch"] = relationship(
        "RideDispatch",
        foreign_keys=[dispatch_id],
    )
    passenger: Mapped["User"] = relationship(
        "User",
        foreign_keys=[passenger_id],
    )
    driver_profile: Mapped["DriverProfile"] = relationship(
        "DriverProfile",
        foreign_keys=[driver_profile_id],
    )

    __table_args__ = (
        CheckConstraint(
            "status <> 'accepted' OR accepted_at IS NOT NULL",
            name="accepted_requires_timestamp",
        ),
        CheckConstraint(
            "status <> 'in_progress' OR started_at IS NOT NULL",
            name="in_progress_requires_timestamp",
        ),
        CheckConstraint(
            "status <> 'completed' OR completed_at IS NOT NULL",
            name="completed_requires_timestamp",
        ),
        CheckConstraint(
            "status <> 'cancelled' OR cancelled_at IS NOT NULL",
            name="cancelled_requires_timestamp",
        ),
        Index(
            "uq_trips_ride_request_id_active",
            ride_request_id,
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        Index(
            "uq_trips_dispatch_id_active",
            dispatch_id,
            unique=True,
            postgresql_where=text("status <> 'cancelled'"),
        ),
        Index(
            "uq_trips_active_driver",
            driver_profile_id,
            unique=True,
            postgresql_where=text("status IN ('created', 'accepted', 'in_progress')"),
        ),
        Index(
            "ix_trips_passenger_status",
            passenger_id,
            status,
        ),
        Index(
            "ix_trips_driver_created_at",
            driver_profile_id,
            text("created_at DESC"),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Trip id={self.id} ride_request_id={self.ride_request_id} "
            f"dispatch_id={self.dispatch_id} driver_profile_id={self.driver_profile_id} "
            f"status={self.status.value}>"
        )
