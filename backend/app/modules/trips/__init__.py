"""
RideFlow — Trips Domain Module (Milestone 8, Phase 1)
"""

from app.modules.trips.models import (
    VALID_TRIP_TRANSITIONS,
    Trip,
    TripStatus,
    can_transition_trip,
)
from app.modules.trips.repository import TripRepository
from app.modules.trips.schemas import TripCancelRequest, TripRead
from app.modules.trips.service import (
    DispatchNotFoundForTripError,
    InvalidDispatchForTripError,
    InvalidRideStateForTripError,
    InvalidTripStateTransitionError,
    TripAlreadyExistsError,
    TripError,
    TripNotFoundError,
    TripService,
    UnauthorizedTripAccessError,
)

__all__ = [
    "Trip",
    "TripStatus",
    "VALID_TRIP_TRANSITIONS",
    "can_transition_trip",
    "TripCancelRequest",
    "TripRead",
    "TripRepository",
    "TripService",
    "TripError",
    "TripNotFoundError",
    "DispatchNotFoundForTripError",
    "UnauthorizedTripAccessError",
    "InvalidDispatchForTripError",
    "InvalidRideStateForTripError",
    "InvalidTripStateTransitionError",
    "TripAlreadyExistsError",
]
