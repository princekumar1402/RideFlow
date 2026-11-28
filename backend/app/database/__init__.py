"""
app/database package

Exports declarative Base, models, engine, and session dependency.
"""

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.database.models import SystemAudit
from app.database.session import (
    async_engine,
    async_session_factory,
    close_db_connection,
    get_db_session,
)

__all__ = [
    "Base",
    "TimestampMixin",
    "UUIDPrimaryKeyMixin",
    "SystemAudit",
    "async_engine",
    "async_session_factory",
    "get_db_session",
    "close_db_connection",
]
