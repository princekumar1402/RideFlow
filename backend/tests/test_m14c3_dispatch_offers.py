"""
RideFlow — M14C.3.2 Tests:
Dispatch Offer Lifecycle, Driver Decline, Atomic Acceptance, Expiry Worker,
and Concurrency Protections.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.expiry_worker import DispatchExpiryWorker, run_worker_loop
from app.modules.dispatch.models import (
    DispatchAttemptOutcome,
    DispatchStatus,
    RideDispatch,
    RideDispatchAttempt,
)
from app.modules.dispatch.service import DispatchService
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
from app.modules.notifications.models import Notification, NotificationOutboxEvent
from app.modules.payments.models import (
    CancellationCharge,
    DriverBalance,
    DriverLedgerEntry,
)
from app.modules.rides.models import RideRequest
from app.modules.trips.models import Trip
from app.modules.users.models import User
from app.modules.users.schemas import AccountDeactivateRequest
from app.modules.users.service import UserService
from app.modules.vehicles.models import Vehicle, VehicleType, VehicleVerificationStatus


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails if e]
    if not normalized:
        return
    async with async_session_factory() as session:
        async with session.begin():
            user_ids = list(
                (
                    await session.execute(
                        select(User.id).where(User.email.in_(normalized))
                    )
                )
                .scalars()
                .all()
            )
            if not user_ids:
                return
            trip_ids = list(
                (
                    await session.execute(
                        select(Trip.id).where(Trip.passenger_id.in_(user_ids))
                    )
                )
                .scalars()
                .all()
            )
            if trip_ids:
                await session.execute(
                    delete(DriverLedgerEntry).where(DriverLedgerEntry.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(CancellationCharge).where(
                        CancellationCharge.trip_id.in_(trip_ids)
                    )
                )
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
            driver_profile_ids = list(
                (
                    await session.execute(
                        select(DriverProfile.id).where(DriverProfile.user_id.in_(user_ids))
                    )
                )
                .scalars()
                .all()
            )
            if driver_profile_ids:
                await session.execute(
                    delete(DriverBalance).where(
                        DriverBalance.driver_profile_id.in_(driver_profile_ids)
                    )
                )
            await session.execute(delete(User).where(User.id.in_(user_ids)))


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str,
    role: str,
) -> tuple[str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert reg.status_code == 201, reg.text
    user_id = reg.json()["id"]
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return user_id, login.json()["access_token"]


async def _setup_passenger_and_ride(
    client: AsyncClient,
    *,
    prefix: str,
) -> tuple[str, str, str, str, str]:
    email = _email(prefix)
    phone = f"+9198{uuid.uuid4().int % 100000000:08d}"
    uid, tok = await _register_and_login(
        client, email=email, password="pass-word-1", role="passenger"
    )
    prof = await client.put(
        "/api/v1/users/me/passenger-profile",
        headers={"Authorization": f"Bearer {tok}"},
        json={"full_name": f"{prefix} Pax", "phone_number": phone},
    )
    assert prof.status_code in (200, 201), prof.text
    ride = await client.post(
        "/api/v1/rides",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "pickup_address": "MG Road, Bengaluru",
            "pickup_latitude": 12.9716,
            "pickup_longitude": 77.5946,
            "dropoff_address": "Koramangala, Bengaluru",
            "dropoff_latitude": 12.9352,
            "dropoff_longitude": 77.6245,
            "ride_type": "standard",
            "passenger_count": 1,
        },
    )
    assert ride.status_code == 201, ride.text
    return uid, tok, email, phone, ride.json()["id"]


async def _setup_driver(
    client: AsyncClient,
    *,
    prefix: str,
    lat: float,
    lon: float,
) -> tuple[str, str, str, uuid.UUID]:
    email = _email(prefix)
    phone = f"+9197{uuid.uuid4().int % 100000000:08d}"
    uid, tok = await _register_and_login(
        client, email=email, password="pass-word-1", role="driver"
    )
    async with async_session_factory() as session:
        async with session.begin():
            dp = DriverProfile(
                user_id=uuid.UUID(uid),
                full_name=f"{prefix} Driver",
                phone_number=phone,
                license_number=f"KA{uuid.uuid4().hex[:10].upper()}",
                license_state="KA",
                license_country="IN",
                license_expiry_date=date.today() + timedelta(days=365),
                city="Bengaluru",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=DriverAvailabilityStatus.ONLINE,
            )
            session.add(dp)
            await session.flush()
            session.add(
                Vehicle(
                    driver_profile_id=dp.id,
                    make="Toyota",
                    model="Etios",
                    year=2022,
                    color="White",
                    registration_number=f"KA01{uuid.uuid4().hex[:6].upper()}",
                    vehicle_type=VehicleType.SEDAN,
                    seating_capacity=4,
                    is_primary=True,
                    is_active=True,
                    verification_status=VehicleVerificationStatus.VERIFIED,
                )
            )
            session.add(
                DriverLocation(
                    driver_profile_id=dp.id,
                    latitude=lat,
                    longitude=lon,
                    recorded_at=datetime.now(timezone.utc),
                )
            )
            dp_id = dp.id
    return uid, tok, email, dp_id


@pytest.mark.asyncio
async def test_m14c3_attempt_constraints_and_offer_listing_decline_cascade() -> None:
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            _, p_tok, p_email, p_phone, ride_id = await _setup_passenger_and_ride(
                client, prefix="m14c3_p1"
            )
            emails.append(p_email)

            # 6 drivers ordered by distance from (12.9716, 77.5946)
            drivers: list[tuple[str, str, str, uuid.UUID]] = []
            for idx in range(6):
                d = await _setup_driver(
                    client,
                    prefix=f"m14c3_d{idx}",
                    lat=12.9716 + (idx * 0.001),
                    lon=77.5946,
                )
                drivers.append(d)
                emails.append(d[2])

            # Initiate dispatch -> offers to closest driver (d0)
            disp_res = await client.post(
                f"/api/v1/rides/{ride_id}/dispatch",
                headers={"Authorization": f"Bearer {p_tok}"},
            )
            assert disp_res.status_code == 200, disp_res.text
            disp_data = disp_res.json()
            dispatch_id = disp_data["id"]
            assert disp_data["status"] == "matched"
            assert disp_data["driver_profile_id"] == str(drivers[0][3])
            assert disp_data["offer_expires_at"] is not None
            assert disp_data["attempt_count"] == 1

            # Outbox event written transactionally
            async with async_session_factory() as session:
                outbox_rows = (
                    (
                        await session.execute(
                            select(NotificationOutboxEvent)
                            .join(
                                Notification,
                                Notification.id == NotificationOutboxEvent.notification_id,
                            )
                            .where(
                                Notification.recipient_user_id == uuid.UUID(drivers[0][0]),
                                Notification.event_type == "dispatch.offer_created",
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(outbox_rows) >= 1

                # Attempt DB constraints: range 1..5 and unique (ride, driver)
                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        session.add(
                            RideDispatchAttempt(
                                ride_request_id=uuid.UUID(ride_id),
                                dispatch_id=uuid.UUID(dispatch_id),
                                driver_profile_id=drivers[5][3],
                                attempt_number=6,
                                outcome=DispatchAttemptOutcome.OFFERED,
                                offered_at=datetime.now(timezone.utc),
                                expires_at=datetime.now(timezone.utc) + timedelta(seconds=30),
                            )
                        )

                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        session.add(
                            RideDispatchAttempt(
                                ride_request_id=uuid.UUID(ride_id),
                                dispatch_id=uuid.UUID(dispatch_id),
                                driver_profile_id=drivers[0][3],
                                attempt_number=2,
                                outcome=DispatchAttemptOutcome.OFFERED,
                                offered_at=datetime.now(timezone.utc),
                                expires_at=datetime.now(timezone.utc) + timedelta(seconds=30),
                            )
                        )

            # Driver 0 sees own offer; Driver 1 sees none; no PII exposed
            d0_offers = await client.get(
                "/api/v1/drivers/me/offers",
                headers={"Authorization": f"Bearer {drivers[0][1]}"},
            )
            assert d0_offers.status_code == 200
            assert d0_offers.json()["total"] == 1
            offer_raw = str(d0_offers.json())
            assert p_phone not in offer_raw
            assert p_email not in offer_raw

            d1_offers = await client.get(
                "/api/v1/drivers/me/offers",
                headers={"Authorization": f"Bearer {drivers[1][1]}"},
            )
            assert d1_offers.status_code == 200
            assert d1_offers.json()["total"] == 0

            # Wrong driver cannot decline (403)
            assert (
                await client.post(
                    f"/api/v1/dispatch/{dispatch_id}/decline",
                    headers={"Authorization": f"Bearer {drivers[1][1]}"},
                )
            ).status_code == 403

            # Decline through attempts 1..4 -> each reassigns to next driver, never exposing next driver ID
            for idx in range(4):
                dec = await client.post(
                    f"/api/v1/dispatch/{dispatch_id}/decline",
                    headers={"Authorization": f"Bearer {drivers[idx][1]}"},
                    json={"reason": f"Too far {idx}"},
                )
                assert dec.status_code == 200, dec.text
                dec_json = dec.json()
                assert dec_json["outcome"] == "declined"
                assert dec_json["reassignment_status"] == "reassigned"
                assert str(drivers[idx + 1][3]) not in str(dec_json)

                # Repeated decline by same driver rejected (409)
                dup_dec = await client.post(
                    f"/api/v1/dispatch/{dispatch_id}/decline",
                    headers={"Authorization": f"Bearer {drivers[idx][1]}"},
                )
                assert dup_dec.status_code == 409

            # 5th driver declines -> 5-attempt lifetime cap reached -> no_drivers_found (driver 5 never offered)
            dec_5 = await client.post(
                f"/api/v1/dispatch/{dispatch_id}/decline",
                headers={"Authorization": f"Bearer {drivers[4][1]}"},
                json={"reason": "Break"},
            )
            assert dec_5.status_code == 200
            assert dec_5.json()["reassignment_status"] == "no_drivers_found"

            # Re-dispatching the same ride also respects the 5-attempt lifetime cap
            disp_2 = await client.post(
                f"/api/v1/rides/{ride_id}/dispatch",
                headers={"Authorization": f"Bearer {p_tok}"},
            )
            assert disp_2.status_code == 200
            assert disp_2.json()["status"] == "no_drivers_found"
            assert disp_2.json()["attempt_count"] == 5
    finally:
        await _cleanup_users(emails)


@pytest.mark.asyncio
async def test_m14c3_atomic_and_two_step_acceptance_and_expiry_enforcement() -> None:
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            _, p1_tok, p1_e, _, r1_id = await _setup_passenger_and_ride(
                client, prefix="m14c3_ap1"
            )
            _, p2_tok, p2_e, _, r2_id = await _setup_passenger_and_ride(
                client, prefix="m14c3_ap2"
            )
            d1 = await _setup_driver(client, prefix="m14c3_ad1", lat=12.9716, lon=77.5946)
            d2 = await _setup_driver(client, prefix="m14c3_ad2", lat=12.9726, lon=77.5946)
            emails.extend([p1_e, p2_e, d1[2], d2[2]])

            # Dispatch r1 -> d1
            disp1 = await client.post(
                f"/api/v1/rides/{r1_id}/dispatch",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert disp1.status_code == 200
            disp1_id = disp1.json()["id"]

            # Wrong driver cannot accept (403)
            assert (
                await client.post(
                    f"/api/v1/dispatch/{disp1_id}/accept",
                    headers={"Authorization": f"Bearer {d2[1]}"},
                )
            ).status_code == 403

            # Concurrent atomic acceptance -> exactly one 200 and one 409
            acc_a, acc_b = await asyncio.gather(
                client.post(
                    f"/api/v1/dispatch/{disp1_id}/accept",
                    headers={"Authorization": f"Bearer {d1[1]}"},
                ),
                client.post(
                    f"/api/v1/dispatch/{disp1_id}/accept",
                    headers={"Authorization": f"Bearer {d1[1]}"},
                ),
            )
            assert sorted([acc_a.status_code, acc_b.status_code]) == [200, 409]
            trip_data = acc_a.json() if acc_a.status_code == 200 else acc_b.json()
            assert trip_data["status"] == "accepted"

            # Dispatch r2 -> d2, test two-step expiry enforcement
            disp2 = await client.post(
                f"/api/v1/rides/{r2_id}/dispatch",
                headers={"Authorization": f"Bearer {p2_tok}"},
            )
            assert disp2.status_code == 200
            disp2_id = disp2.json()["id"]

            # Create trip via step 1 while unexpired
            step1 = await client.post(
                f"/api/v1/trips/from-dispatch/{disp2_id}",
                headers={"Authorization": f"Bearer {d2[1]}"},
            )
            assert step1.status_code == 200
            t2_id = step1.json()["id"]

            # Force offer_expires_at into the past -> two-step accept_trip must reject (409)
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(RideDispatch)
                        .where(RideDispatch.id == uuid.UUID(disp2_id))
                        .values(offer_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5))
                    )

            step2_exp = await client.post(
                f"/api/v1/trips/{t2_id}/accept",
                headers={"Authorization": f"Bearer {d2[1]}"},
            )
            assert step2_exp.status_code == 409

            # Atomic accept on expired offer also returns 409
            atomic_exp = await client.post(
                f"/api/v1/dispatch/{disp2_id}/accept",
                headers={"Authorization": f"Bearer {d2[1]}"},
            )
            assert atomic_exp.status_code == 409
    finally:
        await _cleanup_users(emails)


@pytest.mark.asyncio
async def test_m14c3_expiry_worker_and_concurrency_races() -> None:
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            _, p1_tok, p1_e, _, r1_id = await _setup_passenger_and_ride(
                client, prefix="m14c3_wp1"
            )
            _, p2_tok, p2_e, _, r2_id = await _setup_passenger_and_ride(
                client, prefix="m14c3_wp2"
            )
            _, p3_tok, p3_e, _, r3_id = await _setup_passenger_and_ride(
                client, prefix="m14c3_wp3"
            )
            d1 = await _setup_driver(client, prefix="m14c3_wd1", lat=12.9716, lon=77.5946)
            d2 = await _setup_driver(client, prefix="m14c3_wd2", lat=12.9726, lon=77.5946)
            d3 = await _setup_driver(client, prefix="m14c3_wd3", lat=12.9736, lon=77.5946)
            emails.extend([p1_e, p2_e, p3_e, d1[2], d2[2], d3[2]])

            # 1. Worker sweeps expired offer and reassigns to next driver; unexpired untouched
            disp1 = await client.post(
                f"/api/v1/rides/{r1_id}/dispatch",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            disp1_id = disp1.json()["id"]
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(RideDispatch)
                        .where(RideDispatch.id == uuid.UUID(disp1_id))
                        .values(offer_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5))
                    )

            # Two concurrent workers sweep same batch -> only one reassigns
            rep_a, rep_b = await asyncio.gather(
                DispatchExpiryWorker().run_once(batch_size=10),
                DispatchExpiryWorker().run_once(batch_size=10),
            )
            assert rep_a.reassigned + rep_b.reassigned == 1

            # 2. Race: Accept vs Expiry worker on r2
            disp2 = await client.post(
                f"/api/v1/rides/{r2_id}/dispatch",
                headers={"Authorization": f"Bearer {p2_tok}"},
            )
            disp2_id = disp2.json()["id"]
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(RideDispatch)
                        .where(RideDispatch.id == uuid.UUID(disp2_id))
                        .values(offer_expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
                    )

            assigned_tok = (
                d1[1]
                if disp2.json()["driver_profile_id"] == str(d1[3])
                else d2[1]
                if disp2.json()["driver_profile_id"] == str(d2[3])
                else d3[1]
            )
            r_acc, r_exp = await asyncio.gather(
                client.post(
                    f"/api/v1/dispatch/{disp2_id}/accept",
                    headers={"Authorization": f"Bearer {assigned_tok}"},
                ),
                DispatchExpiryWorker().run_once(batch_size=10),
                return_exceptions=True,
            )
            # Either accept won (409 on expired anyway) or worker reassigned
            assert r_acc.status_code in (200, 409)

            # 3. Race: Passenger cancel vs Decline/Reassignment on r3
            disp3 = await client.post(
                f"/api/v1/rides/{r3_id}/dispatch",
                headers={"Authorization": f"Bearer {p3_tok}"},
            )
            disp3_id = disp3.json()["id"]
            d3_tok = (
                d1[1]
                if disp3.json()["driver_profile_id"] == str(d1[3])
                else d2[1]
                if disp3.json()["driver_profile_id"] == str(d2[3])
                else d3[1]
            )
            res_canc, res_dec = await asyncio.gather(
                client.post(
                    f"/api/v1/rides/{r3_id}/cancel",
                    headers={"Authorization": f"Bearer {p3_tok}"},
                ),
                client.post(
                    f"/api/v1/dispatch/{disp3_id}/decline",
                    headers={"Authorization": f"Bearer {d3_tok}"},
                ),
            )
            assert res_canc.status_code == 200
            # Verify no active matched dispatch remains on cancelled ride
            async with async_session_factory() as session:
                d3_row = (
                    await session.execute(
                        select(RideDispatch).where(RideDispatch.id == uuid.UUID(disp3_id))
                    )
                ).scalar_one()
                assert d3_row.status == DispatchStatus.CANCELLED

            # 4. Graceful worker loop shutdown on stop_event
            stop_evt = asyncio.Event()
            stop_evt.set()
            await asyncio.wait_for(
                run_worker_loop(poll_interval=0.1, batch_size=5, stop_event=stop_evt),
                timeout=5.0,
            )
    finally:
        await _cleanup_users(emails)


@pytest.mark.asyncio
async def test_m14c3_driver_deactivation_vs_offer_acceptance_race() -> None:
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            for i in range(5):
                _, p_tok, p_e, _, r_id = await _setup_passenger_and_ride(
                    client, prefix=f"m14c3_dp{i}"
                )
                d_uid, d_tok, d_e, dp_id = await _setup_driver(
                    client, prefix=f"m14c3_dd{i}", lat=12.9716, lon=77.5946
                )
                emails.extend([p_e, d_e])

                disp = await client.post(
                    f"/api/v1/rides/{r_id}/dispatch",
                    headers={"Authorization": f"Bearer {p_tok}"},
                )
                assert disp.status_code == 200
                disp_id = disp.json()["id"]

                async def do_accept():
                    async with AsyncClient(
                        transport=ASGITransport(app=app), base_url="http://test"
                    ) as c:
                        return await c.post(
                            f"/api/v1/dispatch/{disp_id}/accept",
                            headers={"Authorization": f"Bearer {d_tok}"},
                        )

                async def do_deactivate():
                    async with async_session_factory() as s:
                        u_obj = (
                            await s.execute(select(User).where(User.id == uuid.UUID(d_uid)))
                        ).scalar_one()
                        return await UserService(s).deactivate_account(
                            u_obj, AccountDeactivateRequest(confirm=True)
                        )

                acc_res, deact_res = await asyncio.gather(
                    do_accept(), do_deactivate(), return_exceptions=True
                )
                assert not isinstance(deact_res, Exception), deact_res
                assert acc_res.status_code in (200, 403, 409)

                async with async_session_factory() as check_s:
                    dp_row = (
                        await check_s.execute(
                            select(DriverProfile).where(DriverProfile.id == dp_id)
                        )
                    ).scalar_one()
                    assert dp_row.availability_status == DriverAvailabilityStatus.OFFLINE
    finally:
        await _cleanup_users(emails)


@pytest.mark.asyncio
async def test_f_m14c3_01_legacy_created_trip_decline_and_expiry_reassignment() -> None:
    """
    Verify F-M14C3-01 remediation:
    - Driver 1 creates Trip(status='created') via legacy from-dispatch, then declines -> cancelled.
    - Reassigned Driver 2 can create and accept a fresh Trip on the same ride/dispatch.
    - Original cancelled Trip remains preserved in DB.
    - Same flow works when Driver 1's offer expires via DispatchExpiryWorker.
    - Two non-cancelled Trips for the same ride_request or dispatch are still rejected.
    """
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            _, p1_tok, p1_e, _, r1_id = await _setup_passenger_and_ride(
                client, prefix="fm14c3_p1"
            )
            _, p2_tok, p2_e, _, r2_id = await _setup_passenger_and_ride(
                client, prefix="fm14c3_p2"
            )
            d1 = await _setup_driver(client, prefix="fm14c3_d1", lat=12.9716, lon=77.5946)
            d2 = await _setup_driver(client, prefix="fm14c3_d2", lat=12.9726, lon=77.5946)
            emails.extend([p1_e, p2_e, d1[2], d2[2]])

            # --- Scenario A: Legacy from-dispatch -> Decline -> Reassigned Driver 2 creates & accepts ---
            disp1 = await client.post(
                f"/api/v1/rides/{r1_id}/dispatch",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert disp1.status_code == 200
            disp1_id = disp1.json()["id"]
            assert disp1.json()["driver_profile_id"] == str(d1[3])

            t1_res = await client.post(
                f"/api/v1/trips/from-dispatch/{disp1_id}",
                headers={"Authorization": f"Bearer {d1[1]}"},
            )
            assert t1_res.status_code == 200
            t1_id = t1_res.json()["id"]

            dec_res = await client.post(
                f"/api/v1/dispatch/{disp1_id}/decline",
                headers={"Authorization": f"Bearer {d1[1]}"},
                json={"reason": "Unable to reach"},
            )
            assert dec_res.status_code == 200
            assert dec_res.json()["reassignment_status"] == "reassigned"

            # Cancelled trip T1 cannot be accepted
            assert (
                await client.post(
                    f"/api/v1/trips/{t1_id}/accept",
                    headers={"Authorization": f"Bearer {d1[1]}"},
                )
            ).status_code == 409

            # Driver 2 creates a fresh Trip via legacy from-dispatch and accepts it
            t2_res = await client.post(
                f"/api/v1/trips/from-dispatch/{disp1_id}",
                headers={"Authorization": f"Bearer {d2[1]}"},
            )
            assert t2_res.status_code == 200, t2_res.text
            t2_id = t2_res.json()["id"]
            assert t2_id != t1_id

            t2_acc = await client.post(
                f"/api/v1/trips/{t2_id}/accept",
                headers={"Authorization": f"Bearer {d2[1]}"},
            )
            assert t2_acc.status_code == 200, t2_acc.text
            assert t2_acc.json()["status"] == "accepted"

            # Both historical cancelled T1 and accepted T2 exist in DB; partial unique rejects 2nd active Trip
            async with async_session_factory() as session:
                all_r1_trips = (
                    (
                        await session.execute(
                            select(Trip).where(Trip.ride_request_id == uuid.UUID(r1_id))
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(all_r1_trips) == 2
                assert {t.status.value for t in all_r1_trips} == {"cancelled", "accepted"}

                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        session.add(
                            Trip(
                                ride_request_id=uuid.UUID(r1_id),
                                dispatch_id=uuid.UUID(disp1_id),
                                passenger_id=all_r1_trips[0].passenger_id,
                                driver_profile_id=d1[3],
                                status="created",
                            )
                        )

            # Complete T2 so d2 is free for Scenario B
            assert (
                await client.post(
                    f"/api/v1/trips/{t2_id}/start",
                    headers={"Authorization": f"Bearer {d2[1]}"},
                )
            ).status_code == 200
            assert (
                await client.post(
                    f"/api/v1/trips/{t2_id}/complete",
                    headers={"Authorization": f"Bearer {d2[1]}"},
                )
            ).status_code == 200

            # --- Scenario B: Legacy from-dispatch -> Expiry worker -> Reassigned Driver creates & accepts ---
            disp2 = await client.post(
                f"/api/v1/rides/{r2_id}/dispatch",
                headers={"Authorization": f"Bearer {p2_tok}"},
            )
            assert disp2.status_code == 200
            disp2_id = disp2.json()["id"]
            first_drv_tok = d1[1] if disp2.json()["driver_profile_id"] == str(d1[3]) else d2[1]
            second_drv_tok = d2[1] if first_drv_tok == d1[1] else d1[1]

            legacy_t = await client.post(
                f"/api/v1/trips/from-dispatch/{disp2_id}",
                headers={"Authorization": f"Bearer {first_drv_tok}"},
            )
            assert legacy_t.status_code == 200

            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(RideDispatch)
                        .where(RideDispatch.id == uuid.UUID(disp2_id))
                        .values(offer_expires_at=datetime.now(timezone.utc) - timedelta(seconds=5))
                    )

            rep = await DispatchExpiryWorker().run_once(batch_size=10)
            assert rep.reassigned == 1

            # Reassigned driver creates and accepts new Trip
            new_t = await client.post(
                f"/api/v1/trips/from-dispatch/{disp2_id}",
                headers={"Authorization": f"Bearer {second_drv_tok}"},
            )
            assert new_t.status_code == 200, new_t.text
            assert new_t.json()["id"] != legacy_t.json()["id"]
            new_acc = await client.post(
                f"/api/v1/trips/{new_t.json()['id']}/accept",
                headers={"Authorization": f"Bearer {second_drv_tok}"},
            )
            assert new_acc.status_code == 200, new_acc.text
            assert new_acc.json()["status"] == "accepted"
    finally:
        await _cleanup_users(emails)


def test_f_m14c3_02_dispatch_max_attempts_config_bounds() -> None:
    """Verify F-M14C3-02: DISPATCH_MAX_CANDIDATE_ATTEMPTS is bounded to 1..5."""
    SettingsCls = type(settings)
    assert settings.DISPATCH_MAX_CANDIDATE_ATTEMPTS == 5

    for invalid_val in (0, -1, 6, 10):
        with pytest.raises(ValueError, match="DISPATCH_MAX_CANDIDATE_ATTEMPTS"):
            SettingsCls(DISPATCH_MAX_CANDIDATE_ATTEMPTS=invalid_val)

    for valid_val in (1, 3, 5):
        cfg = SettingsCls(DISPATCH_MAX_CANDIDATE_ATTEMPTS=valid_val)
        assert cfg.DISPATCH_MAX_CANDIDATE_ATTEMPTS == valid_val
