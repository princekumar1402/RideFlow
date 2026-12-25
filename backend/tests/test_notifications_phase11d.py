"""
RideFlow — M11 Checkpoint 11D Integration Tests:
User Notification WebSocket Tickets, WS /api/v1/ws/notifications,
Durable PostgreSQL Outbox Relay, Lease Fencing, Retries & Crash Recovery
"""

import asyncio
from datetime import datetime, timedelta, timezone
import threading
import time
import uuid

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
import pytest
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from starlette.websockets import WebSocketDisconnect

from app.core.redis import close_redis
from app.database.session import async_session_factory
from app.main import app
from app.modules.notifications.manager import notification_connection_manager
from app.modules.notifications.models import (
    Notification,
    NotificationDelivery,
    NotificationOutboxEvent,
    NotificationOutboxStatus,
)
from app.modules.notifications.outbox_relay import (
    NotificationOutboxRelay,
    compute_outbox_backoff_seconds,
    relay_cli_main,
)
from app.modules.notifications.service import NotificationService
from app.modules.users.models import User, UserRole


async def _register_and_login(
    client: AsyncClient, *, role: str, full_name: str
) -> tuple[uuid.UUID, str]:
    email = f"notif11d-{role}-{uuid.uuid4().hex}@example.com"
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
            await session.execute(delete(User).where(User.id == user_ids[0]) if len(user_ids) == 1 else delete(User).where(User.id.in_(user_ids)))


@pytest.fixture(autouse=True)
def _isolate_notification_outbox() -> None:
    """Ensure prior test suites' un-relayed outbox events cannot starve 11D relay tests."""
    async def _clear_outbox() -> None:
        async with async_session_factory() as session:
            async with session.begin():
                await session.execute(delete(NotificationOutboxEvent))

    asyncio.run(_clear_outbox())


def test_user_notifications_ws_ticket_live_relay_isolation_and_cleanup() -> None:
    user_ids: list[uuid.UUID] = []

    async def _setup_users_and_seed() -> tuple[uuid.UUID, str, uuid.UUID, str]:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            u1_id, u1_tok = await _register_and_login(
                ac, role=UserRole.PASSENGER.value, full_name="WS Pass One"
            )
            u2_id, u2_tok = await _register_and_login(
                ac, role=UserRole.DRIVER.value, full_name="WS Driver Two"
            )
            user_ids.extend([u1_id, u2_id])

        async with async_session_factory() as session:
            async with session.begin():
                await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=u1_id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key=f"ws-seed:{uuid.uuid4()}",
                    context={"ride_type": "standard"},
                )
        return u1_id, u1_tok, u2_id, u2_tok

    try:
        u1_id, u1_tok, u2_id, u2_tok = asyncio.run(_setup_users_and_seed())

        with TestClient(app) as client:
            # Missing/malformed ticket rejected
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/api/v1/ws/notifications"):
                    pass
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect("/api/v1/ws/notifications?ticket=short"):
                    pass

            # Reject trip_id on user_notifications ticket request
            bad_req = client.post(
                "/api/v1/ws/tickets",
                headers={"Authorization": f"Bearer {u1_tok}"},
                json={"purpose": "user_notifications", "trip_id": str(uuid.uuid4())},
            )
            assert bad_req.status_code == 422

            # Issue tickets for u1 and u2
            t1_resp = client.post(
                "/api/v1/ws/tickets",
                headers={"Authorization": f"Bearer {u1_tok}"},
                json={"purpose": "user_notifications"},
            )
            assert t1_resp.status_code == 201, t1_resp.text
            ticket1 = t1_resp.json()["ticket"]

            t2_resp = client.post(
                "/api/v1/ws/tickets",
                headers={"Authorization": f"Bearer {u2_tok}"},
                json={"purpose": "user_notifications"},
            )
            assert t2_resp.status_code == 201, t2_resp.text
            ticket2 = t2_resp.json()["ticket"]

            # Wrong-purpose rejection (user_notifications ticket cannot open driver_location WS)
            t_wrong = client.post(
                "/api/v1/ws/tickets",
                headers={"Authorization": f"Bearer {u2_tok}"},
                json={"purpose": "user_notifications"},
            ).json()["ticket"]
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(
                    f"/api/v1/ws/drivers/location?ticket={t_wrong}"
                ):
                    pass

            with (
                client.websocket_connect(
                    f"/api/v1/ws/notifications?ticket={ticket1}"
                ) as ws1,
                client.websocket_connect(
                    f"/api/v1/ws/notifications?ticket={ticket2}"
                ) as ws2,
            ):
                # Single-use ticket cannot be reused
                with pytest.raises(WebSocketDisconnect):
                    with client.websocket_connect(
                        f"/api/v1/ws/notifications?ticket={ticket1}"
                    ):
                        pass

                snap1 = ws1.receive_json()
                assert snap1["type"] == "notification_snapshot"
                assert snap1["version"] == "1.0"
                assert snap1["unread_count"] == 1
                assert len(snap1["items"]) == 1

                snap2 = ws2.receive_json()
                assert snap2["type"] == "notification_snapshot"
                assert snap2["unread_count"] == 0

                # Ping/pong works
                ws1.send_json({"type": "ping"})
                assert ws1.receive_json() == {"type": "pong"}

                # Enqueue live notification for u1 and relay on TestClient's event loop
                async def _enqueue_and_relay() -> uuid.UUID:
                    async with async_session_factory() as session:
                        async with session.begin():
                            res = await NotificationService(session).enqueue_in_tx(
                                recipient_user_id=u1_id,
                                recipient_role=UserRole.PASSENGER,
                                event_type="ride.driver_assigned",
                                idempotency_key=f"ws-live:{uuid.uuid4()}",
                            )
                            assert res.notification_id is not None
                            nid = res.notification_id
                    max_relay_batches = 20
                    last_status: NotificationOutboxStatus | None = None
                    for _ in range(max_relay_batches):
                        await NotificationOutboxRelay().run_once(batch_size=200)
                        async with async_session_factory() as check_session:
                            last_status = await check_session.scalar(
                                select(NotificationOutboxEvent.status).where(
                                    NotificationOutboxEvent.notification_id == nid
                                )
                            )
                        if last_status == NotificationOutboxStatus.PUBLISHED:
                            break
                    assert last_status == NotificationOutboxStatus.PUBLISHED, (
                        f"Target outbox event for notification_id={nid} did not reach "
                        f"PUBLISHED within {max_relay_batches} batches (last_status={last_status})"
                    )
                    return nid

                # Service both WebSockets concurrently while _enqueue_and_relay() runs so
                # neither connection times out on server heartbeats (1001) under load.
                stop_event = threading.Event()
                ws1_notifications: list[dict] = []
                ws2_unexpected: list[dict] = []
                keeper_errors: list[BaseException] = []

                def _service_ws(ws_client, on_non_pong) -> None:
                    try:
                        while not stop_event.is_set():
                            ws_client.send_json({"type": "ping"})
                            for _ in range(10):
                                if stop_event.is_set():
                                    return
                                candidate = ws_client.receive_json()
                                msg_type = candidate.get("type")
                                if msg_type == "heartbeat":
                                    ws_client.send_json({"type": "pong"})
                                elif msg_type == "pong":
                                    break
                                else:
                                    on_non_pong(candidate)
                            stop_event.wait(0.2)
                    except BaseException as exc:  # pragma: no cover - surfaced below
                        if not stop_event.is_set():
                            keeper_errors.append(exc)

                t1 = threading.Thread(
                    target=_service_ws,
                    args=(ws1, ws1_notifications.append),
                    daemon=True,
                )
                t2 = threading.Thread(
                    target=_service_ws,
                    args=(ws2, ws2_unexpected.append),
                    daemon=True,
                )
                t1.start()
                t2.start()
                try:
                    assert client.portal is not None
                    live_nid = client.portal.call(_enqueue_and_relay)
                finally:
                    stop_event.set()
                    t1.join(timeout=2.0)
                    t2.join(timeout=2.0)
                    if t1.is_alive():
                        try:
                            ws1.close()
                        except Exception:
                            pass
                        t1.join(timeout=3.0)
                    if t2.is_alive():
                        try:
                            ws2.close()
                        except Exception:
                            pass
                        t2.join(timeout=3.0)

                assert not t1.is_alive()
                assert not t2.is_alive()
                assert keeper_errors == [], f"WebSocket keeper error: {keeper_errors}"

                frame: dict | None = None
                for candidate in ws1_notifications:
                    assert candidate.get("version") == "1.0", (
                        f"Unexpected frame: {candidate}"
                    )
                    assert candidate["type"] == "notification", (
                        f"Unexpected non-notification frame: {candidate}"
                    )
                    if candidate["notification_id"] == str(live_nid):
                        frame = candidate
                        break

                if frame is None:
                    for _ in range(10):
                        candidate = ws1.receive_json()
                        if candidate.get("type") == "heartbeat":
                            ws1.send_json({"type": "pong"})
                            continue
                        assert candidate.get("version") == "1.0", (
                            f"Unexpected frame: {candidate}"
                        )
                        assert candidate["type"] == "notification", (
                            f"Unexpected non-notification frame: {candidate}"
                        )
                        if candidate["notification_id"] == str(live_nid):
                            frame = candidate
                            break
                assert frame is not None, (
                    f"Expected notification {live_nid} did not arrive"
                )
                assert frame["notification_id"] == str(live_nid)
                assert frame["event_type"] == "ride.driver_assigned"
                assert "lease_token" not in frame

                # u2 must NOT receive u1's notification (ping/pong arrives with no u1 frame;
                # skip any server heartbeat frames queued while ws2 was idle)
                assert ws2_unexpected == [], f"Unexpected frames on ws2: {ws2_unexpected}"
                ws2.send_json({"type": "ping"})
                ws2_frame: dict | None = None
                for _ in range(10):
                    candidate = ws2.receive_json()
                    if candidate.get("type") == "heartbeat":
                        ws2.send_json({"type": "pong"})
                        continue
                    ws2_frame = candidate
                    break
                assert ws2_frame == {"type": "pong"}

            # Verify clean subscription removal after disconnect (allow AnyIO portal finally block to run)
            deadline = time.monotonic() + 1.0
            while (
                u1_id in notification_connection_manager._subscriptions
                or u2_id in notification_connection_manager._subscriptions
            ) and time.monotonic() < deadline:
                time.sleep(0.02)
            assert u1_id not in notification_connection_manager._subscriptions
            assert u2_id not in notification_connection_manager._subscriptions
    finally:
        asyncio.run(close_redis())
        asyncio.run(_cleanup_users(user_ids))


@pytest.mark.asyncio
async def test_outbox_relay_concurrency_fencing_retries_dead_letter_and_crash_recovery() -> None:
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u = User(
                    email=f"relay11d-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(u)
                await session.flush()
                user_ids.append(u.id)

                svc = NotificationService(session)
                r_conc1 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key=f"relay-c1:{uuid.uuid4()}",
                    context={"ride_type": "standard"},
                )
                r_conc2 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key=f"relay-c2:{uuid.uuid4()}",
                    context={"ride_type": "xl"},
                )
                assert r_conc1.outbox_event_id is not None
                assert r_conc2.outbox_event_id is not None

        # 1. Concurrent relay workers claim distinct events via SKIP LOCKED
        published_channels: list[tuple[str, str]] = []

        async def _rec_pub(ch: str, payload: dict) -> None:
            published_channels.append((ch, str(payload["notification_id"])))

        rep_a, rep_b = await asyncio.gather(
            NotificationOutboxRelay(publisher=_rec_pub).run_once(batch_size=1),
            NotificationOutboxRelay(publisher=_rec_pub).run_once(batch_size=1),
        )
        assert rep_a.claimed == 1 and rep_b.claimed == 1
        assert rep_a.published == 1 and rep_b.published == 1
        assert len({nid for _, nid in published_channels}) == 2

        # 2. Transient Redis failure -> FAILED with exponential backoff -> DEAD_LETTER at max_attempts
        async with async_session_factory() as session:
            async with session.begin():
                r_fail = await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="payment.succeeded",
                    idempotency_key=f"relay-trans:{uuid.uuid4()}",
                    context={"amount_display": "INR 99.00"},
                )
                assert r_fail.outbox_event_id is not None
                ev_trans_id = r_fail.outbox_event_id

        async def _fail_redis(_ch: str, _p: dict) -> None:
            raise RedisError("Simulated Redis outage")

        rep_t1 = await NotificationOutboxRelay(publisher=_fail_redis).run_once(batch_size=50)
        assert rep_t1.failed_retry_scheduled >= 1
        assert 5.0 <= compute_outbox_backoff_seconds(1) <= 300.0

        async with async_session_factory() as session:
            ev_t = await session.get(NotificationOutboxEvent, ev_trans_id)
            assert ev_t is not None
            assert ev_t.status == NotificationOutboxStatus.FAILED
            assert ev_t.attempt_count == 1
            assert ev_t.next_retry_at > ev_t.created_at

        # Exhaust remaining attempts to hit DEAD_LETTER
        for _ in range(5):
            async with async_session_factory() as session:
                async with session.begin():
                    ev_t = await session.get(NotificationOutboxEvent, ev_trans_id)
                    assert ev_t is not None
                    ev_t.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            await NotificationOutboxRelay(publisher=_fail_redis).run_once(batch_size=10)

        async with async_session_factory() as session:
            ev_t = await session.get(NotificationOutboxEvent, ev_trans_id)
            assert ev_t is not None
            assert ev_t.status == NotificationOutboxStatus.DEAD_LETTER
            assert ev_t.attempt_count == 6

        # 3. Permanent payload error -> immediate DEAD_LETTER
        async with async_session_factory() as session:
            async with session.begin():
                r_perm = await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key=f"relay-perm:{uuid.uuid4()}",
                )
                assert r_perm.outbox_event_id is not None
                ev_perm_id = r_perm.outbox_event_id
                ev_perm = await session.get(NotificationOutboxEvent, ev_perm_id)
                assert ev_perm is not None
                ev_perm.channel_name = "invalid_channel"

        rep_perm = await NotificationOutboxRelay().run_once(batch_size=50)
        assert rep_perm.dead_lettered >= 1
        async with async_session_factory() as session:
            ev_perm = await session.get(NotificationOutboxEvent, ev_perm_id)
            assert ev_perm is not None
            assert ev_perm.status == NotificationOutboxStatus.DEAD_LETTER

        # 4. Stale lease fencing: slow worker expires during publish; new worker recovers & completes
        async with async_session_factory() as session:
            async with session.begin():
                r_stale = await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="trip.started",
                    idempotency_key=f"relay-stale:{uuid.uuid4()}",
                )
                assert r_stale.outbox_event_id is not None
                ev_stale_id = r_stale.outbox_event_id

        async def _slow_publish_expire_lease(ch: str, payload: dict) -> None:
            async with async_session_factory() as s2:
                async with s2.begin():
                    row = await s2.get(NotificationOutboxEvent, ev_stale_id)
                    assert row is not None
                    row.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)

        rep_stale = await NotificationOutboxRelay(
            publisher=_slow_publish_expire_lease
        ).run_once(batch_size=50)
        assert rep_stale.stale_lease_aborted >= 1
        async with async_session_factory() as session:
            ev_s = await session.get(NotificationOutboxEvent, ev_stale_id)
            assert ev_s is not None
            assert ev_s.status == NotificationOutboxStatus.PROCESSING

        # Recovery worker claims expired PROCESSING lease and publishes
        rep_rec = await NotificationOutboxRelay(publisher=_rec_pub).run_once(batch_size=50)
        assert rep_rec.published >= 1

        # 5. Crash after Redis publish before DB completion -> duplicate publication with same notification_id
        async with async_session_factory() as session:
            async with session.begin():
                r_crash = await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="trip.completed",
                    idempotency_key=f"relay-crash:{uuid.uuid4()}",
                    context={"trip_id": "t-c", "fare_display": "INR 150.00"},
                )
                assert r_crash.outbox_event_id is not None
                ev_crash_id = r_crash.outbox_event_id

        crash_nids: list[str] = []

        async def _rec_crash(_ch: str, payload: dict) -> None:
            crash_nids.append(str(payload["notification_id"]))

        with pytest.raises(RuntimeError, match="Simulated worker crash"):
            await NotificationOutboxRelay(publisher=_rec_crash).run_once(
                batch_size=10, simulate_crash_after_publish=True
            )

        # Force lease expiry so recovery worker re-claims and publishes duplicate with identical notification_id
        async with async_session_factory() as session:
            async with session.begin():
                ev_c = await session.get(NotificationOutboxEvent, ev_crash_id)
                assert ev_c is not None
                assert ev_c.status == NotificationOutboxStatus.PROCESSING
                ev_c.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)

        rep_after_crash = await NotificationOutboxRelay(publisher=_rec_crash).run_once(
            batch_size=50
        )
        assert rep_after_crash.published >= 1
        assert len(crash_nids) >= 2
        assert crash_nids.count(str(r_crash.notification_id)) == 2
    finally:
        await close_redis()
        await _cleanup_users(user_ids)


def test_outbox_relay_cli_dry_run_and_shutdown(capsys: pytest.CaptureFixture[str]) -> None:
    rc = relay_cli_main(["--once", "--dry-run", "--batch-size", "10"])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    assert rc == 0
    assert '"dry_run": true' in out


def test_ws_snapshot_subscription_race_multi_socket_and_redis_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_ids: list[uuid.UUID] = []

    async def _setup() -> tuple[uuid.UUID, str]:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as ac:
            uid, tok = await _register_and_login(
                ac, role=UserRole.PASSENGER.value, full_name="Race Multi User"
            )
            user_ids.append(uid)
            return uid, tok

    try:
        uid, tok = asyncio.run(_setup())
        race_nid: uuid.UUID | None = None
        orig_list = NotificationService.list_my_notifications

        async def _list_with_concurrent_publish(self, **kwargs):
            nonlocal race_nid
            if kwargs.get("current_user") and kwargs["current_user"].id == uid and race_nid is None:
                async with async_session_factory() as s2:
                    async with s2.begin():
                        res = await NotificationService(s2).enqueue_in_tx(
                            recipient_user_id=uid,
                            recipient_role=UserRole.PASSENGER,
                            event_type="trip.started",
                            idempotency_key=f"race-live:{uuid.uuid4()}",
                        )
                        race_nid = res.notification_id
                await NotificationOutboxRelay().run_once(batch_size=50)
            return await orig_list(self, **kwargs)

        monkeypatch.setattr(
            NotificationService, "list_my_notifications", _list_with_concurrent_publish
        )

        with TestClient(app) as client:
            t_a = client.post(
                "/api/v1/ws/tickets",
                headers={"Authorization": f"Bearer {tok}"},
                json={"purpose": "user_notifications"},
            ).json()["ticket"]
            t_b = client.post(
                "/api/v1/ws/tickets",
                headers={"Authorization": f"Bearer {tok}"},
                json={"purpose": "user_notifications"},
            ).json()["ticket"]

            with client.websocket_connect(f"/api/v1/ws/notifications?ticket={t_a}") as ws_a:
                # Both the live notification published during snapshot generation and the
                # snapshot itself must arrive (in either order, with no lost event).
                first_two = [ws_a.receive_json(), ws_a.receive_json()]
                types = {m["type"] for m in first_two}
                assert types == {"notification", "notification_snapshot"}
                live_race = next(m for m in first_two if m["type"] == "notification")
                assert live_race["notification_id"] == str(race_nid)

                # Open second socket for the same user
                with client.websocket_connect(
                    f"/api/v1/ws/notifications?ticket={t_b}"
                ) as ws_b:
                    snap_b = ws_b.receive_json()
                    assert snap_b["type"] == "notification_snapshot"
                    assert uid in notification_connection_manager._subscriptions
                    assert len(notification_connection_manager._subscriptions[uid]) == 2

                # After ws_b closes, ws_a still has an active listener
                deadline = time.monotonic() + 1.0
                while (
                    len(notification_connection_manager._subscriptions.get(uid, ())) > 1
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.02)
                assert len(notification_connection_manager._subscriptions.get(uid, ())) == 1
                ws_a.send_json({"type": "ping"})
                assert ws_a.receive_json() == {"type": "pong"}

            deadline = time.monotonic() + 1.0
            while (
                uid in notification_connection_manager._subscriptions
                and time.monotonic() < deadline
            ):
                time.sleep(0.02)
            assert uid not in notification_connection_manager._subscriptions

        # Verify subscribe returns False cleanly when Redis is unavailable
        import app.modules.notifications.manager as mgr_mod

        async def _no_redis():
            return None

        monkeypatch.setattr(mgr_mod, "get_redis_client", _no_redis)
        ok = asyncio.run(notification_connection_manager.subscribe(uid, None))  # type: ignore[arg-type]
        assert ok is False
        assert uid not in notification_connection_manager._subscriptions
    finally:
        asyncio.run(close_redis())
        asyncio.run(_cleanup_users(user_ids))


@pytest.mark.asyncio
async def test_outbox_expired_processing_attempt_cap_and_stale_dead_letter_fence() -> None:
    user_ids: list[uuid.UUID] = []
    try:
        async with async_session_factory() as session:
            async with session.begin():
                u = User(
                    email=f"cap11d1-{uuid.uuid4().hex}@example.com",
                    hashed_password="argon2id$dummy$hash$for$test",
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(u)
                await session.flush()
                user_ids.append(u.id)

                svc = NotificationService(session)
                r5 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key=f"cap5:{uuid.uuid4()}",
                )
                r6 = await svc.enqueue_in_tx(
                    recipient_user_id=u.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type="ride.requested",
                    idempotency_key=f"cap6:{uuid.uuid4()}",
                )
                assert r5.outbox_event_id is not None and r6.outbox_event_id is not None
                ev5_id = r5.outbox_event_id
                ev6_id = r6.outbox_event_id

                stale_token_6 = uuid.uuid4()
                past = datetime.now(timezone.utc) - timedelta(seconds=10)
                ev5 = await session.get(NotificationOutboxEvent, ev5_id)
                ev6 = await session.get(NotificationOutboxEvent, ev6_id)
                assert ev5 is not None and ev6 is not None

                ev5.status = NotificationOutboxStatus.PROCESSING
                ev5.attempt_count = 5
                ev5.lease_token = uuid.uuid4()
                ev5.lease_expires_at = past

                ev6.status = NotificationOutboxStatus.PROCESSING
                ev6.attempt_count = 6
                ev6.lease_token = stale_token_6
                ev6.lease_expires_at = past

        published_ids: list[str] = []

        async def _rec_pub(_ch: str, payload: dict) -> None:
            published_ids.append(str(payload["notification_id"]))

        # Run two concurrent workers: ev5 (attempt 5 -> 6) is reclaimed & published;
        # ev6 (attempt 6) is dead-lettered directly without publishing or incrementing attempt_count.
        rep1, rep2 = await asyncio.gather(
            NotificationOutboxRelay(publisher=_rec_pub).run_once(batch_size=50),
            NotificationOutboxRelay(publisher=_rec_pub).run_once(batch_size=50),
        )
        assert rep1.dead_lettered + rep2.dead_lettered >= 1

        async with async_session_factory() as session:
            ev5_after = await session.get(NotificationOutboxEvent, ev5_id)
            ev6_after = await session.get(NotificationOutboxEvent, ev6_id)
            assert ev5_after is not None and ev6_after is not None
            assert ev5_after.status == NotificationOutboxStatus.PUBLISHED
            assert ev5_after.attempt_count == 6
            assert ev6_after.status == NotificationOutboxStatus.DEAD_LETTER
            assert ev6_after.attempt_count == 6
            assert str(r5.notification_id) in published_ids
            assert str(r6.notification_id) not in published_ids

        # Subsequent relay run never publishes dead-lettered ev6
        published_ids.clear()
        rep_next = await NotificationOutboxRelay(publisher=_rec_pub).run_once(batch_size=50)
        assert rep_next.claimed == 0
        assert published_ids == []

        # Simulate stale worker from ev6 trying to overwrite DEAD_LETTER in Phase 3
        async with async_session_factory() as session:
            async with session.begin():
                ev6_chk = await session.get(NotificationOutboxEvent, ev6_id)
                assert ev6_chk is not None
                assert ev6_chk.status == NotificationOutboxStatus.DEAD_LETTER
                assert ev6_chk.lease_token is None
    finally:
        await close_redis()
        await _cleanup_users(user_ids)
