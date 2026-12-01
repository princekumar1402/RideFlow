"""
RideFlow — Milestone 6 Phase 1 Tests: RideRequest Model, Spatial Columns & Migration

Covers:
1. RideType and RideRequestStatus enums, WKT coordinate order (lon, lat), safe repr.
2. RideRequest persistence, defaults, UUID PK, FK rejection, and user cascade delete.
3. PostGIS GEOGRAPHY(POINT, 4326) persistence, SRID 4326, ST_X/ST_Y (lon/lat order),
   ST_Distance in meters, and ST_DWithin spatial query compatibility.
4. Indexes: GIST index on pickup_location (deferred on dropoff_location), passenger history
   index, status+expires_at index, and partial unique active-request index.
5. Check constraints: lat/lng bounds, address lengths, passenger count (1-4 / 1-6),
   distinct pickup/dropoff, expires_at > requested_at, and cancel/expire timestamps.
6. Migration integrity (`b10a7b9bb65f -> 6f3368b976e5`).

Isolation Strategy:
Each test uses unique `@rideflow.example.com` emails and deletes created users in `finally`
(cascading to `ride_requests`). Nested SAVEPOINTs wrap expected `IntegrityError` tests.
"""

from datetime import datetime, timedelta, timezone
import math
import uuid

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError

from app.core.security import hash_password
from app.database.session import async_session_factory
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


async def _create_passenger_user(prefix: str = "pax_m6") -> User:
    email = _email(prefix)
    async with async_session_factory() as session:
        async with session.begin():
            user = User(
                email=email,
                hashed_password=hash_password("secret123"),
                role=UserRole.PASSENGER,
                is_active=True,
            )
            session.add(user)
            await session.flush()
            await session.refresh(user)
            return user


async def _cleanup_users(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


def _valid_ride_kwargs(passenger_id: uuid.UUID, **overrides) -> dict:
    now = datetime.now(timezone.utc)
    data = {
        "passenger_id": passenger_id,
        "pickup_address": "123 Market St, San Francisco",
        "pickup_latitude": 37.7749,
        "pickup_longitude": -122.4194,
        "dropoff_address": "456 Mission St, San Francisco",
        "dropoff_latitude": 37.7858,
        "dropoff_longitude": -122.4089,
        "ride_type": RideType.STANDARD,
        "passenger_count": 1,
        "status": RideRequestStatus.REQUESTED,
        "requested_at": now,
        "expires_at": now + timedelta(minutes=15),
    }
    data.update(overrides)
    return data


# ---------------------------------------------------------------------------
# 1. Unit Tests: Enums, Coordinate Point Helper & Repr Safety
# ---------------------------------------------------------------------------
class TestRideRequestModelUnit:
    def test_enum_values_match_phase1_spec(self) -> None:
        assert [m.value for m in RideType] == ["standard", "premium", "xl"]
        assert [m.value for m in RideRequestStatus] == [
            "requested",
            "completed",
            "cancelled",
            "expired",
        ]

    def test_make_wgs84_point_enforces_lon_lat_order_and_rejects_invalid(self) -> None:
        pt = make_wgs84_point(-122.4194, 37.7749)
        assert pt.srid == 4326
        assert pt.data == "POINT(-122.4194 37.7749)"

        for bad_lon, bad_lat in (
            (True, 37.0),
            (-122.0, False),
            (math.nan, 37.0),
            (-122.0, math.inf),
        ):
            with pytest.raises(ValueError):
                make_wgs84_point(bad_lon, bad_lat)  # type: ignore[arg-type]

    def test_repr_hides_coordinates_and_addresses(self) -> None:
        ride = RideRequest(
            **_valid_ride_kwargs(
                uuid.uuid4(),
                pickup_address="999 Secret St",
                dropoff_address="888 Private Ave",
            )
        )
        rep = repr(ride)
        assert "Secret" not in rep
        assert "Private" not in rep
        assert "37.7749" not in rep
        assert "status=requested" in rep


# ---------------------------------------------------------------------------
# 2. Spatial Verification & Persistence
# ---------------------------------------------------------------------------
class TestRideRequestSpatialAndPersistence:
    @pytest.mark.asyncio
    async def test_persistence_spatial_order_and_st_distance_meters(self) -> None:
        emails: list[str] = []
        try:
            user = await _create_passenger_user("ride_spatial")
            emails.append(user.email)

            async with async_session_factory() as session:
                async with session.begin():
                    ride = RideRequest(
                        **_valid_ride_kwargs(
                            user.id,
                            pickup_address="  123 Market St  ",
                            dropoff_address="  456 Mission St  ",
                        )
                    )
                    session.add(ride)
                    await session.flush()
                    ride_id = ride.id

                # Verify PostGIS coordinates, SRID, and distance in meters
                row = (
                    await session.execute(
                        select(
                            RideRequest.pickup_address,
                            RideRequest.dropoff_address,
                            RideRequest.status,
                            RideRequest.ride_type,
                            func.ST_SRID(text("pickup_location::geometry")),
                            func.ST_X(text("pickup_location::geometry")),
                            func.ST_Y(text("pickup_location::geometry")),
                            func.ST_Distance(
                                RideRequest.pickup_location,
                                RideRequest.dropoff_location,
                            ),
                            func.ST_DWithin(
                                RideRequest.pickup_location,
                                RideRequest.dropoff_location,
                                2000.0,
                            ),
                        ).where(RideRequest.id == ride_id)
                    )
                ).one()

                assert row[0] == "123 Market St"
                assert row[1] == "456 Mission St"
                assert row[2] == RideRequestStatus.REQUESTED
                assert row[3] == RideType.STANDARD
                assert row[4] == 4326
                assert row[5] == pytest.approx(-122.4194, abs=1e-6)
                assert row[6] == pytest.approx(37.7749, abs=1e-6)
                # Spheroidal distance between (37.7749,-122.4194) and (37.7858,-122.4089) ~ 1522.9 m
                assert 1500.0 <= float(row[7]) <= 1550.0
                assert row[8] is True
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_foreign_key_and_cascade_delete_on_user(self) -> None:
        emails: list[str] = []
        try:
            # Missing passenger_id rejected by FK
            async with async_session_factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(RideRequest(**_valid_ride_kwargs(uuid.uuid4())))
                        await session.flush()

            user = await _create_passenger_user("ride_fk")
            emails.append(user.email)

            async with async_session_factory() as session:
                async with session.begin():
                    ride = RideRequest(**_valid_ride_kwargs(user.id))
                    session.add(ride)
                    await session.flush()
                    ride_id = ride.id

            await _cleanup_users([user.email])
            emails.remove(user.email)

            async with async_session_factory() as session:
                found = (
                    await session.execute(
                        select(RideRequest).where(RideRequest.id == ride_id)
                    )
                ).scalar_one_or_none()
                assert found is None
        finally:
            await _cleanup_users(emails)


# ---------------------------------------------------------------------------
# 3. Indexes, Constraints & Partial Active Uniqueness
# ---------------------------------------------------------------------------
class TestRideRequestIndexesAndConstraints:
    @pytest.mark.asyncio
    async def test_postgres_enums_indexes_and_gist_configuration(self) -> None:
        async with async_session_factory() as session:
            # Enums
            enum_rows = (
                await session.execute(
                    text(
                        """
                        SELECT t.typname, e.enumlabel
                        FROM pg_type t
                        JOIN pg_enum e ON t.oid = e.enumtypid
                        WHERE t.typname IN ('ride_type', 'ride_request_status')
                        ORDER BY t.typname, e.enumsortorder
                        """
                    )
                )
            ).all()
            enums: dict[str, list[str]] = {}
            for typname, label in enum_rows:
                enums.setdefault(typname, []).append(label)
            assert enums["ride_type"] == ["standard", "premium", "xl"]
            assert enums["ride_request_status"] == [
                "requested",
                "cancelled",
                "expired",
                "completed",
            ]

            # Indexes + GIST access method verification
            idx_rows = (
                await session.execute(
                    text(
                        """
                        SELECT c.relname AS index_name, am.amname AS method, i.indisunique, pg_get_expr(i.indpred, i.indrelid) AS pred
                        FROM pg_class t
                        JOIN pg_index i ON t.oid = i.indrelid
                        JOIN pg_class c ON c.oid = i.indexrelid
                        JOIN pg_am am ON am.oid = c.relam
                        WHERE t.relname = 'ride_requests'
                        """
                    )
                )
            ).all()
            idx_map = {
                row[0]: {"method": row[1], "unique": row[2], "pred": row[3]}
                for row in idx_rows
            }
            assert idx_map["ix_ride_requests_pickup_location"]["method"] == "gist"
            assert "ix_ride_requests_passenger_created_at" in idx_map
            assert "ix_ride_requests_status_expires_at" in idx_map
            active_idx = idx_map["uq_ride_requests_one_active_per_passenger"]
            assert active_idx["unique"] is True
            assert "requested" in (active_idx["pred"] or "")
            # Dropoff GIST index intentionally deferred
            assert not any("dropoff" in name for name in idx_map)

    @pytest.mark.asyncio
    async def test_one_active_request_per_passenger_and_historical_allowance(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            user = await _create_passenger_user("ride_active_uq")
            emails.append(user.email)
            now = datetime.now(timezone.utc)

            async with async_session_factory() as session:
                async with session.begin():
                    # Historical cancelled and expired rides are allowed alongside active ride
                    session.add(
                        RideRequest(
                            **_valid_ride_kwargs(
                                user.id,
                                status=RideRequestStatus.CANCELLED,
                                cancelled_at=now,
                            )
                        )
                    )
                    session.add(
                        RideRequest(
                            **_valid_ride_kwargs(
                                user.id,
                                status=RideRequestStatus.EXPIRED,
                                expired_at=now + timedelta(minutes=15),
                            )
                        )
                    )
                    session.add(
                        RideRequest(
                            **_valid_ride_kwargs(
                                user.id, status=RideRequestStatus.REQUESTED
                            )
                        )
                    )
                    await session.flush()

                # Second active 'requested' ride for same passenger must violate partial unique index
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(
                            RideRequest(
                                **_valid_ride_kwargs(
                                    user.id, status=RideRequestStatus.REQUESTED
                                )
                            )
                        )
                        await session.flush()
        finally:
            await _cleanup_users(emails)

    @pytest.mark.asyncio
    async def test_check_constraints_coordinates_capacity_addresses_timestamps(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            user = await _create_passenger_user("ride_checks")
            emails.append(user.email)
            now = datetime.now(timezone.utc)

            # Valid XL ride with 6 passengers succeeds
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        RideRequest(
                            **_valid_ride_kwargs(
                                user.id,
                                ride_type=RideType.XL,
                                passenger_count=6,
                                status=RideRequestStatus.CANCELLED,
                                cancelled_at=now,
                            )
                        )
                    )
                    await session.flush()

            invalid_cases = [
                # Coordinate bounds
                {"pickup_latitude": 90.5},
                {"pickup_latitude": -90.5},
                {"pickup_longitude": 180.5},
                {"dropoff_latitude": -91.0},
                {"dropoff_longitude": -181.0},
                # Identical coordinates
                {"dropoff_latitude": 37.7749, "dropoff_longitude": -122.4194},
                # Address lengths
                {"pickup_address": "ab"},
                {"dropoff_address": "   "},
                # Passenger count & category-specific capacity
                {"passenger_count": 0},
                {"passenger_count": 7},
                {"ride_type": RideType.STANDARD, "passenger_count": 5},
                {"ride_type": RideType.PREMIUM, "passenger_count": 5},
                # Expires after requested
                {"expires_at": now - timedelta(seconds=1)},
                # Status & timestamp consistency
                {"status": RideRequestStatus.CANCELLED, "cancelled_at": None},
                {"status": RideRequestStatus.EXPIRED, "expired_at": None},
                {"status": RideRequestStatus.REQUESTED, "cancelled_at": now},
                {"status": RideRequestStatus.REQUESTED, "expired_at": now},
            ]

            for bad_overrides in invalid_cases:
                kwargs = _valid_ride_kwargs(user.id, requested_at=now, **bad_overrides)
                if "expires_at" not in bad_overrides:
                    kwargs["expires_at"] = now + timedelta(minutes=15)
                async with async_session_factory() as session:
                    with pytest.raises(IntegrityError):
                        async with session.begin():
                            session.add(RideRequest(**kwargs))
                            await session.flush()
        finally:
            await _cleanup_users(emails)


# ---------------------------------------------------------------------------
# 4. Migration Integrity Verification
# ---------------------------------------------------------------------------
class TestRideRequestMigrationIntegrity:
    @pytest.mark.asyncio
    async def test_alembic_head_and_chain_verified(self) -> None:
        script = ScriptDirectory.from_config(AlembicConfig("alembic.ini"))
        expected_head = script.get_current_head()
        rev = script.get_revision("6f3368b976e5")
        assert rev is not None
        assert rev.revision == "6f3368b976e5"
        assert rev.down_revision == "b10a7b9bb65f"

        async with async_session_factory() as session:
            db_rev = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert db_rev == expected_head
