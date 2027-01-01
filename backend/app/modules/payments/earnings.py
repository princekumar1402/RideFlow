"""
RideFlow — Driver Earnings Ledger & Balance Service (Milestone 10, Phase 5B)

Implements:
- Server-authoritative integer-paise commission and net earning calculation
  using Decimal + ROUND_HALF_UP (with provisional `DRIVER_COMMISSION_BPS`)
- Idempotent `TRIP_EARNING_CREDIT` (online) and `CASH_COMMISSION_DEBIT` (cash)
  supporting both `complete_trip -> capture` and `capture -> complete_trip`
- Proportional + full-remainder `REFUND_REVERSAL_DEBIT` / `CASH_REFUND_CREDIT`
  including post-payout negative balance (deficit) visibility
- Atomic `DriverLedgerEntry` + `DriverBalance` updates under canonical lock order:
  `DriverProfile -> ... -> DriverBalance -> DriverLedgerEntry`
- ADMIN-only manual ledger adjustments & driver earnings summary/ledger queries
- Materialized-vs-ledger balance reconciliation helper
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import logging
from typing import Any
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.drivers.sessions import ist_day_window_utc
from app.modules.fares.models import TripFare
from app.modules.fares.repository import FareRepository
from app.modules.payments.models import (
    DriverBalance,
    DriverBalanceSnapshot,
    DriverLedgerEntry,
    LedgerEntryType,
    Payment,
    PaymentMethod,
    PaymentStatus,
    Refund,
    RefundStatus,
    compute_driver_balance_snapshot,
)
from app.modules.payments.repository import EarningsRepository, PaymentRepository
from app.modules.payments.schemas import (
    AdminLedgerAdjustmentRequest,
    DriverEarningsSummaryRead,
    DriverLedgerEntryRead,
    DriverRideEarningRead,
)
from app.modules.payments.service import (
    PaymentNotFoundError,
    PaymentStateConflictError,
    PaymentValidationError,
    UnauthorizedPaymentAccessError,
)
from app.modules.trips.models import Trip, TripStatus
from app.modules.trips.repository import TripRepository
from app.modules.users.models import User, UserRole
from app.schemas.pagination import PaginatedResponse
from app.modules.users.repository import UserRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EarningCalculation:
    """Deterministic integer-paise earning breakdown."""

    gross_fare_paise: int
    platform_fee_paise: int
    commissionable_fare_paise: int
    commission_bps: int
    commission_paise: int
    total_platform_take_paise: int
    driver_net_earning_paise: int


@dataclass(frozen=True)
class BalanceReconciliationResult:
    """Comparison between materialized `DriverBalance` and immutable ledger."""

    driver_profile_id: uuid.UUID
    is_consistent: bool
    materialized: DriverBalanceSnapshot
    computed: DriverBalanceSnapshot
    diffs: dict[str, tuple[int, int]]


def calculate_trip_earning(
    *,
    gross_fare_paise: int,
    platform_fee_paise: int,
    commission_bps: int | None = None,
) -> EarningCalculation:
    """
    Calculate commission and net driver earning in integer paise using Decimal
    and `ROUND_HALF_UP`.

    Note: `DRIVER_COMMISSION_BPS` is a provisional/unapproved default.
    """
    bps = (
        commission_bps
        if commission_bps is not None
        else settings.DRIVER_COMMISSION_BPS
    )
    if gross_fare_paise < 0 or platform_fee_paise < 0:
        raise ValueError("Fare and platform fee must be non-negative.")
    if not (0 <= bps <= 10000):
        raise ValueError("commission_bps must be between 0 and 10000.")

    commissionable = gross_fare_paise - platform_fee_paise
    if commissionable < 0:
        raise ValueError("platform_fee_paise cannot exceed gross_fare_paise.")

    commission_paise = int(
        (Decimal(commissionable) * Decimal(bps) / Decimal(10000)).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP
        )
    )
    total_take = platform_fee_paise + commission_paise
    driver_net = gross_fare_paise - total_take
    if driver_net < 0:
        raise ValueError("Calculated driver_net_earning_paise cannot be negative.")

    return EarningCalculation(
        gross_fare_paise=gross_fare_paise,
        platform_fee_paise=platform_fee_paise,
        commissionable_fare_paise=commissionable,
        commission_bps=bps,
        commission_paise=commission_paise,
        total_platform_take_paise=total_take,
        driver_net_earning_paise=driver_net,
    )


class EarningsService:
    """
    Manages immutable `DriverLedgerEntry` records and atomic `DriverBalance` updates.
    """

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.earnings_repo = EarningsRepository(session)
        self.payment_repo = PaymentRepository(session)
        self.trip_repo = TripRepository(session)
        self.fare_repo = FareRepository(session)
        self.driver_repo = DriverRepository(session)
        self.user_repo = UserRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    async def _append_entry_and_update_balance(
        self,
        *,
        driver_profile_id: uuid.UUID,
        entry: DriverLedgerEntry,
        is_earning_entry: bool,
    ) -> tuple[bool, DriverLedgerEntry]:
        """
        Atomically append `entry` and update `DriverBalance` within the caller's
        active transaction. Caller must already hold `DriverProfile (FOR UPDATE)`.
        """
        existing = await self.earnings_repo.get_ledger_entry_by_idempotency(
            entry.idempotency_key
        )
        if existing is not None:
            return False, existing

        balance = await self.earnings_repo.get_or_create_balance_for_update(
            driver_profile_id,
            currency=entry.currency,
        )
        try:
            async with self.session.begin_nested():
                await self.earnings_repo.create_ledger_entry(entry)
        except IntegrityError:
            dup = await self.earnings_repo.get_ledger_entry_by_idempotency(
                entry.idempotency_key
            )
            assert dup is not None
            return False, dup

        if is_earning_entry:
            balance.lifetime_earned_paise += entry.amount_paise
        balance.available_balance_paise += entry.amount_paise
        await self.session.flush()
        return True, entry

    async def record_trip_earning_in_tx(
        self,
        *,
        trip_id: uuid.UUID,
    ) -> tuple[str, DriverLedgerEntry | None]:
        """
        Evaluate eligibility and record the driver's earning (`TRIP_EARNING_CREDIT`
        for online or `CASH_COMMISSION_DEBIT` for cash) inside the caller's
        already-open transaction.

        Caller MUST already hold `DriverProfile -> Trip` (and `Payment` if applicable)
        in canonical lock order.
        """
        trip = await self.trip_repo.get_by_id(trip_id)
        if trip is None or trip.status != TripStatus.COMPLETED:
            return "ineligible_trip_state", None
        if trip.driver_profile_id is None:
            return "missing_driver", None

        driver_profile = await self.driver_repo.get_by_id(trip.driver_profile_id)
        if driver_profile is None:
            return "missing_driver", None
        driver_user = await self.user_repo.get_by_id(driver_profile.user_id)
        if driver_user is None or driver_user.role != UserRole.DRIVER:
            return "invalid_driver_identity", None

        trip_fare = await self.fare_repo.get_trip_fare_by_trip_id(trip.id)
        if trip_fare is None:
            return "missing_trip_fare", None

        payment = await self.payment_repo.get_active_or_captured_for_trip(
            trip.id, for_update=False
        )
        if payment is None or payment.trip_id != trip.id:
            return "missing_payment", None
        if payment.status not in {
            PaymentStatus.CAPTURED,
            PaymentStatus.PARTIALLY_REFUNDED,
            PaymentStatus.REFUNDED,
        }:
            return "payment_not_captured", None

        if (
            payment.captured_amount_paise != trip_fare.total_amount_paise
            or payment.currency.upper() != trip_fare.currency.upper()
            or trip_fare.total_amount_paise < trip_fare.platform_fee_paise
        ):
            logger.warning(
                "Earning skipped due to payment/fare mismatch trip_id=%s payment_id=%s",
                trip.id,
                payment.id,
            )
            return "amount_mismatch", None

        idem_key = f"earning:trip:{trip.id}"
        existing = await self.earnings_repo.get_ledger_entry_by_idempotency(idem_key)
        if existing is not None:
            return "already_recorded", existing

        calc = calculate_trip_earning(
            gross_fare_paise=trip_fare.total_amount_paise,
            platform_fee_paise=trip_fare.platform_fee_paise,
        )
        snapshot: dict[str, Any] = {
            "provisional_policy": True,
            "commission_bps": calc.commission_bps,
            "gross_fare_paise": calc.gross_fare_paise,
            "platform_fee_paise": calc.platform_fee_paise,
            "commissionable_fare_paise": calc.commissionable_fare_paise,
            "commission_paise": calc.commission_paise,
            "total_platform_take_paise": calc.total_platform_take_paise,
            "driver_net_earning_paise": calc.driver_net_earning_paise,
            "payment_method": payment.method.value,
            "rounding": "ROUND_HALF_UP",
        }

        if payment.method == PaymentMethod.ONLINE_GATEWAY:
            if calc.driver_net_earning_paise == 0:
                return "zero_net_earning", None
            entry_type = LedgerEntryType.TRIP_EARNING_CREDIT
            signed_amount = calc.driver_net_earning_paise
            desc = f"Net driver earning for online trip {trip.id}"
        else:
            if calc.total_platform_take_paise == 0:
                return "zero_cash_commission", None
            entry_type = LedgerEntryType.CASH_COMMISSION_DEBIT
            signed_amount = -calc.total_platform_take_paise
            desc = f"Platform fee and commission debit for cash trip {trip.id}"

        new_entry = DriverLedgerEntry(
            driver_profile_id=driver_profile.id,
            entry_type=entry_type,
            amount_paise=signed_amount,
            currency=trip_fare.currency.upper(),
            idempotency_key=idem_key,
            trip_id=trip.id,
            payment_id=payment.id,
            description=desc,
            calculation_snapshot=snapshot,
        )
        created, persisted = await self._append_entry_and_update_balance(
            driver_profile_id=driver_profile.id,
            entry=new_entry,
            is_earning_entry=True,
        )
        if created and persisted.entry_type == LedgerEntryType.TRIP_EARNING_CREDIT:
            from app.modules.notifications.events import emit_earnings_credited_in_tx

            await emit_earnings_credited_in_tx(
                self.session,
                driver_user_id=driver_profile.user_id,
                ledger_entry_id=persisted.id,
                trip_id=trip.id,
                amount_paise=persisted.amount_paise,
                currency=persisted.currency,
            )
        return ("recorded" if created else "already_recorded"), persisted

    async def record_refund_reversal_in_tx(
        self,
        *,
        payment: Payment,
        refund: Refund,
    ) -> tuple[str, DriverLedgerEntry | None]:
        """
        Record deterministic `REFUND_REVERSAL_DEBIT` (for online refunds) or
        `CASH_REFUND_CREDIT` (for cash refunds) when `refund.status == SUCCEEDED`.

        Caller MUST already hold `DriverProfile -> Trip -> Payment -> Refund`
        in canonical lock order.
        """
        if refund.status != RefundStatus.SUCCEEDED:
            return "refund_not_succeeded", None

        idem_key = f"refund_rev:refund:{refund.id}"
        existing = await self.earnings_repo.get_ledger_entry_by_idempotency(idem_key)
        if existing is not None:
            return "already_recorded", existing

        original = await self.earnings_repo.get_trip_earning_entry(payment.trip_id)
        if original is None:
            return "no_original_earning", None

        snap = original.calculation_snapshot or {}
        gross_fare_paise = snap.get("gross_fare_paise")
        if (
            not isinstance(gross_fare_paise, int)
            or isinstance(gross_fare_paise, bool)
            or gross_fare_paise <= 0
        ):
            logger.warning(
                "Ambiguous original earning snapshot for refund reversal refund_id=%s",
                refund.id,
            )
            refund.manual_review_required = True
            return "manual_review_required", None

        orig_abs = abs(original.amount_paise)
        already_adjusted = await self.earnings_repo.sum_refund_adjustments_for_payment(
            payment.id
        )
        remaining_reversible = orig_abs - already_adjusted
        if remaining_reversible <= 0:
            return "nothing_remaining", None

        if payment.refunded_amount_paise >= gross_fare_paise:
            adj_abs = remaining_reversible
        else:
            proportional = int(
                (
                    Decimal(orig_abs)
                    * Decimal(refund.amount_paise)
                    / Decimal(gross_fare_paise)
                ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
            adj_abs = min(proportional, remaining_reversible)

        if adj_abs <= 0:
            return "zero_adjustment", None

        if original.entry_type == LedgerEntryType.TRIP_EARNING_CREDIT:
            entry_type = LedgerEntryType.REFUND_REVERSAL_DEBIT
            signed_amount = -adj_abs
            desc = f"Driver earning reversal for refund {refund.id}"
        else:
            entry_type = LedgerEntryType.CASH_REFUND_CREDIT
            signed_amount = adj_abs
            desc = f"Cash commission credit for refund {refund.id}"

        rev_snap = {
            "provisional_policy": True,
            "original_entry_id": str(original.id),
            "original_amount_paise": original.amount_paise,
            "gross_fare_paise": gross_fare_paise,
            "refund_amount_paise": refund.amount_paise,
            "payment_refunded_total_paise": payment.refunded_amount_paise,
            "already_adjusted_paise": already_adjusted,
            "adjustment_abs_paise": adj_abs,
            "is_full_refund_remainder": payment.refunded_amount_paise >= gross_fare_paise,
            "rounding": "ROUND_HALF_UP",
        }

        new_entry = DriverLedgerEntry(
            driver_profile_id=original.driver_profile_id,
            entry_type=entry_type,
            amount_paise=signed_amount,
            currency=original.currency,
            idempotency_key=idem_key,
            trip_id=payment.trip_id,
            payment_id=payment.id,
            refund_id=refund.id,
            description=desc,
            calculation_snapshot=rev_snap,
        )
        created, persisted = await self._append_entry_and_update_balance(
            driver_profile_id=original.driver_profile_id,
            entry=new_entry,
            is_earning_entry=True,
        )
        return ("recorded" if created else "already_recorded"), persisted

    async def admin_adjust_balance(
        self,
        *,
        current_user: User,
        driver_profile_id: uuid.UUID,
        idempotency_key: str,
        payload: AdminLedgerAdjustmentRequest,
    ) -> tuple[DriverLedgerEntryRead, bool]:
        """
        ADMIN-only manual positive or negative ledger adjustment.
        Locks `DriverProfile -> DriverBalance` and updates atomically.
        """
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError(
                "Only ADMIN users may adjust driver balances."
            )
        cleaned_key = (idempotency_key or "").strip()
        if not cleaned_key or len(cleaned_key) > 128:
            raise PaymentValidationError(
                "Idempotency-Key header is required and must be 1..128 characters."
            )
        scoped_key = f"admin_adj:{driver_profile_id}:{cleaned_key}"

        async with self._transaction():
            driver_profile = await self.driver_repo.get_by_id_for_update(
                driver_profile_id
            )
            if driver_profile is None:
                raise PaymentNotFoundError(
                    f"DriverProfile '{driver_profile_id}' not found."
                )

            existing = await self.earnings_repo.get_ledger_entry_by_idempotency(
                scoped_key
            )
            if existing is not None:
                return DriverLedgerEntryRead.model_validate(existing), False

            balance_before = await self.earnings_repo.get_or_create_balance_for_update(
                driver_profile.id,
                currency=settings.PAYOUT_CURRENCY,
            )
            before_state = {
                "available_balance_paise": balance_before.available_balance_paise,
                "lifetime_earned_paise": balance_before.lifetime_earned_paise,
                "currency": balance_before.currency,
            }

            entry = DriverLedgerEntry(
                driver_profile_id=driver_profile.id,
                entry_type=LedgerEntryType.ADMIN_ADJUSTMENT,
                amount_paise=payload.amount_paise,
                currency=settings.PAYOUT_CURRENCY,
                idempotency_key=scoped_key,
                created_by_user_id=current_user.id,
                description=payload.reason,
                calculation_snapshot={
                    "admin_user_id": str(current_user.id),
                    "reason": payload.reason,
                    "amount_paise": payload.amount_paise,
                },
            )
            created, persisted = await self._append_entry_and_update_balance(
                driver_profile_id=driver_profile.id,
                entry=entry,
                is_earning_entry=True,
            )
            if created:
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=current_user.id,
                    action="admin_adjust_balance",
                    entity_type="driver_balance",
                    entity_id=driver_profile.id,
                    idempotency_key=scoped_key,
                    reason=payload.reason,
                    before_state=before_state,
                    after_state={
                        "ledger_entry_id": str(persisted.id),
                        "amount_paise": payload.amount_paise,
                        "available_balance_paise": balance_before.available_balance_paise,
                        "lifetime_earned_paise": balance_before.lifetime_earned_paise,
                    },
                )
            return DriverLedgerEntryRead.model_validate(persisted), created

    async def _build_summary_for_driver_profile(
        self, driver_profile_id: uuid.UUID
    ) -> DriverEarningsSummaryRead:
        bal = await self.earnings_repo.get_balance(driver_profile_id)
        if bal is None:
            return DriverEarningsSummaryRead(
                driver_profile_id=driver_profile_id,
                currency=settings.PAYOUT_CURRENCY,
                lifetime_earned_paise=0,
                pending_earnings_paise=0,
                available_balance_paise=0,
                reserved_payout_paise=0,
                settled_payout_paise=0,
                deficit_paise=0,
            )
        return DriverEarningsSummaryRead(
            driver_profile_id=driver_profile_id,
            currency=bal.currency,
            lifetime_earned_paise=bal.lifetime_earned_paise,
            pending_earnings_paise=bal.pending_earnings_paise,
            available_balance_paise=bal.available_balance_paise,
            reserved_payout_paise=bal.reserved_payout_paise,
            settled_payout_paise=bal.settled_payout_paise,
            deficit_paise=max(0, -bal.available_balance_paise),
        )

    async def get_driver_summary(
        self, *, current_user: User
    ) -> DriverEarningsSummaryRead:
        """Return safe earnings and balance summary for the authenticated driver."""
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError(
                "Driver role required to access driver earnings."
            )
        driver_profile = await self.driver_repo.get_by_user_id(current_user.id)
        if driver_profile is None:
            raise PaymentNotFoundError("Driver profile not found.")
        return await self._build_summary_for_driver_profile(driver_profile.id)

    async def admin_get_driver_summary(
        self, *, current_user: User, driver_profile_id: uuid.UUID
    ) -> DriverEarningsSummaryRead:
        """Admin-only read of a driver's earnings and balance summary (`API-012`)."""
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        driver_profile = await self.driver_repo.get_by_id(driver_profile_id)
        if driver_profile is None:
            raise PaymentNotFoundError(
                f"Driver profile '{driver_profile_id}' not found."
            )
        return await self._build_summary_for_driver_profile(driver_profile.id)

    async def admin_list_driver_ledger(
        self,
        *,
        current_user: User,
        driver_profile_id: uuid.UUID,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[DriverLedgerEntryRead]:
        """Admin-only paginated read of a driver's immutable ledger (`API-012`)."""
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        driver_profile = await self.driver_repo.get_by_id(driver_profile_id)
        if driver_profile is None:
            raise PaymentNotFoundError(
                f"Driver profile '{driver_profile_id}' not found."
            )
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.earnings_repo.list_ledger_entries_paginated(
            driver_profile.id, limit=bounded_limit, offset=bounded_offset
        )
        return PaginatedResponse[DriverLedgerEntryRead](
            items=[DriverLedgerEntryRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def list_driver_ledger(
        self,
        *,
        current_user: User,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[DriverLedgerEntryRead]:
        """Return paginated immutable ledger entries for the authenticated driver."""
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError(
                "Driver role required to access driver ledger."
            )
        driver_profile = await self.driver_repo.get_by_user_id(current_user.id)
        if driver_profile is None:
            raise PaymentNotFoundError("Driver profile not found.")

        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.earnings_repo.list_ledger_entries_paginated(
            driver_profile.id, limit=bounded_limit, offset=bounded_offset
        )
        return PaginatedResponse[DriverLedgerEntryRead](
            items=[DriverLedgerEntryRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def reconcile_driver_balance(
        self, *, driver_profile_id: uuid.UUID
    ) -> BalanceReconciliationResult:
        """
        Compare materialized `DriverBalance` columns against the immutable
        `DriverLedgerEntry` and `DriverPayout` history without mutating either.
        """
        bal = await self.earnings_repo.get_balance(driver_profile_id)
        entries = await self.earnings_repo.list_all_ledger_entries_for_driver(
            driver_profile_id
        )
        payouts = await self.earnings_repo.list_payouts_for_driver(driver_profile_id)

        pending = bal.pending_earnings_paise if bal is not None else 0
        computed = compute_driver_balance_snapshot(
            entries, payouts, pending_earnings_paise=pending
        )
        materialized = DriverBalanceSnapshot(
            lifetime_earned_paise=bal.lifetime_earned_paise if bal is not None else 0,
            pending_earnings_paise=pending,
            available_balance_paise=bal.available_balance_paise if bal is not None else 0,
            reserved_payout_paise=bal.reserved_payout_paise if bal is not None else 0,
            settled_payout_paise=bal.settled_payout_paise if bal is not None else 0,
            deficit_paise=max(0, -(bal.available_balance_paise if bal is not None else 0)),
        )
        diffs: dict[str, tuple[int, int]] = {}
        for field_name in (
            "lifetime_earned_paise",
            "pending_earnings_paise",
            "available_balance_paise",
            "reserved_payout_paise",
            "settled_payout_paise",
            "deficit_paise",
        ):
            m_val = getattr(materialized, field_name)
            c_val = getattr(computed, field_name)
            if m_val != c_val:
                diffs[field_name] = (m_val, c_val)

        return BalanceReconciliationResult(
            driver_profile_id=driver_profile_id,
            is_consistent=(len(diffs) == 0),
            materialized=materialized,
            computed=computed,
            diffs=diffs,
        )

    async def list_driver_ride_earnings(
        self,
        *,
        current_user: User,
        date_from: date | None = None,
        date_to: date | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> PaginatedResponse[DriverRideEarningRead]:
        """
        Return paginated read-only ride-wise driver earnings derived from
        authoritative `TripFare`, `Payment`, and `DriverLedgerEntry` records.
        """
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError(
                "Driver role required to access ride-wise earnings."
            )
        driver_profile = await self.driver_repo.get_by_user_id(current_user.id)
        if driver_profile is None:
            raise PaymentNotFoundError("Driver profile not found.")

        if date_from is not None and date_to is not None and date_from > date_to:
            raise PaymentValidationError("date_from must be <= date_to.")

        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)

        filters = [
            Trip.driver_profile_id == driver_profile.id,
            Trip.status == TripStatus.COMPLETED,
            Trip.completed_at.isnot(None),
        ]
        if date_from is not None:
            start_utc, _ = ist_day_window_utc(date_from, date_from)
            filters.append(Trip.completed_at >= start_utc)
        if date_to is not None:
            _, end_utc = ist_day_window_utc(date_to, date_to)
            filters.append(Trip.completed_at < end_utc)

        total = int(
            (
                await self.session.execute(
                    select(func.count(Trip.id)).where(*filters)
                )
            ).scalar_one()
        )
        trips = list(
            (
                await self.session.execute(
                    select(Trip)
                    .where(*filters)
                    .order_by(Trip.completed_at.desc(), Trip.id.desc())
                    .limit(bounded_limit)
                    .offset(bounded_offset)
                )
            )
            .scalars()
            .all()
        )
        if not trips:
            return PaginatedResponse[DriverRideEarningRead](
                items=[],
                total=total,
                limit=bounded_limit,
                offset=bounded_offset,
            )

        trip_ids = [t.id for t in trips]
        fares = {
            f.trip_id: f
            for f in (
                await self.session.execute(
                    select(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
            )
            .scalars()
            .all()
        }
        _PAYMENT_STATUS_PRIORITY = {
            PaymentStatus.CAPTURED: 5,
            PaymentStatus.PARTIALLY_REFUNDED: 4,
            PaymentStatus.REFUNDED: 3,
            PaymentStatus.AUTHORIZED: 2,
            PaymentStatus.PENDING: 1,
            PaymentStatus.FAILED: 0,
            PaymentStatus.CANCELLED: 0,
        }
        payment_rows = list(
            (
                await self.session.execute(
                    select(Payment)
                    .where(Payment.trip_id.in_(trip_ids))
                    .order_by(Payment.created_at.desc(), Payment.id.desc())
                )
            )
            .scalars()
            .all()
        )
        payments: dict[uuid.UUID, Payment] = {}
        for pay_row in payment_rows:
            existing_pay = payments.get(pay_row.trip_id)
            if existing_pay is None:
                payments[pay_row.trip_id] = pay_row
                continue
            cur_rank = (
                _PAYMENT_STATUS_PRIORITY.get(pay_row.status, 0),
                pay_row.created_at,
                str(pay_row.id),
            )
            prev_rank = (
                _PAYMENT_STATUS_PRIORITY.get(existing_pay.status, 0),
                existing_pay.created_at,
                str(existing_pay.id),
            )
            if cur_rank > prev_rank:
                payments[pay_row.trip_id] = pay_row
        ledger_rows = list(
            (
                await self.session.execute(
                    select(DriverLedgerEntry)
                    .where(
                        DriverLedgerEntry.driver_profile_id == driver_profile.id,
                        DriverLedgerEntry.trip_id.in_(trip_ids),
                    )
                    .order_by(DriverLedgerEntry.created_at.asc())
                )
            )
            .scalars()
            .all()
        )

        entries_by_trip: dict[uuid.UUID, list[DriverLedgerEntry]] = {}
        for entry in ledger_rows:
            if entry.trip_id is not None:
                entries_by_trip.setdefault(entry.trip_id, []).append(entry)

        _ORIGINAL_TYPES = frozenset(
            {LedgerEntryType.TRIP_EARNING_CREDIT, LedgerEntryType.CASH_COMMISSION_DEBIT}
        )
        _ADJUSTMENT_TYPES = frozenset(
            {
                LedgerEntryType.REFUND_REVERSAL_DEBIT,
                LedgerEntryType.CASH_REFUND_CREDIT,
                LedgerEntryType.CANCELLATION_SHARE_CREDIT,
                LedgerEntryType.ADMIN_ADJUSTMENT,
            }
        )

        items: list[DriverRideEarningRead] = []
        for trip in trips:
            fare = fares.get(trip.id)
            payment = payments.get(trip.id)
            trip_entries = entries_by_trip.get(trip.id, [])

            orig_entry = next(
                (e for e in trip_entries if e.entry_type in _ORIGINAL_TYPES),
                None,
            )
            adj_entries = [
                e for e in trip_entries if e.entry_type in _ADJUSTMENT_TYPES
            ]

            snapshot = (
                orig_entry.calculation_snapshot
                if orig_entry and isinstance(orig_entry.calculation_snapshot, dict)
                else {}
            )

            gross_fare = (
                fare.total_amount_paise
                if fare is not None
                else int(snapshot.get("gross_fare_paise", 0))
            )
            platform_fee = (
                fare.platform_fee_paise
                if fare is not None
                else int(snapshot.get("platform_fee_paise", 0))
            )
            commission_bps = (
                int(snapshot["commission_bps"])
                if "commission_bps" in snapshot
                else None
            )
            commission_paise = (
                int(snapshot["commission_paise"])
                if "commission_paise" in snapshot
                else None
            )
            original_net = orig_entry.amount_paise if orig_entry is not None else 0
            adjustments = sum(e.amount_paise for e in adj_entries)
            currency = (
                fare.currency
                if fare is not None
                else (orig_entry.currency if orig_entry is not None else settings.PAYOUT_CURRENCY)
            )

            assert trip.completed_at is not None
            items.append(
                DriverRideEarningRead(
                    trip_id=trip.id,
                    completed_at=trip.completed_at,
                    currency=currency,
                    gross_fare_paise=gross_fare,
                    platform_fee_paise=platform_fee,
                    commission_bps=commission_bps,
                    commission_paise=commission_paise,
                    original_net_earning_paise=original_net,
                    adjustments_paise=adjustments,
                    net_driver_earning_paise=original_net + adjustments,
                    payment_method=payment.method if payment is not None else None,
                    payment_status=payment.status if payment is not None else None,
                    has_adjustments=len(adj_entries) > 0,
                )
            )

        return PaginatedResponse[DriverRideEarningRead](
            items=items,
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )
