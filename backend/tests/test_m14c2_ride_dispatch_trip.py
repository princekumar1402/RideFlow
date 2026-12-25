"""
RideFlow — M14C.2 Tests:
Schema Hydration, Active Discovery, Trip History, Fare Quote Linking,
Driver Location ETA, and Active-Trip Expiry Protection.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, update

from app.core.redis import delete_driver_location_from_redis
from app.database.session import async_session_factory
from app.main import app
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverLocation,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import FareQuote, TripFare
from app.modules.payments.models import (
    CancellationCharge,
    DriverBalance,
    DriverLedgerEntry,
)
from app.modules.rides.models import RideRequest
from app.modules.trips.models import Trip
from app.modules.users.models import PassengerProfile, User, UserRole
from app.modules.vehicles.models import Vehicle, VehicleType, VehicleVerificationStatus
from scripts.create_admin import bootstrap_admin


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone(seed: int) -> str:
    return f"+9198{seed:08d}"[-13:]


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
            await session.execute(
                delete(FareQuote).where(FareQuote.passenger_id.in_(user_ids))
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


async def _setup_passenger_profile(
    client: AsyncClient,
    token: str,
    *,
    full_name: str,
    phone_number: str,
) -> None:
    res = await client.put(
        "/api/v1/users/me/passenger-profile",
        headers={"Authorization": f"Bearer {token}"},
        json={"full_name": full_name, "phone_number": phone_number},
    )
    assert res.status_code in (200, 201), res.text


async def _setup_approved_online_driver(
    user_id: uuid.UUID,
    *,
    full_name: str,
    phone_number: str,
    license_number: str,
    license_plate: str,
    lat: float,
    lon: float,
) -> uuid.UUID:
    async with async_session_factory() as session:
        async with session.begin():
            dp = DriverProfile(
                user_id=user_id,
                full_name=full_name,
                phone_number=phone_number,
                license_number=license_number,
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

            vehicle = Vehicle(
                driver_profile_id=dp.id,
                make="Toyota",
                model="Etios",
                year=2022,
                color="White",
                registration_number=license_plate,
                vehicle_type=VehicleType.SEDAN,
                seating_capacity=4,
                is_primary=True,
                is_active=True,
                verification_status=VehicleVerificationStatus.VERIFIED,
            )
            session.add(vehicle)
            loc = DriverLocation(
                driver_profile_id=dp.id,
                latitude=lat,
                longitude=lon,
                recorded_at=datetime.now(timezone.utc),
            )
            session.add(loc)
            return dp.id


@pytest.mark.asyncio
async def test_m14c2_discovery_hydration_history_eta_and_expiry_protection() -> None:
    p1_email = _email("m14c2_p1")
    p2_email = _email("m14c2_p2")
    d1_email = _email("m14c2_d1")
    a1_email = _email("m14c2_a1")
    p1_phone = f"+9197{uuid.uuid4().int % 100000000:08d}"
    p2_phone = f"+9196{uuid.uuid4().int % 100000000:08d}"
    d1_phone = f"+9195{uuid.uuid4().int % 100000000:08d}"
    driver_profile_id: uuid.UUID | None = None

    try:
        async with async_session_factory() as session:
            await bootstrap_admin(session, email=a1_email, password="admin-pass-88")

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Unauthenticated checks
            assert (await client.get("/api/v1/rides/active")).status_code == 401
            assert (await client.get("/api/v1/trips/active")).status_code == 401
            assert (await client.get("/api/v1/trips")).status_code == 401
            assert (await client.get("/api/v1/drivers/me/active-trip")).status_code == 401
            assert (await client.get("/api/v1/drivers/me/trips")).status_code == 401

            p1_id, p1_tok = await _register_and_login(
                client, email=p1_email, password="pass-word-1", role="passenger"
            )
            _, p2_tok = await _register_and_login(
                client, email=p2_email, password="pass-word-1", role="passenger"
            )
            d1_id, d1_tok = await _register_and_login(
                client, email=d1_email, password="pass-word-1", role="driver"
            )
            a1_login = await client.post(
                "/api/v1/auth/login",
                json={"email": a1_email, "password": "admin-pass-88"},
            )
            assert a1_login.status_code == 200
            a1_tok = a1_login.json()["access_token"]

            await _setup_passenger_profile(
                client, p1_tok, full_name="Asha Passenger", phone_number=p1_phone
            )
            await _setup_passenger_profile(
                client, p2_tok, full_name="Other Passenger", phone_number=p2_phone
            )
            driver_profile_id = await _setup_approved_online_driver(
                uuid.UUID(d1_id),
                full_name="Ravi Driver",
                phone_number=d1_phone,
                license_number=f"KA01{uuid.uuid4().hex[:8].upper()}",
                license_plate=f"KA01M{uuid.uuid4().int % 9000 + 1000}",
                lat=12.9716,
                lon=77.5946,
            )

            # Role guard checks
            assert (
                await client.get(
                    "/api/v1/rides/active",
                    headers={"Authorization": f"Bearer {d1_tok}"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/drivers/me/active-trip",
                    headers={"Authorization": f"Bearer {p1_tok}"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/drivers/me/trips",
                    headers={"Authorization": f"Bearer {p1_tok}"},
                )
            ).status_code == 403

            # Empty active discovery returns 200 with null
            r_active_empty = await client.get(
                "/api/v1/rides/active",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r_active_empty.status_code == 200
            assert r_active_empty.json() is None

            t_active_empty = await client.get(
                "/api/v1/trips/active",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert t_active_empty.status_code == 200
            assert t_active_empty.json() is None

            d_active_empty = await client.get(
                "/api/v1/drivers/me/active-trip",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert d_active_empty.status_code == 200
            assert d_active_empty.json() is None

            # 1. Estimate fare & link valid FareQuote on ride creation
            quote_res = await client.post(
                "/api/v1/fares/estimate",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_latitude": 12.9716,
                    "pickup_longitude": 77.5946,
                    "dropoff_latitude": 12.9352,
                    "dropoff_longitude": 77.6245,
                    "ride_type": "standard",
                },
            )
            assert quote_res.status_code == 201, quote_res.text
            quote_data = quote_res.json()
            quote_id = quote_data["id"]

            # Foreign passenger cannot use p1's quote
            foreign_ride = await client.post(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p2_tok}"},
                json={
                    "pickup_address": "MG Road, Bengaluru",
                    "pickup_latitude": 12.9716,
                    "pickup_longitude": 77.5946,
                    "dropoff_address": "Koramangala, Bengaluru",
                    "dropoff_latitude": 12.9352,
                    "dropoff_longitude": 77.6245,
                    "ride_type": "standard",
                    "passenger_count": 1,
                    "fare_quote_id": quote_id,
                },
            )
            assert foreign_ride.status_code == 403

            # Ride type mismatch rejected (422)
            mismatch_ride = await client.post(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_address": "MG Road, Bengaluru",
                    "pickup_latitude": 12.9716,
                    "pickup_longitude": 77.5946,
                    "dropoff_address": "Koramangala, Bengaluru",
                    "dropoff_latitude": 12.9352,
                    "dropoff_longitude": 77.6245,
                    "ride_type": "premium",
                    "passenger_count": 1,
                    "fare_quote_id": quote_id,
                },
            )
            assert mismatch_ride.status_code == 422

            # Valid ride creation with linked fare_quote_id
            ride_res = await client.post(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_address": "MG Road, Bengaluru",
                    "pickup_latitude": 12.9716,
                    "pickup_longitude": 77.5946,
                    "dropoff_address": "Koramangala, Bengaluru",
                    "dropoff_latitude": 12.9352,
                    "dropoff_longitude": 77.6245,
                    "ride_type": "standard",
                    "passenger_count": 2,
                    "fare_quote_id": quote_id,
                },
            )
            assert ride_res.status_code == 201, ride_res.text
            ride_data = ride_res.json()
            ride_id = ride_data["id"]
            assert ride_data["fare_quote_id"] == quote_id

            # Active ride discovery returns ride before dispatch
            r_active_1 = await client.get(
                "/api/v1/rides/active",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r_active_1.status_code == 200
            assert r_active_1.json()["id"] == ride_id
            assert r_active_1.json()["dispatch_id"] is None
            assert r_active_1.json()["trip_id"] is None

            # 2. Dispatch & verify DispatchRead hydration + PII masking
            disp_res = await client.post(
                f"/api/v1/rides/{ride_id}/dispatch",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert disp_res.status_code == 200, disp_res.text
            disp_data = disp_res.json()
            assert disp_data["status"] == "matched"
            assert disp_data["pickup_address"] == "MG Road, Bengaluru"
            assert disp_data["dropoff_address"] == "Koramangala, Bengaluru"
            assert disp_data["ride_type"] == "standard"
            assert disp_data["passenger_count"] == 2
            assert disp_data["passenger_name"] == "Asha Passenger"
            assert disp_data["estimated_fare_paise"] == quote_data["total_amount_paise"]
            assert disp_data["estimated_distance_meters"] == quote_data["estimated_distance_meters"]
            disp_raw = str(disp_data)
            assert p1_phone not in disp_raw
            assert p1_email not in disp_raw
            dispatch_id = disp_data["id"]

            # Assigned driver can read hydrated DispatchRead; other passenger gets 403
            drv_disp = await client.get(
                f"/api/v1/dispatch/{dispatch_id}",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert drv_disp.status_code == 200
            assert drv_disp.json()["pickup_address"] == "MG Road, Bengaluru"
            assert (
                await client.get(
                    f"/api/v1/dispatch/{dispatch_id}",
                    headers={"Authorization": f"Bearer {p2_tok}"},
                )
            ).status_code == 403

            # 3. Create & Accept Trip -> verify TripRead hydration & active discovery
            trip_create = await client.post(
                f"/api/v1/trips/from-dispatch/{dispatch_id}",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert trip_create.status_code == 200, trip_create.text
            trip_id = trip_create.json()["id"]

            trip_accept = await client.post(
                f"/api/v1/trips/{trip_id}/accept",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert trip_accept.status_code == 200, trip_accept.text
            t_data = trip_accept.json()
            assert t_data["pickup_address"] == "MG Road, Bengaluru"
            assert t_data["dropoff_address"] == "Koramangala, Bengaluru"
            assert t_data["ride_type"] == "standard"
            assert t_data["passenger_count"] == 2
            assert t_data["driver_name"] == "Ravi Driver"
            assert t_data["passenger_name"] == "Asha Passenger"
            assert t_data["vehicle_make"] == "Toyota"
            assert t_data["vehicle_model"] == "Etios"
            assert t_data["vehicle_color"] == "White"
            assert t_data["vehicle_type"] == "sedan"
            assert t_data["estimated_fare_paise"] == quote_data["total_amount_paise"]
            assert t_data["final_fare_paise"] is None
            t_raw = str(t_data)
            assert p1_phone not in t_raw
            assert d1_phone not in t_raw
            assert p1_email not in t_raw
            assert d1_email not in t_raw

            # Active ride now includes dispatch_id & trip_id
            r_active_2 = await client.get(
                "/api/v1/rides/active",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r_active_2.status_code == 200
            assert r_active_2.json()["dispatch_id"] == dispatch_id
            assert r_active_2.json()["trip_id"] == trip_id
            assert r_active_2.json()["trip_status"] == "accepted"

            # Passenger & driver active trip discovery
            p_active_trip = await client.get(
                "/api/v1/trips/active",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert p_active_trip.status_code == 200
            assert p_active_trip.json()["id"] == trip_id

            d_active_trip = await client.get(
                "/api/v1/drivers/me/active-trip",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert d_active_trip.status_code == 200
            assert d_active_trip.json()["id"] == trip_id

            # IDOR: p2 cannot read p1's trip
            assert (
                await client.get(
                    f"/api/v1/trips/{trip_id}",
                    headers={"Authorization": f"Bearer {p2_tok}"},
                )
            ).status_code == 403

            # 4. Active-Trip Expiry Protection: force ride.expires_at into the past
            async with async_session_factory() as session:
                async with session.begin():
                    past = datetime.now(timezone.utc)
                    await session.execute(
                        update(RideRequest)
                        .where(RideRequest.id == uuid.UUID(ride_id))
                        .values(
                            requested_at=past - timedelta(minutes=10),
                            expires_at=past - timedelta(minutes=5),
                        )
                    )

            # Listing or getting the ride must NOT expire it while Trip is active
            r_list_check = await client.get(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r_list_check.status_code == 200
            assert r_list_check.json()["items"][0]["status"] == "requested"

            r_get_check = await client.get(
                f"/api/v1/rides/{ride_id}",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r_get_check.status_code == 200
            assert r_get_check.json()["status"] == "requested"

            # Restore ride.expires_at into the future before starting trip
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(RideRequest)
                        .where(RideRequest.id == uuid.UUID(ride_id))
                        .values(expires_at=datetime.now(timezone.utc) + timedelta(minutes=15))
                    )

            # 5. Driver Location ETA during ACCEPTED (to pickup) & IN_PROGRESS (to dropoff)
            loc_accepted = await client.get(
                f"/api/v1/trips/{trip_id}/driver-location",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert loc_accepted.status_code == 200
            assert loc_accepted.json()["remaining_distance_meters"] == 0.0
            assert loc_accepted.json()["eta_seconds"] == 0

            start_res = await client.post(
                f"/api/v1/trips/{trip_id}/start",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert start_res.status_code == 200

            loc_in_prog = await client.get(
                f"/api/v1/trips/{trip_id}/driver-location",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert loc_in_prog.status_code == 200
            assert loc_in_prog.json()["remaining_distance_meters"] > 1000
            assert loc_in_prog.json()["eta_seconds"] > 60

            # Missing coordinates -> eta_seconds=None, remaining_distance_meters=None
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        delete(DriverLocation).where(
                            DriverLocation.driver_profile_id == driver_profile_id
                        )
                    )
            await delete_driver_location_from_redis(driver_profile_id)
            loc_missing = await client.get(
                f"/api/v1/trips/{trip_id}/driver-location",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert loc_missing.status_code == 200
            assert loc_missing.json()["source"] == "none"
            assert loc_missing.json()["eta_seconds"] is None
            assert loc_missing.json()["remaining_distance_meters"] is None

            # 6. Complete trip -> TripFare links fare_quote_id and TripRead exposes final_fare_paise
            comp_res = await client.post(
                f"/api/v1/trips/{trip_id}/complete",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert comp_res.status_code == 200
            assert comp_res.json()["final_fare_paise"] is not None

            fare_res = await client.get(
                f"/api/v1/trips/{trip_id}/fare",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert fare_res.status_code == 200
            assert fare_res.json()["fare_quote_id"] == quote_id

            # Active endpoints return null again after completion
            assert (
                await client.get(
                    "/api/v1/rides/active",
                    headers={"Authorization": f"Bearer {p1_tok}"},
                )
            ).json() is None
            assert (
                await client.get(
                    "/api/v1/trips/active",
                    headers={"Authorization": f"Bearer {p1_tok}"},
                )
            ).json() is None
            assert (
                await client.get(
                    "/api/v1/drivers/me/active-trip",
                    headers={"Authorization": f"Bearer {d1_tok}"},
                )
            ).json() is None

            # 7. Create a second ride and cancel its trip to test unsettled/cancelled history
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        DriverLocation(
                            driver_profile_id=driver_profile_id,
                            latitude=12.9716,
                            longitude=77.5946,
                            recorded_at=datetime.now(timezone.utc),
                        )
                    )
            r2_res = await client.post(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_address": "Brigade Road, Bengaluru",
                    "pickup_latitude": 12.9720,
                    "pickup_longitude": 77.5950,
                    "dropoff_address": "Indiranagar, Bengaluru",
                    "dropoff_latitude": 12.9784,
                    "dropoff_longitude": 77.6408,
                    "ride_type": "standard",
                    "passenger_count": 1,
                },
            )
            assert r2_res.status_code == 201
            r2_id = r2_res.json()["id"]
            d2_res = await client.post(
                f"/api/v1/rides/{r2_id}/dispatch",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert d2_res.status_code == 200
            t2_create = await client.post(
                f"/api/v1/trips/from-dispatch/{d2_res.json()['id']}",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert t2_create.status_code == 200
            t2_id = t2_create.json()["id"]
            t2_cancel = await client.post(
                f"/api/v1/trips/{t2_id}/cancel",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={"cancellation_reason": "Plans changed"},
            )
            assert t2_cancel.status_code == 200

            # Driver trip history includes BOTH completed and cancelled trips
            drv_hist = await client.get(
                "/api/v1/drivers/me/trips",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert drv_hist.status_code == 200
            drv_hist_json = drv_hist.json()
            assert drv_hist_json["total"] == 2
            assert {item["status"] for item in drv_hist_json["items"]} == {
                "completed",
                "cancelled",
            }

            # Status filter + pagination bounds
            drv_cancelled = await client.get(
                "/api/v1/drivers/me/trips?status=cancelled&limit=1&offset=0",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert drv_cancelled.status_code == 200
            assert drv_cancelled.json()["total"] == 1
            assert len(drv_cancelled.json()["items"]) == 1
            assert drv_cancelled.json()["items"][0]["id"] == t2_id

            assert (
                await client.get(
                    "/api/v1/drivers/me/trips?limit=101",
                    headers={"Authorization": f"Bearer {d1_tok}"},
                )
            ).status_code == 422
            assert (
                await client.get(
                    "/api/v1/trips?offset=-1",
                    headers={"Authorization": f"Bearer {p1_tok}"},
                )
            ).status_code == 422

            # Unified GET /trips scoping: p1 sees 2, p2 sees 0, admin sees >= 2
            p1_trips = await client.get(
                "/api/v1/trips",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert p1_trips.status_code == 200
            assert p1_trips.json()["total"] == 2

            p2_trips = await client.get(
                "/api/v1/trips",
                headers={"Authorization": f"Bearer {p2_tok}"},
            )
            assert p2_trips.status_code == 200
            assert p2_trips.json()["total"] == 0

            adm_trips = await client.get(
                "/api/v1/trips",
                headers={"Authorization": f"Bearer {a1_tok}"},
            )
            assert adm_trips.status_code == 200
            assert adm_trips.json()["total"] >= 2

            # 8. Abandoned unmatched overdue ride still expires normally
            r3_res = await client.post(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_address": "HSR Layout, Bengaluru",
                    "pickup_latitude": 12.9121,
                    "pickup_longitude": 77.6446,
                    "dropoff_address": "BTM Layout, Bengaluru",
                    "dropoff_latitude": 12.9166,
                    "dropoff_longitude": 77.6101,
                    "ride_type": "standard",
                    "passenger_count": 1,
                },
            )
            assert r3_res.status_code == 201
            r3_id = r3_res.json()["id"]
            async with async_session_factory() as session:
                async with session.begin():
                    past = datetime.now(timezone.utc)
                    await session.execute(
                        update(RideRequest)
                        .where(RideRequest.id == uuid.UUID(r3_id))
                        .values(
                            requested_at=past - timedelta(minutes=10),
                            expires_at=past - timedelta(minutes=5),
                        )
                    )
            r3_get = await client.get(
                f"/api/v1/rides/{r3_id}",
                headers={"Authorization": f"Bearer {p1_tok}"},
            )
            assert r3_get.status_code == 200
            assert r3_get.json()["status"] == "expired"
    finally:
        if driver_profile_id is not None:
            await delete_driver_location_from_redis(driver_profile_id)
        await _cleanup_users([p1_email, p2_email, d1_email, a1_email])


@pytest.mark.asyncio
async def test_m14c2_fare_quote_expiry_and_concurrent_reuse_rejected() -> None:
    p1_email = _email("m14c2_q1")
    p2_email = _email("m14c2_q2")
    p1_phone = f"+9194{uuid.uuid4().int % 100000000:08d}"
    p2_phone = f"+9193{uuid.uuid4().int % 100000000:08d}"

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            _, p1_tok = await _register_and_login(
                client, email=p1_email, password="pass-word-1", role="passenger"
            )
            _, p2_tok = await _register_and_login(
                client, email=p2_email, password="pass-word-1", role="passenger"
            )
            await _setup_passenger_profile(
                client, p1_tok, full_name="Quote Pax 1", phone_number=p1_phone
            )
            await _setup_passenger_profile(
                client, p2_tok, full_name="Quote Pax 2", phone_number=p2_phone
            )

            # Expired quote rejected (422)
            q_exp = await client.post(
                "/api/v1/fares/estimate",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_latitude": 12.9716,
                    "pickup_longitude": 77.5946,
                    "dropoff_latitude": 12.9352,
                    "dropoff_longitude": 77.6245,
                    "ride_type": "standard",
                },
            )
            assert q_exp.status_code == 201
            q_exp_id = q_exp.json()["id"]
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(FareQuote)
                        .where(FareQuote.id == uuid.UUID(q_exp_id))
                        .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
                    )
            r_exp = await client.post(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_address": "MG Road, Bengaluru",
                    "pickup_latitude": 12.9716,
                    "pickup_longitude": 77.5946,
                    "dropoff_address": "Koramangala, Bengaluru",
                    "dropoff_latitude": 12.9352,
                    "dropoff_longitude": 77.6245,
                    "ride_type": "standard",
                    "passenger_count": 1,
                    "fare_quote_id": q_exp_id,
                },
            )
            assert r_exp.status_code == 422

            # Concurrent reuse of same fare_quote_id: exactly one 201 and one 409
            q_conc = await client.post(
                "/api/v1/fares/estimate",
                headers={"Authorization": f"Bearer {p1_tok}"},
                json={
                    "pickup_latitude": 12.9716,
                    "pickup_longitude": 77.5946,
                    "dropoff_latitude": 12.9352,
                    "dropoff_longitude": 77.6245,
                    "ride_type": "standard",
                },
            )
            assert q_conc.status_code == 201
            q_conc_id = q_conc.json()["id"]

            payload = {
                "pickup_address": "MG Road, Bengaluru",
                "pickup_latitude": 12.9716,
                "pickup_longitude": 77.5946,
                "dropoff_address": "Koramangala, Bengaluru",
                "dropoff_latitude": 12.9352,
                "dropoff_longitude": 77.6245,
                "ride_type": "standard",
                "passenger_count": 1,
                "fare_quote_id": q_conc_id,
            }
            res_a, res_b = await asyncio.gather(
                client.post(
                    "/api/v1/rides",
                    headers={"Authorization": f"Bearer {p1_tok}"},
                    json=payload,
                ),
                client.post(
                    "/api/v1/rides",
                    headers={"Authorization": f"Bearer {p1_tok}"},
                    json=payload,
                ),
            )
            statuses = sorted([res_a.status_code, res_b.status_code])
            assert statuses == [201, 409], (res_a.text, res_b.text)
    finally:
        await _cleanup_users([p1_email, p2_email])


def test_driver_routes_registered_once() -> None:
    """Verify M14C driver routes are not registered multiple times in FastAPI."""
    target_paths = {
        ("/api/v1/drivers/me/active-trip", "GET"),
        ("/api/v1/drivers/me/trips", "GET"),
        ("/api/v1/drivers/me/offers", "GET"),
        ("/api/v1/drivers/me/location", "GET"),
        ("/api/v1/drivers/me/location", "PUT"),
    }
    counts: dict[tuple[str, str], int] = {key: 0 for key in target_paths}
    for route in app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None) or set()
        for method in methods:
            if (path, method) in counts:
                counts[(path, method)] += 1
    for key, count in counts.items():
        assert count == 1, f"Expected route {key} once, found {count}"


@pytest.mark.asyncio
async def test_driver_ws_location_ingest_emits_eta_and_remaining_distance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify DriverWsLocationService.ingest_frame includes eta_seconds and remaining_distance_meters."""
    from app.modules.drivers.schemas import DriverLocationUpdate
    from app.modules.tracking import service as tracking_service_mod
    from app.modules.tracking.service import DriverWsLocationService

    p_email = f"m14c61-pax-{uuid.uuid4().hex[:8]}@test.com"
    d_email = f"m14c61-drv-{uuid.uuid4().hex[:8]}@test.com"
    captured_events: list[dict] = []

    async def _capture_publish(trip_id, event):
        captured_events.append(event)
        return True

    monkeypatch.setattr(tracking_service_mod, "publish_trip_event", _capture_publish)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            _, p_tok = await _register_and_login(
                client,
                email=p_email,
                password="StrongPassword123!",
                role="passenger",
            )
            await _setup_passenger_profile(
                client,
                p_tok,
                full_name="Pax Eta",
                phone_number="+919876540001",
            )
            d_uid, d_tok = await _register_and_login(
                client,
                email=d_email,
                password="StrongPassword123!",
                role="driver",
            )
            await _setup_approved_online_driver(
                uuid.UUID(d_uid),
                full_name="Drv Eta",
                phone_number="+919876540002",
                license_number=f"KA01-{uuid.uuid4().hex[:6]}",
                license_plate=f"KA01AB{uuid.uuid4().hex[:4].upper()}",
                lat=12.9716,
                lon=77.5946,
            )
            ride_res = await client.post(
                "/api/v1/rides",
                headers={"Authorization": f"Bearer {p_tok}"},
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
            assert ride_res.status_code == 201
            ride_id = ride_res.json()["id"]

            dsp_res = await client.post(
                f"/api/v1/rides/{ride_id}/dispatch",
                headers={"Authorization": f"Bearer {p_tok}"},
                json={},
            )
            assert dsp_res.status_code == 200
            dsp_id = dsp_res.json()["id"]

            acc_res = await client.post(
                f"/api/v1/dispatch/{dsp_id}/accept",
                headers={"Authorization": f"Bearer {d_tok}"},
            )
            assert acc_res.status_code == 200
            trip_data = acc_res.json()

            async with async_session_factory() as session:
                svc = DriverWsLocationService(session)
                ack, _ = await svc.ingest_frame(
                    user_id=uuid.UUID(d_uid),
                    driver_profile_id=uuid.UUID(trip_data["driver_profile_id"]),
                    payload=DriverLocationUpdate(
                        latitude=12.97165,
                        longitude=77.59465,
                        accuracy_meters=5.0,
                        speed_mps=8.0,
                        heading_deg=180.0,
                    ),
                    last_db_sync_at=None,
                )
            assert ack["type"] == "ack"
            assert ack["live_broadcast_sent"] is True
            assert len(captured_events) == 1
            ev = captured_events[0]
            assert ev["type"] == "location_update"
            assert isinstance(ev["eta_seconds"], int) and ev["eta_seconds"] > 0
            assert (
                isinstance(ev["remaining_distance_meters"], float)
                and ev["remaining_distance_meters"] > 0
            )
    finally:
        await _cleanup_users([p_email, d_email])
