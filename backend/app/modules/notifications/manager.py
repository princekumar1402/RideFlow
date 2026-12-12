"""
RideFlow — Per-Worker Redis Pub/Sub Notification ConnectionManager
(Milestone 11, Checkpoint 11D + 11D.1)

Manages one Redis Pub/Sub subscription per active `user:notifications:{user_id}`
channel per worker process, confirms Redis SUBSCRIBE readiness before returning
from `subscribe()`, and fans out incoming notification frames to all local
WebSocket clients for that user.
"""

import asyncio
import json
import logging
import uuid

from fastapi import WebSocket
from redis.exceptions import RedisError

from app.core.redis import get_redis_client, user_notifications_pubsub_channel

logger = logging.getLogger(__name__)


class NotificationConnectionManager:
    """Per-worker WebSocket subscription & Redis Pub/Sub fan-out for user notifications."""

    def __init__(self) -> None:
        self._subscriptions: dict[uuid.UUID, set[WebSocket]] = {}
        self._listener_tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._ready_events: dict[uuid.UUID, asyncio.Event] = {}
        self._ready_ok: dict[uuid.UUID, bool] = {}
        self._lock = asyncio.Lock()

    async def subscribe(
        self,
        user_id: uuid.UUID,
        websocket: WebSocket,
        *,
        ready_timeout_seconds: float = 5.0,
    ) -> bool:
        """
        Register `websocket` for `user_id`, ensure a Redis Pub/Sub listener is
        active for `user:notifications:{user_id}`, and wait until Redis SUBSCRIBE
        readiness is confirmed before returning True.
        """
        client = await get_redis_client()
        if client is None:
            return False

        async with self._lock:
            clients = self._subscriptions.setdefault(user_id, set())
            clients.add(websocket)
            task = self._listener_tasks.get(user_id)
            if task is None or task.done():
                ready_ev = asyncio.Event()
                self._ready_events[user_id] = ready_ev
                self._ready_ok[user_id] = False
                self._listener_tasks[user_id] = asyncio.create_task(
                    self._run_pubsub_listener(user_id, ready_ev),
                    name=f"notif-ws-pubsub-{user_id}",
                )
            else:
                ready_ev = self._ready_events.get(user_id)

        if ready_ev is not None:
            try:
                await asyncio.wait_for(ready_ev.wait(), timeout=ready_timeout_seconds)
            except asyncio.TimeoutError:
                logger.warning(
                    "Timed out waiting for Redis SUBSCRIBE readiness for user_id=%s",
                    user_id,
                )

        task_to_cancel: asyncio.Task[None] | None = None
        async with self._lock:
            is_ready = self._ready_ok.get(user_id, False)
            if not is_ready:
                active = self._subscriptions.get(user_id)
                if active is not None:
                    active.discard(websocket)
                    if not active:
                        self._subscriptions.pop(user_id, None)
                        self._ready_events.pop(user_id, None)
                        self._ready_ok.pop(user_id, None)
                        task_to_cancel = self._listener_tasks.pop(user_id, None)

        if task_to_cancel is not None and not task_to_cancel.done():
            task_to_cancel.cancel()
            try:
                await task_to_cancel
            except asyncio.CancelledError:
                pass

        return is_ready

    async def unsubscribe(self, user_id: uuid.UUID, websocket: WebSocket) -> None:
        """
        Remove `websocket` from `user_id` and cancel the Redis Pub/Sub listener
        when the last local subscriber disconnects.
        """
        task_to_cancel: asyncio.Task[None] | None = None
        async with self._lock:
            clients = self._subscriptions.get(user_id)
            if clients is not None:
                clients.discard(websocket)
                if not clients:
                    self._subscriptions.pop(user_id, None)
                    self._ready_events.pop(user_id, None)
                    self._ready_ok.pop(user_id, None)
                    task_to_cancel = self._listener_tasks.pop(user_id, None)

        if task_to_cancel is not None and not task_to_cancel.done():
            task_to_cancel.cancel()
            try:
                await task_to_cancel
            except asyncio.CancelledError:
                pass

    async def _broadcast_local(
        self,
        user_id: uuid.UUID,
        payload: dict,
        *,
        close_code: int | None = None,
    ) -> None:
        async with self._lock:
            clients = list(self._subscriptions.get(user_id, ()))

        stale: list[WebSocket] = []
        for ws in clients:
            try:
                await ws.send_json(payload)
                if close_code is not None:
                    await ws.close(code=close_code)
            except Exception:
                stale.append(ws)

        if stale:
            async with self._lock:
                active = self._subscriptions.get(user_id)
                if active is not None:
                    for ws in stale:
                        active.discard(ws)

    async def _run_pubsub_listener(
        self,
        user_id: uuid.UUID,
        ready_ev: asyncio.Event,
    ) -> None:
        channel = user_notifications_pubsub_channel(user_id)
        pubsub = None
        try:
            client = await get_redis_client()
            if client is None:
                ready_ev.set()
                await self._broadcast_local(
                    user_id,
                    {"type": "status", "realtime_available": False},
                    close_code=1013,
                )
                return

            pubsub = client.pubsub()
            await pubsub.subscribe(channel)
            async with self._lock:
                self._ready_ok[user_id] = True
            ready_ev.set()

            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                raw_data = message.get("data")
                try:
                    frame = (
                        json.loads(raw_data)
                        if isinstance(raw_data, (str, bytes))
                        else raw_data
                    )
                    if not isinstance(frame, dict):
                        continue
                except (ValueError, TypeError):
                    logger.warning(
                        "Ignoring malformed notification Pub/Sub message on channel=%s",
                        channel,
                    )
                    continue

                await self._broadcast_local(user_id, frame)
        except asyncio.CancelledError:
            raise
        except (RedisError, OSError) as exc:
            logger.warning(
                "Notification Redis Pub/Sub listener error for user_id=%s: %s",
                user_id,
                exc,
            )
            await self._broadcast_local(
                user_id,
                {"type": "status", "realtime_available": False},
                close_code=1013,
            )
        finally:
            if not ready_ev.is_set():
                ready_ev.set()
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
        """Cancel all active notification Pub/Sub listener tasks on shutdown."""
        async with self._lock:
            tasks = list(self._listener_tasks.values())
            self._listener_tasks.clear()
            self._subscriptions.clear()
            self._ready_events.clear()
            self._ready_ok.clear()

        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


notification_connection_manager = NotificationConnectionManager()
