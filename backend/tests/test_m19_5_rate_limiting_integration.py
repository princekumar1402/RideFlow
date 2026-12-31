"""
RideFlow — Milestone 19.5: Notification Rate Limiting & Integration Tests
"""

from __future__ import annotations

import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from redis.exceptions import RedisError
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.notifications.models import (
    Notification,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
)
from app.modules.notifications.service import NotificationService
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


class _InMemoryFakeRedis:
    """Deterministic in-memory Redis eval stub for fixed-window rate-limit tests."""

    def __init__(self, *, fail: bool = False) -> None:
        self.counts: dict[str, int] = {}
        self.ttls: dict[str, int] = {}
        self.fail = fail

    async def eval(self, _script: str, _numkeys: int, key: str, window: int):
        if self.fail:
            raise RedisError("Simulated Redis outage")
        next_val = self.counts.get(key, 0) + 1
        self.counts[key] = next_val
        if next_val == 1:
            self.ttls[key] = int(window)
        return [next_val, self.ttls[key]]


async def _create_user_with_token(email: str, role: UserRole) -> tuple[User, str]:
    async with async_session_factory() as session:
        async with session.begin():
            user = User(
                email=email,
                hashed_password=hash_password("valid-pass-8"),
                role=role,
                is_active=True,
            )
            session.add(user)
            await session.flush()
            token = create_access_token(
                user_id=user.id,
                role=role,
                token_version=user.token_version,
            )
            return user, token


@pytest.mark.asyncio
async def test_notification_mutation_rate_limits_user_isolation_and_window_reset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passenger_email = _email("m19_5_pax")
    driver_email = _email("m19_5_drv")
    admin_email = _email("m19_5_adm")
    fake_redis = _InMemoryFakeRedis()

    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_NOTIF_MARK_READ_LIMIT", 2)
    monkeypatch.setattr(settings, "RATE_LIMIT_NOTIF_MARK_READ_WINDOW_SECONDS", 45)
    monkeypatch.setattr(settings, "RATE_LIMIT_NOTIF_MARK_ALL_READ_LIMIT", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_NOTIF_MARK_ALL_READ_WINDOW_SECONDS", 30)
    monkeypatch.setattr(settings, "RATE_LIMIT_ADMIN_NOTIF_ACTION_LIMIT", 1)
    monkeypatch.setattr(settings, "RATE_LIMIT_ADMIN_NOTIF_ACTION_WINDOW_SECONDS", 60)
    monkeypatch.setattr("app.core.rate_limit.get_redis_client", lambda: fake_redis)

    try:
        pax, pax_tok = await _create_user_with_token(passenger_email, UserRole.PASSENGER)
        drv, drv_tok = await _create_user_with_token(driver_email, UserRole.DRIVER)
        _, adm_tok = await _create_user_with_token(admin_email, UserRole.ADMIN)

        async with async_session_factory() as session:
            async with session.begin():
                svc = NotificationService(session)
                p1 = await svc.enqueue_in_tx(
                    recipient_user_id=pax.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key=f"m19_5_p1:{pax.id}",
                    context={"ride_type": "standard"},
                )
                p2 = await svc.enqueue_in_tx(
                    recipient_user_id=pax.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="trip.started",
                    idempotency_key=f"m19_5_p2:{pax.id}",
                )
                p3 = await svc.enqueue_in_tx(
                    recipient_user_id=pax.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="trip.completed",
                    idempotency_key=f"m19_5_p3:{pax.id}",
                )
                d1 = await svc.enqueue_in_tx(
                    recipient_user_id=drv.id,
                    recipient_role=UserRole.DRIVER,
                    event_type="driver.kyc_approved",
                    idempotency_key=f"m19_5_d1:{drv.id}",
                )
                # Update existing email delivery on d1 to FAILED for admin retry test
                existing_del = (
                    await session.execute(
                        select(NotificationDelivery).where(
                            NotificationDelivery.notification_id == d1.notification_id,
                            NotificationDelivery.channel == NotificationChannel.EMAIL,
                        )
                    )
                ).scalar_one_or_none()
                if existing_del is not None:
                    existing_del.status = NotificationDeliveryStatus.FAILED
                    failed_delivery = existing_del
                else:
                    failed_delivery = NotificationDelivery(
                        notification_id=d1.notification_id,
                        channel=NotificationChannel.EMAIL,
                        status=NotificationDeliveryStatus.FAILED,
                        max_attempts=5,
                        provider_name="fake",
                    )
                    session.add(failed_delivery)
                await session.flush()
                failed_delivery_id = failed_delivery.id

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            pax_headers = {"Authorization": f"Bearer {pax_tok}"}
            drv_headers = {"Authorization": f"Bearer {drv_tok}"}
            adm_headers = {"Authorization": f"Bearer {adm_tok}"}

            # 1. Mark-read accepts 2 requests, rejects 3rd with 429 & Retry-After without mutating p3
            r1 = await client.post(
                f"/api/v1/notifications/{p1.notification_id}/read", headers=pax_headers
            )
            r2 = await client.post(
                f"/api/v1/notifications/{p2.notification_id}/read", headers=pax_headers
            )
            r3 = await client.post(
                f"/api/v1/notifications/{p3.notification_id}/read", headers=pax_headers
            )
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert r3.status_code == 429
            assert r3.headers["retry-after"] == "45"
            assert r3.headers["x-ratelimit-limit"] == "2"
            assert r3.headers["x-ratelimit-remaining"] == "0"

            async with async_session_factory() as session:
                p3_row = await session.get(Notification, p3.notification_id)
                assert p3_row is not None and p3_row.read_at is None

            # 2. Driver identity is isolated from passenger's 429 limit
            r_drv = await client.post(
                f"/api/v1/notifications/{d1.notification_id}/read", headers=drv_headers
            )
            assert r_drv.status_code == 200

            # 3. Cross-user ownership still enforced (driver cannot mark passenger's p3)
            r_cross = await client.post(
                f"/api/v1/notifications/{p3.notification_id}/read", headers=drv_headers
            )
            assert r_cross.status_code == 404

            # 4. Mark-all-read has independent limit=1 and does not mutate p3 on 429
            ra1 = await client.post("/api/v1/notifications/read-all", headers=drv_headers)
            assert ra1.status_code == 200

            # Exhaust passenger's mark-all-read limit (1) -> 2nd returns 429 with p3 still unread
            rp_all_1 = await client.post(
                "/api/v1/notifications/read-all",
                params={"category": "dispatch"},
                headers=pax_headers,
            )
            rp_all_2 = await client.post("/api/v1/notifications/read-all", headers=pax_headers)
            assert rp_all_1.status_code == 200
            assert rp_all_2.status_code == 429
            assert rp_all_2.headers["retry-after"] == "30"

            async with async_session_factory() as session:
                p3_row_after = await session.get(Notification, p3.notification_id)
                assert p3_row_after is not None and p3_row_after.read_at is None

            # 5. Window reset allows passenger mark-read again
            fake_redis.counts.pop(f"ratelimit:notif_mark_read:user:{pax.id}", None)
            r3_retry = await client.post(
                f"/api/v1/notifications/{p3.notification_id}/read", headers=pax_headers
            )
            assert r3_retry.status_code == 200

            # 6. Admin retry requires admin role (403 for passenger) and enforces admin rate limit
            r_non_admin = await client.post(
                f"/api/v1/admin/notifications/deliveries/{failed_delivery_id}/retry",
                headers={**pax_headers, "Idempotency-Key": "non-admin-1"},
                json={"reason": "Should be forbidden"},
            )
            assert r_non_admin.status_code == 403

            r_adm_1 = await client.post(
                f"/api/v1/admin/notifications/deliveries/{failed_delivery_id}/retry",
                headers={**adm_headers, "Idempotency-Key": "adm-retry-1"},
                json={"reason": "Operator retry"},
            )
            r_adm_2 = await client.post(
                f"/api/v1/admin/notifications/deliveries/{failed_delivery_id}/retry",
                headers={**adm_headers, "Idempotency-Key": "adm-retry-2"},
                json={"reason": "Operator retry 2"},
            )
            assert r_adm_1.status_code == 200
            assert r_adm_2.status_code == 429
            assert r_adm_2.headers["retry-after"] == "60"
    finally:
        await _cleanup_users([passenger_email, driver_email])


@pytest.mark.asyncio
async def test_redis_outage_follows_fail_open_policy_and_reads_remain_unthrottled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = _email("m19_5_redis_err")
    failing_redis = _InMemoryFakeRedis(fail=True)

    monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_NOTIF_MARK_READ_LIMIT", 1)
    monkeypatch.setattr("app.core.rate_limit.get_redis_client", lambda: failing_redis)

    try:
        user, tok = await _create_user_with_token(email, UserRole.DRIVER)
        async with async_session_factory() as session:
            async with session.begin():
                n1 = await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.DRIVER,
                    event_type="kyc.document_approved",
                    idempotency_key=f"m19_5_ro:{user.id}",
                    context={"document_type": "driving_license"},
                )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = {"Authorization": f"Bearer {tok}"}
            # Reads work unthrottled
            r_list = await client.get("/api/v1/notifications", headers=headers)
            r_cnt = await client.get("/api/v1/notifications/unread-count", headers=headers)
            assert r_list.status_code == 200
            assert r_cnt.status_code == 200 and r_cnt.json()["unread_count"] == 1

            # Mutation fails open cleanly when Redis errors
            r_mark = await client.post(
                f"/api/v1/notifications/{n1.notification_id}/read", headers=headers
            )
            assert r_mark.status_code == 200
            assert r_mark.json()["read_at"] is not None
    finally:
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_notification_transaction_rollback_and_idempotency() -> None:
    email = _email("m19_5_tx")
    try:
        user, _ = await _create_user_with_token(email, UserRole.DRIVER)

        # Rollback inside surrounding transaction leaves 0 notifications/outbox/deliveries
        with pytest.raises(RuntimeError, match="abort tx"):
            async with async_session_factory() as session:
                async with session.begin():
                    await NotificationService(session).enqueue_in_tx(
                        recipient_user_id=user.id,
                        recipient_role=UserRole.DRIVER,
                        event_type="vehicle.verified",
                        idempotency_key=f"rollback:{user.id}",
                    )
                    raise RuntimeError("abort tx")

        async with async_session_factory() as session:
            cnt = (
                await session.execute(
                    select(Notification).where(Notification.recipient_user_id == user.id)
                )
            ).scalars().all()
            assert len(cnt) == 0

        # Idempotency on duplicate key
        async with async_session_factory() as session:
            async with session.begin():
                svc = NotificationService(session)
                res1 = await svc.enqueue_in_tx(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.DRIVER,
                    event_type="vehicle.verified",
                    idempotency_key=f"idem:{user.id}",
                )
                res2 = await svc.enqueue_in_tx(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.DRIVER,
                    event_type="vehicle.verified",
                    idempotency_key=f"idem:{user.id}",
                )
                assert res1.created is True
                assert res2.created is False

        async with async_session_factory() as session:
            outbox_rows = (
                await session.execute(
                    select(NotificationOutboxEvent).where(
                        NotificationOutboxEvent.recipient_user_id == user.id
                    )
                )
            ).scalars().all()
            assert len(outbox_rows) == 1
    finally:
        await _cleanup_users([email])
