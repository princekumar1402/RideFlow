"""
RideFlow — HTTP Security Headers & Request Correlation Middleware (M14A / API-048, API-049)
"""

import re
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import settings
from app.core.logging import bind_request_id, reset_request_id

_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SENSITIVE_CACHE_PREFIXES = (
    "/api/v1/auth/",
    "/api/v1/users/me",
    "/api/v1/ws/tickets",
)
_SENSITIVE_CACHE_SEGMENTS = frozenset(
    {
        "payment",
        "payments",
        "refund",
        "refunds",
        "payout",
        "payouts",
        "payout-methods",
        "earnings",
        "ledger",
        "reconciliation",
        "cancellation-charge",
        "documents",
    }
)


def _is_sensitive_no_store_path(path: str) -> bool:
    """Return True when the API route returns sensitive financial or auth payloads."""
    if path.startswith(_SENSITIVE_CACHE_PREFIXES):
        return True
    if not path.startswith("/api/v1/"):
        return False
    segments = [segment for segment in path.split("/") if segment]
    return bool(_SENSITIVE_CACHE_SEGMENTS.intersection(segments))


def _resolve_request_id(request: Request) -> str:
    candidate = (request.headers.get("X-Request-ID") or "").strip()
    if candidate and _SAFE_REQUEST_ID_RE.match(candidate):
        return candidate
    return uuid.uuid4().hex


class RequestCorrelationMiddleware(BaseHTTPMiddleware):
    """Attach a sanitized `X-Request-ID` to log context and every HTTP response."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        req_id = _resolve_request_id(request)
        token = bind_request_id(req_id)
        request.state.request_id = req_id
        try:
            response = await call_next(request)
        finally:
            reset_request_id(token)
        response.headers.setdefault("X-Request-ID", req_id)
        return response


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Apply baseline HTTP security headers across all responses."""

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy", "strict-origin-when-cross-origin"
        )
        response.headers.setdefault(
            "Permissions-Policy", "geolocation=(), microphone=(), camera=()"
        )

        path = request.url.path
        if _is_sensitive_no_store_path(path):
            response.headers.setdefault("Cache-Control", "no-store")

        if settings.APP_ENV.strip().lower() in {"production", "staging"}:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response
