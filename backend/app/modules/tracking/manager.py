"""
RideFlow — Per-Worker Redis Pub/Sub WebSocket ConnectionManager (Milestone 9, Phase 3)

Manages one Redis Pub/Sub subscription per active `trip:location:{trip_id}` channel
per worker process and fans out incoming frames to all local WebSocket clients.
"""

import asyncio
from datetime import datetime, timezone
import json
import logging
import uuid

from fastapi import WebSocket
from redis.exceptions import RedisError

from app.core.redis import get_redis_client, trip_location_pubsub_channel

logger = logging.getLogger(__name__)


def _parse_event_timestamp(frame: dict) -> datetime:
    """Extract UTC timestamp from a `location_update` frame, defaulting to now."""
    for key in ("recorded_at", "updated_at"):
        raw = frame.get(key)
        if isinstance(raw, str) and raw:
            try:
                dt = datetime.fromisoformat(raw)
                return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                pass
    return datetime.now(timezone.utc)


class TripConnectionManager:
    """Per-worker WebSocket subscription & Redis Pub/Sub fan-out manager."""

    def __init__(self) -> None:
        self._subscriptions: dict[uuid.UUID, set[WebSocket]] = {}
        self._listener_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._last_location_ts: dict[uuid.UUID, datetime] = {}
        self._lock = asyncio.Lock()

    async def subscribe(
        self,
        trip_id: uuid.UUID,
        websocket: WebSocket,
        *,
        initial_ts: datetime | None = None,
    ) -> bool:
        """
        Register `websocket` for `trip_id` and ensure a Redis Pub/Sub listener
        is active for `trip:location:{trip_id}`. Returns False if Redis is unavailable.
        """
        client = await get_redis_client()
        if client is None:
            return False

        async with self._lock:
            clients = self._subscriptions.setdefault(trip_id, set())
            clients.add(websocket)
            if initial_ts is not None:
                prev = self._last_location_ts.get(trip_id)
                if prev is None or initial_ts > prev:
                    self._last_location_ts[trip_id] = initial_ts
            if trip_id not in self._listener_tasks or self._listener_tasks[trip_id].done():
                self._listener_tasks[trip_id] = asyncio.create_task(
                    self._run_pubsub_listener(trip_id),
                    name=f"ws-pubsub-{trip_id}",
                )
        return True

    async def get_last_location_ts(self, trip_id: uuid.UUID) -> datetime | None:
        """Return the latest location timestamp observed for `trip_id`, if any."""
        async with self._lock:
            return self._last_location_ts.get(trip_id)

    async def unsubscribe(self, trip_id: uuid.UUID, websocket: WebSocket) -> None:
        """
        Remove `websocket` from `trip_id` and cancel the Redis Pub/Sub listener
        when the last local subscriber disconnects.
        """
        task_to_cancel: asyncio.Task[None] | None = None
        async with self._lock:
            clients = self._subscriptions.get(trip_id)
            if clients is not None:
                clients.discard(websocket)
                if not clients:
                    self._subscriptions.pop(trip_id, None)
                    self._last_location_ts.pop(trip_id, None)
                    task_to_cancel = self._listener_tasks.pop(trip_id, None)

        if task_to_cancel is not None and not task_to_cancel.done():
            task_to_cancel.cancel()
            try:
                await task_to_cancel
            except asyncio.CancelledError:
                pass

    async def _broadcast_local(
        self,
        trip_id: uuid.UUID,
        payload: dict,
        *,
        close_code: int | None = None,
    ) -> None:
        async with self._lock:
            targets = list(self._subscriptions.get(trip_id, ()))

        for ws in targets:
            try:
                await ws.send_json(payload)
                if close_code is not None:
                    await ws.close(code=close_code)
            except Exception:
                # Dead sockets are cleaned up by their handler's finally block
                pass

    async def _run_pubsub_listener(self, trip_id: uuid.UUID) -> None:
        channel = trip_location_pubsub_channel(trip_id)
        pubsub = None
        try:
            client = await get_redis_client()
            if client is None:
                await self._broadcast_local(
                    trip_id,
                    {"type": "status", "realtime_available": False},
                    close_code=1013,
                )
                return

            pubsub = client.pubsub()
            await pubsub.subscribe(channel)

            while True:
                async with self._lock:
                    if not self._subscriptions.get(trip_id):
                        break

                message = await pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=0.5,
                )
                if message is None:
                    await asyncio.sleep(0.02)
                    continue

                if message.get("type") != "message":
                    continue

                raw_data = message.get("data")
                try:
                    frame = (
                        json.loads(raw_data)
                        if isinstance(raw_data, str)
                        else raw_data
                    )
                    if not isinstance(frame, dict):
                        continue
                except (ValueError, TypeError):
                    logger.warning(
                        "Ignoring malformed Pub/Sub message on channel=%s", channel
                    )
                    continue

                if frame.get("type") == "location_update":
                    frame_ts = _parse_event_timestamp(frame)
                    async with self._lock:
                        prev_ts = self._last_location_ts.get(trip_id)
                        if prev_ts is None or frame_ts > prev_ts:
                            self._last_location_ts[trip_id] = frame_ts

                is_terminal = (
                    frame.get("type") == "trip_status"
                    and frame.get("status") in ("completed", "cancelled")
                )
                await self._broadcast_local(
                    trip_id,
                    frame,
                    close_code=1000 if is_terminal else None,
                )
                if is_terminal:
                    break
        except asyncio.CancelledError:
            raise
        except (RedisError, OSError) as exc:
            logger.warning(
                "Redis Pub/Sub listener error for trip_id=%s: %s", trip_id, exc
            )
            await self._broadcast_local(
                trip_id,
                {"type": "status", "realtime_available": False},
                close_code=1013,
            )
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe(channel)
                except Exception:
                    pass
                try:
                    await pubsub.aclose()
                except Exception:
                    pass

    async def shutdown(self) -> None:
        """Cancel all active Pub/Sub listener tasks on application shutdown."""
        async with self._lock:
            tasks = list(self._listener_tasks.values())
            self._listener_tasks.clear()
            self._subscriptions.clear()
            self._last_location_ts.clear()

        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


trip_connection_manager = TripConnectionManager()
