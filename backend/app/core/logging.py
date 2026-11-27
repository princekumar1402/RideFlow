"""
RideFlow — Structured Logging Configuration

Configures Python's standard `logging` module with a consistent format
suitable for both development (human-readable) and production (JSON).
In a later milestone this will be replaced with structlog or python-json-logger
for machine-parseable structured output.
"""

import logging
import sys


def configure_logging(level: str = "INFO") -> None:
    """
    Set up the root logger.

    Call once at application startup (in main.py), before any other
    module emits log records.
    """
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
        stream=sys.stdout,
    )
    # Silence noisy third-party loggers in development.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
