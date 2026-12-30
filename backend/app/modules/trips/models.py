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
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utc_now
from app.modules.users.models import UserRole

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
    chat_next_seq: Mapped[int] = mapped_column(
        BigInteger,
        default=1,
        server_default=text("1"),
        nullable=False,
        comment="Monotonic per-trip chat sequence allocator (locked via Trip FOR UPDATE)",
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
        CheckConstraint(
            "chat_next_seq >= 1",
            name="trip_chat_next_seq_pos",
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


class TripMessage(Base, UUIDPrimaryKeyMixin):
    """
    Persistent plain-text in-trip chat message (`N:1` linked to `trips.id`).

    Sequence numbers (`seq`) are allocated per-trip under a `Trip` `FOR UPDATE`
    row lock so commit order and deterministic history ordering always match.
    Retention (`expires_at`) is anchored to `Trip.completed_at` / `Trip.cancelled_at`.
    """

    __tablename__ = "trip_messages"

    trip_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("trips.id", ondelete="CASCADE"),
        nullable=False,
        comment="Owning Trip ID",
    )
    sender_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Author User ID (passenger or assigned driver user)",
    )
    sender_role: Mapped[UserRole] = mapped_column(
        Enum(
            UserRole,
            name="user_role",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
            create_type=False,
        ),
        nullable=False,
        comment="Participant role at send time ('passenger' or 'driver')",
    )
    body: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        comment="Plain-text chat body (1-500 chars, non-whitespace)",
    )
    client_message_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        nullable=True,
        comment="Optional client-generated idempotency UUID",
    )
    seq: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        comment="Monotonic per-trip 1-based message sequence number",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
        comment="UTC timestamp when the message was persisted",
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC retention expiry timestamp computed from trip completion/cancellation",
    )

    trip: Mapped["Trip"] = relationship("Trip", foreign_keys=[trip_id])
    sender: Mapped["User"] = relationship("User", foreign_keys=[sender_user_id])

    __table_args__ = (
        CheckConstraint(
            "sender_role IN ('passenger', 'driver')",
            name="trip_message_sender_role_valid",
        ),
        CheckConstraint(
            "char_length(btrim(body)) >= 1 AND char_length(body) <= 500",
            name="trip_message_body_len",
        ),
        CheckConstraint("seq >= 1", name="trip_message_seq_pos"),
        UniqueConstraint("trip_id", "seq", name="uq_trip_messages_trip_seq"),
        Index(
            "uq_trip_messages_idempotency",
            trip_id,
            sender_user_id,
            client_message_id,
            unique=True,
            postgresql_where=text("client_message_id IS NOT NULL"),
        ),
        Index("ix_trip_messages_trip_seq", trip_id, seq),
        Index(
            "ix_trip_messages_expires_at",
            expires_at,
            postgresql_where=text("expires_at IS NOT NULL"),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<TripMessage id={self.id} trip_id={self.trip_id} "
            f"seq={self.seq} sender_role={self.sender_role.value}>"
        )
