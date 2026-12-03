"""
RideFlow — Webhook Event Recovery Worker & CLI (Milestone 10, Phase 3E)

Usage (from `backend/`):
    python -m app.modules.payments.recover_webhooks
"""

import asyncio
from datetime import timedelta
import logging
import sys

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import configure_logging
from app.database.session import async_session_factory, close_db_connection
from app.modules.payments.gateway import PaymentGateway
from app.modules.payments.models import WebhookProcessingStatus
from app.modules.payments.repository import PaymentRepository
from app.modules.payments.webhooks import WebhookLeaseError, WebhookService

logger = logging.getLogger(__name__)


async def recover_webhook_events(
    session: AsyncSession,
    *,
    gateway: PaymentGateway | None = None,
) -> dict[str, int]:
    """
    Discover and recover eligible `RECEIVED`, retryable `FAILED`, and expired
    `PROCESSING` `WebhookEvent` rows using `FOR UPDATE SKIP LOCKED` and lease fencing.
    """
    repo = PaymentRepository(session)
    try:
        pg_now = await repo.get_db_now()
        claimed, exhausted = await repo.claim_recoverable_webhook_events(
            max_attempts=settings.PAYMENT_WEBHOOK_MAX_ATTEMPTS,
            batch_size=settings.PAYMENT_WEBHOOK_BATCH_SIZE,
            lease_ttl_seconds=settings.PAYMENT_WEBHOOK_LEASE_TTL_SECONDS,
            pg_now=pg_now,
        )
        await session.commit()
    except Exception:
        await session.rollback()
        raise

    counts: dict[str, int] = {
        "claimed": len(claimed),
        "processed": 0,
        "ignored": 0,
        "failed": 0,
        "retried": 0,
        "exhausted": exhausted,
        "skipped": 0,
    }

    svc = WebhookService(session, gateway=gateway)
    for ev_id, lease_token in claimed:
        try:
            ack = await svc.process_claimed_webhook_event(
                webhook_event_id=ev_id,
                lease_token=lease_token,
            )
            if ack.processing_status == WebhookProcessingStatus.PROCESSED.value:
                counts["processed"] += 1
            elif ack.processing_status == WebhookProcessingStatus.IGNORED.value:
                counts["ignored"] += 1
            else:
                counts["failed"] += 1
        except WebhookLeaseError:
            counts["skipped"] += 1
        except Exception as exc:
            logger.warning(
                "Transient error recovering webhook_event_id=%s: %s",
                ev_id,
                type(exc).__name__,
            )
            try:
                ev = await repo.get_webhook_event_by_id_for_update(ev_id)
                if ev is not None and ev.processing_lease_token == lease_token:
                    now_db = await repo.get_db_now()
                    ev.processing_lease_token = None
                    ev.processing_lease_expires_at = None
                    if ev.processing_attempts >= settings.PAYMENT_WEBHOOK_MAX_ATTEMPTS:
                        ev.processing_status = WebhookProcessingStatus.FAILED
                        ev.is_retryable = False
                        ev.error_description = "Maximum webhook processing attempts exhausted; manual review required."
                        counts["exhausted"] += 1
                    else:
                        ev.processing_status = WebhookProcessingStatus.FAILED
                        ev.is_retryable = True
                        backoff = min(3600, 30 * (2**ev.processing_attempts))
                        ev.next_retry_at = now_db + timedelta(seconds=backoff)
                        ev.error_description = f"Transient recovery error: {type(exc).__name__}"
                        counts["retried"] += 1
                await session.commit()
            except Exception:
                await session.rollback()
                counts["skipped"] += 1

    return counts


async def run_recover_webhooks_cli() -> dict[str, int]:
    import app.modules.auth.models  # noqa: F401
    import app.modules.trips.models  # noqa: F401

    try:
        async with async_session_factory() as session:
            counts = await recover_webhook_events(session)
            logger.info("Webhook recovery batch completed: %s", counts)
            return counts
    finally:
        await close_db_connection()


def main() -> int:
    configure_logging()
    try:
        asyncio.run(run_recover_webhooks_cli())
        return 0
    except Exception as exc:
        logger.error("Webhook recovery CLI failed: %s", type(exc).__name__)
        return 1


if __name__ == "__main__":
    sys.exit(main())
