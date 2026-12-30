"""
RideFlow — Milestone 18B.3 Tests:
Server-Side Ride Search & Filtering (`API-008`) on `GET /api/v1/rides`
"""

from datetime import datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.database.session import async_session_factory
from app.main import app
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.users.models import User


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _register_and_login(
    client: AsyncClient, *, prefix: str, role: str = "passenger"
) -> tuple[str, User, dict]:
    email = _email(prefix)
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "secret123", "role": role},
    )
    assert reg.status_code == 201, reg.text
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "secret123"},
    )
    assert login.status_code == 200, login.text
    async with async_session_factory() as session:
        user = (
            await session.execute(select(User).where(User.email == email))
        ).scalar_one()
    return email, user, login.json()


async def _cleanup_users(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


@pytest.mark.asyncio
async def test_ride_search_filters_pagination_validation_and_ownership():
    emails: list[str] = []
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            pax1_email, pax1, pax1_tokens = await _register_and_login(
                client, prefix="m18b3_p1"
            )
            pax2_email, pax2, pax2_tokens = await _register_and_login(
                client, prefix="m18b3_p2"
            )
            drv_email, _, drv_tokens = await _register_and_login(
                client, prefix="m18b3_drv", role="driver"
            )
            emails.extend([pax1_email, pax2_email, drv_email])

            now = datetime.now(timezone.utc)
            day1 = now - timedelta(days=5)
            day2 = now - timedelta(days=2)
            day3 = now - timedelta(hours=4)

            async with async_session_factory() as session:
                async with session.begin():
                    r1 = RideRequest(
                        passenger_id=pax1.id,
                        pickup_address="Indiranagar 100ft Road, Bengaluru",
                        pickup_latitude=12.9784,
                        pickup_longitude=77.6408,
                        pickup_location=make_wgs84_point(77.6408, 12.9784),
                        dropoff_address="MG Road Metro, Bengaluru",
                        dropoff_latitude=12.9756,
                        dropoff_longitude=77.6066,
                        dropoff_location=make_wgs84_point(77.6066, 12.9756),
                        ride_type=RideType.STANDARD,
                        passenger_count=1,
                        status=RideRequestStatus.COMPLETED,
                        requested_at=day1,
                        expires_at=day1 + timedelta(minutes=15),
                        created_at=day1,
                    )
                    r2 = RideRequest(
                        passenger_id=pax1.id,
                        pickup_address="Koramangala 4th Block, Bengaluru",
                        pickup_latitude=12.9352,
                        pickup_longitude=77.6245,
                        pickup_location=make_wgs84_point(77.6245, 12.9352),
                        dropoff_address="Kempegowda International Airport",
                        dropoff_latitude=13.1986,
                        dropoff_longitude=77.7066,
                        dropoff_location=make_wgs84_point(77.7066, 13.1986),
                        ride_type=RideType.PREMIUM,
                        passenger_count=2,
                        status=RideRequestStatus.CANCELLED,
                        requested_at=day2,
                        expires_at=day2 + timedelta(minutes=15),
                        cancelled_at=day2 + timedelta(minutes=2),
                        created_at=day2,
                    )
                    r3 = RideRequest(
                        passenger_id=pax1.id,
                        pickup_address="Whitefield ITPL, Bengaluru",
                        pickup_latitude=12.9855,
                        pickup_longitude=77.7364,
                        pickup_location=make_wgs84_point(77.7364, 12.9855),
                        dropoff_address="Indiranagar Metro Station",
                        dropoff_latitude=12.9784,
                        dropoff_longitude=77.6408,
                        dropoff_location=make_wgs84_point(77.6408, 12.9784),
                        ride_type=RideType.XL,
                        passenger_count=5,
                        status=RideRequestStatus.COMPLETED,
                        requested_at=day3,
                        expires_at=day3 + timedelta(minutes=15),
                        created_at=day3,
                    )
                    # Owned by pax2 - must never leak to pax1
                    r_other = RideRequest(
                        passenger_id=pax2.id,
                        pickup_address="Indiranagar Private Ride",
                        pickup_latitude=12.9784,
                        pickup_longitude=77.6408,
                        pickup_location=make_wgs84_point(77.6408, 12.9784),
                        dropoff_address="Koramangala Private",
                        dropoff_latitude=12.9352,
                        dropoff_longitude=77.6245,
                        dropoff_location=make_wgs84_point(77.6245, 12.9352),
                        ride_type=RideType.STANDARD,
                        passenger_count=1,
                        status=RideRequestStatus.COMPLETED,
                        requested_at=day3,
                        expires_at=day3 + timedelta(minutes=15),
                        created_at=day3,
                    )
                    session.add_all([r1, r2, r3, r_other])
                    await session.flush()
                    r1_id, r2_id, r3_id = r1.id, r2.id, r3.id

            # 1. Existing unfiltered listing works and is strictly scoped to pax1
            all_res = await client.get("/api/v1/rides", headers=_headers(pax1_tokens))
            assert all_res.status_code == 200
            assert all_res.json()["total"] == 3
            assert [r["id"] for r in all_res.json()["items"]] == [
                str(r3_id),
                str(r2_id),
                str(r1_id),
            ]

            # 2. Case-insensitive search across pickup + drop-off (`indiranagar` matches r3 dropoff & r1 pickup, NOT pax2)
            q_res = await client.get(
                "/api/v1/rides",
                params={"q": "iNdIrAnAgAr"},
                headers=_headers(pax1_tokens),
            )
            assert q_res.status_code == 200
            assert q_res.json()["total"] == 2
            assert [r["id"] for r in q_res.json()["items"]] == [str(r3_id), str(r1_id)]

            # 3. Search by drop-off only (`airport` -> r2)
            drop_res = await client.get(
                "/api/v1/rides",
                params={"q": "airport"},
                headers=_headers(pax1_tokens),
            )
            assert drop_res.status_code == 200
            assert drop_res.json()["total"] == 1
            assert drop_res.json()["items"][0]["id"] == str(r2_id)

            # 4. Ride type filter
            xl_res = await client.get(
                "/api/v1/rides",
                params={"ride_type": "xl"},
                headers=_headers(pax1_tokens),
            )
            assert xl_res.status_code == 200
            assert xl_res.json()["total"] == 1
            assert xl_res.json()["items"][0]["id"] == str(r3_id)

            # 5. Date-range filter (day2 window -> r2)
            dr_res = await client.get(
                "/api/v1/rides",
                params={
                    "created_from": (day2 - timedelta(hours=1)).isoformat(),
                    "created_to": (day2 + timedelta(hours=1)).isoformat(),
                },
                headers=_headers(pax1_tokens),
            )
            assert dr_res.status_code == 200
            assert dr_res.json()["total"] == 1
            assert dr_res.json()["items"][0]["id"] == str(r2_id)

            # 6. Combined filters + pagination (`q=indiranagar` + `status=completed` + `limit=1&offset=1`)
            comb_res = await client.get(
                "/api/v1/rides",
                params={
                    "q": "indiranagar",
                    "status": "completed",
                    "limit": 1,
                    "offset": 1,
                },
                headers=_headers(pax1_tokens),
            )
            assert comb_res.status_code == 200
            assert comb_res.json()["total"] == 2
            assert len(comb_res.json()["items"]) == 1
            assert comb_res.json()["items"][0]["id"] == str(r1_id)

            # 7. Whitespace-only q behaves like unfiltered
            empty_q = await client.get(
                "/api/v1/rides",
                params={"q": "   "},
                headers=_headers(pax1_tokens),
            )
            assert empty_q.status_code == 200
            assert empty_q.json()["total"] == 3

            # 8. Wildcard characters escaped safely (literal `%` matches 0 rides)
            pct_res = await client.get(
                "/api/v1/rides",
                params={"q": "%"},
                headers=_headers(pax1_tokens),
            )
            assert pct_res.status_code == 200
            assert pct_res.json()["total"] == 0

            # 9. Invalid date range (`created_from > created_to`) & q > 100 chars -> 422
            bad_date = await client.get(
                "/api/v1/rides",
                params={
                    "created_from": now.isoformat(),
                    "created_to": day1.isoformat(),
                },
                headers=_headers(pax1_tokens),
            )
            assert bad_date.status_code == 422

            long_q = await client.get(
                "/api/v1/rides",
                params={"q": "a" * 101},
                headers=_headers(pax1_tokens),
            )
            assert long_q.status_code == 422

            # 10. Non-passenger role rejected with 403
            drv_res = await client.get("/api/v1/rides", headers=_headers(drv_tokens))
            assert drv_res.status_code == 403
    finally:
        await _cleanup_users(emails)
