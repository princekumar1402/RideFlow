"""
RideFlow — Milestone 6 Phase 2 Tests: Ride Booking APIs, Lifecycle & Deactivation

Covers:
1. Authentication & RBAC across all 4 `/api/v1/rides` endpoints.
2. Ride creation prerequisites (PassengerProfile + valid E.164 phone), schema
   validation (addresses, coordinates, NaN/Inf, bools, capacity boundaries), PostGIS
   ST_Distance checks (25m min, configurable 200km max), spatial coordinate order,
   duplicate active ride guards, lazy expiration unblock, and concurrent creation.
3. Listing & detail retrieval: ownership scoping, status filter, pagination,
   sorting, empty result, lazy expiration updates, and cross-passenger 404 IDOR check.
4. Cancellation: with/without reason, empty body & {}, already cancelled/expired 409,
   durable EXPIRED commit prior to 409 conflict, concurrent cancellation, and rollback.
5. Account deactivation integration: cancels active REQUESTED ride atomically, keeps
   token revocation & driver offline intact, and concurrent booking vs deactivation race.

Isolation Strategy:
Uses per-test `@rideflow.example.com` emails and deletes created users in `finally`
(cascading cleanly to `passenger_profiles`, `ride_requests`, and `refresh_tokens`).
"""

import asyncio
from datetime import datetime, timedelta, timezone
import math
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select, text

from app.core.config import settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.auth.models import RefreshToken
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.rides.models import RideRequest, RideRequestStatus, RideType
from app.modules.rides.schemas import RideRequestCreate
from app.modules.rides.service import RideService
from app.modules.users.models import PassengerProfile, User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "secret123",
    role: str = "passenger",
) -> tuple[dict, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert reg.status_code == 201, reg.text
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return login.json(), email


async def _setup_passenger_with_profile(
    client: AsyncClient,
    prefix: str = "pax_ride",
    *,
    with_phone: bool = True,
) -> tuple[dict, str]:
    tokens, email = await _register_and_login(
        client, email=_email(prefix), role="passenger"
    )
    profile_payload: dict = {"full_name": f"Rider {prefix}"}
    if with_phone:
        profile_payload["phone_number"] = _phone()
    r_prof = await client.put(
        "/api/v1/users/me/passenger-profile",
        json=profile_payload,
        headers=_headers(tokens),
    )
    assert r_prof.status_code in (200, 201), r_prof.text
    return tokens, email


def _ride_payload(**overrides) -> dict:
    # ~1523m apart in San Francisco
    data = {
        "pickup_address": "123 Market St, San Francisco",
        "pickup_latitude": 37.7749,
        "pickup_longitude": -122.4194,
        "dropoff_address": "456 Mission St, San Francisco",
        "dropoff_latitude": 37.7858,
        "dropoff_longitude": -122.4089,
        "ride_type": "standard",
        "passenger_count": 1,
    }
    data.update(overrides)
    return data


async def _force_ride_expired_deadline_in_db(ride_id: uuid.UUID | str) -> None:
    rid = uuid.UUID(str(ride_id))
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    async with async_session_factory() as session:
        async with session.begin():
            ride = (
                await session.execute(
                    select(RideRequest).where(RideRequest.id == rid)
                )
            ).scalar_one()
            ride.requested_at = past - timedelta(minutes=15)
            ride.expires_at = past


# ---------------------------------------------------------------------------
# 1. Authentication & Authorization
# ---------------------------------------------------------------------------
class TestRidesAuthAndRBAC:
    @pytest.mark.asyncio
    async def test_unauthenticated_rejected_on_all_ride_endpoints(self) -> None:
        fake_id = uuid.uuid4()
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for method, path in (
                ("POST", "/api/v1/rides"),
                ("GET", "/api/v1/rides"),
                ("GET", f"/api/v1/rides/{fake_id}"),
                ("POST", f"/api/v1/rides/{fake_id}/cancel"),
            ):
                r = await client.request(method, path)
                assert r.status_code == 401

    @pytest.mark.asyncio
    async def test_driver_admin_and_inactive_passenger_rejected(self) -> None:
        emails: list[str] = []
        fake_id = uuid.uuid4()
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                d_tok, d_em = await _register_and_login(
                    client, email=_email("r_drv"), role="driver"
                )
                a_tok, a_em = await _register_and_login(
                    client, email=_email("r_adm"), role="passenger"
                )
                p_tok, p_em = await _setup_passenger_with_profile(client, "r_inact")
                emails.extend([d_em, a_em, p_em])

                async with async_session_factory() as session:
                    async with session.begin():
                        adm = (
                            await session.execute(select(User).where(User.email == a_em))
                        ).scalar_one()
                        adm.role = UserRole.ADMIN
                        inact = (
                            await session.execute(select(User).where(User.email == p_em))
                        ).scalar_one()
                        inact.is_active = False

                for tok in (d_tok, a_tok, p_tok):
                    for method, path, body in (
                        ("POST", "/api/v1/rides", _ride_payload()),
                        ("GET", "/api/v1/rides", None),
                        ("GET", f"/api/v1/rides/{fake_id}", None),
                        ("POST", f"/api/v1/rides/{fake_id}/cancel", {}),
                    ):
                        r = await client.request(
                            method, path, json=body, headers=_headers(tok)
                        )
                        assert r.status_code == 403
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 2. Ride Creation, Prerequisites, Spatial Distance & Concurrency
# ---------------------------------------------------------------------------
class TestRideCreationAndValidation:
    @pytest.mark.asyncio
    async def test_create_ride_happy_path_defaults_ttl_and_spatial_order(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _setup_passenger_with_profile(
                    client, "r_happy"
                )
                emails.append(email)

                # Omit optional defaults to verify server defaults
                minimal_payload = {
                    "pickup_address": "  123 Market St  ",
                    "pickup_latitude": 37.7749,
                    "pickup_longitude": -122.4194,
                    "dropoff_address": "  456 Mission St ",
                    "dropoff_latitude": 37.7858,
                    "dropoff_longitude": -122.4089,
                }
                r = await client.post(
                    "/api/v1/rides", json=minimal_payload, headers=_headers(tokens)
                )
                assert r.status_code == 201, r.text
                body = r.json()
                assert body["pickup_address"] == "123 Market St"
                assert body["dropoff_address"] == "456 Mission St"
                assert body["ride_type"] == "standard"
                assert body["passenger_count"] == 1
                assert body["status"] == "requested"
                assert "pickup_location" not in body
                assert "dropoff_location" not in body

                req_at = datetime.fromisoformat(body["requested_at"])
                exp_at = datetime.fromisoformat(body["expires_at"])
                delta_sec = (exp_at - req_at).total_seconds()
                assert delta_sec == pytest.approx(
                    settings.RIDE_REQUEST_TTL_MINUTES * 60, abs=2
                )

                # Verify PostGIS coordinates persisted in (longitude, latitude) order
                ride_id = uuid.UUID(body["id"])
                async with async_session_factory() as session:
                    pt_row = (
                        await session.execute(
                            select(
                                func.ST_X(text("pickup_location::geometry")),
                                func.ST_Y(text("pickup_location::geometry")),
                                func.ST_X(text("dropoff_location::geometry")),
                                func.ST_Y(text("dropoff_location::geometry")),
                            ).where(RideRequest.id == ride_id)
                        )
                    ).one()
                    assert pt_row[0] == pytest.approx(-122.4194, abs=1e-6)
                    assert pt_row[1] == pytest.approx(37.7749, abs=1e-6)
                    assert pt_row[2] == pytest.approx(-122.4089, abs=1e-6)
                    assert pt_row[3] == pytest.approx(37.7858, abs=1e-6)
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_missing_profile_missing_phone_and_invalid_phone_return_409(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # 1. Missing PassengerProfile -> 409
                t_no_prof, e_no_prof = await _register_and_login(
                    client, email=_email("r_noprof"), role="passenger"
                )
                # 2. PassengerProfile without phone -> 409
                t_no_phone, e_no_phone = await _setup_passenger_with_profile(
                    client, "r_nophone", with_phone=False
                )
                # 3. PassengerProfile with invalid DB phone -> 409
                t_bad_phone, e_bad_phone = await _setup_passenger_with_profile(
                    client, "r_badphone", with_phone=True
                )
                emails.extend([e_no_prof, e_no_phone, e_bad_phone])

                async with async_session_factory() as session:
                    async with session.begin():
                        u = (
                            await session.execute(
                                select(User).where(User.email == e_bad_phone)
                            )
                        ).scalar_one()
                        prof = (
                            await session.execute(
                                select(PassengerProfile).where(
                                    PassengerProfile.user_id == u.id
                                )
                            )
                        ).scalar_one()
                        prof.phone_number = "not-e164"

                for tok in (t_no_prof, t_no_phone, t_bad_phone):
                    r = await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(tok)
                    )
                    assert r.status_code == 409, r.text
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_schema_validation_coordinates_types_and_capacity_bounds(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _setup_passenger_with_profile(client, "r_val")
                emails.append(email)

                # NaN / Inf unit checks & raw JSON check
                for bad_num in (math.nan, math.inf, -math.inf):
                    with pytest.raises(ValueError):
                        RideRequestCreate(**_ride_payload(pickup_latitude=bad_num))

                r_nan = await client.post(
                    "/api/v1/rides",
                    content=b'{"pickup_address":"123 Main St","pickup_latitude":NaN,"pickup_longitude":-122.4,"dropoff_address":"456 Elm St","dropoff_latitude":37.78,"dropoff_longitude":-122.41}',
                    headers={
                        **_headers(tokens),
                        "Content-Type": "application/json",
                    },
                )
                assert r_nan.status_code == 422

                bad_payloads = [
                    _ride_payload(pickup_latitude=90.1),
                    _ride_payload(pickup_latitude=-90.1),
                    _ride_payload(pickup_longitude=180.1),
                    _ride_payload(dropoff_longitude=-180.1),
                    _ride_payload(pickup_latitude=True),
                    _ride_payload(dropoff_longitude=False),
                    _ride_payload(pickup_address="  "),
                    _ride_payload(dropoff_address="ab"),
                    _ride_payload(ride_type="helicopter"),
                    _ride_payload(ride_type="standard", passenger_count=0),
                    _ride_payload(ride_type="standard", passenger_count=5),
                    _ride_payload(ride_type="premium", passenger_count=5),
                    _ride_payload(ride_type="xl", passenger_count=7),
                    _ride_payload(passenger_count=True),
                    _ride_payload(status="cancelled"),
                    _ride_payload(
                        dropoff_latitude=37.7749, dropoff_longitude=-122.4194
                    ),
                ]
                for bad in bad_payloads:
                    r = await client.post(
                        "/api/v1/rides", json=bad, headers=_headers(tokens)
                    )
                    assert r.status_code == 422, f"Expected 422 for {bad}, got {r.text}"

                # Exact capacity upper bounds pass (standard=4, premium=4, xl=6)
                for r_type, cap in (("standard", 4), ("premium", 4), ("xl", 6)):
                    r_ok = await client.post(
                        "/api/v1/rides",
                        json=_ride_payload(ride_type=r_type, passenger_count=cap),
                        headers=_headers(tokens),
                    )
                    assert r_ok.status_code == 201, r_ok.text
                    rid = r_ok.json()["id"]
                    assert (
                        await client.post(
                            f"/api/v1/rides/{rid}/cancel",
                            json={},
                            headers=_headers(tokens),
                        )
                    ).status_code == 200
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_distance_validation_and_configurable_max_distance(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _setup_passenger_with_profile(client, "r_dist")
                emails.append(email)

                # Under 25 meters (~11m delta at SF latitude) -> 422
                r_short = await client.post(
                    "/api/v1/rides",
                    json=_ride_payload(
                        dropoff_latitude=37.7750,
                        dropoff_longitude=-122.4194,
                    ),
                    headers=_headers(tokens),
                )
                assert r_short.status_code == 422

                # Over default 200km (SF to Los Angeles ~559km) -> 422
                r_far = await client.post(
                    "/api/v1/rides",
                    json=_ride_payload(
                        dropoff_address="Los Angeles Union Station",
                        dropoff_latitude=34.0562,
                        dropoff_longitude=-118.2365,
                    ),
                    headers=_headers(tokens),
                )
                assert r_far.status_code == 422

                # Configurable RIDE_MAX_DISTANCE_METERS override -> 1.5km ride fails when cap is 1000m
                monkeypatch.setattr(settings, "RIDE_MAX_DISTANCE_METERS", 1000.0)
                r_cap = await client.post(
                    "/api/v1/rides", json=_ride_payload(), headers=_headers(tokens)
                )
                assert r_cap.status_code == 422
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_duplicate_active_stale_expiry_rebook_and_concurrency(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _setup_passenger_with_profile(client, "r_uq")
                emails.append(email)

                # Concurrent double-create races cleanly -> [201, 409]
                r_a, r_b = await asyncio.gather(
                    client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(tokens)
                    ),
                    client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(tokens)
                    ),
                )
                assert sorted([r_a.status_code, r_b.status_code]) == [201, 409]
                first = r_a.json() if r_a.status_code == 201 else r_b.json()

                # Another sequential duplicate -> 409
                assert (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(tokens)
                    )
                ).status_code == 409

                # Once active ride passes deadline, new booking lazily expires it & succeeds
                await _force_ride_expired_deadline_in_db(first["id"])
                r_new = await client.post(
                    "/api/v1/rides",
                    json=_ride_payload(ride_type="premium"),
                    headers=_headers(tokens),
                )
                assert r_new.status_code == 201
                assert r_new.json()["id"] != first["id"]

                r_old = await client.get(
                    f"/api/v1/rides/{first['id']}", headers=_headers(tokens)
                )
                assert r_old.status_code == 200
                assert r_old.json()["status"] == "expired"
                assert r_old.json()["expired_at"] is not None
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 3. Listing, Detail, Lazy Expiration & Cancellation
# ---------------------------------------------------------------------------
class TestRideListingDetailAndCancellation:
    @pytest.mark.asyncio
    async def test_listing_pagination_filtering_sorting_and_lazy_expiry(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                t1, e1 = await _setup_passenger_with_profile(client, "r_list1")
                t2, e2 = await _setup_passenger_with_profile(client, "r_list2")
                emails.extend([e1, e2])

                # Empty list initially
                r_empty = await client.get("/api/v1/rides", headers=_headers(t1))
                assert r_empty.status_code == 200
                assert r_empty.json() == {
                    "items": [],
                    "total": 0,
                    "limit": 20,
                    "offset": 0,
                }

                # Create 2 cancelled + 1 active ride for passenger 1, and 1 ride for passenger 2
                ride1 = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t1)
                    )
                ).json()
                assert (
                    await client.post(
                        f"/api/v1/rides/{ride1['id']}/cancel",
                        json={"cancellation_reason": "Changed mind"},
                        headers=_headers(t1),
                    )
                ).status_code == 200

                ride2 = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t1)
                    )
                ).json()
                assert (
                    await client.post(
                        f"/api/v1/rides/{ride2['id']}/cancel",
                        headers=_headers(t1),
                    )
                ).status_code == 200

                ride3 = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t1)
                    )
                ).json()
                other_ride = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t2)
                    )
                ).json()

                # Newest-first sorting & pagination
                r_page1 = await client.get(
                    "/api/v1/rides?limit=2&offset=0", headers=_headers(t1)
                )
                assert r_page1.status_code == 200
                p1 = r_page1.json()
                assert p1["total"] == 3
                assert len(p1["items"]) == 2
                assert [i["id"] for i in p1["items"]] == [ride3["id"], ride2["id"]]
                assert all(
                    i["id"] != other_ride["id"] for i in p1["items"]
                )

                # Cross-passenger detail returns 404
                assert (
                    await client.get(
                        f"/api/v1/rides/{other_ride['id']}", headers=_headers(t1)
                    )
                ).status_code == 404
                assert (
                    await client.get(
                        f"/api/v1/rides/{uuid.uuid4()}", headers=_headers(t1)
                    )
                ).status_code == 404

                # Stale deadline causes list & detail to lazily transition ride3 -> expired
                await _force_ride_expired_deadline_in_db(ride3["id"])

                r_req = await client.get(
                    "/api/v1/rides?status=requested", headers=_headers(t1)
                )
                assert r_req.status_code == 200
                assert r_req.json()["total"] == 0

                r_exp = await client.get(
                    "/api/v1/rides?status=expired", headers=_headers(t1)
                )
                assert r_exp.status_code == 200
                assert r_exp.json()["total"] == 1
                assert r_exp.json()["items"][0]["id"] == ride3["id"]
                assert r_exp.json()["items"][0]["expired_at"] is not None

                # Verify GET detail also lazily transitions active stale ride (for passenger 2)
                await _force_ride_expired_deadline_in_db(other_ride["id"])
                r_det2 = await client.get(
                    f"/api/v1/rides/{other_ride['id']}", headers=_headers(t2)
                )
                assert r_det2.status_code == 200
                assert r_det2.json()["status"] == "expired"
                assert r_det2.json()["expired_at"] is not None
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_cancellation_variants_expired_commit_before_409_and_concurrency(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                t1, e1 = await _setup_passenger_with_profile(client, "r_can1")
                t2, e2 = await _setup_passenger_with_profile(client, "r_can2")
                emails.extend([e1, e2])

                # 1. Cancel with explicit reason & verify duplicate cancel returns 409
                r1 = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t1)
                    )
                ).json()
                c1 = await client.post(
                    f"/api/v1/rides/{r1['id']}/cancel",
                    json={"cancellation_reason": "  Driver delay  "},
                    headers=_headers(t1),
                )
                assert c1.status_code == 200
                assert c1.json()["status"] == "cancelled"
                assert c1.json()["cancellation_reason"] == "Driver delay"
                assert c1.json()["cancelled_at"] is not None

                assert (
                    await client.post(
                        f"/api/v1/rides/{r1['id']}/cancel",
                        json={},
                        headers=_headers(t1),
                    )
                ).status_code == 409

                # 2. Cross-passenger cancel -> 404
                assert (
                    await client.post(
                        f"/api/v1/rides/{r1['id']}/cancel",
                        json={},
                        headers=_headers(t2),
                    )
                ).status_code == 404

                # 3. Cancel without JSON body + blank reason normalization -> None
                r2 = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t1)
                    )
                ).json()
                c2 = await client.post(
                    f"/api/v1/rides/{r2['id']}/cancel", headers=_headers(t1)
                )
                assert c2.status_code == 200
                assert c2.json()["cancellation_reason"] is None

                # 4. CRITICAL: Expired ride cancel returns 409 AND persists EXPIRED status + expired_at!
                r3 = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t1)
                    )
                ).json()
                await _force_ride_expired_deadline_in_db(r3["id"])

                c3 = await client.post(
                    f"/api/v1/rides/{r3['id']}/cancel",
                    json={"cancellation_reason": "Too late"},
                    headers=_headers(t1),
                )
                assert c3.status_code == 409

                # Verify directly in DB that EXPIRED was committed despite 409 response!
                async with async_session_factory() as session:
                    db_r3 = (
                        await session.execute(
                            select(RideRequest).where(
                                RideRequest.id == uuid.UUID(r3["id"])
                            )
                        )
                    ).scalar_one()
                    assert db_r3.status == RideRequestStatus.EXPIRED
                    assert db_r3.expired_at is not None
                    assert db_r3.cancelled_at is None

                # 5. Concurrent cancel requests serialize -> [200, 409]
                r4 = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(t1)
                    )
                ).json()
                ca, cb = await asyncio.gather(
                    client.post(
                        f"/api/v1/rides/{r4['id']}/cancel",
                        json={"cancellation_reason": "Race A"},
                        headers=_headers(t1),
                    ),
                    client.post(
                        f"/api/v1/rides/{r4['id']}/cancel",
                        json={"cancellation_reason": "Race B"},
                        headers=_headers(t1),
                    ),
                )
                assert sorted([ca.status_code, cb.status_code]) == [200, 409]
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_transaction_rollback_leaves_no_partial_state(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                _, email = await _setup_passenger_with_profile(client, "r_rb")
                emails.append(email)

                async with async_session_factory() as session:
                    user = (
                        await session.execute(select(User).where(User.email == email))
                    ).scalar_one()
                    user_id = user.id
                    svc = RideService(session)
                    orig_create = svc.repo.create

                    async def _crash_after_insert(**kwargs):
                        await orig_create(**kwargs)
                        raise RuntimeError("Simulated mid-transaction failure")

                    svc.repo.create = _crash_after_insert  # type: ignore[method-assign]
                    with pytest.raises(RuntimeError):
                        await svc.create_ride_request(
                            user, RideRequestCreate(**_ride_payload())
                        )

                async with async_session_factory() as check_sess:
                    persisted = (
                        await check_sess.execute(
                            select(RideRequest).where(
                                RideRequest.passenger_id == user_id
                            )
                        )
                    ).scalars().all()
                    assert persisted == []
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 4. Account Deactivation Integration & Concurrency
# ---------------------------------------------------------------------------
class TestAccountDeactivationRideIntegration:
    @pytest.mark.asyncio
    async def test_deactivation_cancels_active_ride_revokes_tokens_and_preserves_driver_offline(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # 1. Passenger with active ride deactivates -> ride cancelled + tokens revoked
                p_tok, p_em = await _setup_passenger_with_profile(client, "r_deact1")
                emails.append(p_em)
                ride = (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(p_tok)
                    )
                ).json()

                r_deact = await client.post(
                    "/api/v1/users/me/deactivate",
                    json={"confirm": True},
                    headers=_headers(p_tok),
                )
                assert r_deact.status_code == 200

                # Refresh revoked & future ride creation blocked
                assert (
                    await client.post(
                        "/api/v1/auth/refresh",
                        json={"refresh_token": p_tok["refresh_token"]},
                    )
                ).status_code == 401
                assert (
                    await client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(p_tok)
                    )
                ).status_code == 403

                async with async_session_factory() as session:
                    db_ride = (
                        await session.execute(
                            select(RideRequest).where(
                                RideRequest.id == uuid.UUID(ride["id"])
                            )
                        )
                    ).scalar_one()
                    assert db_ride.status == RideRequestStatus.CANCELLED
                    assert db_ride.cancelled_at is not None
                    assert (
                        db_ride.cancellation_reason == "Passenger account deactivated"
                    )

                # 2. Passenger without active ride deactivates cleanly
                p2_tok, p2_em = await _setup_passenger_with_profile(client, "r_deact2")
                emails.append(p2_em)
                assert (
                    await client.post(
                        "/api/v1/users/me/deactivate",
                        json={"confirm": True},
                        headers=_headers(p2_tok),
                    )
                ).status_code == 200

                # 3. Concurrent booking vs deactivation -> inactive user NEVER has active REQUESTED ride!
                p3_tok, p3_em = await _setup_passenger_with_profile(client, "r_deact3")
                emails.append(p3_em)
                r_book, r_de = await asyncio.gather(
                    client.post(
                        "/api/v1/rides", json=_ride_payload(), headers=_headers(p3_tok)
                    ),
                    client.post(
                        "/api/v1/users/me/deactivate",
                        json={"confirm": True},
                        headers=_headers(p3_tok),
                    ),
                )
                assert r_de.status_code == 200
                assert r_book.status_code in {201, 403}

                async with async_session_factory() as session:
                    u3 = (
                        await session.execute(select(User).where(User.email == p3_em))
                    ).scalar_one()
                    assert u3.is_active is False
                    active_rides = (
                        await session.execute(
                            select(RideRequest).where(
                                RideRequest.passenger_id == u3.id,
                                RideRequest.status == RideRequestStatus.REQUESTED,
                            )
                        )
                    ).scalars().all()
                    assert active_rides == []

                # 4. Verify driver deactivation still forces OFFLINE cleanly
                d_tok, d_em = await _register_and_login(
                    client, email=_email("r_deact_drv"), role="driver"
                )
                emails.append(d_em)
                assert (
                    await client.post(
                        "/api/v1/drivers/me/profile",
                        json={"full_name": "Test Driver"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 201
                async with async_session_factory() as session:
                    async with session.begin():
                        du = (
                            await session.execute(
                                select(User).where(User.email == d_em)
                            )
                        ).scalar_one()
                        dp = (
                            await session.execute(
                                select(DriverProfile).where(
                                    DriverProfile.user_id == du.id
                                )
                            )
                        ).scalar_one()
                        dp.onboarding_status = DriverOnboardingStatus.COMPLETED
                        dp.approval_status = DriverApprovalStatus.APPROVED
                        dp.availability_status = DriverAvailabilityStatus.ONLINE

                assert (
                    await client.post(
                        "/api/v1/users/me/deactivate",
                        json={"confirm": True},
                        headers=_headers(d_tok),
                    )
                ).status_code == 200
                async with async_session_factory() as session:
                    du = (
                        await session.execute(select(User).where(User.email == d_em))
                    ).scalar_one()
                    dp = (
                        await session.execute(
                            select(DriverProfile).where(DriverProfile.user_id == du.id)
                        )
                    ).scalar_one()
                    assert dp.availability_status == DriverAvailabilityStatus.OFFLINE
                    tokens = (
                        await session.execute(
                            select(RefreshToken).where(
                                RefreshToken.user_id == du.id,
                                RefreshToken.revoked_at.is_(None),
                            )
                        )
                    ).scalars().all()
                    assert tokens == []
        finally:
            await _cleanup(emails)
