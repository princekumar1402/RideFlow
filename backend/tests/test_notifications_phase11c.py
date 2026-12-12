"""
RideFlow — M11 Checkpoint 11C API Integration Tests:
Notification REST APIs, Auth, Pagination, Ownership, Preferences & Validation
"""

import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.database.session import async_session_factory
from app.main import app
from app.modules.notifications.models import (
    Notification,
    NotificationDelivery,
    NotificationOutboxEvent,
    NotificationPreference,
)
from app.modules.notifications.service import NotificationService
from app.modules.users.models import User, UserRole


async def _register_and_login(
    client: AsyncClient, *, role: str, full_name: str
) -> tuple[uuid.UUID, str]:
    email = f"notif11c-{role}-{uuid.uuid4().hex}@example.com"
    password = "StrongPassword123!"
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "role": role,
            "full_name": full_name,
        },
    )
    assert reg.status_code == 201, reg.text
    uid = uuid.UUID(reg.json()["id"])

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return uid, login.json()["access_token"]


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


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_notification_endpoints_require_authentication() -> None:
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        fake_id = uuid.uuid4()
        assert (await client.get("/api/v1/notifications")).status_code == 401
        assert (await client.get("/api/v1/notifications/unread-count")).status_code == 401
        assert (await client.post(f"/api/v1/notifications/{fake_id}/read")).status_code == 401
        assert (await client.post("/api/v1/notifications/read-all")).status_code == 401
        assert (await client.get("/api/v1/notifications/preferences")).status_code == 401
        assert (
            await client.put(
                "/api/v1/notifications/preferences",
                json={"preferences": [{"category": "trip", "channel": "email", "enabled": True}]},
            )
        ).status_code == 401


@pytest.mark.asyncio
async def test_inbox_pagination_isolation_unread_and_mark_read() -> None:
    user_ids: list[uuid.UUID] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            u1_id, u1_tok = await _register_and_login(
                client, role=UserRole.PASSENGER.value, full_name="Pass One"
            )
            u2_id, u2_tok = await _register_and_login(
                client, role=UserRole.PASSENGER.value, full_name="Pass Two"
            )
            user_ids.extend([u1_id, u2_id])

            async with async_session_factory() as session:
                async with session.begin():
                    svc = NotificationService(session)
                    r1 = await svc.enqueue_in_tx(
                        recipient_user_id=u1_id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="ride.requested",
                        idempotency_key="ride.requested:1",
                        context={"ride_type": "standard"},
                    )
                    r2 = await svc.enqueue_in_tx(
                        recipient_user_id=u1_id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="trip.completed",
                        idempotency_key="trip.completed:1",
                        context={"trip_id": "t-1", "fare_display": "INR 180.00"},
                    )
                    r3 = await svc.enqueue_in_tx(
                        recipient_user_id=u1_id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="payment.succeeded",
                        idempotency_key="payment.succeeded:1",
                        context={"amount_display": "INR 180.00"},
                    )
                    await svc.enqueue_in_tx(
                        recipient_user_id=u2_id,
                        recipient_role=UserRole.PASSENGER,
                        event_type="ride.requested",
                        idempotency_key="ride.requested:u2",
                        context={"ride_type": "xl"},
                    )

            # Pagination defaults & boundary validation
            assert (await client.get("/api/v1/notifications?limit=0", headers=_auth(u1_tok))).status_code == 422
            assert (await client.get("/api/v1/notifications?limit=101", headers=_auth(u1_tok))).status_code == 422
            assert (await client.get("/api/v1/notifications?offset=-1", headers=_auth(u1_tok))).status_code == 422

            inbox_all = await client.get("/api/v1/notifications", headers=_auth(u1_tok))
            assert inbox_all.status_code == 200
            body = inbox_all.json()
            assert body["total"] == 3
            assert body["unread_count"] == 3
            assert body["limit"] == 20
            assert body["offset"] == 0
            assert len(body["items"]) == 3
            # Ensure no internal fields leak
            for item in body["items"]:
                assert "idempotency_key" not in item
                assert "lease_token" not in item
                assert "deliveries" not in item
                assert "outbox_event" not in item

            # Paginated slice
            slice_res = await client.get(
                "/api/v1/notifications?limit=1&offset=1", headers=_auth(u1_tok)
            )
            assert slice_res.status_code == 200
            assert len(slice_res.json()["items"]) == 1
            assert slice_res.json()["total"] == 3

            # Unread count accuracy & recipient isolation
            uc1 = await client.get("/api/v1/notifications/unread-count", headers=_auth(u1_tok))
            uc2 = await client.get("/api/v1/notifications/unread-count", headers=_auth(u2_tok))
            assert uc1.status_code == 200 and uc1.json()["unread_count"] == 3
            assert uc2.status_code == 200 and uc2.json()["unread_count"] == 1

            # Nonexistent & foreign notification IDs both return 404
            assert (
                await client.post(
                    f"/api/v1/notifications/{uuid.uuid4()}/read",
                    headers=_auth(u1_tok),
                )
            ).status_code == 404
            assert (
                await client.post(
                    f"/api/v1/notifications/{r1.notification_id}/read",
                    headers=_auth(u2_tok),
                )
            ).status_code == 404

            # Mark trip notification read -> sets expires_at; idempotent replay
            m1 = await client.post(
                f"/api/v1/notifications/{r2.notification_id}/read",
                headers=_auth(u1_tok),
            )
            assert m1.status_code == 200
            m1_json = m1.json()
            assert m1_json["read_at"] is not None
            assert m1_json["expires_at"] is not None

            m1_replay = await client.post(
                f"/api/v1/notifications/{r2.notification_id}/read",
                headers=_auth(u1_tok),
            )
            assert m1_replay.status_code == 200
            assert m1_replay.json()["read_at"] == m1_json["read_at"]

            # Mark payment notification read -> preserves expires_at=None
            m_pay = await client.post(
                f"/api/v1/notifications/{r3.notification_id}/read",
                headers=_auth(u1_tok),
            )
            assert m_pay.status_code == 200
            assert m_pay.json()["read_at"] is not None
            assert m_pay.json()["expires_at"] is None

            # Mark all read for u1 (only 1 remaining unread: r1)
            mall = await client.post(
                "/api/v1/notifications/read-all", headers=_auth(u1_tok)
            )
            assert mall.status_code == 200
            assert mall.json()["updated_count"] == 1

            # u1 unread is 0, u2 unread is still 1
            assert (
                await client.get("/api/v1/notifications/unread-count", headers=_auth(u1_tok))
            ).json()["unread_count"] == 0
            assert (
                await client.get("/api/v1/notifications/unread-count", headers=_auth(u2_tok))
            ).json()["unread_count"] == 1
    finally:
        await _cleanup_users(user_ids)


@pytest.mark.asyncio
async def test_preferences_endpoints_defaults_updates_and_locked_validation() -> None:
    user_ids: list[uuid.UUID] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            u_id, u_tok = await _register_and_login(
                client, role=UserRole.DRIVER.value, full_name="Driver Prefs"
            )
            user_ids.append(u_id)

            # Default effective preferences when no rows exist
            get_def = await client.get(
                "/api/v1/notifications/preferences", headers=_auth(u_tok)
            )
            assert get_def.status_code == 200
            prefs = get_def.json()
            assert len(prefs) == 10  # 5 categories x 2 channels
            by_pair = {(p["category"], p["channel"]): p for p in prefs}
            assert by_pair[("trip", "in_app")]["enabled"] is True
            assert by_pair[("trip", "in_app")]["is_locked"] is True
            assert by_pair[("trip", "in_app")]["is_default"] is True
            assert by_pair[("dispatch", "email")]["enabled"] is False
            assert by_pair[("dispatch", "email")]["is_locked"] is False
            assert by_pair[("dispatch", "email")]["is_default"] is True
            assert by_pair[("admin_alert", "email")]["enabled"] is True
            assert by_pair[("admin_alert", "email")]["is_locked"] is True

            # Update optional preference
            put_ok = await client.put(
                "/api/v1/notifications/preferences",
                headers=_auth(u_tok),
                json={
                    "preferences": [
                        {"category": "dispatch", "channel": "email", "enabled": True}
                    ]
                },
            )
            assert put_ok.status_code == 200
            assert len(put_ok.json()) == 1
            assert put_ok.json()[0]["enabled"] is True

            # Verify GET reflects persisted preference
            get_after = await client.get(
                "/api/v1/notifications/preferences", headers=_auth(u_tok)
            )
            by_pair_after = {(p["category"], p["channel"]): p for p in get_after.json()}
            assert by_pair_after[("dispatch", "email")]["enabled"] is True
            assert by_pair_after[("dispatch", "email")]["is_default"] is False

            # Locked preferences rejected with 422
            put_locked_inapp = await client.put(
                "/api/v1/notifications/preferences",
                headers=_auth(u_tok),
                json={
                    "preferences": [
                        {"category": "trip", "channel": "in_app", "enabled": False}
                    ]
                },
            )
            assert put_locked_inapp.status_code == 422

            put_locked_admin = await client.put(
                "/api/v1/notifications/preferences",
                headers=_auth(u_tok),
                json={
                    "preferences": [
                        {"category": "admin_alert", "channel": "email", "enabled": False}
                    ]
                },
            )
            assert put_locked_admin.status_code == 422

            # Invalid category/channel rejected with 422
            put_invalid = await client.put(
                "/api/v1/notifications/preferences",
                headers=_auth(u_tok),
                json={
                    "preferences": [
                        {"category": "bogus", "channel": "sms", "enabled": True}
                    ]
                },
            )
            assert put_invalid.status_code == 422
    finally:
        await _cleanup_users(user_ids)
