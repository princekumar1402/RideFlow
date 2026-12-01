"""
RideFlow — Dispatch Domain Module (Milestone 7)
"""

from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.dispatch.repository import DispatchRepository, MatchingRepository
from app.modules.dispatch.schemas import (
    CandidateDriver,
    CandidateMatchQuery,
    DispatchCancelRequest,
    DispatchCreateRequest,
    DispatchRead,
)
from app.modules.dispatch.service import (
    ActiveDispatchAlreadyExistsError,
    CandidateMatchingService,
    DispatchError,
    DispatchNotFoundError,
    DispatchService,
    DriverNotEligibleForAssignmentError,
    InvalidDispatchStateTransitionError,
    InvalidRideStateForDispatchError,
    MatchingService,
    RideRequestNotFoundError,
    UnauthorizedDispatchAccessError,
)

__all__ = [
    "DispatchStatus",
    "RideDispatch",
    "CandidateDriver",
    "CandidateMatchQuery",
    "DispatchCreateRequest",
    "DispatchCancelRequest",
    "DispatchRead",
    "DispatchRepository",
    "MatchingRepository",
    "CandidateMatchingService",
    "MatchingService",
    "DispatchService",
    "DispatchError",
    "DispatchNotFoundError",
    "RideRequestNotFoundError",
    "UnauthorizedDispatchAccessError",
    "InvalidRideStateForDispatchError",
    "ActiveDispatchAlreadyExistsError",
    "InvalidDispatchStateTransitionError",
    "DriverNotEligibleForAssignmentError",
]
