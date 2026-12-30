"""
RideFlow — Async Redis Client & Atomic GPS Tracking Operations (Milestone 9, Phase 1)

Provides:
- Shared async Redis connection pool initialized/closed in FastAPI lifespan
- Safe `get_redis_client()` that handles testing event-loop isolation cleanly
- Atomic Lua script for monotonic driver location updates with TTL
"""

import asyncio
import json
import logging
from typing import Any
import uuid

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.core.config import settings

logger = logging.getLogger(__name__)

_redis_client: aioredis.Redis | None = None
_redis_loop_id: int | None = None

# Atomic Lua script for monotonic driver location updates:
# KEYS[1]: driver:location:{driver_profile_id}
# ARGV[1..9]: latitude, longitude, accuracy_meters, speed_mps, heading_deg,
#             recorded_at_ms, updated_at_ms, trip_id, ttl_seconds
_ATOMIC_LOCATION_UPSERT_LUA = """
local existing_ts = redis.call("HGET", KEYS[1], "recorded_at_ms")
local new_ts = tonumber(ARGV[6])

if existing_ts then
    local old_ts = tonumber(existing_ts)
    if new_ts < old_ts then
        return {0, "out_of_order"}
    end
    if new_ts == old_ts then
        local old_lat = redis.call("HGET", KEYS[1], "latitude")
        local old_lon = redis.call("HGET", KEYS[1], "longitude")
        if old_lat == ARGV[1] and old_lon == ARGV[2] then
            return {0, "duplicate"}
        end
    end
end

redis.call("HSET", KEYS[1],
    "latitude", ARGV[1],
    "longitude", ARGV[2],
    "accuracy_meters", ARGV[3],
    "speed_mps", ARGV[4],
    "heading_deg", ARGV[5],
    "recorded_at_ms", ARGV[6],
    "updated_at_ms", ARGV[7],
    "trip_id", ARGV[8]
)
redis.call("EXPIRE", KEYS[1], tonumber(ARGV[9]))
return {1, "updated"}
"""


def driver_location_redis_key(driver_profile_id: uuid.UUID) -> str:
    """Return canonical Redis Hash key for a driver's latest live location."""
    return f"driver:location:{driver_profile_id}"


async def init_redis() -> aioredis.Redis | None:
    """Initialize the shared async Redis client and verify connectivity."""
    global _redis_client, _redis_loop_id
    try:
        loop = asyncio.get_running_loop()
        client = aioredis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=2.0,
            socket_timeout=2.0,
        )
        await client.ping()
        _redis_client = client
        _redis_loop_id = id(loop)
        logger.info("Connected to Redis successfully.")
        return _redis_client
    except (RedisError, OSError) as exc:
        logger.warning("Redis unavailable at startup; degraded mode active: %s", exc)
        _redis_client = None
        _redis_loop_id = None
        return None


async def close_redis() -> None:
    """Close the shared async Redis connection pool cleanly."""
    global _redis_client, _redis_loop_id
    if _redis_client is not None:
        try:
            await _redis_client.aclose()
        except Exception as exc:
            logger.debug("Error closing Redis client: %s", exc)
        finally:
            _redis_client = None
            _redis_loop_id = None


async def get_redis_client() -> aioredis.Redis | None:
    """
    Return an active async Redis client bound to the current event loop,
    or None if Redis is unavailable.
    """
    global _redis_client, _redis_loop_id
    try:
        current_loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        current_loop_id = None

    if _redis_client is not None and _redis_loop_id == current_loop_id:
        return _redis_client

    # Reinitialize if no client exists or if pytest switched to a new event loop
    if _redis_client is not None and _redis_loop_id != current_loop_id:
        await close_redis()

    return await init_redis()


async def atomic_upsert_driver_location(
    *,
    driver_profile_id: uuid.UUID,
    latitude: float,
    longitude: float,
    accuracy_meters: float | None,
    speed_mps: float | None,
    heading_deg: float | None,
    recorded_at_ms: int,
    updated_at_ms: int,
    trip_id: uuid.UUID | None = None,
    ttl_seconds: int | None = None,
) -> tuple[bool, str]:
    """
    Atomically update driver's latest location in Redis via Lua script.

    Returns `(redis_synced, status)`:
    - `(True, "updated")` on successful monotonic write
    - `(True, "duplicate")` when identical timestamp+coords already stored
    - `(False, "out_of_order")` when a newer timestamp already exists in Redis
    - `(False, "redis_unavailable")` when Redis is unreachable or errors
    """
    client = await get_redis_client()
    if client is None:
        return False, "redis_unavailable"

    ttl = ttl_seconds if ttl_seconds is not None else settings.TRACKING_REDIS_TTL_SECONDS
    key = driver_location_redis_key(driver_profile_id)
    try:
        res = await client.eval(
            _ATOMIC_LOCATION_UPSERT_LUA,
            1,
            key,
            str(latitude),
            str(longitude),
            "" if accuracy_meters is None else str(accuracy_meters),
            "" if speed_mps is None else str(speed_mps),
            "" if heading_deg is None else str(heading_deg),
            str(recorded_at_ms),
            str(updated_at_ms),
            "" if trip_id is None else str(trip_id),
            str(ttl),
        )
        if not isinstance(res, (list, tuple)) or len(res) < 2:
            logger.warning(
                "Unexpected Redis Lua reply shape for driver_profile_id=%s: %r",
                driver_profile_id,
                res,
            )
            return False, "redis_unavailable"
        applied = bool(res[0])
        status_str = str(res[1])
        if status_str == "duplicate":
            return True, "duplicate"
        return applied, status_str
    except (RedisError, OSError, TypeError, IndexError) as exc:
        logger.warning(
            "Redis location update failed for driver_profile_id=%s: %s",
            driver_profile_id,
            exc,
        )
        return False, "redis_unavailable"


async def get_driver_location_from_redis(
    driver_profile_id: uuid.UUID,
) -> tuple[dict[str, str] | None, bool]:
    """
    Read driver's latest location hash from Redis.

    Returns `(data, redis_available)`:
    - `(dict, True)` when a non-empty hash exists in Redis
    - `(None, True)` when Redis is reachable but the key is missing/expired
    - `(None, False)` when Redis is unavailable or errors
    """
    client = await get_redis_client()
    if client is None:
        return None, False

    key = driver_location_redis_key(driver_profile_id)
    try:
        raw = await client.hgetall(key)
        if not raw:
            return None, True
        return raw, True
    except (RedisError, OSError) as exc:
        logger.warning(
            "Redis location read failed for driver_profile_id=%s: %s",
            driver_profile_id,
            exc,
        )
        return None, False


async def delete_driver_location_from_redis(driver_profile_id: uuid.UUID) -> bool:
    """
    Best-effort deletion of driver's cached location in Redis (e.g. on deactivation).
    Returns True if deleted/absent, False if Redis was unavailable.
    """
    client = await get_redis_client()
    if client is None:
        return False

    key = driver_location_redis_key(driver_profile_id)
    try:
        await client.delete(key)
        return True
    except (RedisError, OSError) as exc:
        logger.warning(
            "Redis location delete failed for driver_profile_id=%s: %s",
            driver_profile_id,
            exc,
        )
        return False


def ws_ticket_redis_key(ticket_hash: str) -> str:
    """Return canonical Redis key for a SHA-256 hashed single-use WebSocket ticket."""
    return f"ws:ticket:{ticket_hash}"


async def store_ws_ticket_payload(
    ticket_hash: str,
    payload_json: str,
    ttl_seconds: int,
) -> bool:
    """
    Store a hashed single-use WebSocket ticket payload in Redis with EX TTL.
    Returns True on success, False if Redis is unavailable or write failed.
    """
    client = await get_redis_client()
    if client is None:
        return False

    key = ws_ticket_redis_key(ticket_hash)
    try:
        await client.set(key, payload_json, ex=ttl_seconds)
        return True
    except (RedisError, OSError) as exc:
        logger.warning("Redis WebSocket ticket store failed: %s", exc)
        return False


async def consume_ws_ticket_payload(
    ticket_hash: str,
) -> tuple[str | None, bool]:
    """
    Atomically retrieve and delete a hashed WebSocket ticket via Redis GETDEL.

    Returns `(payload_json, redis_available)`:
    - `(str, True)` on valid single-use consumption
    - `(None, True)` when ticket is missing, expired, or already consumed
    - `(None, False)` when Redis is unavailable or errors
    """
    client = await get_redis_client()
    if client is None:
        return None, False

    key = ws_ticket_redis_key(ticket_hash)
    try:
        payload = await client.getdel(key)
        return payload, True
    except (RedisError, OSError) as exc:
        logger.warning("Redis WebSocket ticket GETDEL failed: %s", exc)
        return None, False


def trip_location_pubsub_channel(trip_id: uuid.UUID) -> str:
    """Return canonical Redis Pub/Sub channel for a Trip's live tracking stream."""
    return f"trip:location:{trip_id}"


def trip_chat_pubsub_channel(trip_id: uuid.UUID) -> str:
    """Return canonical Redis Pub/Sub channel for a Trip's live chat stream."""
    return f"trip:chat:{trip_id}"


async def publish_trip_event(
    trip_id: uuid.UUID,
    payload: dict[str, Any],
) -> bool:
    """
    Publish a live location or terminal `trip_status` event to `trip:location:{trip_id}`.
    Returns True if published, False if Redis is unavailable or publish failed.
    """
    client = await get_redis_client()
    if client is None:
        return False

    channel = trip_location_pubsub_channel(trip_id)
    try:
        await client.publish(channel, json.dumps(payload))
        return True
    except (RedisError, OSError, TypeError) as exc:
        logger.warning(
            "Redis Pub/Sub publish failed for trip_id=%s: %s",
            trip_id,
            exc,
        )
        return False


async def publish_trip_chat_event(
    trip_id: uuid.UUID,
    payload: dict[str, Any],
) -> bool:
    """
    Publish a persisted chat message or terminal `trip_status` event to `trip:chat:{trip_id}`.
    Returns True if published, False if Redis is unavailable or publish failed.
    """
    client = await get_redis_client()
    if client is None:
        return False

    channel = trip_chat_pubsub_channel(trip_id)
    try:
        await client.publish(channel, json.dumps(payload))
        return True
    except (RedisError, OSError, TypeError) as exc:
        logger.warning(
            "Redis Pub/Sub chat publish failed for trip_id=%s: %s",
            trip_id,
            exc,
        )
        return False


def user_notifications_pubsub_channel(user_id: uuid.UUID) -> str:
    """Return canonical Redis Pub/Sub channel for a user's live notification stream."""
    return f"user:notifications:{user_id}"


async def publish_notification_event(
    channel_name: str,
    payload: dict[str, Any],
) -> None:
    """
    Publish a durable notification outbox payload to Redis Pub/Sub.

    Raises:
    - `ValueError` / `TypeError` for permanent channel/payload serialization errors.
    - `RuntimeError` / `RedisError` / `OSError` for transient Redis unavailability.
    """
    if not isinstance(channel_name, str) or not channel_name.startswith("user:notifications:"):
        raise ValueError(f"Invalid notification Pub/Sub channel: {channel_name!r}")
    if not isinstance(payload, dict) or not payload.get("notification_id"):
        raise ValueError("Notification outbox payload must include 'notification_id'.")

    serialized = json.dumps(payload, allow_nan=False)
    client = await get_redis_client()
    if client is None:
        raise RuntimeError("Redis client is unavailable.")
    await client.publish(channel_name, serialized)
