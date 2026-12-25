# RideFlow M15.2 — Global Admin Operations Lists: Read-Only Architecture Review

**Date:** 2026-12-25
**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `feat/m15-admin-governance`
**Base Commit:** `0dac4c66f93d4ff31ef7a0c552529c4d6940d3c0`
**Architecture Verdict:** **APPROVED WITH CONDITIONS** *(Read-only global lists approved; manual dispatch reassignment deferred)*

---

## 1. Executive Summary

M15.2 introduces global Admin operational visibility across Ride Requests (`API-040`), Trips (`API-041`), and Dispatch Queue (`API-042`). Inspection of the FastAPI backend and React Admin frontend confirms that none of these three global list endpoints currently exist; `AdminRidesPage.tsx` and `AdminDispatchPage.tsx` perform UUID-only lookups.

- **Recommendation:** Implement **read-only** `GET /api/v1/admin/rides`, `GET /api/v1/admin/trips`, and `GET /api/v1/admin/dispatches` using `require_admin`, `PaginatedResponse[T]`, privacy-safe summary projections, and single-query SQL joins/subqueries (zero N+1 queries).
- **Dispatch Reassignment:** **Defer** manual dispatch reassignment/retry out of M15.2 because no authoritative endpoint or audit contract exists yet and doing so safely requires dedicated state-machine & lock-hierarchy approval.

---

## 2. Original API Tracker Findings & Exact Identifiers

- **`API-040`:** Global Admin Ride Request List (`GET /api/v1/admin/rides`) — **Missing**.
- **`API-041`:** Global Admin Trip List (`GET /api/v1/admin/trips`) — **Missing**.
- **`API-042`:** Global Admin Dispatch Queue List (`GET /api/v1/admin/dispatches`) — **Missing**. *(Note: `API-032` is Admin Historical Payouts List, already completed in M14D.4; `API-042` refers exclusively to global Admin dispatch operations, not payouts.)*

---

## 3. Existing Backend Implementation Inventory

- `backend/app/modules/admin/router.py`: Exposes `/status`, `/drivers*`, `/vehicles*`, `/audit-logs`, and M15.1 `/passengers*`. **No** `/rides`, `/trips`, or `/dispatches` routes exist.
- `backend/app/modules/rides/models.py`: `RideRequest` (`id`, `passenger_id`, `pickup_address`, `dropoff_address`, `ride_type`, `passenger_count`, `status` [`requested`, `completed`, `cancelled`, `expired`], `requested_at`, `expires_at`, `cancelled_at`, `expired_at`, `created_at`).
- `backend/app/modules/trips/models.py`: `Trip` (`id`, `ride_request_id`, `dispatch_id`, `passenger_id`, `driver_profile_id`, `status` [`created`, `accepted`, `in_progress`, `completed`, `cancelled`], `accepted_at`, `started_at`, `completed_at`, `cancelled_at`, `created_at`), linked to `TripFare` (`total_amount_paise`) and `Payment` (`status`).
- `backend/app/modules/dispatch/models.py`: `RideDispatch` (`id`, `ride_request_id`, `driver_profile_id`, `status` [`searching`, `matched`, `completed`, `no_drivers_found`, `cancelled`, `expired`], `candidate_distance`, `assigned_at`, `offer_expires_at`, `cancelled_at`, `created_at`) and `RideDispatchAttempt` (`attempt_number` 1..5, `outcome`, `offered_at`, `expires_at`, `responded_at`).
- `backend/app/schemas/pagination.py`: `PaginatedResponse[T]` (`items`, `total`, `limit`, `offset`).

---

## 4. Proposed Endpoint Contracts

All three endpoints sit under `/api/v1/admin` with `Depends(require_admin)` and `limit: int = Query(20, ge=1, le=100)`, `offset: int = Query(0, ge=0)`:

### A. `GET /api/v1/admin/rides` (`API-040`)
- **Filters:** `status: RideRequestStatus | None`, `ride_type: RideType | None`, `passenger_id: uuid.UUID | None`, `q: str | None` (escaped `ILIKE` on `pickup_address`, `dropoff_address`, or UUID prefix), `created_from: datetime | None`, `created_to: datetime | None`.
- **Ordering:** `(RideRequest.created_at.desc(), RideRequest.id.desc())`.
- **Response (`PaginatedResponse[AdminRideSummary]`):** `id`, `passenger_id`, `passenger_display_name`, `pickup_address`, `dropoff_address`, `ride_type`, `passenger_count`, `status`, `requested_at`, `expires_at`, `created_at`, `trip_id` (nullable), `dispatch_id` (nullable).

### B. `GET /api/v1/admin/trips` (`API-041`)
- **Filters:** `status: TripStatus | None`, `passenger_id: uuid.UUID | None`, `driver_profile_id: uuid.UUID | None`, `q: str | None` (escaped `ILIKE` on `RideRequest.pickup_address`, `RideRequest.dropoff_address`, `DriverProfile.full_name`, `PassengerProfile.full_name`), `created_from: datetime | None`, `created_to: datetime | None`.
- **Ordering:** `(Trip.created_at.desc(), Trip.id.desc())`.
- **Response (`PaginatedResponse[AdminTripSummary]`):** `id`, `ride_request_id`, `dispatch_id`, `passenger_id`, `driver_profile_id`, `passenger_display_name`, `driver_display_name`, `pickup_address`, `dropoff_address`, `status`, `total_amount_paise` (nullable from `TripFare`), `accepted_at`, `started_at`, `completed_at`, `cancelled_at`, `created_at`.

### C. `GET /api/v1/admin/dispatches` (`API-042`)
- **Filters:** `status: DispatchStatus | None`, `ride_request_id: uuid.UUID | None`, `driver_profile_id: uuid.UUID | None`, `created_from: datetime | None`, `created_to: datetime | None`.
- **Ordering:** `(RideDispatch.created_at.desc(), RideDispatch.id.desc())`.
- **Response (`PaginatedResponse[AdminDispatchSummary]`):** `id`, `ride_request_id`, `driver_profile_id`, `driver_display_name`, `status`, `candidate_distance`, `attempt_count` (aggregated from `RideDispatchAttempt`), `latest_attempt_number`, `assigned_at`, `offer_expires_at`, `cancelled_at`, `created_at`.

---

## 5. Existing Pagination & Filtering Patterns

- Use `PaginatedResponse` (`{ items, total, limit, offset }`), `limit` 1..100, `offset >= 0`.
- Build a single `filters` list shared between `SELECT count(...)` and the `SELECT ... LIMIT/OFFSET` query so `total` always matches filtered results.
- Use `_escape_like` for `ILIKE` search (`q`) and validate `created_from <= created_to` (returning `422` if inverted).

---

## 6. Dispatch Reassignment Feasibility & Recommendation

- **Current State:** Manual Admin dispatch reassignment/retry is **not supported** by an authoritative endpoint. `RideDispatch` enforces `uq_ride_dispatches_active_driver` and `uq_ride_dispatches_active_ride_request`; `RideDispatchAttempt` enforces `attempt_number <= 5` and `uq_ride_dispatch_attempts_ride_driver`; `AdminAuditLog` has no `dispatch` target or action enum values.
- **Recommendation:** **Do NOT implement manual reassignment or retry in M15.2.** Keep M15.2 strictly read-only (`GET /admin/rides`, `GET /admin/trips`, `GET /admin/dispatches`), and defer any manual reassignment mutation to a separately approved scope.

---

## 7. Frontend Implementation Inventory

- `frontend/src/pages/admin/AdminRidesPage.tsx`: Currently UUID-lookup-only (`Trip ID` / `Ride Request ID`). Can add **Rides List** (`GET /admin/rides`) and **Trips List** (`GET /admin/trips`) tabs alongside **Direct Lookup** (matching `AdminPaymentsPage.tsx`'s tab pattern so existing M13.2E lookup tests remain intact).
- `frontend/src/pages/admin/AdminDispatchPage.tsx`: Currently UUID-lookup-only (`Dispatch ID` / `Ride Request ID`). Can add **Dispatch Queue** (`GET /admin/dispatches`) tab alongside **Direct Lookup**.
- `frontend/src/api/admin/operations.ts`, `frontend/src/hooks/admin/useAdminOperations.ts`, `frontend/src/types/admin.ts`: Add typed list functions, query keys, and `useQuery` hooks reusing `AdminPaginatedResponse<T>` and `shouldRetryAdminQuery`.

---

## 8. Security & Privacy Assessment

- **RBAC:** `require_admin` on all 3 endpoints (`401` unauth, `403` passenger/driver).
- **PII Minimization:** List summaries omit emails, phone numbers, emergency contacts, pickup notes, and raw GPS coordinates; display names use safe `full_name` fields only.
- **Query Efficiency:** Use SQL `LEFT OUTER JOIN` and grouped subqueries (`attempt_count`, `trip_id`/`dispatch_id`) so each list endpoint executes at most 2 queries (`COUNT` + `SELECT`) with zero N+1 round-trips.

---

## 9. Migration & Indexing Requirements

- **No Alembic migration required** for M15.2 read-only list endpoints. Existing FKs and indexes (`ix_trips_passenger_status`, `ix_trips_driver_created_at`, `ix_ride_dispatches_*`) are sufficient for current scale; composite `(status, created_at DESC)` indexes can be added later if table sizes warrant them.

---

## 10. Detailed Focused Test Plan (`APP_ENV=testing`, `rideflow_test`)

- **Backend (`backend/tests/test_m15_2_admin_operations_lists.py`):**
  - RBAC (`401` unauth, `403` passenger/driver, `200` admin) for all 3 endpoints.
  - Rides list: status, `ride_type`, `passenger_id`, `q` search, `created_from`/`created_to`, inverted dates `422`, pagination bounds (`limit=101 -> 422`, `offset=-1 -> 422`), deterministic ordering, accurate `total`, empty state.
  - Trips list: status, `passenger_id`, `driver_profile_id`, `q` search, date range, `TripFare` total hydration, PII absence assertions (no email/phone).
  - Dispatch queue: status, `ride_request_id`, `driver_profile_id`, date range, `attempt_count` & `offer_expires_at` hydration.
- **Frontend (`frontend/src/test/m15_2AdminOperationsLists.test.tsx`):**
  - Tabbed Rides/Trips/Direct Lookup and Dispatch Queue/Direct Lookup rendering, filters, pagination (`offset + items.length < total`, `Previous` on empty page at `offset > 0`), error retry, and existing M13.2E `adminOperations.test.tsx` compatibility.

---

## 11. Dependencies & Risks

- **Dependencies:** M14C enriched schemas and M15.1 admin router/pagination patterns.
- **Risks:** Preserving existing `AdminRidesPage` and `AdminDispatchPage` Direct Lookup tests — mitigated by keeping `Direct Lookup` as a tab (or default-accessible mode matching `AdminPaymentsPage.tsx`).

---

## 12. Recommended Implementation Sequence

1. Add `AdminRideSummary`, `AdminTripSummary`, `AdminDispatchSummary` (+ list responses) in `backend/app/modules/admin/schemas.py`.
2. Add `list_rides`, `list_trips`, `list_dispatches` in `backend/app/modules/admin/repository.py` and `service.py`.
3. Mount `GET /rides`, `GET /trips`, `GET /dispatches` in `backend/app/modules/admin/router.py`.
4. Add and run `backend/tests/test_m15_2_admin_operations_lists.py`.
5. Add frontend types, APIs, hooks, and UI tabs in `AdminRidesPage.tsx` and `AdminDispatchPage.tsx`, plus Vitest coverage.

---

## 13. Explicit File List Expected to Change

- **Backend:** `backend/app/modules/admin/schemas.py`, `repository.py`, `service.py`, `router.py`, `backend/tests/test_m15_2_admin_operations_lists.py` (new).
- **Frontend:** `frontend/src/types/admin.ts`, `frontend/src/api/admin/operations.ts`, `frontend/src/hooks/admin/useAdminOperations.ts`, `frontend/src/pages/admin/AdminRidesPage.tsx`, `frontend/src/pages/admin/AdminDispatchPage.tsx`, `frontend/src/test/m15_2AdminOperationsLists.test.tsx` (new), `frontend/src/test/adminOperations.test.tsx` (if tab click is needed).

---

## 14. Out-of-Scope Items

- Manual dispatch reassignment/retry (`POST /admin/dispatches/{id}/reassign|retry`).
- Admin analytics summary (`API-044`) and general audit date filters (`API-045`) -> M15.3.
- KYC document storage (`API-010`/`014`) -> M16.

---

## 15. Final Architecture Verdict

**APPROVED WITH CONDITIONS** — Proceed with M15.2 implementation limited strictly to read-only global list endpoints (`GET /api/v1/admin/rides`, `GET /api/v1/admin/trips`, `GET /api/v1/admin/dispatches`) and their Admin frontend integrations, leaving manual dispatch reassignment out of scope.
