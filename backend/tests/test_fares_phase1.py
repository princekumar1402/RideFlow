"""
RideFlow — Milestone 10 Phase 1 Tests:
Fare Engine, Pricing Configuration, FareQuote, TripFare & Lifecycle Integration
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import math
from unittest.mock import AsyncMock, patch
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

import app.modules.auth.models  # noqa: F401
from app.core.config import Settings, settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.engine import (
    FareEngine,
    InvalidFareInputError,
    InvalidPricingConfigError,
    RidePricingRule,
    get_pricing_rule_for_ride_type,
)
from app.modules.fares.models import FareQuote, TripFare
from app.modules.fares.service import FareService
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.tracking.models import TripLocationHistory
from app.modules.trips.models import Trip, TripStatus
from app.modules.trips.service import TripService
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _plate() -> str:
    return f"M10P1-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL101-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _cleanup(
    emails: list[str],
    trip_ids: list[uuid.UUID] | None = None,
    quote_user_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if trip_ids:
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
            if quote_user_ids:
                await session.execute(
                    delete(FareQuote).where(FareQuote.passenger_id.in_(quote_user_ids))
                )
            if emails:
                normalized = [e.strip().lower() for e in emails]
                await session.execute(delete(User).where(User.email.in_(normalized)))


async def _setup_user(
    *, prefix: str, role: str, make_admin: bool = False
) -> tuple[str, User]:
    email = _email(prefix)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "secret123", "role": role},
        )
        assert reg.status_code == 201, reg.text
        if make_admin:
            async with async_session_factory() as session:
                async with session.begin():
                    u = (
                        await session.execute(select(User).where(User.email == email))
                    ).scalar_one()
                    u.role = UserRole.ADMIN
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "secret123"},
        )
        assert login.status_code == 200, login.text
        async with async_session_factory() as session:
            u = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
        return login.json()["access_token"], u


async def _setup_driver(*, prefix: str) -> tuple[str, User, DriverProfile]:
    tok, user = await _setup_user(prefix=prefix, role="driver")
    async with async_session_factory() as session:
        async with session.begin():
            profile = DriverProfile(
                user_id=user.id,
                full_name="Driver M10P1",
                phone_number=_phone(),
                license_number=_license(),
                license_state="CA",
                license_country="US",
                license_expiry_date=date.today() + timedelta(days=365),
                city="San Francisco",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=DriverAvailabilityStatus.ON_TRIP,
            )
            session.add(profile)
            await session.flush()
            vehicle = Vehicle(
                driver_profile_id=profile.id,
                make="Toyota",
                model="Prius",
                year=2023,
                color="Blue",
                registration_number=_plate(),
                vehicle_type=VehicleType.SEDAN,
                seating_capacity=4,
                is_primary=True,
                is_active=True,
                verification_status=VehicleVerificationStatus.VERIFIED,
            )
            session.add(vehicle)
    return tok, user, profile


async def _setup_trip(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    ride_type: RideType = RideType.STANDARD,
    status: TripStatus = TripStatus.IN_PROGRESS,
) -> tuple[RideRequest, Trip]:
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        async with session.begin():
            ride = RideRequest(
                passenger_id=passenger_id,
                pickup_address="100 Market St, San Francisco, CA",
                pickup_latitude=37.7749,
                pickup_longitude=-122.4194,
                pickup_location=make_wgs84_point(-122.4194, 37.7749),
                dropoff_address="200 Mission St, San Francisco, CA",
                dropoff_latitude=37.7849,
                dropoff_longitude=-122.4094,
                dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                ride_type=ride_type,
                status=RideRequestStatus.REQUESTED,
                expires_at=now + timedelta(minutes=15),
            )
            session.add(ride)
            await session.flush()
            dispatch = RideDispatch(
                ride_request_id=ride.id,
                driver_profile_id=driver_profile_id,
                status=DispatchStatus.MATCHED,
                assigned_at=now,
            )
            session.add(dispatch)
            await session.flush()
            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_id,
                driver_profile_id=driver_profile_id,
                status=status,
                accepted_at=now - timedelta(minutes=10),
                started_at=(
                    now - timedelta(minutes=8)
                    if status == TripStatus.IN_PROGRESS
                    else None
                ),
            )
            session.add(trip)
            await session.flush()
            return ride, trip


# ===========================================================================
# 1. FareEngine Unit Tests (RideTypes, Rounding, Min Fare, Surge, Config)
# ===========================================================================
class TestFareEngineUnit:
    def test_all_ride_types_rounding_minimum_fare_platform_fee_and_surge(self) -> None:
        # 1. All RideTypes calculate cleanly
        for rt in (RideType.STANDARD, RideType.PREMIUM, RideType.XL):
            rule = get_pricing_rule_for_ride_type(rt)
            bd = FareEngine.calculate(
                rule=rule, distance_meters=5000.0, duration_seconds=600
            )
            assert bd.ride_type == rt
            assert bd.currency == settings.FARE_CURRENCY
            assert bd.total_amount_paise > rule.minimum_fare_paise

        # 2. ROUND_HALF_UP boundary: 0.5 paise rounds up, 0.49 rounds down
        rule_half = RidePricingRule(
            ride_type=RideType.STANDARD,
            currency="INR",
            base_fare_paise=100,
            per_km_paise=1,
            per_minute_paise=0,
            minimum_fare_paise=0,
            platform_fee_paise=50,
        )
        bd_up = FareEngine.calculate(
            rule=rule_half, distance_meters=500.0, duration_seconds=0
        )
        assert bd_up.distance_fare_paise == 1  # 0.5 * 1 -> 1
        assert bd_up.total_amount_paise == 151

        bd_down = FareEngine.calculate(
            rule=rule_half, distance_meters=490.0, duration_seconds=0
        )
        assert bd_down.distance_fare_paise == 0  # 0.49 * 1 -> 0
        assert bd_down.total_amount_paise == 150

        # 3. Minimum fare + platform fee + surge multiplier
        rule_std = get_pricing_rule_for_ride_type(RideType.STANDARD)
        bd_min = FareEngine.calculate(
            rule=rule_std, distance_meters=100.0, duration_seconds=30
        )
        assert bd_min.minimum_fare_applied is True
        assert bd_min.total_amount_paise == (
            rule_std.minimum_fare_paise + rule_std.platform_fee_paise
        )

        bd_surge = FareEngine.calculate(
            rule=rule_std,
            distance_meters=5000.0,
            duration_seconds=600,
            surge_multiplier=Decimal("1.50"),
        )
        assert bd_surge.surge_multiplier == Decimal("1.50")
        assert bd_surge.total_amount_paise > FareEngine.calculate(
            rule=rule_std, distance_meters=5000.0, duration_seconds=600
        ).total_amount_paise

    def test_invalid_pricing_config_and_invalid_fare_inputs(self) -> None:
        with pytest.raises(InvalidPricingConfigError):
            RidePricingRule(
                ride_type=RideType.STANDARD,
                currency="INR",
                base_fare_paise=-1,
                per_km_paise=100,
                per_minute_paise=10,
                minimum_fare_paise=100,
                platform_fee_paise=0,
            )
        with pytest.raises(InvalidPricingConfigError):
            RidePricingRule(
                ride_type=RideType.STANDARD,
                currency="IN",
                base_fare_paise=100,
                per_km_paise=100,
                per_minute_paise=10,
                minimum_fare_paise=100,
                platform_fee_paise=0,
            )
        with pytest.raises(ValueError):
            Settings(FARE_STANDARD_BASE_PAISE=-100)
        with pytest.raises(ValueError):
            Settings(FARE_DEFAULT_SURGE_MULTIPLIER=Decimal("0.90"))

        rule = get_pricing_rule_for_ride_type(RideType.STANDARD)
        for bad_dist in (-1.0, math.nan, math.inf):
            with pytest.raises(InvalidFareInputError):
                FareEngine.calculate(
                    rule=rule, distance_meters=bad_dist, duration_seconds=60
                )
        with pytest.raises(InvalidFareInputError):
            FareEngine.calculate(rule=rule, distance_meters=1000.0, duration_seconds=-5)
        with pytest.raises(InvalidFareInputError):
            FareEngine.calculate(
                rule=rule,
                distance_meters=1000.0,
                duration_seconds=60,
                surge_multiplier=Decimal("0.50"),
            )


# ===========================================================================
# 2. Fare Estimate API & Final Trip Fare / Lifecycle Integration
# ===========================================================================
class TestFareEstimateAndTripFareIntegration:
    @pytest.mark.asyncio
    async def test_estimate_api_auth_tamper_rejection_and_expiry(self) -> None:
        emails: list[str] = []
        quote_user_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m10_est_pax", role="passenger")
        tok_adm, u_adm = await _setup_user(
            prefix="m10_est_adm", role="passenger", make_admin=True
        )
        tok_drv, u_drv, _ = await _setup_driver(prefix="m10_est_drv")
        emails.extend([u_pax.email, u_adm.email, u_drv.email])
        quote_user_ids.extend([u_pax.id, u_adm.id])

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                payload = {
                    "pickup_latitude": 37.7749,
                    "pickup_longitude": -122.4194,
                    "dropoff_latitude": 37.7849,
                    "dropoff_longitude": -122.4094,
                    "ride_type": "premium",
                }
                # Passenger & Admin -> 201 Created
                r_pax = await client.post(
                    "/api/v1/fares/estimate",
                    json=payload,
                    headers=_headers(tok_pax),
                )
                assert r_pax.status_code == 201, r_pax.text
                q = r_pax.json()
                assert q["passenger_id"] == str(u_pax.id)
                assert q["ride_type"] == "premium"
                assert q["currency"] == "INR"
                assert q["distance_source"] == "straight_line_haversine"
                assert q["total_amount_paise"] > 0
                assert datetime.fromisoformat(q["expires_at"]) > datetime.fromisoformat(
                    q["created_at"]
                )

                r_adm = await client.post(
                    "/api/v1/fares/estimate",
                    json=payload,
                    headers=_headers(tok_adm),
                )
                assert r_adm.status_code == 201

                # Driver -> 403; unauth -> 401
                assert (
                    await client.post(
                        "/api/v1/fares/estimate",
                        json=payload,
                        headers=_headers(tok_drv),
                    )
                ).status_code == 403
                assert (
                    await client.post("/api/v1/fares/estimate", json=payload)
                ).status_code == 401

                # Client-supplied monetary amount or unlinked ride_request_id rejected (422)
                assert (
                    await client.post(
                        "/api/v1/fares/estimate",
                        json={**payload, "total_amount_paise": 1},
                        headers=_headers(tok_pax),
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        "/api/v1/fares/estimate",
                        json={**payload, "ride_request_id": str(uuid.uuid4())},
                        headers=_headers(tok_pax),
                    )
                ).status_code == 422

                # Invalid coordinates & too-short distance rejected (422)
                assert (
                    await client.post(
                        "/api/v1/fares/estimate",
                        json={**payload, "pickup_latitude": 95.0},
                        headers=_headers(tok_pax),
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        "/api/v1/fares/estimate",
                        json={
                            **payload,
                            "dropoff_latitude": 37.7749,
                            "dropoff_longitude": -122.4194,
                        },
                        headers=_headers(tok_pax),
                    )
                ).status_code == 422
        finally:
            await _cleanup(emails, quote_user_ids=quote_user_ids)

    @pytest.mark.asyncio
    async def test_trip_fare_waypoints_fallback_idor_concurrency_and_rollback(
        self,
    ) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m10_tf_pax", role="passenger")
        tok_opax, u_opax = await _setup_user(prefix="m10_tf_opax", role="passenger")
        _, u_pax3 = await _setup_user(prefix="m10_tf_pax3", role="passenger")
        tok_adm, u_adm = await _setup_user(
            prefix="m10_tf_adm", role="passenger", make_admin=True
        )
        tok_drv1, u_drv1, p_drv1 = await _setup_driver(prefix="m10_tf_drv1")
        tok_drv2, u_drv2, p_drv2 = await _setup_driver(prefix="m10_tf_drv2")
        tok_drv3, u_drv3, p_drv3 = await _setup_driver(prefix="m10_tf_drv3")
        emails.extend(
            [
                u_pax.email,
                u_opax.email,
                u_pax3.email,
                u_adm.email,
                u_drv1.email,
                u_drv2.email,
                u_drv3.email,
            ]
        )

        try:
            # Trip 1: >= 2 waypoints -> uses trip_location_history
            _, trip1 = await _setup_trip(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv1.id,
                ride_type=RideType.STANDARD,
            )
            # Trip 2: 0 waypoints -> uses pickup_dropoff_fallback
            ride2, trip2 = await _setup_trip(
                passenger_id=u_opax.id,
                driver_profile_id=p_drv2.id,
                ride_type=RideType.XL,
            )
            # Trip 3: tests atomic rollback on fare failure & concurrency
            _, trip3 = await _setup_trip(
                passenger_id=u_pax3.id,
                driver_profile_id=p_drv3.id,
                ride_type=RideType.PREMIUM,
            )
            trip_ids.extend([trip1.id, trip2.id, trip3.id])

            now = datetime.now(timezone.utc)
            async with async_session_factory() as session:
                async with session.begin():
                    for idx, lat in enumerate((37.7749, 37.7800, 37.7850)):
                        session.add(
                            TripLocationHistory(
                                trip_id=trip1.id,
                                driver_profile_id=p_drv1.id,
                                latitude=lat,
                                longitude=-122.4194,
                                recorded_at=now - timedelta(minutes=7 - idx * 2),
                                created_at=now - timedelta(minutes=7 - idx * 2),
                            )
                        )

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Before completion -> 409 Conflict
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip1.id}/fare",
                        headers=_headers(tok_pax),
                    )
                ).status_code == 409

                # 2. Complete Trip 1 -> TripFare uses trip_location_history
                r_c1 = await client.post(
                    f"/api/v1/trips/{trip1.id}/complete",
                    headers=_headers(tok_drv1),
                )
                assert r_c1.status_code == 200, r_c1.text

                for actor_tok in (tok_pax, tok_drv1, tok_adm):
                    r_f1 = await client.get(
                        f"/api/v1/trips/{trip1.id}/fare",
                        headers=_headers(actor_tok),
                    )
                    assert r_f1.status_code == 200
                    f1 = r_f1.json()
                    assert f1["trip_id"] == str(trip1.id)
                    assert f1["distance_source"] == "trip_location_history"
                    assert f1["waypoint_count"] == 3
                    assert f1["actual_distance_meters"] > 1000.0
                    assert f1["actual_duration_seconds"] > 0

                # 3. IDOR & 404 checks
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip1.id}/fare",
                        headers=_headers(tok_opax),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip1.id}/fare",
                        headers=_headers(tok_drv2),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/trips/{uuid.uuid4()}/fare",
                        headers=_headers(tok_pax),
                    )
                ).status_code == 404

                # 4. Complete Trip 2 (< 2 waypoints) -> pickup_dropoff_fallback
                r_c2 = await client.post(
                    f"/api/v1/trips/{trip2.id}/complete",
                    headers=_headers(tok_drv2),
                )
                assert r_c2.status_code == 200
                r_f2 = await client.get(
                    f"/api/v1/trips/{trip2.id}/fare",
                    headers=_headers(tok_opax),
                )
                assert r_f2.status_code == 200
                f2 = r_f2.json()
                assert f2["distance_source"] == "pickup_dropoff_fallback"
                assert f2["waypoint_count"] == 0
                assert f2["ride_type"] == "xl"

                # 5. Idempotency: duplicate finalize_trip_fare returns existing TripFare
                async with async_session_factory() as session:
                    t2_db = (
                        await session.execute(select(Trip).where(Trip.id == trip2.id))
                    ).scalar_one()
                    r2_db = (
                        await session.execute(
                            select(RideRequest).where(RideRequest.id == ride2.id)
                        )
                    ).scalar_one()
                    tf_dup = await FareService(session).finalize_trip_fare(
                        trip=t2_db, ride=r2_db
                    )
                    assert str(tf_dup.id) == f2["id"]

                # 6. Atomic rollback if fare creation fails during complete_trip
                with patch(
                    "app.modules.fares.repository.FareRepository.create_trip_fare",
                    new=AsyncMock(side_effect=RuntimeError("simulated fare DB error")),
                ):
                    async with async_session_factory() as session:
                        with pytest.raises(RuntimeError, match="simulated fare DB error"):
                            await TripService(session).complete_trip(
                                current_user=u_drv3, trip_id=trip3.id
                            )

                async with async_session_factory() as session:
                    t3_check = (
                        await session.execute(select(Trip).where(Trip.id == trip3.id))
                    ).scalar_one()
                    p3_check = (
                        await session.execute(
                            select(DriverProfile).where(DriverProfile.id == p_drv3.id)
                        )
                    ).scalar_one()
                    tf3_check = (
                        await session.execute(
                            select(TripFare).where(TripFare.trip_id == trip3.id)
                        )
                    ).scalar_one_or_none()
                    assert t3_check.status == TripStatus.IN_PROGRESS
                    assert p3_check.availability_status == DriverAvailabilityStatus.ON_TRIP
                    assert tf3_check is None

                # 7. Concurrent complete_trip calls -> only 1 succeeds, 1 TripFare row
                async def _try_complete():
                    async with async_session_factory() as s:
                        return await TripService(s).complete_trip(
                            current_user=u_drv3, trip_id=trip3.id
                        )

                res = await asyncio.gather(
                    _try_complete(), _try_complete(), return_exceptions=True
                )
                succ = [r for r in res if not isinstance(r, Exception)]
                errs = [r for r in res if isinstance(r, Exception)]
                assert len(succ) == 1
                assert len(errs) == 1

                # 8. Invalid/missing timestamps rejected in finalize_trip_fare
                async with async_session_factory() as session:
                    bad_trip = Trip(
                        id=uuid.uuid4(),
                        ride_request_id=ride2.id,
                        dispatch_id=trip2.dispatch_id,
                        passenger_id=u_opax.id,
                        driver_profile_id=p_drv2.id,
                        status=TripStatus.COMPLETED,
                        started_at=now,
                        completed_at=now - timedelta(minutes=1),
                    )
                    with pytest.raises(InvalidFareInputError):
                        await FareService(session).finalize_trip_fare(
                            trip=bad_trip, ride=ride2
                        )
        finally:
            await _cleanup(emails, trip_ids=trip_ids)
