"""
RideFlow — Outbox-Aware Notification Retention Purge Worker & CLI
(Milestone 11, Checkpoint 11F Part C)

Enforces M11 retention policies independently of `NotificationOutboxRelay` and
`EmailDeliveryWorker`:
1. Invokes PostgreSQL `SECURITY DEFINER` `purge_expired_notification_delivery_attempts`
   to purge expired attempt history (90d standard, 2555d financial/resolved admin).
2. Soft-archives read financial (`payment`, `payout`) notifications >= 365 days
   whose outbox event is terminal (`published` / `dead_letter` / absent).
3. Purges standard (`trip`, `dispatch`) notifications (90d after read or 365d
   unread) ONLY when their outbox is terminal, deliveries are terminal >= 90d,
   and zero `NotificationDeliveryAttempt` rows remain (`ON DELETE RESTRICT`).
4. Never auto-purges unresolved `admin_alert` notifications.
"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import logging
import signal
import uuid

from sqlalchemy import delete, exists, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, settings
from app.database.registry import register_all_models
from app.database.session import async_session_factory, close_db_connection
from app.modules.notifications.models import (
    Notification,
    NotificationCategory,
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
    NotificationOutboxStatus,
)

logger = logging.getLogger(__name__)

_TERMINAL_DELIVERY_STATUSES = (
    NotificationDeliveryStatus.SENT,
    NotificationDeliveryStatus.SKIPPED,
    NotificationDeliveryStatus.DEAD_LETTER,
)
_TERMINAL_OUTBOX_STATUSES = (
    NotificationOutboxStatus.PUBLISHED,
    NotificationOutboxStatus.DEAD_LETTER,
)


@dataclass(slots=True)
class RetentionPurgeReport:
    """Bounded execution summary returned by `NotificationRetentionWorker.run_once`."""

    attempts_purged: int = 0
    financial_archived: int = 0
    standard_notifications_purged: int = 0
    standard_deliveries_purged: int = 0
    trip_chat_messages_purged: int = 0
    attempts_eligible: int = 0
    financial_archive_eligible: int = 0
    standard_eligible: int = 0
    trip_chat_eligible: int = 0
    dry_run: bool = False


async def _get_db_now(session: AsyncSession) -> datetime:
    return (await session.execute(select(func.current_timestamp()))).scalar_one()


def _outbox_is_terminal_clause():
    """Return SQL clause ensuring no pending/processing/retryable outbox event exists."""
    return ~exists(
        select(NotificationOutboxEvent.id).where(
            NotificationOutboxEvent.notification_id == Notification.id,
            NotificationOutboxEvent.status.notin_(_TERMINAL_OUTBOX_STATUSES),
        )
    )


def _standard_notification_eligibility_filters(pg_now: datetime):
    read_cutoff = pg_now - timedelta(days=settings.NOTIFICATION_RETENTION_DAYS)
    unread_cutoff = pg_now - timedelta(days=settings.NOTIFICATION_UNREAD_MAX_AGE_DAYS)
    return [
        Notification.category.in_(
            [NotificationCategory.TRIP, NotificationCategory.DISPATCH]
        ),
        or_(
            (Notification.read_at.is_not(None) & (Notification.read_at <= read_cutoff)),
            (Notification.read_at.is_(None) & (Notification.created_at <= unread_cutoff)),
        ),
        _outbox_is_terminal_clause(),
        ~exists(
            select(NotificationDelivery.id).where(
                NotificationDelivery.notification_id == Notification.id,
                or_(
                    NotificationDelivery.status.notin_(_TERMINAL_DELIVERY_STATUSES),
                    NotificationDelivery.created_at > read_cutoff,
                ),
            )
        ),
    ]


class NotificationRetentionWorker:
    """Bounded, outbox-aware notification retention purge & archival worker."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
        settings_obj: Settings | None = None,
    ) -> None:
        self.session_factory = session_factory
        self._settings = settings_obj or settings

    async def run_once(
        self,
        *,
        batch_size: int | None = None,
        dry_run: bool = False,
    ) -> RetentionPurgeReport:
        effective_batch = max(
            1,
            min(batch_size or self._settings.NOTIFICATION_PURGE_BATCH_SIZE, 5000),
        )
        std_days = max(90, self._settings.NOTIFICATION_RETENTION_DAYS)
        fin_days = max(2555, self._settings.NOTIFICATION_FINANCIAL_AUDIT_RETENTION_DAYS)
        report = RetentionPurgeReport(dry_run=dry_run)

        if dry_run:
            async with self.session_factory() as session:
                pg_now = await _get_db_now(session)
                std_filters = _standard_notification_eligibility_filters(pg_now)
                std_cnt = int(
                    (
                        await session.execute(
                            select(func.count(Notification.id)).where(*std_filters)
                        )
                    ).scalar_one()
                )
                fin_cutoff = pg_now - timedelta(
                    days=self._settings.NOTIFICATION_UNREAD_MAX_AGE_DAYS
                )
                fin_cnt = int(
                    (
                        await session.execute(
                            select(func.count(Notification.id)).where(
                                Notification.category.in_(
                                    [
                                        NotificationCategory.PAYMENT,
                                        NotificationCategory.PAYOUT,
                                    ]
                                ),
                                Notification.read_at.is_not(None),
                                Notification.archived_at.is_(None),
                                Notification.created_at <= fin_cutoff,
                                _outbox_is_terminal_clause(),
                            )
                        )
                    ).scalar_one()
                )
                std_att_cutoff = pg_now - timedelta(days=std_days)
                att_cnt = int(
                    (
                        await session.execute(
                            select(func.count(NotificationDeliveryAttempt.id))
                            .select_from(NotificationDeliveryAttempt)
                            .join(
                                NotificationDelivery,
                                NotificationDelivery.id
                                == NotificationDeliveryAttempt.delivery_id,
                            )
                            .join(
                                Notification,
                                Notification.id
                                == NotificationDeliveryAttempt.notification_id,
                            )
                            .where(
                                NotificationDelivery.status.in_(
                                    _TERMINAL_DELIVERY_STATUSES
                                ),
                                _outbox_is_terminal_clause(),
                                NotificationDeliveryAttempt.notification_category.in_(
                                    [
                                        NotificationCategory.TRIP,
                                        NotificationCategory.DISPATCH,
                                    ]
                                ),
                                NotificationDeliveryAttempt.created_at <= std_att_cutoff,
                            )
                        )
                    ).scalar_one()
                )
                report.standard_eligible = min(std_cnt, effective_batch)
                report.financial_archive_eligible = min(fin_cnt, effective_batch)
                report.attempts_eligible = min(att_cnt, effective_batch)

                from app.modules.trips.chat_repository import TripChatRepository

                chat_cutoff = pg_now - timedelta(
                    days=self._settings.TRIP_CHAT_RETENTION_DAYS
                )
                chat_cnt = await TripChatRepository(session).count_expired_messages(
                    cutoff=chat_cutoff
                )
                report.trip_chat_eligible = min(chat_cnt, effective_batch)
            return report

        # 1. Purge eligible attempt history using PostgreSQL SECURITY DEFINER function
        async with self.session_factory() as session:
            async with session.begin():
                deleted_attempts = (
                    await session.execute(
                        text(
                            "SELECT purge_expired_notification_delivery_attempts(:std_days, :fin_days, :batch)"
                        ),
                        {
                            "std_days": std_days,
                            "fin_days": fin_days,
                            "batch": effective_batch,
                        },
                    )
                ).scalar_one()
                report.attempts_purged = int(deleted_attempts or 0)

        # 2. Soft-archive read financial notifications >= 365d with terminal outbox
        async with self.session_factory() as session:
            async with session.begin():
                pg_now = await _get_db_now(session)
                fin_cutoff = pg_now - timedelta(
                    days=self._settings.NOTIFICATION_UNREAD_MAX_AGE_DAYS
                )
                fin_stmt = (
                    select(Notification)
                    .where(
                        Notification.category.in_(
                            [NotificationCategory.PAYMENT, NotificationCategory.PAYOUT]
                        ),
                        Notification.read_at.is_not(None),
                        Notification.archived_at.is_(None),
                        Notification.created_at <= fin_cutoff,
                        _outbox_is_terminal_clause(),
                    )
                    .order_by(Notification.created_at.asc())
                    .limit(effective_batch)
                    .with_for_update(skip_locked=True)
                )
                fin_rows = list((await session.execute(fin_stmt)).scalars().all())
                for fin_n in fin_rows:
                    fin_n.archived_at = pg_now
                report.financial_archived = len(fin_rows)

        # 3. Purge expired standard (TRIP/DISPATCH) notifications bottom-up
        async with self.session_factory() as session:
            async with session.begin():
                pg_now = await _get_db_now(session)
                std_filters = _standard_notification_eligibility_filters(pg_now)
                std_stmt = (
                    select(Notification.id)
                    .where(
                        *std_filters,
                        ~exists(
                            select(NotificationDeliveryAttempt.id).where(
                                NotificationDeliveryAttempt.notification_id
                                == Notification.id
                            )
                        ),
                    )
                    .order_by(Notification.created_at.asc())
                    .limit(effective_batch)
                    .with_for_update(skip_locked=True)
                )
                target_nids: list[uuid.UUID] = list(
                    (await session.execute(std_stmt)).scalars().all()
                )
                if target_nids:
                    del_res = await session.execute(
                        delete(NotificationDelivery).where(
                            NotificationDelivery.notification_id.in_(target_nids),
                            NotificationDelivery.status.in_(_TERMINAL_DELIVERY_STATUSES),
                        )
                    )
                    report.standard_deliveries_purged = int(del_res.rowcount or 0)
                    no_remaining_deliveries_outbox = ~exists(
                        select(NotificationDelivery.id).where(
                            NotificationDelivery.notification_id
                            == NotificationOutboxEvent.notification_id
                        )
                    )
                    await session.execute(
                        delete(NotificationOutboxEvent).where(
                            NotificationOutboxEvent.notification_id.in_(target_nids),
                            no_remaining_deliveries_outbox,
                        )
                    )
                    no_remaining_deliveries_notif = ~exists(
                        select(NotificationDelivery.id).where(
                            NotificationDelivery.notification_id == Notification.id
                        )
                    )
                    notif_res = await session.execute(
                        delete(Notification).where(
                            Notification.id.in_(target_nids),
                            no_remaining_deliveries_notif,
                        )
                    )
                    report.standard_notifications_purged = int(notif_res.rowcount or 0)

        # 4. Purge expired terminal-trip chat messages (30d after completion/cancellation)
        from app.modules.trips.chat_repository import TripChatRepository

        chat_batch = max(
            1,
            min(batch_size or self._settings.TRIP_CHAT_PURGE_BATCH_SIZE, 5000),
        )
        async with self.session_factory() as session:
            async with session.begin():
                pg_now = await _get_db_now(session)
                chat_cutoff = pg_now - timedelta(
                    days=self._settings.TRIP_CHAT_RETENTION_DAYS
                )
                report.trip_chat_messages_purged = await TripChatRepository(
                    session
                ).purge_expired_messages(
                    cutoff=chat_cutoff,
                    batch_size=chat_batch,
                )

        return report


async def _run_retention_cli(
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
    worker = NotificationRetentionWorker()
    try:
        while not stop_event.is_set():
            report = await worker.run_once(batch_size=batch_size, dry_run=dry_run)
            print(
                json.dumps(
                    {
                        "attempts_purged": report.attempts_purged,
                        "financial_archived": report.financial_archived,
                        "standard_notifications_purged": report.standard_notifications_purged,
                        "standard_deliveries_purged": report.standard_deliveries_purged,
                        "trip_chat_messages_purged": report.trip_chat_messages_purged,
                        "attempts_eligible": report.attempts_eligible,
                        "financial_archive_eligible": report.financial_archive_eligible,
                        "standard_eligible": report.standard_eligible,
                        "trip_chat_eligible": report.trip_chat_eligible,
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
        await close_db_connection()


def retention_cli_main(argv: list[str] | None = None) -> int:
    """Controlled CLI entrypoint for NotificationRetentionWorker."""
    parser = argparse.ArgumentParser(
        description="RideFlow Outbox-Aware Notification Retention Purge Worker"
    )
    parser.add_argument("--once", action="store_true", help="Run a single batch and exit")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=settings.NOTIFICATION_PURGE_BATCH_SIZE,
    )
    parser.add_argument("--poll-interval", type=float, default=60.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    return asyncio.run(
        _run_retention_cli(
            once=args.once,
            batch_size=args.batch_size,
            poll_interval=args.poll_interval,
            dry_run=args.dry_run,
        )
    )


if __name__ == "__main__":
    raise SystemExit(retention_cli_main())
