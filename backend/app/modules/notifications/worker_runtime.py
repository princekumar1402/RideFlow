"""
RideFlow — Shared Notification Worker Runtime Helpers (Milestone 19.2)

Provides:
- Idempotent logging configuration for standalone worker processes
- Cross-platform SIGINT/SIGTERM graceful shutdown signal registration
- Optional heartbeat file updates for Docker Compose healthchecks
- Resilient async polling loop with bounded exponential backoff on transient errors
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import json
import logging
import os
from pathlib import Path
import signal
import time
from typing import Any

logger = logging.getLogger(__name__)


def configure_worker_logging() -> None:
    """Configure root logging for standalone worker processes if unconfigured."""
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        )


def install_signal_handlers(stop_event: asyncio.Event) -> None:
    """Register SIGINT and SIGTERM handlers that set `stop_event`."""
    loop = asyncio.get_running_loop()

    def _handle_signal(*_args: object) -> None:
        loop.call_soon_threadsafe(stop_event.set)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except (NotImplementedError, RuntimeError, ValueError):
            try:
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                pass


def resolve_heartbeat_file(explicit_path: str | None = None) -> str | None:
    """Return configured heartbeat file path from argument or environment."""
    candidate = explicit_path if explicit_path is not None else os.getenv("WORKER_HEARTBEAT_FILE")
    if candidate is None:
        return None
    stripped = candidate.strip()
    return stripped or None


def touch_heartbeat(heartbeat_file: str | None) -> None:
    """Update heartbeat file mtime/timestamp for container liveness checks."""
    if not heartbeat_file:
        return
    try:
        path = Path(heartbeat_file)
        if path.parent and not path.parent.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{time.time():.6f}\n", encoding="utf-8")
    except OSError as exc:
        logger.warning("Failed to update worker heartbeat file %s: %s", heartbeat_file, exc)


def compute_worker_error_backoff(
    poll_interval: float,
    consecutive_errors: int,
    *,
    max_backoff: float = 60.0,
) -> float:
    """Compute bounded exponential backoff delay after transient loop errors."""
    base = max(0.5, float(poll_interval))
    exponent = min(max(0, consecutive_errors - 1), 5)
    return min(base * (2**exponent), max_backoff)


async def run_worker_loop(
    *,
    worker_name: str,
    run_once_fn: Callable[[], Awaitable[Any]],
    format_report_fn: Callable[[Any], dict[str, Any]],
    once: bool,
    poll_interval: float,
    stop_event: asyncio.Event,
    heartbeat_file: str | None = None,
) -> int:
    """Run a worker batch either once or in a signal-aware resilient polling loop."""
    consecutive_errors = 0
    resolved_heartbeat = resolve_heartbeat_file(heartbeat_file)
    touch_heartbeat(resolved_heartbeat)
    logger.info(
        "%s started (mode=%s, poll_interval=%.2fs)",
        worker_name,
        "once" if once else "loop",
        poll_interval,
    )

    while not stop_event.is_set():
        try:
            report = await run_once_fn()
            consecutive_errors = 0
            touch_heartbeat(resolved_heartbeat)
            print(json.dumps(format_report_fn(report)))
        except Exception:
            if once:
                logger.exception("%s failed in --once mode", worker_name)
                raise
            consecutive_errors += 1
            backoff = compute_worker_error_backoff(poll_interval, consecutive_errors)
            logger.exception(
                "%s iteration failed (consecutive_errors=%d); backing off for %.2fs",
                worker_name,
                consecutive_errors,
                backoff,
            )
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=backoff)
            except asyncio.TimeoutError:
                continue
            break

        if once:
            break

        try:
            await asyncio.wait_for(
                stop_event.wait(),
                timeout=max(0.05, float(poll_interval)),
            )
        except asyncio.TimeoutError:
            continue

    logger.info("%s shutting down cleanly", worker_name)
    return 0
