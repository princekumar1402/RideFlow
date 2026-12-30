# RideFlow M18B.4 — Driver Online-Hours Tracking Implementation Report

**Milestone:** M18B.4 — Driver Online-Hours Tracking (`API-013` Part A)  
**Branch:** `main` (uncommitted working tree, following approved M18B.1 / M18B.2 / M18B.3 work)  
**Baseline Migration Head:** `d18b1a0d9e10` -> **New Head:** `e18b4a0d9e11`  
**Database Target Used for Verification:** Isolated `rideflow_test` (`APP_ENV=testing`)

---

## 1. Summary


Implemented persistent driver availability session tracking (`driver_availability_sessions`) and `Asia/Kolkata` (IST) daily online-hours analytics (`GET /api/v1/drivers/me/analytics/online-hours`) in accordance with approved business rules `D-M18B-4`.

All `ONLINE` and `ON_TRIP` durations are derived from persisted UTC session timestamps (`started_at`, `ended_at`), with at most one open session (`ended_at IS NULL`) per driver enforced by a PostgreSQL partial unique index. Open sessions are clipped dynamically at evaluation time without mutating database rows, and cross-midnight / cross-month sessions are split cleanly across `Asia/Kolkata` calendar day boundaries without double-counting.

---

## 2. Approved Business Rules Compliance (`D-M18B-4`)

| Rule | Implementation |
|---|---|
| Both `ONLINE` and `ON_TRIP` count toward online hours | `_ACTIVE_AVAILABILITY_STATUSES = {ONLINE, ON_TRIP}`; transitioning `ONLINE <-> ON_TRIP` retains the same open session. |
| Reporting timezone is `Asia/Kolkata` | `IST_ZONE` (`ZoneInfo("Asia/Kolkata")` with fixed `+05:30` fallback on Windows hosts without `tzdata`) used for windowing and daily bucketing. |
| At most one open session per driver | Partial unique index `uq_driver_open_availability_session` on `(driver_profile_id) WHERE ended_at IS NULL`. |
| Entering active state opens a session; going `OFFLINE` closes it | `sync_availability_session_in_tx()` wired into all 5 `availability_status` mutation modules inside the same DB transaction. |
| Repeated `ONLINE` / `OFFLINE` transitions do not duplicate or corrupt history | `sync_availability_session_in_tx()` guards on existing open sessions (`FOR UPDATE`) and is idempotent on repeated transitions. |
| Calculate from DB timestamps; clip open sessions at `now` without DB mutation | `compute_online_hours_from_sessions()` uses `min(raw_end, window_end_utc)` with `raw_end = ended_at or now_utc`. |
| Authenticated driver-only endpoint | `GET /api/v1/drivers/me/analytics/online-hours` protected by `require_driver`. |
| Scope boundaries respected | Earnings breakdown (`M18B.5`), dispatch, fares, payments, ledger, chat, and ride search were not altered; no frontend changes were made. |

---

## 3. Database Schema & Alembic Migration

- **Model:** `DriverAvailabilitySession` in `backend/app/modules/drivers/models.py`
  - Columns: `id` (UUID PK), `driver_profile_id` (FK `driver_profiles.id` ON DELETE CASCADE), `started_at` (TZ-aware UTC), `ended_at` (nullable TZ-aware UTC), `start_status`, `end_status`, `end_reason`, `created_at`, `updated_at`.
  - Check constraints:
    - `availability_session_start_active`: `start_status IN ('online', 'on_trip')`
    - `availability_session_end_after_start`: `ended_at IS NULL OR ended_at >= started_at`
  - Indexes:
    - `uq_driver_open_availability_session` (`UNIQUE (driver_profile_id) WHERE ended_at IS NULL`)
    - `ix_driver_availability_sessions_driver_started` (`(driver_profile_id, started_at DESC)`)
    - `ix_driver_availability_sessions_driver_ended` (`(driver_profile_id, ended_at)`)
- **Migration:** `backend/migrations/versions/e18b4a0d9e11_add_driver_availability_sessions.py` (`revises: d18b1a0d9e10`)
  - Verified on `rideflow_test`: `alembic upgrade head` -> `alembic downgrade -1` -> `alembic upgrade head` -> `alembic current` (`e18b4a0d9e11 (head)`) -> `alembic check` (`No new upgrade operations detected`).

---

## 4. Availability Transition Wiring

`sync_availability_session_in_tx()` in `backend/app/modules/drivers/sessions.py` is invoked inside the existing row-locked transactions across all modules that mutate `DriverProfile.availability_status`:

1. **`backend/app/modules/drivers/service.py`**: `update_availability` (`end_reason="driver_offline"`).
2. **`backend/app/modules/trips/service.py`**: `start_trip` (`ONLINE -> ON_TRIP`), `complete_trip` (`ON_TRIP -> ONLINE`), `cancel_trip` (`trip_cancelled_ineligible` when returning `OFFLINE`), `cancel_active_trip_for_cascade` (`cascade_force_offline` when forced `OFFLINE`).
3. **`backend/app/modules/users/service.py`**: `deactivate_account` (`end_reason="account_deactivated"`).
4. **`backend/app/modules/admin/service.py`**: `reject_driver` (`admin_driver_rejected`), `suspend_driver` (`admin_driver_suspended`), `reinstate_driver` (`admin_driver_reinstated`), `reject_vehicle` (`admin_vehicle_rejected`), `suspend_vehicle` (`admin_vehicle_suspended`).
5. **`backend/app/modules/vehicles/service.py`**: `update_vehicle` (`vehicle_compliance_updated`), `set_primary_vehicle` (`unverified_primary_vehicle`), `deactivate_vehicle` (`primary_vehicle_deactivated`).

---

## 5. API Endpoint & Schemas

- **Endpoint:** `GET /api/v1/drivers/me/analytics/online-hours` (`backend/app/modules/drivers/router.py`)
  - Query parameters: `date_from: date | None`, `date_to: date | None` (IST `YYYY-MM-DD`; defaults to trailing 7 IST days inclusive, max range `366` days).
  - Auth: `require_driver` (`401` unauthenticated, `403` non-driver, `404` missing driver profile, `422` invalid/inverted/oversized date range).
- **Schemas (`backend/app/modules/drivers/schemas.py`):**
  - `DriverDailyOnlineHoursItem`: `date`, `online_seconds`, `online_hours`
  - `DriverOnlineHoursRead`: `timezone`, `date_from`, `date_to`, `total_online_seconds`, `total_online_hours`, `currently_online`, `active_session_started_at`, `sessions_count`, `daily_breakdown`

---

## 6. Files Added / Modified for M18B.4

### Added
- `backend/app/modules/drivers/sessions.py`
- `backend/migrations/versions/e18b4a0d9e11_add_driver_availability_sessions.py`
- `backend/tests/test_m18b4_driver_online_hours.py`
- `docs/m18b/M18B_4_DRIVER_ONLINE_HOURS_IMPLEMENTATION_REPORT.md`

### Modified
- `backend/app/modules/drivers/models.py`
- `backend/app/modules/drivers/schemas.py`
- `backend/app/modules/drivers/service.py`
- `backend/app/modules/drivers/router.py`
- `backend/app/modules/trips/service.py`
- `backend/app/modules/users/service.py`
- `backend/app/modules/admin/service.py`
- `backend/app/modules/vehicles/service.py`

---

## 7. Verification Results (`rideflow_test`)

1. **Alembic Migration Round-Trip (`rideflow_test`):**
   - `alembic upgrade head` (`d18b1a0d9e10 -> e18b4a0d9e11`): **PASSED**
   - `alembic downgrade -1` (`e18b4a0d9e11 -> d18b1a0d9e10`): **PASSED**
   - `alembic upgrade head` (`d18b1a0d9e10 -> e18b4a0d9e11`): **PASSED**
   - `alembic current`: `e18b4a0d9e11 (head)`
   - `alembic check`: `No new upgrade operations detected.`
2. **M18B.4 Focused Test Suite (`tests/test_m18b4_driver_online_hours.py`):**
   - `pytest tests/test_m18b4_driver_online_hours.py -v` -> **5 passed in 8.51s**:
     - `test_availability_session_lifecycle_and_idempotency`
     - `test_partial_unique_index_and_concurrent_availability_updates`
     - `test_admin_vehicle_and_deactivation_close_open_session`
     - `test_ist_cross_midnight_cross_month_and_open_session_splitting`
     - `test_online_hours_endpoint_auth_validation_and_live_open_clipping`
3. **Regression Test Suites (`rideflow_test`):**
   - `tests/test_drivers_phase2.py`: **9 passed**
   - `tests/test_trips_phase4.py`: **12 passed**
   - `tests/test_admin_phase4.py`: **6 passed**
   - `tests/test_vehicles_phase3.py`: **7 passed**
   - (Total across regression suites: **34 passed, 0 failed**)
4. **Git Hygiene:**
   - `git diff --check`: **0 issues**
   - All changes remain uncommitted on `main`; unrelated untracked files preserved.
