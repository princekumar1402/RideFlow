"""
RideFlow — Dispatch Domain Models (Milestone 7, Phase 3)

Defines:
- DispatchStatus: PostgreSQL enum ('searching', 'matched', 'no_drivers_found', 'cancelled', 'expired')
- RideDispatch: Provisional driver dispatch assignment entity with database-level
  partial unique constraints for driver exclusivity and single-active-dispatch per ride.
"""

from datetime import datetime
import enum
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.drivers.models import DriverProfile
    from app.modules.rides.models import RideRequest


class DispatchStatus(str, enum.Enum):
    """Lifecycle states for provisional driver dispatch assignments."""

    SEARCHING = "searching"
    MATCHED = "matched"
    COMPLETED = "completed"
    NO_DRIVERS_FOUND = "no_drivers_found"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class DispatchAttemptOutcome(str, enum.Enum):
    """Outcome of a single driver dispatch offer attempt."""

    OFFERED = "offered"
    DECLINED = "declined"
    EXPIRED = "expired"
    ACCEPTED = "accepted"
    CANCELLED = "cancelled"


class RideDispatch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Provisional driver assignment record for a RideRequest.

    Represents the operational matching outcome between a ride booking request and
    a nearby candidate driver.

    Database-Level Concurrency Protections:
    - `uq_ride_dispatches_active_driver`: Guarantees a driver can be provisionally
      matched to at most ONE active dispatch at any time.
    - `uq_ride_dispatches_active_ride_request`: Guarantees a RideRequest can have
      at most ONE active dispatch (searching or matched) at any time.
    """

    __tablename__ = "ride_dispatches"

    ride_request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ride_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Associated ride booking request ID (cascades on ride deletion)",
    )
    driver_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
        comment="Provisionally assigned DriverProfile ID (nullable if no driver found)",
    )
    status: Mapped[DispatchStatus] = mapped_column(
        Enum(
            DispatchStatus,
            name="dispatch_status",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=DispatchStatus.SEARCHING,
        server_default=text("'searching'"),
        nullable=False,
        index=True,
        comment="Provisional dispatch lifecycle state",
    )
    candidate_distance: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
        comment="Spheroidal distance in meters to pickup at provisional assignment time",
    )
    assigned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when provisional driver assignment was created",
    )
    offer_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when current matched driver offer expires",
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="UTC timestamp when dispatch was cancelled",
    )
    cancellation_reason: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Reason provided for dispatch cancellation",
    )
    notes: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Optional system notes or failure diagnostics",
    )

    # Relationships
    ride_request: Mapped["RideRequest"] = relationship(
        "RideRequest",
        foreign_keys=[ride_request_id],
    )
    driver_profile: Mapped["DriverProfile | None"] = relationship(
        "DriverProfile",
        foreign_keys=[driver_profile_id],
    )

    __table_args__ = (
        CheckConstraint(
            "status <> 'matched' OR driver_profile_id IS NOT NULL",
            name="matched_requires_driver",
        ),
        CheckConstraint(
            "status <> 'matched' OR assigned_at IS NOT NULL",
            name="matched_requires_assigned_at",
        ),
        CheckConstraint(
            "candidate_distance IS NULL OR candidate_distance >= 0.0",
            name="candidate_distance_positive",
        ),
        Index(
            "uq_ride_dispatches_active_driver",
            driver_profile_id,
            unique=True,
            postgresql_where=text("status = 'matched' AND driver_profile_id IS NOT NULL"),
        ),
        Index(
            "uq_ride_dispatches_active_ride_request",
            ride_request_id,
            unique=True,
            postgresql_where=text("status IN ('searching', 'matched')"),
        ),
        Index(
            "ix_ride_dispatches_matched_offer_expires_at",
            offer_expires_at,
            postgresql_where=text("status = 'matched' AND offer_expires_at IS NOT NULL"),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<RideDispatch id={self.id} ride_request_id={self.ride_request_id} "
            f"driver_profile_id={self.driver_profile_id} status={self.status.value}>"
        )


class RideDispatchAttempt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Audit and exclusion record for each driver offer attempt on a RideRequest."""

    __tablename__ = "ride_dispatch_attempts"

    ride_request_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ride_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    dispatch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ride_dispatches.id", ondelete="CASCADE"),
        nullable=False,
    )
    driver_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("driver_profiles.id", ondelete="CASCADE"),
        nullable=False,
    )
    attempt_number: Mapped[int] = mapped_column(
        SmallInteger,
        nullable=False,
    )
    outcome: Mapped[DispatchAttemptOutcome] = mapped_column(
        Enum(
            DispatchAttemptOutcome,
            name="dispatch_attempt_outcome",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=DispatchAttemptOutcome.OFFERED,
        server_default=text("'offered'"),
        nullable=False,
    )
    reason: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    offered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "ride_request_id",
            "driver_profile_id",
            name="uq_ride_dispatch_attempts_ride_driver",
        ),
        UniqueConstraint(
            "ride_request_id",
            "attempt_number",
            name="uq_ride_dispatch_attempts_ride_attempt_num",
        ),
        CheckConstraint(
            "attempt_number >= 1 AND attempt_number <= 5",
            name="attempt_number_range",
        ),
        Index(
            "ix_ride_dispatch_attempts_dispatch_outcome",
            dispatch_id,
            outcome,
        ),
    )
