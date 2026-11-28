"""
RideFlow — Declarative Base and Shared Model Conventions

Establishes:
1. Standard constraint and index naming conventions (prevents Alembic diff quirks).
2. Shared Declarative Base for all SQLAlchemy 2.x models.
3. Reusable mixins:
   - UUIDPrimaryKeyMixin: UUID primary key with server/client defaults.
   - TimestampMixin: timezone-aware UTC created_at / updated_at timestamps.
"""

from datetime import datetime, timezone
import uuid

from sqlalchemy import DateTime, MetaData, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# ---------------------------------------------------------------------------
# Explicit naming convention for constraints and indexes.
# Ensures deterministic constraint names across PostgreSQL and Alembic.
# ---------------------------------------------------------------------------
POSTGRES_NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """
    Root declarative base class for all RideFlow database models.
    """
    metadata = MetaData(naming_convention=POSTGRES_NAMING_CONVENTION)


class UUIDPrimaryKeyMixin:
    """
    Mixin that adds a UUID primary key to a model.
    Uses uuid4 in Python and PostgreSQL gen_random_uuid() for server defaults.
    """
    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
        nullable=False,
        sort_order=-100,  # Keeps primary key column first in generated tables
    )


def utc_now() -> datetime:
    """Helper returning timezone-aware current UTC datetime."""
    return datetime.now(timezone.utc)


class TimestampMixin:
    """
    Mixin that adds timezone-aware created_at and updated_at timestamps.
    Always stored in UTC with timezone information.
    """
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        onupdate=utc_now,
        nullable=False,
    )
