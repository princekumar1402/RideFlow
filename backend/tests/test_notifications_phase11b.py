"""
RideFlow — M11 Checkpoint 11B Focused Tests:
NotificationService, NotificationRepository, Transactional Outbox & Preferences
"""

import uuid

import pytest
from sqlalchemy import delete, func, select

from app.database.session import async_session_factory
from app.modules.notifications.models import (
    Notification,
    NotificationCategory,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
    NotificationOutboxStatus,
    NotificationPreference,
)
from app.modules.notifications.repository import NotificationRepository
from app.modules.notifications.schemas import (
    NotificationPreferencesUpdateRequest,
    NotificationPreferenceUpdateItem,
)
from app.modules.notifications.service import (
    NotificationNotFoundError,
    NotificationPreferenceLockedError,
    NotificationService,
    NotificationTemplateError,
    NotificationValidationError,
)
from app.modules.users.models import User, UserRole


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
            await session.execute(
                delete(NotificationPreference).where(
                    NotificationPreference.user_id.in_(user_ids)
                )
            )
            await session.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.mark.asyncio
async def test_enqueue_in_tx_atomic_idempotent_rollback_and_sanitization() -> None:
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u = User(
                    email=f"p11b-u1-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(u)
                await session.flush()
                user_ids.append(u.id)

                svc = NotificationService(session)
                res1 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="trip.completed",
                    idempotency_key="trip.completed:t-1",
                    context={
                        "trip_id": "t-1",
                        "fare_display": "INR 250.00",
                        "email": "private@example.com",
                        "razorpay_signature": "sig_secret",
                    },
                    source_entity_type="trip",
                    source_entity_id="t-1",
                )
                assert res1.created is True
                assert res1.notification_id is not None
                assert res1.outbox_event_id is not None
                assert NotificationChannel.IN_APP in res1.channels_queued
                assert NotificationChannel.EMAIL in res1.channels_queued

                # Duplicate idempotency key inside same/subsequent tx
                res_dup = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="trip.completed",
                    idempotency_key="trip.completed:t-1",
                    context={"trip_id": "t-1", "fare_display": "INR 250.00"},
                )
                assert res_dup.created is False
                assert res_dup.notification_id is None

        # Verify persisted atomic rows & sanitized payload
        async with async_session_factory() as session:
            notifs = list(
                (
                    await session.execute(
                        select(Notification).where(Notification.recipient_user_id == u.id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(notifs) == 1
            assert notifs[0].data == {"trip_id": "t-1", "fare_display": "INR 250.00"}

            deliveries = list(
                (
                    await session.execute(
                        select(NotificationDelivery).where(
                            NotificationDelivery.notification_id == notifs[0].id
                        )
                    )
                )
                .scalars()
                .all()
            )
            by_chan = {d.channel: d for d in deliveries}
            assert by_chan[NotificationChannel.IN_APP].status == NotificationDeliveryStatus.SENT
            assert by_chan[NotificationChannel.IN_APP].sent_at is not None
            assert by_chan[NotificationChannel.EMAIL].status == NotificationDeliveryStatus.PENDING

            outbox = (
                await session.execute(
                    select(NotificationOutboxEvent).where(
                        NotificationOutboxEvent.notification_id == notifs[0].id
                    )
                )
            ).scalar_one()
            assert outbox.status == NotificationOutboxStatus.PENDING
            assert outbox.channel_name == f"user:notifications:{u.id}"
            assert "email" not in outbox.payload["data"]
            assert "razorpay_signature" not in outbox.payload["data"]

        # Verify caller domain rollback rolls back notification, deliveries, and outbox
        with pytest.raises(RuntimeError, match="Simulated domain failure"):
            async with async_session_factory() as session:
                async with session.begin():
                    svc = NotificationService(session)
                    await svc.enqueue_in_tx(
                        recipient_user_id=u.id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="ride.requested",
                        idempotency_key="ride.requested:rollback-1",
                        context={"ride_type": "standard"},
                    )
                    raise RuntimeError("Simulated domain failure")

        async with async_session_factory() as session:
            rb_row = await NotificationRepository(session).get_by_recipient_and_idempotency(
                u.id, "ride.requested:rollback-1"
            )
            assert rb_row is None
    finally:
        await _cleanup_users(user_ids)


@pytest.mark.asyncio
async def test_preferences_mandatory_override_and_locked_channels() -> None:
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u = User(
                    email=f"p11b-pref-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.DRIVER,
                    is_active=True,
                )
                session.add(u)
                await session.flush()
                user_ids.append(u.id)

        async with async_session_factory() as session:
            svc = NotificationService(session)
            # Locked channels cannot be disabled
            with pytest.raises(NotificationPreferenceLockedError):
                await svc.update_preferences(
                    current_user=u,
                    payload=NotificationPreferencesUpdateRequest(
                        preferences=[
                            NotificationPreferenceUpdateItem(
                                category=NotificationCategory.TRIP,
                                channel=NotificationChannel.IN_APP,
                                enabled=False,
                            )
                        ]
                    ),
                )
            with pytest.raises(NotificationPreferenceLockedError):
                await svc.update_preferences(
                    current_user=u,
                    payload=NotificationPreferencesUpdateRequest(
                        preferences=[
                            NotificationPreferenceUpdateItem(
                                category=NotificationCategory.ADMIN_ALERT,
                                channel=NotificationChannel.EMAIL,
                                enabled=False,
                            )
                        ]
                    ),
                )

            # Enable optional dispatch email, disable payout optional email
            updated = await svc.update_preferences(
                current_user=u,
                payload=NotificationPreferencesUpdateRequest(
                    preferences=[
                        NotificationPreferenceUpdateItem(
                            category=NotificationCategory.DISPATCH,
                            channel=NotificationChannel.EMAIL,
                            enabled=True,
                        ),
                        NotificationPreferenceUpdateItem(
                            category=NotificationCategory.PAYOUT,
                            channel=NotificationChannel.EMAIL,
                            enabled=False,
                        ),
                    ]
                ),
            )
            assert len(updated) == 2

            fetched = await svc.get_preferences(current_user=u)
            assert len(fetched) == 2

        async with async_session_factory() as session:
            async with session.begin():
                svc = NotificationService(session)
                # Optional dispatch email is now PENDING because user enabled it
                res_opt = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.DRIVER,
                    event_type="dispatch.offer_created",
                    idempotency_key="dispatch:opt-1",
                )
                assert NotificationChannel.EMAIL in res_opt.channels_queued

                # Mandatory payout.paid email STILL queues PENDING despite user disabling PAYOUT/EMAIL
                res_mand = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.DRIVER,
                    event_type="payout.paid",
                    idempotency_key="payout.paid:p-1",
                    context={"amount_display": "INR 500.00"},
                )
                assert NotificationChannel.EMAIL in res_mand.channels_queued

                # Optional earnings.credited in PAYOUT category does NOT queue EMAIL
                res_earn = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.DRIVER,
                    event_type="earnings.credited",
                    idempotency_key="earnings:e-1",
                    context={"amount_display": "INR 180.00"},
                )
                assert NotificationChannel.EMAIL not in res_earn.channels_queued
    finally:
        await _cleanup_users(user_ids)


@pytest.mark.asyncio
async def test_inbox_isolation_read_states_templates_and_admin_fanout() -> None:
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u1 = User(
                    email=f"p11b-iso1-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                u2 = User(
                    email=f"p11b-iso2-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                adm_active = User(
                    email=f"p11b-adm1-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.ADMIN,
                    is_active=True,
                )
                adm_inactive = User(
                    email=f"p11b-adm2-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.ADMIN,
                    is_active=False,
                )
                session.add_all([u1, u2, adm_active, adm_inactive])
                await session.flush()
                user_ids.extend([u1.id, u2.id, adm_active.id, adm_inactive.id])

                svc = NotificationService(session)
                r1 = await svc.enqueue_in_tx(
                    recipient_user_id=u1.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key="ride:1",
                )  # missing ride_type safely renders "N/A"
                await svc.enqueue_in_tx(
                    recipient_user_id=u1.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key="pay:1",
                    context={"amount_display": "INR 100.00"},
                )
                await svc.enqueue_in_tx(
                    recipient_user_id=u2.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key="ride:1",
                    context={"ride_type": "xl"},
                )
                admin_results = await svc.enqueue_for_admins_in_tx(
                    event_type="alert.payout_failed",
                    idempotency_key=f"alert.payout_failed:{uuid.uuid4()}",
                    context={"payout_id": "po-1"},
                )
                assert any(
                    r.recipient_user_id == adm_active.id and r.created for r in admin_results
                )
                assert all(r.recipient_user_id != adm_inactive.id for r in admin_results)

                with pytest.raises(NotificationTemplateError):
                    await svc.enqueue_in_tx(
                        recipient_user_id=u1.id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="unknown.event",
                        idempotency_key="bad:1",
                    )
                with pytest.raises(NotificationValidationError):
                    await svc.enqueue_in_tx(
                        recipient_user_id=u1.id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="ride.requested",
                        idempotency_key="   ",
                    )

        async with async_session_factory() as session:
            svc = NotificationService(session)
            page_u1 = await svc.list_my_notifications(current_user=u1)
            assert page_u1.total == 2
            assert page_u1.unread_count == 2
            assert (await svc.get_unread_count(current_user=u1)).unread_count == 2

            # Cross-user isolation: u2 cannot mark u1's notification read
            assert r1.notification_id is not None
            with pytest.raises(NotificationNotFoundError):
                await svc.mark_as_read(current_user=u2, notification_id=r1.notification_id)

            # u1 marks r1 read -> sets expires_at for TRIP category; idempotent on replay
            marked = await svc.mark_as_read(current_user=u1, notification_id=r1.notification_id)
            assert marked.read_at is not None
            assert marked.expires_at is not None
            marked_again = await svc.mark_as_read(
                current_user=u1, notification_id=r1.notification_id
            )
            assert marked_again.read_at == marked.read_at

            assert (await svc.get_unread_count(current_user=u1)).unread_count == 1
            all_res = await svc.mark_all_read(current_user=u1) if False else await svc.mark_all_as_read(current_user=u1)
            assert all_res.updated_count == 1
            assert (await svc.get_unread_count(current_user=u1)).unread_count == 0
            # u2's unread count untouched
            assert (await svc.get_unread_count(current_user=u2)).unread_count == 1
    finally:
        await _cleanup_users(user_ids)
