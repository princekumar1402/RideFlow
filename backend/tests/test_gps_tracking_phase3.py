"""
RideFlow — Milestone 9 Phase 3 Tests:
Real-Time WebSockets, Redis Pub/Sub, Heartbeats & Trip Lifecycle Events
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import time
from unittest.mock import AsyncMock, patch
import uuid

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select
from starlette.websockets import WebSocketDisconnect

import app.modules.auth.models  # noqa: F401
from app.core.config import settings
from app.core.redis import (
    atomic_upsert_driver_location,
    driver_location_redis_key,
    get_redis_client,
    publish_trip_event,
)
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.rides.models import RideRequest, RideRequestStatus, make_wgs84_point
from app.modules.tracking.manager import TripConnectionManager, trip_connection_manager
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _plate() -> str:
    return f"M9P3-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL93-{uuid.uuid4().hex[:8].upper()}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup_async(
    emails: list[str], driver_profile_ids: list[uuid.UUID] | None = None
) -> None:
    if emails:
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
    if driver_profile_ids:
        client = await get_redis_client()
        if client is not None:
            keys = [driver_location_redis_key(pid) for pid in driver_profile_ids]
            await client.delete(*keys)


async def _setup_user_async(
    *, prefix: str, role: str, make_admin: bool = False
) -> tuple[str, User]:
    email = _email(prefix)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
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
            u = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
        return login.json()["access_token"], u


async def _setup_driver_async(
    *,
    prefix: str,
    availability: DriverAvailabilityStatus = DriverAvailabilityStatus.ONLINE,
    approval: DriverApprovalStatus = DriverApprovalStatus.APPROVED,
    license_expiry: date | None = None,
    vehicle_verified: VehicleVerificationStatus = VehicleVerificationStatus.VERIFIED,
) -> tuple[str, User, DriverProfile]:
    tok, user = await _setup_user_async(prefix=prefix, role="driver")
    async with async_session_factory() as session:
        async with session.begin():
            profile = DriverProfile(
                user_id=user.id,
                full_name="Driver M9P3",
                phone_number=_phone(),
                license_number=_license(),
                license_state="CA",
                license_country="US",
                license_expiry_date=license_expiry or (date.today() + timedelta(days=365)),
                city="San Francisco",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=approval,
                availability_status=availability,
            )
            session.add(profile)
            await session.flush()
            vehicle = Vehicle(
                driver_profile_id=profile.id,
                make="Toyota",
                model="Prius",
                year=2023,
                color="Blue",
                registration_number=_plate(),
                vehicle_type=VehicleType.SEDAN,
                seating_capacity=4,
                is_primary=True,
                is_active=True,
                verification_status=vehicle_verified,
            )
            session.add(vehicle)
    return tok, user, profile


async def _setup_trip_async(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    status: TripStatus,
) -> tuple[RideRequest, RideDispatch, Trip]:
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        async with session.begin():
            ride = RideRequest(
                passenger_id=passenger_id,
                pickup_address="100 Market St, San Francisco, CA",
                pickup_latitude=37.7749,
                pickup_longitude=-122.4194,
                pickup_location=make_wgs84_point(-122.4194, 37.7749),
                dropoff_address="200 Mission St, San Francisco, CA",
                dropoff_latitude=37.7849,
                dropoff_longitude=-122.4094,
                dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                status=RideRequestStatus.REQUESTED,
                expires_at=now + timedelta(minutes=15),
            )
            session.add(ride)
            await session.flush()
            dispatch = RideDispatch(
                ride_request_id=ride.id,
                driver_profile_id=driver_profile_id,
                status=DispatchStatus.MATCHED,
                assigned_at=now,
            )
            session.add(dispatch)
            await session.flush()
            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_id,
                driver_profile_id=driver_profile_id,
                status=status,
                accepted_at=(
                    now
                    if status in (TripStatus.ACCEPTED, TripStatus.IN_PROGRESS)
                    else None
                ),
                started_at=now if status == TripStatus.IN_PROGRESS else None,
            )
            session.add(trip)
            await session.flush()
            return ride, dispatch, trip


# ===========================================================================
# 1. Driver GPS WebSocket Tests
# ===========================================================================
class TestDriverLocationWebSocket:
    def test_driver_ws_auth_eligibility_ingestion_errors_and_redis_outage(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async def _prep():
            tok_on, u_on, p_on = await _setup_driver_async(
                prefix="ws_drv_on", availability=DriverAvailabilityStatus.ONLINE
            )
            tok_unapp, u_unapp, p_unapp = await _setup_driver_async(
                prefix="ws_drv_unapp",
                availability=DriverAvailabilityStatus.OFFLINE,
                approval=DriverApprovalStatus.PENDING,
            )
            tok_exp, u_exp, p_exp = await _setup_driver_async(
                prefix="ws_drv_exp", license_expiry=date.today() - timedelta(days=1)
            )
            tok_unv, u_unv, p_unv = await _setup_driver_async(
                prefix="ws_drv_unv", vehicle_verified=VehicleVerificationStatus.PENDING
            )
            return (
                (tok_on, u_on, p_on),
                (tok_unapp, u_unapp, p_unapp),
                (tok_exp, u_exp, p_exp),
                (tok_unv, u_unv, p_unv),
            )

        (
            (tok_on, u_on, p_on),
            (tok_unapp, u_unapp, p_unapp),
            (tok_exp, u_exp, p_exp),
            (tok_unv, u_unv, p_unv),
        ) = asyncio.run(_prep())
        emails.extend([u_on.email, u_unapp.email, u_exp.email, u_unv.email])
        prof_ids.extend([p_on.id, p_unapp.id, p_exp.id, p_unv.id])

        try:
            with TestClient(app) as client:
                # 1. Unapproved, expired license, unverified vehicle rejected at ticket issuance (409)
                for bad_tok in (tok_unapp, tok_exp, tok_unv):
                    r_bad = client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "driver_location"},
                        headers={"Authorization": f"Bearer {bad_tok}"},
                    )
                    assert r_bad.status_code == 409

                # 2. Missing / invalid ticket rejected before accept (1008)
                with pytest.raises(WebSocketDisconnect) as exc_info:
                    with client.websocket_connect("/api/v1/ws/drivers/location"):
                        pass
                assert exc_info.value.code == 1008

                with pytest.raises(WebSocketDisconnect) as exc_info2:
                    with client.websocket_connect(
                        "/api/v1/ws/drivers/location?ticket=invalid_ticket_1234567890"
                    ):
                        pass
                assert exc_info2.value.code == 1008

                # 3. Valid driver ticket connects, receives `connected`, ingests valid & invalid frames
                r_tkt = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "driver_location"},
                    headers={"Authorization": f"Bearer {tok_on}"},
                )
                assert r_tkt.status_code == 201
                ticket = r_tkt.json()["ticket"]

                with client.websocket_connect(
                    f"/api/v1/ws/drivers/location?ticket={ticket}"
                ) as ws:
                    hello = ws.receive_json()
                    assert hello["type"] == "connected"
                    assert hello["driver_profile_id"] == str(p_on.id)

                    # Ping / pong
                    ws.send_json({"type": "ping"})
                    assert ws.receive_json() == {"type": "pong"}

                    # Malformed JSON & invalid coords -> error frame (connection stays open)
                    ws.send_text("{bad json")
                    assert ws.receive_json()["code"] == "invalid_json"

                    ws.send_json({"latitude": 95.0, "longitude": -122.4})
                    assert ws.receive_json()["code"] == "validation_error"

                    # Valid GPS frame -> ack
                    ws.send_json(
                        {
                            "latitude": 37.7749,
                            "longitude": -122.4194,
                            "accuracy_meters": 5.0,
                            "speed_mps": 10.0,
                            "heading_deg": 90.0,
                        }
                    )
                    ack = ws.receive_json()
                    assert ack["type"] == "ack"
                    assert ack["status"] == "updated"
                    assert ack["persisted_to_db"] is True

                    # Redis unavailable -> explicit error frame, never falsely acks live broadcast
                    with patch(
                        "app.core.redis.get_redis_client",
                        new=AsyncMock(return_value=None),
                    ):
                        ws.send_json(
                            {
                                "latitude": 37.7751,
                                "longitude": -122.4192,
                                "accuracy_meters": 5.0,
                            }
                        )
                        err = ws.receive_json()
                        assert err["type"] == "error"
                        assert err["code"] == "live_transport_unavailable"
                        assert err["persisted_to_db"] is True
                        assert err["live_broadcast_sent"] is False

                # 4. Reusing consumed ticket is rejected (1008)
                with pytest.raises(WebSocketDisconnect) as exc_reuse:
                    with client.websocket_connect(
                        f"/api/v1/ws/drivers/location?ticket={ticket}"
                    ):
                        pass
                assert exc_reuse.value.code == 1008
        finally:
            asyncio.run(_cleanup_async(emails, prof_ids))


# ===========================================================================
# 2. Passenger Tracking WebSocket, Pub/Sub & Terminal Lifecycle Events
# ===========================================================================
class TestPassengerTrackingWebSocketAndLifecycle:
    def test_passenger_ws_snapshot_live_pubsub_isolation_and_terminal_close(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async def _prep():
            tok_pax, u_pax = await _setup_user_async(prefix="ws_pax", role="passenger")
            tok_opax, u_opax = await _setup_user_async(prefix="ws_opax", role="passenger")
            tok_adm, u_adm = await _setup_user_async(
                prefix="ws_adm", role="passenger", make_admin=True
            )
            tok_drv, u_drv, p_drv = await _setup_driver_async(
                prefix="ws_drv", availability=DriverAvailabilityStatus.ON_TRIP
            )
            tok_drv2, u_drv2, p_drv2 = await _setup_driver_async(
                prefix="ws_drv2", availability=DriverAvailabilityStatus.ON_TRIP
            )
            _, _, trip1 = await _setup_trip_async(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )
            _, _, trip2 = await _setup_trip_async(
                passenger_id=u_opax.id,
                driver_profile_id=p_drv2.id,
                status=TripStatus.IN_PROGRESS,
            )
            return (
                (tok_pax, u_pax),
                (tok_opax, u_opax),
                (tok_adm, u_adm),
                (tok_drv, u_drv, p_drv),
                (tok_drv2, u_drv2, p_drv2),
                trip1,
                trip2,
            )

        (
            (tok_pax, u_pax),
            (tok_opax, u_opax),
            (tok_adm, u_adm),
            (tok_drv, u_drv, p_drv),
            (tok_drv2, u_drv2, p_drv2),
            trip1,
            trip2,
        ) = asyncio.run(_prep())
        emails.extend([u_pax.email, u_opax.email, u_adm.email, u_drv.email, u_drv2.email])
        prof_ids.extend([p_drv.id, p_drv2.id])

        try:
            with TestClient(app) as client:
                # 1. Wrong trip ticket -> 1008
                r_t2 = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip2.id)},
                    headers={"Authorization": f"Bearer {tok_opax}"},
                )
                assert r_t2.status_code == 201
                with pytest.raises(WebSocketDisconnect) as exc_mismatch:
                    with client.websocket_connect(
                        f"/api/v1/ws/trips/{trip1.id}/tracking?ticket={r_t2.json()['ticket']}"
                    ):
                        pass
                assert exc_mismatch.value.code == 1008

                # 2. Issue tickets for passenger, admin, and driver WS
                t_pax = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip1.id)},
                    headers={"Authorization": f"Bearer {tok_pax}"},
                ).json()["ticket"]
                t_adm = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip1.id)},
                    headers={"Authorization": f"Bearer {tok_adm}"},
                ).json()["ticket"]
                t_drv = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "driver_location"},
                    headers={"Authorization": f"Bearer {tok_drv}"},
                ).json()["ticket"]

                # 3. Multiple clients on Trip 1 receive snapshot + live location_update from driver WS
                with client.websocket_connect(
                    f"/api/v1/ws/trips/{trip1.id}/tracking?ticket={t_pax}"
                ) as ws_pax, client.websocket_connect(
                    f"/api/v1/ws/trips/{trip1.id}/tracking?ticket={t_adm}"
                ) as ws_adm, client.websocket_connect(
                    f"/api/v1/ws/drivers/location?ticket={t_drv}"
                ) as ws_drv:
                    snap_p = ws_pax.receive_json()
                    snap_a = ws_adm.receive_json()
                    assert snap_p["type"] == "snapshot"
                    assert snap_p["trip_id"] == str(trip1.id)
                    assert snap_a["type"] == "snapshot"
                    assert ws_drv.receive_json()["type"] == "connected"

                    # Driver sends GPS update -> Redis Pub/Sub -> both passenger & admin receive it
                    ws_drv.send_json(
                        {
                            "latitude": 37.7765,
                            "longitude": -122.4175,
                            "accuracy_meters": 4.0,
                        }
                    )
                    ack = ws_drv.receive_json()
                    assert ack["type"] == "ack"
                    assert ack["live_broadcast_sent"] is True

                    upd_p = ws_pax.receive_json()
                    upd_a = ws_adm.receive_json()
                    assert upd_p["type"] == "location_update"
                    assert upd_p["latitude"] == pytest.approx(37.7765, abs=1e-5)
                    assert upd_a["type"] == "location_update"
                    assert upd_a["trip_id"] == str(trip1.id)

                    # 4. Complete Trip -> post-commit trip_status frame + clean WS close (1000)
                    r_comp = client.post(
                        f"/api/v1/trips/{trip1.id}/complete",
                        headers={"Authorization": f"Bearer {tok_drv}"},
                    )
                    assert r_comp.status_code == 200, r_comp.text

                    term_p = ws_pax.receive_json()
                    assert term_p["type"] == "trip_status"
                    assert term_p["status"] == "completed"

                    with pytest.raises(WebSocketDisconnect) as exc_closed:
                        ws_pax.receive_json()
                    assert exc_closed.value.code == 1000

                # 5. Subscription cleanup verified (no leaked tasks or subscriptions)
                for _ in range(10):
                    if trip1.id not in trip_connection_manager._subscriptions:
                        break
                    time.sleep(0.05)
                assert trip1.id not in trip_connection_manager._subscriptions
                assert trip1.id not in trip_connection_manager._listener_tasks

                # 6. Terminal Trip rejects new tickets (409) and REST tracking (409)
                assert (
                    client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "trip_tracking", "trip_id": str(trip1.id)},
                        headers={"Authorization": f"Bearer {tok_pax}"},
                    ).status_code
                    == 409
                )
                assert (
                    client.get(
                        f"/api/v1/trips/{trip1.id}/driver-location",
                        headers={"Authorization": f"Bearer {tok_pax}"},
                    ).status_code
                    == 409
                )
        finally:
            asyncio.run(_cleanup_async(emails, prof_ids))

    def test_heartbeat_stale_detection_multi_worker_and_stale_redis_vs_newer_pg(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async def _prep():
            tok_pax, u_pax = await _setup_user_async(prefix="ws_hb_pax", role="passenger")
            tok_drv, u_drv, p_drv = await _setup_driver_async(
                prefix="ws_hb_drv", availability=DriverAvailabilityStatus.ON_TRIP
            )
            _, _, trip = await _setup_trip_async(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )
            # Seed stale Redis location (60s old) and newer PG location (2s old)
            now = datetime.now(timezone.utc)
            stale_ts = now - timedelta(seconds=60)
            fresh_ts = now - timedelta(seconds=2)
            await atomic_upsert_driver_location(
                driver_profile_id=p_drv.id,
                latitude=37.7700,
                longitude=-122.4100,
                accuracy_meters=10.0,
                speed_mps=0.0,
                heading_deg=0.0,
                recorded_at_ms=int(stale_ts.timestamp() * 1000),
                updated_at_ms=int(stale_ts.timestamp() * 1000),
                trip_id=trip.id,
                ttl_seconds=120,
            )
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        DriverLocation(
                            driver_profile_id=p_drv.id,
                            latitude=37.7799,
                            longitude=-122.4199,
                            accuracy_meters=5.0,
                            recorded_at=fresh_ts,
                            updated_at=fresh_ts,
                        )
                    )
            return (tok_pax, u_pax), (tok_drv, u_drv, p_drv), trip

        (tok_pax, u_pax), (tok_drv, u_drv, p_drv), trip = asyncio.run(_prep())
        emails.extend([u_pax.email, u_drv.email])
        prof_ids.append(p_drv.id)

        try:
            with TestClient(app) as client:
                # 1. Stale Redis cache vs. newer PostgreSQL -> returns newer PG & heals Redis
                r_heal = client.get(
                    f"/api/v1/trips/{trip.id}/driver-location",
                    headers={"Authorization": f"Bearer {tok_pax}"},
                )
                assert r_heal.status_code == 200
                body = r_heal.json()
                assert body["source"] == "postgres_fallback"
                assert body["latitude"] == pytest.approx(37.7799, abs=1e-5)

                # Subsequent call now hits healed Redis
                r_healed = client.get(
                    f"/api/v1/trips/{trip.id}/driver-location",
                    headers={"Authorization": f"Bearer {tok_pax}"},
                )
                assert r_healed.status_code == 200
                assert r_healed.json()["source"] == "redis"
                assert r_healed.json()["latitude"] == pytest.approx(37.7799, abs=1e-5)

                # 2. Heartbeat & stale status frame on passenger WS
                t_pax = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                    headers={"Authorization": f"Bearer {tok_pax}"},
                ).json()["ticket"]

                with patch.object(
                    settings, "TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS", 0.15
                ), patch.object(settings, "TRACKING_STALE_THRESHOLD_SECONDS", 4):
                    with client.websocket_connect(
                        f"/api/v1/ws/trips/{trip.id}/tracking?ticket={t_pax}"
                    ) as ws:
                        snap = ws.receive_json()
                        assert snap["type"] == "snapshot"
                        assert snap["freshness_status"] == "live"
                        seen_hb = False
                        seen_stale = False
                        for _ in range(40):
                            msg = ws.receive_json()
                            if msg.get("type") == "heartbeat":
                                seen_hb = True
                                ws.send_json({"type": "pong"})
                            elif msg == {"type": "status", "freshness": "stale"}:
                                seen_stale = True
                            if seen_hb and seen_stale:
                                break
                        assert seen_hb and seen_stale

                # 3. Multi-worker simulation: two independent TripConnectionManager instances
                async def _multi_worker_test():
                    w1 = TripConnectionManager()
                    w2 = TripConnectionManager()
                    ws1 = AsyncMock()
                    ws2 = AsyncMock()
                    assert await w1.subscribe(trip.id, ws1) is True
                    assert await w2.subscribe(trip.id, ws2) is True
                    await asyncio.sleep(0.15)
                    assert await publish_trip_event(
                        trip.id, {"type": "location_update", "latitude": 37.78}
                    )
                    await asyncio.sleep(0.15)
                    ws1.send_json.assert_awaited()
                    ws2.send_json.assert_awaited()
                    await w1.unsubscribe(trip.id, ws1)
                    await w2.unsubscribe(trip.id, ws2)

                asyncio.run(_multi_worker_test())

                # 4. Ride cancellation publishes trip_status=cancelled (even if Redis is down, DB commits)
                with patch(
                    "app.core.redis.publish_trip_event",
                    new=AsyncMock(return_value=False),
                ) as mock_pub:
                    r_cancel = client.post(
                        f"/api/v1/trips/{trip.id}/cancel",
                        json={"cancellation_reason": "Changed plans"},
                        headers={"Authorization": f"Bearer {tok_pax}"},
                    )
                    assert r_cancel.status_code == 200
                    assert r_cancel.json()["status"] == "cancelled"
                    mock_pub.assert_awaited_once()
        finally:
            asyncio.run(_cleanup_async(emails, prof_ids))

    def test_continuous_updates_prevent_stale_then_stale_when_stopped(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async def _prep():
            tok_pax, u_pax = await _setup_user_async(prefix="ws_cont_pax", role="passenger")
            tok_drv, u_drv, p_drv = await _setup_driver_async(
                prefix="ws_cont_drv", availability=DriverAvailabilityStatus.ON_TRIP
            )
            _, _, trip = await _setup_trip_async(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )
            now = datetime.now(timezone.utc)
            await atomic_upsert_driver_location(
                driver_profile_id=p_drv.id,
                latitude=37.7749,
                longitude=-122.4194,
                accuracy_meters=5.0,
                speed_mps=10.0,
                heading_deg=90.0,
                recorded_at_ms=int(now.timestamp() * 1000),
                updated_at_ms=int(now.timestamp() * 1000),
                trip_id=trip.id,
                ttl_seconds=120,
            )
            return (tok_pax, u_pax), (tok_drv, u_drv, p_drv), trip

        (tok_pax, u_pax), (tok_drv, u_drv, p_drv), trip = asyncio.run(_prep())
        emails.extend([u_pax.email, u_drv.email])
        prof_ids.append(p_drv.id)

        try:
            with TestClient(app) as client:
                t_pax = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                    headers={"Authorization": f"Bearer {tok_pax}"},
                ).json()["ticket"]
                t_drv = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "driver_location"},
                    headers={"Authorization": f"Bearer {tok_drv}"},
                ).json()["ticket"]

                with patch.object(
                    settings, "TRACKING_STALE_THRESHOLD_SECONDS", 1
                ), patch.object(
                    settings, "TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS", 0.25
                ), patch.object(
                    settings, "TRACKING_WS_HEARTBEAT_TIMEOUT_SECONDS", 5.0
                ):
                    with client.websocket_connect(
                        f"/api/v1/ws/trips/{trip.id}/tracking?ticket={t_pax}"
                    ) as ws_pax, client.websocket_connect(
                        f"/api/v1/ws/drivers/location?ticket={t_drv}"
                    ) as ws_drv:
                        assert ws_pax.receive_json()["type"] == "snapshot"
                        assert ws_drv.receive_json()["type"] == "connected"

                        # Prime a fresh location update inside the active WS session so
                        # last_location_ts is not already aged past the 1s threshold from _prep().
                        ws_drv.send_json(
                            {
                                "latitude": 37.7749,
                                "longitude": -122.4194,
                                "accuracy_meters": 5.0,
                            }
                        )
                        while True:
                            d_msg = ws_drv.receive_json()
                            if d_msg.get("type") == "heartbeat":
                                ws_drv.send_json({"type": "pong"})
                            elif d_msg.get("type") == "ack":
                                break
                        for _ in range(10):
                            p_msg = ws_pax.receive_json()
                            if p_msg.get("type") == "heartbeat":
                                ws_pax.send_json({"type": "pong"})
                            elif p_msg.get("type") == "location_update":
                                break

                        # Stream updates every 0.35s for 1.4s (> 1s stale threshold)
                        for i in range(4):
                            time.sleep(0.35)
                            ws_drv.send_json(
                                {
                                    "latitude": 37.7750 + i * 0.0001,
                                    "longitude": -122.4194,
                                    "accuracy_meters": 5.0,
                                }
                            )
                            while True:
                                d_msg = ws_drv.receive_json()
                                if d_msg.get("type") == "heartbeat":
                                    ws_drv.send_json({"type": "pong"})
                                elif d_msg.get("type") == "ack":
                                    break
                            # Drain frames on passenger WS and verify NO stale status arrived
                            for _ in range(5):
                                msg = ws_pax.receive_json()
                                assert msg != {"type": "status", "freshness": "stale"}
                                if msg.get("type") == "heartbeat":
                                    ws_pax.send_json({"type": "pong"})
                                if msg.get("type") == "location_update":
                                    break

                        # Now stop sending updates and wait for genuine stale notification
                        seen_stale = False
                        for _ in range(25):
                            msg = ws_pax.receive_json()
                            if msg.get("type") == "heartbeat":
                                ws_pax.send_json({"type": "pong"})
                            elif msg == {"type": "status", "freshness": "stale"}:
                                seen_stale = True
                                break
                        assert seen_stale is True
        finally:
            asyncio.run(_cleanup_async(emails, prof_ids))

    def test_terminal_trip_subscription_race_and_heartbeat_timeout(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async def _prep():
            tok_pax, u_pax = await _setup_user_async(prefix="ws_race_pax", role="passenger")
            tok_drv, u_drv, p_drv = await _setup_driver_async(
                prefix="ws_race_drv", availability=DriverAvailabilityStatus.ON_TRIP
            )
            _, _, trip = await _setup_trip_async(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )
            return (tok_pax, u_pax), (tok_drv, u_drv, p_drv), trip

        (tok_pax, u_pax), (tok_drv, u_drv, p_drv), trip = asyncio.run(_prep())
        emails.extend([u_pax.email, u_drv.email])
        prof_ids.append(p_drv.id)

        try:
            with TestClient(app) as client:
                # 1. Heartbeat timeout closes unresponsive client with 1001
                t_drv = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "driver_location"},
                    headers={"Authorization": f"Bearer {tok_drv}"},
                ).json()["ticket"]

                with patch.object(
                    settings, "TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS", 0.1
                ), patch.object(
                    settings, "TRACKING_WS_HEARTBEAT_TIMEOUT_SECONDS", 0.15
                ):
                    with client.websocket_connect(
                        f"/api/v1/ws/drivers/location?ticket={t_drv}"
                    ) as ws_drv:
                        assert ws_drv.receive_json()["type"] == "connected"
                        assert ws_drv.receive_json()["type"] == "heartbeat"
                        with pytest.raises(WebSocketDisconnect) as exc_hb:
                            ws_drv.receive_json()
                        assert exc_hb.value.code == 1001

                # 2. Terminal Trip subscription race: Trip completes right as subscribe() runs
                t_pax = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip.id)},
                    headers={"Authorization": f"Bearer {tok_pax}"},
                ).json()["ticket"]

                orig_subscribe = trip_connection_manager.subscribe

                async def _race_subscribe(t_id, ws, *, initial_ts=None):
                    ok = await orig_subscribe(t_id, ws, initial_ts=initial_ts)
                    async with async_session_factory() as s:
                        async with s.begin():
                            t_db = (
                                await s.execute(select(Trip).where(Trip.id == t_id))
                            ).scalar_one()
                            t_db.status = TripStatus.COMPLETED
                            t_db.completed_at = datetime.now(timezone.utc)
                    return ok

                with patch.object(
                    trip_connection_manager, "subscribe", side_effect=_race_subscribe
                ):
                    with client.websocket_connect(
                        f"/api/v1/ws/trips/{trip.id}/tracking?ticket={t_pax}"
                    ) as ws_pax:
                        assert ws_pax.receive_json()["type"] == "snapshot"
                        term = ws_pax.receive_json()
                        assert term["type"] == "trip_status"
                        assert term["status"] == "completed"
                        with pytest.raises(WebSocketDisconnect) as exc_race:
                            ws_pax.receive_json()
                        assert exc_race.value.code == 1000
        finally:
            asyncio.run(_cleanup_async(emails, prof_ids))

    def test_lifecycle_terminal_events_outage_and_created_trip_rejection(self) -> None:
        emails: list[str] = []
        prof_ids: list[uuid.UUID] = []

        async def _prep():
            tok_p1, u_p1 = await _setup_user_async(prefix="ws_lc_p1", role="passenger")
            tok_p2, u_p2 = await _setup_user_async(prefix="ws_lc_p2", role="passenger")
            tok_p3, u_p3 = await _setup_user_async(prefix="ws_lc_p3", role="passenger")
            tok_p4, u_p4 = await _setup_user_async(prefix="ws_lc_p4", role="passenger")

            tok_d1, u_d1, p_d1 = await _setup_driver_async(
                prefix="ws_lc_d1", availability=DriverAvailabilityStatus.ON_TRIP
            )
            tok_d2, u_d2, p_d2 = await _setup_driver_async(
                prefix="ws_lc_d2", availability=DriverAvailabilityStatus.ON_TRIP
            )
            tok_d3, u_d3, p_d3 = await _setup_driver_async(
                prefix="ws_lc_d3", availability=DriverAvailabilityStatus.ON_TRIP
            )
            tok_d4, u_d4, p_d4 = await _setup_driver_async(
                prefix="ws_lc_d4", availability=DriverAvailabilityStatus.ONLINE
            )

            ride1, _, trip1 = await _setup_trip_async(
                passenger_id=u_p1.id,
                driver_profile_id=p_d1.id,
                status=TripStatus.IN_PROGRESS,
            )
            _, disp2, trip2 = await _setup_trip_async(
                passenger_id=u_p2.id,
                driver_profile_id=p_d2.id,
                status=TripStatus.IN_PROGRESS,
            )
            _, _, trip3 = await _setup_trip_async(
                passenger_id=u_p3.id,
                driver_profile_id=p_d3.id,
                status=TripStatus.IN_PROGRESS,
            )
            _, _, trip_created = await _setup_trip_async(
                passenger_id=u_p4.id,
                driver_profile_id=p_d4.id,
                status=TripStatus.CREATED,
            )
            return (
                (tok_p1, u_p1, ride1, trip1),
                (tok_p2, u_p2, disp2, trip2),
                (tok_p3, u_p3, tok_d3, u_d3, p_d3, trip3),
                (tok_p4, u_p4, tok_d4, u_d4, p_d4, trip_created),
                [u_d1.email, u_d2.email],
                [p_d1.id, p_d2.id],
            )

        (
            (tok_p1, u_p1, ride1, trip1),
            (tok_p2, u_p2, disp2, trip2),
            (tok_p3, u_p3, tok_d3, u_d3, p_d3, trip3),
            (tok_p4, u_p4, tok_d4, u_d4, p_d4, trip_created),
            extra_emails,
            extra_profs,
        ) = asyncio.run(_prep())
        emails.extend(
            [u_p1.email, u_p2.email, u_p3.email, u_p4.email, u_d3.email, u_d4.email]
            + extra_emails
        )
        prof_ids.extend([p_d3.id, p_d4.id] + extra_profs)

        try:
            with TestClient(app) as client:
                # 1. CREATED Trip rejects ticket (409) and direct WS connect (1008)
                assert (
                    client.post(
                        "/api/v1/ws/tickets",
                        json={"purpose": "trip_tracking", "trip_id": str(trip_created.id)},
                        headers={"Authorization": f"Bearer {tok_p4}"},
                    ).status_code
                    == 409
                )
                with pytest.raises(WebSocketDisconnect) as exc_created:
                    with client.websocket_connect(
                        f"/api/v1/ws/trips/{trip_created.id}/tracking?ticket=invalid_1234567890"
                    ):
                        pass
                assert exc_created.value.code == 1008

                # 2. Redis Pub/Sub outage during subscribe() -> status + 1013 close
                t_outage = client.post(
                    "/api/v1/ws/tickets",
                    json={"purpose": "trip_tracking", "trip_id": str(trip1.id)},
                    headers={"Authorization": f"Bearer {tok_p1}"},
                ).json()["ticket"]
                with patch.object(
                    trip_connection_manager, "subscribe", new=AsyncMock(return_value=False)
                ):
                    with client.websocket_connect(
                        f"/api/v1/ws/trips/{trip1.id}/tracking?ticket={t_outage}"
                    ) as ws_out:
                        assert ws_out.receive_json()["type"] == "snapshot"
                        assert ws_out.receive_json() == {
                            "type": "status",
                            "realtime_available": False,
                        }
                        with pytest.raises(WebSocketDisconnect) as exc_1013:
                            ws_out.receive_json()
                        assert exc_1013.value.code == 1013

                # 3. RideService.cancel_ride_request publishes trip_status=cancelled
                with patch(
                    "app.core.redis.publish_trip_event",
                    new=AsyncMock(return_value=True),
                ) as mock_pub_ride:
                    r_ride_cancel = client.post(
                        f"/api/v1/rides/{ride1.id}/cancel",
                        json={"cancellation_reason": "No longer needed"},
                        headers={"Authorization": f"Bearer {tok_p1}"},
                    )
                    assert r_ride_cancel.status_code == 200
                    mock_pub_ride.assert_awaited_once()
                    assert mock_pub_ride.call_args.args[0] == trip1.id
                    assert mock_pub_ride.call_args.args[1]["status"] == "cancelled"

                # 4. DispatchService.cancel_dispatch publishes trip_status=cancelled
                with patch(
                    "app.core.redis.publish_trip_event",
                    new=AsyncMock(return_value=True),
                ) as mock_pub_disp:
                    r_disp_cancel = client.post(
                        f"/api/v1/dispatch/{disp2.id}/cancel",
                        json={"cancellation_reason": "Dispatch cancelled"},
                        headers={"Authorization": f"Bearer {tok_p2}"},
                    )
                    assert r_disp_cancel.status_code == 200
                    mock_pub_disp.assert_awaited_once()
                    assert mock_pub_disp.call_args.args[0] == trip2.id
                    assert mock_pub_disp.call_args.args[1]["status"] == "cancelled"

                # 5. UserService.deactivate_account (driver) publishes trip_status=cancelled
                with patch(
                    "app.core.redis.publish_trip_event",
                    new=AsyncMock(return_value=True),
                ) as mock_pub_drv_deact:
                    r_drv_deact = client.post(
                        "/api/v1/users/me/deactivate",
                        json={"confirm": True},
                        headers={"Authorization": f"Bearer {tok_d3}"},
                    )
                    assert r_drv_deact.status_code == 200
                    mock_pub_drv_deact.assert_awaited_once()
                    assert mock_pub_drv_deact.call_args.args[0] == trip3.id
                    assert mock_pub_drv_deact.call_args.args[1]["status"] == "cancelled"

                # 6. UserService.deactivate_account (passenger) publishes trip_status=cancelled
                tok_p5, u_p5 = asyncio.run(
                    _setup_user_async(prefix="ws_lc_p5", role="passenger")
                )
                emails.append(u_p5.email)
                _, _, trip4 = asyncio.run(
                    _setup_trip_async(
                        passenger_id=u_p5.id,
                        driver_profile_id=extra_profs[0],
                        status=TripStatus.ACCEPTED,
                    )
                )
                with patch(
                    "app.core.redis.publish_trip_event",
                    new=AsyncMock(return_value=True),
                ) as mock_pub_pax_deact:
                    r_pax_deact = client.post(
                        "/api/v1/users/me/deactivate",
                        json={"confirm": True},
                        headers={"Authorization": f"Bearer {tok_p5}"},
                    )
                    assert r_pax_deact.status_code == 200
                    mock_pub_pax_deact.assert_awaited_once()
                    assert mock_pub_pax_deact.call_args.args[0] == trip4.id
                    assert mock_pub_pax_deact.call_args.args[1]["status"] == "cancelled"
        finally:
            asyncio.run(_cleanup_async(emails, prof_ids))
