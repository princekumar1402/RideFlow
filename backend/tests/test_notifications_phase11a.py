"""
RideFlow — M11 Checkpoint 11A Focused Tests:
Settings, Models, Constraints, Migration, Templates & Sanitization
"""

from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import delete, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core.config import Settings
from app.database.session import async_session_factory
from app.modules.notifications.models import (
    Notification,
    NotificationAttemptEventType,
    NotificationCategory,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
    NotificationOutboxStatus,
    NotificationPreference,
    NotificationPriority,
)
from app.modules.notifications.templates import (
    format_paise,
    is_preference_locked,
    render_notification,
    sanitize_notification_data,
)
from app.modules.users.models import User, UserRole


def test_notification_settings_defaults_and_prod_guards() -> None:
    dev_cfg = Settings(APP_ENV="development", _env_file=None)
    assert dev_cfg.NOTIFICATION_EMAIL_PROVIDER == "fake"
    assert dev_cfg.NOTIFICATION_FAKE_EMAIL_ENABLED is True
    assert dev_cfg.NOTIFICATION_EMAIL_SUPPORTS_IDEMPOTENCY is False
    assert dev_cfg.NOTIFICATION_FINANCIAL_AUDIT_RETENTION_DAYS == 2555
    assert dev_cfg.NOTIFICATION_RETENTION_DAYS == 90

    prod_cfg = Settings(
        APP_ENV="production",
        DEBUG=False,
        SECRET_KEY="a-very-strong-production-secret-key-for-tests",
        DATABASE_URL="postgresql+asyncpg://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
        DATABASE_URL_SYNC="postgresql://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
        PAYMENT_PROVIDER="razorpay",
        RAZORPAY_KEY_ID="rzp_test_123",
        RAZORPAY_KEY_SECRET="rzp_secret_123",
        RAZORPAY_WEBHOOK_SECRET="rzp_whsec_123",
        _env_file=None,
    )
    assert prod_cfg.NOTIFICATION_EMAIL_PROVIDER == "disabled"
    assert prod_cfg.NOTIFICATION_FAKE_EMAIL_ENABLED is False

    with pytest.raises(ValueError, match="NOTIFICATION_FAKE_EMAIL_ENABLED"):
        Settings(
            APP_ENV="production",
            DEBUG=False,
            SECRET_KEY="a-very-strong-production-secret-key-for-tests",
            DATABASE_URL="postgresql+asyncpg://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
            DATABASE_URL_SYNC="postgresql://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
            PAYMENT_PROVIDER="razorpay",
            RAZORPAY_KEY_ID="rzp_test_123",
            RAZORPAY_KEY_SECRET="rzp_secret_123",
            RAZORPAY_WEBHOOK_SECRET="rzp_whsec_123",
            NOTIFICATION_FAKE_EMAIL_ENABLED=True,
            _env_file=None,
        )

    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_PROVIDER"):
        Settings(
            APP_ENV="staging",
            DEBUG=False,
            SECRET_KEY="a-very-strong-staging-secret-key-for-tests",
            DATABASE_URL="postgresql+asyncpg://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
            DATABASE_URL_SYNC="postgresql://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
            PAYMENT_PROVIDER="razorpay",
            RAZORPAY_KEY_ID="rzp_test_123",
            RAZORPAY_KEY_SECRET="rzp_secret_123",
            RAZORPAY_WEBHOOK_SECRET="rzp_whsec_123",
            NOTIFICATION_EMAIL_PROVIDER="fake",
            NOTIFICATION_FAKE_EMAIL_ENABLED=False,
            _env_file=None,
        )

    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_BASE_URL"):
        Settings(
            APP_ENV="production",
            DEBUG=False,
            SECRET_KEY="a-very-strong-production-secret-key-for-tests",
            DATABASE_URL="postgresql+asyncpg://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
            DATABASE_URL_SYNC="postgresql://rideflow_user:real-strong-db-pw@localhost:5436/rideflow",
            PAYMENT_PROVIDER="razorpay",
            RAZORPAY_KEY_ID="rzp_test_123",
            RAZORPAY_KEY_SECRET="rzp_secret_123",
            RAZORPAY_WEBHOOK_SECRET="rzp_whsec_123",
            NOTIFICATION_EMAIL_PROVIDER="http",
            _env_file=None,
        )

    with pytest.raises(ValueError, match="NOTIFICATION_EMAIL_RETRY_MAX_SECONDS"):
        Settings(
            APP_ENV="development",
            NOTIFICATION_EMAIL_RETRY_BASE_SECONDS=120,
            NOTIFICATION_EMAIL_RETRY_MAX_SECONDS=60,
            _env_file=None,
        )


def test_notification_templates_sanitization_and_mandatory_policy() -> None:
    assert format_paise(12550) == "INR 125.50"
    assert format_paise(None) == "N/A"

    spec, title, body, data = render_notification(
        "trip.completed",
        {
            "trip_id": "t-123",
            "fare_display": "INR 200.00",
            "email": "secret@example.com",
            "phone_number": "+919999999999",
            "razorpay_signature": "sig_123",
            "nested": {"api_key": "k_123", "safe": "ok"},
        },
    )
    assert spec.category == NotificationCategory.TRIP
    assert spec.is_mandatory is True
    assert title == "Trip completed"
    assert "INR 200.00" in body
    assert data == {"trip_id": "t-123", "fare_display": "INR 200.00", "nested": {"safe": "ok"}}

    sanitized = sanitize_notification_data({"password": "pw", "ticket": "t", "amount_paise": 5000})
    assert sanitized == {"amount_paise": 5000}

    assert is_preference_locked(NotificationCategory.TRIP, NotificationChannel.IN_APP) is True
    assert is_preference_locked(NotificationCategory.ADMIN_ALERT, NotificationChannel.EMAIL) is True
    assert is_preference_locked(NotificationCategory.DISPATCH, NotificationChannel.EMAIL) is False


@pytest.mark.asyncio
async def test_notification_models_constraints_and_restrict_fks() -> None:
    user_id: uuid.UUID | None = None
    notif_id: uuid.UUID | None = None
    delivery_id: uuid.UUID | None = None
    attempt_ids: list[uuid.UUID] = []

    try:
        async with async_session_factory() as session:
            async with session.begin():
                user = User(
                    email=f"notif11a-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(user)
                await session.flush()
                user_id = user.id

                notif = Notification(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    category=NotificationCategory.PAYMENT,
                    priority=NotificationPriority.NORMAL,
                    is_mandatory=True,
                    title="Payment confirmed",
                    body="Payment of INR 200.00 was captured successfully.",
                    data={"amount_paise": 20000},
                    source_entity_type="payment",
                    source_entity_id=str(uuid.uuid4()),
                    idempotency_key=f"payment.succeeded:{uuid.uuid4()}",
                )
                session.add(notif)
                await session.flush()
                notif_id = notif.id

                outbox = NotificationOutboxEvent(
                    notification_id=notif.id,
                    recipient_user_id=user.id,
                    channel_name=f"user:notifications:{user.id}",
                    payload={"notification_id": str(notif.id), "event_type": "payment.succeeded"},
                    status=NotificationOutboxStatus.PENDING,
                )
                delivery = NotificationDelivery(
                    notification_id=notif.id,
                    channel=NotificationChannel.EMAIL,
                    status=NotificationDeliveryStatus.PENDING,
                    next_retry_at=datetime.now(timezone.utc),
                    provider_name="fake",
                )
                pref = NotificationPreference(
                    user_id=user.id,
                    category=NotificationCategory.TRIP,
                    channel=NotificationChannel.EMAIL,
                    enabled=True,
                )
                session.add_all([outbox, delivery, pref])
                await session.flush()
                delivery_id = delivery.id

                lease = uuid.uuid4()
                a_init = NotificationDeliveryAttempt(
                    delivery_id=delivery.id,
                    notification_id=notif.id,
                    notification_category=NotificationCategory.PAYMENT,
                    attempt_number=1,
                    event_type=NotificationAttemptEventType.INITIATED,
                    lease_token=lease,
                    provider_name="fake",
                )
                a_succ = NotificationDeliveryAttempt(
                    delivery_id=delivery.id,
                    notification_id=notif.id,
                    notification_category=NotificationCategory.PAYMENT,
                    attempt_number=1,
                    event_type=NotificationAttemptEventType.SUCCEEDED,
                    lease_token=lease,
                    provider_name="fake",
                    provider_message_id="fake-msg-1",
                )
                session.add_all([a_init, a_succ])
                await session.flush()
                attempt_ids.extend([a_init.id, a_succ.id])

        # Verify unique idempotency constraint on (recipient_user_id, idempotency_key)
        async with async_session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    orig = await session.get(Notification, notif_id)
                    assert orig is not None
                    session.add(
                        Notification(
                            recipient_user_id=orig.recipient_user_id,
                            recipient_role=UserRole.PASSENGER,
                            event_type="payment.succeeded",
                            category=NotificationCategory.PAYMENT,
                            title="Dup",
                            body="Dup",
                            idempotency_key=orig.idempotency_key,
                        )
                    )

        # Verify unique (delivery_id, attempt_number, event_type)
        async with async_session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    assert delivery_id is not None and notif_id is not None
                    session.add(
                        NotificationDeliveryAttempt(
                            delivery_id=delivery_id,
                            notification_id=notif_id,
                            notification_category=NotificationCategory.PAYMENT,
                            attempt_number=1,
                            event_type=NotificationAttemptEventType.SUCCEEDED,
                            lease_token=uuid.uuid4(),
                            provider_name="fake",
                        )
                    )

        # Verify ON DELETE RESTRICT prevents deleting NotificationDelivery before attempts
        async with async_session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    await session.execute(
                        delete(NotificationDelivery).where(
                            NotificationDelivery.id == delivery_id
                        )
                    )

        # Verify ON DELETE RESTRICT prevents deleting Notification before deliveries
        async with async_session_factory() as session:
            with pytest.raises(IntegrityError):
                async with session.begin():
                    await session.execute(
                        delete(Notification).where(Notification.id == notif_id)
                    )
    finally:
        # Bottom-up cleanup honoring ON DELETE RESTRICT and immutability trigger
        async with async_session_factory() as session:
            async with session.begin():
                if attempt_ids:
                    await session.execute(
                        text(
                            "ALTER TABLE notification_delivery_attempts DISABLE TRIGGER trg_notification_delivery_attempts_no_delete"
                        )
                    )
                    try:
                        await session.execute(
                            delete(NotificationDeliveryAttempt).where(
                                NotificationDeliveryAttempt.id.in_(attempt_ids)
                            )
                        )
                    finally:
                        await session.execute(
                            text(
                                "ALTER TABLE notification_delivery_attempts ENABLE TRIGGER trg_notification_delivery_attempts_no_delete"
                            )
                        )
                if delivery_id is not None:
                    await session.execute(
                        delete(NotificationDelivery).where(
                            NotificationDelivery.id == delivery_id
                        )
                    )
                if notif_id is not None:
                    await session.execute(
                        delete(NotificationOutboxEvent).where(
                            NotificationOutboxEvent.notification_id == notif_id
                        )
                    )
                    await session.execute(
                        delete(Notification).where(Notification.id == notif_id)
                    )
                if user_id is not None:
                    await session.execute(
                        delete(NotificationPreference).where(
                            NotificationPreference.user_id == user_id
                        )
                    )
                    await session.execute(delete(User).where(User.id == user_id))


@pytest.mark.asyncio
async def test_delivery_attempt_immutability_and_retention_purge_guards() -> None:
    user_id: uuid.UUID | None = None
    notif_ids: list[uuid.UUID] = []
    delivery_ids: list[uuid.UUID] = []
    attempt_ids: list[uuid.UUID] = []

    now = datetime.now(timezone.utc)
    expired_std_ts = now - timedelta(days=95)
    recent_fin_ts = now - timedelta(days=30)
    old_admin_ts = now - timedelta(days=2600)

    try:
        async with async_session_factory() as session:
            async with session.begin():
                user = User(
                    email=f"immut11a1-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.ADMIN,
                    is_active=True,
                )
                session.add(user)
                await session.flush()
                user_id = user.id

                # 1. Expired standard trip notification (eligible for authorized purge)
                n_std = Notification(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.ADMIN,
                    event_type="trip.completed",
                    category=NotificationCategory.TRIP,
                    title="Trip completed",
                    body="Trip done",
                    idempotency_key=f"trip.completed:{uuid.uuid4()}",
                    read_at=expired_std_ts,
                )
                # 2. Recent financial payment notification (protected for 2555 days)
                n_fin = Notification(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.ADMIN,
                    event_type="payment.succeeded",
                    category=NotificationCategory.PAYMENT,
                    title="Payment confirmed",
                    body="Paid",
                    idempotency_key=f"payment.succeeded:{uuid.uuid4()}",
                    read_at=recent_fin_ts,
                )
                # 3. Old unread admin alert (protected while unread)
                n_adm = Notification(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.ADMIN,
                    event_type="alert.reconciliation_discrepancy",
                    category=NotificationCategory.ADMIN_ALERT,
                    title="Admin Alert",
                    body="Discrepancy",
                    idempotency_key=f"alert.disc:{uuid.uuid4()}",
                    read_at=None,
                )
                session.add_all([n_std, n_fin, n_adm])
                await session.flush()
                notif_ids.extend([n_std.id, n_fin.id, n_adm.id])

                for n in (n_std, n_fin, n_adm):
                    session.add(
                        NotificationOutboxEvent(
                            notification_id=n.id,
                            recipient_user_id=user.id,
                            channel_name=f"user:notifications:{user.id}",
                            payload={"notification_id": str(n.id)},
                            status=NotificationOutboxStatus.PUBLISHED,
                            published_at=now,
                        )
                    )

                d_std = NotificationDelivery(
                    notification_id=n_std.id,
                    channel=NotificationChannel.EMAIL,
                    status=NotificationDeliveryStatus.SENT,
                    sent_at=expired_std_ts,
                )
                d_fin = NotificationDelivery(
                    notification_id=n_fin.id,
                    channel=NotificationChannel.EMAIL,
                    status=NotificationDeliveryStatus.SENT,
                    sent_at=recent_fin_ts,
                )
                d_adm = NotificationDelivery(
                    notification_id=n_adm.id,
                    channel=NotificationChannel.EMAIL,
                    status=NotificationDeliveryStatus.SENT,
                    sent_at=old_admin_ts,
                )
                session.add_all([d_std, d_fin, d_adm])
                await session.flush()
                delivery_ids.extend([d_std.id, d_fin.id, d_adm.id])

                a_std = NotificationDeliveryAttempt(
                    delivery_id=d_std.id,
                    notification_id=n_std.id,
                    notification_category=NotificationCategory.TRIP,
                    attempt_number=1,
                    event_type=NotificationAttemptEventType.SUCCEEDED,
                    lease_token=uuid.uuid4(),
                    provider_name="fake",
                    created_at=expired_std_ts,
                )
                a_fin = NotificationDeliveryAttempt(
                    delivery_id=d_fin.id,
                    notification_id=n_fin.id,
                    notification_category=NotificationCategory.PAYMENT,
                    attempt_number=1,
                    event_type=NotificationAttemptEventType.SUCCEEDED,
                    lease_token=uuid.uuid4(),
                    provider_name="fake",
                    created_at=recent_fin_ts,
                )
                a_adm = NotificationDeliveryAttempt(
                    delivery_id=d_adm.id,
                    notification_id=n_adm.id,
                    notification_category=NotificationCategory.ADMIN_ALERT,
                    attempt_number=1,
                    event_type=NotificationAttemptEventType.SUCCEEDED,
                    lease_token=uuid.uuid4(),
                    provider_name="fake",
                    created_at=old_admin_ts,
                )
                session.add_all([a_std, a_fin, a_adm])
                await session.flush()
                attempt_ids.extend([a_std.id, a_fin.id, a_adm.id])

        # 1. UPDATE is unconditionally rejected
        async with async_session_factory() as session:
            with pytest.raises(DBAPIError, match="UPDATE is prohibited"):
                async with session.begin():
                    await session.execute(
                        update(NotificationDeliveryAttempt)
                        .where(NotificationDeliveryAttempt.id == a_std.id)
                        .values(provider_name="tampered")
                    )

        # 2. Direct DELETE without purge authorization is rejected
        async with async_session_factory() as session:
            with pytest.raises(DBAPIError, match="direct DELETE is prohibited"):
                async with session.begin():
                    await session.execute(
                        delete(NotificationDeliveryAttempt).where(
                            NotificationDeliveryAttempt.id == a_std.id
                        )
                    )

        # 3. Even with local GUC set, financial & unread admin_alert deletions are rejected by trigger
        async with async_session_factory() as session:
            with pytest.raises(DBAPIError, match="2555-day retention"):
                async with session.begin():
                    await session.execute(
                        text("SELECT set_config('rideflow.notif_purge_txid', txid_current()::text, true)")
                    )
                    await session.execute(
                        delete(NotificationDeliveryAttempt).where(
                            NotificationDeliveryAttempt.id == a_fin.id
                        )
                    )

        async with async_session_factory() as session:
            with pytest.raises(DBAPIError, match="unread admin_alert"):
                async with session.begin():
                    await session.execute(
                        text("SELECT set_config('rideflow.notif_purge_txid', txid_current()::text, true)")
                    )
                    await session.execute(
                        delete(NotificationDeliveryAttempt).where(
                            NotificationDeliveryAttempt.id == a_adm.id
                        )
                    )

        # 4. Authorized SECURITY DEFINER purge deletes ONLY expired standard attempt
        async with async_session_factory() as session:
            async with session.begin():
                deleted_count = (
                    await session.execute(
                        text("SELECT purge_expired_notification_delivery_attempts(90, 2555, 1000)")
                    )
                ).scalar_one()
                assert deleted_count >= 1

                remaining_std = await session.get(NotificationDeliveryAttempt, a_std.id)
                remaining_fin = await session.get(NotificationDeliveryAttempt, a_fin.id)
                remaining_adm = await session.get(NotificationDeliveryAttempt, a_adm.id)
                assert remaining_std is None
                assert remaining_fin is not None
                assert remaining_adm is not None
    finally:
        async with async_session_factory() as session:
            async with session.begin():
                if attempt_ids:
                    await session.execute(
                        text(
                            "ALTER TABLE notification_delivery_attempts DISABLE TRIGGER trg_notification_delivery_attempts_no_delete"
                        )
                    )
                    try:
                        await session.execute(
                            delete(NotificationDeliveryAttempt).where(
                                NotificationDeliveryAttempt.id.in_(attempt_ids)
                            )
                        )
                    finally:
                        await session.execute(
                            text(
                                "ALTER TABLE notification_delivery_attempts ENABLE TRIGGER trg_notification_delivery_attempts_no_delete"
                            )
                        )
                if delivery_ids:
                    await session.execute(
                        delete(NotificationDelivery).where(
                            NotificationDelivery.id.in_(delivery_ids)
                        )
                    )
                if notif_ids:
                    await session.execute(
                        delete(NotificationOutboxEvent).where(
                            NotificationOutboxEvent.notification_id.in_(notif_ids)
                        )
                    )
                    await session.execute(
                        delete(Notification).where(Notification.id.in_(notif_ids))
                    )
                if user_id is not None:
                    await session.execute(delete(User).where(User.id == user_id))
