"""
RideFlow — Authentication Models & Migration Tests (Milestone 4, Phase 2)

Covers:
1. User model fields, email normalization, Role enum values, and __repr__ safety
2. PostgreSQL case-insensitive email uniqueness (`uq_users_email_lower`)
3. RefreshToken model constraints, SHA-256 hash check, FK behavior, and cascade delete
4. Alembic migration correctness and existing database / PostGIS integrity

Isolation Strategy:
Every database test executes inside a session that rolls back in a `finally` block
(using SAVEPOINTs around expected IntegrityError checks). No test commits rows to
the RideFlow database and no tables or volumes are altered.
"""

from datetime import datetime, timedelta, timezone
import uuid

from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from app.core.security import generate_refresh_token, hash_password
from app.database.session import async_session_factory
from app.modules.auth.models import RefreshToken
from app.modules.users.models import User, UserRole


# ---------------------------------------------------------------------------
# Unit Tests: Model Definitions, Normalization & Role Enum
# ---------------------------------------------------------------------------
class TestUserModelUnit:
    def test_user_role_enum_values(self):
        """UserRole must expose passenger, driver, and admin lowercase values."""
        assert UserRole.PASSENGER.value == "passenger"
        assert UserRole.DRIVER.value == "driver"
        assert UserRole.ADMIN.value == "admin"
        assert [r.value for r in UserRole] == ["passenger", "driver", "admin"]

    def test_user_table_columns(self):
        """User table must contain all required columns without premature verification fields."""
        cols = set(User.__table__.c.keys())
        expected = {
            "id",
            "email",
            "hashed_password",
            "role",
            "is_active",
            "created_at",
            "updated_at",
        }
        assert expected.issubset(cols)
        assert "is_verified" not in cols
        assert User.__table__.c.id.primary_key is True

    def test_email_normalization_strips_and_lowercases(self):
        """Assigning email must consistently trim whitespace and lowercase."""
        hashed = hash_password("valid-passphrase-1234")
        user = User(
            email="  Alice.Rider@Example.COM  ",
            hashed_password=hashed,
            role=UserRole.PASSENGER,
        )
        assert user.email == "alice.rider@example.com"

    def test_empty_email_rejected(self):
        """Blank or whitespace-only email must raise ValueError."""
        hashed = hash_password("valid-passphrase-1234")
        with pytest.raises(ValueError, match="Email cannot be empty"):
            User(email="   ", hashed_password=hashed)

    def test_user_repr_does_not_leak_password_hash(self):
        """User.__repr__ must never expose hashed_password."""
        hashed = hash_password("secret-passphrase-1234")
        user = User(
            id=uuid.uuid4(),
            email="repr-test@example.com",
            hashed_password=hashed,
            role=UserRole.DRIVER,
            is_active=True,
        )
        rendered = repr(user)
        assert "argon2" not in rendered
        assert hashed not in rendered
        assert "repr-test@example.com" in rendered


class TestRefreshTokenModelUnit:
    def test_refresh_token_table_columns(self):
        """RefreshToken table must define required columns and indexes."""
        cols = set(RefreshToken.__table__.c.keys())
        expected = {
            "id",
            "user_id",
            "token_hash",
            "family_id",
            "expires_at",
            "revoked_at",
            "replaced_by_id",
            "created_at",
            "updated_at",
        }
        assert expected.issubset(cols)
        assert RefreshToken.__table__.c.id.primary_key is True

    def test_refresh_token_repr_does_not_leak_hash(self):
        """RefreshToken.__repr__ must never expose token_hash."""
        _, token_hash = generate_refresh_token()
        rt = RefreshToken(
            id=uuid.uuid4(),
            user_id=uuid.uuid4(),
            token_hash=token_hash,
            family_id=uuid.uuid4(),
            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
        )
        rendered = repr(rt)
        assert token_hash not in rendered
        assert "status=active" in rendered


# ---------------------------------------------------------------------------
# Database Integration Tests: Constraints, Uniqueness, FK & Cascade Behavior
# ---------------------------------------------------------------------------
class TestUserDatabaseConstraints:
    @pytest.mark.asyncio
    async def test_user_defaults_and_persistence(self):
        """Creating a User persists UUID PK, default PASSENGER role, is_active=True, and timestamps."""
        email = f"Phase2.User.{uuid.uuid4().hex[:8]}@Example.COM"
        hashed = hash_password("rideflow-phase2-passphrase")

        async with async_session_factory() as session:
            try:
                user = User(email=email, hashed_password=hashed)
                session.add(user)
                await session.flush()

                assert isinstance(user.id, uuid.UUID)
                assert user.email == email.strip().lower()
                assert user.role == UserRole.PASSENGER
                assert user.is_active is True
                assert isinstance(user.created_at, datetime)
                assert isinstance(user.updated_at, datetime)
            finally:
                await session.rollback()

    @pytest.mark.asyncio
    async def test_case_insensitive_email_uniqueness_enforced_by_postgres(self):
        """
        PostgreSQL functional unique index `uq_users_email_lower` must reject
        case-variant duplicate emails even if raw SQL bypasses ORM normalization.
        """
        suffix = uuid.uuid4().hex[:8]
        lower_email = f"dup_{suffix}@example.com"
        upper_email = f"DUP_{suffix}@EXAMPLE.COM"
        hashed = hash_password("rideflow-phase2-passphrase")

        async with async_session_factory() as session:
            try:
                user = User(email=lower_email, hashed_password=hashed)
                session.add(user)
                await session.flush()

                # Attempt raw SQL insert with uppercase variant inside a savepoint
                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        await session.execute(
                            text(
                                "INSERT INTO users (email, hashed_password, role, is_active) "
                                "VALUES (:email, :pw, 'passenger', true)"
                            ),
                            {"email": upper_email, "pw": hashed},
                        )
            finally:
                await session.rollback()


class TestRefreshTokenDatabaseConstraints:
    @pytest.mark.asyncio
    async def test_refresh_token_persistence_and_unique_hash(self):
        """RefreshToken persists properly and enforces unique token_hash."""
        email = f"rt_{uuid.uuid4().hex[:8]}@example.com"
        hashed = hash_password("rideflow-phase2-passphrase")
        _, token_hash = generate_refresh_token()

        async with async_session_factory() as session:
            try:
                user = User(email=email, hashed_password=hashed, role=UserRole.DRIVER)
                session.add(user)
                await session.flush()

                rt1 = RefreshToken(
                    user_id=user.id,
                    token_hash=token_hash,
                    family_id=uuid.uuid4(),
                    expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                )
                session.add(rt1)
                await session.flush()
                assert rt1.revoked_at is None
                assert rt1.replaced_by_id is None

                # Duplicate token_hash must fail with IntegrityError
                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        rt_dup = RefreshToken(
                            user_id=user.id,
                            token_hash=token_hash,
                            family_id=uuid.uuid4(),
                            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                        )
                        session.add(rt_dup)
                        await session.flush()
            finally:
                await session.rollback()

    @pytest.mark.asyncio
    async def test_raw_or_malformed_token_hash_rejected_by_check_constraint(self):
        """Database check constraint must reject non-SHA256 strings (e.g., raw opaque tokens)."""
        email = f"chk_{uuid.uuid4().hex[:8]}@example.com"
        hashed = hash_password("rideflow-phase2-passphrase")
        raw_token, _ = generate_refresh_token()

        async with async_session_factory() as session:
            try:
                user = User(email=email, hashed_password=hashed)
                session.add(user)
                await session.flush()

                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        bad_rt = RefreshToken(
                            user_id=user.id,
                            token_hash=raw_token,  # contains URL-safe non-hex chars
                            family_id=uuid.uuid4(),
                            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                        )
                        session.add(bad_rt)
                        await session.flush()
            finally:
                await session.rollback()

    @pytest.mark.asyncio
    async def test_invalid_user_foreign_key_rejected(self):
        """RefreshToken referencing a nonexistent user_id must fail FK constraint."""
        _, token_hash = generate_refresh_token()

        async with async_session_factory() as session:
            try:
                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        orphan_rt = RefreshToken(
                            user_id=uuid.uuid4(),
                            token_hash=token_hash,
                            family_id=uuid.uuid4(),
                            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                        )
                        session.add(orphan_rt)
                        await session.flush()
            finally:
                await session.rollback()

    @pytest.mark.asyncio
    async def test_self_replacement_rejected(self):
        """A RefreshToken cannot reference itself as replaced_by_id."""
        email = f"self_{uuid.uuid4().hex[:8]}@example.com"
        hashed = hash_password("rideflow-phase2-passphrase")
        _, token_hash = generate_refresh_token()
        rt_id = uuid.uuid4()

        async with async_session_factory() as session:
            try:
                user = User(email=email, hashed_password=hashed)
                session.add(user)
                await session.flush()

                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        self_rt = RefreshToken(
                            id=rt_id,
                            user_id=user.id,
                            token_hash=token_hash,
                            family_id=uuid.uuid4(),
                            expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                            replaced_by_id=rt_id,
                        )
                        session.add(self_rt)
                        await session.flush()
            finally:
                await session.rollback()

    @pytest.mark.asyncio
    async def test_deleting_user_cascades_to_refresh_tokens(self):
        """Deleting a User row must cascade-delete all associated RefreshTokens at DB level."""
        email = f"cascade_{uuid.uuid4().hex[:8]}@example.com"
        hashed = hash_password("rideflow-phase2-passphrase")
        _, token_hash = generate_refresh_token()

        async with async_session_factory() as session:
            try:
                user = User(email=email, hashed_password=hashed)
                session.add(user)
                await session.flush()

                rt = RefreshToken(
                    user_id=user.id,
                    token_hash=token_hash,
                    family_id=uuid.uuid4(),
                    expires_at=datetime.now(timezone.utc) + timedelta(days=7),
                )
                session.add(rt)
                await session.flush()
                rt_id = rt.id

                # Delete via SQL DELETE to verify PostgreSQL ON DELETE CASCADE directly
                await session.execute(delete(User).where(User.id == user.id))
                await session.flush()

                # Expire session cache and verify token row is gone
                session.expire_all()
                remaining = (
                    await session.execute(
                        select(RefreshToken).where(RefreshToken.id == rt_id)
                    )
                ).scalar_one_or_none()
                assert remaining is None
            finally:
                await session.rollback()


# ---------------------------------------------------------------------------
# Migration & Existing Database Integrity Tests
# ---------------------------------------------------------------------------
class TestAuthMigrationIntegrity:
    @pytest.mark.asyncio
    async def test_alembic_revision_and_tables_exist(self):
        """Alembic DB revision matches repository head and all expected tables exist."""
        script = ScriptDirectory.from_config(AlembicConfig("alembic.ini"))
        expected_head = script.get_current_head()

        async with async_session_factory() as session:
            rev = (
                await session.execute(text("SELECT version_num FROM alembic_version"))
            ).scalar_one()
            assert rev == expected_head

            tables_result = await session.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public'"
                )
            )
            tables = {row[0] for row in tables_result.fetchall()}
            assert {"system_audits", "users", "refresh_tokens", "spatial_ref_sys"}.issubset(tables)

    @pytest.mark.asyncio
    async def test_postgres_enum_and_postgis_intact(self):
        """PostgreSQL `user_role` enum and PostGIS extension remain intact."""
        async with async_session_factory() as session:
            enum_result = await session.execute(
                text(
                    "SELECT e.enumlabel FROM pg_enum e "
                    "JOIN pg_type t ON e.enumtypid = t.oid "
                    "WHERE t.typname = 'user_role' "
                    "ORDER BY e.enumsortorder"
                )
            )
            enum_values = [row[0] for row in enum_result.fetchall()]
            assert enum_values == ["passenger", "driver", "admin"]

            postgis_ver = (
                await session.execute(text("SELECT PostGIS_Version()"))
            ).scalar_one()
            assert postgis_ver is not None
