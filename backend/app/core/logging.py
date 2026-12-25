"""
RideFlow — Logging Configuration & Correlation Context (M14A / API-049)

Supports standard human-readable text logs and structured JSON logs with
request correlation IDs via `contextvars`.
"""

from contextvars import ContextVar, Token
from datetime import datetime, timezone
import json
import logging
import sys

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")


def bind_request_id(request_id: str) -> Token[str]:
    """Bind a correlation request ID to the current async execution context."""
    return request_id_var.set(request_id)


def reset_request_id(token: Token[str]) -> None:
    """Restore the previous correlation request ID context."""
    request_id_var.reset(token)


class RequestIdFilter(logging.Filter):
    """Attach `request_id` from ContextVar to every emitted LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_var.get("-")
        return True


class JsonLogFormatter(logging.Formatter):
    """Minimal structured JSON formatter for machine-parseable production logs."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", "-"),
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=True)


def configure_logging(level: str = "INFO", log_format: str = "text") -> None:
    """Set up root logger with correlation ID filter and text/JSON formatting."""
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    formatter: logging.Formatter
    if log_format.strip().lower() == "json":
        formatter = JsonLogFormatter()
    else:
        formatter = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(request_id)s | %(name)s | %(message)s",
            datefmt="%Y-%m-%dT%H:%M:%S",
        )

    if not root.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(formatter)
        handler.addFilter(RequestIdFilter())
        root.addHandler(handler)
    else:
        for existing in root.handlers:
            if not any(isinstance(f, RequestIdFilter) for f in existing.filters):
                existing.addFilter(RequestIdFilter())
            if isinstance(existing, logging.StreamHandler) and existing.stream in (
                sys.stdout,
                sys.stderr,
            ):
                existing.setFormatter(formatter)

    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
