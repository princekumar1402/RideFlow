"""
RideFlow — Dispatch Offer Expiry & Reassignment Worker (M14C.3.2)

Discovers expired MATCHED dispatch offers without holding row locks, then
processes each offer in its own transaction under canonical lock order
(`RideRequest` -> `RideDispatch` -> `DriverProfile` -> `Trip`).
"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import signal
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.database.registry import register_all_models
from app.database.session import async_session_factory, close_db_connection
from app.modules.dispatch.repository import DispatchRepository
from app.modules.dispatch.service import DispatchService

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class DispatchExpiryReport:
    """Bounded execution summary returned by `DispatchExpiryWorker.run_once`."""

    expired_found: int = 0
    reassigned: int = 0
    no_drivers_found: int = 0
    ride_expired: int = 0
    ride_inactive: int = 0
    skipped: int = 0
    errors: int = 0


class DispatchExpiryWorker:
    """Sweeps expired MATCHED dispatch offers and triggers safe reassignment."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
    ) -> None:
        self.session_factory = session_factory

    async def run_once(
        self,
        *,
        batch_size: int | None = None,
        now: datetime | None = None,
    ) -> DispatchExpiryReport:
        """
        Discover expired offers without locks, then process each in canonical
        lock order (`RideRequest` -> `RideDispatch` -> `DriverProfile` -> `Trip`).
        """
        eff_batch = batch_size or settings.DISPATCH_EXPIRY_WORKER_BATCH_SIZE
        eff_now = now or datetime.now(timezone.utc)
        report = DispatchExpiryReport()

        async with self.session_factory() as discovery_session:
            candidates: list[tuple[uuid.UUID, uuid.UUID]] = await DispatchRepository(
                discovery_session
            ).list_expired_matched_dispatch_ids(now=eff_now, limit=eff_batch)

        report.expired_found = len(candidates)
        for dispatch_id, ride_request_id in candidates:
            try:
                async with self.session_factory() as item_session:
                    outcome = await DispatchService(item_session).expire_single_offer(
                        dispatch_id=dispatch_id,
                        ride_request_id=ride_request_id,
                        now=eff_now,
                    )
                if outcome == "reassigned":
                    report.reassigned += 1
                elif outcome == "no_drivers_found":
                    report.no_drivers_found += 1
                elif outcome == "ride_expired":
                    report.ride_expired += 1
                elif outcome == "ride_inactive":
                    report.ride_inactive += 1
                else:
                    report.skipped += 1
            except Exception:
                report.errors += 1
                logger.exception(
                    "Failed expiring dispatch_id=%s ride_request_id=%s",
                    dispatch_id,
                    ride_request_id,
                )

        return report


async def run_worker_loop(
    *,
    poll_interval: float = settings.DISPATCH_EXPIRY_WORKER_POLL_INTERVAL_SECONDS,
    batch_size: int = settings.DISPATCH_EXPIRY_WORKER_BATCH_SIZE,
    stop_event: asyncio.Event | None = None,
) -> None:
    """Run the dispatch expiry worker until `stop_event` is set."""
    register_all_models()
    eff_stop = stop_event or asyncio.Event()
    worker = DispatchExpiryWorker()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, eff_stop.set)
        except NotImplementedError:
            # Windows event loops do not support add_signal_handler for SIGTERM
            signal.signal(sig, lambda *_args: eff_stop.set())

    logger.info(
        "DispatchExpiryWorker started poll_interval=%.2fs batch_size=%d",
        poll_interval,
        batch_size,
    )
    try:
        while not eff_stop.is_set():
            try:
                report = await worker.run_once(batch_size=batch_size)
                if report.expired_found > 0:
                    logger.info(
                        "DispatchExpiryWorker sweep found=%d reassigned=%d "
                        "no_drivers=%d ride_expired=%d skipped=%d errors=%d",
                        report.expired_found,
                        report.reassigned,
                        report.no_drivers_found,
                        report.ride_expired,
                        report.skipped,
                        report.errors,
                    )
            except Exception:
                logger.exception("DispatchExpiryWorker cycle failed")

            try:
                await asyncio.wait_for(eff_stop.wait(), timeout=poll_interval)
            except asyncio.TimeoutError:
                pass
    finally:
        await close_db_connection()
        logger.info("DispatchExpiryWorker stopped cleanly")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="RideFlow Dispatch Offer Expiry & Reassignment Worker"
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=settings.DISPATCH_EXPIRY_WORKER_POLL_INTERVAL_SECONDS,
        help="Polling interval in seconds (default: 2.0).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=settings.DISPATCH_EXPIRY_WORKER_BATCH_SIZE,
        help="Maximum expired offers processed per sweep (default: 25).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single sweep and exit.",
    )
    args = parser.parse_args()

    if args.once:
        register_all_models()

        async def _once() -> None:
            try:
                report = await DispatchExpiryWorker().run_once(batch_size=args.batch_size)
                logger.info("DispatchExpiryWorker --once report=%s", report)
            finally:
                await close_db_connection()

        asyncio.run(_once())
    else:
        asyncio.run(
            run_worker_loop(
                poll_interval=args.poll_interval,
                batch_size=args.batch_size,
            )
        )


if __name__ == "__main__":
    main()
