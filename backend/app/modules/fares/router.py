"""
RideFlow — Fare Estimation API Router (Milestone 10, Phase 1)

Exposes:
- POST /api/v1/fares/estimate : Pre-booking informational fare estimate
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import rate_limit_fare_estimate
from app.database.session import get_db_session
from app.modules.auth.dependencies import require_role
from app.modules.fares.schemas import FareEstimateRequest, FareQuoteRead
from app.modules.fares.service import (
    FareError,
    FareService,
    FareValidationError,
    UnauthorizedFareAccessError,
)
from app.modules.users.models import User, UserRole

router = APIRouter()


def get_fare_service(
    session: AsyncSession = Depends(get_db_session),
) -> FareService:
    """Provide a FareService bound to the request's AsyncSession."""
    return FareService(session)


@router.post(
    "/estimate",
    response_model=FareQuoteRead,
    status_code=status.HTTP_201_CREATED,
    summary="Calculate and persist a pre-booking informational fare estimate",
    dependencies=[Depends(rate_limit_fare_estimate)],
    responses={
        401: {"description": "Missing or invalid access token"},
        403: {"description": "Only passengers or admins can request a fare estimate"},
        422: {"description": "Invalid coordinates, ride type, or distance bounds"},
        429: {"description": "Rate limit exceeded"},
    },
)
async def estimate_fare(
    payload: FareEstimateRequest,
    current_user: User = Depends(require_role(UserRole.PASSENGER, UserRole.ADMIN)),
    fare_service: FareService = Depends(get_fare_service),
) -> FareQuoteRead:
    """
    Calculate and persist an informational pre-booking `FareQuote`.
    Does not accept client-supplied monetary amounts.
    """
    try:
        return await fare_service.estimate_fare(
            current_user=current_user,
            payload=payload,
        )
    except UnauthorizedFareAccessError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except FareValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except FareError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
