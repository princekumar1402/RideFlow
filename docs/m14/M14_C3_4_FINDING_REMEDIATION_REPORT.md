# RideFlow M14C.3.4 — Finding Remediation Report

**Branch:** `feat/m14-backend-completion`  
**Alembic Head:** `a14c3b0d9e07` (revises `f14c3a0d9e06`)  
**Status:** Remediated & Targeted Verification Passing  

---

## 1. Root Cause of `F-M14C3-01`

When a driver called the legacy two-step endpoint `POST /api/v1/trips/from-dispatch/{dispatch_id}`, `TripService.create_trip_from_dispatch` created `Trip(status='created')` linked to `ride_request_id` and `dispatch_id`. If that driver then declined (`POST /api/v1/dispatch/{dispatch_id}/decline`) or timed out (`DispatchExpiryWorker`), the `created` `Trip` was marked `cancelled`, while the same `RideDispatch` was reassigned to Driver 2. Because `trips` had unconditional unique constraints (`uq_trips_ride_request_id` and `uq_trips_dispatch_id`), and `get_by_dispatch_id` / `get_by_ride_request_id` returned cancelled trips, Driver 2 was blocked from creating or accepting a fresh `Trip`.

---

## 2. Database Uniqueness Changes

**Migration:** `backend/migrations/versions/a14c3b0d9e07_partial_unique_trips_for_non_cancelled.py` (revises `f14c3a0d9e06`):
- Dropped unconditional unique constraints `uq_trips_dispatch_id` and `uq_trips_ride_request_id` on `trips`.
- Created partial unique indexes:
  - `uq_trips_ride_request_id_active` on `trips(ride_request_id)` `WHERE status <> 'cancelled'`
  - `uq_trips_dispatch_id_active` on `trips(dispatch_id)` `WHERE status <> 'cancelled'`
- **Safe Downgrade:** Checks for duplicate `ride_request_id` or `dispatch_id` rows before dropping the partial indexes and raises an explicit `RuntimeError` if historical multiple-cancelled rows exist (never deleting user data automatically).
- Updated `Trip` ORM metadata in `backend/app/modules/trips/models.py` to match (`alembic check` passes with no drift).

---

## 3. Trip Creation & Reassignment Changes

- **`TripRepository` (`backend/app/modules/trips/repository.py`):**
  - Added `get_non_cancelled_by_ride_request_id_for_update()` and `get_non_cancelled_by_dispatch_id_for_update()` filtering `Trip.status != TripStatus.CANCELLED`.
  - Updated `get_by_ride_request_id()` and `get_by_dispatch_id()` to order non-cancelled trips first (`(Trip.status == TripStatus.CANCELLED).asc(), Trip.created_at.desc(), Trip.id.desc()`).
- **`TripService.create_trip_from_dispatch` (`backend/app/modules/trips/service.py`):**
  - Uses `get_non_cancelled_by_dispatch_id_for_update` and `get_non_cancelled_by_ride_request_id_for_update` so cancelled legacy trips never block a reassigned driver and are never returned as active trips.
- **`DispatchService.accept_offer` (`backend/app/modules/dispatch/service.py`):**
  - Uses `get_non_cancelled_by_dispatch_id_for_update` and `get_non_cancelled_by_ride_request_id_for_update`, allowing atomic acceptance even if a previous driver created and cancelled a legacy `Trip(status='created')`.
- Preserved canonical lock order `RideRequest -> RideDispatch -> DriverProfile -> Trip`.

---

## 4. Historical Cancelled-Trip Preservation

- Cancelled `Trip` rows are never deleted or modified when a new `Trip` is created for a reassigned offer; both the historical cancelled row and the new active/completed row remain intact in `trips`.

---

## 5. Configuration Validation for `F-M14C3-02`

- Added `validate_dispatch_settings` model validator in `backend/app/core/config.py` enforcing `1 <= DISPATCH_MAX_CANDIDATE_ATTEMPTS <= 5` (matching `ck_ride_dispatch_attempts_attempt_number_range`), with clear documentation of the database-enforced maximum of `5`.

---

## 6. Files Changed

**Created:**
- `backend/migrations/versions/a14c3b0d9e07_partial_unique_trips_for_non_cancelled.py`
- `docs/m14/M14_C3_4_FINDING_REMEDIATION_REPORT.md`

**Modified:**
- `backend/app/core/config.py`
- `backend/app/modules/trips/models.py`
- `backend/app/modules/trips/repository.py`
- `backend/app/modules/trips/service.py`
- `backend/app/modules/dispatch/service.py`
- `backend/tests/test_m14c3_dispatch_offers.py`
- `backend/tests/test_trips_phase1.py`

---

## 7. New Tests & Exact Results (`APP_ENV=testing`, `rideflow_test`)

- Added `test_f_m14c3_01_legacy_created_trip_decline_and_expiry_reassignment` and `test_f_m14c3_02_dispatch_max_attempts_config_bounds` in `backend/tests/test_m14c3_dispatch_offers.py`.
- Updated `test_rejects_offline_driver_and_duplicate_trip_for_ride` in `backend/tests/test_trips_phase1.py` to verify the partial-unique non-cancelled invariant.
- **Targeted Regression Run** (`test_m14c3_dispatch_offers.py`, `test_dispatch_phase3.py`, `test_trips_phase1.py`, `test_trips_phase4.py`, `test_m14c2_ride_dispatch_trip.py`):
  - **44 passed in 122.43s (0:02:02)**, 0 failed, 0 skipped.

---

## 8. Alembic & Diff Verification

- `alembic upgrade head` -> `downgrade -1` -> `upgrade head`: **PASSED**
- `alembic current`: `a14c3b0d9e07 (head)`
- `alembic check`: `No new upgrade operations detected.`
- `git diff --check`: exited with code `0`.

---

## 9. Remaining Risks & Limitations

- Full 350+ backend test suite remains deferred until explicitly requested for final M14C verification.
- Frontend integration for M14C.3 offer endpoints remains deferred to M14C.5.

---

## 10. Git Status Confirmation

- Branch: `feat/m14-backend-completion`.
- All M14A, M14B, M14C.2, and M14C.3.2 uncommitted work remains preserved; no files were staged, committed, pushed, merged, reset, or stashed.
