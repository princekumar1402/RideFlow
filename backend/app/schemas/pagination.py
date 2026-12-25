"""
RideFlow — Shared Pagination Schema & Query Parameter Bounds (M14A / API-046)

Provides a standardized `PaginatedResponse[T]` envelope for upcoming endpoints
and reusable validated `limit`/`offset` FastAPI query bounds (`1..100`, `>= 0`).
"""

from typing import Annotated, Generic, TypeVar

from fastapi import Query
from pydantic import BaseModel, Field

T = TypeVar("T")

DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 100

LimitParam = Annotated[
    int,
    Query(ge=1, le=MAX_PAGE_LIMIT, description="Maximum items to return (1-100)"),
]
OffsetParam = Annotated[
    int,
    Query(ge=0, description="Number of items to skip (>= 0)"),
]


class PaginationParams(BaseModel):
    """Reusable validated pagination parameters."""

    limit: int = Field(default=DEFAULT_PAGE_LIMIT, ge=1, le=MAX_PAGE_LIMIT)
    offset: int = Field(default=0, ge=0)


class PaginatedResponse(BaseModel, Generic[T]):
    """Standardized pagination envelope for RideFlow list endpoints."""

    items: list[T]
    total: int = Field(ge=0)
    limit: int = Field(ge=1, le=MAX_PAGE_LIMIT)
    offset: int = Field(ge=0)
