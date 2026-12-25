"""
RideFlow — M15.2 Global Admin Operations Lists Tests

Covers:
- API-040: GET /api/v1/admin/rides
- API-041: GET /api/v1/admin/trips
- API-042: GET /api/v1/admin/dispatches
- RBAC (401/403/200), filters, search (`q`), date range validation (422),
  pagination bounds, deterministic ordering `(created_at DESC, id DESC)`,
  accurate `total`, empty results, TripFare / RideDispatchAttempt hydration,
  and strict PII absence.
"""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.security import create_access_token
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import (
    DispatchAttemptOutcome,
    DispatchStatus,
    RideDispatch,
    RideDispatchAttempt,
)
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import PassengerProfile, User, UserRole


PII_FORBIDDEN_KEYS = {
    "email",
    "phone",
    "phone_number",
    "emergency_contact_name",
    "emergency_contact_phone",
    "pickup_notes",
    "pickup_latitude",
    "pickup_longitude",
    "dropoff_latitude",
    "dropoff_longitude",
    "hashed_password",
}


def _auth_header(user_id: uuid.UUID, role: UserRole) -> dict[str, str]:
    token = create_access_token(
        user_id=user_id,
        role=role.value,
        token_version=1,
    )
    return {"Authorization": f"Bearer {token}"}


async def _seed_fixtures() -> dict[str, object]:
    """Create isolated M15.2 test users, rides, dispatches, attempts, trips, and fares."""
    now = datetime.now(timezone.utc)
    admin_id = uuid.uuid4()
    passenger1_id = uuid.uuid4()
    passenger2_id = uuid.uuid4()
    driver_user_id = uuid.uuid4()
    driver_profile_id = uuid.uuid4()
    driver2_user_id = uuid.uuid4()
    driver2_profile_id = uuid.uuid4()

    ride1_id = uuid.uuid4()
    ride2_id = uuid.uuid4()
    ride3_id = uuid.uuid4()

    dispatch1_id = uuid.uuid4()
    dispatch2_id = uuid.uuid4()

    attempt1_id = uuid.uuid4()
    attempt2_id = uuid.uuid4()
    attempt3_id = uuid.uuid4()

    trip1_id = uuid.uuid4()
    trip2_id = uuid.uuid4()
    trip_fare_id = uuid.uuid4()

    unique_tag = uuid.uuid4().hex[:8]

    async with async_session_factory() as session:
        async with session.begin():
            session.add_all(
                [
                    User(
                        id=admin_id,
                        email=f"m152-admin-{unique_tag}@example.com",
                        hashed_password="argon2id$dummy$hash$for$test",
                        role=UserRole.ADMIN,
                        is_active=True,
                        token_version=1,
                    ),
                    User(
                        id=passenger1_id,
                        email=f"m152-p1-{unique_tag}@example.com",
                        hashed_password="argon2id$dummy$hash$for$test",
                        role=UserRole.PASSENGER,
                        full_name="Aarav M152",
                        is_active=True,
                        token_version=1,
                    ),
                    User(
                        id=passenger2_id,
                        email=f"m152-p2-{unique_tag}@example.com",
                        hashed_password="argon2id$dummy$hash$for$test",
                        role=UserRole.PASSENGER,
                        full_name="Meera M152",
                        is_active=True,
                        token_version=1,
                    ),
                    User(
                        id=driver_user_id,
                        email=f"m152-d1-{unique_tag}@example.com",
                        hashed_password="argon2id$dummy$hash$for$test",
                        role=UserRole.DRIVER,
                        full_name="Vikram Driver M152",
                        is_active=True,
                        token_version=1,
                    ),
                    User(
                        id=driver2_user_id,
                        email=f"m152-d2-{unique_tag}@example.com",
                        hashed_password="argon2id$dummy$hash$for$test",
                        role=UserRole.DRIVER,
                        full_name="Karan Driver2 M152",
                        is_active=True,
                        token_version=1,
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    PassengerProfile(
                        user_id=passenger1_id,
                        full_name=f"Aarav Profile {unique_tag}",
                        phone_number=f"+919900{uuid.uuid4().int % 1000000:06d}",
                        emergency_contact_name="Secret Contact 1",
                        emergency_contact_phone="+919900000001",
                    ),
                    PassengerProfile(
                        user_id=passenger2_id,
                        full_name=f"Meera Profile {unique_tag}",
                        phone_number=f"+919901{uuid.uuid4().int % 1000000:06d}",
                        emergency_contact_name="Secret Contact 2",
                        emergency_contact_phone="+919900000002",
                    ),
                    DriverProfile(
                        id=driver_profile_id,
                        user_id=driver_user_id,
                        full_name=f"Vikram Driver {unique_tag}",
                        phone_number=f"+919902{uuid.uuid4().int % 1000000:06d}",
                        license_number=f"DL-{unique_tag.upper()}",
                        city="Bengaluru",
                        approval_status=DriverApprovalStatus.APPROVED,
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    ),
                    DriverProfile(
                        id=driver2_profile_id,
                        user_id=driver2_user_id,
                        full_name=f"Karan Driver2 {unique_tag}",
                        phone_number=f"+919903{uuid.uuid4().int % 1000000:06d}",
                        license_number=f"DL2-{unique_tag.upper()}",
                        city="Bengaluru",
                        approval_status=DriverApprovalStatus.APPROVED,
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    ),
                ]
            )
            await session.flush()

            # Three rides with staggered timestamps so ordering is deterministic
            t_old = now - timedelta(hours=3)
            t_mid = now - timedelta(hours=2)
            t_new = now - timedelta(hours=1)

            session.add_all(
                [
                    RideRequest(
                        id=ride1_id,
                        passenger_id=passenger1_id,
                        pickup_address=f"MG Road Gate {unique_tag}",
                        dropoff_address="Indiranagar 100ft Road",
                        pickup_latitude=12.9756,
                        pickup_longitude=77.6066,
                        dropoff_latitude=12.9784,
                        dropoff_longitude=77.6408,
                        pickup_location=make_wgs84_point(12.9756, 77.6066),
                        dropoff_location=make_wgs84_point(12.9784, 77.6408),
                        ride_type=RideType.STANDARD,
                        passenger_count=1,
                        status=RideRequestStatus.COMPLETED,
                        requested_at=t_old,
                        expires_at=t_old + timedelta(minutes=15),
                        created_at=t_old,
                    ),
                    RideRequest(
                        id=ride2_id,
                        passenger_id=passenger2_id,
                        pickup_address=f"Koramangala Forum {unique_tag}",
                        dropoff_address="Whitefield ITPL",
                        pickup_latitude=12.9345,
                        pickup_longitude=77.6112,
                        dropoff_latitude=12.9850,
                        dropoff_longitude=77.7366,
                        pickup_location=make_wgs84_point(12.9345, 77.6112),
                        dropoff_location=make_wgs84_point(12.9850, 77.7366),
                        ride_type=RideType.PREMIUM,
                        passenger_count=2,
                        status=RideRequestStatus.REQUESTED,
                        requested_at=t_mid,
                        expires_at=t_mid + timedelta(minutes=15),
                        created_at=t_mid,
                    ),
                    RideRequest(
                        id=ride3_id,
                        passenger_id=passenger1_id,
                        pickup_address=f"HSR Layout Sector 2 {unique_tag}",
                        dropoff_address="Electronic City Phase 1",
                        pickup_latitude=12.9121,
                        pickup_longitude=77.6446,
                        dropoff_latitude=12.8452,
                        dropoff_longitude=77.6602,
                        pickup_location=make_wgs84_point(12.9121, 77.6446),
                        dropoff_location=make_wgs84_point(12.8452, 77.6602),
                        ride_type=RideType.XL,
                        passenger_count=4,
                        status=RideRequestStatus.CANCELLED,
                        requested_at=t_new,
                        expires_at=t_new + timedelta(minutes=15),
                        cancelled_at=t_new + timedelta(minutes=2),
                        created_at=t_new,
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    RideDispatch(
                        id=dispatch1_id,
                        ride_request_id=ride1_id,
                        driver_profile_id=driver_profile_id,
                        status=DispatchStatus.COMPLETED,
                        candidate_distance=1420.5,
                        assigned_at=t_old + timedelta(seconds=10),
                        offer_expires_at=t_old + timedelta(seconds=40),
                        created_at=t_old,
                    ),
                    RideDispatch(
                        id=dispatch2_id,
                        ride_request_id=ride2_id,
                        driver_profile_id=driver_profile_id,
                        status=DispatchStatus.SEARCHING,
                        candidate_distance=850.0,
                        assigned_at=t_mid + timedelta(seconds=5),
                        offer_expires_at=t_mid + timedelta(seconds=35),
                        created_at=t_mid,
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    RideDispatchAttempt(
                        id=attempt1_id,
                        dispatch_id=dispatch1_id,
                        ride_request_id=ride1_id,
                        driver_profile_id=driver2_profile_id,
                        attempt_number=1,
                        outcome=DispatchAttemptOutcome.DECLINED,
                        offered_at=t_old,
                        expires_at=t_old + timedelta(seconds=30),
                        responded_at=t_old + timedelta(seconds=5),
                    ),
                    RideDispatchAttempt(
                        id=attempt2_id,
                        dispatch_id=dispatch1_id,
                        ride_request_id=ride1_id,
                        driver_profile_id=driver_profile_id,
                        attempt_number=2,
                        outcome=DispatchAttemptOutcome.ACCEPTED,
                        offered_at=t_old + timedelta(seconds=6),
                        expires_at=t_old + timedelta(seconds=36),
                        responded_at=t_old + timedelta(seconds=10),
                    ),
                    RideDispatchAttempt(
                        id=attempt3_id,
                        dispatch_id=dispatch2_id,
                        ride_request_id=ride2_id,
                        driver_profile_id=driver_profile_id,
                        attempt_number=1,
                        outcome=DispatchAttemptOutcome.OFFERED,
                        offered_at=t_mid,
                        expires_at=t_mid + timedelta(seconds=30),
                    ),
                ]
            )
            await session.flush()

            session.add_all(
                [
                    Trip(
                        id=trip1_id,
                        ride_request_id=ride1_id,
                        dispatch_id=dispatch1_id,
                        passenger_id=passenger1_id,
                        driver_profile_id=driver_profile_id,
                        status=TripStatus.COMPLETED,
                        accepted_at=t_old + timedelta(seconds=10),
                        started_at=t_old + timedelta(minutes=3),
                        completed_at=t_old + timedelta(minutes=25),
                        created_at=t_old,
                    ),
                    Trip(
                        id=trip2_id,
                        ride_request_id=ride2_id,
                        dispatch_id=dispatch2_id,
                        passenger_id=passenger2_id,
                        driver_profile_id=driver_profile_id,
                        status=TripStatus.ACCEPTED,
                        accepted_at=t_mid + timedelta(seconds=15),
                        created_at=t_mid,
                    ),
                ]
            )
            await session.flush()

            session.add(
                TripFare(
                    id=trip_fare_id,
                    trip_id=trip1_id,
                    ride_type=RideType.STANDARD,
                    currency="INR",
                    distance_source="pickup_dropoff_fallback",
                    waypoint_count=0,
                    actual_distance_meters=4500.0,
                    actual_duration_seconds=1320,
                    base_fare_paise=5000,
                    distance_fare_paise=9000,
                    time_fare_paise=2200,
                    platform_fee_paise=1000,
                    total_amount_paise=17200,
                    surge_multiplier=Decimal("1.00"),
                    pricing_snapshot={"currency": "INR", "base_fare_paise": 5000},
                    finalized_at=t_old + timedelta(minutes=25),
                )
            )

    return {
        "unique_tag": unique_tag,
        "admin_id": admin_id,
        "passenger1_id": passenger1_id,
        "passenger2_id": passenger2_id,
        "driver_user_id": driver_user_id,
        "driver_profile_id": driver_profile_id,
        "driver2_user_id": driver2_user_id,
        "driver2_profile_id": driver2_profile_id,
        "ride1_id": ride1_id,
        "ride2_id": ride2_id,
        "ride3_id": ride3_id,
        "dispatch1_id": dispatch1_id,
        "dispatch2_id": dispatch2_id,
        "trip1_id": trip1_id,
        "trip2_id": trip2_id,
        "t_old": t_old,
        "t_mid": t_mid,
        "t_new": t_new,
    }


async def _cleanup_fixtures(fx: dict[str, object]) -> None:
    ride_ids = [fx["ride1_id"], fx["ride2_id"], fx["ride3_id"]]
    dispatch_ids = [fx["dispatch1_id"], fx["dispatch2_id"]]
    trip_ids = [fx["trip1_id"], fx["trip2_id"]]
    user_ids = [
        fx["admin_id"],
        fx["passenger1_id"],
        fx["passenger2_id"],
        fx["driver_user_id"],
        fx["driver2_user_id"],
    ]

    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(TripFare).where(TripFare.trip_id.in_(trip_ids)))
            await session.execute(delete(Trip).where(Trip.id.in_(trip_ids)))
            await session.execute(
                delete(RideDispatchAttempt).where(
                    RideDispatchAttempt.dispatch_id.in_(dispatch_ids)
                )
            )
            await session.execute(
                delete(RideDispatch).where(RideDispatch.id.in_(dispatch_ids))
            )
            await session.execute(delete(RideRequest).where(RideRequest.id.in_(ride_ids)))
            await session.execute(
                delete(DriverProfile).where(
                    DriverProfile.id.in_(
                        [fx["driver_profile_id"], fx["driver2_profile_id"]]
                    )
                )
            )
            await session.execute(
                delete(PassengerProfile).where(PassengerProfile.user_id.in_(user_ids))
            )
            await session.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.mark.asyncio
async def test_m15_2_operations_lists_rbac_and_validation() -> None:
    fx = await _seed_fixtures()
    try:
        admin_headers = _auth_header(fx["admin_id"], UserRole.ADMIN)
        passenger_headers = _auth_header(fx["passenger1_id"], UserRole.PASSENGER)
        driver_headers = _auth_header(fx["driver_user_id"], UserRole.DRIVER)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            for endpoint in (
                "/api/v1/admin/rides",
                "/api/v1/admin/trips",
                "/api/v1/admin/dispatches",
            ):
                unauth = await client.get(endpoint)
                assert unauth.status_code == 401, f"{endpoint}: {unauth.text}"

                p_res = await client.get(endpoint, headers=passenger_headers)
                assert p_res.status_code == 403, f"{endpoint}: {p_res.text}"

                d_res = await client.get(endpoint, headers=driver_headers)
                assert d_res.status_code == 403, f"{endpoint}: {d_res.text}"

                a_res = await client.get(endpoint, headers=admin_headers)
                assert a_res.status_code == 200, f"{endpoint}: {a_res.text}"

                # Pagination validation bounds
                bad_limit_low = await client.get(
                    f"{endpoint}?limit=0", headers=admin_headers
                )
                assert bad_limit_low.status_code == 422

                bad_limit_high = await client.get(
                    f"{endpoint}?limit=101", headers=admin_headers
                )
                assert bad_limit_high.status_code == 422

                bad_offset = await client.get(
                    f"{endpoint}?offset=-1", headers=admin_headers
                )
                assert bad_offset.status_code == 422

                # Inverted created_from > created_to -> 422
                inverted = await client.get(
                    endpoint,
                    params={
                        "created_from": "2026-05-10T00:00:00Z",
                        "created_to": "2026-05-01T00:00:00Z",
                    },
                    headers=admin_headers,
                )
                assert inverted.status_code == 422, inverted.text
    finally:
        await _cleanup_fixtures(fx)


@pytest.mark.asyncio
async def test_m15_2_admin_rides_list_filters_hydration_ordering_and_privacy() -> None:
    fx = await _seed_fixtures()
    tag = str(fx["unique_tag"])
    try:
        admin_headers = _auth_header(fx["admin_id"], UserRole.ADMIN)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Search by unique tag isolates our 3 seeded rides deterministically
            res_all = await client.get(
                "/api/v1/admin/rides",
                params={"q": tag, "limit": 20, "offset": 0},
                headers=admin_headers,
            )
            assert res_all.status_code == 200, res_all.text
            body_all = res_all.json()
            assert body_all["total"] == 3
            assert body_all["limit"] == 20
            assert body_all["offset"] == 0
            assert [item["id"] for item in body_all["items"]] == [
                str(fx["ride3_id"]),
                str(fx["ride2_id"]),
                str(fx["ride1_id"]),
            ]

            # Verify trip_id / dispatch_id hydration and strict PII absence
            by_id = {item["id"]: item for item in body_all["items"]}
            r1 = by_id[str(fx["ride1_id"])]
            assert r1["trip_id"] == str(fx["trip1_id"])
            assert r1["dispatch_id"] == str(fx["dispatch1_id"])
            assert r1["passenger_display_name"] == f"Aarav Profile {tag}"
            assert by_id[str(fx["ride3_id"])]["trip_id"] is None
            assert by_id[str(fx["ride3_id"])]["dispatch_id"] is None

            for item in body_all["items"]:
                assert PII_FORBIDDEN_KEYS.isdisjoint(item.keys())

            # Pagination slice
            res_page = await client.get(
                "/api/v1/admin/rides",
                params={"q": tag, "limit": 2, "offset": 1},
                headers=admin_headers,
            )
            assert res_page.status_code == 200
            page_body = res_page.json()
            assert page_body["total"] == 3
            assert [item["id"] for item in page_body["items"]] == [
                str(fx["ride2_id"]),
                str(fx["ride1_id"]),
            ]

            # Filter by status, ride_type, passenger_id, and date window
            res_filtered = await client.get(
                "/api/v1/admin/rides",
                params={
                    "q": tag,
                    "status": "requested",
                    "ride_type": "premium",
                    "passenger_id": str(fx["passenger2_id"]),
                    "created_from": (fx["t_mid"] - timedelta(minutes=5)).isoformat(),
                    "created_to": (fx["t_mid"] + timedelta(minutes=5)).isoformat(),
                },
                headers=admin_headers,
            )
            assert res_filtered.status_code == 200
            filtered_body = res_filtered.json()
            assert filtered_body["total"] == 1
            assert filtered_body["items"][0]["id"] == str(fx["ride2_id"])

            # Empty result
            res_empty = await client.get(
                "/api/v1/admin/rides",
                params={"q": f"nonexistent-{tag}-zzz"},
                headers=admin_headers,
            )
            assert res_empty.status_code == 200
            assert res_empty.json()["total"] == 0
            assert res_empty.json()["items"] == []
    finally:
        await _cleanup_fixtures(fx)


@pytest.mark.asyncio
async def test_m15_2_admin_trips_list_filters_fare_hydration_and_privacy() -> None:
    fx = await _seed_fixtures()
    tag = str(fx["unique_tag"])
    try:
        admin_headers = _auth_header(fx["admin_id"], UserRole.ADMIN)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res_all = await client.get(
                "/api/v1/admin/trips",
                params={"q": tag, "limit": 20, "offset": 0},
                headers=admin_headers,
            )
            assert res_all.status_code == 200, res_all.text
            body_all = res_all.json()
            assert body_all["total"] == 2
            assert [item["id"] for item in body_all["items"]] == [
                str(fx["trip2_id"]),
                str(fx["trip1_id"]),
            ]

            by_id = {item["id"]: item for item in body_all["items"]}
            t1 = by_id[str(fx["trip1_id"])]
            assert t1["total_amount_paise"] == 17200
            assert t1["passenger_display_name"] == f"Aarav Profile {tag}"
            assert t1["driver_display_name"] == f"Vikram Driver {tag}"
            assert t1["pickup_address"] == f"MG Road Gate {tag}"
            assert by_id[str(fx["trip2_id"])]["total_amount_paise"] is None

            for item in body_all["items"]:
                assert PII_FORBIDDEN_KEYS.isdisjoint(item.keys())

            # Filter by status + driver_profile_id + passenger_id
            res_filtered = await client.get(
                "/api/v1/admin/trips",
                params={
                    "status": "completed",
                    "driver_profile_id": str(fx["driver_profile_id"]),
                    "passenger_id": str(fx["passenger1_id"]),
                },
                headers=admin_headers,
            )
            assert res_filtered.status_code == 200
            filtered = res_filtered.json()
            assert filtered["total"] == 1
            assert filtered["items"][0]["id"] == str(fx["trip1_id"])

            # Empty result
            res_empty = await client.get(
                "/api/v1/admin/trips",
                params={"q": f"no-trip-{tag}"},
                headers=admin_headers,
            )
            assert res_empty.status_code == 200
            assert res_empty.json()["total"] == 0
            assert res_empty.json()["items"] == []
    finally:
        await _cleanup_fixtures(fx)


@pytest.mark.asyncio
async def test_m15_2_admin_dispatches_list_filters_attempt_hydration_and_privacy() -> None:
    fx = await _seed_fixtures()
    tag = str(fx["unique_tag"])
    try:
        admin_headers = _auth_header(fx["admin_id"], UserRole.ADMIN)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Filter by driver_profile_id isolates our 2 dispatches
            res_all = await client.get(
                "/api/v1/admin/dispatches",
                params={
                    "driver_profile_id": str(fx["driver_profile_id"]),
                    "limit": 20,
                    "offset": 0,
                },
                headers=admin_headers,
            )
            assert res_all.status_code == 200, res_all.text
            body_all = res_all.json()
            assert body_all["total"] == 2
            assert [item["id"] for item in body_all["items"]] == [
                str(fx["dispatch2_id"]),
                str(fx["dispatch1_id"]),
            ]

            by_id = {item["id"]: item for item in body_all["items"]}
            d1 = by_id[str(fx["dispatch1_id"])]
            assert d1["attempt_count"] == 2
            assert d1["latest_attempt_number"] == 2
            assert d1["driver_display_name"] == f"Vikram Driver {tag}"
            assert d1["candidate_distance"] == pytest.approx(1420.5)

            d2 = by_id[str(fx["dispatch2_id"])]
            assert d2["attempt_count"] == 1
            assert d2["latest_attempt_number"] == 1

            for item in body_all["items"]:
                assert PII_FORBIDDEN_KEYS.isdisjoint(item.keys())

            # Filter by status + ride_request_id
            res_filtered = await client.get(
                "/api/v1/admin/dispatches",
                params={
                    "status": "searching",
                    "ride_request_id": str(fx["ride2_id"]),
                },
                headers=admin_headers,
            )
            assert res_filtered.status_code == 200
            filtered = res_filtered.json()
            assert filtered["total"] == 1
            assert filtered["items"][0]["id"] == str(fx["dispatch2_id"])

            # Empty result
            res_empty = await client.get(
                "/api/v1/admin/dispatches",
                params={"ride_request_id": str(uuid.uuid4())},
                headers=admin_headers,
            )
            assert res_empty.status_code == 200
            assert res_empty.json()["total"] == 0
            assert res_empty.json()["items"] == []
    finally:
        await _cleanup_fixtures(fx)
