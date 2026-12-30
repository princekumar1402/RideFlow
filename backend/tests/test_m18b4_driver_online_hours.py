"""
RideFlow — Milestone 18B.4 Tests: Driver Availability Sessions & IST Online-Hours Analytics
(API-013 Part A)

Covers:
1. OFFLINE -> ONLINE opens a single session; repeated ONLINE / OFFLINE is idempotent.
2. ONLINE <-> ON_TRIP retains the exact same open session across trip lifecycle.
3. ONLINE | ON_TRIP -> OFFLINE closes the open session with end_reason.
4. DB-level partial unique index `uq_driver_open_availability_session` prevents
   multiple open sessions per driver.
5. Concurrent availability transitions serialize cleanly without duplicate open sessions.
6. Admin suspend/reject, vehicle deactivation/primary switch, and user account
   deactivation close open availability sessions.
7. Cross-midnight and cross-month Asia/Kolkata (IST) session splitting without
   double-counting, plus live clipping of open sessions without DB mutation.
8. GET /api/v1/drivers/me/analytics/online-hours RBAC (401/403/404) and 422 validation.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.admin.schemas import AdminReasonRequest
from app.modules.admin.service import AdminService
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilitySession,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.router import get_vehicle_eligibility_checker
from app.modules.drivers.sessions import (
    IST_ZONE,
    compute_online_hours_from_sessions,
    sync_availability_session_in_tx,
)
from app.modules.users.models import User, UserRole
from app.modules.users.schemas import AccountDeactivateRequest
from app.modules.users.service import UserService
from app.modules.vehicles.models import Vehicle, VehicleType, VehicleVerificationStatus
from app.modules.vehicles.service import VehicleService


class _EligibleVehicleTestStub:
    async def has_eligible_vehicle(self, driver_id: uuid.UUID) -> bool:
        return True


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+91{num}"


async def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _create_approved_driver(
    *,
    email: str,
    availability_status: DriverAvailabilityStatus = DriverAvailabilityStatus.OFFLINE,
    with_verified_vehicle: bool = False,
) -> tuple[User, DriverProfile, Vehicle | None]:
    async with async_session_factory() as session:
        async with session.begin():
            user = User(
                email=email,
                hashed_password=hash_password("DriverPass123!"),
                role=UserRole.DRIVER,
                is_active=True,
            )
            session.add(user)
            await session.flush()

            profile = DriverProfile(
                user_id=user.id,
                full_name="Test Driver",
                phone_number=_phone(),
                license_number=f"KA01{uuid.uuid4().hex[:8].upper()}",
                license_country="IN",
                license_expiry_date=date.today() + timedelta(days=365),
                city="Bengaluru",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=availability_status,
            )
            session.add(profile)
            await session.flush()

            vehicle = None
            if with_verified_vehicle:
                vehicle = Vehicle(
                    driver_profile_id=profile.id,
                    make="Toyota",
                    model="Etios",
                    year=2022,
                    color="White",
                    vehicle_type=VehicleType.SEDAN,
                    registration_number=f"KA01{uuid.uuid4().hex[:6].upper()}",
                    seating_capacity=4,
                    verification_status=VehicleVerificationStatus.VERIFIED,
                    is_primary=True,
                    is_active=True,
                )
                session.add(vehicle)
                await session.flush()

            if availability_status in (
                DriverAvailabilityStatus.ONLINE,
                DriverAvailabilityStatus.ON_TRIP,
            ):
                session.add(
                    DriverAvailabilitySession(
                        driver_profile_id=profile.id,
                        started_at=datetime.now(timezone.utc) - timedelta(minutes=15),
                        ended_at=None,
                        start_status=availability_status,
                    )
                )
                await session.flush()

            return user, profile, vehicle


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role.value,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_availability_session_lifecycle_and_idempotency() -> None:
    driver_email = _email("m18b4_life")
    try:
        user, profile, _ = await _create_approved_driver(email=driver_email)
        headers = _auth_headers(user)
        app.dependency_overrides[get_vehicle_eligibility_checker] = (
            lambda: _EligibleVehicleTestStub()
        )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # OFFLINE -> ONLINE opens 1 session
            r1 = await client.patch(
                "/api/v1/drivers/me/availability",
                json={"availability_status": "online"},
                headers=headers,
            )
            assert r1.status_code == 200, r1.text
            assert r1.json()["availability_status"] == "online"

            # Repeated ONLINE does not create duplicate open session
            r2 = await client.patch(
                "/api/v1/drivers/me/availability",
                json={"availability_status": "online"},
                headers=headers,
            )
            assert r2.status_code == 200

            async with async_session_factory() as session:
                rows = (
                    await session.execute(
                        select(DriverAvailabilitySession).where(
                            DriverAvailabilitySession.driver_profile_id == profile.id
                        )
                    )
                ).scalars().all()
                assert len(rows) == 1
                assert rows[0].ended_at is None
                open_session_id = rows[0].id

            # ONLINE -> ON_TRIP -> ONLINE retains the same open session
            async with async_session_factory() as session:
                async with session.begin():
                    prof = await session.get(DriverProfile, profile.id)
                    assert prof is not None
                    t1 = datetime.now(timezone.utc)
                    prof.availability_status = DriverAvailabilityStatus.ON_TRIP
                    await sync_availability_session_in_tx(
                        session,
                        driver_profile=prof,
                        previous_status=DriverAvailabilityStatus.ONLINE,
                        new_status=DriverAvailabilityStatus.ON_TRIP,
                        at=t1,
                    )
                    prof.availability_status = DriverAvailabilityStatus.ONLINE
                    await sync_availability_session_in_tx(
                        session,
                        driver_profile=prof,
                        previous_status=DriverAvailabilityStatus.ON_TRIP,
                        new_status=DriverAvailabilityStatus.ONLINE,
                        at=t1 + timedelta(minutes=5),
                    )

            async with async_session_factory() as session:
                rows = (
                    await session.execute(
                        select(DriverAvailabilitySession).where(
                            DriverAvailabilitySession.driver_profile_id == profile.id
                        )
                    )
                ).scalars().all()
                assert len(rows) == 1
                assert rows[0].id == open_session_id
                assert rows[0].ended_at is None

            # ONLINE -> OFFLINE closes the open session
            r3 = await client.patch(
                "/api/v1/drivers/me/availability",
                json={"availability_status": "offline"},
                headers=headers,
            )
            assert r3.status_code == 200
            assert r3.json()["availability_status"] == "offline"

            # Repeated OFFLINE is idempotent
            r4 = await client.patch(
                "/api/v1/drivers/me/availability",
                json={"availability_status": "offline"},
                headers=headers,
            )
            assert r4.status_code == 200

            async with async_session_factory() as session:
                rows = (
                    await session.execute(
                        select(DriverAvailabilitySession).where(
                            DriverAvailabilitySession.driver_profile_id == profile.id
                        )
                    )
                ).scalars().all()
                assert len(rows) == 1
                assert rows[0].ended_at is not None
                assert rows[0].end_reason == "driver_offline"
    finally:
        app.dependency_overrides.clear()
        await _cleanup([driver_email])


@pytest.mark.asyncio
async def test_partial_unique_index_and_concurrent_availability_updates() -> None:
    driver_email = _email("m18b4_conc")
    try:
        user, profile, _ = await _create_approved_driver(email=driver_email)
        headers = _auth_headers(user)
        app.dependency_overrides[get_vehicle_eligibility_checker] = (
            lambda: _EligibleVehicleTestStub()
        )

        # Concurrent ONLINE calls must produce at most one open session
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            responses = await asyncio.gather(
                client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=headers,
                ),
                client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=headers,
                ),
                client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=headers,
                ),
            )
            assert all(r.status_code == 200 for r in responses)

        # DB partial unique index rejects a second open session for the same driver
        with pytest.raises(IntegrityError):
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        DriverAvailabilitySession(
                            driver_profile_id=profile.id,
                            started_at=datetime.now(timezone.utc),
                            ended_at=None,
                            start_status=DriverAvailabilityStatus.ONLINE,
                        )
                    )
    finally:
        app.dependency_overrides.clear()
        await _cleanup([driver_email])


@pytest.mark.asyncio
async def test_admin_vehicle_and_deactivation_close_open_session() -> None:
    admin_email = _email("m18b4_admin")
    d1_email = _email("m18b4_adm_susp")
    d2_email = _email("m18b4_veh_deact")
    d3_email = _email("m18b4_usr_deact")
    try:
        async with async_session_factory() as session:
            async with session.begin():
                admin = User(
                    email=admin_email,
                    hashed_password=hash_password("AdminPass123!"),
                    role=UserRole.ADMIN,
                    is_active=True,
                )
                session.add(admin)

        u1, p1, _ = await _create_approved_driver(
            email=d1_email,
            availability_status=DriverAvailabilityStatus.ONLINE,
        )
        u2, p2, v2 = await _create_approved_driver(
            email=d2_email,
            availability_status=DriverAvailabilityStatus.ONLINE,
            with_verified_vehicle=True,
        )
        u3, p3, _ = await _create_approved_driver(
            email=d3_email,
            availability_status=DriverAvailabilityStatus.ONLINE,
        )

        async with async_session_factory() as session:
            await AdminService(session).suspend_driver(
                admin_user=admin,
                driver_id=p1.id,
                payload=AdminReasonRequest(reason="Compliance review hold"),
            )

        assert v2 is not None
        async with async_session_factory() as session:
            await VehicleService(session).deactivate_vehicle(u2, v2.id)

        async with async_session_factory() as session:
            await UserService(session).deactivate_account(
                u3,
                AccountDeactivateRequest(confirm=True),
            )

        async with async_session_factory() as session:
            s1 = (
                await session.execute(
                    select(DriverAvailabilitySession).where(
                        DriverAvailabilitySession.driver_profile_id == p1.id
                    )
                )
            ).scalar_one()
            s2 = (
                await session.execute(
                    select(DriverAvailabilitySession).where(
                        DriverAvailabilitySession.driver_profile_id == p2.id
                    )
                )
            ).scalar_one()
            s3 = (
                await session.execute(
                    select(DriverAvailabilitySession).where(
                        DriverAvailabilitySession.driver_profile_id == p3.id
                    )
                )
            ).scalar_one()
            assert s1.ended_at is not None and s1.end_reason == "admin_driver_suspended"
            assert s2.ended_at is not None and s2.end_reason == "primary_vehicle_deactivated"
            assert s3.ended_at is not None and s3.end_reason == "account_deactivated"
    finally:
        await _cleanup([admin_email, d1_email, d2_email, d3_email])


def test_ist_cross_midnight_cross_month_and_open_session_splitting() -> None:
    # 2026-03-31 22:00 IST -> 2026-04-01 01:30 IST (3.5 hours total across month boundary)
    start_utc = datetime(2026, 3, 31, 22, 0, tzinfo=IST_ZONE).astimezone(timezone.utc)
    end_utc = datetime(2026, 4, 1, 1, 30, tzinfo=IST_ZONE).astimezone(timezone.utc)
    # Open session starting 2026-04-01 10:00 IST, evaluated at 2026-04-01 11:15 IST (1.25 hours)
    open_start_utc = datetime(2026, 4, 1, 10, 0, tzinfo=IST_ZONE).astimezone(timezone.utc)
    now_utc = datetime(2026, 4, 1, 11, 15, tzinfo=IST_ZONE).astimezone(timezone.utc)

    driver_id = uuid.uuid4()
    sessions = [
        DriverAvailabilitySession(
            id=uuid.uuid4(),
            driver_profile_id=driver_id,
            started_at=start_utc,
            ended_at=end_utc,
            start_status=DriverAvailabilityStatus.ONLINE,
        ),
        DriverAvailabilitySession(
            id=uuid.uuid4(),
            driver_profile_id=driver_id,
            started_at=open_start_utc,
            ended_at=None,
            start_status=DriverAvailabilityStatus.ONLINE,
        ),
    ]

    total_seconds, daily_items, active_started_at = compute_online_hours_from_sessions(
        sessions=sessions,
        date_from_ist=date(2026, 3, 31),
        date_to_ist=date(2026, 4, 1),
        now_utc=now_utc,
    )

    assert active_started_at == open_start_utc
    assert total_seconds == int((2.0 + 1.5 + 1.25) * 3600)
    assert [(d.date.isoformat(), d.online_seconds, d.online_hours) for d in daily_items] == [
        ("2026-03-31", 7200, 2.0),
        ("2026-04-01", 9900, 2.75),
    ]


@pytest.mark.asyncio
async def test_online_hours_endpoint_auth_validation_and_live_open_clipping() -> None:
    driver_email = _email("m18b4_api_drv")
    passenger_email = _email("m18b4_api_pax")
    no_prof_driver_email = _email("m18b4_no_prof")
    try:
        driver_user, driver_profile, _ = await _create_approved_driver(
            email=driver_email,
            availability_status=DriverAvailabilityStatus.ONLINE,
        )
        async with async_session_factory() as session:
            async with session.begin():
                passenger = User(
                    email=passenger_email,
                    hashed_password=hash_password("Pass123!"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                no_prof_driver = User(
                    email=no_prof_driver_email,
                    hashed_password=hash_password("Pass123!"),
                    role=UserRole.DRIVER,
                    is_active=True,
                )
                session.add_all([passenger, no_prof_driver])
                await session.flush()

                now_utc = datetime.now(timezone.utc)
                session.add(
                    DriverAvailabilitySession(
                        driver_profile_id=driver_profile.id,
                        started_at=now_utc - timedelta(hours=2),
                        ended_at=now_utc - timedelta(hours=1),
                        start_status=DriverAvailabilityStatus.ONLINE,
                        end_status=DriverAvailabilityStatus.OFFLINE,
                        end_reason="driver_offline",
                    )
                )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 401 unauthenticated
            r_unauth = await client.get("/api/v1/drivers/me/analytics/online-hours")
            assert r_unauth.status_code == 401

            # 403 non-driver
            r_pax = await client.get(
                "/api/v1/drivers/me/analytics/online-hours",
                headers=_auth_headers(passenger),
            )
            assert r_pax.status_code == 403

            # 404 driver without profile
            r_noprof = await client.get(
                "/api/v1/drivers/me/analytics/online-hours",
                headers=_auth_headers(no_prof_driver),
            )
            assert r_noprof.status_code == 404

            # 422 inverted range
            r_bad = await client.get(
                "/api/v1/drivers/me/analytics/online-hours?date_from=2026-04-10&date_to=2026-04-01",
                headers=_auth_headers(driver_user),
            )
            assert r_bad.status_code == 422

            # 200 valid default range includes closed + live open session (~1.5h)
            r_ok = await client.get(
                "/api/v1/drivers/me/analytics/online-hours",
                headers=_auth_headers(driver_user),
            )
            assert r_ok.status_code == 200, r_ok.text
            body = r_ok.json()
            assert body["timezone"] == "Asia/Kolkata"
            assert 4450 <= body["total_online_seconds"] <= 4600
            assert 1.23 <= body["total_online_hours"] <= 1.28
            assert body["currently_online"] is True
            assert body["active_session_started_at"] is not None
            assert body["sessions_count"] == 2
            assert len(body["daily_breakdown"]) == 7

        # Confirm open session was NOT mutated in DB
        async with async_session_factory() as session:
            open_rows = (
                await session.execute(
                    select(DriverAvailabilitySession).where(
                        DriverAvailabilitySession.driver_profile_id == driver_profile.id,
                        DriverAvailabilitySession.ended_at.is_(None),
                    )
                )
            ).scalars().all()
            assert len(open_rows) == 1

        # License compliance edit while ONLINE resets availability to OFFLINE and closes open session
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_patch = await client.patch(
                "/api/v1/drivers/me/profile",
                json={"license_number": f"KA99{uuid.uuid4().hex[:8].upper()}"},
                headers=_auth_headers(driver_user),
            )
            assert r_patch.status_code == 200, r_patch.text
            assert r_patch.json()["availability_status"] == "offline"

        async with async_session_factory() as session:
            closed_rows = (
                await session.execute(
                    select(DriverAvailabilitySession).where(
                        DriverAvailabilitySession.driver_profile_id == driver_profile.id,
                        DriverAvailabilitySession.ended_at.is_(None),
                    )
                )
            ).scalars().all()
            assert len(closed_rows) == 0
            all_rows = (
                await session.execute(
                    select(DriverAvailabilitySession).where(
                        DriverAvailabilitySession.driver_profile_id == driver_profile.id,
                        DriverAvailabilitySession.end_reason
                        == "driver_license_compliance_reset",
                    )
                )
            ).scalars().all()
            assert len(all_rows) == 1
    finally:
        await _cleanup([driver_email, passenger_email, no_prof_driver_email])
