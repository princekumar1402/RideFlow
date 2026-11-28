"""
RideFlow — Asynchronous Database Session Management (SQLAlchemy 2.x)

Provides:
- Async engine configured with connection pooling
- Async sessionmaker for creating AsyncSession instances
- Dependency injection provider `get_db_session` for FastAPI endpoints
- Clean engine disposal hook for FastAPI shutdown lifecycle
"""

import logging
from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import settings

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Async Engine setup
# ---------------------------------------------------------------------------
# Use NullPool in testing environment to prevent asyncpg connections from
# being reused across different test event loops. In development/production,
# use QueuePool with pool_pre_ping=True to guard against stale connections.
engine_kwargs: dict = {
    "echo": settings.DB_ECHO,
    "pool_pre_ping": True,
}
if settings.APP_ENV in ("test", "testing") or settings.DB_POOL_SIZE == 0:
    engine_kwargs["poolclass"] = NullPool
else:
    engine_kwargs.update({
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": settings.DB_MAX_OVERFLOW,
        "pool_timeout": settings.DB_POOL_TIMEOUT,
    })

async_engine: AsyncEngine = create_async_engine(
    settings.DATABASE_URL,
    **engine_kwargs,
)

# ---------------------------------------------------------------------------
# Async Session Factory
# ---------------------------------------------------------------------------
# expire_on_commit=False is crucial in async workflows to avoid lazy-loading
# triggers on attribute access after commit outside an active session block.
async_session_factory = async_sessionmaker(
    bind=async_engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


# ---------------------------------------------------------------------------
# FastAPI Session Dependency
# ---------------------------------------------------------------------------
async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """
    FastAPI dependency yielding an asynchronous SQLAlchemy database session.

    Lifecycle:
    1. Check out connection and instantiate AsyncSession.
    2. Yield session to caller (e.g. route handler).
    3. If an uncaught exception occurs, automatically roll back.
    4. Always close the session in the finally block.
    """
    async with async_session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def close_db_connection() -> None:
    """
    Gracefully dispose of all connection pools in the async engine.
    Called during application shutdown.
    """
    logger.info("Disposing database connection engine...")
    await async_engine.dispose()
    logger.info("Database connection engine disposed.")
