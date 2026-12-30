"""
RideFlow — Driver Availability Session Tracking & IST Online-Hours Analytics
(Milestone 18B.4 / API-013 Part A)

Approved Business Rules (`D-M18B-4`):
- Both `ONLINE` and `ON_TRIP` count toward driver online hours.
- Reporting timezone is `Asia/Kolkata` (IST).
- At most ONE open session (`ended_at IS NULL`) per driver.
"""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.drivers.models import (
    DriverAvailabilitySession,
    DriverAvailabilityStatus,
    DriverProfile,
)
from app.modules.drivers.repository import DriverRepository
from app.modules.drivers.schemas import (
    DriverDailyOnlineHoursItem,
    DriverOnlineHoursRead,
)
from app.modules.users.models import User, UserRole

try:
    IST_ZONE = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:  # pragma: no cover - Windows without tzdata
    IST_ZONE = timezone(timedelta(hours=5, minutes=30), name="Asia/Kolkata")
IST_TIMEZONE_NAME = "Asia/Kolkata"
MAX_ANALYTICS_RANGE_DAYS = 366

_ACTIVE_AVAILABILITY_STATUSES = frozenset(
    {DriverAvailabilityStatus.ONLINE, DriverAvailabilityStatus.ON_TRIP}
)


async def sync_availability_session_in_tx(
    session: AsyncSession,
    *,
    driver_profile: DriverProfile,
    previous_status: DriverAvailabilityStatus,
    new_status: DriverAvailabilityStatus,
    at: datetime,
    end_reason: str | None = None,
) -> None:
    """
    Synchronize `driver_availability_sessions` with a `DriverProfile.availability_status`
    transition inside the caller's locked transaction (`DriverProfile FOR UPDATE` held).

    - `OFFLINE -> ONLINE|ON_TRIP`: opens a new session (if none open).
    - `ONLINE <-> ON_TRIP` / `ONLINE -> ONLINE`: retains the same open session.
    - `ONLINE|ON_TRIP -> OFFLINE`: closes the open session with `end_reason`.
    """
    was_active = previous_status in _ACTIVE_AVAILABILITY_STATUSES
    is_active = new_status in _ACTIVE_AVAILABILITY_STATUSES

    open_stmt = (
        select(DriverAvailabilitySession)
        .where(
            DriverAvailabilitySession.driver_profile_id == driver_profile.id,
            DriverAvailabilitySession.ended_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    open_session = (await session.execute(open_stmt)).scalar_one_or_none()

    if is_active:
        if open_session is None:
            session.add(
                DriverAvailabilitySession(
                    driver_profile_id=driver_profile.id,
                    started_at=at,
                    start_status=new_status,
                )
            )
            await session.flush()
        return

    # Transitioning to (or remaining) OFFLINE: close any open session cleanly
    if open_session is not None and (was_active or new_status == DriverAvailabilityStatus.OFFLINE):
        close_at = at if at >= open_session.started_at else open_session.started_at
        open_session.ended_at = close_at
        open_session.end_status = DriverAvailabilityStatus.OFFLINE
        open_session.end_reason = end_reason or "driver_offline"
        await session.flush()


def ist_day_window_utc(date_from_ist: date, date_to_ist: date) -> tuple[datetime, datetime]:
    """
    Convert inclusive IST calendar date range `[date_from_ist, date_to_ist]`
    into half-open UTC bounds `[start_utc, end_utc)`.
    """
    start_ist = datetime.combine(date_from_ist, time.min, tzinfo=IST_ZONE)
    end_ist_exclusive = datetime.combine(
        date_to_ist + timedelta(days=1), time.min, tzinfo=IST_ZONE
    )
    return start_ist.astimezone(timezone.utc), end_ist_exclusive.astimezone(timezone.utc)


def compute_online_hours_from_sessions(
    sessions: list[DriverAvailabilitySession],
    *,
    date_from_ist: date,
    date_to_ist: date,
    now_utc: datetime,
) -> tuple[int, list[DriverDailyOnlineHoursItem], datetime | None]:
    """
    Clip sessions to `[date_from_ist, date_to_ist]` in `Asia/Kolkata`, splitting
    cross-midnight / cross-month sessions cleanly without double counting.

    Returns `(total_seconds, daily_items, active_session_started_at)`.
    """
    window_start_utc, window_end_utc = ist_day_window_utc(date_from_ist, date_to_ist)
    daily_seconds: dict[date, int] = defaultdict(int)
    active_started_at: datetime | None = None

    for sess in sessions:
        if sess.ended_at is None:
            if active_started_at is None or sess.started_at > active_started_at:
                active_started_at = sess.started_at

        raw_end = sess.ended_at if sess.ended_at is not None else now_utc
        eff_start = max(sess.started_at, window_start_utc)
        eff_end = min(raw_end, window_end_utc)
        if eff_end <= eff_start:
            continue

        # Walk IST calendar days from eff_start to eff_end without mutating records
        cur_utc = eff_start
        while cur_utc < eff_end:
            cur_ist_date = cur_utc.astimezone(IST_ZONE).date()
            next_ist_midnight_utc = datetime.combine(
                cur_ist_date + timedelta(days=1), time.min, tzinfo=IST_ZONE
            ).astimezone(timezone.utc)
            slice_end = min(eff_end, next_ist_midnight_utc)
            secs = max(0, int((slice_end - cur_utc).total_seconds()))
            if secs > 0:
                daily_seconds[cur_ist_date] += secs
            cur_utc = slice_end

    daily_items: list[DriverDailyOnlineHoursItem] = []
    cur_date = date_from_ist
    total_seconds = 0
    while cur_date <= date_to_ist:
        secs = daily_seconds.get(cur_date, 0)
        total_seconds += secs
        daily_items.append(
            DriverDailyOnlineHoursItem(
                date=cur_date,
                online_seconds=secs,
                online_hours=round(secs / 3600.0, 2),
            )
        )
        cur_date += timedelta(days=1)

    return total_seconds, daily_items, active_started_at


class DriverAvailabilitySessionRepository:
    """Read-only repository queries for driver availability sessions."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_overlapping_window(
        self,
        *,
        driver_profile_id: uuid.UUID,
        window_start_utc: datetime,
        window_end_utc: datetime,
    ) -> list[DriverAvailabilitySession]:
        stmt = (
            select(DriverAvailabilitySession)
            .where(
                DriverAvailabilitySession.driver_profile_id == driver_profile_id,
                DriverAvailabilitySession.started_at < window_end_utc,
                or_(
                    DriverAvailabilitySession.ended_at.is_(None),
                    DriverAvailabilitySession.ended_at > window_start_utc,
                ),
            )
            .order_by(DriverAvailabilitySession.started_at.asc())
        )
        return list((await self.session.execute(stmt)).scalars().all())


class DriverOnlineHoursService:
    """Authenticated driver online-hours analytics service (`Asia/Kolkata`)."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.driver_repo = DriverRepository(session)
        self.session_repo = DriverAvailabilitySessionRepository(session)

    async def get_driver_online_hours(
        self,
        *,
        current_user: User,
        date_from: date | None = None,
        date_to: date | None = None,
        now_utc: datetime | None = None,
    ) -> DriverOnlineHoursRead:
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
        resolved_from = date_from or (resolved_to - timedelta(days=6))

        if resolved_from > resolved_to:
            raise ValueError("date_from must be less than or equal to date_to.")
        if (resolved_to - resolved_from).days + 1 > MAX_ANALYTICS_RANGE_DAYS:
            raise ValueError(
                f"Date range cannot exceed {MAX_ANALYTICS_RANGE_DAYS} days."
            )

        window_start_utc, window_end_utc = ist_day_window_utc(
            resolved_from, resolved_to
        )
        sessions = await self.session_repo.list_overlapping_window(
            driver_profile_id=profile.id,
            window_start_utc=window_start_utc,
            window_end_utc=window_end_utc,
        )
        total_seconds, daily_items, active_started_at = (
            compute_online_hours_from_sessions(
                sessions,
                date_from_ist=resolved_from,
                date_to_ist=resolved_to,
                now_utc=effective_now,
            )
        )

        return DriverOnlineHoursRead(
            timezone=IST_TIMEZONE_NAME,
            date_from=resolved_from,
            date_to=resolved_to,
            total_online_seconds=total_seconds,
            total_online_hours=round(total_seconds / 3600.0, 2),
            currently_online=profile.availability_status in _ACTIVE_AVAILABILITY_STATUSES,
            active_session_started_at=active_started_at,
            sessions_count=len(sessions),
            daily_breakdown=daily_items,
        )
