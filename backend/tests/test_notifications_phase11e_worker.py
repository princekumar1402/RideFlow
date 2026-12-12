"""
RideFlow — M11 Checkpoint 11E.2 Integration Tests:
Lease-Fenced EmailDeliveryWorker, Retry Engine, Uncertain Recovery,
Kill Switch, Dry-Run & CLI Lifecycle
"""

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import delete, select, text

from app.core.config import Settings
from app.database.session import async_session_factory
from app.modules.notifications.email_provider import (
    EmailSendRequest,
    EmailSendResult,
    FakeEmailProvider,
)
from app.modules.notifications.email_worker import (
    EmailDeliveryWorker,
    compute_email_backoff_seconds,
    email_worker_cli_main,
)
from app.modules.notifications.models import (
    Notification,
    NotificationAttemptEventType,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
    NotificationOutboxStatus,
)
from app.modules.notifications.service import NotificationService
from app.modules.users.models import User, UserRole


def _worker_settings(
    *,
    delivery_enabled: bool = True,
    supports_idempotency: bool = False,
) -> Settings:
    return Settings(
        APP_ENV="testing",
        NOTIFICATION_EMAIL_PROVIDER="fake",
        NOTIFICATION_FAKE_EMAIL_ENABLED=True,
        NOTIFICATION_EMAIL_DELIVERY_ENABLED=delivery_enabled,
        NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=False,
        NOTIFICATION_EMAIL_SUPPORTS_IDEMPOTENCY=supports_idempotency,
        _env_file=None,
    )


async def _cleanup_users(user_ids: list[uuid.UUID]) -> None:
    if not user_ids:
        return
    async with async_session_factory() as session:
        async with session.begin():
            notif_ids = list(
                (
                    await session.execute(
                        select(Notification.id).where(
                            Notification.recipient_user_id.in_(user_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            if notif_ids:
                await session.execute(
                    text(
                        "ALTER TABLE notification_delivery_attempts DISABLE TRIGGER trg_notification_delivery_attempts_no_delete"
                    )
                )
                try:
                    await session.execute(
                        delete(NotificationDeliveryAttempt).where(
                            NotificationDeliveryAttempt.notification_id.in_(notif_ids)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE notification_delivery_attempts ENABLE TRIGGER trg_notification_delivery_attempts_no_delete"
                        )
                    )
                await session.execute(
                    delete(NotificationDelivery).where(
                        NotificationDelivery.notification_id.in_(notif_ids)
                    )
                )
                await session.execute(
                    delete(NotificationOutboxEvent).where(
                        NotificationOutboxEvent.notification_id.in_(notif_ids)
                    )
                )
                await session.execute(
                    delete(Notification).where(Notification.id.in_(notif_ids))
                )
            await session.execute(delete(User).where(User.id.in_(user_ids)))


async def _get_email_delivery(notification_id: uuid.UUID) -> NotificationDelivery:
    async with async_session_factory() as session:
        d = (
            await session.execute(
                select(NotificationDelivery).where(
                    NotificationDelivery.notification_id == notification_id,
                    NotificationDelivery.channel == NotificationChannel.EMAIL,
                )
            )
        ).scalar_one()
        return d


async def _get_attempts(delivery_id: uuid.UUID) -> list[NotificationDeliveryAttempt]:
    async with async_session_factory() as session:
        return list(
            (
                await session.execute(
                    select(NotificationDeliveryAttempt)
                    .where(NotificationDeliveryAttempt.delivery_id == delivery_id)
                    .order_by(
                        NotificationDeliveryAttempt.attempt_number.asc(),
                        NotificationDeliveryAttempt.created_at.asc(),
                    )
                )
            )
            .scalars()
            .all()
        )


async def _drain_existing_email_queue() -> None:
    """Drain any pre-existing pending/due email deliveries from earlier test suites."""
    drain_worker = EmailDeliveryWorker(
        provider=FakeEmailProvider(), settings_obj=_worker_settings()
    )
    while True:
        rep = await drain_worker.run_once(batch_size=200)
        if rep.claimed == 0 and rep.dead_lettered == 0 and rep.uncertain_manual_review == 0:
            break


@pytest.mark.asyncio
async def test_email_worker_claiming_outcomes_retries_and_concurrency() -> None:
    await _drain_existing_email_queue()
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u = User(
                    email=f"ew-main-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                u_inact = User(
                    email=f"ew-inact-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=False,
                )
                session.add_all([u, u_inact])
                await session.flush()
                user_ids.extend([u.id, u_inact.id])

                svc = NotificationService(session)
                r_sent = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-sent:{uuid.uuid4()}",
                    context={"amount_display": "INR 100.00"},
                )
                r_perm = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-perm:{uuid.uuid4()}",
                    context={"amount_display": "INR 200.00"},
                )
                r_trans = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-trans:{uuid.uuid4()}",
                    context={"amount_display": "INR 300.00"},
                )
                r_unc = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-unc:{uuid.uuid4()}",
                    context={"amount_display": "INR 400.00"},
                )
                r_inact = await svc.enqueue_in_tx(
                    recipient_user_id=u_inact.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-inact:{uuid.uuid4()}",
                    context={"amount_display": "INR 500.00"},
                )
                assert all(
                    r.notification_id is not None
                    for r in (r_sent, r_perm, r_trans, r_unc, r_inact)
                )

        # Dry-run leaves DB untouched
        fake = FakeEmailProvider(supports_idempotency=False)
        worker = EmailDeliveryWorker(provider=fake, settings_obj=_worker_settings())
        dry_rep = await worker.run_once(batch_size=50, dry_run=True)
        assert dry_rep.dry_run is True
        assert dry_rep.eligible_found >= 5
        assert fake.captured_messages == []

        # Process first 4 with deterministic outcomes + 5th inactive user (no provider call)
        fake.set_next_outcomes(
            ["sent", "permanent_failure", "transient_failure", "uncertain"]
        )
        rep = await worker.run_once(batch_size=50)
        assert rep.sent >= 1
        assert rep.dead_lettered >= 2  # permanent_failure + inactive user
        assert rep.failed_retry_scheduled >= 1
        assert rep.uncertain_manual_review >= 1
        assert 5.0 <= compute_email_backoff_seconds(1) <= 300.0

        d_sent = await _get_email_delivery(r_sent.notification_id)  # type: ignore[arg-type]
        d_perm = await _get_email_delivery(r_perm.notification_id)  # type: ignore[arg-type]
        d_trans = await _get_email_delivery(r_trans.notification_id)  # type: ignore[arg-type]
        d_unc = await _get_email_delivery(r_unc.notification_id)  # type: ignore[arg-type]
        d_inact = await _get_email_delivery(r_inact.notification_id)  # type: ignore[arg-type]

        assert d_sent.status == NotificationDeliveryStatus.SENT
        assert d_sent.provider_message_id is not None
        assert d_perm.status == NotificationDeliveryStatus.DEAD_LETTER
        assert d_trans.status == NotificationDeliveryStatus.FAILED
        assert d_trans.attempt_count == 1
        assert d_unc.status == NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW
        assert d_inact.status == NotificationDeliveryStatus.DEAD_LETTER

        # Verify immutable attempt history (INITIATED + terminal event)
        att_sent = await _get_attempts(d_sent.id)
        assert [a.event_type for a in att_sent] == [
            NotificationAttemptEventType.INITIATED,
            NotificationAttemptEventType.SUCCEEDED,
        ]
        att_unc = await _get_attempts(d_unc.id)
        assert [a.event_type for a in att_unc] == [
            NotificationAttemptEventType.INITIATED,
            NotificationAttemptEventType.UNCERTAIN,
        ]

        # Future retry is NOT claimed until due
        rep_future = await worker.run_once(batch_size=50)
        assert rep_future.claimed == 0

        # Exhaust transient retries to attempt 6 -> DEAD_LETTER
        for _ in range(5):
            async with async_session_factory() as session:
                async with session.begin():
                    row = await session.get(NotificationDelivery, d_trans.id)
                    assert row is not None
                    row.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            fake.set_next_outcomes(["transient_failure"])
            await worker.run_once(batch_size=50)

        d_trans_final = await _get_email_delivery(r_trans.notification_id)  # type: ignore[arg-type]
        assert d_trans_final.status == NotificationDeliveryStatus.DEAD_LETTER
        assert d_trans_final.attempt_count == 6

        # Concurrent SKIP LOCKED workers claim distinct deliveries
        async with async_session_factory() as session:
            async with session.begin():
                svc = NotificationService(session)
                rc1 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-c1:{uuid.uuid4()}",
                    context={"amount_display": "INR 10.00"},
                )
                rc2 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-c2:{uuid.uuid4()}",
                    context={"amount_display": "INR 20.00"},
                )

        fake.clear()
        w1 = EmailDeliveryWorker(provider=fake, settings_obj=_worker_settings())
        w2 = EmailDeliveryWorker(provider=fake, settings_obj=_worker_settings())
        ra, rb = await asyncio.gather(
            w1.run_once(batch_size=1),
            w2.run_once(batch_size=1),
        )
        assert ra.sent + rb.sent == 2
        assert len({m.delivery_id for m in fake.captured_messages}) == 2
        assert rc1.notification_id != rc2.notification_id
    finally:
        await _cleanup_users(user_ids)


@pytest.mark.asyncio
async def test_email_worker_expired_lease_recovery_idempotency_and_fencing() -> None:
    await _drain_existing_email_queue()
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u = User(
                    email=f"ew-rec-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(u)
                await session.flush()
                user_ids.append(u.id)

                svc = NotificationService(session)
                r_no_idem = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-noidem:{uuid.uuid4()}",
                    context={"amount_display": "INR 50.00"},
                )
                r_idem = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-idem:{uuid.uuid4()}",
                    context={"amount_display": "INR 60.00"},
                )
                r_stale = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-stale:{uuid.uuid4()}",
                    context={"amount_display": "INR 70.00"},
                )

        # 1. Crash after send before Tx2 on non-idempotent provider -> expired PROCESSING
        fake_no_idem = FakeEmailProvider(supports_idempotency=False)
        w_no_idem = EmailDeliveryWorker(
            provider=fake_no_idem, settings_obj=_worker_settings(supports_idempotency=False)
        )
        # Force only r_no_idem to be processed by marking others FAILED in future temporarily
        d_idem = await _get_email_delivery(r_idem.notification_id)  # type: ignore[arg-type]
        d_stale = await _get_email_delivery(r_stale.notification_id)  # type: ignore[arg-type]
        async with async_session_factory() as session:
            async with session.begin():
                for did in (d_idem.id, d_stale.id):
                    row = await session.get(NotificationDelivery, did)
                    assert row is not None
                    row.status = NotificationDeliveryStatus.FAILED
                    row.next_retry_at = datetime.now(timezone.utc) + timedelta(hours=1)

        with pytest.raises(RuntimeError, match="Simulated worker crash"):
            await w_no_idem.run_once(batch_size=50, simulate_crash_after_send=True)

        d_no_idem = await _get_email_delivery(r_no_idem.notification_id)  # type: ignore[arg-type]
        async with async_session_factory() as session:
            async with session.begin():
                row = await session.get(NotificationDelivery, d_no_idem.id)
                assert row is not None
                assert row.status == NotificationDeliveryStatus.PROCESSING
                row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)

        # Recovery without idempotency MUST route to UNCERTAIN_MANUAL_REVIEW without resending!
        fake_no_idem.clear()
        rep_rec_no = await w_no_idem.run_once(batch_size=50)
        assert rep_rec_no.uncertain_manual_review == 1
        assert fake_no_idem.captured_messages == []
        d_no_idem_after = await _get_email_delivery(r_no_idem.notification_id)  # type: ignore[arg-type]
        assert d_no_idem_after.status == NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW

        # 2. Idempotent provider safely retries expired PROCESSING with same idempotency_key
        async with async_session_factory() as session:
            async with session.begin():
                row = await session.get(NotificationDelivery, d_idem.id)
                assert row is not None
                row.status = NotificationDeliveryStatus.PENDING
                row.next_retry_at = datetime.now(timezone.utc)

        fake_idem = FakeEmailProvider(supports_idempotency=True)
        w_idem = EmailDeliveryWorker(
            provider=fake_idem, settings_obj=_worker_settings(supports_idempotency=True)
        )
        with pytest.raises(RuntimeError, match="Simulated worker crash"):
            await w_idem.run_once(batch_size=50, simulate_crash_after_send=True)

        async with async_session_factory() as session:
            async with session.begin():
                row = await session.get(NotificationDelivery, d_idem.id)
                assert row is not None
                row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)

        rep_rec_yes = await w_idem.run_once(batch_size=50)
        assert rep_rec_yes.sent == 1
        assert len(fake_idem.captured_messages) == 2
        assert (
            fake_idem.captured_messages[0].idempotency_key
            == fake_idem.captured_messages[1].idempotency_key
            == f"notif-email:{d_idem.id}"
        )

        # 3. Stale lease fencing: slow worker expires during send -> aborted without overwriting
        async with async_session_factory() as session:
            async with session.begin():
                row = await session.get(NotificationDelivery, d_stale.id)
                assert row is not None
                row.status = NotificationDeliveryStatus.PENDING
                row.next_retry_at = datetime.now(timezone.utc)

        class _SlowExpiringProvider:
            provider_name = "fake"
            supports_idempotency = True

            async def send_email(self, request: EmailSendRequest) -> EmailSendResult:
                async with async_session_factory() as s2:
                    async with s2.begin():
                        r = await s2.get(NotificationDelivery, request.delivery_id)
                        assert r is not None
                        r.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
                return EmailSendResult(
                    outcome="sent",
                    provider_name="fake",
                    provider_message_id="slow-msg",
                    supports_idempotency=True,
                )

        rep_stale = await EmailDeliveryWorker(
            provider=_SlowExpiringProvider(),
            settings_obj=_worker_settings(supports_idempotency=True),
        ).run_once(batch_size=50)
        assert rep_stale.stale_lease_aborted == 1
        assert rep_stale.sent == 0
    finally:
        await _cleanup_users(user_ids)


@pytest.mark.asyncio
async def test_email_worker_kill_switch_before_and_after_claim_and_cli() -> None:
    await _drain_existing_email_queue()
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u = User(
                    email=f"ew-ks-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(u)
                await session.flush()
                user_ids.append(u.id)

                svc = NotificationService(session)
                r1 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-ks1:{uuid.uuid4()}",
                    context={"amount_display": "INR 80.00"},
                )
                r2 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"ew-ks2:{uuid.uuid4()}",
                    context={"amount_display": "INR 90.00"},
                )

        # 1. Kill switch OFF before claim -> marks SKIPPED, zero attempts, IN_APP/outbox untouched
        d2 = await _get_email_delivery(r2.notification_id)  # type: ignore[arg-type]
        async with async_session_factory() as session:
            async with session.begin():
                row2 = await session.get(NotificationDelivery, d2.id)
                assert row2 is not None
                row2.status = NotificationDeliveryStatus.FAILED
                row2.next_retry_at = datetime.now(timezone.utc) + timedelta(hours=1)

        fake = FakeEmailProvider()
        rep_off = await EmailDeliveryWorker(
            provider=fake, settings_obj=_worker_settings(delivery_enabled=False)
        ).run_once(batch_size=50)
        assert rep_off.skipped >= 1
        assert fake.captured_messages == []

        d1 = await _get_email_delivery(r1.notification_id)  # type: ignore[arg-type]
        assert d1.status == NotificationDeliveryStatus.SKIPPED
        assert await _get_attempts(d1.id) == []

        async with async_session_factory() as session:
            in_app = (
                await session.execute(
                    select(NotificationDelivery).where(
                        NotificationDelivery.notification_id == r1.notification_id,
                        NotificationDelivery.channel == NotificationChannel.IN_APP,
                    )
                )
            ).scalar_one()
            assert in_app.status == NotificationDeliveryStatus.SENT
            outbox = (
                await session.execute(
                    select(NotificationOutboxEvent).where(
                        NotificationOutboxEvent.notification_id == r1.notification_id
                    )
                )
            ).scalar_one()
            assert outbox.status == NotificationOutboxStatus.PENDING

        # 2. Kill switch toggled OFF *after* claim before provider call
        async with async_session_factory() as session:
            async with session.begin():
                row2 = await session.get(NotificationDelivery, d2.id)
                assert row2 is not None
                row2.status = NotificationDeliveryStatus.PENDING
                row2.next_retry_at = datetime.now(timezone.utc)

        cfg_toggle = _worker_settings(delivery_enabled=True)

        class _ToggleKillSwitchProvider:
            provider_name = "fake"
            supports_idempotency = False

            async def send_email(self, request: EmailSendRequest) -> EmailSendResult:
                raise AssertionError("Provider must not be called after kill switch flip")

        # Flip kill switch via readonly lookup hook? Better: subclass worker or flip in _build_request_readonly
        w_toggle = EmailDeliveryWorker(
            provider=_ToggleKillSwitchProvider(), settings_obj=cfg_toggle
        )
        orig_build = w_toggle._build_request_readonly

        async def _flip_during_build(item):
            res = await orig_build(item)
            cfg_toggle.NOTIFICATION_EMAIL_DELIVERY_ENABLED = False
            return res

        w_toggle._build_request_readonly = _flip_during_build  # type: ignore[method-assign]
        rep_post_claim = await w_toggle.run_once(batch_size=50)
        assert rep_post_claim.skipped == 1
        d2_after = await _get_email_delivery(r2.notification_id)  # type: ignore[arg-type]
        assert d2_after.status == NotificationDeliveryStatus.SKIPPED
    finally:
        await _cleanup_users(user_ids)


def test_email_worker_cli_once_dry_run(capsys: pytest.CaptureFixture[str]) -> None:
    rc = email_worker_cli_main(["--once", "--dry-run", "--batch-size", "10"])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert rc == 0
    assert '"dry_run": true' in out
