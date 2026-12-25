"""
RideFlow — Scheduled Financial Reconciliation & Recovery Worker (M14D.5 / FIN-007)

Dedicated standalone worker process (reusing the M14B/M14C worker pattern) that
periodically executes:
1. Pending payment reconciliation (`reconcile_pending_payments`)
2. Pending refund reconciliation (`reconcile_pending_refunds`)
3. Pending payout reconciliation (`reconcile_pending_payouts`)
4. Stuck webhook event recovery (`recover_stuck_webhook_events`)
5. Scheduled cross-system financial discrepancy detection (`ReconciliationRunType.SCHEDULED`)

Concurrency & safety:
- Uses Redis distributed lock (`SET NX EX`) when Redis is available to prevent
  overlapping scheduled runs across worker replicas, with atomic token-checked
  release on completion.
- Underlying reconciliation/recovery services enforce two-phase execution
  (zero DB locks held during external gateway HTTP) and `FOR UPDATE SKIP LOCKED`
  lease fencing.
- Individual sub-job failures are isolated and logged safely without crashing
  the worker loop or exposing secrets/payloads.
"""

import argparse
import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import logging
import signal
import sys
from typing import Any
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import settings
from app.core.logging import configure_logging
from app.core.redis import close_redis, get_redis_client
from app.database.registry import register_all_models
from app.database.session import async_session_factory, close_db_connection
from app.modules.payments.models import ReconciliationRunType
from app.modules.payments.reconcile import (
    reconcile_pending_payments,
    reconcile_pending_payouts,
    reconcile_pending_refunds,
)
from app.modules.payments.reconciliation_audit import (
    FinancialReconciliationDetectionService,
)
from app.modules.payments.repository import PaymentRepository
from app.modules.payments.webhooks import WebhookService

logger = logging.getLogger(__name__)


async def recover_stuck_webhook_events(
    session: AsyncSession, *, batch_size: int = 50
) -> dict[str, int]:
    """Claim and re-process recoverable/expired-lease webhook events safely."""
    repo = PaymentRepository(session)
    async with session.begin():
        pg_now = await repo.get_db_now()
        claimed, exhausted = await repo.claim_recoverable_webhook_events(
            max_attempts=settings.PAYMENT_WEBHOOK_MAX_ATTEMPTS,
            batch_size=batch_size,
            lease_ttl_seconds=settings.PAYMENT_WEBHOOK_LEASE_TTL_SECONDS,
            pg_now=pg_now,
        )
    counts: dict[str, int] = {
        "claimed": len(claimed),
        "exhausted": exhausted,
        "processed": 0,
        "errors": 0,
    }
    svc = WebhookService(session)
    for event_id, lease_token in claimed:
        try:
            await svc.process_claimed_webhook_event(event_id, lease_token)
            counts["processed"] += 1
        except Exception as exc:
            counts["errors"] += 1
            logger.warning(
                "Webhook recovery failed for event_id=%s: %s",
                event_id,
                type(exc).__name__,
            )
    return counts

_WORKER_LOCK_KEY = "rideflow:worker:financial_reconciliation:lock"
_RENEW_LOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("expire", KEYS[1], tonumber(ARGV[2]))
else
    return 0
end
"""
_RELEASE_LOCK_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""


@dataclass(slots=True)
class FinancialReconciliationTickReport:
    """Structured summary of one scheduled reconciliation worker cycle."""

    lock_acquired: bool = True
    skipped_due_to_lock: bool = False
    payments: dict[str, int] = field(default_factory=dict)
    refunds: dict[str, int] = field(default_factory=dict)
    payouts: dict[str, int] = field(default_factory=dict)
    webhooks: dict[str, int] = field(default_factory=dict)
    audit: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)


class ScheduledFinancialReconciliationWorker:
    """Runs bounded financial recovery and scheduled discrepancy detection."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
        lock_ttl_seconds: int | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.lock_ttl_seconds = (
            lock_ttl_seconds or settings.FIN_RECONCILE_WORKER_LOCK_TTL_SECONDS
        )
        self._last_audit_at: datetime | None = None

    async def _acquire_distributed_lock(self, token: str) -> tuple[bool, Any]:
        """Acquire a Redis NX EX lock when Redis is configured; returns (acquired, redis_client)."""
        try:
            redis_client = await get_redis_client()
        except Exception as exc:
            logger.warning(
                "Redis unavailable for reconciliation worker lock (%s); relying on DB SKIP LOCKED fencing.",
                type(exc).__name__,
            )
            return True, None
        if redis_client is None:
            return True, None
        try:
            acquired = await redis_client.set(
                _WORKER_LOCK_KEY,
                token,
                nx=True,
                ex=self.lock_ttl_seconds,
            )
            return bool(acquired), redis_client
        except Exception as exc:
            logger.warning(
                "Redis lock acquire failed (%s); skipping tick safely.",
                type(exc).__name__,
            )
            return False, redis_client

    async def _renew_distributed_lock(
        self, redis_client: Any, token: str
    ) -> bool:
        if redis_client is None:
            return True
        try:
            renewed = await redis_client.eval(
                _RENEW_LOCK_LUA,
                1,
                _WORKER_LOCK_KEY,
                token,
                str(self.lock_ttl_seconds),
            )
            return bool(renewed)
        except Exception as exc:
            logger.warning(
                "Redis lock renewal failed (%s); treating lease as lost.",
                type(exc).__name__,
            )
            return False

    async def _release_distributed_lock(
        self, redis_client: Any, token: str
    ) -> None:
        if redis_client is None:
            return
        try:
            await redis_client.eval(_RELEASE_LOCK_LUA, 1, _WORKER_LOCK_KEY, token)
        except Exception as exc:
            logger.warning(
                "Redis lock release failed (%s); TTL will expire automatically.",
                type(exc).__name__,
            )

    async def run_once(
        self,
        *,
        run_audit: bool = True,
        dry_run_audit: bool = False,
        lookback_hours: int | None = None,
        batch_size: int | None = None,
        now: datetime | None = None,
    ) -> FinancialReconciliationTickReport:
        """
        Execute one bounded reconciliation tick.
        Individual sub-jobs run in isolated sessions/try-except blocks so one failure
        never terminates the worker or prevents subsequent sub-jobs from executing.
        """
        register_all_models()
        eff_now = now or datetime.now(timezone.utc)
        lock_token = uuid.uuid4().hex
        acquired, redis_client = await self._acquire_distributed_lock(lock_token)
        if not acquired:
            return FinancialReconciliationTickReport(
                lock_acquired=False,
                skipped_due_to_lock=True,
            )

        report = FinancialReconciliationTickReport(lock_acquired=True)
        lease_lost = asyncio.Event()
        renew_stop = asyncio.Event()
        renew_interval = max(1.0, self.lock_ttl_seconds / 3.0)

        async def _renew_loop() -> None:
            while not renew_stop.is_set():
                try:
                    await asyncio.wait_for(renew_stop.wait(), timeout=renew_interval)
                    return
                except asyncio.TimeoutError:
                    if not await self._renew_distributed_lock(redis_client, lock_token):
                        lease_lost.set()
                        logger.warning(
                            "Reconciliation worker lost Redis lease ownership; stopping further jobs in tick."
                        )
                        return

        renew_task = (
            asyncio.create_task(_renew_loop()) if redis_client is not None else None
        )
        try:
            if not dry_run_audit:
                for job_name, job_fn, attr in (
                    ("payments", reconcile_pending_payments, "payments"),
                    ("refunds", reconcile_pending_refunds, "refunds"),
                    ("payouts", reconcile_pending_payouts, "payouts"),
                    ("webhooks", recover_stuck_webhook_events, "webhooks"),
                ):
                    if lease_lost.is_set():
                        report.errors[job_name] = "LeaseLost"
                        break
                    try:
                        async with self.session_factory() as session:
                            setattr(report, attr, await job_fn(session))
                    except Exception as exc:
                        report.errors[job_name] = type(exc).__name__
                        logger.exception(
                            "Scheduled financial job '%s' failed (%s)",
                            job_name,
                            type(exc).__name__,
                        )

            should_run_audit = run_audit and (
                self._last_audit_at is None
                or (eff_now - self._last_audit_at).total_seconds()
                >= settings.FIN_RECONCILE_AUDIT_INTERVAL_SECONDS
            )
            if should_run_audit:
                if lease_lost.is_set():
                    report.errors["audit"] = "LeaseLost"
                else:
                    try:
                        async with self.session_factory() as session:
                            audit_res = await FinancialReconciliationDetectionService(
                                session
                            ).run_detection(
                                run_type=ReconciliationRunType.SCHEDULED,
                                dry_run=dry_run_audit,
                                lookback_hours=lookback_hours,
                                batch_size=batch_size,
                            )
                        report.audit = {
                            "run_id": str(audit_res.run_id) if audit_res.run_id else None,
                            "status": audit_res.status.value,
                            "summary_counts": audit_res.summary_counts,
                        }
                        self._last_audit_at = eff_now
                    except Exception as exc:
                        report.errors["audit"] = type(exc).__name__
                        logger.exception(
                            "Scheduled financial audit detection failed (%s)",
                            type(exc).__name__,
                        )
        finally:
            renew_stop.set()
            if renew_task is not None:
                renew_task.cancel()
                try:
                    await renew_task
                except asyncio.CancelledError:
                    pass
            await self._release_distributed_lock(redis_client, lock_token)

        return report


async def run_worker_loop(
    *,
    poll_interval_seconds: float,
    once: bool = False,
    dry_run_audit: bool = False,
    lookback_hours: int | None = None,
    batch_size: int | None = None,
) -> int:
    """Run the scheduled financial reconciliation worker until SIGINT/SIGTERM."""
    register_all_models()
    if not settings.FIN_RECONCILE_WORKER_ENABLED:
        logger.info("Scheduled financial reconciliation worker disabled by configuration.")
        return 0

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def _request_stop() -> None:
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            signal.signal(sig, lambda *_args: _request_stop())

    worker = ScheduledFinancialReconciliationWorker()
    try:
        while not stop_event.is_set():
            tick = await worker.run_once(
                run_audit=True,
                dry_run_audit=dry_run_audit,
                lookback_hours=lookback_hours,
                batch_size=batch_size,
            )
            logger.info(
                "Financial reconciliation tick completed skipped=%s errors=%s",
                tick.skipped_due_to_lock,
                list(tick.errors.keys()),
            )
            if once:
                print(
                    json.dumps(
                        {
                            "lock_acquired": tick.lock_acquired,
                            "skipped_due_to_lock": tick.skipped_due_to_lock,
                            "payments": tick.payments,
                            "refunds": tick.refunds,
                            "payouts": tick.payouts,
                            "webhooks": tick.webhooks,
                            "audit": tick.audit,
                            "errors": tick.errors,
                        },
                        sort_keys=True,
                    )
                )
                return 0 if not tick.errors else 1
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=poll_interval_seconds)
            except asyncio.TimeoutError:
                pass
    finally:
        await close_redis()
        await close_db_connection()

    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="RideFlow Scheduled Financial Reconciliation Worker (FIN-007)"
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=settings.FIN_RECONCILE_POLL_INTERVAL_SECONDS,
        help="Seconds between recovery ticks (default from FIN_RECONCILE_POLL_INTERVAL_SECONDS).",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Execute a single reconciliation tick and exit.",
    )
    parser.add_argument(
        "--dry-run-audit",
        action="store_true",
        help="Run audit detection in read-only dry-run mode without gateway recovery.",
    )
    parser.add_argument(
        "--lookback-hours",
        type=int,
        default=None,
        help="Optional lookback hours override for scheduled audit detection.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=None,
        help="Optional batch size override for scheduled audit detection.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    configure_logging()
    args = _build_parser().parse_args(argv)
    return asyncio.run(
        run_worker_loop(
            poll_interval_seconds=max(1.0, args.poll_interval),
            once=args.once,
            dry_run_audit=args.dry_run_audit,
            lookback_hours=args.lookback_hours,
            batch_size=args.batch_size,
        )
    )


if __name__ == "__main__":
    sys.exit(main())
