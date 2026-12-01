"""
RideFlow — Shared Validation Helpers (Milestone 5)

Reusable field validation and normalization utilities shared across domain schemas.
"""

import math
import re
from typing import Any

E164_PHONE_RE = re.compile(r"^\+[1-9]\d{6,14}$")


def validate_coordinate(
    value: Any,
    field_name: str,
    *,
    min_val: float,
    max_val: float,
) -> float:
    """Validate that a coordinate is a finite number (rejecting booleans) within bounds."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number.")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{field_name} must be finite (NaN/Infinity rejected).")
    if num < min_val or num > max_val:
        raise ValueError(f"{field_name} must be between {min_val} and {max_val}.")
    return num


def validate_trimmed_text(
    value: str,
    field_name: str,
    *,
    min_len: int = 2,
    max_len: int = 100,
) -> str:
    """Strip surrounding whitespace and enforce character length bounds."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if len(cleaned) < min_len or len(cleaned) > max_len:
        raise ValueError(
            f"{field_name} must be between {min_len} and {max_len} characters."
        )
    return cleaned


def validate_name(value: str, field_name: str = "full_name") -> str:
    """Validate required display/full name (2-100 trimmed characters)."""
    return validate_trimmed_text(value, field_name, min_len=2, max_len=100)


def validate_optional_name(
    value: str | None,
    field_name: str,
) -> str | None:
    """Validate optional name; preserves None."""
    if value is None:
        return None
    return validate_name(value, field_name)


def validate_e164_phone(value: str, field_name: str = "phone_number") -> str:
    """Validate and normalize required E.164 phone number."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if not E164_PHONE_RE.match(cleaned):
        raise ValueError(
            f"{field_name} must be in E.164 format (e.g. +14155552671)."
        )
    return cleaned


def validate_optional_e164_phone(
    value: str | None,
    field_name: str = "phone_number",
) -> str | None:
    """Validate optional E.164 phone number; preserves None."""
    if value is None:
        return None
    return validate_e164_phone(value, field_name)


def validate_optional_notes(
    value: str | None,
    field_name: str = "default_pickup_notes",
    *,
    max_len: int = 255,
) -> str | None:
    """Normalize optional notes; whitespace-only becomes None."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_len:
        raise ValueError(f"{field_name} must not exceed {max_len} characters.")
    return cleaned
