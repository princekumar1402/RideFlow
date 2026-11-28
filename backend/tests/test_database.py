"""
RideFlow — Database Integration & Unit Tests (Milestone 3)

Tests:
1. Configuration & Security (credential masking, pooling defaults)
2. Base Model & Metadata (naming conventions, UUID primary keys, timestamps)
3. Async Database CRUD & Persistence (safe transaction rollback isolation)
4. Health check endpoint (connected vs degraded/unreachable)
"""

from datetime import datetime, timezone
import uuid
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, settings
from app.database.base import Base, POSTGRES_NAMING_CONVENTION
from app.database.models import SystemAudit
from app.database.session import async_session_factory, get_db_session
from app.main import app


# ---------------------------------------------------------------------------
# Unit Tests: Configuration & Security
# ---------------------------------------------------------------------------
class TestDatabaseConfiguration:
    def test_database_url_configured(self):
        """DATABASE_URL should point to the RideFlow PostgreSQL container (port 5436)."""
        assert "5436" in settings.DATABASE_URL
        assert "postgresql+asyncpg://" in settings.DATABASE_URL
        assert "rideflow" in settings.DATABASE_URL

    def test_masked_database_url_hides_password(self):
        """masked_database_url property must redact passwords completely."""
        raw_url = "postgresql+asyncpg://myuser:supersecretpass@localhost:5436/mydb"
        test_settings = Settings(DATABASE_URL=raw_url)
        masked = test_settings.masked_database_url

        assert "supersecretpass" not in masked
        assert ":***@" in masked
        assert "myuser" in masked
        assert "5436" in masked

    def test_pool_settings_defaults(self):
        """Connection pool settings should have sensible defaults for development."""
        assert settings.DB_POOL_SIZE >= 5
        assert settings.DB_MAX_OVERFLOW >= 5
        assert settings.DB_POOL_TIMEOUT >= 10


# ---------------------------------------------------------------------------
# Unit Tests: Declarative Base & Naming Conventions
# ---------------------------------------------------------------------------
class TestDeclarativeBaseConventions:
    def test_naming_convention_registered(self):
        """Base metadata should carry the explicit PostgreSQL naming conventions."""
        assert Base.metadata.naming_convention == POSTGRES_NAMING_CONVENTION
        assert "pk" in Base.metadata.naming_convention
        assert "fk" in Base.metadata.naming_convention
        assert "ix" in Base.metadata.naming_convention

    def test_system_audit_model_definition(self):
        """SystemAudit model should define expected columns, types, and primary key."""
        table = SystemAudit.__table__
        assert table.name == "system_audits"
        assert "id" in table.c
        assert "event_name" in table.c
        assert "status" in table.c
        assert "created_at" in table.c
        assert "updated_at" in table.c
        assert table.c.id.primary_key is True


# ---------------------------------------------------------------------------
# Integration Tests: Async Session & Safe Database Persistence
#
# Isolation Strategy:
# Each integration test performs operations in a dedicated AsyncSession.
# Any inserted records use unique test event identifiers and are either
# rolled back or explicitly cleaned up at fixture exit, ensuring the main
# development database is never polluted or modified.
# ---------------------------------------------------------------------------
class TestDatabaseIntegration:
    @pytest.mark.asyncio
    async def test_async_connection_liveness(self):
        """Verify that the async engine can execute a SELECT 1 ping against PostgreSQL."""
        async with async_session_factory() as session:
            result = await session.execute(text("SELECT 1"))
            assert result.scalar_one() == 1

    @pytest.mark.asyncio
    async def test_session_dependency_yields_active_session(self):
        """FastAPI get_db_session dependency should yield an active AsyncSession."""
        gen = get_db_session()
        session = await anext(gen)
        try:
            assert isinstance(session, AsyncSession)
            assert session.is_active
        finally:
            await gen.aclose()

    @pytest.mark.asyncio
    async def test_insert_and_read_system_audit_record(self):
        """
        Verify async insert and query operations on the foundational SystemAudit model.
        Uses rollback-based isolation to leave zero persistent test data in the DB.
        """
        test_event = f"test_milestone_3_{uuid.uuid4().hex[:8]}"

        async with async_session_factory() as session:
            try:
                # 1. Insert a test record
                record = SystemAudit(
                    event_name=test_event,
                    status="verified",
                    details="Automated Milestone 3 verification test",
                )
                session.add(record)
                await session.flush()  # Flushes to DB, generates UUID and default timestamps

                # Verify properties populated
                assert isinstance(record.id, uuid.UUID)
                assert record.event_name == test_event
                assert record.status == "verified"
                assert isinstance(record.created_at, datetime)
                assert isinstance(record.updated_at, datetime)
                assert record.created_at.tzinfo == timezone.utc or record.created_at.tzinfo is not None

                # 2. Query record back
                query = select(SystemAudit).where(SystemAudit.id == record.id)
                db_record = (await session.execute(query)).scalar_one_or_none()
                assert db_record is not None
                assert db_record.id == record.id
                assert db_record.event_name == test_event
            finally:
                # Rollback ensures test data is never permanently persisted
                await session.rollback()

    @pytest.mark.asyncio
    async def test_updated_at_advances_on_record_update(self):
        """
        Verify that updated_at timestamp advances when a model record is modified
        and flushed to PostgreSQL.
        """
        import asyncio

        test_event = f"test_timestamp_{uuid.uuid4().hex[:8]}"

        async with async_session_factory() as session:
            try:
                record = SystemAudit(
                    event_name=test_event,
                    status="initial",
                    details="Timestamp advancement check",
                )
                session.add(record)
                await session.flush()

                initial_created_at = record.created_at
                initial_updated_at = record.updated_at

                # Wait slightly to ensure system clock advances
                await asyncio.sleep(0.05)

                # Update record attribute and flush
                record.status = "modified"
                await session.flush()

                # Refresh from DB to verify persistence of updated timestamp
                await session.refresh(record)

                assert record.status == "modified"
                assert record.created_at == initial_created_at
                assert record.updated_at > initial_updated_at
            finally:
                await session.rollback()


# ---------------------------------------------------------------------------
# Integration Tests: Health Endpoint with Database Verification
# ---------------------------------------------------------------------------
class TestHealthEndpointDatabaseIntegration:
    @pytest.mark.asyncio
    async def test_health_check_returns_database_connected(self):
        """
        GET /api/v1/health should return 200 OK and report database: connected
        when PostgreSQL is reachable.
        """
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/api/v1/health")
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "healthy"
            assert data["services"]["database"] == "connected"
            assert data["version"] == settings.APP_VERSION

    @pytest.mark.asyncio
    async def test_health_check_handles_database_failure_gracefully(self):
        """
        GET /api/v1/health should return 503 degraded and never leak internal
        error details or credentials when the database probe fails.
        """
        # Create a mock session that yields but fails when executing SQL queries
        class MockFailingSession:
            async def execute(self, *args, **kwargs):
                raise ConnectionRefusedError("Simulated database connection drop")

        async def mock_failing_db_session():
            yield MockFailingSession()

        app.dependency_overrides[get_db_session] = mock_failing_db_session
        try:
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get("/api/v1/health")
                assert response.status_code == 503
                data = response.json()
                assert data["status"] == "degraded"
                assert data["services"]["database"] == "unreachable"
                # Ensure no secrets or internal trace details in payload
                assert "password" not in str(data).lower()
                assert "traceback" not in str(data).lower()
                assert "connectionrefused" not in str(data).lower()
        finally:
            app.dependency_overrides.clear()
