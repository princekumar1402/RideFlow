"""
RideFlow — Milestone 18B.5 Tests: Driver Earnings Period Breakdown Analytics
(API-013 Part B)

Covers:
1. Daily, weekly (Mon–Sun IST), and monthly (IST calendar month) earnings breakdowns.
2. Multiple ledger entry types: `trip_earning_credit` (+), `cash_commission_debit` (-),
   `refund_reversal_debit` (-), `cash_refund_credit` (+), `cancellation_share_credit` (+),
   `admin_adjustment` (+/-).
3. Payout entries (`payout_reserve_debit`, `payout_release_credit`) excluded from
   period earnings.
4. Completed trip counts (`TripStatus.COMPLETED` by IST `completed_at`), excluding
   cancelled/in-progress trips, with no join-induced duplicate counting.
5. Zero online hours (`earnings_per_online_hour_paise is None`, no ZeroDivisionError)
   and positive online hours (`earnings_per_online_hour_paise` computed from exact seconds).
6. IST day and month boundaries, cross-period sessions, open sessions clipped live
   without DB mutation, and empty reporting periods.
7. Driver RBAC (401/403/404), 422 validation, and cross-driver data isolation.
"""

from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, text

from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilitySession,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.sessions import IST_ZONE
from app.modules.payments.analytics import compute_earnings_per_online_hour_paise
from app.modules.payments.models import (
    DriverBalance,
    DriverLedgerEntry,
    LedgerEntryType,
)
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+91{num}"


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role.value,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


async def _cleanup(
    emails: list[str],
    driver_ids: list[uuid.UUID] | None = None,
    ride_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if driver_ids:
                await session.execute(
                    text(
                        "ALTER TABLE driver_ledger_entries DISABLE TRIGGER trg_driver_ledger_entries_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(DriverLedgerEntry).where(
                            DriverLedgerEntry.driver_profile_id.in_(driver_ids)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE driver_ledger_entries ENABLE TRIGGER trg_driver_ledger_entries_immutable"
                        )
                    )
                await session.execute(
                    delete(DriverBalance).where(
                        DriverBalance.driver_profile_id.in_(driver_ids)
                    )
                )
            if ride_ids:
                await session.execute(
                    delete(Trip).where(Trip.ride_request_id.in_(ride_ids))
                )
                await session.execute(
                    delete(RideDispatch).where(RideDispatch.ride_request_id.in_(ride_ids))
                )
                await session.execute(
                    delete(RideRequest).where(RideRequest.id.in_(ride_ids))
                )
            if emails:
                normalized = [e.strip().lower() for e in emails]
                await session.execute(delete(User).where(User.email.in_(normalized)))


async def _create_driver_and_passenger(
    *,
    driver_email: str,
    passenger_email: str,
    availability_status: DriverAvailabilityStatus = DriverAvailabilityStatus.OFFLINE,
) -> tuple[User, DriverProfile, User]:
    async with async_session_factory() as session:
        async with session.begin():
            driver_user = User(
                email=driver_email,
                hashed_password=hash_password("DriverPass123!"),
                role=UserRole.DRIVER,
                is_active=True,
            )
            passenger_user = User(
                email=passenger_email,
                hashed_password=hash_password("PassPass123!"),
                role=UserRole.PASSENGER,
                is_active=True,
            )
            session.add_all([driver_user, passenger_user])
            await session.flush()

            profile = DriverProfile(
                user_id=driver_user.id,
                full_name="Analytics Driver",
                phone_number=_phone(),
                license_number=f"KA05{uuid.uuid4().hex[:8].upper()}",
                license_country="IN",
                license_expiry_date=date.today() + timedelta(days=365),
                city="Bengaluru",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=availability_status,
            )
            session.add(profile)
            await session.flush()
            session.add(
                DriverBalance(
                    driver_profile_id=profile.id,
                    currency="INR",
                    pending_earnings_paise=0,
                )
            )
            await session.flush()
            return driver_user, profile, passenger_user


async def _create_trip(
    session,
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    status: TripStatus,
    completed_at: datetime | None,
    ride_ids: list[uuid.UUID],
) -> Trip:
    ride = RideRequest(
        passenger_id=passenger_id,
        pickup_address="MG Road, Bengaluru",
        pickup_latitude=12.9716,
        pickup_longitude=77.5946,
        pickup_location=make_wgs84_point(12.9716, 77.5946),
        dropoff_address="Koramangala, Bengaluru",
        dropoff_latitude=12.9352,
        dropoff_longitude=77.6245,
        dropoff_location=make_wgs84_point(12.9352, 77.6245),
        ride_type=RideType.STANDARD,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
        status=(
            RideRequestStatus.COMPLETED
            if status == TripStatus.COMPLETED
            else RideRequestStatus.CANCELLED
        ),
        cancelled_at=(
            datetime.now(timezone.utc) if status == TripStatus.CANCELLED else None
        ),
    )
    session.add(ride)
    await session.flush()
    ride_ids.append(ride.id)

    dispatch = RideDispatch(
        ride_request_id=ride.id,
        driver_profile_id=driver_profile_id,
        status=(
            DispatchStatus.COMPLETED
            if status == TripStatus.COMPLETED
            else DispatchStatus.CANCELLED
        ),
    )
    session.add(dispatch)
    await session.flush()

    trip = Trip(
        ride_request_id=ride.id,
        dispatch_id=dispatch.id,
        passenger_id=passenger_id,
        driver_profile_id=driver_profile_id,
        status=status,
        accepted_at=(completed_at - timedelta(minutes=20)) if completed_at else None,
        started_at=(completed_at - timedelta(minutes=15)) if completed_at else None,
        completed_at=completed_at,
        cancelled_at=(
            datetime.now(timezone.utc) if status == TripStatus.CANCELLED else None
        ),
    )
    session.add(trip)
    await session.flush()
    return trip


def test_earnings_per_online_hour_zero_safety() -> None:
    assert compute_earnings_per_online_hour_paise(50000, 0) is None
    assert compute_earnings_per_online_hour_paise(50000, -10) is None
    # 50,000 paise over 1800 seconds (0.5h) = 100,000 paise/hour
    assert compute_earnings_per_online_hour_paise(50000, 1800) == 100000


@pytest.mark.asyncio
async def test_daily_weekly_monthly_earnings_ist_boundaries_and_ledger_semantics() -> None:
    driver_email = _email("m18b5_drv")
    other_driver_email = _email("m18b5_other")
    passenger_email = _email("m18b5_pax")
    driver_ids: list[uuid.UUID] = []
    ride_ids: list[uuid.UUID] = []

    try:
        driver_user, profile, passenger = await _create_driver_and_passenger(
            driver_email=driver_email,
            passenger_email=passenger_email,
        )
        other_user, other_profile, _ = await _create_driver_and_passenger(
            driver_email=other_driver_email,
            passenger_email=_email("m18b5_pax2"),
        )
        driver_ids.extend([profile.id, other_profile.id])

        # IST boundary timestamps:
        # Day 1: 2026-03-30 (Mon) 23:30 IST = 2026-03-30 18:00 UTC
        # Day 2: 2026-03-31 (Tue) 23:30 IST = 2026-03-31 18:00 UTC (month boundary!)
        # Day 3: 2026-04-01 (Wed) 10:00 IST = 2026-04-01 04:30 UTC
        d1_utc = datetime(2026, 3, 30, 23, 30, tzinfo=IST_ZONE).astimezone(timezone.utc)
        d2_utc = datetime(2026, 3, 31, 23, 30, tzinfo=IST_ZONE).astimezone(timezone.utc)
        d3_utc = datetime(2026, 4, 1, 10, 0, tzinfo=IST_ZONE).astimezone(timezone.utc)

        async with async_session_factory() as session:
            async with session.begin():
                # 2 completed trips on 2026-03-30, 1 completed on 2026-04-01, 1 cancelled (excluded)
                t1 = await _create_trip(
                    session,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=d1_utc,
                    ride_ids=ride_ids,
                )
                t2 = await _create_trip(
                    session,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=d1_utc + timedelta(minutes=10),
                    ride_ids=ride_ids,
                )
                t3 = await _create_trip(
                    session,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=d3_utc,
                    ride_ids=ride_ids,
                )
                await _create_trip(
                    session,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.CANCELLED,
                    completed_at=None,
                    ride_ids=ride_ids,
                )
                # Other driver trip (must be isolated)
                await _create_trip(
                    session,
                    passenger_id=passenger.id,
                    driver_profile_id=other_profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=d1_utc,
                    ride_ids=ride_ids,
                )

                # Ledger entries on Day 1 (2026-03-30 IST):
                # +40000 trip_earning_credit, -5000 cash_commission_debit, -100000 payout_reserve_debit (excluded)
                # Ledger entries on Day 2 (2026-03-31 IST):
                # +15000 cash_refund_credit, -5000 refund_reversal_debit (with 0 online hours on Day 2? Wait: session crosses Day 2->Day 3)
                # Ledger entries on Day 3 (2026-04-01 IST):
                # +60000 trip_earning_credit, +5000 cancellation_share_credit, -2000 admin_adjustment
                entries = [
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                        amount_paise=40000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        trip_id=t1.id,
                        description="Online trip 1",
                        created_at=d1_utc,
                    ),
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.CASH_COMMISSION_DEBIT,
                        amount_paise=-5000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        trip_id=t2.id,
                        description="Cash commission 2",
                        created_at=d1_utc + timedelta(minutes=10),
                    ),
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.PAYOUT_RESERVE_DEBIT,
                        amount_paise=-100000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        description="Payout reserve (excluded)",
                        created_at=d1_utc + timedelta(minutes=15),
                    ),
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.CASH_REFUND_CREDIT,
                        amount_paise=15000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        description="Cash refund credit",
                        created_at=d2_utc,
                    ),
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.REFUND_REVERSAL_DEBIT,
                        amount_paise=-5000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        description="Refund reversal",
                        created_at=d2_utc + timedelta(minutes=5),
                    ),
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                        amount_paise=60000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        trip_id=t3.id,
                        description="Online trip 3",
                        created_at=d3_utc,
                    ),
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.CANCELLATION_SHARE_CREDIT,
                        amount_paise=5000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        description="Cancellation share",
                        created_at=d3_utc + timedelta(minutes=5),
                    ),
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.ADMIN_ADJUSTMENT,
                        amount_paise=-2000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        description="Admin penalty adjustment",
                        created_at=d3_utc + timedelta(minutes=10),
                    ),
                    # Other driver earning (must be isolated)
                    DriverLedgerEntry(
                        driver_profile_id=other_profile.id,
                        entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                        amount_paise=99900,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        description="Other driver earning",
                        created_at=d1_utc,
                    ),
                ]
                session.add_all(entries)

                # Availability sessions:
                # 1) Cross-midnight & cross-month: 2026-03-31 23:00 IST -> 2026-04-01 01:00 IST
                #    => 1h (3600s) on 2026-03-31, 1h (3600s) on 2026-04-01.
                #    2026-03-30 has 0 online hours (tests zero-hour safety with positive earnings!).
                s_cross = DriverAvailabilitySession(
                    driver_profile_id=profile.id,
                    started_at=datetime(2026, 3, 31, 23, 0, tzinfo=IST_ZONE).astimezone(
                        timezone.utc
                    ),
                    ended_at=datetime(2026, 4, 1, 1, 0, tzinfo=IST_ZONE).astimezone(
                        timezone.utc
                    ),
                    start_status=DriverAvailabilityStatus.ONLINE,
                    end_status=DriverAvailabilityStatus.OFFLINE,
                    end_reason="driver_offline",
                )
                session.add(s_cross)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            headers = _auth_headers(driver_user)

            # 1) DAILY breakdown (2026-03-30 .. 2026-04-02, includes empty day 2026-04-02)
            r_daily = await client.get(
                "/api/v1/drivers/me/analytics/earnings"
                "?granularity=daily&date_from=2026-03-30&date_to=2026-04-02",
                headers=headers,
            )
            assert r_daily.status_code == 200, r_daily.text
            daily = r_daily.json()
            assert daily["timezone"] == "Asia/Kolkata"
            assert daily["currency"] == "INR"
            assert daily["granularity"] == "daily"
            assert daily["total_earnings_paise"] == 108000  # 35000 + 10000 + 63000
            assert daily["gross_credits_paise"] == 120000   # 40000 + 15000 + 65000
            assert daily["deductions_and_reversals_paise"] == -12000  # -5000 -5000 -2000
            assert daily["total_completed_trips"] == 3
            assert daily["total_online_seconds"] == 7200
            assert daily["total_online_hours"] == 2.0
            assert daily["earnings_per_online_hour_paise"] == 54000

            p0, p1, p2, p3 = daily["periods"]
            # 2026-03-30: 0 online hours -> earnings_per_online_hour_paise is None
            assert p0["period_start"] == "2026-03-30"
            assert p0["total_earnings_paise"] == 35000
            assert p0["completed_trips"] == 2
            assert p0["online_seconds"] == 0
            assert p0["earnings_per_online_hour_paise"] is None

            # 2026-03-31: 10000 paise / 1h = 10000 paise/h
            assert p1["period_start"] == "2026-03-31"
            assert p1["total_earnings_paise"] == 10000
            assert p1["completed_trips"] == 0
            assert p1["online_seconds"] == 3600
            assert p1["earnings_per_online_hour_paise"] == 10000

            # 2026-04-01: 63000 paise / 1h = 63000 paise/h
            assert p2["period_start"] == "2026-04-01"
            assert p2["total_earnings_paise"] == 63000
            assert p2["completed_trips"] == 1
            assert p2["online_seconds"] == 3600
            assert p2["earnings_per_online_hour_paise"] == 63000

            # 2026-04-02: empty period
            assert p3["period_start"] == "2026-04-02"
            assert p3["total_earnings_paise"] == 0
            assert p3["completed_trips"] == 0
            assert p3["online_seconds"] == 0
            assert p3["earnings_per_online_hour_paise"] is None

            # 2) WEEKLY breakdown (2026-03-30 Mon .. 2026-04-02 Thu = 1 week bucket)
            r_weekly = await client.get(
                "/api/v1/drivers/me/analytics/earnings"
                "?granularity=weekly&date_from=2026-03-30&date_to=2026-04-02",
                headers=headers,
            )
            assert r_weekly.status_code == 200, r_weekly.text
            weekly = r_weekly.json()
            assert len(weekly["periods"]) == 1
            w0 = weekly["periods"][0]
            assert w0["period_start"] == "2026-03-30"
            assert w0["period_end"] == "2026-04-02"
            assert w0["total_earnings_paise"] == 108000
            assert w0["completed_trips"] == 3
            assert w0["online_seconds"] == 7200
            assert w0["earnings_per_online_hour_paise"] == 54000

            # 3) MONTHLY breakdown (March 2026 & April 2026)
            r_monthly = await client.get(
                "/api/v1/drivers/me/analytics/earnings"
                "?granularity=monthly&date_from=2026-03-30&date_to=2026-04-02",
                headers=headers,
            )
            assert r_monthly.status_code == 200, r_monthly.text
            monthly = r_monthly.json()
            assert len(monthly["periods"]) == 2
            mar, apr = monthly["periods"]
            assert (mar["period_start"], mar["period_end"]) == ("2026-03-30", "2026-03-31")
            assert mar["total_earnings_paise"] == 45000
            assert mar["completed_trips"] == 2
            assert mar["online_seconds"] == 3600
            assert mar["earnings_per_online_hour_paise"] == 45000

            assert (apr["period_start"], apr["period_end"]) == ("2026-04-01", "2026-04-02")
            assert apr["total_earnings_paise"] == 63000
            assert apr["completed_trips"] == 1
            assert apr["online_seconds"] == 3600
            assert apr["earnings_per_online_hour_paise"] == 63000

            # 4) Cross-driver isolation check for other_user
            r_other = await client.get(
                "/api/v1/drivers/me/analytics/earnings"
                "?granularity=daily&date_from=2026-03-30&date_to=2026-04-02",
                headers=_auth_headers(other_user),
            )
            assert r_other.status_code == 200
            other_body = r_other.json()
            assert other_body["total_earnings_paise"] == 99900
            assert other_body["total_completed_trips"] == 1
            assert other_body["total_online_seconds"] == 0
    finally:
        await _cleanup(
            [driver_email, other_driver_email, passenger_email],
            driver_ids=driver_ids,
            ride_ids=ride_ids,
        )


@pytest.mark.asyncio
async def test_earnings_analytics_open_session_auth_and_validation() -> None:
    driver_email = _email("m18b5_open")
    passenger_email = _email("m18b5_open_pax")
    no_prof_email = _email("m18b5_noprof")
    driver_ids: list[uuid.UUID] = []

    try:
        driver_user, profile, passenger = await _create_driver_and_passenger(
            driver_email=driver_email,
            passenger_email=passenger_email,
            availability_status=DriverAvailabilityStatus.ONLINE,
        )
        driver_ids.append(profile.id)

        async with async_session_factory() as session:
            async with session.begin():
                no_prof = User(
                    email=no_prof_email,
                    hashed_password=hash_password("Pass123!"),
                    role=UserRole.DRIVER,
                    is_active=True,
                )
                session.add(no_prof)
                now_utc = datetime.now(timezone.utc)
                session.add(
                    DriverAvailabilitySession(
                        driver_profile_id=profile.id,
                        started_at=now_utc - timedelta(minutes=30),
                        ended_at=None,
                        start_status=DriverAvailabilityStatus.ONLINE,
                    )
                )
                session.add(
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                        amount_paise=50000,
                        currency="INR",
                        idempotency_key=f"m18b5:{uuid.uuid4()}",
                        description="Live earning",
                        created_at=now_utc - timedelta(minutes=5),
                    )
                )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            assert (
                await client.get("/api/v1/drivers/me/analytics/earnings")
            ).status_code == 401
            assert (
                await client.get(
                    "/api/v1/drivers/me/analytics/earnings",
                    headers=_auth_headers(passenger),
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/drivers/me/analytics/earnings",
                    headers=_auth_headers(no_prof),
                )
            ).status_code == 404
            assert (
                await client.get(
                    "/api/v1/drivers/me/analytics/earnings"
                    "?date_from=2026-04-10&date_to=2026-04-01",
                    headers=_auth_headers(driver_user),
                )
            ).status_code == 422

            r_ok = await client.get(
                "/api/v1/drivers/me/analytics/earnings?granularity=daily",
                headers=_auth_headers(driver_user),
            )
            assert r_ok.status_code == 200, r_ok.text
            body = r_ok.json()
            assert body["currently_online"] is True
            assert body["active_session_started_at"] is not None
            assert body["total_earnings_paise"] == 50000
            assert 1750 <= body["total_online_seconds"] <= 1900
            assert body["earnings_per_online_hour_paise"] is not None
            assert len(body["periods"]) == 7
    finally:
        await _cleanup(
            [driver_email, passenger_email, no_prof_email],
            driver_ids=driver_ids,
        )
