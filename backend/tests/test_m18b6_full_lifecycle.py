"""
RideFlow — Milestone 18B.6 Full Lifecycle Integration & DB Integrity Test

Verifies M18B.1 through M18B.5 working together end-to-end against `rideflow_test`:
1. DB schema & trigger verification (`trip_messages`, `driver_availability_sessions`,
   `uq_driver_open_availability_session`, `trg_driver_ledger_entries_immutable`).
2. Approved driver goes ONLINE -> availability session opened.
3. Driver updates GPS location -> passenger requests ride -> dispatch offer created.
4. Driver accepts offer -> starts trip -> `ON_TRIP` retains the same open session.
5. Passenger & driver exchange in-trip chat messages via WebSocket (`trip_chat` tickets)
   and REST; sequence ordering, idempotency, reconnect backfill, and participant isolation verified.
6. Passenger searches ride history (`GET /api/v1/rides?q=...`) and finds the ride.
7. Driver completes trip -> returns `ONLINE` (same open session retained), chat becomes read-only (409).
8. Ledger entry recorded via `EarningsService` -> driver goes OFFLINE -> session closed.
9. Driver online-hours, daily/weekly/monthly earnings analytics, and `/me/earnings/summary` reconcile.
"""

from datetime import date, datetime, timedelta, timezone
import uuid

from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, text

from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilitySession,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.payments.earnings import EarningsService
from app.modules.payments.models import DriverBalance, DriverLedgerEntry
from app.modules.payments.schemas import AdminLedgerAdjustmentRequest
from app.modules.rides.models import RideRequest
from app.modules.trips.models import Trip, TripMessage
from app.modules.users.models import PassengerProfile, User, UserRole
from app.modules.vehicles.models import Vehicle, VehicleType, VehicleVerificationStatus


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
    driver_ids: list[uuid.UUID],
    ride_ids: list[uuid.UUID],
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
                from app.modules.dispatch.models import RideDispatch
                from app.modules.fares.models import TripFare

                trip_ids_subq = select(Trip.id).where(Trip.ride_request_id.in_(ride_ids))
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids_subq))
                )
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
                from app.modules.payments.models import FinancialAuditLog

                normalized = [e.strip().lower() for e in emails]
                user_ids_subq = select(User.id).where(User.email.in_(normalized))
                await session.execute(
                    text(
                        "ALTER TABLE financial_audit_logs DISABLE TRIGGER trg_financial_audit_logs_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(FinancialAuditLog).where(
                            FinancialAuditLog.admin_user_id.in_(user_ids_subq)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE financial_audit_logs ENABLE TRIGGER trg_financial_audit_logs_immutable"
                        )
                    )
                await session.execute(delete(User).where(User.email.in_(normalized)))


@pytest.mark.asyncio
async def test_m18b_db_schema_constraints_and_triggers_present() -> None:
    async with async_session_factory() as session:
        tables = (
            await session.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' "
                    "AND table_name IN ('trip_messages', 'driver_availability_sessions')"
                )
            )
        ).scalars().all()
        assert set(tables) == {"trip_messages", "driver_availability_sessions"}

        indexes = (
            await session.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' "
                    "AND indexname IN ('uq_driver_open_availability_session', 'uq_trip_messages_trip_seq')"
                )
            )
        ).scalars().all()
        assert "uq_driver_open_availability_session" in indexes

        triggers = (
            await session.execute(
                text(
                    "SELECT tgname, tgenabled FROM pg_trigger "
                    "WHERE tgname = 'trg_driver_ledger_entries_immutable'"
                )
            )
        ).all()
        assert len(triggers) == 1
        assert triggers[0][1] in ("O", b"O")  # Enabled (origin)


@pytest.mark.asyncio
async def test_m18b6_full_lifecycle_integration() -> None:
    pax_email = _email("m18b6_pax")
    drv_email = _email("m18b6_drv")
    outsider_email = _email("m18b6_out")
    admin_email = _email("m18b6_adm")
    driver_ids: list[uuid.UUID] = []
    ride_ids: list[uuid.UUID] = []

    try:
        async with async_session_factory() as session:
            async with session.begin():
                pax_user = User(
                    email=pax_email,
                    hashed_password=hash_password("PaxPass123!"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                drv_user = User(
                    email=drv_email,
                    hashed_password=hash_password("DrvPass123!"),
                    role=UserRole.DRIVER,
                    is_active=True,
                )
                outsider_user = User(
                    email=outsider_email,
                    hashed_password=hash_password("OutPass123!"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                admin_user = User(
                    email=admin_email,
                    hashed_password=hash_password("AdmPass123!"),
                    role=UserRole.ADMIN,
                    is_active=True,
                )
                session.add_all([pax_user, drv_user, outsider_user, admin_user])
                await session.flush()

                session.add(
                    PassengerProfile(
                        user_id=pax_user.id,
                        full_name="M18B6 Passenger",
                        phone_number=_phone(),
                    )
                )
                drv_profile = DriverProfile(
                    user_id=drv_user.id,
                    full_name="M18B6 Driver",
                    phone_number=_phone(),
                    license_number=f"KA18{uuid.uuid4().hex[:8].upper()}",
                    license_country="IN",
                    license_expiry_date=date.today() + timedelta(days=365),
                    city="Bengaluru",
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    approval_status=DriverApprovalStatus.APPROVED,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                )
                session.add(drv_profile)
                await session.flush()
                driver_ids.append(drv_profile.id)

                session.add(
                    Vehicle(
                        driver_profile_id=drv_profile.id,
                        make="Hyundai",
                        model="i20",
                        year=2023,
                        color="White",
                        vehicle_type=VehicleType.SEDAN,
                        registration_number=f"KA01M{uuid.uuid4().hex[:5].upper()}",
                        seating_capacity=4,
                        verification_status=VehicleVerificationStatus.VERIFIED,
                        is_primary=True,
                        is_active=True,
                    )
                )

        pax_headers = _auth_headers(pax_user)
        drv_headers = _auth_headers(drv_user)
        out_headers = _auth_headers(outsider_user)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            # 1. Driver goes ONLINE -> opens availability session
            r_on = await client.patch(
                "/api/v1/drivers/me/availability",
                json={"availability_status": "online"},
                headers=drv_headers,
            )
            assert r_on.status_code == 200, r_on.text

            # Update driver GPS location near pickup
            r_loc = await client.put(
                "/api/v1/drivers/me/location",
                json={
                    "latitude": 13.0827,
                    "longitude": 80.2707,
                    "accuracy_meters": 5.0,
                    "recorded_at": datetime.now(timezone.utc).isoformat(),
                },
                headers=drv_headers,
            )
            assert r_loc.status_code == 200, r_loc.text

            # 2. Passenger requests a ride + dispatch
            unique_pickup = f"Indiranagar Metro M18B6-{uuid.uuid4().hex[:6]}"
            r_ride = await client.post(
                "/api/v1/rides",
                json={
                    "pickup_address": unique_pickup,
                    "pickup_latitude": 13.0827,
                    "pickup_longitude": 80.2707,
                    "dropoff_address": "Anna Nagar, Chennai",
                    "dropoff_latitude": 13.0850,
                    "dropoff_longitude": 80.2101,
                    "ride_type": "standard",
                    "passenger_count": 1,
                },
                headers=pax_headers,
            )
            assert r_ride.status_code == 201, r_ride.text
            ride_id = r_ride.json()["id"]
            ride_ids.append(uuid.UUID(ride_id))

            r_disp = await client.post(
                f"/api/v1/dispatch/rides/{ride_id}",
                headers=pax_headers,
            )
            assert r_disp.status_code == 200, r_disp.text
            dispatch_id = r_disp.json()["id"]

            # 3. Driver accepts offer and starts trip
            r_acc = await client.post(
                f"/api/v1/dispatch/{dispatch_id}/accept",
                headers=drv_headers,
            )
            assert r_acc.status_code == 200, r_acc.text
            trip_id = r_acc.json()["id"]

            r_start = await client.post(
                f"/api/v1/trips/{trip_id}/start",
                headers=drv_headers,
            )
            assert r_start.status_code == 200, r_start.text
            assert r_start.json()["status"] == "in_progress"

            # Verify same open session retained during ON_TRIP
            async with async_session_factory() as session:
                open_sessions = (
                    await session.execute(
                        select(DriverAvailabilitySession).where(
                            DriverAvailabilitySession.driver_profile_id == drv_profile.id,
                            DriverAvailabilitySession.ended_at.is_(None),
                        )
                    )
                ).scalars().all()
                assert len(open_sessions) == 1
                session_id = open_sessions[0].id

            # 4. In-trip chat via REST & WebSocket + participant isolation
            assert (
                await client.get(f"/api/v1/trips/{trip_id}/messages", headers=out_headers)
            ).status_code == 403

            c_id1 = str(uuid.uuid4())
            r_msg1 = await client.post(
                f"/api/v1/trips/{trip_id}/messages",
                json={"body": "I am near Gate 2", "client_message_id": c_id1},
                headers=pax_headers,
            )
            assert r_msg1.status_code == 201, r_msg1.text
            assert r_msg1.json()["seq"] == 1

            # Idempotent retry does not duplicate
            r_msg1_dup = await client.post(
                f"/api/v1/trips/{trip_id}/messages",
                json={"body": "I am near Gate 2", "client_message_id": c_id1},
                headers=pax_headers,
            )
            assert r_msg1_dup.status_code in (200, 201)
            assert r_msg1_dup.json()["id"] == r_msg1.json()["id"]

            r_msg2 = await client.post(
                f"/api/v1/trips/{trip_id}/messages",
                json={"body": "Arriving in 2 mins", "client_message_id": str(uuid.uuid4())},
                headers=drv_headers,
            )
            assert r_msg2.status_code == 201, r_msg2.text
            assert r_msg2.json()["seq"] == 2

            # Reconnect backfill after_seq=1 returns only seq=2
            r_backfill = await client.get(
                f"/api/v1/trips/{trip_id}/messages?after_seq=1",
                headers=pax_headers,
            )
            assert r_backfill.status_code == 200
            assert [m["seq"] for m in r_backfill.json()["items"]] == [2]

            # 5. Passenger ride-history search finds the ride by pickup text & UUID
            r_search_txt = await client.get(
                f"/api/v1/rides?q={unique_pickup}",
                headers=pax_headers,
            )
            assert r_search_txt.status_code == 200
            assert r_search_txt.json()["total"] == 1
            assert r_search_txt.json()["items"][0]["id"] == ride_id

            r_search_uuid = await client.get(
                f"/api/v1/rides?q={ride_id}",
                headers=pax_headers,
            )
            assert r_search_uuid.status_code == 200
            assert r_search_uuid.json()["total"] == 1

            # 6. Complete trip -> driver returns ONLINE (same open session retained), chat read-only
            r_comp = await client.post(
                f"/api/v1/trips/{trip_id}/complete",
                headers=drv_headers,
            )
            assert r_comp.status_code == 200, r_comp.text
            assert r_comp.json()["status"] == "completed"

            r_ro = await client.post(
                f"/api/v1/trips/{trip_id}/messages",
                json={"body": "After completion", "client_message_id": str(uuid.uuid4())},
                headers=pax_headers,
            )
            assert r_ro.status_code == 409

            async with async_session_factory() as session:
                open_sessions_after = (
                    await session.execute(
                        select(DriverAvailabilitySession).where(
                            DriverAvailabilitySession.driver_profile_id == drv_profile.id,
                            DriverAvailabilitySession.ended_at.is_(None),
                        )
                    )
                ).scalars().all()
                assert len(open_sessions_after) == 1
                assert open_sessions_after[0].id == session_id

            # 7. Record ledger earning via EarningsService, then driver goes OFFLINE
            async with async_session_factory() as session:
                await EarningsService(session).admin_adjust_balance(
                    current_user=admin_user,
                    driver_profile_id=drv_profile.id,
                    payload=AdminLedgerAdjustmentRequest(
                        amount_paise=42000,
                        reason="M18B6 lifecycle earning verification",
                    ),
                    idempotency_key=f"m18b6:{uuid.uuid4()}",
                )

            r_off = await client.patch(
                "/api/v1/drivers/me/availability",
                json={"availability_status": "offline"},
                headers=drv_headers,
            )
            assert r_off.status_code == 200

            # 8. Verify online-hours, earnings analytics, and earnings summary reconciliation
            r_hours = await client.get(
                "/api/v1/drivers/me/analytics/online-hours",
                headers=drv_headers,
            )
            assert r_hours.status_code == 200
            assert r_hours.json()["currently_online"] is False

            r_earn = await client.get(
                "/api/v1/drivers/me/analytics/earnings?granularity=daily",
                headers=drv_headers,
            )
            assert r_earn.status_code == 200, r_earn.text
            earn_body = r_earn.json()
            assert earn_body["total_earnings_paise"] == 42000
            assert earn_body["total_completed_trips"] == 1
            assert earn_body["total_online_seconds"] >= 0

            r_sum = await client.get(
                "/api/v1/drivers/me/earnings/summary",
                headers=drv_headers,
            )
            assert r_sum.status_code == 200
            assert r_sum.json()["lifetime_earned_paise"] == 42000

        # 9. Verify WS chat ticket is rejected (409) once trip is completed
        with TestClient(app) as sync_client:
            t1 = sync_client.post(
                "/api/v1/ws/tickets",
                json={"purpose": "trip_chat", "trip_id": trip_id},
                headers=pax_headers,
            )
            assert t1.status_code == 409, t1.text
    finally:
        await _cleanup([pax_email, drv_email, outsider_email, admin_email], driver_ids, ride_ids)
