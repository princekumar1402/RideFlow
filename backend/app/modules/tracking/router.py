"""
RideFlow — Real-Time Tracking & WebSocket Ticket Router (Milestone 9, Phases 2 & 3)

Exposes:
- POST /api/v1/ws/tickets                  : Issue a short-lived, single-use WebSocket ticket
- WS   /api/v1/ws/drivers/location         : Driver GPS ingestion WebSocket
- WS   /api/v1/ws/trips/{trip_id}/tracking : Passenger/participant live tracking WebSocket
"""

import asyncio
from datetime import datetime, timezone
import json
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limit import rate_limit_ws_ticket
from app.database.session import async_session_factory, get_db_session
from app.modules.auth.dependencies import get_current_user
from app.modules.drivers.schemas import DriverLocationUpdate
from app.modules.drivers.service import (
    DriverNotEligibleError,
    InactiveDriverAccountError,
    InvalidLocationTelemetryError,
)
from app.modules.notifications.manager import notification_connection_manager
from app.modules.notifications.service import NotificationService
from app.modules.tracking.chat_manager import trip_chat_connection_manager
from app.modules.tracking.manager import trip_connection_manager
from app.modules.tracking.schemas import (
    WsTicketPurpose,
    WsTicketRequest,
    WsTicketResponse,
)
from app.modules.tracking.service import (
    DriverWsLocationService,
    TripTrackingService,
    WsTicketConflictError,
    WsTicketError,
    WsTicketInvalidError,
    WsTicketMismatchError,
    WsTicketNotFoundError,
    WsTicketService,
    WsTicketServiceUnavailableError,
    WsTicketUnauthorizedError,
)
from app.modules.trips.models import TripStatus
from app.modules.trips.repository import TripRepository
from app.modules.users.models import User

logger = logging.getLogger(__name__)

router = APIRouter()


def get_ws_ticket_service(
    session: AsyncSession = Depends(get_db_session),
) -> WsTicketService:
    """Provide a WsTicketService bound to the request's AsyncSession."""
    return WsTicketService(session)


@router.post(
    "/tickets",
    response_model=WsTicketResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Issue a single-use short-lived WebSocket authentication ticket",
    dependencies=[Depends(rate_limit_ws_ticket)],
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Not authorized for the requested tracking scope"},
        404: {"description": "Referenced trip not found"},
        409: {"description": "Trip or driver is not in an eligible tracking state"},
        429: {"description": "Rate limit exceeded"},
        503: {"description": "Real-time ticket service unavailable (Redis down)"},
    },
)
async def issue_ws_ticket(
    payload: WsTicketRequest,
    current_user: User = Depends(get_current_user),
    ticket_service: WsTicketService = Depends(get_ws_ticket_service),
) -> WsTicketResponse:
    """
    Issue a 30-second, single-use opaque WebSocket ticket bound to the authenticated
    user, role, purpose, and (for `trip_tracking`) the target `trip_id`.
    """
    try:
        return await ticket_service.issue_ticket(
            current_user=current_user,
            payload=payload,
        )
    except WsTicketUnauthorizedError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except WsTicketNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    except WsTicketConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except WsTicketServiceUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except WsTicketError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc


@router.websocket("/drivers/location")
async def driver_location_websocket(websocket: WebSocket) -> None:
    """
    Authenticated single-use-ticket WebSocket for driver GPS ingestion.
    Validates frames, updates Redis atomically, syncs PostgreSQL on throttle,
    and publishes live updates to the driver's active Trip channel.
    """
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        async with async_session_factory() as session:
            claims = await WsTicketService(session).consume_ticket(
                raw_ticket=ticket,
                expected_purpose=WsTicketPurpose.DRIVER_LOCATION,
            )
    except WsTicketServiceUnavailableError:
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return
    except (
        WsTicketInvalidError,
        WsTicketMismatchError,
        WsTicketUnauthorizedError,
        WsTicketConflictError,
        WsTicketNotFoundError,
        WsTicketError,
    ):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    assert claims.driver_profile_id is not None
    await websocket.accept()
    await websocket.send_json(
        {
            "type": "connected",
            "driver_profile_id": str(claims.driver_profile_id),
        }
    )

    last_db_sync_at: datetime | None = None
    awaiting_pong = False
    try:
        while True:
            wait_timeout = (
                settings.TRACKING_WS_HEARTBEAT_TIMEOUT_SECONDS
                if awaiting_pong
                else settings.TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS
            )
            try:
                raw_text = await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=wait_timeout,
                )
                awaiting_pong = False
            except asyncio.TimeoutError:
                if awaiting_pong:
                    await websocket.close(code=1001)
                    break
                await websocket.send_json({"type": "heartbeat"})
                awaiting_pong = True
                continue

            try:
                raw_json = json.loads(raw_text)
            except ValueError:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "invalid_json",
                        "detail": "Malformed JSON frame.",
                    }
                )
                continue

            if not isinstance(raw_json, dict):
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "invalid_payload",
                        "detail": "Expected a JSON object.",
                    }
                )
                continue

            msg_type = raw_json.get("type")
            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            if msg_type == "pong":
                continue

            # Strip optional envelope `type` if client sent {"type": "location", ...}
            coord_data = {k: v for k, v in raw_json.items() if k != "type"}
            try:
                payload = DriverLocationUpdate.model_validate(coord_data)
            except ValidationError as exc:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "validation_error",
                        "detail": jsonable_encoder(exc.errors(include_url=False)),
                    }
                )
                continue

            try:
                async with async_session_factory() as session:
                    svc = DriverWsLocationService(session)
                    ack_frame, last_db_sync_at = await svc.ingest_frame(
                        user_id=claims.user_id,
                        driver_profile_id=claims.driver_profile_id,
                        payload=payload,
                        last_db_sync_at=last_db_sync_at,
                    )
                await websocket.send_json(ack_frame)
            except InvalidLocationTelemetryError as exc:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "invalid_telemetry",
                        "detail": str(exc),
                    }
                )
            except (DriverNotEligibleError, InactiveDriverAccountError) as exc:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": "driver_ineligible",
                        "detail": str(exc),
                    }
                )
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                break
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("Driver WS closed unexpectedly: %s", exc)


@router.websocket("/trips/{trip_id}/tracking")
async def trip_tracking_websocket(
    websocket: WebSocket,
    trip_id: uuid.UUID,
) -> None:
    """
    Authenticated single-use-ticket WebSocket for real-time Trip tracking.
    Sends an immediate snapshot, streams Redis Pub/Sub updates, emits heartbeats
    and stale-location status frames, and closes cleanly on terminal Trip events.
    """
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        async with async_session_factory() as session:
            claims = await WsTicketService(session).consume_ticket(
                raw_ticket=ticket,
                expected_purpose=WsTicketPurpose.TRIP_TRACKING,
                expected_trip_id=trip_id,
            )
            user = await WsTicketService(session).user_repo.get_by_id(claims.user_id)
            if user is None:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                return
            snapshot = await TripTrackingService(session).get_trip_driver_location(
                current_user=user,
                trip_id=trip_id,
            )
    except WsTicketServiceUnavailableError:
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return
    except Exception:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()
    snapshot_frame = {
        "type": "snapshot",
        **snapshot.model_dump(mode="json"),
    }
    await websocket.send_json(snapshot_frame)

    initial_ts = snapshot.recorded_at or snapshot.updated_at
    subscribed = await trip_connection_manager.subscribe(
        trip_id, websocket, initial_ts=initial_ts
    )
    if not subscribed:
        await websocket.send_json({"type": "status", "realtime_available": False})
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return

    try:
        # Recheck Trip DB status after Pub/Sub subscribe to close any terminal race window
        async with async_session_factory() as session:
            fresh_trip = await TripRepository(session).get_by_id(trip_id)
        if fresh_trip is None or fresh_trip.status in (
            TripStatus.COMPLETED,
            TripStatus.CANCELLED,
        ):
            term_payload = {
                "type": "trip_status",
                "trip_id": str(trip_id),
                "status": fresh_trip.status.value if fresh_trip else "cancelled",
            }
            if fresh_trip is not None and fresh_trip.cancellation_reason:
                term_payload["reason"] = fresh_trip.cancellation_reason
            await websocket.send_json(term_payload)
            await websocket.close(code=1000)
            return

        last_location_ts = initial_ts
        stale_notified = snapshot.freshness_status == "stale"
        awaiting_pong = False

        while True:
            wait_timeout = (
                settings.TRACKING_WS_HEARTBEAT_TIMEOUT_SECONDS
                if awaiting_pong
                else settings.TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS
            )
            try:
                raw_text = await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=wait_timeout,
                )
                awaiting_pong = False
                try:
                    msg = json.loads(raw_text)
                    if isinstance(msg, dict) and msg.get("type") == "ping":
                        await websocket.send_json({"type": "pong"})
                except ValueError:
                    pass
            except asyncio.TimeoutError:
                if awaiting_pong:
                    await websocket.close(code=1001)
                    break

                latest_ts = await trip_connection_manager.get_last_location_ts(trip_id)
                if latest_ts is not None and (
                    last_location_ts is None or latest_ts > last_location_ts
                ):
                    last_location_ts = latest_ts
                    stale_notified = False

                await websocket.send_json({"type": "heartbeat"})
                awaiting_pong = True
                if last_location_ts is not None and not stale_notified:
                    age = (datetime.now(timezone.utc) - last_location_ts).total_seconds()
                    if age > settings.TRACKING_STALE_THRESHOLD_SECONDS:
                        await websocket.send_json(
                            {"type": "status", "freshness": "stale"}
                        )
                        stale_notified = True
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("Trip tracking WS closed for trip_id=%s: %s", trip_id, exc)
    finally:
        await trip_connection_manager.unsubscribe(trip_id, websocket)


@router.websocket("/notifications")
async def user_notifications_websocket(websocket: WebSocket) -> None:
    """
    Authenticated single-use-ticket WebSocket for real-time user notifications.
    Resolves user identity exclusively from the consumed ticket, sends an initial
    unread snapshot from PostgreSQL, subscribes to `user:notifications:{user_id}`,
    and handles heartbeats and clean disconnect cleanup.
    """
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        async with async_session_factory() as session:
            ticket_svc = WsTicketService(session)
            claims = await ticket_svc.consume_ticket(
                raw_ticket=ticket,
                expected_purpose=WsTicketPurpose.USER_NOTIFICATIONS,
                expected_trip_id=None,
            )
            user = await ticket_svc.user_repo.get_by_id(claims.user_id)
            if user is None or not user.is_active:
                await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
                return
    except WsTicketServiceUnavailableError:
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return
    except Exception:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()

    # Subscribe to Redis Pub/Sub and wait for SUBSCRIBE readiness BEFORE querying
    # the PostgreSQL snapshot so no live events are missed in the gap.
    subscribed = await notification_connection_manager.subscribe(
        claims.user_id, websocket
    )
    if not subscribed:
        await websocket.send_json({"type": "status", "realtime_available": False})
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return

    try:
        async with async_session_factory() as session:
            snapshot_page = await NotificationService(session).list_my_notifications(
                current_user=user,
                unread_only=True,
                limit=20,
                offset=0,
            )
        snapshot_frame = {
            "version": "1.0",
            "type": "notification_snapshot",
            "unread_count": snapshot_page.unread_count,
            "items": [item.model_dump(mode="json") for item in snapshot_page.items],
        }
        await websocket.send_json(snapshot_frame)

        awaiting_pong = False
        while True:
            wait_timeout = (
                settings.TRACKING_WS_HEARTBEAT_TIMEOUT_SECONDS
                if awaiting_pong
                else settings.TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS
            )
            try:
                raw_text = await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=wait_timeout,
                )
                awaiting_pong = False
                try:
                    msg = json.loads(raw_text)
                    if isinstance(msg, dict) and msg.get("type") == "ping":
                        await websocket.send_json({"type": "pong"})
                except ValueError:
                    pass
            except asyncio.TimeoutError:
                if awaiting_pong:
                    await websocket.close(code=1001)
                    break
                await websocket.send_json({"type": "heartbeat"})
                awaiting_pong = True
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("Notification WS closed for user_id=%s: %s", claims.user_id, exc)
    finally:
        await notification_connection_manager.unsubscribe(claims.user_id, websocket)


@router.websocket("/trips/{trip_id}/chat")
async def trip_chat_websocket(websocket: WebSocket, trip_id: uuid.UUID) -> None:
    """
    Authenticated single-use-ticket WebSocket for real-time passenger-driver
    in-trip chat (`trip:chat:{trip_id}`).
    """
    ticket = websocket.query_params.get("ticket")
    if not ticket:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    try:
        async with async_session_factory() as session:
            ticket_svc = WsTicketService(session)
            claims = await ticket_svc.consume_ticket(
                raw_ticket=ticket,
                expected_purpose=WsTicketPurpose.TRIP_CHAT,
                expected_trip_id=trip_id,
            )
            await ticket_svc._authorize_trip_chat_participant(
                user=await ticket_svc.user_repo.get_by_id(claims.user_id),
                trip_id=trip_id,
            )
    except WsTicketServiceUnavailableError:
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return
    except WsTicketConflictError:
        await websocket.accept()
        await websocket.send_json(
            {
                "type": "trip_status",
                "trip_id": str(trip_id),
                "status": "inactive",
            }
        )
        await websocket.close(code=1000)
        return
    except Exception:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    await websocket.accept()

    subscribed = await trip_chat_connection_manager.subscribe(trip_id, websocket)
    if not subscribed:
        await websocket.send_json({"type": "status", "realtime_available": False})
        await websocket.close(code=status.WS_1013_TRY_AGAIN_LATER)
        return

    try:
        from app.modules.trips.chat_repository import TripChatRepository

        async with async_session_factory() as session:
            fresh_trip = await TripRepository(session).get_by_id(trip_id)
            if fresh_trip is None or fresh_trip.status in (
                TripStatus.COMPLETED,
                TripStatus.CANCELLED,
            ):
                term_payload = {
                    "type": "trip_status",
                    "trip_id": str(trip_id),
                    "status": fresh_trip.status.value if fresh_trip else "cancelled",
                }
                if fresh_trip is not None and fresh_trip.cancellation_reason:
                    term_payload["reason"] = fresh_trip.cancellation_reason
                await websocket.send_json(term_payload)
                await websocket.close(code=1000)
                return

            _, latest_seq, _ = await TripChatRepository(session).list_messages_for_trip(
                trip_id=trip_id,
                after_seq=None,
                limit=1,
            )

        await websocket.send_json(
            {
                "type": "chat_ready",
                "trip_id": str(trip_id),
                "latest_seq": latest_seq,
            }
        )

        awaiting_pong = False
        while True:
            wait_timeout = (
                settings.TRACKING_WS_HEARTBEAT_TIMEOUT_SECONDS
                if awaiting_pong
                else settings.TRACKING_WS_HEARTBEAT_INTERVAL_SECONDS
            )
            try:
                raw_text = await asyncio.wait_for(
                    websocket.receive_text(),
                    timeout=wait_timeout,
                )
                awaiting_pong = False
                try:
                    msg = json.loads(raw_text)
                    if isinstance(msg, dict) and msg.get("type") == "ping":
                        await websocket.send_json({"type": "pong"})
                except ValueError:
                    pass
            except asyncio.TimeoutError:
                if awaiting_pong:
                    await websocket.close(code=1001)
                    break
                await websocket.send_json({"type": "heartbeat"})
                awaiting_pong = True
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.debug("Trip chat WS closed for trip_id=%s: %s", trip_id, exc)
    finally:
        await trip_chat_connection_manager.unsubscribe(trip_id, websocket)
