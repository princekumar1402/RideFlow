"""
RideFlow — Cancellation Charge Policy, Settlement & Waiver Service
(Milestone 10, Phase 4B / M14D.2 FIN-005)
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.payments.audit import record_financial_audit_log_in_tx
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    FinancialAuditLog,
)
from app.modules.payments.repository import (
    CancellationChargeRepository,
    PaymentRepository,
)
from app.modules.payments.schemas import (
    CancellationChargeRead,
    CancellationChargeWaiveRequest,
)
from app.modules.payments.service import (
    PaymentNotFoundError,
    PaymentStateConflictError,
    PaymentValidationError,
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
        self.payment_repo = PaymentRepository(session)
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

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
            "provisional_policy": False,
            "policy_version": "m14d2_approved",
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

    async def admin_waive_cancellation_charge(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        idempotency_key: str,
        payload: CancellationChargeWaiveRequest,
    ) -> tuple[CancellationChargeRead, bool]:
        """
        Admin-only atomic waiver of a `PENDING` `CancellationCharge`.
        Locks in canonical order:
        `DriverProfile -> Trip -> Payment -> CancellationCharge`
        and writes an immutable `FinancialAuditLog` entry in the same transaction.
        """
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError(
                "Only ADMIN users may waive cancellation charges."
            )
        cleaned_key = (idempotency_key or "").strip()
        if not cleaned_key or len(cleaned_key) > 128:
            raise PaymentValidationError(
                "Idempotency-Key header is required and must be 1..128 characters."
            )

        trip_meta = await self.trip_repo.get_by_id(trip_id)
        if trip_meta is None:
            raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

        async with self._transaction():
            if trip_meta.driver_profile_id is not None:
                await self.driver_repo.get_by_id_for_update(
                    trip_meta.driver_profile_id
                )
            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise PaymentNotFoundError(f"Trip '{trip_id}' not found.")

            active_payment = await self.payment_repo.get_active_or_captured_for_trip(
                trip.id, for_update=True
            )
            charge = await self.charge_repo.get_by_trip_id_for_update(trip.id)
            if charge is None:
                raise PaymentNotFoundError(
                    f"No cancellation charge found for trip '{trip_id}'."
                )

            scoped_key = f"waive_cancel:{charge.id}:{cleaned_key}"[:160]
            existing_audit = (
                await self.session.execute(
                    select(FinancialAuditLog).where(
                        FinancialAuditLog.action == "waive_cancellation_charge",
                        FinancialAuditLog.entity_id == str(charge.id),
                        FinancialAuditLog.idempotency_key == scoped_key,
                    )
                )
            ).scalar_one_or_none()
            if existing_audit is not None:
                if existing_audit.reason != payload.reason:
                    raise PaymentStateConflictError(
                        "Idempotency-Key reused with a different waiver reason."
                    )
                return CancellationChargeRead.model_validate(charge), False

            if charge.settlement_status != CancellationSettlementStatus.PENDING:
                raise PaymentStateConflictError(
                    f"Cancellation charge is already '{charge.settlement_status.value}' and cannot be waived."
                )

            if active_payment is not None:
                raise PaymentStateConflictError(
                    "Cannot waive cancellation charge while an active or captured payment exists."
                )

            pg_now = await self.payment_repo.get_db_now()
            before_state = {
                "settlement_status": charge.settlement_status.value,
                "fee_paise": charge.fee_paise,
                "payment_id": str(charge.payment_id) if charge.payment_id else None,
            }
            charge.settlement_status = CancellationSettlementStatus.WAIVED
            charge.policy_snapshot = {
                **(charge.policy_snapshot or {}),
                "admin_waived": True,
                "waived_by_user_id": str(current_user.id),
                "waived_reason": payload.reason,
                "waived_at": pg_now.isoformat(),
            }
            await record_financial_audit_log_in_tx(
                self.session,
                admin_user_id=current_user.id,
                action="waive_cancellation_charge",
                entity_type="cancellation_charge",
                entity_id=charge.id,
                idempotency_key=scoped_key,
                reason=payload.reason,
                before_state=before_state,
                after_state={
                    "settlement_status": charge.settlement_status.value,
                    "fee_paise": charge.fee_paise,
                    "admin_waived": True,
                },
            )
            await self.session.flush()
            await self.session.refresh(charge)
            return CancellationChargeRead.model_validate(charge), True
