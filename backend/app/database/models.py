"""
RideFlow — Foundational Database Model (Milestone 3)

Minimal, system-level integration model used solely to verify:
1. UUID primary key generation
2. Timezone-aware timestamp mixins
3. Table creation via Alembic migrations
4. Async CRUD persistence against PostgreSQL

NOTE: Business domain models (users, drivers, rides, etc.) will be
implemented in their respective future milestones.
"""

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SystemAudit(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    System audit record verifying database integration and schema health.
    """
    __tablename__ = "system_audits"

    event_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        index=True,
        comment="Name or category of the system event",
    )
    status: Mapped[str] = mapped_column(
        String(50),
        nullable=False,
        comment="Event outcome status (e.g. initialised, healthy, verified)",
    )
    details: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Optional human-readable event details",
    )

    def __repr__(self) -> str:
        return f"<SystemAudit id={self.id} event={self.event_name} status={self.status}>"
