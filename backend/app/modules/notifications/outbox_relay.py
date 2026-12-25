"""
RideFlow — Durable PostgreSQL-to-Redis WebSocket Outbox Relay
(Milestone 11, Checkpoint 11D)

Claims eligible rows from `notification_outbox_events` using PostgreSQL
`FOR UPDATE SKIP LOCKED` + lease fencing, publishes to Redis Pub/Sub strictly
outside database transactions, and finalizes state in a fenced transaction.
"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import logging
import random
import signal
from typing import Any, Awaitable, Callable
import uuid

from redis.exceptions import RedisError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.redis import close_redis, init_redis, publish_notification_event
from app.database.registry import register_all_models
from app.database.session import async_session_factory, close_db_connection
from app.modules.notifications.models import (
    NotificationOutboxEvent,
    NotificationOutboxStatus,
)

logger = logging.getLogger(__name__)

PublisherFn = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class ClaimedOutboxItem:
    """In-memory snapshot of a lease-claimed outbox event."""

    event_id: uuid.UUID
    lease_token: uuid.UUID
    channel_name: str
    payload: dict[str, Any]
    attempt_count: int
    max_attempts: int


@dataclass(slots=True)
class OutboxRelayReport:
    """Bounded execution summary returned by `NotificationOutboxRelay.run_once`."""

    eligible_found: int = 0
    claimed: int = 0
    published: int = 0
    failed_retry_scheduled: int = 0
    dead_lettered: int = 0
    stale_lease_aborted: int = 0
    dry_run: bool = False


def compute_outbox_backoff_seconds(attempt_count: int) -> float:
    """Exponential backoff with jitter (5s base, 300s max by default)."""
    base = settings.NOTIFICATION_WS_OUTBOX_RETRY_BASE_SECONDS
    max_delay = settings.NOTIFICATION_WS_OUTBOX_RETRY_MAX_SECONDS
    exp_delay = min(base * (2 ** max(0, attempt_count - 1)), max_delay)
    jitter = random.uniform(0.0, min(1.0, base * 0.25))
    return float(min(exp_delay + jitter, max_delay))


async def _get_db_now(session: AsyncSession) -> datetime:
    return (await session.execute(select(func.current_timestamp()))).scalar_one()


class NotificationOutboxRelay:
    """Lease-fenced PostgreSQL outbox relay for WebSocket notification delivery."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
        publisher: PublisherFn = publish_notification_event,
    ) -> None:
        self.session_factory = session_factory
        self.publisher = publisher

    async def run_once(
        self,
        *,
        batch_size: int | None = None,
        dry_run: bool = False,
        simulate_crash_after_publish: bool = False,
    ) -> OutboxRelayReport:
        """
        Execute one bounded claim -> publish -> fenced-complete relay cycle.

        - Phase 1 (Tx1): Claim eligible events (`FOR UPDATE SKIP LOCKED`) and
          commit `PROCESSING` + `lease_token` + `lease_expires_at` + `attempt_count += 1`.
        - Phase 2 (No DB locks): Publish each claimed event to Redis Pub/Sub.
        - Phase 3 (Tx2): Re-lock row `FOR UPDATE`, verify `lease_token` and
          `lease_expires_at > CURRENT_TIMESTAMP`, and commit `PUBLISHED` / `FAILED` / `DEAD_LETTER`.
        """
        effective_batch = max(
            1, min(batch_size or settings.NOTIFICATION_WORKER_BATCH_SIZE, 200)
        )
        report = OutboxRelayReport(dry_run=dry_run)

        if dry_run:
            async with self.session_factory() as session:
                eligible = (
                    await session.execute(
                        select(func.count(NotificationOutboxEvent.id)).where(
                            NotificationOutboxEvent.attempt_count
                            < NotificationOutboxEvent.max_attempts,
                            or_(
                                (
                                    NotificationOutboxEvent.status.in_(
                                        [
                                            NotificationOutboxStatus.PENDING,
                                            NotificationOutboxStatus.FAILED,
                                        ]
                                    )
                                    & (
                                        NotificationOutboxEvent.next_retry_at
                                        <= func.current_timestamp()
                                    )
                                ),
                                (
                                    (
                                        NotificationOutboxEvent.status
                                        == NotificationOutboxStatus.PROCESSING
                                    )
                                    & (
                                        NotificationOutboxEvent.lease_expires_at
                                        <= func.current_timestamp()
                                    )
                                ),
                            ),
                        )
                    )
                ).scalar_one()
                report.eligible_found = min(int(eligible), effective_batch)
            return report

        # Phase 1: Short Claim Transaction (and dead-letter exhausted expired leases)
        claimed_items: list[ClaimedOutboxItem] = []
        async with self.session_factory() as session:
            async with session.begin():
                pg_now = await _get_db_now(session)
                lease_expires_at = pg_now + timedelta(
                    seconds=settings.NOTIFICATION_WORKER_LEASE_TTL_SECONDS
                )

                exhausted_stmt = (
                    select(NotificationOutboxEvent)
                    .where(
                        NotificationOutboxEvent.status
                        == NotificationOutboxStatus.PROCESSING,
                        NotificationOutboxEvent.lease_expires_at <= pg_now,
                        NotificationOutboxEvent.attempt_count
                        >= NotificationOutboxEvent.max_attempts,
                    )
                    .order_by(NotificationOutboxEvent.created_at.asc())
                    .limit(effective_batch)
                    .with_for_update(skip_locked=True)
                )
                exhausted_rows = list((await session.execute(exhausted_stmt)).scalars().all())
                for ex_row in exhausted_rows:
                    ex_row.status = NotificationOutboxStatus.DEAD_LETTER
                    ex_row.lease_token = None
                    ex_row.lease_expires_at = None
                    ex_row.last_error = (
                        "Max outbox attempts reached after processing lease expiry."
                    )
                    report.dead_lettered += 1

                stmt = (
                    select(NotificationOutboxEvent)
                    .where(
                        NotificationOutboxEvent.attempt_count
                        < NotificationOutboxEvent.max_attempts,
                        or_(
                            (
                                NotificationOutboxEvent.status.in_(
                                    [
                                        NotificationOutboxStatus.PENDING,
                                        NotificationOutboxStatus.FAILED,
                                    ]
                                )
                                & (NotificationOutboxEvent.next_retry_at <= pg_now)
                            ),
                            (
                                (
                                    NotificationOutboxEvent.status
                                    == NotificationOutboxStatus.PROCESSING
                                )
                                & (NotificationOutboxEvent.lease_expires_at <= pg_now)
                            ),
                        ),
                    )
                    .order_by(
                        NotificationOutboxEvent.next_retry_at.asc(),
                        NotificationOutboxEvent.created_at.asc(),
                    )
                    .limit(effective_batch)
                    .with_for_update(skip_locked=True)
                )
                rows = list((await session.execute(stmt)).scalars().all())
                for row in rows:
                    lease_token = uuid.uuid4()
                    row.status = NotificationOutboxStatus.PROCESSING
                    row.lease_token = lease_token
                    row.lease_expires_at = lease_expires_at
                    row.attempt_count += 1
                    claimed_items.append(
                        ClaimedOutboxItem(
                            event_id=row.id,
                            lease_token=lease_token,
                            channel_name=row.channel_name,
                            payload=dict(row.payload or {}),
                            attempt_count=row.attempt_count,
                            max_attempts=row.max_attempts,
                        )
                    )
                await session.flush()

        report.eligible_found = len(claimed_items)
        report.claimed = len(claimed_items)
        if not claimed_items:
            return report

        # Phase 2: Publish outside DB transactions & locks
        outcomes: list[tuple[ClaimedOutboxItem, str, str | None]] = []
        for item in claimed_items:
            try:
                await self.publisher(item.channel_name, item.payload)
                if simulate_crash_after_publish:
                    raise RuntimeError(
                        "Simulated worker crash after Redis publish before DB completion."
                    )
                outcomes.append((item, "published", None))
            except (ValueError, TypeError) as exc:
                outcomes.append((item, "permanent_fail", str(exc)[:500]))
            except (RedisError, OSError, RuntimeError, ConnectionError) as exc:
                if simulate_crash_after_publish and "Simulated worker crash" in str(exc):
                    raise
                outcomes.append((item, "transient_fail", str(exc)[:500]))

        # Phase 3: Fenced Completion Transaction
        for item, outcome, err_msg in outcomes:
            async with self.session_factory() as session:
                async with session.begin():
                    pg_now = await _get_db_now(session)
                    row = (
                        await session.execute(
                            select(NotificationOutboxEvent)
                            .where(NotificationOutboxEvent.id == item.event_id)
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                    ).scalar_one_or_none()
                    if row is None:
                        report.stale_lease_aborted += 1
                        continue

                    if (
                        row.status != NotificationOutboxStatus.PROCESSING
                        or row.lease_token != item.lease_token
                        or row.lease_expires_at is None
                        or row.lease_expires_at <= pg_now
                    ):
                        report.stale_lease_aborted += 1
                        continue

                    row.lease_token = None
                    row.lease_expires_at = None

                    if outcome == "published":
                        row.status = NotificationOutboxStatus.PUBLISHED
                        row.published_at = pg_now
                        row.last_error = None
                        report.published += 1
                    elif outcome == "permanent_fail":
                        row.status = NotificationOutboxStatus.DEAD_LETTER
                        row.last_error = err_msg or "Permanent payload error."
                        report.dead_lettered += 1
                    else:
                        if row.attempt_count >= row.max_attempts:
                            row.status = NotificationOutboxStatus.DEAD_LETTER
                            row.last_error = err_msg or "Max outbox attempts reached."
                            report.dead_lettered += 1
                        else:
                            delay_sec = compute_outbox_backoff_seconds(row.attempt_count)
                            row.status = NotificationOutboxStatus.FAILED
                            row.next_retry_at = pg_now + timedelta(seconds=delay_sec)
                            row.last_error = err_msg or "Transient Redis publish error."
                            report.failed_retry_scheduled += 1

        return report


async def _run_relay_cli(
    *,
    once: bool,
    batch_size: int,
    poll_interval: float,
    dry_run: bool,
) -> int:
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _handle_signal(*_args: object) -> None:
        loop.call_soon_threadsafe(stop_event.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError, ValueError):
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass

    register_all_models()
    await init_redis()
    relay = NotificationOutboxRelay()
    try:
        while not stop_event.is_set():
            report = await relay.run_once(batch_size=batch_size, dry_run=dry_run)
            print(
                json.dumps(
                    {
                        "eligible_found": report.eligible_found,
                        "claimed": report.claimed,
                        "published": report.published,
                        "failed_retry_scheduled": report.failed_retry_scheduled,
                        "dead_lettered": report.dead_lettered,
                        "stale_lease_aborted": report.stale_lease_aborted,
                        "dry_run": report.dry_run,
                    }
                )
            )
            if once:
                break
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval)
            except asyncio.TimeoutError:
                continue
        return 0
    finally:
        await close_redis()
        await close_db_connection()


def relay_cli_main(argv: list[str] | None = None) -> int:
    """Controlled CLI entrypoint for the NotificationOutboxRelay."""
    parser = argparse.ArgumentParser(
        description="RideFlow WebSocket Notification Outbox Relay"
    )
    parser.add_argument("--once", action="store_true", help="Run a single batch and exit")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=settings.NOTIFICATION_WORKER_BATCH_SIZE,
    )
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    return asyncio.run(
        _run_relay_cli(
            once=args.once,
            batch_size=args.batch_size,
            poll_interval=args.poll_interval,
            dry_run=args.dry_run,
        )
    )


if __name__ == "__main__":
    raise SystemExit(relay_cli_main())
