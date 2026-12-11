"""
RideFlow — Cancellation Charge Policy & Retrieval Service (Milestone 10, Phase 4B)

NOTE: The grace period (`FARE_CANCEL_GRACE_SECONDS`) and per-ride-type fee
amounts (`FARE_STANDARD_CANCEL_FEE_PAISE`, `FARE_PREMIUM_CANCEL_FEE_PAISE`,
`FARE_XL_CANCEL_FEE_PAISE`) in `Settings` are PROVISIONAL / UNAPPROVED defaults
pending product and business policy approval.
"""

from datetime import datetime, timezone
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
)
from app.modules.payments.repository import CancellationChargeRepository
from app.modules.payments.schemas import CancellationChargeRead
from app.modules.payments.service import (
    PaymentNotFoundError,
    UnauthorizedPaymentAccessError,
)
from app.modules.rides.models import RideType
from app.modules.trips.models import Trip, TripStatus
from app.modules.trips.repository import TripRepository
from app.modules.users.models import User, UserRole


def _configured_fee_for_ride_type(ride_type: RideType) -> int:
    mapping = {
        RideType.STANDARD: settings.FARE_STANDARD_CANCEL_FEE_PAISE,
        RideType.PREMIUM: settings.FARE_PREMIUM_CANCEL_FEE_PAISE,
        RideType.XL: settings.FARE_XL_CANCEL_FEE_PAISE,
    }
    return mapping[ride_type]


class CancellationChargeService:
    """
    Computes and persists `CancellationCharge` snapshots atomically inside
    Trip cancellation transactions, and serves authorized charge lookups.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.charge_repo = CancellationChargeRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)

    async def compute_and_persist_charge(
        self,
        *,
        trip: Trip,
        ride_type: RideType,
        trip_status_at_cancel: TripStatus,
        cancelled_by_user_id: uuid.UUID,
        cancelled_by_role: UserRole,
        cancelled_at: datetime,
        cascade: bool = False,
    ) -> CancellationCharge:
        """
        Compute and persist `CancellationCharge` in the caller's active transaction.
        Caller must already hold `Trip (FOR UPDATE)` before calling `mark_cancelled`.
        """
        configured_fee = _configured_fee_for_ride_type(ride_type)
        grace_seconds = settings.FARE_CANCEL_GRACE_SECONDS

        fee_paise = 0
        grace_period_applied = False
        settlement_status = CancellationSettlementStatus.WAIVED
        elapsed_seconds: float | None = None

        if (
            not cascade
            and cancelled_by_role == UserRole.PASSENGER
            and trip_status_at_cancel in {TripStatus.ACCEPTED, TripStatus.IN_PROGRESS}
        ):
            if trip_status_at_cancel == TripStatus.ACCEPTED:
                ref_ts = trip.accepted_at or trip.created_at
                if ref_ts.tzinfo is None:
                    ref_ts = ref_ts.replace(tzinfo=timezone.utc)
                now_ts = (
                    cancelled_at
                    if cancelled_at.tzinfo is not None
                    else cancelled_at.replace(tzinfo=timezone.utc)
                )
                elapsed_seconds = max(0.0, (now_ts - ref_ts).total_seconds())
                if elapsed_seconds <= grace_seconds:
                    grace_period_applied = True
                    fee_paise = 0
                    settlement_status = CancellationSettlementStatus.WAIVED
                else:
                    fee_paise = configured_fee
                    settlement_status = (
                        CancellationSettlementStatus.PENDING
                        if fee_paise > 0
                        else CancellationSettlementStatus.WAIVED
                    )
            else:
                # IN_PROGRESS passenger cancellation
                fee_paise = configured_fee
                settlement_status = (
                    CancellationSettlementStatus.PENDING
                    if fee_paise > 0
                    else CancellationSettlementStatus.WAIVED
                )

        policy_snapshot = {
            "provisional_policy": True,
            "cascade": cascade,
            "cancelled_by_role": cancelled_by_role.value,
            "trip_status_at_cancel": trip_status_at_cancel.value,
            "ride_type": ride_type.value,
            "grace_seconds": grace_seconds,
            "grace_period_applied": grace_period_applied,
            "elapsed_seconds": elapsed_seconds,
            "configured_fee_paise": configured_fee,
            "applied_fee_paise": fee_paise,
        }

        charge = CancellationCharge(
            trip_id=trip.id,
            passenger_id=trip.passenger_id,
            cancelled_by_user_id=cancelled_by_user_id,
            cancelled_by_role=cancelled_by_role,
            trip_status_at_cancel=trip_status_at_cancel,
            ride_type=ride_type,
            fee_paise=fee_paise,
            currency=settings.FARE_CURRENCY,
            grace_period_applied=grace_period_applied,
            policy_snapshot=policy_snapshot,
            settlement_status=settlement_status,
            payment_id=None,
        )
        return await self.charge_repo.create_charge(charge)

    async def get_trip_cancellation_charge(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
    ) -> CancellationChargeRead:
        """
        Retrieve the `CancellationCharge` for `trip_id`.
        Allowed for owning passenger, assigned driver, or Admin.
        """
        trip = await self.trip_repo.get_by_id(trip_id)
        if trip is None:
            raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

        if current_user.role != UserRole.ADMIN:
            is_passenger = trip.passenger_id == current_user.id
            is_driver = False
            if not is_passenger and trip.driver_profile_id is not None:
                driver_profile = await self.driver_repo.get_by_id(
                    trip.driver_profile_id
                )
                is_driver = (
                    driver_profile is not None
                    and driver_profile.user_id == current_user.id
                )
            if not is_passenger and not is_driver:
                raise UnauthorizedPaymentAccessError(
                    "Not authorized to view this trip's cancellation charge."
                )

        charge = await self.charge_repo.get_by_trip_id(trip_id)
        if charge is None:
            raise PaymentNotFoundError(
                f"No cancellation charge found for trip '{trip_id}'."
            )
        return CancellationChargeRead.model_validate(charge)
