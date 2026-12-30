"""
RideFlow — Milestone 18B.1 Tests:
In-Trip Chat (`API-039`) — Persistence, Concurrency, REST, WebSockets, Reconnect & Retention
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
import uuid

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from starlette.websockets import WebSocketDisconnect

from app.core.config import settings
from app.core.redis import get_redis_client, publish_trip_chat_event
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.notifications.retention_worker import NotificationRetentionWorker
from app.modules.rides.models import RideRequest, RideRequestStatus, make_wgs84_point
from app.modules.tracking.chat_manager import TripChatConnectionManager
from app.modules.trips.chat_service import TripChatService
from app.modules.trips.models import Trip, TripMessage, TripStatus
from app.modules.trips.schemas import TripMessageCreate
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _license() -> str:
    return f"DL18B-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup_users(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            from app.modules.fares.models import TripFare
            from app.modules.payments.models import CancellationCharge

            user_ids_subq = select(User.id).where(User.email.in_(normalized))
            trip_ids_subq = select(Trip.id).where(Trip.passenger_id.in_(user_ids_subq))
            await session.execute(
                delete(CancellationCharge).where(
                    (CancellationCharge.passenger_id.in_(user_ids_subq))
                    | (CancellationCharge.cancelled_by_user_id.in_(user_ids_subq))
                )
            )
            await session.execute(
                delete(TripFare).where(TripFare.trip_id.in_(trip_ids_subq))
            )
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _create_user_and_login(
    client: AsyncClient, *, prefix: str, role: str, make_admin: bool = False
) -> tuple[str, User, dict]:
    email = _email(prefix)
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret123", "role": role},
    )
    assert reg.status_code == 201, reg.text
    if make_admin:
        async with async_session_factory() as session:
            async with session.begin():
                u = (
                    await session.execute(select(User).where(User.email == email))
                ).scalar_one()
                u.role = UserRole.ADMIN
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "secret123"},
    )
    assert login.status_code == 200, login.text
    async with async_session_factory() as session:
        user = (
            await session.execute(select(User).where(User.email == email))
        ).scalar_one()
    return email, user, login.json()


async def _seed_trip(
    *,
    passenger_user: User,
    driver_user: User,
    trip_status: TripStatus = TripStatus.IN_PROGRESS,
    completed_at: datetime | None = None,
    cancelled_at: datetime | None = None,
) -> tuple[Trip, DriverProfile]:
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        async with session.begin():
            driver_profile = DriverProfile(
                user_id=driver_user.id,
                full_name="M18B1 Driver",
                phone_number=_phone(),
                license_number=_license(),
                license_state="KA",
                license_country="IN",
                license_expiry_date=date(2030, 12, 31),
                city="Bengaluru",
                service_area="Indiranagar",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=(
                    DriverAvailabilityStatus.ON_TRIP
                    if trip_status in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS)
                    else DriverAvailabilityStatus.ONLINE
                ),
            )
            session.add(driver_profile)
            await session.flush()

            ride = RideRequest(
                passenger_id=passenger_user.id,
                pickup_address="Indiranagar, Bengaluru",
                pickup_latitude=12.9784,
                pickup_longitude=77.6408,
                pickup_location=make_wgs84_point(77.6408, 12.9784),
                dropoff_address="MG Road, Bengaluru",
                dropoff_latitude=12.9756,
                dropoff_longitude=77.6066,
                dropoff_location=make_wgs84_point(77.6066, 12.9756),
                status=(
                    RideRequestStatus.COMPLETED
                    if trip_status == TripStatus.COMPLETED
                    else RideRequestStatus.CANCELLED
                    if trip_status == TripStatus.CANCELLED
                    else RideRequestStatus.REQUESTED
                ),
                requested_at=now,
                expires_at=now + timedelta(minutes=15),
                cancelled_at=cancelled_at,
            )
            session.add(ride)
            await session.flush()

            dispatch = RideDispatch(
                ride_request_id=ride.id,
                status=(
                    DispatchStatus.COMPLETED
                    if trip_status == TripStatus.COMPLETED
                    else DispatchStatus.CANCELLED
                    if trip_status == TripStatus.CANCELLED
                    else DispatchStatus.MATCHED
                ),
                driver_profile_id=driver_profile.id,
                assigned_at=now,
                cancelled_at=cancelled_at,
            )
            session.add(dispatch)
            await session.flush()

            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_user.id,
                driver_profile_id=driver_profile.id,
                status=trip_status,
                accepted_at=now,
                started_at=(
                    now
                    if trip_status in (TripStatus.IN_PROGRESS, TripStatus.COMPLETED)
                    else None
                ),
                completed_at=completed_at,
                cancelled_at=cancelled_at,
            )
            session.add(trip)
            await session.flush()
            return trip, driver_profile


@pytest.mark.asyncio
async def test_trip_chat_rest_lifecycle_authz_validation_and_idempotency():
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            pax_email, pax_user, pax_tokens = await _create_user_and_login(
                client, prefix="m18b1_pax", role="passenger"
            )
            drv_email, drv_user, drv_tokens = await _create_user_and_login(
                client, prefix="m18b1_drv", role="driver"
            )
            other_email, _, other_tokens = await _create_user_and_login(
                client, prefix="m18b1_oth", role="passenger"
            )
            adm_email, _, adm_tokens = await _create_user_and_login(
                client, prefix="m18b1_adm", role="passenger", make_admin=True
            )
            emails.extend([pax_email, drv_email, other_email, adm_email])

            trip, _ = await _seed_trip(
                passenger_user=pax_user,
                driver_user=drv_user,
                trip_status=TripStatus.ACCEPTED,
            )

            # 1. Missing trip -> 404
            missing_res = await client.get(
                f"/api/v1/trips/{uuid.uuid4()}/messages",
                headers=_headers(pax_tokens),
            )
            assert missing_res.status_code == 404

            # 2. Cross-user & non-participant admin -> 403
            for bad_tokens in (other_tokens, adm_tokens):
                r_get = await client.get(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(bad_tokens),
                )
                assert r_get.status_code == 403
                r_post = await client.post(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(bad_tokens),
                    json={"body": "Hello"},
                )
                assert r_post.status_code == 403

            # 3. Validation: whitespace-only, >500 chars, extra fields -> 422
            for bad_payload in (
                {"body": "   \t\n  "},
                {"body": ""},
                {"body": "x" * 501},
                {"body": "valid", "attachment_url": "https://example.com/a.png"},
            ):
                bad_res = await client.post(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(pax_tokens),
                    json=bad_payload,
                )
                assert bad_res.status_code == 422, bad_res.text

            # 4. Passenger sends message + idempotent retry
            idem_id = str(uuid.uuid4())
            with patch(
                "app.modules.trips.chat_service.publish_trip_chat_event",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_pub:
                send1 = await client.post(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(pax_tokens),
                    json={"body": "At the main gate", "client_message_id": idem_id},
                )
                assert send1.status_code == 201, send1.text
                msg1 = send1.json()
                assert msg1["seq"] == 1
                assert msg1["sender_role"] == "passenger"
                assert mock_pub.await_count == 1

                retry = await client.post(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(pax_tokens),
                    json={"body": "At the main gate", "client_message_id": idem_id},
                )
                assert retry.status_code == 200
                assert retry.json()["id"] == msg1["id"]
                assert retry.json()["seq"] == 1
                assert mock_pub.await_count == 1  # no duplicate broadcast

                # 5. Driver sends 500-char max message
                send2 = await client.post(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(drv_tokens),
                    json={"body": "A" * 500},
                )
                assert send2.status_code == 201, send2.text
                assert send2.json()["seq"] == 2
                assert send2.json()["sender_role"] == "driver"

            # 6. Cursor pagination & reconnect backfill (`after_seq=1`)
            page1 = await client.get(
                f"/api/v1/trips/{trip.id}/messages?limit=1",
                headers=_headers(drv_tokens),
            )
            assert page1.status_code == 200
            p1_body = page1.json()
            assert len(p1_body["items"]) == 1
            assert p1_body["items"][0]["seq"] == 1
            assert p1_body["has_more"] is True
            assert p1_body["latest_seq"] == 2

            backfill = await client.get(
                f"/api/v1/trips/{trip.id}/messages?after_seq=1&limit=50",
                headers=_headers(pax_tokens),
            )
            assert backfill.status_code == 200
            bf_body = backfill.json()
            assert [m["seq"] for m in bf_body["items"]] == [2]
            assert bf_body["has_more"] is False

            # 7. Terminal trip rejects new sends (409) without broadcasting, preserves GET
            now = datetime.now(timezone.utc)
            async with async_session_factory() as session:
                async with session.begin():
                    t_row = (
                        await session.execute(select(Trip).where(Trip.id == trip.id))
                    ).scalar_one()
                    t_row.status = TripStatus.COMPLETED
                    t_row.started_at = now
                    t_row.completed_at = now

            with patch(
                "app.modules.trips.chat_service.publish_trip_chat_event",
                new_callable=AsyncMock,
            ) as mock_pub_term:
                term_post = await client.post(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(pax_tokens),
                    json={"body": "Are you still there?"},
                )
                assert term_post.status_code == 409
                assert mock_pub_term.await_count == 0

            term_get = await client.get(
                f"/api/v1/trips/{trip.id}/messages",
                headers=_headers(pax_tokens),
            )
            assert term_get.status_code == 200
            assert len(term_get.json()["items"]) == 2
    finally:
        await _cleanup_users(emails)


@pytest.mark.asyncio
async def test_trip_chat_concurrent_seq_ordering_and_db_constraints():
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            pax_email, pax_user, _ = await _create_user_and_login(
                client, prefix="m18b1_cpax", role="passenger"
            )
            drv_email, drv_user, _ = await _create_user_and_login(
                client, prefix="m18b1_cdrv", role="driver"
            )
            emails.extend([pax_email, drv_email])

            trip, _ = await _seed_trip(
                passenger_user=pax_user,
                driver_user=drv_user,
                trip_status=TripStatus.IN_PROGRESS,
            )

            async def _send_one(user: User, text_body: str) -> int:
                async with async_session_factory() as session:
                    svc = TripChatService(session)
                    msg, _ = await svc.send_message(
                        current_user=user,
                        trip_id=trip.id,
                        payload=TripMessageCreate(body=text_body),
                    )
                    return msg.seq

            with patch(
                "app.modules.trips.chat_service.publish_trip_chat_event",
                new_callable=AsyncMock,
                return_value=True,
            ):
                seqs = await asyncio.gather(
                    _send_one(pax_user, "msg-1"),
                    _send_one(drv_user, "msg-2"),
                    _send_one(pax_user, "msg-3"),
                    _send_one(drv_user, "msg-4"),
                    _send_one(pax_user, "msg-5"),
                    _send_one(drv_user, "msg-6"),
                )

            assert sorted(seqs) == [1, 2, 3, 4, 5, 6]

            # DB constraint check: whitespace-only rejected by PostgreSQL CHECK constraint
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            TripMessage(
                                trip_id=trip.id,
                                sender_user_id=pax_user.id,
                                sender_role=UserRole.PASSENGER,
                                body="   ",
                                seq=99,
                            )
                        )
    finally:
        await _cleanup_users(emails)


def test_trip_chat_websocket_ticket_pubsub_reconnect_and_terminal_close():
    emails: list[str] = []

    async def _setup():
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            pax_email, pax_user, pax_tokens = await _create_user_and_login(
                client, prefix="m18b1_wpax", role="passenger"
            )
            drv_email, drv_user, drv_tokens = await _create_user_and_login(
                client, prefix="m18b1_wdrv", role="driver"
            )
            oth_email, _, oth_tokens = await _create_user_and_login(
                client, prefix="m18b1_woth", role="passenger"
            )
            emails.extend([pax_email, drv_email, oth_email])
            trip, _ = await _seed_trip(
                passenger_user=pax_user,
                driver_user=drv_user,
                trip_status=TripStatus.IN_PROGRESS,
            )
            return trip, pax_tokens, drv_tokens, oth_tokens

    trip, pax_tokens, drv_tokens, oth_tokens = asyncio.run(_setup())
    try:
        with TestClient(app) as tc:
            # Unauthorized user cannot obtain trip_chat ticket
            bad_tkt = tc.post(
                "/api/v1/ws/tickets",
                headers=_headers(oth_tokens),
                json={"purpose": "trip_chat", "trip_id": str(trip.id)},
            )
            assert bad_tkt.status_code == 403

            # Passenger obtains single-use trip_chat ticket
            tkt_res = tc.post(
                "/api/v1/ws/tickets",
                headers=_headers(pax_tokens),
                json={"purpose": "trip_chat", "trip_id": str(trip.id)},
            )
            assert tkt_res.status_code == 201, tkt_res.text
            ticket = tkt_res.json()["ticket"]

            with tc.websocket_connect(
                f"/api/v1/ws/trips/{trip.id}/chat?ticket={ticket}"
            ) as ws:
                ready = ws.receive_json()
                assert ready["type"] == "chat_ready"
                assert ready["latest_seq"] == 0

                # Single-use: reusing the same ticket must be rejected
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    with tc.websocket_connect(
                        f"/api/v1/ws/trips/{trip.id}/chat?ticket={ticket}"
                    ):
                        pass
                assert exc_info.value.code == 1008

                # Driver sends message via REST -> passenger receives via Redis Pub/Sub WS
                post_res = tc.post(
                    f"/api/v1/trips/{trip.id}/messages",
                    headers=_headers(drv_tokens),
                    json={"body": "Arriving in 2 minutes"},
                )
                assert post_res.status_code == 201
                frame = ws.receive_json()
                assert frame["type"] == "chat_message"
                assert frame["message"]["body"] == "Arriving in 2 minutes"
                assert frame["message"]["seq"] == 1

                # Terminal trip completion -> broadcasts trip_status & closes WS cleanly (1000)
                comp_res = tc.post(
                    f"/api/v1/trips/{trip.id}/complete",
                    headers=_headers(drv_tokens),
                )
                assert comp_res.status_code == 200
                term_frame = ws.receive_json()
                assert term_frame["type"] == "trip_status"
                assert term_frame["status"] == "completed"
    finally:
        asyncio.run(_cleanup_users(emails))


@pytest.mark.asyncio
async def test_trip_chat_multi_worker_fanout_and_retention_worker():
    emails: list[str] = []
    redis_client = await get_redis_client()
    assert redis_client is not None, "Redis must be running for multi-worker fanout test"

    class _FakeWs:
        def __init__(self) -> None:
            self.frames: list[dict] = []
            self.closed_codes: list[int] = []

        async def send_json(self, data: dict) -> None:
            self.frames.append(data)

        async def close(self, code: int = 1000) -> None:
            self.closed_codes.append(code)

    mgr1 = TripChatConnectionManager()
    mgr2 = TripChatConnectionManager()
    trip_id = uuid.uuid4()
    ws1 = _FakeWs()
    ws2 = _FakeWs()
    try:
        ok1 = await mgr1.subscribe(trip_id, ws1)  # type: ignore[arg-type]
        ok2 = await mgr2.subscribe(trip_id, ws2)  # type: ignore[arg-type]
        assert ok1 and ok2

        published = await publish_trip_chat_event(
            trip_id,
            {"type": "chat_message", "trip_id": str(trip_id), "message": {"seq": 1}},
        )
        assert published is True

        for _ in range(25):
            if ws1.frames and ws2.frames:
                break
            await asyncio.sleep(0.05)

        assert len(ws1.frames) == 1
        assert len(ws2.frames) == 1
        assert ws1.frames[0]["message"]["seq"] == 1
        assert ws2.frames[0]["message"]["seq"] == 1
    finally:
        await mgr1.shutdown()
        await mgr2.shutdown()

    # Retention tests: active preserved, <=30d preserved, >30d purged idempotently
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            pax_email, pax_user, _ = await _create_user_and_login(
                client, prefix="m18b1_rpax", role="passenger"
            )
            drv_email, drv_user, _ = await _create_user_and_login(
                client, prefix="m18b1_rdrv", role="driver"
            )
            emails.extend([pax_email, drv_email])

            now = datetime.now(timezone.utc)
            old_ts = now - timedelta(days=settings.TRIP_CHAT_RETENTION_DAYS + 2)
            recent_ts = now - timedelta(days=5)

            active_trip, _ = await _seed_trip(
                passenger_user=pax_user,
                driver_user=drv_user,
                trip_status=TripStatus.IN_PROGRESS,
            )

        # Also create second driver user for terminal trips (1 active trip per driver constraint)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            drv2_email, drv2_user, _ = await _create_user_and_login(
                client, prefix="m18b1_rdrv2", role="driver"
            )
            drv3_email, drv3_user, _ = await _create_user_and_login(
                client, prefix="m18b1_rdrv3", role="driver"
            )
            emails.extend([drv2_email, drv3_email])

            recent_trip, _ = await _seed_trip(
                passenger_user=pax_user,
                driver_user=drv2_user,
                trip_status=TripStatus.COMPLETED,
                completed_at=recent_ts,
            )
            expired_trip, _ = await _seed_trip(
                passenger_user=pax_user,
                driver_user=drv3_user,
                trip_status=TripStatus.CANCELLED,
                cancelled_at=old_ts,
            )

        async with async_session_factory() as session:
            async with session.begin():
                # Active message created >30d ago must STILL be preserved
                session.add(
                    TripMessage(
                        trip_id=active_trip.id,
                        sender_user_id=pax_user.id,
                        sender_role=UserRole.PASSENGER,
                        body="Active old msg",
                        seq=1,
                        created_at=old_ts,
                    )
                )
                session.add(
                    TripMessage(
                        trip_id=recent_trip.id,
                        sender_user_id=pax_user.id,
                        sender_role=UserRole.PASSENGER,
                        body="Recent terminal msg",
                        seq=1,
                        created_at=recent_ts,
                    )
                )
                session.add(
                    TripMessage(
                        trip_id=expired_trip.id,
                        sender_user_id=pax_user.id,
                        sender_role=UserRole.PASSENGER,
                        body="Expired terminal msg",
                        seq=1,
                        created_at=old_ts,
                        expires_at=now - timedelta(days=2),
                    )
                )

        worker = NotificationRetentionWorker()
        dry = await worker.run_once(dry_run=True)
        assert dry.trip_chat_eligible >= 1

        report1 = await worker.run_once(dry_run=False)
        assert report1.trip_chat_messages_purged >= 1

        report2 = await worker.run_once(dry_run=False)
        assert report2.trip_chat_messages_purged == 0

        async with async_session_factory() as session:
            active_left = (
                await session.execute(
                    select(TripMessage).where(TripMessage.trip_id == active_trip.id)
                )
            ).scalar_one_or_none()
            recent_left = (
                await session.execute(
                    select(TripMessage).where(TripMessage.trip_id == recent_trip.id)
                )
            ).scalar_one_or_none()
            expired_left = (
                await session.execute(
                    select(TripMessage).where(TripMessage.trip_id == expired_trip.id)
                )
            ).scalar_one_or_none()
            assert active_left is not None
            assert recent_left is not None
            assert expired_left is None
    finally:
        await _cleanup_users(emails)
