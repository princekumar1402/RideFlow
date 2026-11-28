# RideFlow — Database Integration & Architecture Guide

> **Milestone 3** — Production-ready Asynchronous Database Architecture with PostgreSQL, PostGIS, SQLAlchemy 2.x, and Alembic.

---

## Architecture Overview

RideFlow utilizes an **asynchronous database access layer** built with **SQLAlchemy 2.x** and **asyncpg**, backed by **PostgreSQL 16 + PostGIS 3.5** running in Docker.

```
FastAPI Request
      │
      ▼
Depends(get_db_session)
      │
      ▼
AsyncSession ────► AsyncEngine (Connection Pool) ────► asyncpg ────► PostgreSQL (port 5436)
      │
      ▼
Yield to Route Handler
      │ (auto rollback on uncaught error)
      ▼
session.close()
```

### Key Components

| Component | Technology | Role |
|:----------|:-----------|:-----|
| **Database Server** | PostgreSQL 16 + PostGIS 3.5 | Relational & geospatial storage (container `rideflow_postgres` on host port `5436`) |
| **Database Driver** | `asyncpg` (v0.30.0) | High-throughput asynchronous PostgreSQL driver |
| **ORM / Core** | `SQLAlchemy` (v2.0.36) | Modern 2.x async ORM and query builder |
| **Migrations** | `Alembic` (v1.14.0) | Asynchronous schema revision control |
| **Session Provider** | `async_sessionmaker` | Scoped session generator with context management |

---

## Connection Configuration

Database configuration is managed through [`app.core.config.Settings`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/core/config.py) and loaded from `.env`:

```ini
POSTGRES_HOST=localhost
POSTGRES_PORT=5436
POSTGRES_DB=rideflow
POSTGRES_USER=rideflow_user
POSTGRES_PASSWORD=rideflow_dev_password_2026

DATABASE_URL=postgresql+asyncpg://rideflow_user:rideflow_dev_password_2026@localhost:5436/rideflow
DATABASE_URL_SYNC=postgresql://rideflow_user:rideflow_dev_password_2026@localhost:5436/rideflow
```

### Security & Sanitization
The application provides a computed property `settings.masked_database_url` that replaces the raw password with `***` for safe logging:
```
postgresql+asyncpg://rideflow_user:***@localhost:5436/rideflow
```

---

## Database Session Lifecycle

Session management is defined in [`app.database.session`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/database/session.py):

1. **Connection Pooling:**
   - In production and development (`APP_ENV=development`): Uses `AsyncAdaptedQueuePool` (`pool_size=5`, `max_overflow=10`, `pool_timeout=30`, `pool_pre_ping=True`).
   - In test runs (`APP_ENV=testing`): Automatically switches to `NullPool` to prevent asyncpg connection objects from leaking across different pytest event loops.
2. **FastAPI Dependency Injection:**
   ```python
   async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
       async with async_session_factory() as session:
           try:
               yield session
           except Exception:
               await session.rollback()
               raise
           finally:
               await session.close()
   ```
3. **Application Lifespan:**
   FastAPI's lifespan manager in [`app.main`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/main.py) ensures clean resource disposal:
   ```python
   @asynccontextmanager
   async def lifespan(app: FastAPI):
       # Startup: Log sanitized DB connection
       yield
       # Shutdown: Gracefully dispose of all engine connection pools
       await close_db_connection()
   ```

---

## Base Model & Declarative Conventions

Defined in [`app.database.base`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/database/base.py):

### 1. Constraint Naming Conventions
Explicit naming convention eliminates dialect-specific anonymous constraint names and makes Alembic migrations predictable:
- **Primary keys:** `pk_%(table_name)s`
- **Foreign keys:** `fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s`
- **Unique constraints:** `uq_%(table_name)s_%(column_0_name)s`
- **Check constraints:** `ck_%(table_name)s_%(constraint_name)s`
- **Indexes:** `ix_%(column_0_label)s`

### 2. Standard Mixins
- **`UUIDPrimaryKeyMixin`:** Provides UUID v4 primary keys (`id: uuid.UUID`) generated via Python's `uuid.uuid4` on the client side and PostgreSQL's `gen_random_uuid()` on the server side.
- **`TimestampMixin`:** Provides timezone-aware UTC timestamps (`created_at` and `updated_at`) using `DateTime(timezone=True)` and `server_default=func.now()`.

---

## Foundational Model: `SystemAudit`

Defined in [`app.database.models`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/database/models.py):

```python
class SystemAudit(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "system_audits"

    event_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), nullable=False)
    details: Mapped[str | None] = mapped_column(String(255), nullable=True)
```

Table schema verified in PostgreSQL:
```sql
Table "public.system_audits"
- id: uuid (PRIMARY KEY, default gen_random_uuid())
- event_name: character varying(100) (INDEX ix_system_audits_event_name)
- status: character varying(50)
- details: character varying(255)
- created_at: timestamp with time zone (default now())
- updated_at: timestamp with time zone (default now())
```

---

## Alembic Migration Workflow

Alembic is configured at [`backend/alembic.ini`](file:///c:/Users/hp/Desktop/RideFlow/backend/alembic.ini) and [`backend/migrations/env.py`](file:///c:/Users/hp/Desktop/RideFlow/backend/migrations/env.py).

### PostGIS Filter Safeguard
`env.py` includes an `include_object` hook to prevent Alembic autogeneration from attempting to drop or modify PostGIS internal tables (`spatial_ref_sys`, `topology`, `layer`, `geometry_columns`, `geography_columns`).

### Useful Migration Commands (PowerShell)

From `RideFlow/backend`:

```powershell
# Check current revision status
.\.venv\Scripts\alembic.exe current

# Generate a new autogenerated migration
.\.venv\Scripts\alembic.exe revision --autogenerate -m "describe_changes"

# Apply pending migrations
.\.venv\Scripts\alembic.exe upgrade head

# Roll back the most recent migration
.\.venv\Scripts\alembic.exe downgrade -1

# Show migration history
.\.venv\Scripts\alembic.exe history --verbose
```

---

## Inspecting Database Tables & Extensions

```powershell
# Connect to PostgreSQL container CLI
docker exec -it rideflow_postgres psql -U rideflow_user -d rideflow

# Describe system_audits table
docker exec rideflow_postgres psql -U rideflow_user -d rideflow -c "\d+ system_audits"

# Check Alembic version table
docker exec rideflow_postgres psql -U rideflow_user -d rideflow -c "SELECT * FROM alembic_version;"

# Verify PostGIS extension version
docker exec rideflow_postgres psql -U rideflow_user -d rideflow -c "SELECT PostGIS_Full_Version();"
```

---

## Health Check Endpoint: `/api/v1/health`

The enhanced health endpoint at [`app/api/v1/endpoints/health.py`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/api/v1/endpoints/health.py) executes a real asynchronous probe (`SELECT 1`):

### Healthy Response (HTTP 200)
```json
{
  "status": "healthy",
  "version": "0.1.0",
  "environment": "development",
  "services": {
    "database": "connected"
  }
}
```

### Unhealthy Response (HTTP 503)
When database connectivity fails, it returns HTTP 503 with sanitized status without leaking internal hostnames, credentials, or Python stack traces:
```json
{
  "status": "degraded",
  "version": "0.1.0",
  "environment": "development",
  "services": {
    "database": "unreachable"
  }
}
```

---

## Testing Strategy & Isolation

All tests are located under [`backend/tests`](file:///c:/Users/hp/Desktop/RideFlow/backend/tests):
- [`test_main.py`](file:///c:/Users/hp/Desktop/RideFlow/backend/tests/test_main.py): Root and general API health checks.
- [`test_database.py`](file:///c:/Users/hp/Desktop/RideFlow/backend/tests/test_database.py): Database configuration, base model conventions, async connection, session dependency, and health check degradation.

### Safe Test Data Isolation
1. **Zero Database Pollution:** Tests that insert records (such as `test_insert_and_read_system_audit_record`) execute within an isolated session and issue `await session.rollback()` in a `finally` block, leaving zero persistent test records in the database.
2. **Never Destructive:** No tables are dropped, truncated, or recreated during test execution.
3. **No Connection Leakage:** `conftest.py` sets `APP_ENV = "testing"`, enabling `NullPool` during test runs so asyncpg connections do not leak across pytest event loops.

### Running Tests (PowerShell)

```powershell
# From RideFlow/backend
$env:ANYIO_BACKEND = "asyncio"
.\.venv\Scripts\python.exe -m pytest tests/ -v -p no:anyio
```
