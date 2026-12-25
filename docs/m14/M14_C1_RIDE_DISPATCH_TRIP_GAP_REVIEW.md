# RideFlow M14C.1 — Ride, Dispatch and Trip API Gap Review

**Milestone:** M14C.1 (Read-Only Gap Review & Implementation Plan)  
**Branch:** `feat/m14-backend-completion`  
**Base Commit:** `dbdc33d` (with uncommitted M14A–M14B.5 work preserved)  
**Status:** Review Complete — Awaiting Developer Approval Before M14C.2  

---

## 1. Executive Summary

This review audits all Ride, Dispatch, Trip, Fare, and Tracking contracts across the FastAPI backend (`backend/app/modules/{rides,dispatch,trips,fares,tracking,drivers,locations,pricing}/`) and the React frontend (`frontend/src/api/{passenger,driver,admin}/`, `hooks/`, `layouts/`, `pages/`) against the master gap tracker (`docs/m14/M14_1_BACKEND_API_GAP_MASTER_TRACKER.md`) and architecture plan (`docs/m14/M14_2_ARCHITECTURE_DECISIONS_AND_IMPLEMENTATION_PLAN.md`).

### Core M14C Gap IDs Covered
- **Dispatch & Matching:** `API-016` (driver decline/reject & candidate exclusion), `API-017` (automated reassignment & offer timeout), `API-018` (enrich `DispatchRead` with pickup/dropoff, ride type, passenger display info, fare estimate, expiry), `API-019` (real-time offer push + background expiry/cascade worker).
- **Ride & Trip Lifecycle:** `API-020` (passenger active ride/trip discovery), `API-021` (driver active trip discovery), `API-022` (driver trip history), `API-023` (passenger trip history), `API-024` (enrich `TripRead` & `TripDriverLocationRead` ETA + link `FareQuote` to `RideRequest`/`TripFare`).
- **Driver & Maps:** `API-008` (driver dashboard summary / active trip / stats), `API-054` (optional routing/ETA & geocoding integration — currently Haversine-only; `locations/` and `pricing/` are unmounted placeholders).
- **Cross-Cutting Dependencies:** `API-039` (in-trip chat/masked contact), `API-040`/`API-041` (Admin global dispatch & trip list endpoints), `API-046` (standard pagination envelopes).

### Key Findings Beyond the Initial Tracker
1. **Active-Trip Ride Expiration Bug (`backend/app/modules/rides/repository.py`):** `RideRequest.status` remains `'requested'` while an associated `Trip` is `'created'`, `'accepted'`, or `'in_progress'` (only transitioning to `'completed'` or `'cancelled'` when the trip ends). However, `RideRepository.expire_stale_for_passenger()` marks any `RideRequest` with `status == 'requested'` and `expires_at <= now` as `EXPIRED` without checking for an active `Trip` or `MATCHED` dispatch. If a trip outlives `RIDE_REQUEST_TTL_MINUTES` and the passenger calls `GET /rides` or `GET /rides/{id}`, the ride can be erroneously marked `EXPIRED`.
2. **Two-Step Offer Acceptance Race (`frontend/src/api/driver/offers.ts`, `useDriverOffers.ts`):** Drivers currently discover offers by polling/filtering `dispatch.offer_created` notifications and must execute `POST /trips/from-dispatch/{dispatch_id}` followed by `POST /trips/{trip_id}/accept`. There is no dedicated driver offers list (`GET /drivers/me/offers`) and no single-step atomic accept or decline endpoint on `dispatch`.
3. **Unmounted Placeholders:** `backend/app/modules/locations/` and `backend/app/modules/pricing/` are unmounted stubs (`"locations.router - placeholder"`, `"pricing.router - placeholder"`).

---

## 2. Verified Existing Backend Endpoint Inventory

All endpoints below were verified directly in `backend/app/api/v1/router.py` and the module routers:

| Module | Method & Path | Auth Dependency | Response Schema | Notes |
|---|---|---|---|---|
| **Rides** (`/api/v1/rides`) | `POST /` | `require_passenger` | `RideRequestRead` (`201`) | Creates ride in `requested`; checks `PassengerProfile` + E.164 phone; enforces `uq_ride_requests_one_active_per_passenger`. |
| | `GET /` | `require_passenger` | `RideRequestListResponse` | `{ items, total, limit, offset }`; filters by `status`; runs `expire_stale_for_passenger`. |
| | `GET /{ride_id}` | `require_passenger` | `RideRequestRead` | Owner-only (`404` otherwise); lazy-expires if overdue. |
| | `POST /{ride_id}/cancel` | `require_passenger` | `RideRequestRead` | Cancels `requested` ride; cascades to active `RideDispatch` and active `Trip`. |
| | `POST /{ride_id}/dispatch` | `require_passenger` | `DispatchRead` | Convenience alias for `DispatchService.request_dispatch`. |
| | `GET /{ride_id}/dispatch` | `require_passenger` | `DispatchRead` | Returns latest/active dispatch for `ride_id`. |
| **Dispatch** (`/api/v1/dispatch`) | `POST /rides/{ride_id}` | `get_current_user` | `DispatchRead` | Owning passenger or Admin; finds nearest eligible driver via PostGIS `ST_DWithin` and sets `matched` + emits `dispatch.offer_created`. |
| | `GET /rides/{ride_id}` | `get_current_user` | `DispatchRead` | Owning passenger, assigned driver, or Admin. |
| | `GET /{dispatch_id}` | `get_current_user` | `DispatchRead` | Owning passenger, assigned driver, or Admin. |
| | `POST /{dispatch_id}/cancel` | `get_current_user` | `DispatchRead` | Cancels `searching` or `matched` dispatch; idempotent. |
| **Trips** (`/api/v1/trips`) | `POST /from-dispatch/{dispatch_id}` | `get_current_user` | `TripRead` | Creates `Trip` in `created` state from `matched` dispatch; idempotent per `dispatch_id`. |
| | `GET /rides/{ride_id}` | `get_current_user` | `TripRead` | Participant or Admin. |
| | `GET /{trip_id}` | `get_current_user` | `TripRead` | Participant or Admin. |
| | `POST /{trip_id}/accept` | `require_driver` | `TripRead` | Assigned driver (`created -> accepted`); emits `ride.driver_assigned`. |
| | `POST /{trip_id}/start` | `require_driver` | `TripRead` | Assigned driver (`accepted -> in_progress`); sets driver `on_trip`; emits `trip.started`. |
| | `POST /{trip_id}/complete` | `require_driver` | `TripRead` | Assigned driver (`in_progress -> completed`); restores driver `online`, marks dispatch & ride `completed`, finalizes `TripFare`, records earning, emits `trip.completed` & Redis `trip_status`. |
| | `POST /{trip_id}/cancel` | `get_current_user` | `TripRead` | Passenger, assigned driver, or Admin; creates `CancellationCharge`; cancels dispatch/ride; restores driver `online`. |
| | `GET /{trip_id}/driver-location` | `get_current_user` | `TripDriverLocationRead` | `accepted`/`in_progress` only (`409` otherwise); Redis-first + PostgreSQL fallback. |
| | `GET /{trip_id}/location-history` | `get_current_user` | `TripLocationHistoryPage` | Paginated `{ trip_id, total, limit, offset, items }`. |
| | `GET /{trip_id}/fare` | `get_current_user` | `TripFareRead` | Finalized fare (`409` if not finalized). |
| **Fares** (`/api/v1/fares`) | `POST /estimate` | `PASSENGER` or `ADMIN` | `FareQuoteRead` (`201`) | Rate-limited; Haversine distance + average speed; `ride_request_id` is always `None`. |
| **Tracking** (`/api/v1/ws`) | `POST /tickets`, `WS /trips/{trip_id}/tracking`, `WS /drivers/location`, `WS /notifications` | Ticket / Role | `WsTicketResponse` / WS frames | Redis-backed single-use SHA-256 tickets + Pub/Sub. |

---

## 3. Detailed Gap Analysis

### 3.1 Dispatch Lifecycle, Decline, Expiry & Reassignment (`API-016`, `API-017`, `API-018`, `API-019`)

1. **`API-016` — Driver Offer Decline Endpoint (`POST /api/v1/dispatch/{dispatch_id}/decline`) & Active Offer Listing (`GET /api/v1/drivers/me/offers`)**
   - **Current State:** No decline endpoint exists (`dispatch/router.py`). A driver cannot reject an incoming `matched` offer, and `DispatchRepository.find_eligible_candidates()` has no exclusion list of drivers who already declined or timed out on the same `ride_request_id`.
   - **Frontend Workaround:** `useDriverOffers.ts` queries `GET /notifications?category=dispatch` and calls `dismissOfferLocally()` in React state only — refreshing the page brings the offer back, and the passenger stays stuck waiting.
   - **Required Behavior:**
     - Add `POST /api/v1/dispatch/{dispatch_id}/decline` (`require_driver`), optionally accepting `{ reason?: string }`.
     - Verify `dispatch.driver_profile_id == current_driver.id` and `dispatch.status == 'matched'` (and no active `Trip` beyond `created`, or cancel `created` trip if present).
     - Record the driver in `ride_dispatch_attempts` (or `declined_driver_ids` / attempt history table) so the driver is not immediately re-offered the same ride.
     - Immediately trigger next-candidate reassignment (or transition to `no_drivers_found` if exhausted) and emit `dispatch.cancelled` / `dispatch.offer_created` notifications.
     - Add `GET /api/v1/drivers/me/offers` (`require_driver`) returning active `matched` offers with enriched offer details so drivers do not depend solely on notification parsing.

2. **`API-017` & `API-019` — Offer Expiry Timeout & Automated Reassignment Worker**
   - **Current State:** `RideDispatch` (`dispatch/models.py`) has `assigned_at` but **no `offer_expires_at` column** and no background expiry worker. If a driver ignores an offer, `uq_ride_dispatches_active_driver` keeps that driver locked indefinitely and the passenger waits until `RideRequest.expires_at`.
   - **Required Behavior:**
     - Add `offer_expires_at` (`DateTime(timezone=True)`, nullable, indexed) on `ride_dispatches`, populated when `status = 'matched'` (e.g., `now + DISPATCH_OFFER_TTL_SECONDS`).
     - Implement an async background worker (`dispatch_expiry_worker.py`) using `SELECT ... FOR UPDATE SKIP LOCKED` to sweep `status == 'matched'` rows where `offer_expires_at <= now` (and no accepted/started `Trip` exists), record the timed-out driver attempt, and either reassign to the next eligible candidate or transition to `no_drivers_found` / `expired`.
     - Emit `dispatch.offer_expired` / `dispatch.cancelled` to the timed-out driver and `dispatch.offer_created` (to next driver) or `dispatch.no_drivers_found` (to passenger) via PostgreSQL outbox.

3. **`API-018` — Missing Pickup, Dropoff, Ride & Fare Context in `DispatchRead`**
   - **Current State:** `DispatchRead` (`dispatch/schemas.py:157-171`) only contains `id`, `ride_request_id`, `driver_profile_id`, `status`, `candidate_distance`, `assigned_at`, `cancelled_at`, `cancellation_reason`, `notes`, `created_at`, `updated_at`.
   - **Impact:** Drivers inspecting `GET /dispatch/{dispatch_id}` cannot see pickup/dropoff addresses, coordinates, `ride_type`, `passenger_count`, `offer_expires_at`, or estimated fare/distance before accepting! Furthermore, drivers get `403` if they try to call `GET /rides/{ride_id}`.
   - **Required Behavior:** Extend `DispatchRead` with optional backward-compatible fields (or a nested `ride_summary` / flat optional fields): `pickup_address`, `pickup_latitude`, `pickup_longitude`, `dropoff_address`, `dropoff_latitude`, `dropoff_longitude`, `ride_type`, `passenger_count`, `offer_expires_at`, `estimated_distance_meters`, `estimated_fare_paise`, and `passenger_first_name` (or display name, omitting phone/email at offer stage).

### 3.2 Ride & Trip Discovery, History, and Detail Hydration (`API-020`–`API-024`, `API-008`)

4. **`API-020` & `API-021` — Active Ride & Active Trip Discovery Endpoints**
   - **Current State:**
     - `PassengerLayout.tsx:102` and `DriverLayout.tsx:103` both disable the `"Active Trip"` sidebar nav item because no direct discovery endpoint exists.
     - `PassengerHomePage.tsx:40-43` only queries `GET /rides?status=requested&limit=1`, which misses active trip status details and does not return the `trip_id` needed to navigate directly to `/passenger/trips/:tripId`.
     - Drivers have no `GET /api/v1/drivers/me/active-trip` endpoint to recover an in-progress trip after page reload or login.
   - **Required Behavior:**
     - `GET /api/v1/rides/active` (`require_passenger`): returns the passenger's current non-terminal `RideRequest` (plus linked `dispatch_id` / `trip_id` if any), or `null` (`200 OK` with `null` body, or `204` — recommend `200` `RideActiveRead | null` for clean Axios/TanStack Query handling without 404 console noise).
     - `GET /api/v1/trips/active` (`get_current_user`) and/or `GET /api/v1/drivers/me/active-trip` (`require_driver`): returns the caller's active `Trip` (`created`, `accepted`, `in_progress`) hydrated with `TripRead` detail fields, or `null` when idle.

5. **`API-022` & `API-023` — Driver & Passenger Trip History Endpoints**
   - **Current State:**
     - `DriverTripHistoryPage.tsx:66-76` falls back to `GET /drivers/me/earnings/ledger`, so cancelled trips and zero-earning unsettled trips never appear, and route/status cannot be shown.
     - Passengers have `GET /rides` (`RideRequestListResponse`), but no `GET /api/v1/trips` list endpoint; `PaymentsPage.tsx` has to fetch `GET /rides` and issue N+1 `GET /trips/rides/{ride_id}` calls.
   - **Required Behavior:**
     - Add `GET /api/v1/drivers/me/trips` (`require_driver`) returning `{ items, total, limit, offset }` (`TripSummaryPage` / `EnrichedTripPage`) with `status` filter and `limit` (`1..100`) / `offset` (`>= 0`).
     - Add `GET /api/v1/trips` (`get_current_user`) scoped by role (`passenger_id` for Passenger, `driver_profile_id` for Driver, unrestricted for Admin — which also unblocks `API-041` for `AdminRidesPage.tsx`!) with `status`, `limit`, `offset` filters.

6. **`API-024` — Enrich `TripRead` & `TripDriverLocationRead` + End-to-End `FareQuote` Linking**
   - **Current State:**
     - `TripRead` (`trips/schemas.py:30-45`) exposes only raw UUIDs (`ride_request_id`, `dispatch_id`, `passenger_id`, `driver_profile_id`), `status`, timestamps, and `cancellation_reason`.
     - `DriverActiveTripPage.tsx` has no pickup/dropoff addresses or passenger name; `ActiveTripTrackingPage.tsx` makes a second `GET /rides/{id}` call and still lacks driver name, vehicle make/model/color/plate, and fare info; `AdminRidesPage.tsx:92-109` explicitly warns that pickup/dropoff street addresses are unavailable.
     - `TripDriverLocationRead` (`tracking/schemas.py:59-74`) has no `eta_seconds` or `remaining_distance_meters`.
     - `FareService.estimate_fare()` sets `FareQuote.ride_request_id = None`; `RideRequestCreate` has no `fare_quote_id`; `FareService.finalize_trip_fare()` never sets `TripFare.fare_quote_id`.
   - **Required Behavior:**
     - Extend `TripRead` with optional backward-compatible fields populated via `selectinload`:
       - Route: `pickup_address`, `pickup_latitude`, `pickup_longitude`, `dropoff_address`, `dropoff_latitude`, `dropoff_longitude`, `ride_type`, `passenger_count`.
       - Driver/Vehicle (visible to Passenger & Admin; also Driver): `driver_name`, `vehicle_make`, `vehicle_model`, `vehicle_color`, `vehicle_license_plate`, `vehicle_type`.
       - Passenger (visible to Driver & Admin; also Passenger): `passenger_name` (and masked/active-trip contact only if approved in `Decision #11`).
       - Fare summary: `estimated_fare_paise` (from linked `FareQuote` if present), `final_fare_paise` (from `TripFare` if finalized).
     - Accept optional `fare_quote_id: uuid.UUID | None = None` in `RideRequestCreate`: validate ownership (`quote.passenger_id == current_passenger.id`), `quote.ride_type == payload.ride_type`, not expired (`quote.expires_at > now`), and `quote.ride_request_id is None`, then set `FareQuote.ride_request_id = ride.id` inside `create_ride_request` and propagate `fare_quote_id` into `TripFare` inside `finalize_trip_fare()`.
     - Add `eta_seconds: int | None = None` and `remaining_distance_meters: float | None = None` to `TripDriverLocationRead` (computed via Haversine + `FARE_ESTIMATED_AVERAGE_SPEED_MPS` toward pickup during `accepted` and toward dropoff during `in_progress`).

7. **`API-008` — Driver Dashboard Operational Summary**
   - **Current State:** `DriverDashboardPage.tsx` calls profile, availability, earnings summary, and notifications separately, and lacks `today_trips_count`, `active_trip`, and `pending_offers_count`.
   - **Required Behavior:** Once `GET /drivers/me/active-trip` (`API-021`) and `GET /drivers/me/offers` (`API-016`) exist (plus optional `GET /drivers/me/dashboard` summary), the driver dashboard has full operational visibility without notification hacks.

8. **`API-054` — Maps / Routing / Geocoding Abstraction**
   - **Current State:** `fares/service.py` and `tracking/service.py` use `_haversine_meters`; `locations/` is an unmounted placeholder.
   - **Required Behavior:** Keep Haversine + configurable speed fallback as the zero-dependency default; defer external routing/geocoding API integration unless approved separately (`Decision #12`).

---

## 4. Database Schema, Migrations, Indexes & Concurrency Protections

### Existing Constraints & Indexes (Verified in Models)
- `ride_requests`:
  - `uq_ride_requests_one_active_per_passenger` (`status = 'requested'`)
  - `ix_ride_requests_passenger_created_at` (`passenger_id, created_at DESC`)
  - `ix_ride_requests_status_expires_at` (`status, expires_at`)
  - `ix_ride_requests_pickup_location` (GIST)
- `ride_dispatches`:
  - `uq_ride_dispatches_active_driver` (`status = 'matched' AND driver_profile_id IS NOT NULL`)
  - `uq_ride_dispatches_active_ride_request` (`status IN ('searching', 'matched')`)
- `trips`:
  - `uq_trips_ride_request_id` (unique), `uq_trips_dispatch_id` (unique)
  - `uq_trips_active_driver` (`status IN ('created', 'accepted', 'in_progress')`)
- `fare_quotes`:
  - `ride_request_id` (nullable FK -> `ride_requests.id`, `ON DELETE SET NULL`), `ix_fare_quotes_ride_request_id`
- `trip_fares`:
  - `fare_quote_id` (nullable FK -> `fare_quotes.id`, `ON DELETE SET NULL`)

### Required New Migrations (Reversible Alembic)
1. **Dispatch Offer Expiry & Attempt Tracking:**
   - Add `offer_expires_at: DateTime(timezone=True) | None` to `ride_dispatches` + partial index `ix_ride_dispatches_matched_offer_expires_at` (`WHERE status = 'matched' AND offer_expires_at IS NOT NULL`).
   - Add `ride_dispatch_attempts` table (`id`, `ride_request_id`, `dispatch_id`, `driver_profile_id`, `outcome` [`offered` | `declined` | `expired` | `accepted` | `cancelled`], `reason`, `attempted_at`, `responded_at`) with unique/index `(ride_request_id, driver_profile_id)` or index `(ride_request_id, outcome)` so declined/expired drivers are excluded from re-matching on the same ride request.
2. **Optional `RideRequest.fare_quote_id` (or use existing `FareQuote.ride_request_id`):**
   - `FareQuote.ride_request_id` already exists in `fares/models.py`! Adding a partial unique index `uq_fare_quotes_ride_request_id` (`WHERE ride_request_id IS NOT NULL`) avoids altering `ride_requests` unless a direct FK on `ride_requests` is preferred.
3. **Passenger Active Trip Index & Ride Expiry Guard:**
   - Add `ix_trips_passenger_status` (`passenger_id, status`) for fast `GET /trips/active` and `GET /trips` queries, plus `ix_trips_driver_created_at` (`driver_profile_id, created_at DESC`) for `GET /drivers/me/trips`.
   - Fix `RideRepository.expire_stale_for_passenger()` and `RideService.get_ride_request()` to exclude `RideRequest` rows that have an active `Trip` (`created`, `accepted`, `in_progress`) or `matched` `RideDispatch` (or check `NOT EXISTS` in SQL).

### Concurrency & Lock Ordering Rules
- Preserve the existing canonical lock hierarchy to prevent deadlocks:
  `RideRequest` -> `RideDispatch` -> `DriverProfile` -> `Trip`
- `dispatch_expiry_worker` must use `SELECT ... FOR UPDATE SKIP LOCKED` on `ride_dispatches` (`status = 'matched' AND offer_expires_at <= now`), then lock `RideRequest` -> `DriverProfile` -> `Trip` (or re-acquire in canonical order after `SKIP LOCKED` candidate selection) so simultaneous driver `accept_trip` vs `expire_offer` resolves deterministically (`200` accept OR `409` expired, never both).

---

## 5. Role-Based Authorization & PII Masking Matrix

| Resource / Action | Passenger | Driver | Admin | Uninvolved User |
|---|---|---|---|---|
| `GET /rides/active`, `POST /rides`, `GET /rides` | Own only (`require_passenger`) | `403` | `403` (uses `/trips` or admin endpoints) | `401` |
| `GET /drivers/me/offers`, `POST /dispatch/{id}/decline` | `403` | Assigned `driver_profile_id` only (`403` if other driver) | `403` (admin uses `/dispatch/{id}/cancel`) | `401` |
| `GET /dispatch/{id}` (enriched) | Owning ride's passenger | Provisionally assigned `driver_profile_id` only | Full read | `403` |
| `GET /drivers/me/active-trip`, `GET /drivers/me/trips` | `403` | Own `driver_profile_id` only | `403` | `401` |
| `GET /trips/active`, `GET /trips` | Own `passenger_id` | Own `driver_profile_id` | All trips (if unified) | `401` |
| `GET /trips/{id}` (enriched) | Owning `passenger_id` | Assigned `driver_profile_id` | Full read | `403` |

**PII Protection:**
- Never expose user email addresses, password/token metadata, or unmasked phone numbers in `DispatchRead` or `TripRead` unless `Decision #11` explicitly enables active-trip masked contact.
- `DispatchRead` exposes only pickup/dropoff route, `ride_type`, `passenger_count`, `estimated_fare_paise`, and `passenger_first_name` (or `PassengerProfile.full_name` first name).
- `TripRead` exposes `driver_name` (`DriverProfile.full_name`), vehicle make/model/color/license_plate/type, and `passenger_name` (`PassengerProfile.full_name` or `User.full_name` fallback).

---

## 6. Frontend Contract Dependencies & Backward-Compatibility Risks

1. **Backward Compatibility:** All additions to `RideRequestCreate` (`fare_quote_id?: string | null`), `DispatchRead`, `TripRead`, and `TripDriverLocationRead` **must be optional/additive** so all existing 108 frontend tests and 300+ backend tests continue passing without breaking existing callers.
2. **Frontend Integration Targets (Post-Backend M14C):**
   - `PassengerLayout.tsx:102` & `DriverLayout.tsx:103`: Enable `"Active Trip"` nav links using `GET /rides/active` / `GET /trips/active` / `GET /drivers/me/active-trip`.
   - `useDriverOffers.ts`: Consume `GET /drivers/me/offers`, show pickup/dropoff/fare/countdown (`offer_expires_at`), and wire `POST /dispatch/{id}/decline` instead of local-only `dismissOfferLocally()`.
   - `DriverTripHistoryPage.tsx`: Switch from `GET /drivers/me/earnings/ledger` to `GET /drivers/me/trips` so cancelled/unsettled trips and routes appear.
   - `DriverActiveTripPage.tsx` & `ActiveTripTrackingPage.tsx`: Render enriched `TripRead` route, participant, vehicle, fare, and `eta_seconds` fields directly, removing duplicate `GET /rides/{id}` fetches and raw UUID fallbacks.
   - `BookRidePage.tsx`: Pass `fare_quote_id` from `POST /fares/estimate` into `POST /rides`.
   - `AdminRidesPage.tsx` & `AdminDispatchPage.tsx`: Can optionally adopt `GET /trips` (`API-023` / `API-041`) and enriched `TripRead` / `DispatchRead` fields.

---

## 7. Test & Concurrency Verification Strategy

All backend tests must run against isolated `rideflow_test` (`APP_ENV=testing`):
1. **Unit & Integration Tests:**
   - Enriched `DispatchRead` & `TripRead` hydration (passenger, driver, vehicle, fare, route fields) + IDOR `403` for uninvolved users.
   - `FareQuote` linking: valid quote attaches to `RideRequest` and `TripFare`; expired/foreign/already-used quote returns `409`/`422`.
   - `GET /rides/active`, `GET /trips/active`, `GET /drivers/me/active-trip`, `GET /drivers/me/trips`, `GET /trips`, `GET /drivers/me/offers` pagination, filtering, and empty states.
   - `RideRepository.expire_stale_for_passenger()` regression test: active `Trip` protects `RideRequest` from lazy expiry past `expires_at`.
2. **Concurrency & Race Tests (`asyncio.gather`):**
   - Simultaneous `accept_trip` vs `decline_dispatch` -> deterministic winner (`200` vs `409`), no double assignment.
   - Simultaneous `accept_trip` vs `dispatch_expiry_worker` timeout -> deterministic winner (`200` vs `409`).
   - Simultaneous `decline_dispatch` triggers reassignment to second nearest eligible driver without re-offering to the declining driver.

---

## 8. Prioritized M14C Implementation Plan

| Sub-Milestone | Scope | Key Deliverables |
|---|---|---|
| **M14C.2 — Schema Hydration, Active Discovery & History** | `API-020`, `API-021`, `API-022`, `API-023`, `API-024`, `API-008`, Active-Trip Expiry Bugfix | Enrich `TripRead`, `DispatchRead`, `TripDriverLocationRead` (ETA); link `FareQuote -> RideRequest -> TripFare`; add `GET /rides/active`, `GET /trips/active`, `GET /drivers/me/active-trip`, `GET /drivers/me/trips`, `GET /trips`; fix `expire_stale_for_passenger` active-trip guard; add DB indexes. |
| **M14C.3 — Offer Decline, Timeout & Reassignment Engine** | `API-016`, `API-017`, `API-018`, `API-019` | Add `offer_expires_at` + `ride_dispatch_attempts` migration; `GET /drivers/me/offers`; `POST /dispatch/{id}/decline`; candidate exclusion & cascading reassignment; `dispatch_expiry_worker.py` with `SKIP LOCKED`; outbox events; concurrency tests. |
| **M14C.4 — Independent Security & Concurrency Review** | Verification Gate | Read-only audit of locking order, IDOR, PII masking, migration reversibility, and full backend regression suite. |
| **M14C.5 — Frontend Integration (Passenger, Driver, Admin)** | Wire M14C.2–M14C.3 APIs | Enable Active Trip nav links; wire driver offers/decline/countdown, driver trip history, enriched active trip & tracking views, `fare_quote_id` booking; update/add Vitest tests. |

---

## 9. Developer Decisions Requiring Explicit Approval

1. **Dispatch Acceptance Flow (`API-016` / `API-017`):**
   - *Option A (Recommended):* Keep `POST /trips/from-dispatch/{dispatch_id}` + `POST /trips/{trip_id}/accept` for backward compatibility, and optionally add a single atomic `POST /api/v1/dispatch/{dispatch_id}/accept` convenience endpoint (that creates + accepts the `Trip` in one transaction) for cleaner driver UX.
   - *Option B:* Keep only the existing two-step flow.
2. **Offer TTL & Reassignment Cascade Bounds (`API-017` / `API-019`):**
   - *Recommended Default:* `DISPATCH_OFFER_TTL_SECONDS = 30` (configurable in `Settings`), max cascade attempts per ride = `5` (or `DISPATCH_MAX_CANDIDATES`), after which dispatch transitions to `no_drivers_found`.
3. **Active Trip Discovery Endpoint Shape (`API-020` / `API-021`):**
   - *Recommended Default:* Return `200 OK` with `null` when no active ride/trip exists (matching `RideActiveRead | null` / `TripRead | null`) rather than `404` to avoid spurious browser console errors during background nav polling.
4. **Passenger/Driver Contact Visibility (`Decision #11` / `API-039`):**
   - *Recommended Default:* Keep phone numbers hidden/masked in `TripRead` and `DispatchRead` during M14C (expose display names + vehicle details only); address in-trip chat or masked calling separately if needed.
5. **Routing & ETA Source (`Decision #12` / `API-054`):**
   - *Recommended Default:* Compute `eta_seconds` and `remaining_distance_meters` using Haversine + `FARE_ESTIMATED_AVERAGE_SPEED_MPS` in M14C, deferring external Google/OSRM routing integration.
