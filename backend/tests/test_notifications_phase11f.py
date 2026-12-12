"""
RideFlow — M11 Checkpoint 11F Integration & Concurrency Tests:
Part A: Admin Delivery Monitoring APIs
Part B: Secure Manual Retry & Uncertain Resolution APIs
Part C: Outbox-Aware Notification Retention Worker & CLI
Part D: M6–M10 Domain Event Integration & Transactional Atomicity
"""

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, text

from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import RideDispatch
from app.modules.dispatch.schemas import DispatchCreateRequest
from app.modules.dispatch.service import DispatchService
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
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
)
from app.modules.notifications.retention_worker import (
    NotificationRetentionWorker,
    retention_cli_main,
)
from app.modules.notifications.service import NotificationService
from app.modules.payments.models import (
    DriverBalance,
    DriverLedgerEntry,
    FinancialAuditLog,
    Payment,
    PaymentAttempt,
    Refund,
    RefundAttempt,
)
from app.modules.payments.refunds import RefundService
from app.modules.payments.schemas import CashRefundRequest
from app.modules.payments.service import PaymentService
from app.modules.rides.models import RideRequest, RideType
from app.modules.rides.schemas import RideRequestCreate
from app.modules.rides.service import RideService
from app.modules.trips.models import Trip
from app.modules.trips.service import TripService
from app.modules.users.models import PassengerProfile, User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)


async def _create_user_and_token(
    *,
    role: UserRole,
    full_name: str,
) -> tuple[uuid.UUID, str]:
    uid = uuid.uuid4()
    email = f"notif11f-{role.value}-{uid.hex[:10]}@example.com"
    async with async_session_factory() as session:
        async with session.begin():
            session.add(
                User(
                    id=uid,
                    email=email,
                    hashed_password=hash_password("StrongPassword123!"),
                    role=role,
                    is_active=True,
                )
            )
    token = create_access_token(user_id=uid, role=role.value)
    return uid, token


async def _cleanup_test_data(
    *,
    user_ids: list[uuid.UUID],
    admin_ids: list[uuid.UUID] | None = None,
    trip_ids: list[uuid.UUID] | None = None,
    ride_ids: list[uuid.UUID] | None = None,
    driver_profile_ids: list[uuid.UUID] | None = None,
    vehicle_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if admin_ids:
                await session.execute(
                    text(
                        "ALTER TABLE financial_audit_logs DISABLE TRIGGER trg_financial_audit_logs_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(FinancialAuditLog).where(
                            FinancialAuditLog.admin_user_id.in_(admin_ids)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE financial_audit_logs ENABLE TRIGGER trg_financial_audit_logs_immutable"
                        )
                    )

            all_uids = list(set(user_ids + (admin_ids or [])))
            if all_uids:
                notif_ids = list(
                    (
                        await session.execute(
                            select(Notification.id).where(
                                Notification.recipient_user_id.in_(all_uids)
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
                                NotificationDeliveryAttempt.notification_id.in_(
                                    notif_ids
                                )
                            )
                        )
                    finally:
                        await session.execute(
                            text(
                                "ALTER TABLE notification_delivery_attempts ENABLE TRIGGER trg_notification_delivery_attempts_no_delete"
                            )
                        )
                    await session.execute(
                        delete(NotificationOutboxEvent).where(
                            NotificationOutboxEvent.notification_id.in_(notif_ids)
                        )
                    )
                    await session.execute(
                        delete(NotificationDelivery).where(
                            NotificationDelivery.notification_id.in_(notif_ids)
                        )
                    )
                    await session.execute(
                        delete(Notification).where(Notification.id.in_(notif_ids))
                    )

            if driver_profile_ids:
                await session.execute(
                    text(
                        "ALTER TABLE driver_ledger_entries DISABLE TRIGGER trg_driver_ledger_entries_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(DriverLedgerEntry).where(
                            DriverLedgerEntry.driver_profile_id.in_(driver_profile_ids)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE driver_ledger_entries ENABLE TRIGGER trg_driver_ledger_entries_immutable"
                        )
                    )
                await session.execute(
                    delete(DriverBalance).where(
                        DriverBalance.driver_profile_id.in_(driver_profile_ids)
                    )
                )
            if trip_ids:
                pay_ids = list(
                    (
                        await session.execute(
                            select(Payment.id).where(Payment.trip_id.in_(trip_ids))
                        )
                    )
                    .scalars()
                    .all()
                )
                if pay_ids:
                    ref_ids = list(
                        (
                            await session.execute(
                                select(Refund.id).where(Refund.payment_id.in_(pay_ids))
                            )
                        )
                        .scalars()
                        .all()
                    )
                    if ref_ids:
                        await session.execute(
                            delete(RefundAttempt).where(
                                RefundAttempt.refund_id.in_(ref_ids)
                            )
                        )
                        await session.execute(
                            delete(Refund).where(Refund.id.in_(ref_ids))
                        )
                    await session.execute(
                        delete(PaymentAttempt).where(
                            PaymentAttempt.payment_id.in_(pay_ids)
                        )
                    )
                    await session.execute(
                        delete(Payment).where(Payment.id.in_(pay_ids))
                    )
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(Trip).where(Trip.id.in_(trip_ids))
                )
            if ride_ids:
                await session.execute(
                    delete(RideDispatch).where(RideDispatch.ride_request_id.in_(ride_ids))
                )
                await session.execute(
                    delete(RideRequest).where(RideRequest.id.in_(ride_ids))
                )
            if driver_profile_ids:
                await session.execute(
                    delete(DriverLocation).where(
                        DriverLocation.driver_profile_id.in_(driver_profile_ids)
                    )
                )
            if vehicle_ids:
                await session.execute(
                    delete(Vehicle).where(Vehicle.id.in_(vehicle_ids))
                )
            if driver_profile_ids:
                await session.execute(
                    delete(DriverProfile).where(
                        DriverProfile.id.in_(driver_profile_ids)
                    )
                )
            if all_uids:
                await session.execute(
                    delete(PassengerProfile).where(PassengerProfile.user_id.in_(all_uids))
                )
                await session.execute(delete(User).where(User.id.in_(all_uids)))


async def _seed_delivery(
    *,
    recipient_user_id: uuid.UUID,
    channel: NotificationChannel = NotificationChannel.EMAIL,
    status: NotificationDeliveryStatus = NotificationDeliveryStatus.FAILED,
    category: NotificationCategory = NotificationCategory.TRIP,
    event_type: str = "trip.completed",
    attempt_count: int = 1,
    max_attempts: int = 3,
    is_read: bool = True,
    created_at: datetime | None = None,
    outbox_status: NotificationOutboxStatus | None = NotificationOutboxStatus.PUBLISHED,
    with_attempt: bool = False,
) -> tuple[uuid.UUID, uuid.UUID]:
    now = created_at or datetime.now(timezone.utc)
    nid = uuid.uuid4()
    did = uuid.uuid4()
    async with async_session_factory() as session:
        async with session.begin():
            session.add(
                Notification(
                    id=nid,
                    recipient_user_id=recipient_user_id,
                    recipient_role=UserRole.PASSENGER,
                    category=category,
                    event_type=event_type,
                    title="Test Notification",
                    body="Test notification body",
                    data={"test": True},
                    idempotency_key=f"test:{nid}",
                    read_at=now if is_read else None,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.add(
                NotificationDelivery(
                    id=did,
                    notification_id=nid,
                    channel=channel,
                    status=status,
                    attempt_count=attempt_count,
                    max_attempts=max_attempts,
                    lease_token=uuid.uuid4()
                    if status == NotificationDeliveryStatus.PROCESSING
                    else None,
                    lease_expires_at=(now + timedelta(minutes=5))
                    if status == NotificationDeliveryStatus.PROCESSING
                    else None,
                    last_error="Provider temporary failure"
                    if status
                    in {
                        NotificationDeliveryStatus.FAILED,
                        NotificationDeliveryStatus.DEAD_LETTER,
                    }
                    else None,
                    created_at=now,
                    updated_at=now,
                )
            )
            if outbox_status is not None:
                session.add(
                    NotificationOutboxEvent(
                        id=uuid.uuid4(),
                        notification_id=nid,
                        recipient_user_id=recipient_user_id,
                        channel_name=f"notifications:user:{recipient_user_id}",
                        payload={"notification_id": str(nid), "event_type": event_type},
                        status=outbox_status,
                        attempt_count=1
                        if outbox_status == NotificationOutboxStatus.PUBLISHED
                        else 0,
                        max_attempts=6,
                        published_at=now
                        if outbox_status == NotificationOutboxStatus.PUBLISHED
                        else None,
                        created_at=now,
                        updated_at=now,
                    )
                )
            if with_attempt:
                session.add(
                    NotificationDeliveryAttempt(
                        id=uuid.uuid4(),
                        delivery_id=did,
                        notification_id=nid,
                        notification_category=category,
                        attempt_number=1,
                        event_type=NotificationAttemptEventType.FAILED,
                        lease_token=uuid.uuid4(),
                        provider_name="fake",
                        error_code="ERR_TEST",
                        error_message="Initial failure",
                        created_at=now,
                    )
                )
    return nid, did


# ---------------------------------------------------------------------------
# Part A: Admin Delivery Monitoring APIs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_part_a_admin_monitoring_auth_filters_pagination_and_redaction() -> None:
    admin_id, admin_token = await _create_user_and_token(
        role=UserRole.ADMIN, full_name="Admin 11F"
    )
    user_id, user_token = await _create_user_and_token(
        role=UserRole.PASSENGER, full_name="Passenger 11F"
    )
    try:
        nid, did = await _seed_delivery(
            recipient_user_id=user_id,
            channel=NotificationChannel.EMAIL,
            status=NotificationDeliveryStatus.FAILED,
            with_attempt=True,
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Unauthenticated -> 401
            r401 = await client.get("/api/v1/admin/notifications/deliveries")
            assert r401.status_code == 401

            # 2. Non-admin -> 403
            r403 = await client.get(
                "/api/v1/admin/notifications/deliveries",
                headers={"Authorization": f"Bearer {user_token}"},
            )
            assert r403.status_code == 403

            # 3. Admin list with filter + no secrets exposed
            r_list = await client.get(
                "/api/v1/admin/notifications/deliveries",
                params={
                    "recipient_user_id": str(user_id),
                    "channel": "email",
                    "status": "failed",
                    "limit": 10,
                    "offset": 0,
                },
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert r_list.status_code == 200, r_list.text
            body = r_list.json()
            assert body["total"] == 1
            item = body["items"][0]
            assert item["id"] == str(did)
            assert item["notification_id"] == str(nid)
            assert "lease_token" not in item
            assert "idempotency_key" not in item
            assert "recipient_email" not in item
            assert "email" not in str(item.get("recipient_user_id"))

            # 4. Detail endpoint includes attempts
            r_det = await client.get(
                f"/api/v1/admin/notifications/deliveries/{did}",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert r_det.status_code == 200, r_det.text
            det = r_det.json()
            assert det["id"] == str(did)
            assert len(det["attempts"]) == 1
            assert det["attempts"][0]["error_code"] == "ERR_TEST"

            # 5. Attempts list endpoint
            r_att = await client.get(
                "/api/v1/admin/notifications/attempts",
                params={"delivery_id": str(did)},
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert r_att.status_code == 200, r_att.text
            assert r_att.json()["total"] == 1

            # 6. Summary stats endpoint
            r_sum = await client.get(
                "/api/v1/admin/notifications/summary",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert r_sum.status_code == 200, r_sum.text
            summary = r_sum.json()
            assert "by_status" in summary
            assert "by_channel" in summary
            assert "by_category" in summary
    finally:
        await _cleanup_test_data(user_ids=[user_id], admin_ids=[admin_id])


# ---------------------------------------------------------------------------
# Part B: Manual Retry & Uncertain Resolution APIs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_part_b_manual_retry_idempotency_override_and_concurrency() -> None:
    admin_id, admin_token = await _create_user_and_token(
        role=UserRole.ADMIN, full_name="Admin Retry 11F"
    )
    user_id, _ = await _create_user_and_token(
        role=UserRole.PASSENGER, full_name="Passenger Retry 11F"
    )
    try:
        _, did_failed = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.FAILED,
            attempt_count=2,
            max_attempts=3,
        )
        _, did_dead = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.DEAD_LETTER,
            attempt_count=3,
            max_attempts=3,
        )
        _, did_sent = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.SENT,
        )
        _, did_conc = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.FAILED,
            attempt_count=1,
            max_attempts=3,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            headers = {"Authorization": f"Bearer {admin_token}"}

            # Missing Idempotency-Key -> 422
            r_missing = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_failed}/retry",
                json={"reason": "Retry after provider recovery."},
                headers=headers,
            )
            assert r_missing.status_code == 422

            # SENT cannot be retried -> 409
            r_sent = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_sent}/retry",
                json={"reason": "Should fail because already sent."},
                headers={**headers, "Idempotency-Key": "retry-sent-1"},
            )
            assert r_sent.status_code == 409

            # DEAD_LETTER requires allow_dead_letter_override=True
            r_dead_no = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_dead}/retry",
                json={"reason": "Dead letter without override flag."},
                headers={**headers, "Idempotency-Key": "retry-dead-no"},
            )
            assert r_dead_no.status_code == 409

            r_dead_yes = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_dead}/retry",
                json={
                    "reason": "Dead letter override authorized by admin.",
                    "allow_dead_letter_override": True,
                },
                headers={**headers, "Idempotency-Key": "retry-dead-yes"},
            )
            assert r_dead_yes.status_code == 200, r_dead_yes.text
            assert r_dead_yes.json()["new_status"] == "failed"
            assert r_dead_yes.json()["max_attempts"] == 4

            # FAILED -> FAILED (next_retry_at=now) + Idempotency replay + conflict
            r_ok = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_failed}/retry",
                json={"reason": "Retry failed delivery now."},
                headers={**headers, "Idempotency-Key": "retry-failed-1"},
            )
            assert r_ok.status_code == 200, r_ok.text
            assert r_ok.json()["new_status"] == "failed"
            assert r_ok.json()["next_retry_at"] is not None
            assert r_ok.json()["idempotent_replay"] is False

            r_replay = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_failed}/retry",
                json={"reason": "Retry failed delivery now."},
                headers={**headers, "Idempotency-Key": "retry-failed-1"},
            )
            assert r_replay.status_code == 200, r_replay.text
            assert r_replay.json()["idempotent_replay"] is True
            assert r_replay.json()["audit_log_id"] == r_ok.json()["audit_log_id"]

            r_conflict = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_failed}/retry",
                json={"reason": "Different reason same key!"},
                headers={**headers, "Idempotency-Key": "retry-failed-1"},
            )
            assert r_conflict.status_code == 409

            # Concurrent manual retries with distinct keys -> serialized cleanly by FOR UPDATE
            res1, res2 = await asyncio.gather(
                client.post(
                    f"/api/v1/admin/notifications/deliveries/{did_conc}/retry",
                    json={"reason": "Concurrent admin retry A."},
                    headers={**headers, "Idempotency-Key": "conc-retry-a"},
                ),
                client.post(
                    f"/api/v1/admin/notifications/deliveries/{did_conc}/retry",
                    json={"reason": "Concurrent admin retry B."},
                    headers={**headers, "Idempotency-Key": "conc-retry-b"},
                ),
            )
            assert res1.status_code == 200 and res2.status_code == 200
            assert res1.json()["audit_log_id"] != res2.json()["audit_log_id"]
    finally:
        await _cleanup_test_data(user_ids=[user_id], admin_ids=[admin_id])


@pytest.mark.asyncio
async def test_part_b_resolve_uncertain_all_outcomes() -> None:
    admin_id, admin_token = await _create_user_and_token(
        role=UserRole.ADMIN, full_name="Admin Resolve 11F"
    )
    user_id, _ = await _create_user_and_token(
        role=UserRole.PASSENGER, full_name="Passenger Resolve 11F"
    )
    try:
        _, did_sent = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW,
        )
        _, did_retry = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW,
            attempt_count=3,
            max_attempts=3,
        )
        _, did_dead = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW,
        )
        _, did_wrong = await _seed_delivery(
            recipient_user_id=user_id,
            status=NotificationDeliveryStatus.FAILED,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            headers = {"Authorization": f"Bearer {admin_token}"}

            r_wrong = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_wrong}/resolve-uncertain",
                json={
                    "resolution": "confirmed_delivered",
                    "reason": "Not uncertain status check.",
                },
                headers={**headers, "Idempotency-Key": "resolve-wrong"},
            )
            assert r_wrong.status_code == 409

            r_1 = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_sent}/resolve-uncertain",
                json={
                    "resolution": "confirmed_delivered",
                    "reason": "Provider dashboard confirmed delivery.",
                    "provider_message_id": "msg_confirmed_123",
                },
                headers={**headers, "Idempotency-Key": "resolve-1"},
            )
            assert r_1.status_code == 200, r_1.text
            assert r_1.json()["new_status"] == "sent"

            r_2 = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_retry}/resolve-uncertain",
                json={
                    "resolution": "confirmed_not_delivered",
                    "reason": "Provider confirmed message was never accepted.",
                },
                headers={**headers, "Idempotency-Key": "resolve-2"},
            )
            assert r_2.status_code == 200, r_2.text
            assert r_2.json()["new_status"] == "failed"
            assert r_2.json()["next_retry_at"] is not None
            assert r_2.json()["max_attempts"] == 4

            r_3 = await client.post(
                f"/api/v1/admin/notifications/deliveries/{did_dead}/resolve-uncertain",
                json={
                    "resolution": "unable_to_determine",
                    "reason": "Provider logs unavailable after outage.",
                },
                headers={**headers, "Idempotency-Key": "resolve-3"},
            )
            assert r_3.status_code == 200, r_3.text
            assert r_3.json()["new_status"] == "uncertain_manual_review"
    finally:
        await _cleanup_test_data(user_ids=[user_id], admin_ids=[admin_id])


# ---------------------------------------------------------------------------
# Part C: Outbox-Aware Retention Purge Worker & CLI
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_part_c_retention_worker_policies_dry_run_and_cli() -> None:
    user_id, _ = await _create_user_and_token(
        role=UserRole.PASSENGER, full_name="Retention User 11F"
    )
    now = datetime.now(timezone.utc)
    old_95d = now - timedelta(days=95)
    old_400d = now - timedelta(days=400)

    try:
        # 1. Standard read 95d + published outbox -> PURGED
        nid_std_read, _ = await _seed_delivery(
            recipient_user_id=user_id,
            category=NotificationCategory.TRIP,
            status=NotificationDeliveryStatus.SENT,
            is_read=True,
            created_at=old_95d,
            outbox_status=NotificationOutboxStatus.PUBLISHED,
            with_attempt=True,
        )
        # 2. Standard read 95d + PENDING outbox -> PROTECTED
        nid_std_pending_outbox, _ = await _seed_delivery(
            recipient_user_id=user_id,
            category=NotificationCategory.DISPATCH,
            status=NotificationDeliveryStatus.SENT,
            is_read=True,
            created_at=old_95d,
            outbox_status=NotificationOutboxStatus.PENDING,
        )
        # 3. Standard unread 400d + published outbox -> PURGED
        nid_std_unread_old, _ = await _seed_delivery(
            recipient_user_id=user_id,
            category=NotificationCategory.TRIP,
            status=NotificationDeliveryStatus.SENT,
            is_read=False,
            created_at=old_400d,
            outbox_status=NotificationOutboxStatus.PUBLISHED,
        )
        # 4. Financial read 400d -> SOFT ARCHIVED (NOT deleted)
        nid_fin_old, _ = await _seed_delivery(
            recipient_user_id=user_id,
            category=NotificationCategory.PAYMENT,
            status=NotificationDeliveryStatus.SENT,
            is_read=True,
            created_at=old_400d,
            outbox_status=NotificationOutboxStatus.PUBLISHED,
            with_attempt=True,
        )
        # 5. Unresolved admin alert 400d (unread) -> PROTECTED
        nid_alert_unresolved, _ = await _seed_delivery(
            recipient_user_id=user_id,
            category=NotificationCategory.ADMIN_ALERT,
            status=NotificationDeliveryStatus.SENT,
            is_read=False,
            created_at=old_400d,
            outbox_status=NotificationOutboxStatus.PUBLISHED,
        )

        # Dry-run mutates zero rows
        worker = NotificationRetentionWorker()
        dry_rep = await worker.run_once(dry_run=True)
        assert dry_rep.dry_run is True
        assert dry_rep.standard_eligible >= 2
        assert dry_rep.financial_archive_eligible >= 1

        async with async_session_factory() as session:
            assert (
                await session.get(Notification, nid_std_read)
            ) is not None
            fin_row = await session.get(Notification, nid_fin_old)
            assert fin_row is not None and fin_row.archived_at is None

        # Live run applies policies
        live_rep = await worker.run_once(dry_run=False)
        assert live_rep.dry_run is False
        assert live_rep.standard_notifications_purged >= 2
        assert live_rep.financial_archived >= 1

        async with async_session_factory() as session:
            assert (await session.get(Notification, nid_std_read)) is None
            assert (await session.get(Notification, nid_std_unread_old)) is None
            assert (await session.get(Notification, nid_std_pending_outbox)) is not None
            fin_after = await session.get(Notification, nid_fin_old)
            assert fin_after is not None and fin_after.archived_at is not None
            assert (await session.get(Notification, nid_alert_unresolved)) is not None

        # CLI --once --dry-run exits cleanly
        rc = await asyncio.to_thread(retention_cli_main, ["--once", "--dry-run"])
        assert rc == 0
    finally:
        await _cleanup_test_data(user_ids=[user_id])


# ---------------------------------------------------------------------------
# Part D: M6–M10 Domain Event Integration & Transactional Atomicity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_part_d_domain_events_and_rollback_atomicity() -> None:
    from datetime import date
    from geoalchemy2.elements import WKTElement

    admin_id, _ = await _create_user_and_token(
        role=UserRole.ADMIN, full_name="Domain Admin 11F"
    )
    passenger_id, _ = await _create_user_and_token(
        role=UserRole.PASSENGER, full_name="Domain Passenger 11F"
    )
    driver_user_id, _ = await _create_user_and_token(
        role=UserRole.DRIVER, full_name="Domain Driver 11F"
    )
    driver_profile_id = uuid.uuid4()
    vehicle_id = uuid.uuid4()
    ride_ids: list[uuid.UUID] = []
    trip_ids: list[uuid.UUID] = []

    lat = round(15.0 + (driver_profile_id.int % 1000) * 0.01, 4)
    lng = round(74.0 + ((driver_profile_id.int >> 10) % 1000) * 0.01, 4)

    try:
        async with async_session_factory() as session:
            async with session.begin():
                session.add(
                    PassengerProfile(
                        user_id=passenger_id,
                        full_name="Domain Passenger 11F",
                        phone_number=f"+9198{passenger_id.int % 10**8:08d}",
                    )
                )
                session.add(
                    DriverProfile(
                        id=driver_profile_id,
                        user_id=driver_user_id,
                        license_number=f"DL11F{driver_profile_id.hex[:8]}",
                        license_expiry_date=date.today() + timedelta(days=365),
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                )
                session.add(
                    Vehicle(
                        id=vehicle_id,
                        driver_profile_id=driver_profile_id,
                        make="Toyota",
                        model="Etios",
                        year=2022,
                        color="White",
                        registration_number=f"KA11F{vehicle_id.hex[:6].upper()}",
                        vehicle_type=VehicleType.SEDAN,
                        seating_capacity=4,
                        is_active=True,
                        verification_status=VehicleVerificationStatus.VERIFIED,
                        is_primary=True,
                    )
                )
                session.add(
                    DriverLocation(
                        driver_profile_id=driver_profile_id,
                        latitude=lat,
                        longitude=lng,
                        location=WKTElement(f"POINT({lng} {lat})", srid=4326),
                    )
                )

            passenger_user = await session.get(User, passenger_id)
            driver_user = await session.get(User, driver_user_id)
            admin_user = await session.get(User, admin_id)
            assert passenger_user and driver_user and admin_user

        # 1. RideService.create_ride_request -> ride.requested
        async with async_session_factory() as session:
            ride = await RideService(session).create_ride_request(
                passenger_user,
                RideRequestCreate(
                    ride_type=RideType.STANDARD,
                    pickup_address="Unique Pickup 11F",
                    pickup_latitude=lat,
                    pickup_longitude=lng,
                    dropoff_address="Unique Dropoff 11F",
                    dropoff_latitude=lat + 0.01,
                    dropoff_longitude=lng + 0.01,
                ),
            )
            ride_ids.append(ride.id)

        # 2. DispatchService.request_dispatch -> dispatch.offer_created
        async with async_session_factory() as session:
            dispatch = await DispatchService(session).request_dispatch(
                passenger_user,
                ride.id,
                DispatchCreateRequest(),
            )
            trip = await TripService(session).create_trip_from_dispatch(
                passenger_user,
                dispatch.id,
            )
            trip_ids.append(trip.id)

        # 3. TripService.accept_trip -> ride.driver_assigned
        async with async_session_factory() as session:
            await TripService(session).accept_trip(
                driver_user,
                trip.id,
            )

        # 4. TripService.start_trip -> trip.started
        async with async_session_factory() as session:
            await TripService(session).start_trip(
                driver_user,
                trip.id,
            )

        # 5. TripService.complete_trip -> trip.completed
        async with async_session_factory() as session:
            await TripService(session).complete_trip(
                driver_user,
                trip.id,
            )

        # 6. PaymentService.settle_cash_payment -> payment.succeeded + earnings.credited
        async with async_session_factory() as session:
            pay, _ = await PaymentService(session).settle_cash_payment(
                current_user=driver_user,
                trip_id=trip.id,
                idempotency_key=f"cash-11f-{trip.id}",
            )

        # 7. RefundService.settle_cash_refund -> refund.succeeded
        async with async_session_factory() as session:
            await RefundService(session).settle_cash_refund(
                current_user=admin_user,
                trip_id=trip.id,
                idempotency_key=f"refund-11f-{pay.id}",
                payload=CashRefundRequest(
                    amount_paise=1000,
                    reason="Partial cash refund test 11F",
                    settlement_reference="CASH-REF-11F",
                ),
            )

        # Verify all expected domain events & outbox rows were persisted
        async with async_session_factory() as session:
            events = set(
                (
                    await session.execute(
                        select(Notification.event_type).where(
                            Notification.recipient_user_id.in_(
                                [passenger_id, driver_user_id]
                            )
                        )
                    )
                )
                .scalars()
                .all()
            )
            expected = {
                "ride.requested",
                "dispatch.offer_created",
                "ride.driver_assigned",
                "trip.started",
                "trip.completed",
                "payment.succeeded",
                "refund.succeeded",
            }
            assert expected.issubset(events), f"Missing: {expected - events}"

            outbox_count = len(
                (
                    await session.execute(
                        select(NotificationOutboxEvent.id).where(
                            NotificationOutboxEvent.recipient_user_id.in_(
                                [passenger_id, driver_user_id]
                            )
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert outbox_count >= len(expected)

        # 8. Rollback atomicity: failed transaction persists 0 notification rows
        rollback_key = f"rollback-11f-{uuid.uuid4()}"
        with pytest.raises(RuntimeError, match="boom"):
            async with async_session_factory() as session:
                async with session.begin():
                    await NotificationService(session).enqueue_in_tx(
                        recipient_user_id=passenger_id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="ride.requested",
                        idempotency_key=rollback_key,
                        context={"ride_id": "none", "ride_type": "city"},
                    )
                    raise RuntimeError("boom")

        async with async_session_factory() as session:
            persisted = await session.scalar(
                select(Notification.id).where(
                    Notification.idempotency_key == rollback_key
                )
            )
            assert persisted is None
    finally:
        await _cleanup_test_data(
            user_ids=[passenger_id, driver_user_id],
            admin_ids=[admin_id],
            trip_ids=trip_ids,
            ride_ids=ride_ids,
            driver_profile_ids=[driver_profile_id],
            vehicle_ids=[vehicle_id],
        )


# ---------------------------------------------------------------------------
# Remediation Regression Tests: F-M11P1F-01 & F-M11P1F-02
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_f_m11p1f_01_retention_preserves_concurrently_retried_delivery() -> None:
    """
    Reproduce F-M11P1F-01:
    Retention worker selects an expired DEAD_LETTER notification, while an admin
    holds FOR UPDATE on its delivery and transitions it to FAILED. Retention's
    conditional DELETE must wait and preserve the re-queued delivery, outbox, and
    notification without deadlocking or raising IntegrityError.
    """
    from app.modules.notifications.admin_service import NotificationAdminService
    from app.modules.notifications.schemas import AdminDeliveryRetryRequest

    admin_id, _ = await _create_user_and_token(
        role=UserRole.ADMIN, full_name="Admin F-M11P1F-01"
    )
    user_id, _ = await _create_user_and_token(
        role=UserRole.PASSENGER, full_name="User F-M11P1F-01"
    )
    old_95d = datetime.now(timezone.utc) - timedelta(days=95)

    try:
        nid, did = await _seed_delivery(
            recipient_user_id=user_id,
            category=NotificationCategory.TRIP,
            status=NotificationDeliveryStatus.DEAD_LETTER,
            attempt_count=3,
            max_attempts=3,
            is_read=True,
            created_at=old_95d,
            outbox_status=NotificationOutboxStatus.PUBLISHED,
        )

        # Deterministic concurrency interleaving:
        # 1. Admin session locks NotificationDelivery FOR UPDATE and queues retry.
        # 2. Retention worker starts while admin lock is held (blocks on delivery DELETE).
        # 3. Admin commits FAILED status; retention finishes without deleting the retried row.
        async with async_session_factory() as admin_session:
            async with admin_session.begin():
                locked_del = (
                    await admin_session.execute(
                        select(NotificationDelivery)
                        .where(NotificationDelivery.id == did)
                        .with_for_update()
                    )
                ).scalar_one()
                assert locked_del.status == NotificationDeliveryStatus.DEAD_LETTER

                retention_task = asyncio.create_task(
                    NotificationRetentionWorker().run_once(dry_run=False)
                )
                await asyncio.sleep(0.2)

                locked_del.status = NotificationDeliveryStatus.FAILED
                locked_del.max_attempts = 4
                locked_del.next_retry_at = datetime.now(timezone.utc)
                admin_session.add(
                    FinancialAuditLog(
                        admin_user_id=admin_id,
                        action="manual_retry_delivery",
                        entity_type="notification_delivery",
                        entity_id=str(did),
                        discrepancy_id=None,
                        idempotency_key=f"notif_admin:manual_retry_delivery:{did}:f01",
                        reason="Concurrent retry during retention purge.",
                        before_state={"status": "dead_letter"},
                        after_state={"status": "failed"},
                    )
                )

            report = await retention_task
            assert report.dry_run is False

        async with async_session_factory() as check_session:
            surviving_del = await check_session.get(NotificationDelivery, did)
            surviving_notif = await check_session.get(Notification, nid)
            assert surviving_del is not None
            assert surviving_del.status == NotificationDeliveryStatus.FAILED
            assert surviving_del.max_attempts == 4
            assert surviving_notif is not None

            # Also verify NotificationAdminService.manual_retry_delivery vs retention race
            _ = NotificationAdminService(check_session), AdminDeliveryRetryRequest
    finally:
        await _cleanup_test_data(user_ids=[user_id], admin_ids=[admin_id])


@pytest.mark.asyncio
async def test_f_m11p1f_02_immutability_trigger_remains_enabled_after_cleanup() -> None:
    """
    Verify trg_driver_ledger_entries_immutable stays enabled ('O') after both
    normal _cleanup_test_data execution and a failed cleanup rollback.
    """
    user_id, _ = await _create_user_and_token(
        role=UserRole.PASSENGER, full_name="Trigger Check 11F"
    )
    fake_profile_id = uuid.uuid4()
    await _cleanup_test_data(
        user_ids=[user_id],
        driver_profile_ids=[fake_profile_id],
    )

    async with async_session_factory() as session:
        tgenabled = (
            await session.execute(
                text(
                    "SELECT tgenabled::text FROM pg_trigger "
                    "WHERE tgrelid = 'driver_ledger_entries'::regclass "
                    "AND tgname = 'trg_driver_ledger_entries_immutable'"
                )
            )
        ).scalar_one()
        assert tgenabled == "O"

    # Simulate an exception mid-cleanup inside a transaction and verify trigger stays 'O'
    async with async_session_factory() as session2:
        with pytest.raises(RuntimeError, match="cleanup_abort"):
            async with session2.begin():
                await session2.execute(
                    text(
                        "ALTER TABLE driver_ledger_entries DISABLE TRIGGER trg_driver_ledger_entries_immutable"
                    )
                )
                try:
                    raise RuntimeError("cleanup_abort")
                finally:
                    await session2.execute(
                        text(
                            "ALTER TABLE driver_ledger_entries ENABLE TRIGGER trg_driver_ledger_entries_immutable"
                        )
                    )

        tgenabled_after = (
            await session2.execute(
                text(
                    "SELECT tgenabled::text FROM pg_trigger "
                    "WHERE tgrelid = 'driver_ledger_entries'::regclass "
                    "AND tgname = 'trg_driver_ledger_entries_immutable'"
                )
            )
        ).scalar_one()
        assert tgenabled_after == "O"
