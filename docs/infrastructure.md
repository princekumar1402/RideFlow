# RideFlow — Infrastructure Guide

> **Milestone 2** — Local development infrastructure via Docker Compose.
> No production deployment configuration is covered here.

---

## Overview

RideFlow's backend depends on two infrastructure services, both managed by Docker Compose:

| Service | Image | Host Port | Container Port | Purpose |
|:--------|:------|:---------:|:--------------:|:--------|
| PostgreSQL + PostGIS | `postgis/postgis:16-3.5` | **5436** | 5432 | Primary database |
| Redis | `redis:7-alpine` | **6380** | 6379 | Cache, pub/sub, task queues |

> **Why these ports?**  Port 5432 is the native Windows PostgreSQL 18.  
> Ports 5433 and 6379 are occupied by another project (`campusOS`).  
> RideFlow uses 5436 and 6380 to coexist without conflicts.

---

## Why PostgreSQL + PostGIS?

Standard PostgreSQL stores relational data (users, rides, payments).  
**PostGIS** adds:

- **Geometry columns** (`GEOMETRY`, `GEOGRAPHY`) — store driver and rider coordinates natively
- **Spatial indexing** (`GIST`) — sub-millisecond "find all drivers within 2 km" queries
- **Spatial functions** — `ST_Distance`, `ST_DWithin`, `ST_Within`, `ST_GeomFromText`
- **GeoJSON support** — serialize location data directly for the API

This avoids maintaining a separate geospatial service and keeps driver dispatch queries inside the database transaction boundary.

---

## Why Redis?

| Use case | Detail |
|:---------|:-------|
| **Driver location cache** | Live lat/lng stored as Redis hashes with TTL; avoids hammering PostgreSQL on every GPS update |
| **Ride-matching pub/sub** | Driver availability channels; riders subscribe, drivers publish |
| **Rate limiting** | Per-user sliding window counters |
| **Session management** | JWT refresh token store (revocation list) |
| **Background task queues** | ARQ (or Celery) broker for async jobs (notifications, billing) |
| **WebSocket coordination** | Shared state between multiple API workers (Milestone 5) |

---

## First-time Setup

```powershell
# 1. Copy the example env file and fill in your passwords
cp .env.example .env
# Edit .env — set POSTGRES_PASSWORD and optionally REDIS_PASSWORD

# 2. Start services (pulls images on first run)
docker compose up -d

# 3. Verify health
docker compose ps
```

---

## Docker Compose Commands

### Start services

```powershell
docker compose up -d                  # start all services, background
docker compose up -d postgres         # start only PostgreSQL
docker compose up -d redis            # start only Redis
```

### Stop services (data preserved)

```powershell
docker compose down                   # stop containers, keep volumes
docker compose stop postgres          # stop only PostgreSQL
```

### ⚠ Full reset (DESTROYS ALL DATA)

```powershell
docker compose down -v                # stop + delete volumes — ALL data lost
```

### Pull latest images without starting

```powershell
docker compose pull
```

---

## Inspecting Containers

```powershell
# Status and health of all RideFlow containers
docker compose ps

# Detailed info (port bindings, mounts, health)
docker inspect rideflow_postgres
docker inspect rideflow_redis

# Resource usage
docker stats rideflow_postgres rideflow_redis
```

---

## Viewing Logs

```powershell
# All services, follow
docker compose logs -f

# PostgreSQL only
docker compose logs -f postgres

# Redis only
docker compose logs -f redis

# Last 50 lines of PostgreSQL
docker compose logs --tail=50 postgres
```

---

## Verifying Database Health

```powershell
# 1. Check container health status
docker compose ps

# 2. Connect with psql (uses host port 5436)
docker exec -it rideflow_postgres psql -U rideflow_user -d rideflow

# 3. Quick connection test from host (requires psql on PATH)
psql -h localhost -p 5436 -U rideflow_user -d rideflow -c "\conninfo"
```

---

## Verifying PostGIS

```powershell
# Inside the container
docker exec -it rideflow_postgres psql -U rideflow_user -d rideflow -c "SELECT PostGIS_Full_Version();"

# List all installed extensions
docker exec -it rideflow_postgres psql -U rideflow_user -d rideflow -c "\dx"
```

Expected output includes `postgis`, `postgis_topology`, `uuid-ossp`, `pgcrypto`.

---

## Verifying Redis Health

```powershell
# PING from inside the container
docker exec -it rideflow_redis redis-cli -p 6379 ping
# Expected: PONG

# PING from host (requires redis-cli on PATH, or use Docker)
docker exec -it rideflow_redis redis-cli ping

# Check Redis info
docker exec -it rideflow_redis redis-cli info server | Select-String "redis_version"
```

---

## Resetting the Development Database Safely

> Use this when you want a clean slate **without** affecting Redis or other projects.

```powershell
# 1. Stop only PostgreSQL container
docker compose stop postgres

# 2. Remove only the PostgreSQL volume
docker volume rm rideflow_postgres_data

# 3. Restart — PostgreSQL will re-initialise from the init scripts
docker compose up -d postgres

# 4. Verify PostGIS is re-created
docker exec -it rideflow_postgres psql -U rideflow_user -d rideflow -c "\dx"
```

---

## Connection Strings

For local development, use these in your `.env` file:

```dotenv
# Async (FastAPI / SQLAlchemy async engine)
DATABASE_URL=postgresql+asyncpg://rideflow_user:<password>@localhost:5436/rideflow

# Sync (Alembic migrations)
DATABASE_URL_SYNC=postgresql://rideflow_user:<password>@localhost:5436/rideflow

# Redis
REDIS_URL=redis://:@localhost:6380/0
```

---

## Volume Reference

| Volume name | Mounted at (container) | Purpose |
|:------------|:----------------------|:--------|
| `rideflow_postgres_data` | `/var/lib/postgresql/data` | All PostgreSQL data files |
| `rideflow_redis_data` | `/data` | Redis AOF persistence file |

---

## Network Reference

All RideFlow containers share the `rideflow_net` bridge network.  
Services communicate by **service name** (e.g., `postgres:5432`, `redis:6379`).  
When the FastAPI backend is containerised (Milestone 6), it joins this same network.

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|:--------|:-------------|:----|
| `port is already allocated` | Another container on same host port | Check `docker ps`; adjust port in `compose.yaml` |
| `FATAL: password authentication failed` | Wrong `POSTGRES_PASSWORD` in `.env` | Fix `.env`, then `docker compose down -v` and restart |
| Container stuck in `starting` / `unhealthy` | PostGIS initdb still running | Wait 30 s; `docker compose logs postgres` |
| `NOAUTH Authentication required` | Redis password set but client not sending it | Ensure `REDIS_PASSWORD` matches in `.env` and app config |
| Data lost after `down -v` | Volume deleted | Restore from backup or re-run migrations |
