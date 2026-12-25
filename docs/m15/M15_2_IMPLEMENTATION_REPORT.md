# RideFlow M15.2 — Global Admin Operations Lists Implementation Report

**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `feat/m15-admin-governance`
**Base Commit:** `0dac4c66f93d4ff31ef7a0c552529c4d6940d3c0`
**Reference Plan:** `docs/m15/M15_2_ARCHITECTURE_REVIEW_REPORT.md`
**Database Verified Against:** `rideflow_test` (`APP_ENV=testing`)

---

## 1. Summary of Implemented Scope

M15.2 implemented the three read-only global Admin operational list endpoints and integrated them into the Admin frontend while preserving all existing UUID Direct Lookup functionality:

1. **`GET /api/v1/admin/rides` (`API-040`)**
2. **`GET /api/v1/admin/trips` (`API-041`)**
3. **`GET /api/v1/admin/dispatches` (`API-042`)**

No database migrations were introduced, no dispatch reassignment/retry mutations were added, and Passenger/Driver workflows were left untouched.

---

## 2. Backend Implementation Details

### 2.1 Schemas (`backend/app/modules/admin/schemas.py`)
Added privacy-safe list summary schemas and `PaginatedResponse[T]` aliases:
- `AdminRideSummary` / `AdminRideListResponse`:
  - `id`, `passenger_id`, `passenger_display_name`, `pickup_address`, `dropoff_address`, `ride_type`, `passenger_count`, `status`, `requested_at`, `expires_at`, `created_at`, `trip_id`, `dispatch_id`
- `AdminTripSummary` / `AdminTripListResponse`:
  - `id`, `ride_request_id`, `dispatch_id`, `passenger_id`, `driver_profile_id`, `passenger_display_name`, `driver_display_name`, `pickup_address`, `dropoff_address`, `status`, `total_amount_paise`, `accepted_at`, `started_at`, `completed_at`, `cancelled_at`, `created_at`
- `AdminDispatchSummary` / `AdminDispatchListResponse`:
  - `id`, `ride_request_id`, `driver_profile_id`, `driver_display_name`, `status`, `candidate_distance`, `attempt_count`, `latest_attempt_number`, `assigned_at`, `offer_expires_at`, `cancelled_at`, `created_at`

Excluded from all three schemas: emails, phone numbers, emergency contacts, `pickup_notes`, password hashes, and raw GPS coordinates.

### 2.2 Repository (`backend/app/modules/admin/repository.py`)
Added read-only list methods with deterministic `(created_at DESC, id DESC)` ordering, `_escape_like` on `q`, and identical filter predicates for `COUNT` and `SELECT`:
- `list_rides(...)`: joins `PassengerProfile` for `passenger_display_name`, plus `DISTINCT ON` latest-record subqueries for `trip_id` and `dispatch_id` (`latest_trip_sq`, `latest_dispatch_sq`).
- `list_trips(...)`: joins `PassengerProfile`, `DriverProfile`, `RideRequest`, and `TripFare` (`total_amount_paise`).
- `list_dispatches(...)`: joins `DriverProfile` and grouped `RideDispatchAttempt` aggregates (`attempt_stats_sq`: `COUNT(*)` as `attempt_count` and `MAX(attempt_number)` as `latest_attempt_number`).

### 2.3 Service & Router (`backend/app/modules/admin/service.py`, `backend/app/modules/admin/router.py`)
- Added `_validate_date_range(created_from, created_to)` raising `AdminComplianceValidationError` (`HTTP 422`) if `created_from > created_to`.
- Mounted `GET /api/v1/admin/rides`, `GET /api/v1/admin/trips`, and `GET /api/v1/admin/dispatches`, each protected by `Depends(require_admin)` with `limit` (`1..100`, default `20`) and `offset` (`>= 0`, default `0`).

---

## 3. Frontend Integration Details

- **`frontend/src/types/admin.ts`**: Added `AdminRideSummary`, `AdminTripSummary`, and `AdminDispatchSummary`.
- **`frontend/src/api/admin/operations.ts`**: Added `adminListRides`, `adminListTrips`, and `adminListDispatches`.
- **`frontend/src/hooks/admin/useAdminOperations.ts`**: Added `ridesList`, `tripsList`, and `dispatchesList` query keys and `useAdminRidesListQuery`, `useAdminTripsListQuery`, and `useAdminDispatchesListQuery` using `shouldRetryAdminQuery`.
- **`frontend/src/pages/admin/AdminRidesPage.tsx`**: Added `Rides List`, `Trips List`, and `Direct Lookup` tabs with search (`q`), status/ride-type filters, INR fare formatting (`formatInrFromPaise`), pagination, loading/error/empty states, `Inspect` / `Inspect Trip` handoff to `Direct Lookup`, and preserved existing Trip/Ride UUID Direct Lookup + Fare Breakdown.
- **`frontend/src/pages/admin/AdminDispatchPage.tsx`**: Added `Dispatch Queue` and `Direct Lookup` tabs with status and Ride Request UUID filters (including client-side UUID validation), attempt counts, pagination, loading/error/empty states, `Inspect` handoff to `Direct Lookup`, honest read-only queue notice (no reassign/cancel/retry buttons), and preserved existing Dispatch/Ride UUID Direct Lookup.

---

## 4. Verification Results

### 4.1 Backend M15.2 Tests (`rideflow_test`, `APP_ENV=testing`)
Command: `.\.venv\Scripts\python.exe -m pytest tests/test_m15_2_admin_operations_lists.py -v`
- Result: **4 passed** in 8.35s
- Covered: RBAC (`401`/`403`/`200`), pagination validation bounds (`limit=0`, `limit=101`, `offset=-1`), inverted date range (`422`), `q` search, all filters, deterministic `(created_at DESC, id DESC)` ordering, accurate `total`, empty results, `trip_id`/`dispatch_id`/`TripFare`/`RideDispatchAttempt` hydration, and strict PII absence.

### 4.2 Backend Regression Suite (`rideflow_test`, `APP_ENV=testing`)
Command: `.\.venv\Scripts\python.exe -m pytest tests/test_m15_1_admin_passengers.py tests/test_admin_phase4.py tests/test_m14c2_ride_dispatch_trip.py tests/test_m14c3_dispatch_offers.py -v`
- Result: **18 passed** in 82.63s (0 failed, 0 skipped).

### 4.3 Alembic Verification (`rideflow_test`, `APP_ENV=testing`)
- `alembic current`: `b15a1c0d9e08 (head)`
- `alembic heads`: `b15a1c0d9e08 (head)`
- `alembic check`: `No new upgrade operations detected.`

### 4.4 Frontend Verification
- `npm run typecheck`: **PASS** (0 errors)
- `npm run build`: **PASS** (1849 modules transformed, built in 17.04s)
- `npm test -- --run --maxWorkers=2`: **25 test files passed, 121 tests passed** (0 failed, 0 skipped)
  - New M15.2 tests in `frontend/src/test/m15_2AdminOperationsLists.test.tsx`: **2 passed**
  - Updated existing lookup tests in `frontend/src/test/adminOperations.test.tsx`: **6 passed** (updated to select the `Direct Lookup` tab and assert `GET /dispatch/` for UUID lookup validation).

### 4.5 Git Hygiene
- `git diff --check`: **PASS** (exit code 0).
- No files staged, committed, pushed, or merged; M15.1 changes and pre-existing untracked files preserved.
