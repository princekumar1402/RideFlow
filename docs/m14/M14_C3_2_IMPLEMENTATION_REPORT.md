# RideFlow M14C.3.2 — Implementation Report

**Milestone:** M14C.3.2 — Dispatch Offer Lifecycle, Driver Decline, Atomic Acceptance & Expiry Worker  
**Branch:** `feat/m14-backend-completion`  
**Alembic Head:** `f14c3a0d9e06` (revises `e14c2a0d9e05`)  
**Status:** Implemented & Targeted Tests Passing  

---

## 1. Implementation Summary

Implemented the complete M14C.3.2 dispatch offer lifecycle in accordance with the approved M14C.3.1 architecture review:

- **30s Offer TTL & 5-Attempt Lifetime Cap:** Configurable via `DISPATCH_OFFER_TTL_SECONDS = 30` and `DISPATCH_MAX_CANDIDATE_ATTEMPTS = 5` in `backend/app/core/config.py`.
- **Offer Creation & Exclusion:** `DispatchService._assign_next_candidate_in_tx()` creates `RideDispatchAttempt(outcome='offered')` rows, sets `offer_expires_at = now + 30s`, excludes previously attempted drivers for that `ride_request_id`, enforces the 5-attempt lifetime limit across dispatches, and emits `dispatch.offer_created` or `dispatch.no_drivers_found` via the transactional outbox.
- **Driver Offer Listing:** `GET /api/v1/drivers/me/offers` returns active, unexpired `matched` offers assigned to the authenticated driver without exposing passenger email or unmasked phone numbers.
- **Driver Decline & Cascade:** `POST /api/v1/dispatch/{dispatch_id}/decline` records `outcome='declined'` + optional reason, cancels any unaccepted `created` trip, immediately cascades to the next eligible driver, and returns a privacy-safe `DispatchDeclineResponse` without exposing the next driver's identity.
- **Atomic Acceptance & Two-Step Expiry:** `POST /api/v1/dispatch/{dispatch_id}/accept` atomically creates and accepts the `Trip` in a single transaction. Existing two-step `POST /trips/from-dispatch/{dispatch_id}` and `TripService.accept_trip` remain compatible and now also enforce `offer_expires_at > now` and `RideDispatchAttempt` state.
- **Expiry Worker:** `backend/app/modules/dispatch/expiry_worker.py` (`DispatchExpiryWorker` + `compose.yaml` `dispatch_expiry_worker` under `profiles: ["workers"]`) sweeps expired offers without holding locks during discovery and processes each offer under canonical lock order (`RideRequest -> RideDispatch -> DriverProfile -> Trip`).

---

## 2. Database Migration & Schema Changes

**Migration:** `backend/migrations/versions/f14c3a0d9e06_add_dispatch_offer_expiry_and_attempts.py` (revises `e14c2a0d9e05`):
- Extended `ride_dispatches`:
  - Added `offer_expires_at` (`DateTime(timezone=True)`, nullable).
  - Added partial index `ix_ride_dispatches_matched_offer_expires_at` on `(offer_expires_at)` `WHERE status = 'matched' AND offer_expires_at IS NOT NULL`.
- Created `dispatch_attempt_outcome` enum (`offered`, `declined`, `expired`, `accepted`, `cancelled`) and `ride_dispatch_attempts` table:
  - `id` (UUID PK), `ride_request_id` (FK `CASCADE`), `dispatch_id` (FK `CASCADE`), `driver_profile_id` (FK `CASCADE`), `attempt_number` (`SmallInteger`), `outcome`, `reason` (`String(255)`), `offered_at`, `expires_at`, `responded_at`, `created_at`, `updated_at`.
  - Constraints & indexes: `uq_ride_dispatch_attempts_ride_driver`, `uq_ride_dispatch_attempts_ride_attempt_num`, `ck_ride_dispatch_attempts_attempt_number_range` (`attempt_number >= 1 AND attempt_number <= 5`), and `ix_ride_dispatch_attempts_dispatch_outcome`.

---

## 3. New & Modified API Endpoints

| Method & Path | Auth | Request / Response | Notes |
|---|---|---|---|
| `GET /api/v1/drivers/me/offers` | `require_driver` | `DriverOfferListResponse` (`{ items, total }`) | Returns active unexpired `matched` offers; masked passenger display name only. |
| `POST /api/v1/dispatch/{dispatch_id}/decline` | `require_driver` | `DispatchDeclineRequest` -> `DispatchDeclineResponse` | Records `declined` attempt, cascades reassignment, never exposes next driver ID. |
| `POST /api/v1/dispatch/{dispatch_id}/accept` | `require_driver` | `TripRead` (`status="accepted"`) | Atomic single-transaction offer acceptance; `409` on expired/declined/conflict. |
| `POST /api/v1/trips/from-dispatch/{dispatch_id}`, `POST /api/v1/trips/{trip_id}/accept` | `get_current_user` / `require_driver` | `TripRead` | Preserved two-step compatibility; now rejects expired or responded offers with `409`. |
| `DispatchRead` endpoints | Existing RBAC | `DispatchRead` | Extended with optional `offer_expires_at` and `attempt_count`. |

---

## 4. Offer Lifecycle & State Transitions

1. `request_dispatch` -> `MATCHED` (`offer_expires_at = now + 30s`, `attempt_number = 1..5`, `outcome = 'offered'`).
2. `accept_offer` (or two-step `accept_trip`) -> `Trip(status='accepted')`, `attempt.outcome = 'accepted'`, `responded_at = now`, `emit_driver_assigned_in_tx`.
3. `decline_offer` -> `attempt.outcome = 'declined'`, cancels `created` `Trip` if any, cascades to next candidate (or `no_drivers_found` if exhausted or `attempts >= 5`).
4. `expire_single_offer` (worker) -> `attempt.outcome = 'expired'`, emits `dispatch.offer_expired`, cascades to next candidate (or `no_drivers_found` / `ride_expired`).
5. `cancel_dispatch` / `cancel_ride_request` / `cancel_trip` / `deactivate_account` -> marks open `offered` attempt `cancelled` (`responded_at = now`).

---

## 5. Expiry Worker Design & Lock-Order Safety

- Implemented in `backend/app/modules/dispatch/expiry_worker.py` (`DispatchExpiryWorker`, `run_worker_loop`, CLI `--poll-interval 2.0 --batch-size 25 --once`).
- **Deadlock Prevention:** `list_expired_matched_dispatch_ids()` discovers `(dispatch_id, ride_request_id)` pairs **without** acquiring row locks. `expire_single_offer()` then opens a per-item transaction and acquires locks strictly in canonical order: `RideRequest` -> `RideDispatch` -> `DriverProfile` -> `Trip`, re-checking `dispatch.status == 'matched' AND offer_expires_at <= now` under lock.
- Handles `SIGINT`/`SIGTERM` gracefully and closes DB connections cleanly.
- Added `dispatch_expiry_worker` service under `profiles: ["workers"]` in `compose.yaml`.

---

## 6. Cancellation & Deactivation Integration

- Updated `DispatchService.cancel_dispatch`, `RideService.cancel_ride_request`, `TripService.cancel_trip`, and `UserService.deactivate_account` so any open `offered` `RideDispatchAttempt` is atomically marked `cancelled` with `responded_at = now` inside the same transaction.
- Cancelled or deactivated rides/offers cannot be accepted (`409`) or reassigned by the expiry worker.

---

## 7. Tests Executed & Exact Results (`APP_ENV=testing`, `rideflow_test`)

Executed targeted M14C.3.2 and regression suites (`tests/test_m14c3_dispatch_offers.py`, `tests/test_dispatch_phase3.py`, `tests/test_trips_phase1.py`, `tests/test_trips_phase4.py`, `tests/test_m14c2_ride_dispatch_trip.py`):

- **Result:** **42 passed in 113.52s (0:01:53)**, 0 failed, 0 skipped.
- Covered: migration constraints (`attempt_number` 1..5, unique `(ride, driver)`), offer creation & outbox atomicity, `GET /drivers/me/offers` isolation & PII masking, decline cascade & privacy, 5-attempt lifetime cap, atomic & two-step acceptance + expiry rejection (`409`), `DispatchExpiryWorker` sweep & graceful shutdown, and concurrency races (accept vs expiry, passenger cancel vs decline, deactivation vs accept, dual workers).

*(Per M14C.3.2 instructions, the full 350+ backend test suite was not run at this stage.)*

---

## 8. Alembic & Diff Verification

- `alembic upgrade head` -> `downgrade -1` -> `upgrade head`: **PASSED**
- `alembic current`: `f14c3a0d9e06 (head)`
- `alembic check`: `No new upgrade operations detected.`
- `git diff --check`: exited with code `0`.

---

## 9. Files Changed

**Created:**
- `backend/migrations/versions/f14c3a0d9e06_add_dispatch_offer_expiry_and_attempts.py`
- `backend/app/modules/dispatch/expiry_worker.py`
- `backend/tests/test_m14c3_dispatch_offers.py`
- `docs/m14/M14_C3_2_IMPLEMENTATION_REPORT.md`

**Modified:**
- `backend/app/core/config.py`
- `backend/app/modules/dispatch/models.py`
- `backend/app/modules/dispatch/schemas.py`
- `backend/app/modules/dispatch/repository.py`
- `backend/app/modules/dispatch/service.py`
- `backend/app/modules/dispatch/router.py`
- `backend/app/modules/drivers/router.py`
- `backend/app/modules/rides/service.py`
- `backend/app/modules/trips/service.py`
- `backend/app/modules/users/service.py`
- `backend/app/modules/notifications/templates.py`
- `backend/app/modules/notifications/events.py`
- `compose.yaml`

---

## 10. Remaining Risks & Limitations

- Full backend regression suite (~16 minutes) has not yet been re-run after M14C.3.2 (deferred to final verification after review).
- Frontend integration for `GET /drivers/me/offers`, `POST /dispatch/{id}/decline`, and `POST /dispatch/{id}/accept` is deferred to M14C.5.

---

## 11. Git Status Confirmation

- Branch: `feat/m14-backend-completion`.
- All M14A, M14B, and M14C.2 uncommitted changes remain preserved.
- No files were staged, committed, pushed, merged, reset, or stashed.
