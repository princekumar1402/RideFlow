"""
RideFlow — Redis-Backed Sliding/Fixed-Window Rate Limiter (M14A / API-047)

Provides proxy-aware client IP extraction and atomic Redis rate-limit
dependencies for security-sensitive endpoints.
"""

from collections.abc import Callable
import inspect
import ipaddress
import json
import logging

from fastapi import HTTPException, Request, status
from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis import get_redis_client

logger = logging.getLogger(__name__)

_RATE_LIMIT_INCR_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
end
local ttl = redis.call("TTL", KEYS[1])
return {current, ttl}
"""


def _normalize_ip(raw: str) -> str | None:
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def extract_client_ip(request: Request) -> str:
    """
    Extract client IP safely. Only honors `X-Forwarded-For` when the immediate
    TCP peer is in `settings.parsed_trusted_proxy_ips`, walking right-to-left
    to ignore client-spoofed left-side entries.
    """
    peer_raw = request.client.host if request.client and request.client.host else ""
    peer_ip = _normalize_ip(peer_raw) or peer_raw or "unknown"

    if peer_ip in settings.parsed_trusted_proxy_ips:
        xff = request.headers.get("X-Forwarded-For", "")
        if xff:
            candidates = [part.strip() for part in xff.split(",") if part.strip()]
            for raw in reversed(candidates):
                ip_str = _normalize_ip(raw)
                if ip_str is None:
                    continue
                if ip_str not in settings.parsed_trusted_proxy_ips:
                    return ip_str
            # All hops were trusted proxies; fall back to leftmost valid IP
            for raw in candidates:
                ip_str = _normalize_ip(raw)
                if ip_str is not None:
                    return ip_str

    return peer_ip


async def _extract_login_identifier(request: Request, client_ip: str) -> str:
    """Key login rate limit by client IP and normalized email when present."""
    email_part = ""
    try:
        body = await request.body()
        if body:
            parsed = json.loads(body)
            if isinstance(parsed, dict) and isinstance(parsed.get("email"), str):
                email_part = parsed["email"].strip().lower()[:128]
    except Exception:
        email_part = ""
    return f"{client_ip}:{email_part}" if email_part else client_ip


def make_rate_limiter(
    scope: str,
    limit_getter: Callable[[], int],
    window_getter: Callable[[], int],
    *,
    include_login_email: bool = False,
):
    """Build a reusable FastAPI dependency enforcing per-key Redis rate limits."""

    async def _enforce_rate_limit(request: Request) -> None:
        if not settings.is_rate_limit_enabled:
            return

        redis_client = get_redis_client()
        if inspect.isawaitable(redis_client):
            redis_client = await redis_client
        if redis_client is None:
            logger.warning("Rate limit skipped for scope=%s: Redis unavailable.", scope)
            return

        client_ip = extract_client_ip(request)
        if include_login_email:
            subject = await _extract_login_identifier(request, client_ip)
        else:
            subject = client_ip

        limit = max(1, int(limit_getter()))
        window_seconds = max(1, int(window_getter()))
        redis_key = f"ratelimit:{scope}:{subject}"

        try:
            raw_result = await redis_client.eval(
                _RATE_LIMIT_INCR_LUA, 1, redis_key, window_seconds
            )
            current_count = int(raw_result[0])
            ttl_remaining = max(1, int(raw_result[1]))
        except (RedisError, IndexError, TypeError, ValueError) as exc:
            logger.warning(
                "Rate limit bypassed for scope=%s due to Redis error: %s",
                scope,
                exc.__class__.__name__,
            )
            return

        if current_count > limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Rate limit exceeded. Please try again later.",
                headers={
                    "Retry-After": str(ttl_remaining),
                    "X-RateLimit-Limit": str(limit),
                    "X-RateLimit-Remaining": "0",
                },
            )

    return _enforce_rate_limit


rate_limit_login = make_rate_limiter(
    "auth_login",
    lambda: settings.RATE_LIMIT_AUTH_LOGIN_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_LOGIN_WINDOW_SECONDS,
    include_login_email=True,
)
rate_limit_register = make_rate_limiter(
    "auth_register",
    lambda: settings.RATE_LIMIT_AUTH_REGISTER_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_REGISTER_WINDOW_SECONDS,
)
rate_limit_refresh = make_rate_limiter(
    "auth_refresh",
    lambda: settings.RATE_LIMIT_AUTH_REFRESH_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_REFRESH_WINDOW_SECONDS,
)
rate_limit_forgot_password = make_rate_limiter(
    "auth_forgot_password",
    lambda: settings.RATE_LIMIT_AUTH_FORGOT_PASSWORD_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_FORGOT_PASSWORD_WINDOW_SECONDS,
    include_login_email=True,
)
rate_limit_forgot_password_ip = make_rate_limiter(
    "auth_forgot_password_ip",
    lambda: settings.RATE_LIMIT_AUTH_FORGOT_PASSWORD_IP_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_FORGOT_PASSWORD_IP_WINDOW_SECONDS,
)
rate_limit_reset_password = make_rate_limiter(
    "auth_reset_password",
    lambda: settings.RATE_LIMIT_AUTH_RESET_PASSWORD_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_RESET_PASSWORD_WINDOW_SECONDS,
)
rate_limit_change_password = make_rate_limiter(
    "auth_change_password",
    lambda: settings.RATE_LIMIT_AUTH_CHANGE_PASSWORD_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_CHANGE_PASSWORD_WINDOW_SECONDS,
)
rate_limit_verify_email = make_rate_limiter(
    "auth_verify_email",
    lambda: settings.RATE_LIMIT_AUTH_VERIFY_EMAIL_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_VERIFY_EMAIL_WINDOW_SECONDS,
)
rate_limit_resend_verification = make_rate_limiter(
    "auth_resend_verification",
    lambda: settings.RATE_LIMIT_AUTH_RESEND_VERIFICATION_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_RESEND_VERIFICATION_WINDOW_SECONDS,
    include_login_email=True,
)
rate_limit_resend_verification_ip = make_rate_limiter(
    "auth_resend_verification_ip",
    lambda: settings.RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_LIMIT,
    lambda: settings.RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_WINDOW_SECONDS,
)
rate_limit_ws_ticket = make_rate_limiter(
    "ws_ticket",
    lambda: settings.RATE_LIMIT_WS_TICKET_LIMIT,
    lambda: settings.RATE_LIMIT_WS_TICKET_WINDOW_SECONDS,
)
rate_limit_fare_estimate = make_rate_limiter(
    "fare_estimate",
    lambda: settings.RATE_LIMIT_FARE_ESTIMATE_LIMIT,
    lambda: settings.RATE_LIMIT_FARE_ESTIMATE_WINDOW_SECONDS,
)
rate_limit_webhook = make_rate_limiter(
    "webhook_razorpay",
    lambda: settings.RATE_LIMIT_WEBHOOK_LIMIT,
    lambda: settings.RATE_LIMIT_WEBHOOK_WINDOW_SECONDS,
)
