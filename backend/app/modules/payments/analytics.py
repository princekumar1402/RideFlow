"""
RideFlow — Driver Earnings Period Breakdown Analytics Service
(Milestone 18B.5 / API-013 Part B)

Aggregates immutable `DriverLedgerEntry` earnings, completed `Trip` counts,
and M18B.4 `DriverAvailabilitySession` online hours by `Asia/Kolkata` (IST)
daily, weekly, or monthly reporting periods.

Accounting Semantics (preserving existing M10 Phase 5B rules):
- Included in earnings (`_EARNING_ENTRY_TYPES`):
  `trip_earning_credit` (+), `cash_commission_debit` (-),
  `refund_reversal_debit` (-), `cash_refund_credit` (+),
  `cancellation_share_credit` (+), `admin_adjustment` (+/-).
- Excluded from earnings (payout cash-flow movements):
  `payout_reserve_debit`, `payout_release_credit`.
"""

from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import uuid

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.drivers.models import DriverAvailabilityStatus
from app.modules.drivers.repository import DriverRepository
from app.modules.drivers.sessions import (
    IST_TIMEZONE_NAME,
    IST_ZONE,
    MAX_ANALYTICS_RANGE_DAYS,
    DriverAvailabilitySessionRepository,
    compute_online_hours_from_sessions,
    ist_day_window_utc,
)
from app.modules.payments.models import (
    _EARNING_ENTRY_TYPES,
    DriverBalance,
    DriverLedgerEntry,
)
from app.modules.payments.schemas import (
    DriverEarningsAnalyticsRead,
    DriverEarningsPeriodItem,
    EarningsAnalyticsGranularity,
)
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import User, UserRole

_ACTIVE_AVAILABILITY_STATUSES = frozenset(
    {DriverAvailabilityStatus.ONLINE, DriverAvailabilityStatus.ON_TRIP}
)


def compute_earnings_per_online_hour_paise(
    total_earnings_paise: int,
    online_seconds: int,
) -> int | None:
    """
    Return integer paise per online hour using exact `online_seconds` and
    `ROUND_HALF_UP`, or `None` when `online_seconds <= 0` (avoiding division by zero).
    """
    if online_seconds <= 0:
        return None
    return int(
        (
            Decimal(total_earnings_paise) * Decimal(3600) / Decimal(online_seconds)
        ).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )


def _iter_reporting_periods(
    date_from_ist: date,
    date_to_ist: date,
    granularity: EarningsAnalyticsGranularity,
) -> list[tuple[date, date]]:
    """
    Partition `[date_from_ist, date_to_ist]` into contiguous, non-overlapping
    IST `(period_start, period_end)` pairs for `daily`, `weekly` (Mon–Sun),
    or `monthly` (calendar month) granularity.
    """
    periods: list[tuple[date, date]] = []
    cur = date_from_ist

    if granularity == EarningsAnalyticsGranularity.DAILY:
        while cur <= date_to_ist:
            periods.append((cur, cur))
            cur += timedelta(days=1)
        return periods

    if granularity == EarningsAnalyticsGranularity.WEEKLY:
        while cur <= date_to_ist:
            week_sunday = cur + timedelta(days=(6 - cur.weekday()))
            period_end = min(week_sunday, date_to_ist)
            periods.append((cur, period_end))
            cur = period_end + timedelta(days=1)
        return periods

    # MONTHLY
    while cur <= date_to_ist:
        _, last_dom = monthrange(cur.year, cur.month)
        month_end = date(cur.year, cur.month, last_dom)
        period_end = min(month_end, date_to_ist)
        periods.append((cur, period_end))
        cur = period_end + timedelta(days=1)
    return periods


def _default_date_from(
    resolved_to: date,
    granularity: EarningsAnalyticsGranularity,
) -> date:
    if granularity == EarningsAnalyticsGranularity.DAILY:
        return resolved_to - timedelta(days=6)
    if granularity == EarningsAnalyticsGranularity.WEEKLY:
        # Trailing 4 ISO weeks including current week
        current_monday = resolved_to - timedelta(days=resolved_to.weekday())
        return current_monday - timedelta(weeks=3)
    # MONTHLY: trailing 6 IST calendar months including current month
    year = resolved_to.year
    month = resolved_to.month - 5
    while month <= 0:
        month += 12
        year -= 1
    return date(year, month, 1)


class DriverEarningsAnalyticsRepository:
    """Read-only SQL aggregation queries for driver earnings analytics."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_driver_currency(self, driver_profile_id: uuid.UUID) -> str:
        stmt = select(DriverBalance.currency).where(
            DriverBalance.driver_profile_id == driver_profile_id
        )
        currency = (await self.session.execute(stmt)).scalar_one_or_none()
        return currency or "INR"

    async def aggregate_daily_ledger_earnings(
        self,
        *,
        driver_profile_id: uuid.UUID,
        window_start_utc: datetime,
        window_end_utc: datetime,
    ) -> dict[date, tuple[int, int, int]]:
        """
        Aggregate immutable `DriverLedgerEntry` rows grouped by `Asia/Kolkata` date.
        Returns `{ist_date: (net_paise, gross_credits_paise, deductions_paise)}`.
        """
        ist_date_expr = func.date(
            func.timezone(IST_TIMEZONE_NAME, DriverLedgerEntry.created_at)
        ).label("ist_date")
        net_expr = func.coalesce(func.sum(DriverLedgerEntry.amount_paise), 0)
        credits_expr = func.coalesce(
            func.sum(
                case(
                    (DriverLedgerEntry.amount_paise > 0, DriverLedgerEntry.amount_paise),
                    else_=0,
                )
            ),
            0,
        )
        debits_expr = func.coalesce(
            func.sum(
                case(
                    (DriverLedgerEntry.amount_paise < 0, DriverLedgerEntry.amount_paise),
                    else_=0,
                )
            ),
            0,
        )

        stmt = (
            select(ist_date_expr, net_expr, credits_expr, debits_expr)
            .where(
                DriverLedgerEntry.driver_profile_id == driver_profile_id,
                DriverLedgerEntry.entry_type.in_(_EARNING_ENTRY_TYPES),
                DriverLedgerEntry.created_at >= window_start_utc,
                DriverLedgerEntry.created_at < window_end_utc,
            )
            .group_by(ist_date_expr)
        )
        rows = (await self.session.execute(stmt)).all()
        return {
            row[0]: (int(row[1]), int(row[2]), int(row[3]))
            for row in rows
        }

    async def aggregate_daily_completed_trips(
        self,
        *,
        driver_profile_id: uuid.UUID,
        window_start_utc: datetime,
        window_end_utc: datetime,
    ) -> dict[date, int]:
        """
        Count `TripStatus.COMPLETED` trips grouped by `Asia/Kolkata` `completed_at` date.
        """
        ist_date_expr = func.date(
            func.timezone(IST_TIMEZONE_NAME, Trip.completed_at)
        ).label("ist_date")
        stmt = (
            select(ist_date_expr, func.count(Trip.id))
            .where(
                Trip.driver_profile_id == driver_profile_id,
                Trip.status == TripStatus.COMPLETED,
                Trip.completed_at.is_not(None),
                Trip.completed_at >= window_start_utc,
                Trip.completed_at < window_end_utc,
            )
            .group_by(ist_date_expr)
        )
        rows = (await self.session.execute(stmt)).all()
        return {row[0]: int(row[1]) for row in rows}


class DriverEarningsAnalyticsService:
    """Authenticated driver earnings period breakdown service (`Asia/Kolkata`)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.driver_repo = DriverRepository(session)
        self.analytics_repo = DriverEarningsAnalyticsRepository(session)
        self.session_repo = DriverAvailabilitySessionRepository(session)

    async def get_driver_earnings_analytics(
        self,
        *,
        current_user: User,
        granularity: EarningsAnalyticsGranularity = EarningsAnalyticsGranularity.DAILY,
        date_from: date | None = None,
        date_to: date | None = None,
        now_utc: datetime | None = None,
    ) -> DriverEarningsAnalyticsRead:
        from app.modules.drivers.service import (
            DriverProfileNotFoundError,
            UnauthorizedDriverRoleError,
        )

        if not current_user.is_active or current_user.role != UserRole.DRIVER:
            raise UnauthorizedDriverRoleError("Active driver role required.")

        profile = await self.driver_repo.get_by_user_id(current_user.id)
        if profile is None:
            raise DriverProfileNotFoundError("Driver profile not found.")

        effective_now = now_utc or datetime.now(timezone.utc)
        today_ist = effective_now.astimezone(IST_ZONE).date()
        resolved_to = date_to or today_ist
        resolved_from = date_from or _default_date_from(resolved_to, granularity)

        if resolved_from > resolved_to:
            raise ValueError("date_from must be less than or equal to date_to.")
        if (resolved_to - resolved_from).days + 1 > MAX_ANALYTICS_RANGE_DAYS:
            raise ValueError(
                f"Date range cannot exceed {MAX_ANALYTICS_RANGE_DAYS} days."
            )

        window_start_utc, window_end_utc = ist_day_window_utc(
            resolved_from, resolved_to
        )

        currency = await self.analytics_repo.get_driver_currency(profile.id)
        daily_ledger = await self.analytics_repo.aggregate_daily_ledger_earnings(
            driver_profile_id=profile.id,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
        )
        daily_trips = await self.analytics_repo.aggregate_daily_completed_trips(
            driver_profile_id=profile.id,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
        )
        sessions = await self.session_repo.list_overlapping_window(
            driver_profile_id=profile.id,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
        )
        total_online_seconds, daily_online_items, active_started_at = (
            compute_online_hours_from_sessions(
                sessions,
                date_from_ist=resolved_from,
                date_to_ist=resolved_to,
                now_utc=effective_now,
            )
        )
        daily_online_seconds: dict[date, int] = defaultdict(int)
        for item in daily_online_items:
            daily_online_seconds[item.date] = item.online_seconds

        periods: list[DriverEarningsPeriodItem] = []
        total_earnings_paise = 0
        total_gross_credits_paise = 0
        total_deductions_paise = 0
        total_completed_trips = 0

        for period_start, period_end in _iter_reporting_periods(
            resolved_from, resolved_to, granularity
        ):
            p_net = 0
            p_credits = 0
            p_debits = 0
            p_trips = 0
            p_seconds = 0

            cur = period_start
            while cur <= period_end:
                net, credits, debits = daily_ledger.get(cur, (0, 0, 0))
                p_net += net
                p_credits += credits
                p_debits += debits
                p_trips += daily_trips.get(cur, 0)
                p_seconds += daily_online_seconds.get(cur, 0)
                cur += timedelta(days=1)

            total_earnings_paise += p_net
            total_gross_credits_paise += p_credits
            total_deductions_paise += p_debits
            total_completed_trips += p_trips

            periods.append(
                DriverEarningsPeriodItem(
                    period_start=period_start,
                    period_end=period_end,
                    total_earnings_paise=p_net,
                    gross_credits_paise=p_credits,
                    deductions_and_reversals_paise=p_debits,
                    completed_trips=p_trips,
                    online_seconds=p_seconds,
                    online_hours=round(p_seconds / 3600.0, 2),
                    earnings_per_online_hour_paise=compute_earnings_per_online_hour_paise(
                        p_net, p_seconds
                    ),
                )
            )

        return DriverEarningsAnalyticsRead(
            timezone=IST_TIMEZONE_NAME,
            currency=currency,
            granularity=granularity,
            date_from=resolved_from,
            date_to=resolved_to,
            total_earnings_paise=total_earnings_paise,
            gross_credits_paise=total_gross_credits_paise,
            deductions_and_reversals_paise=total_deductions_paise,
            total_completed_trips=total_completed_trips,
            total_online_seconds=total_online_seconds,
            total_online_hours=round(total_online_seconds / 3600.0, 2),
            earnings_per_online_hour_paise=compute_earnings_per_online_hour_paise(
                total_earnings_paise, total_online_seconds
            ),
            currently_online=profile.availability_status in _ACTIVE_AVAILABILITY_STATUSES,
            active_session_started_at=active_started_at,
            periods=periods,
        )
