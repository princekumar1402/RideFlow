"""
RideFlow — Lease-Fenced Email Delivery Worker & CLI (Milestone 11, Checkpoint 11E.2)

Processes `NotificationDelivery` rows where `channel == NotificationChannel.EMAIL`
independently of `NotificationOutboxRelay`:
- Phase 1 (Tx1): Claims eligible rows via `FOR UPDATE SKIP LOCKED`, inspects
  append-only `NotificationDeliveryAttempt` history for expired `PROCESSING`
  leases, sets `PROCESSING` + `lease_token` + `lease_expires_at`, increments
  `attempt_count`, and inserts an immutable `INITIATED` attempt record.
- Phase 2 (No DB locks): Fetches recipient email read-only, checks global kill
  switch, and invokes `EmailProvider.send_email(...)`.
- Phase 3 (Tx2): Re-locks delivery `FOR UPDATE`, verifies `PROCESSING` + matching
  `lease_token` + `lease_expires_at > CURRENT_TIMESTAMP`, updates delivery state,
  and appends the immutable outcome attempt record atomically.
"""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import random
import uuid

from cryptography.fernet import InvalidToken
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, settings
from app.core.security import decrypt_auth_delivery_token
from app.database.registry import register_all_models
from app.database.session import async_session_factory, close_db_connection
from app.modules.auth.models import AuthActionToken, AuthTokenPurpose
from app.modules.notifications.auth_email import (
    AUTH_EMAIL_EVENT_TYPES,
    AUTH_EMAIL_VERIFICATION_EVENT,
    AUTH_PASSWORD_RESET_EVENT,
    build_auth_email_request,
)

_AUTH_EVENT_TO_PURPOSE: dict[str, AuthTokenPurpose] = {
    AUTH_EMAIL_VERIFICATION_EVENT: AuthTokenPurpose.EMAIL_VERIFICATION,
    AUTH_PASSWORD_RESET_EVENT: AuthTokenPurpose.PASSWORD_RESET,
}
from app.modules.notifications.email_provider import (
    EmailProvider,
    EmailRequestValidationError,
    EmailSafetyConfigurationError,
    EmailSendRequest,
    EmailSendResult,
    build_email_provider,
)
from app.modules.notifications.worker_runtime import (
    configure_worker_logging,
    install_signal_handlers,
    run_worker_loop,
)
from app.modules.notifications.models import (
    Notification,
    NotificationAttemptEventType,
    NotificationCategory,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDeliveryStatus,
)
from app.modules.users.models import User

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ClaimedEmailDelivery:
    """In-memory snapshot of a lease-claimed email delivery."""

    delivery_id: uuid.UUID
    notification_id: uuid.UUID
    notification_category: NotificationCategory
    lease_token: uuid.UUID
    attempt_number: int
    max_attempts: int
    provider_name: str


@dataclass(slots=True)
class EmailWorkerReport:
    """Bounded execution summary returned by `EmailDeliveryWorker.run_once`."""

    eligible_found: int = 0
    claimed: int = 0
    sent: int = 0
    failed_retry_scheduled: int = 0
    dead_lettered: int = 0
    uncertain_manual_review: int = 0
    skipped: int = 0
    stale_lease_aborted: int = 0
    dry_run: bool = False


def compute_email_backoff_seconds(attempt_count: int) -> float:
    """Exponential backoff with bounded jitter (5s base, 300s max)."""
    base = settings.NOTIFICATION_EMAIL_RETRY_BASE_SECONDS
    max_delay = settings.NOTIFICATION_EMAIL_RETRY_MAX_SECONDS
    exp_delay = min(base * (2 ** max(0, attempt_count - 1)), max_delay)
    jitter = random.uniform(0.0, min(1.0, base * 0.25))
    return float(min(exp_delay + jitter, max_delay))


async def _get_db_now(session: AsyncSession) -> datetime:
    return (await session.execute(select(func.current_timestamp()))).scalar_one()


class EmailDeliveryWorker:
    """Lease-fenced PostgreSQL worker for email notification deliveries."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession] = async_session_factory,
        provider: EmailProvider | None = None,
        settings_obj: Settings | None = None,
    ) -> None:
        self.session_factory = session_factory
        self._explicit_provider = provider
        self._settings = settings_obj or settings

    def _resolve_provider(
        self, *, bypass_kill_switch: bool = False
    ) -> EmailProvider | None:
        if not bypass_kill_switch and not self._settings.NOTIFICATION_EMAIL_DELIVERY_ENABLED:
            return None
        if self._explicit_provider is not None:
            return self._explicit_provider
        return build_email_provider(self._settings)

    async def _scrub_auth_delivery_token(
        self, session: AsyncSession, notification_id: uuid.UUID
    ) -> None:
        notif = await session.get(Notification, notification_id)
        if (
            notif is not None
            and notif.source_entity_type == "auth_action_token"
            and notif.source_entity_id
        ):
            try:
                token_id = uuid.UUID(str(notif.source_entity_id))
            except ValueError:
                return
            await session.execute(
                update(AuthActionToken)
                .where(
                    AuthActionToken.id == token_id,
                    AuthActionToken.encrypted_delivery_token.is_not(None),
                )
                .values(encrypted_delivery_token=None)
            )

    async def run_once(
        self,
        *,
        batch_size: int | None = None,
        dry_run: bool = False,
        simulate_crash_after_send: bool = False,
        delivery_id: uuid.UUID | None = None,
        bypass_kill_switch: bool = False,
    ) -> EmailWorkerReport:
        """Execute one bounded claim -> send -> fenced-complete email cycle."""
        effective_batch = max(
            1, min(batch_size or self._settings.NOTIFICATION_WORKER_BATCH_SIZE, 200)
        )
        report = EmailWorkerReport(dry_run=dry_run)

        try:
            provider = self._resolve_provider(bypass_kill_switch=bypass_kill_switch)
        except EmailSafetyConfigurationError as exc:
            logger.error("Email worker blocked by safety configuration: %s", exc)
            provider = None
            if not dry_run:
                return await self._skip_pending_on_disabled(
                    effective_batch=effective_batch,
                    reason=f"Email delivery disabled: {str(exc)[:420]}",
                    report=report,
                )

        if provider is None:
            if dry_run:
                report.eligible_found = await self._count_eligible_dry_run(effective_batch)
                return report
            return await self._skip_pending_on_disabled(
                effective_batch=effective_batch,
                reason="Email delivery intentionally disabled.",
                report=report,
            )

        if dry_run:
            report.eligible_found = await self._count_eligible_dry_run(effective_batch)
            return report

        # Phase 1: Short Claim Transaction
        claimed_items: list[ClaimedEmailDelivery] = []
        async with self.session_factory() as session:
            async with session.begin():
                pg_now = await _get_db_now(session)
                lease_expires_at = pg_now + timedelta(
                    seconds=self._settings.NOTIFICATION_WORKER_LEASE_TTL_SECONDS
                )

                # 1A. Recover expired PROCESSING deliveries safely via attempt history
                reclaimable_ids: list[uuid.UUID] = []
                if delivery_id is None:
                    expired_stmt = (
                        select(NotificationDelivery)
                        .where(
                            NotificationDelivery.channel == NotificationChannel.EMAIL,
                            NotificationDelivery.status == NotificationDeliveryStatus.PROCESSING,
                            NotificationDelivery.lease_expires_at <= pg_now,
                        )
                        .order_by(NotificationDelivery.created_at.asc())
                        .limit(effective_batch)
                        .with_for_update(skip_locked=True)
                    )
                    expired_rows = list((await session.execute(expired_stmt)).scalars().all())

                    for ex_row in expired_rows:
                        attempts = list(
                            (
                                await session.execute(
                                    select(NotificationDeliveryAttempt).where(
                                        NotificationDeliveryAttempt.delivery_id == ex_row.id,
                                        NotificationDeliveryAttempt.attempt_number
                                        == ex_row.attempt_count,
                                    )
                                )
                            )
                            .scalars()
                            .all()
                        )
                        has_initiated = any(
                            a.event_type == NotificationAttemptEventType.INITIATED
                            for a in attempts
                        )
                        has_terminal = any(
                            a.event_type != NotificationAttemptEventType.INITIATED
                            for a in attempts
                        )
                        unresolved_initiated = has_initiated and not has_terminal

                        if unresolved_initiated and not provider.supports_idempotency:
                            ex_row.status = NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW
                            ex_row.lease_token = None
                            ex_row.lease_expires_at = None
                            ex_row.next_retry_at = None
                            ex_row.last_error = (
                                "Lease expired with unresolved INITIATED attempt and no provider idempotency."
                            )
                            await self._scrub_auth_delivery_token(
                                session, ex_row.notification_id
                            )
                            report.uncertain_manual_review += 1
                        elif ex_row.attempt_count >= ex_row.max_attempts:
                            ex_row.status = NotificationDeliveryStatus.DEAD_LETTER
                            ex_row.lease_token = None
                            ex_row.lease_expires_at = None
                            ex_row.next_retry_at = None
                            ex_row.last_error = (
                                "Max email attempts reached after processing lease expiry."
                            )
                            await self._scrub_auth_delivery_token(session, ex_row.notification_id)
                            report.dead_lettered += 1
                        else:
                            reclaimable_ids.append(ex_row.id)

                # 1B. Claim eligible PENDING, due FAILED, and safely reclaimable expired rows
                eligible_filter = or_(
                    NotificationDelivery.status == NotificationDeliveryStatus.PENDING,
                    (
                        (NotificationDelivery.status == NotificationDeliveryStatus.FAILED)
                        & (NotificationDelivery.next_retry_at <= pg_now)
                    ),
                )
                if reclaimable_ids:
                    eligible_filter = or_(
                        eligible_filter,
                        NotificationDelivery.id.in_(reclaimable_ids),
                    )

                claim_conditions = [
                    NotificationDelivery.channel == NotificationChannel.EMAIL,
                    NotificationDelivery.attempt_count < NotificationDelivery.max_attempts,
                    eligible_filter,
                ]
                if delivery_id is not None:
                    claim_conditions.append(NotificationDelivery.id == delivery_id)

                claim_stmt = (
                    select(NotificationDelivery)
                    .where(*claim_conditions)
                    .order_by(
                        NotificationDelivery.next_retry_at.asc().nullsfirst(),
                        NotificationDelivery.created_at.asc(),
                    )
                    .limit(effective_batch)
                    .with_for_update(skip_locked=True)
                )
                claim_rows = list((await session.execute(claim_stmt)).scalars().all())
                for row in claim_rows:
                    notif = await session.get(Notification, row.notification_id)
                    assert notif is not None
                    lease_token = uuid.uuid4()
                    row.status = NotificationDeliveryStatus.PROCESSING
                    row.lease_token = lease_token
                    row.lease_expires_at = lease_expires_at
                    row.attempt_count += 1
                    row.provider_name = provider.provider_name

                    session.add(
                        NotificationDeliveryAttempt(
                            delivery_id=row.id,
                            notification_id=row.notification_id,
                            notification_category=notif.category,
                            attempt_number=row.attempt_count,
                            event_type=NotificationAttemptEventType.INITIATED,
                            lease_token=lease_token,
                            provider_name=provider.provider_name,
                        )
                    )
                    claimed_items.append(
                        ClaimedEmailDelivery(
                            delivery_id=row.id,
                            notification_id=row.notification_id,
                            notification_category=notif.category,
                            lease_token=lease_token,
                            attempt_number=row.attempt_count,
                            max_attempts=row.max_attempts,
                            provider_name=provider.provider_name,
                        )
                    )
                await session.flush()

        report.eligible_found = len(claimed_items)
        report.claimed = len(claimed_items)
        if not claimed_items:
            return report

        # Phase 2: Provider Invocation (Zero DB Row Locks Held)
        results: list[tuple[ClaimedEmailDelivery, EmailSendResult | None, bool]] = []
        for item in claimed_items:
            if not bypass_kill_switch and not self._settings.NOTIFICATION_EMAIL_DELIVERY_ENABLED:
                results.append((item, None, True))
                continue

            req_or_err = await self._build_request_readonly(item)
            if isinstance(req_or_err, EmailSendResult):
                results.append((item, req_or_err, False))
                continue

            # Re-check kill switch immediately before calling provider
            if not bypass_kill_switch and not self._settings.NOTIFICATION_EMAIL_DELIVERY_ENABLED:
                results.append((item, None, True))
                continue

            try:
                send_res = await provider.send_email(req_or_err)
                if simulate_crash_after_send:
                    raise RuntimeError(
                        "Simulated worker crash after email provider call before Tx2."
                    )
                results.append((item, send_res, False))
            except RuntimeError as exc:
                if simulate_crash_after_send and "Simulated worker crash" in str(exc):
                    raise
                results.append(
                    (
                        item,
                        EmailSendResult(
                            outcome="uncertain",
                            provider_name=item.provider_name,
                            error_code="PROVIDER_EXCEPTION",
                            error_message=f"Provider raised {type(exc).__name__}",
                            supports_idempotency=provider.supports_idempotency,
                        ),
                        False,
                    )
                )
            except Exception as exc:
                results.append(
                    (
                        item,
                        EmailSendResult(
                            outcome="uncertain",
                            provider_name=item.provider_name,
                            error_code="PROVIDER_EXCEPTION",
                            error_message=f"Provider raised {type(exc).__name__}",
                            supports_idempotency=provider.supports_idempotency,
                        ),
                        False,
                    )
                )

        # Phase 3: Lease-Fenced Completion Transaction
        for item, send_res, skipped_by_kill_switch in results:
            async with self.session_factory() as session:
                async with session.begin():
                    pg_now = await _get_db_now(session)
                    row = (
                        await session.execute(
                            select(NotificationDelivery)
                            .where(NotificationDelivery.id == item.delivery_id)
                            .with_for_update()
                            .execution_options(populate_existing=True)
                        )
                    ).scalar_one_or_none()
                    if row is None:
                        report.stale_lease_aborted += 1
                        continue

                    if (
                        row.status != NotificationDeliveryStatus.PROCESSING
                        or row.lease_token != item.lease_token
                        or row.lease_expires_at is None
                        or row.lease_expires_at <= pg_now
                    ):
                        report.stale_lease_aborted += 1
                        continue

                    row.lease_token = None
                    row.lease_expires_at = None

                    if skipped_by_kill_switch:
                        row.status = NotificationDeliveryStatus.SKIPPED
                        row.next_retry_at = None
                        row.last_error = (
                            "Email delivery disabled by kill switch before send."
                        )
                        await self._scrub_auth_delivery_token(session, item.notification_id)
                        report.skipped += 1
                        continue

                    assert send_res is not None
                    if send_res.outcome == "sent":
                        row.status = NotificationDeliveryStatus.SENT
                        row.sent_at = pg_now
                        row.next_retry_at = None
                        row.provider_message_id = send_res.provider_message_id
                        row.last_error = None
                        attempt_ev = NotificationAttemptEventType.SUCCEEDED
                        await self._scrub_auth_delivery_token(session, item.notification_id)
                        report.sent += 1
                    elif send_res.outcome == "permanent_failure":
                        row.status = NotificationDeliveryStatus.DEAD_LETTER
                        row.next_retry_at = None
                        row.last_error = send_res.error_message or "Permanent email failure."
                        attempt_ev = NotificationAttemptEventType.FAILED
                        await self._scrub_auth_delivery_token(session, item.notification_id)
                        report.dead_lettered += 1
                    elif send_res.outcome == "transient_failure":
                        attempt_ev = NotificationAttemptEventType.FAILED
                        row.last_error = send_res.error_message or "Transient email failure."
                        if row.attempt_count >= row.max_attempts:
                            row.status = NotificationDeliveryStatus.DEAD_LETTER
                            row.next_retry_at = None
                            await self._scrub_auth_delivery_token(session, item.notification_id)
                            report.dead_lettered += 1
                        else:
                            delay = compute_email_backoff_seconds(row.attempt_count)
                            row.status = NotificationDeliveryStatus.FAILED
                            row.next_retry_at = pg_now + timedelta(seconds=delay)
                            report.failed_retry_scheduled += 1
                    else:
                        # Uncertain outcome
                        attempt_ev = NotificationAttemptEventType.UNCERTAIN
                        row.last_error = send_res.error_message or "Uncertain email outcome."
                        if send_res.supports_idempotency:
                            if row.attempt_count >= row.max_attempts:
                                row.status = NotificationDeliveryStatus.DEAD_LETTER
                                row.next_retry_at = None
                                await self._scrub_auth_delivery_token(session, item.notification_id)
                                report.dead_lettered += 1
                            else:
                                delay = compute_email_backoff_seconds(row.attempt_count)
                                row.status = NotificationDeliveryStatus.FAILED
                                row.next_retry_at = pg_now + timedelta(seconds=delay)
                                report.failed_retry_scheduled += 1
                        else:
                            row.status = NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW
                            row.next_retry_at = None
                            await self._scrub_auth_delivery_token(
                                session, item.notification_id
                            )
                            report.uncertain_manual_review += 1

                    session.add(
                        NotificationDeliveryAttempt(
                            delivery_id=row.id,
                            notification_id=item.notification_id,
                            notification_category=item.notification_category,
                            attempt_number=item.attempt_number,
                            event_type=attempt_ev,
                            lease_token=item.lease_token,
                            provider_name=send_res.provider_name,
                            provider_message_id=send_res.provider_message_id,
                            error_code=send_res.error_code,
                            error_message=send_res.error_message,
                        )
                    )

        return report

    async def _build_request_readonly(
        self, item: ClaimedEmailDelivery
    ) -> EmailSendRequest | EmailSendResult:
        async with self.session_factory() as session:
            notif = await session.get(Notification, item.notification_id)
            if notif is None:
                return EmailSendResult(
                    outcome="permanent_failure",
                    provider_name=item.provider_name,
                    error_code="NOTIFICATION_MISSING",
                    error_message="Notification record not found.",
                )
            user = await session.get(User, notif.recipient_user_id)
            if user is None or not user.is_active:
                return EmailSendResult(
                    outcome="permanent_failure",
                    provider_name=item.provider_name,
                    error_code="RECIPIENT_INACTIVE_OR_MISSING",
                    error_message="Recipient user is missing or inactive.",
                )
            if not user.email or not user.email.strip():
                return EmailSendResult(
                    outcome="permanent_failure",
                    provider_name=item.provider_name,
                    error_code="RECIPIENT_EMAIL_MISSING",
                    error_message="Recipient email address is missing.",
                )

            try:
                if notif.event_type in AUTH_EMAIL_EVENT_TYPES:
                    if not notif.source_entity_id:
                        return EmailSendResult(
                            outcome="permanent_failure",
                            provider_name=item.provider_name,
                            error_code="AUTH_TOKEN_REFERENCE_MISSING",
                            error_message="Authentication token reference is missing.",
                        )
                    try:
                        token_id = uuid.UUID(str(notif.source_entity_id))
                    except ValueError:
                        return EmailSendResult(
                            outcome="permanent_failure",
                            provider_name=item.provider_name,
                            error_code="AUTH_TOKEN_REFERENCE_INVALID",
                            error_message="Authentication token reference is invalid.",
                        )
                    pg_now = await _get_db_now(session)
                    token_record = await session.get(AuthActionToken, token_id)
                    if (
                        token_record is None
                        or token_record.user_id != notif.recipient_user_id
                        or token_record.used_at is not None
                        or token_record.expires_at <= pg_now
                        or not token_record.encrypted_delivery_token
                    ):
                        return EmailSendResult(
                            outcome="permanent_failure",
                            provider_name=item.provider_name,
                            error_code="AUTH_TOKEN_EXPIRED_OR_CONSUMED",
                            error_message="Authentication token is expired, consumed, or unavailable.",
                        )
                    expected_purpose = _AUTH_EVENT_TO_PURPOSE.get(notif.event_type)
                    if expected_purpose is None or token_record.purpose != expected_purpose:
                        return EmailSendResult(
                            outcome="permanent_failure",
                            provider_name=item.provider_name,
                            error_code="AUTH_TOKEN_PURPOSE_MISMATCH",
                            error_message="Authentication token purpose does not match notification event type.",
                        )
                    try:
                        raw_token = decrypt_auth_delivery_token(
                            token_record.encrypted_delivery_token
                        )
                    except InvalidToken:
                        return EmailSendResult(
                            outcome="permanent_failure",
                            provider_name=item.provider_name,
                            error_code="AUTH_TOKEN_DECRYPT_FAILED",
                            error_message="Authentication delivery token could not be decrypted.",
                        )
                    return build_auth_email_request(
                        event_type=notif.event_type,
                        delivery_id=item.delivery_id,
                        notification_id=item.notification_id,
                        recipient_email=user.email,
                        raw_token=raw_token,
                        idempotency_key=f"notif-email:{item.delivery_id}",
                        settings_obj=self._settings,
                    )

                return EmailSendRequest(
                    delivery_id=item.delivery_id,
                    notification_id=item.notification_id,
                    recipient_email=user.email,
                    subject=notif.title,
                    body_text=notif.body,
                    from_address=self._settings.NOTIFICATION_EMAIL_FROM_ADDRESS,
                    idempotency_key=f"notif-email:{item.delivery_id}",
                    metadata=dict(notif.data or {}),
                )
            except EmailRequestValidationError as exc:
                return EmailSendResult(
                    outcome="permanent_failure",
                    provider_name=item.provider_name,
                    error_code="INVALID_EMAIL_REQUEST",
                    error_message=str(exc),
                )

    async def _count_eligible_dry_run(self, effective_batch: int) -> int:
        async with self.session_factory() as session:
            cnt = (
                await session.execute(
                    select(func.count(NotificationDelivery.id)).where(
                        NotificationDelivery.channel == NotificationChannel.EMAIL,
                        NotificationDelivery.attempt_count
                        < NotificationDelivery.max_attempts,
                        or_(
                            NotificationDelivery.status == NotificationDeliveryStatus.PENDING,
                            (
                                (NotificationDelivery.status == NotificationDeliveryStatus.FAILED)
                                & (
                                    NotificationDelivery.next_retry_at
                                    <= func.current_timestamp()
                                )
                            ),
                            (
                                (
                                    NotificationDelivery.status
                                    == NotificationDeliveryStatus.PROCESSING
                                )
                                & (
                                    NotificationDelivery.lease_expires_at
                                    <= func.current_timestamp()
                                )
                            ),
                        ),
                    )
                )
            ).scalar_one()
            return min(int(cnt), effective_batch)

    async def _skip_pending_on_disabled(
        self,
        *,
        effective_batch: int,
        reason: str,
        report: EmailWorkerReport,
    ) -> EmailWorkerReport:
        async with self.session_factory() as session:
            async with session.begin():
                pg_now = await _get_db_now(session)
                stmt = (
                    select(NotificationDelivery)
                    .where(
                        NotificationDelivery.channel == NotificationChannel.EMAIL,
                        or_(
                            NotificationDelivery.status == NotificationDeliveryStatus.PENDING,
                            (
                                (NotificationDelivery.status == NotificationDeliveryStatus.FAILED)
                                & (NotificationDelivery.next_retry_at <= pg_now)
                            ),
                        ),
                    )
                    .order_by(NotificationDelivery.created_at.asc())
                    .limit(effective_batch)
                    .with_for_update(skip_locked=True)
                )
                rows = list((await session.execute(stmt)).scalars().all())
                for row in rows:
                    row.status = NotificationDeliveryStatus.SKIPPED
                    row.lease_token = None
                    row.lease_expires_at = None
                    row.next_retry_at = None
                    row.last_error = reason[:500]
                    await self._scrub_auth_delivery_token(session, row.notification_id)
                report.eligible_found = len(rows)
                report.skipped = len(rows)
        return report


async def _run_email_worker_cli(
    *,
    once: bool,
    batch_size: int,
    poll_interval: float,
    dry_run: bool,
) -> int:
    configure_worker_logging()
    stop_event = asyncio.Event()
    install_signal_handlers(stop_event)

    register_all_models()
    worker = EmailDeliveryWorker()
    try:
        return await run_worker_loop(
            worker_name="EmailDeliveryWorker",
            run_once_fn=lambda: worker.run_once(batch_size=batch_size, dry_run=dry_run),
            format_report_fn=lambda report: {
                "eligible_found": report.eligible_found,
                "claimed": report.claimed,
                "sent": report.sent,
                "failed_retry_scheduled": report.failed_retry_scheduled,
                "dead_lettered": report.dead_lettered,
                "uncertain_manual_review": report.uncertain_manual_review,
                "skipped": report.skipped,
                "stale_lease_aborted": report.stale_lease_aborted,
                "dry_run": report.dry_run,
            },
            once=once,
            poll_interval=poll_interval,
            stop_event=stop_event,
        )
    finally:
        await close_db_connection()


def email_worker_cli_main(argv: list[str] | None = None) -> int:
    """Controlled CLI entrypoint for the EmailDeliveryWorker."""
    parser = argparse.ArgumentParser(
        description="RideFlow Lease-Fenced Email Delivery Worker"
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--once", action="store_true", help="Run a single batch and exit"
    )
    mode_group.add_argument(
        "--loop", action="store_true", help="Run continuously in polling loop (default)"
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=settings.NOTIFICATION_WORKER_BATCH_SIZE,
    )
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    return asyncio.run(
        _run_email_worker_cli(
            once=args.once,
            batch_size=args.batch_size,
            poll_interval=args.poll_interval,
            dry_run=args.dry_run,
        )
    )


if __name__ == "__main__":
    raise SystemExit(email_worker_cli_main())
