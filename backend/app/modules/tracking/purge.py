"""
RideFlow — Trip Location History Retention Purge CLI (Milestone 9, Phase 4)

Usage (from `backend/`):
    python -m app.modules.tracking.purge
"""

import asyncio
import logging

from app.core.logging import configure_logging
from app.database.session import async_session_factory, close_db_connection
from app.modules.tracking.service import TripLocationHistoryService

logger = logging.getLogger(__name__)


async def run_purge() -> int:
    """Execute bounded-batch retention purge of expired `trip_location_history` rows."""
    async with async_session_factory() as session:
        deleted = await TripLocationHistoryService(session).purge_expired_history()
        logger.info("Purged %s expired trip_location_history rows.", deleted)
        return deleted


def main() -> None:
    configure_logging()
    try:
        asyncio.run(run_purge())
    finally:
        asyncio.run(close_db_connection())


if __name__ == "__main__":
    main()
