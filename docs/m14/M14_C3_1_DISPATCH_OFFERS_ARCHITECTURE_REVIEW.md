# RideFlow M14C.3.1 — Dispatch Offers & Reassignment Architecture Review

**Milestone:** M14C.3.1 (Read-Only Architecture & Implementation Plan)  
**Branch:** `feat/m14-backend-completion`  
**Mode:** READ-ONLY ANALYSIS — NO APPLICATION CODE CHANGES  
**Alembic Head:** `e14c2a0d9e05`  

---

## 1. Existing Architecture Inventory

Verified directly from the current codebase:

- **Dispatch Module (`backend/app/modules/dispatch/`):**
  - `RideDispatch` (`models.py`): `id`, `ride_request_id` (FK -> `ride_requests.id`, `CASCADE`), `driver_profile_id` (FK -> `driver_profiles.id`, `CASCADE`, nullable), `status` (`DispatchStatus`: `searching`, `matched`, `completed`, `no_drivers_found`, `cancelled`, `expired`), `candidate_distance`, `assigned_at`, `cancelled_at`, `cancellation_reason`, `notes`, `created_at`, `updated_at`.
  - Partial unique indexes:
    - `uq_ride_dispatches_active_driver` on `(driver_profile_id)` `WHERE status = 'matched' AND driver_profile_id IS NOT NULL`.
    - `uq_ride_dispatches_active_ride_request` on `(ride_request_id)` `WHERE status IN ('searching', 'matched')`.
  - `DispatchRepository.find_eligible_candidates()` (`repository.py:86-205`): PostGIS `ST_DWithin` / `ST_Distance` query enforcing 13 gates (active user, `DRIVER` role, `APPROVED`, `COMPLETED` onboarding, `ONLINE` availability, unexpired license, primary active verified compatible vehicle, location freshness, spatial radius, and `~has_active_matched_dispatch`). Currently has **no** exclusion for drivers who previously declined or timed out on the same `ride_request_id`.
  - `DispatchService` (`service.py`): `request_dispatch`, `get_dispatch`, `get_dispatch_for_ride`, `cancel_dispatch`, plus `_hydrate_dispatch_read` (M14C.2). No `decline` or `accept` endpoint exists.
- **Trips Module (`backend/app/modules/trips/`):**
  - `Trip` (`models.py`): `uq_trips_ride_request_id`, `uq_trips_dispatch_id`, `uq_trips_active_driver` (`status IN ('created', 'accepted', 'in_progress')`).
  - Two-step acceptance flow (`POST /api/v1/trips/from-dispatch/{dispatch_id}` -> `POST /api/v1/trips/{trip_id}/accept`) in `TripService.create_trip_from_dispatch` and `TripService.accept_trip`.
- **Notifications & Outbox (`backend/app/modules/notifications/`):**
  - Transactional outbox (`emit_dispatch_offer_created_in_tx`, `emit_dispatch_cancelled_in_tx` in `events.py`), `NotificationOutboxRelay` (`outbox_relay.py`) using `FOR UPDATE SKIP LOCKED` + lease fencing + `SIGTERM`/`SIGINT` graceful shutdown.
  - `compose.yaml` defines opt-in `--profile workers` services (`email_worker`, `outbox_relay`, etc.).
- **Preserved M14C Decisions:**
  - Offer TTL: **30 seconds** (configurable).
  - Max candidate attempts per ride request: **5**.
  - Acceptance flow: **Option A** — preserve existing two-step flow AND add atomic `POST /api/v1/dispatch/{dispatch_id}/accept`.
  - Contact visibility: masked (display name only; no unmasked phone or email).
  - Routing/ETA: Haversine + `FARE_ESTIMATED_AVERAGE_SPEED_MPS`.

---

## 2. Dispatch State Machine

### 2.1 Lifecycle Rules
1. **Offer Creation (`request_dispatch`):** Locks `RideRequest` -> creates `RideDispatch(status='searching')` -> discovers nearest eligible candidate (excluding prior `ride_dispatch_attempts` for that `ride_request_id`) -> locks `DriverProfile` -> sets `status='matched'`, `assigned_at=now`, `offer_expires_at = now + DISPATCH_OFFER_TTL_SECONDS` (30s) -> inserts `ride_dispatch_attempts(outcome='offered')` -> emits `dispatch.offer_created`.
2. **Driver Offer Listing (`GET /api/v1/drivers/me/offers`):** Returns active `matched` dispatches for `current_driver.id` where `offer_expires_at > now` (or `offer_expires_at IS NULL` for legacy rows) and no accepted/started `Trip` exists.
3. **Offer Acceptance (`POST /api/v1/dispatch/{dispatch_id}/accept`):** Atomically creates `Trip` (`created -> accepted`) in a single transaction, updates `ride_dispatch_attempts.outcome = 'accepted'`, clears/marks offer accepted (dispatch stays `matched` until trip completes or cancels, preserving `uq_ride_dispatches_active_driver` and existing `TripService.start_trip`/`complete_trip` invariants!), and emits `ride.driver_assigned`.
4. **Offer Decline (`POST /api/v1/dispatch/{dispatch_id}/decline`):** Assigned driver declines `matched` offer (when no `Trip` is `accepted`/`in_progress`/`completed`). Cancels any `created` unaccepted `Trip`, records `ride_dispatch_attempts.outcome = 'declined'` (`responded_at=now`), releases `driver_profile_id`, and **immediately cascades** to the next eligible candidate (up to max 5 attempts total for the `ride_request_id`).
5. **Offer Expiry (30s) & Reassignment (`dispatch_expiry_worker`):** Sweeps `status = 'matched' AND offer_expires_at <= now` where no `Trip` in `('accepted', 'in_progress', 'completed')` exists. Marks attempt `outcome = 'expired'`, emits `dispatch.offer_expired` / `dispatch.cancelled` to the timed-out driver, and cascades to the next eligible candidate.
6. **Max 5 Attempts & No-Candidate-Found:** If total attempts for `ride_request_id` reach `DISPATCH_MAX_CANDIDATE_ATTEMPTS` (5) or no eligible candidate remains, `RideDispatch.status` transitions to `no_drivers_found` (`driver_profile_id=None`, `offer_expires_at=None`) and emits `dispatch.no_drivers_found` to the passenger.
7. **Passenger Cancellation / Driver Deactivation / Ride Expiry:**
   - Passenger cancels ride (`POST /rides/{id}/cancel`) or dispatch (`POST /dispatch/{id}/cancel`): cancels active `RideDispatch` (`status='cancelled'`), marks open attempt `cancelled`, cancels any `created` `Trip`, emits `dispatch.cancelled`.
   - Driver deactivates account (`UserService.deactivate_account`): cancels active `RideDispatch` (`status='cancelled'`), marks attempt `cancelled`, sets driver `OFFLINE`.
   - `RideRequest.expires_at <= now` during reassignment: marks `RideRequest.status = 'expired'` and `RideDispatch.status = 'expired'`.

### 2.2 State-Transition Table

| Current `RideDispatch.status` | Trigger / Event | Guard Conditions | Next `RideDispatch.status` | Side Effects |
|---|---|---|---|---|
| *(none)* / `searching` | `request_dispatch` (candidate found) | `ride.status == 'requested'`, `attempts < 5` | `matched` | Set `driver_profile_id`, `assigned_at`, `offer_expires_at`; insert `offered` attempt; emit `dispatch.offer_created` |
| *(none)* / `searching` | `request_dispatch` (no candidate) | Eligible candidates empty or `attempts >= 5` | `no_drivers_found` | `driver_profile_id = None`; emit `dispatch.no_drivers_found` |
| `matched` | `accept` (`POST /dispatch/{id}/accept`) | Assigned driver, active, `offer_expires_at > now`, no conflicting trip | `matched` (with `Trip.status = 'accepted'`) | Create+accept `Trip`; update attempt `accepted`; emit `ride.driver_assigned` |
| `matched` | `decline` (`POST /dispatch/{id}/decline`) & next candidate found | Assigned driver, `attempts < 5`, no `accepted`+ `Trip` | `matched` (new `driver_profile_id`) | Update old attempt `declined`; insert new `offered` attempt; reset `assigned_at`/`offer_expires_at`; emit `dispatch.cancelled` + `dispatch.offer_created` |
| `matched` | `decline` & exhausted (`attempts >= 5` or no candidate) | Assigned driver, no `accepted`+ `Trip` | `no_drivers_found` | Update attempt `declined`; `driver_profile_id = None`, `offer_expires_at = None`; emit `dispatch.cancelled` + `dispatch.no_drivers_found` |
| `matched` | Expiry worker (`offer_expires_at <= now`) & next candidate found | No `accepted`+ `Trip`, `ride` not expired, `attempts < 5` | `matched` (new `driver_profile_id`) | Update old attempt `expired`; insert new `offered` attempt; emit `dispatch.offer_expired` + `dispatch.offer_created` |
| `matched` | Expiry worker & exhausted | No `accepted`+ `Trip`, `attempts >= 5` or no candidate | `no_drivers_found` | Update attempt `expired`; `driver_profile_id = None`; emit `dispatch.offer_expired` + `dispatch.no_drivers_found` |
| `matched` | Expiry worker (`ride.expires_at <= now`) | `ride.status == 'requested'` and overdue | `expired` | Mark `ride.status = 'expired'`, attempt `expired` |
| `searching` / `matched` | Passenger `cancel_dispatch` / `cancel_ride` / Driver deactivate | Non-terminal dispatch | `cancelled` | Cancel `created` `Trip` if any; mark open attempt `cancelled`; emit `dispatch.cancelled` |
| `matched` | `TripService.complete_trip` | `Trip.status == 'in_progress'` | `completed` | Releases `uq_ride_dispatches_active_driver` |

### 2.3 Mermaid State Diagram

```mermaid
stateDiagram-v2
    [*] --> searching: request_dispatch
    searching --> matched: candidate locked (offer_expires_at = now + 30s)
    searching --> no_drivers_found: no eligible candidate

    matched --> matched: accept_offer (creates Trip in accepted; stays matched until trip ends)
    matched --> matched: decline or 30s expiry & attempts < 5 & next candidate found
    matched --> no_drivers_found: decline or 30s expiry & (attempts >= 5 or no candidate)
    matched --> expired: ride.expires_at <= now
    matched --> cancelled: passenger cancel / driver deactivate
    searching --> cancelled: passenger cancel

    matched --> completed: Trip completed
```

---

## 3. API Contracts

### 3.1 `GET /api/v1/drivers/me/offers`
- **Auth:** `require_driver` (`401` unauthenticated, `403` non-driver or inactive).
- **Response (`200 OK`):** `DriverOfferListResponse` (`{ items: list[DispatchRead], total: int }`) — returns active `matched` dispatches where `driver_profile_id == current_driver.id`, `(offer_expires_at IS NULL OR offer_expires_at > now)`, and no `Trip` in `('accepted', 'in_progress', 'completed', 'cancelled')` exists.
- **Privacy & Ownership:** Hydrated via `_hydrate_dispatch_read` (pickup/dropoff, `ride_type`, `passenger_count`, `passenger_name` display name only, `estimated_fare_paise`, `estimated_distance_meters`, `offer_expires_at`). Never returns unmasked phone/email. Returns `[]` if driver has no profile or no active offers.

### 3.2 `POST /api/v1/dispatch/{dispatch_id}/decline`
- **Auth:** `require_driver` (`401`, `403` if caller is not the provisionally assigned driver).
- **Request Schema (`DispatchDeclineRequest`, `extra="forbid"`):** `{ reason: str | None = None }` (trimmed optional string, max 255 chars; body optional).
- **Response (`200 OK`):** `DispatchRead` (either reassigned `matched` dispatch with new driver's internal ID hidden or updated state, or `no_drivers_found` — wait: for privacy, once the driver declines and the dispatch is reassigned to *another* driver, `POST /decline` should return a sanitized `DispatchDeclineResponse` or `DispatchRead` with `status="declined"` / `driver_profile_id=None`? **Important:** Returning `DispatchDeclineResponse` `{ dispatch_id, ride_request_id, outcome: "declined", reassignment_status: "reassigned" | "no_drivers_found" | "expired" }` prevents leaking the *next* assigned driver's `driver_profile_id` to the declining driver!).
- **Errors:** `404` dispatch not found; `403` not assigned driver; `409` dispatch not `matched`, offer already expired (`offer_expires_at <= now`), or trip already `accepted`+.
- **Idempotency:** If the same driver already has a `declined` attempt on this `dispatch_id` / `ride_request_id` (e.g. duplicate tap while `dispatch` moved to another driver or `no_drivers_found`), return `409 Conflict` (`"Offer has already been declined or reassigned."`) or idempotent `200` if tracked per-attempt — recommend `200` idempotent response when `attempt.driver_profile_id == driver.id and attempt.outcome == 'declined'`, and `409` if `expired`/`accepted`.

### 3.3 `POST /api/v1/dispatch/{dispatch_id}/accept`
- **Auth:** `require_driver` (`401`, `403` if not the assigned driver).
- **Request Schema:** Empty body (or optional `extra="forbid"` empty model).
- **Response (`200 OK`):** `TripRead` (fully hydrated, `status = "accepted"`).
- **Behavior:** Executes atomically in one transaction:
  1. Locks `RideRequest -> RideDispatch -> DriverProfile` (+ existing `Trip` if two-step `from-dispatch` was already called).
  2. Validates `dispatch.status == 'matched'`, `dispatch.driver_profile_id == driver_profile.id`, `offer_expires_at > now`, `ride.status == 'requested'` and `ride.expires_at > now`, and driver/vehicle eligibility.
  3. If a `Trip` in `created` already exists for `dispatch_id`, transitions it to `accepted`; otherwise creates `Trip(status='accepted', accepted_at=now)` directly.
  4. Updates `ride_dispatch_attempts.outcome = 'accepted'`, `responded_at = now`.
  5. Emits `ride.driver_assigned` outbox notification.
- **Idempotency:** If `Trip` for `dispatch_id` is already `accepted` by the same driver, return `409 Conflict` (consistent with existing `POST /trips/{trip_id}/accept` contract) — or `200` if strict idempotency is preferred; keeping `409` matches `TripService.accept_trip`.
- **Two-Step Compatibility:** `POST /trips/from-dispatch/{dispatch_id}` and `POST /trips/{trip_id}/accept` remain intact, and `TripService.accept_trip` should also check `dispatch.offer_expires_at` (`> now`) and mark the `ride_dispatch_attempts` row `accepted`!

### 3.4 `DispatchRead` Extension
Add two backward-compatible optional fields to `DispatchRead`:
- `offer_expires_at: datetime | None = None`
- `attempt_count: int | None = None` (optional count of attempts on `ride_request_id`)

---

## 4. Database & Migration Design

### 4.1 `ride_dispatches` Extension
- Add `offer_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)`.
- Add partial index `ix_ride_dispatches_matched_offer_expires_at` on `(offer_expires_at)` `WHERE status = 'matched' AND offer_expires_at IS NOT NULL` — makes worker expiry scans $O(\text{expired})$ instead of full-table scans.

### 4.2 `ride_dispatch_attempts` Table
- `DispatchAttemptOutcome` PostgreSQL enum: `'offered'`, `'declined'`, `'expired'`, `'accepted'`, `'cancelled'`.
- Columns:
  - `id`: `UUID` PK.
  - `ride_request_id`: `UUID` FK -> `ride_requests.id` (`ON DELETE CASCADE`), `nullable=False`.
  - `dispatch_id`: `UUID` FK -> `ride_dispatches.id` (`ON DELETE CASCADE`), `nullable=False`.
  - `driver_profile_id`: `UUID` FK -> `driver_profiles.id` (`ON DELETE CASCADE`), `nullable=False`.
  - `attempt_number`: `SmallInteger`, `nullable=False` (`1..5`).
  - `outcome`: `DispatchAttemptOutcome`, `nullable=False`, default `'offered'`.
  - `reason`: `String(255)`, `nullable=True`.
  - `offered_at`: `DateTime(timezone=True)`, `nullable=False`.
  - `expires_at`: `DateTime(timezone=True)`, `nullable=False`.
  - `responded_at`: `DateTime(timezone=True)`, `nullable=True`.
- Constraints & Indexes:
  - `uq_ride_dispatch_attempts_ride_driver` (`UNIQUE (ride_request_id, driver_profile_id)`) — guarantees a driver is never offered the same `ride_request_id` twice, and makes candidate exclusion in `find_eligible_candidates` a fast index anti-join (`NOT EXISTS`).
  - `uq_ride_dispatch_attempts_ride_attempt_num` (`UNIQUE (ride_request_id, attempt_number)`).
  - `CheckConstraint("attempt_number >= 1 AND attempt_number <= 10")` (or `>= 1`).
  - `ix_ride_dispatch_attempts_dispatch_outcome` on `(dispatch_id, outcome)`.

### 4.3 Migration Reversibility
Single reversible Alembic migration revising `e14c2a0d9e05`:
- `upgrade()`: create `dispatch_attempt_outcome` enum, create `ride_dispatch_attempts` table + indexes, add `ride_dispatches.offer_expires_at` + partial index.
- `downgrade()`: drop partial index + `offer_expires_at`, drop `ride_dispatch_attempts`, drop `dispatch_attempt_outcome` enum.

---

## 5. Worker Architecture (`dispatch_expiry_worker.py`)

Following the exact pattern of `NotificationOutboxRelay` (`outbox_relay.py`):
- **Settings (`backend/app/core/config.py`):**
  - `DISPATCH_OFFER_TTL_SECONDS: int = 30`
  - `DISPATCH_MAX_CANDIDATE_ATTEMPTS: int = 5`
  - `DISPATCH_EXPIRY_WORKER_POLL_INTERVAL_SECONDS: float = 2.0`
  - `DISPATCH_EXPIRY_WORKER_BATCH_SIZE: int = 25`
- **Processing Loop (`DispatchExpiryWorker.run_once`):**
  1. **Discovery (`Tx`):** Select up to `batch_size` `RideDispatch.id`s where `status = 'matched' AND offer_expires_at IS NOT NULL AND offer_expires_at <= now` using `ORDER BY offer_expires_at ASC FOR UPDATE OF ride_dispatches SKIP LOCKED`.
  2. **Per-Dispatch Atomic Reassignment:** To strictly preserve the canonical lock order (`RideRequest -> RideDispatch -> DriverProfile -> Trip`) and isolate failures per ride:
     - First read `(dispatch_id, ride_request_id)` with `SKIP LOCKED` (or lock `RideRequest` first for each candidate `ride_request_id` in a per-item transaction/savepoint, re-checking `dispatch.status == 'matched' AND dispatch.offer_expires_at <= now`).
     - If an `accepted` / `in_progress` / `completed` `Trip` already exists, clear `offer_expires_at = None` and skip (repair stale `offer_expires_at`).
     - Cancel any unaccepted `created` `Trip` if present.
     - Mark current `offered` attempt as `expired` (`responded_at = now`).
     - Emit `dispatch.offer_expired` to the timed-out driver.
     - If `ride.expires_at <= now`, mark `RideRequest` and `RideDispatch` `expired`.
     - Else if `attempt_count >= DISPATCH_MAX_CANDIDATE_ATTEMPTS` (5) or no eligible candidate found, mark `RideDispatch` `no_drivers_found` and emit `dispatch.no_drivers_found` to passenger.
     - Else lock next eligible `DriverProfile`, set `RideDispatch` to `matched` with new `driver_profile_id`, `assigned_at = now`, `offer_expires_at = now + 30s`, insert new `ride_dispatch_attempts(outcome='offered')`, and emit `dispatch.offer_created`.
- **Crash & Duplicate Safety:** Because `offer_expires_at` is updated/cleared atomically inside the same PostgreSQL transaction as the reassignment, a crashed worker rolls back cleanly and another worker picks up the expired row on the next 2s poll; two concurrent workers never process the same row due to `SKIP LOCKED` + post-lock `offer_expires_at <= now` re-check.
- **Graceful Shutdown & Compose:** Handle `SIGINT` and `SIGTERM` (cancelling sleep, finishing the current in-flight batch before closing DB/Redis), and add `dispatch_expiry_worker` service under `profiles: ["workers"]` in `compose.yaml`.

---

## 6. Locking & Concurrency Strategy

### Canonical Lock Order
`RideRequest` -> `RideDispatch` -> `DriverProfile` -> `Trip` (and `User` before `RideRequest` when `User` is locked, matching `UserService.deactivate_account` and `RideService.create_ride_request`).

### Race Condition Analysis

| Race Scenario | Resolution |
|---|---|
| **Two drivers / duplicate accept on same offer** | `RideDispatch` is locked `FOR UPDATE`; `uq_trips_ride_request_id` + `uq_trips_dispatch_id` enforce 1 Trip; second caller sees `Trip.status == 'accepted'` or mismatched `driver_profile_id` and receives `409` / `403`. |
| **Driver accept vs 30s expiry worker** | Both acquire `RideRequest` -> `RideDispatch` `FOR UPDATE`. If accept commits first, `Trip` is `accepted` so expiry worker skips. If expiry worker commits first, `driver_profile_id` changed (or `no_drivers_found`), so accept receives `403`/`409`. Never both succeed. |
| **Driver decline vs 30s expiry worker** | Both serialize on `RideRequest -> RideDispatch`. First transitions/reassigns; second sees driver no longer assigned or attempt already `expired`/`declined` and returns cleanly (`409` or idempotent notice). |
| **Passenger cancel vs reassignment** | Both lock `RideRequest` first. If passenger cancels first, `ride.status == 'cancelled'`, so reassignment aborts. If reassignment commits first, passenger cancel cancels the newly `matched` dispatch & emits `dispatch.cancelled`. |
| **Driver deactivation vs offer acceptance** | `deactivate_account` locks `User -> RideRequest -> RideDispatch -> DriverProfile`. If deactivation commits first, `driver_user.is_active == False` and `availability_status == OFFLINE`, so accept fails (`403`/`409`). If accept commits first, deactivation cancels the accepted trip and sets driver `OFFLINE`. |
| **Two expiry workers on same offer** | `FOR UPDATE SKIP LOCKED` ensures Worker B skips rows locked by Worker A; re-checking `offer_expires_at <= now` after acquiring `RideRequest -> RideDispatch` prevents double expiry even across poll boundaries. |

---

## 7. Security & Privacy Analysis

- **IDOR & Ownership:** `decline` and `accept` strictly require `require_driver` and verify `dispatch.driver_profile_id == current_driver.id` (`403` otherwise).
- **Decline Response Privacy:** `POST /dispatch/{id}/decline` returns `DispatchDeclineResponse` (without the *next* assigned driver's `driver_profile_id`) so a declining driver cannot see which peer driver received the reassigned offer.
- **PII Masking:** `GET /drivers/me/offers` and `DispatchRead` expose only `passenger_name` (display name), route, and fare estimate; no phone numbers, emails, or account metadata. Notification outbox payloads continue passing through `sanitize_notification_data()`.

---

## 8. Detailed Implementation Phases

- **M14C.3.2 — Schema, Migration, Decline, Offers & Atomic Accept:**
  - Add `DISPATCH_OFFER_TTL_SECONDS`, `DISPATCH_MAX_CANDIDATE_ATTEMPTS`, and worker settings to `config.py`.
  - Create reversible Alembic migration (`offer_expires_at` + `ride_dispatch_attempts`).
  - Update `DispatchRepository` (attempt tracking + exclusion in `find_eligible_candidates`).
  - Implement `GET /api/v1/drivers/me/offers`, `POST /api/v1/dispatch/{dispatch_id}/decline` (with immediate cascade), and `POST /api/v1/dispatch/{dispatch_id}/accept` (atomic).
  - Add `dispatch.offer_expired` and `dispatch.no_drivers_found` templates & emitters.
- **M14C.3.3 — Expiry Worker & Compose Integration:**
  - Implement `backend/app/modules/dispatch/expiry_worker.py` (`DispatchExpiryWorker` + CLI + `SIGTERM`).
  - Add `dispatch_expiry_worker` under `profiles: ["workers"]` in `compose.yaml`.
  - Add unit, integration, worker, and repeated `asyncio.gather` concurrency tests against `rideflow_test`.
- **M14C.3.4 — Independent Security & Concurrency Audit:**
  - Read-only review of locking, race tests, migration reversibility, and full backend regression suite.

---

## 9. Test Matrix (`APP_ENV=testing`, `rideflow_test`)

1. **Migration:** `alembic upgrade head`, `downgrade -1`, `upgrade head`, `alembic check`.
2. **Offer Listing & Hydration:** `GET /drivers/me/offers` returns only driver's unexpired `matched` offers; excludes other drivers, expired offers, and accepted trips; verifies no unmasked phone/email.
3. **Decline & Cascade:** Driver 1 declines -> attempt recorded `declined` -> Driver 2 offered immediately -> Driver 1 excluded from re-selection -> 5-attempt cap transitions to `no_drivers_found`.
4. **Atomic Accept & Two-Step Compatibility:** `POST /dispatch/{id}/accept` creates `Trip(status='accepted')` atomically; expired offer rejected (`409`); uninvolved driver rejected (`403`); existing two-step flow still works.
5. **Expiry Worker:** `run_once` expires `offer_expires_at <= now` offers, cascades to next driver, respects 5-attempt cap, emits outbox events, and handles `ride.expires_at <= now`.
6. **Repeated Concurrency Tests (`asyncio.gather`, >= 10 iterations):**
   - Accept vs Expiry worker -> deterministic winner (`Trip` accepted OR offer reassigned/expired, never both).
   - Decline vs Expiry worker -> no double reassignment.
   - Passenger cancel vs Reassignment -> no orphaned active dispatch on cancelled ride.
   - Driver deactivation vs Accept -> deactivated driver never left `ONLINE`.
   - Two concurrent expiry workers (`run_once`) -> each expired offer processed at most once.

---

## 10. Risks & Unresolved Decisions

1. **Decline Response Schema (`DispatchDeclineResponse` vs `DispatchRead`):** Confirm returning a dedicated `DispatchDeclineResponse` (hiding the next driver's `driver_profile_id`) rather than `DispatchRead` for `POST /dispatch/{id}/decline`.
2. **Existing Two-Step `accept_trip` Expiry Enforcement:** Confirm whether `TripService.accept_trip` (two-step flow) should also reject expired offers (`dispatch.offer_expires_at <= now`) with `409 Conflict` (Recommended: **Yes**, so expiry cannot be bypassed via the two-step route).
3. **Max Attempts Scope:** Confirm whether the 5-attempt limit applies across the lifetime of a `ride_request_id` (Recommended: **Yes**, enforced via `ride_dispatch_attempts` count per `ride_request_id`).

---

*Read-only review complete. No application source files or Git state were modified.*
