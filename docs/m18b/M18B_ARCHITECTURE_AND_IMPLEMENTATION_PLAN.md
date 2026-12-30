# RideFlow M18B — Architecture Review & Implementation Plan
## Core Ride Search, In-Trip Chat & Driver Analytics (`API-039`, `API-008`, `API-013`)

**Date:** 2026-12-30  
**Repository:** `C:\Users\hp\Desktop\RideFlow` (`https://github.com/princekumar1402/RideFlow.git`)  
**Branch:** `main`  
**Baseline HEAD:** `5b3c332fa5cfa9f80a691be35301bbe20450676e` (`M18A` Maps merged via PR #9)  
**Current Alembic Head:** `c16a1b0d9e09`  
**Mode:** Read-Only Architecture Review & Implementation Planning (No Code/Migration Changes)

---

## 1. Executive Summary

M18A (MapLibre GL JS + OpenFreeMap interactive maps) is complete and merged on `main`. **M18B** closes the three remaining original M18 product requirements without modifying maps, GPS tracking, dispatch, Haversine fare calculations, or existing payment/ledger invariants:

1. **`API-039` — In-Trip Chat:** Persistent `trip_messages` table, trip-scoped REST history/send endpoints, and Redis Pub/Sub-backed WebSocket chat (`trip:chat:{trip_id}`) reusing RideFlow's existing single-use WebSocket ticket infrastructure.
2. **`API-008` — Server-Side Ride Search:** Server-side `q` text search, `created_from`/`created_to` date-range filters, and `ride_type` filter on `GET /api/v1/rides`, replacing client-side current-page filtering in `RideHistoryPage.tsx` while preserving `fare_quote_id` linking unchanged.
3. **`API-013` — Driver Earnings & Online-Hours Analytics:** New `driver_availability_sessions` tracking across all `DriverAvailabilityStatus` transition sites plus daily/weekly/monthly earnings and completed-trip aggregation endpoints integrated into `DriverDashboardPage.tsx` and `DriverEarningsPage.tsx`.

---

## 2. Architecture Findings & Existing Reusable Components

| Subsystem | Existing Reusable Component | Verified Location | How M18B Reuses It |
|---|---|---|---|
| **WS Auth Tickets** | `WsTicketService`, `WsTicketPurpose`, `POST /api/v1/ws/tickets`, `rate_limit_ws_ticket` | `backend/app/modules/tracking/router.py`, `schemas.py`, `service.py` | Add `WsTicketPurpose.TRIP_CHAT` bound to `trip_id` and verified trip participant (`passenger` or `driver`). |
| **WS + Redis Pub/Sub** | `TripConnectionManager`, `NotificationConnectionManager`, `get_redis_client()` | `backend/app/modules/tracking/manager.py`, `notifications/manager.py`, `core/redis.py` | Mirror `NotificationConnectionManager` (`ready_ev` Redis `SUBSCRIBE` readiness + per-worker fan-out) for `trip:chat:{trip_id}`. |
| **Trip Authorization** | `Trip`, `TripStatus`, `TripRepository` | `backend/app/modules/trips/models.py`, `repository.py` | Enforce participant-only access (`trip.passenger_id == user.id` or `trip.driver_profile_id == driver_profile.id`). |
| **Ride Listing & Quote Linking** | `RideRequest`, `RideRepository.list_by_passenger`, `fare_quote_id` | `backend/app/modules/rides/models.py`, `repository.py`, `schemas.py`, `service.py` | Extend `list_by_passenger` with server-side filters; leave `fare_quote_id` linking and fare math untouched. |
| **Driver Availability** | `DriverProfile.availability_status` (`offline \| online \| on_trip`) | `backend/app/modules/drivers/models.py`, `service.py`, `trips/service.py`, `users/service.py`, `admin/service.py` | Hook a centralized `DriverAvailabilitySession` service at **all 4** status transition sites to prevent dangling open sessions. |
| **Driver Earnings** | `EarningsService`, `calculate_trip_earning`, `DriverLedgerEntry`, `DriverBalance` | `backend/app/modules/payments/earnings.py`, `models.py`, `router.py` | Query `DriverLedgerEntry` and `Trip` read-only for period rollups; keep commission/ledger writes untouched. |
| **Frontend Hooks & UI** | `useTripTrackingWs`, `useRideRequestsQuery`, `RideHistoryPage`, `DriverDashboardPage`, `DriverEarningsPage` | `frontend/src/hooks/`, `frontend/src/pages/` | Extend existing React Query hooks, WS ticket pattern, and page cards cleanly. |

---

## 3. Proposed Technical Architecture

### 3.1 `API-039` — In-Trip Chat

#### Data Model (`trip_messages`)
New table `trip_messages` in `backend/app/modules/trips/models.py` (or `chat_models.py` within `trips`):
- `id`: `UUID` PK (`UUIDPrimaryKeyMixin`)
- `trip_id`: `UUID` FK → `trips.id` (`ON DELETE CASCADE`, indexed)
- `sender_user_id`: `UUID` FK → `users.id` (`ON DELETE RESTRICT`, indexed)
- `sender_role`: `UserRole` (`passenger` | `driver`, `native_enum=True`, `create_type=False`)
- `body`: `Text` (nullable=False, `CHECK (char_length(btrim(body)) >= 1 AND char_length(body) <= <MAX_LEN>)`)
- `client_message_id`: `UUID | None` (idempotency key for safe client retries; `UNIQUE (trip_id, sender_user_id, client_message_id)` partial index where `client_message_id IS NOT NULL`)
- `seq`: `BigInteger` (`Identity` or per-trip monotonic ordering via `(created_at, seq)`)
- `created_at`: `DateTime(timezone=True)` (`server_default=func.now()`)
- `expires_at`: `DateTime(timezone=True) | None` (nullable or computed from retention policy for cleanup worker)
- Composite index: `ix_trip_messages_trip_seq (trip_id, created_at ASC, id ASC)` for deterministic history & reconnect backfill (`after_seq` / `after_id`).

#### Authorization & Lifecycle Rules
- **Allowed participants:** Only the owning passenger (`trip.passenger_id == current_user.id`) or assigned driver (`trip.driver_profile_id == driver_profile.id` with active user). Admins/other users receive `403`/`404` consistently with `trips/router.py`.
- **Read history:** Allowed for trip participants across `accepted`, `in_progress`, and terminal (`completed`, `cancelled`) states until retention expiry.
- **Send messages:** Allowed **only** while `trip.status in {TripStatus.ACCEPTED, TripStatus.IN_PROGRESS}` (returns `409 Conflict` once `completed` or `cancelled`).
- **Privacy:** Never expose unmasked phone numbers or emails in chat payloads; return `sender_role`, `sender_display_name` (first name / profile name only), `body`, `seq`, `created_at`.

#### REST + WebSocket Delivery & Reconnection
- **REST Endpoints (under `/api/v1/trips/{trip_id}/messages`):**
  - `GET /api/v1/trips/{trip_id}/messages?after_seq=<int>&limit=50` → deterministic ascending message page (`items`, `has_more`, `latest_seq`).
  - `POST /api/v1/trips/{trip_id}/messages` (`{ body, client_message_id? }`) → persists to `trip_messages` inside DB transaction, publishes `chat_message` frame to Redis Pub/Sub `trip:chat:{trip_id}` *after* commit, returns `201 Created` (or `200 OK` on idempotent retry).
- **WebSocket Endpoint:**
  - `POST /api/v1/ws/tickets` with `{ purpose: "trip_chat", trip_id }` (reuses existing 30s single-use Redis ticket + rate limit).
  - `WS /api/v1/ws/trips/{trip_id}/chat?ticket=...` → subscribes to `trip:chat:{trip_id}` via `TripChatConnectionManager` (mirroring `NotificationConnectionManager`'s `SUBSCRIBE` readiness `Event`), emits `{ type: "chat_ready", latest_seq }` and live `{ type: "chat_message", message: ... }` frames; emits `{ type: "trip_status", status }` and closes cleanly (`1000`) when trip completes/cancels.
- **Reconnection & Ordering:** On WS reconnect, frontend calls `GET /api/v1/trips/{trip_id}/messages?after_seq=<lastSeenSeq>` and deduplicates by `id` / `seq`, ensuring zero missed or out-of-order messages even if Redis Pub/Sub drops a frame during reconnect.
- **Retention & Cleanup:** Extend `retention_worker.py` (or add a small cleanup pass) to purge expired `trip_messages` once past the approved retention window.

#### Frontend Integration (`M18B.2`)
- Add `useTripChat(tripId, enabled)` hook (REST initial load + WS live frames + `after_seq` reconnect backfill + optimistic/idempotent `client_message_id` send).
- Embed a collapsible/compact **Trip Chat** card on both `ActiveTripTrackingPage.tsx` (Passenger) and `DriverActiveTripPage.tsx` (Driver), disabled read-only once trip ends.

---

### 3.2 `API-008` — Server-Side Ride Search (Preserving `fare_quote_id`)

#### Current Gap
- `GET /api/v1/rides` (`backend/app/modules/rides/router.py:126–149`) only accepts `status`, `limit`, and `offset`.
- `frontend/src/pages/passenger/RideHistoryPage.tsx:59–70` filters `items` client-side on only the 10 items of the current page.

#### Proposed Design
- **Query Parameters on `GET /api/v1/rides`:**
  - `q: str | None` (max 100 chars, trimmed): Case-insensitive `ILIKE` match against `pickup_address`, `dropoff_address`, and exact/prefix UUID match when `q` parses as a UUID (or string cast `CAST(id AS TEXT) ILIKE ...`).
  - `ride_type: RideType | None`: Filter by `standard | premium | xl`.
  - `created_from: datetime | None`, `created_to: datetime | None`: Inclusive UTC range on `RideRequest.created_at` (reject `created_from > created_to` with `422`).
  - Existing `status`, `limit` (`1..100`), `offset` (`>=0`) preserved unchanged.
- **Database Indexes:**
  - Enable `pg_trgm` (if permitted in migration) + GIN trigram indexes on `ride_requests(pickup_address gin_trgm_ops)` and `ride_requests(dropoff_address gin_trgm_ops)`, plus composite B-tree index `(passenger_id, created_at DESC, id DESC)` (already beneficial for passenger history pagination).
- **Invariants Preserved:**
  - `RideRequestCreate.fare_quote_id`, `RideService` quote validation/consumption, `RideActiveRead.fare_quote_id`, and `fares/` Haversine pricing remain **100% untouched**.
- **Frontend (`RideHistoryPage.tsx`):**
  - Debounced (~300 ms) server-side search input (`q`), `ride_type` selector, and `From` / `To` date inputs (with inverted-date validation matching `AdminAuditLogsPage.tsx`), resetting `offset` to `0` on filter change.

---

### 3.3 `API-013` — Driver Earnings Breakdown & Online-Hours Analytics

#### Critical Architectural Finding: All 4 `DriverAvailabilityStatus` Transition Sites
Code inspection identified **4 separate modules** that mutate `driver_profiles.availability_status`:
1. `backend/app/modules/drivers/service.py` — Driver manual toggle (`OFFLINE <-> ONLINE`; rejects `ON_TRIP` or going `OFFLINE` while `ON_TRIP`).
2. `backend/app/modules/trips/service.py` — Trip lifecycle (`ONLINE -> ON_TRIP` on accept, `ON_TRIP -> ONLINE` or `OFFLINE` on complete/cancel, including the M14C.2 race check against deactivated users).
3. `backend/app/modules/users/service.py` — `deactivate_account` (`ONLINE -> OFFLINE` under row lock).
4. `backend/app/modules/admin/service.py` — Admin driver suspension/rejection (`ONLINE -> OFFLINE`).

#### Data Model (`driver_availability_sessions`)
- `id`: `UUID` PK
- `driver_profile_id`: `UUID` FK → `driver_profiles.id` (`ON DELETE CASCADE`, indexed)
- `started_at`: `DateTime(timezone=True)` (UTC when entering active availability)
- `ended_at`: `DateTime(timezone=True) | None` (UTC when returning to `OFFLINE`; `NULL` while active)
- `duration_seconds`: `Integer | None` (materialized server-side on close: `max(0, int((ended_at - started_at).total_seconds()))`)
- `end_reason`: `String(40) | None` (`driver_offline`, `user_deactivated`, `admin_suspended`, `admin_rejected`, `system_reconciled`)
- **Concurrency Safety:** Partial unique index `uq_driver_open_availability_session` on `(driver_profile_id) WHERE ended_at IS NULL` guarantees **at most one open session per driver** under PostgreSQL row locks (`DriverProfile` already locked `FOR UPDATE` in all 4 transition paths).

#### Session Lifecycle & Edge-Case Rules
- **Repeated transitions:** `OFFLINE -> OFFLINE` or `ONLINE -> ONLINE` / `ONLINE <-> ON_TRIP` (if `on_trip` counts toward online hours — see Business Decision #4) are idempotent no-ops on the open session.
- **Interrupted sessions:** Server-side aggregation clips open sessions at `NOW()` (`LEAST(COALESCE(ended_at, NOW()), window_end) - GREATEST(started_at, window_start)`) so live dashboards show accurate up-to-the-second hours without needing a cron tick; stale open sessions for `OFFLINE` profiles are auto-closed defensively on transition.

#### Period Earnings & Completed-Trip Aggregation
- **New Read-Only Endpoints (under `/api/v1/drivers/me/analytics`):**
  - `GET /api/v1/drivers/me/analytics/earnings?granularity=daily|weekly|monthly&date_from=...&date_to=...`
    - Aggregates `DriverLedgerEntry` (`TRIP_EARNING_CREDIT`, `CASH_COMMISSION_DEBIT`, `REFUND_REVERSAL_DEBIT`, `CASH_REFUND_CREDIT`, `ADMIN_ADJUSTMENT`) + completed `Trip` counts grouped by `date_trunc('day' | 'week' | 'month', created_at AT TIME ZONE <tz>)`.
    - Returns `gross_earnings_paise`, `commission_paise`, `net_earnings_paise`, `completed_trips_count`, and period buckets (`period_start`, `period_end`, `net_earnings_paise`, `completed_trips_count`).
  - `GET /api/v1/drivers/me/analytics/online-hours?date_from=...&date_to=...`
    - Returns `total_online_seconds`, `active_session_started_at`, `sessions_count`, and daily breakdown buckets clipped accurately to `[date_from, date_to]`.
- **Invariants Preserved:** `calculate_trip_earning`, `DriverLedgerEntry` immutability, `DriverBalance`, and payout flows remain completely untouched.
- **Frontend (`DriverDashboardPage.tsx` & `DriverEarningsPage.tsx`):**
  - `DriverDashboardPage.tsx`: Add Today / This Week **Online Hours** & **Completed Trips** summary cards.
  - `DriverEarningsPage.tsx`: Add **Daily / Weekly / Monthly** period toggle + breakdown table above the existing immutable ledger.

---

## 4. Business Decisions Requiring Approval (Before Implementation)

| # | Area | Technical Recommendation (Default) | Business Decision Required |
|---|---|---|---|
| **D-M18B-1** | **Chat Retention** | Auto-purge `trip_messages` 30 days after trip completion/cancellation via `retention_worker.py` | Confirm exact retention window (e.g., 7 days vs 30 days vs 90 days) for compliance/support. |
| **D-M18B-2** | **Max Message Length** | 500 characters per message, plain text only (no HTML/attachments), rate-limited | Confirm max character limit and whether quick-reply presets are wanted. |
| **D-M18B-3** | **Chat Moderation / Reporting** | Store `trip_messages` auditable by Admin on dispute; defer live profanity filter & user report button | Confirm whether live moderation/reporting is required in M18B or deferred to M20/M22. |
| **D-M18B-4** | **Online-Hours Definition & Timezone** | Count both `ONLINE` and `ON_TRIP` as active online time; aggregate daily/weekly/monthly buckets in `Asia/Kolkata` (`IST`) by default | Confirm whether `ON_TRIP` counts toward online hours and confirm canonical reporting timezone (`Asia/Kolkata` vs `UTC`). |

---

## 5. Testing Strategy (Isolated `rideflow_test` Only)

- **Backend Unit & Service Tests:**
  - `trip_messages` validation (empty/whitespace, max length), state gating (`409` on completed/cancelled), idempotent `client_message_id`.
  - `driver_availability_sessions` open/close/clipping math across midnight boundaries and repeated transitions.
  - Period earnings aggregation matching `DriverLedgerEntry` totals.
- **API & Authorization Integration Tests (`APP_ENV=testing`, `rideflow_test`):**
  - Cross-passenger/cross-driver `403`/`404` isolation on chat history, chat send, WS tickets (`trip_chat`), ride search (`q`), and driver analytics.
  - `GET /api/v1/rides` search (`q`, date range, `ride_type`, pagination totals, `fare_quote_id` preserved).
  - Driver availability session consistency during `UserService.deactivate_account`, `AdminService` suspend, and `TripService.complete_trip`.
- **Database Migration Tests:**
  - Verify `alembic upgrade head`, `downgrade -1`, `upgrade head`, and `alembic check` on `rideflow_test`.
- **WebSocket Tests:**
  - Targeted `WS /api/v1/ws/trips/{trip_id}/chat` ticket auth, Redis Pub/Sub broadcast, reconnect `after_seq` backfill, and terminal close.
- **Frontend & Multi-Role Playwright E2E:**
  - Vitest tests for chat panel, `RideHistoryPage` server search, and `DriverEarningsPage` / `DriverDashboardPage` analytics.
  - Targeted Playwright E2E: Passenger + Driver live in-trip chat, ride history search, and driver online-hours + earnings period view.

---

## 6. Phased Implementation Breakdown

| Phase | Scope | Expected Files | DB / Migration | Security & Tests | Acceptance Criteria |
|---|---|---|---|---|---|
| **M18B.1** | In-Trip Chat Backend (`API-039`) | `trips/models.py`, `schemas.py`, `repository.py`, `service.py`, `router.py`, `tracking/schemas.py`, `service.py`, `router.py`, `core/redis.py` | `trip_messages` table + `ix_trip_messages_trip_seq` + idempotency index | Participant-only auth, `409` on terminal trip, WS ticket `trip_chat`; unit + API + WS tests | Messages persist, order by `seq`, stream via WS, backfill on reconnect |
| **M18B.2** | In-Trip Chat Frontend (`API-039`) | `frontend/src/types/`, `api/`, `hooks/useTripChat.ts`, `components/TripChatPanel.tsx`, `ActiveTripTrackingPage.tsx`, `DriverActiveTripPage.tsx` | None | XSS-safe plain-text rendering, token/ticket cleanup; Vitest tests | Passenger & driver exchange real-time messages cleanly on desktop & mobile |
| **M18B.3** | Server-Side Ride Search (`API-008`) | `rides/repository.py`, `service.py`, `router.py`, `frontend/src/api/passenger.ts`, `hooks/passenger/`, `RideHistoryPage.tsx` | Trigram/B-tree search indexes on `ride_requests` | Strict `passenger_id` scoping, `422` on invalid dates; API + Vitest tests | `q`, `ride_type`, and date filters search all DB pages while preserving `fare_quote_id` |
| **M18B.4** | Driver Online-Hours Tracking (`API-013` Part A) | `drivers/models.py`, `repository.py`, `service.py`, `router.py`, `trips/service.py`, `users/service.py`, `admin/service.py`, `DriverDashboardPage.tsx` | `driver_availability_sessions` + partial unique open-session index | Row-locked transitions, zero open sessions on deactivate/suspend; concurrency + Vitest tests | All 4 transition paths maintain accurate sessions and daily/total online-hours |
| **M18B.5** | Earnings Period Breakdown (`API-013` Part B) | `payments/repository.py`, `earnings.py`, `schemas.py`, `router.py`, `frontend/src/hooks/driver/`, `DriverEarningsPage.tsx` | None (indexes on `driver_ledger_entries(driver_profile_id, created_at)` if missing) | Driver-only RBAC, integer-paise exactness; API + Vitest tests | Daily/weekly/monthly breakdown matches immutable ledger totals |
| **M18B.6** | Integration & E2E Verification | `frontend/e2e/m18b-core.spec.ts`, `docs/m18b/M18B_FINAL_VERIFICATION_REPORT.md` | `alembic check` | Targeted backend + Vitest + typecheck + build + Playwright E2E on `rideflow_test` | Zero regressions across M14–M18A; all M18B workflows verified |

---

## 7. Risks & Dependencies

1. **Multi-site availability mutations:** Missing any of the 4 `availability_status` mutation paths would leave orphaned open sessions — mitigated by a single shared `DriverAvailabilitySession` repository helper called under `DriverProfile` `FOR UPDATE` lock.
2. **PostgreSQL `pg_trgm` extension permissions:** Verify `CREATE EXTENSION IF NOT EXISTS pg_trgm` works cleanly in `rideflow_test` and staging, or fall back to standard lower-case B-tree / `ILIKE` if constrained.
3. **WS reconnect race:** Mitigated by `NotificationConnectionManager`-style `SUBSCRIBE` readiness wait + REST `after_seq` backfill on every reconnect.
4. **Dependencies:** Zero external paid APIs or third-party messaging SaaS required; M18B depends only on existing PostgreSQL, Redis, FastAPI, React, and approval of **Decisions `D-M18B-1` through `D-M18B-4`**.
