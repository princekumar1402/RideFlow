# RideFlow M15.1 — Admin Passenger Governance: Architecture Review & Implementation Plan

**Date:** 2026-12-25
**Branch:** `feat/m15-admin-governance`
**Base Commit:** `0dac4c66f93d4ff31ef7a0c552529c4d6940d3c0`
**Mode:** Read-Only Architecture Review & Planning (No Production Code or Schema Changes)

---

## 1. Existing Implementation Findings

- **Users & Passenger Profiles (`backend/app/modules/users/models.py`, `service.py`):**
  - `User` already includes `id`, `email` (unique lower index `uq_users_email_lower`), `role` (`user_role` enum: `passenger`, `driver`, `admin`), `is_active`, `token_version` (integer, default `1`), `email_verified_at`, `full_name`, `created_at`, `updated_at`.
  - `PassengerProfile` (`1:1` with `User`, `ondelete="CASCADE"`) includes `id`, `user_id`, `full_name`, `phone_number`, `emergency_contact_name`, `emergency_contact_phone`, `default_pickup_notes`, `created_at`, `updated_at`.
  - `UserService.deactivate_account` demonstrates the authoritative revocation pattern: increment `token_version`, call `RefreshTokenRepository.revoke_all_for_user(db_user.id, revoked_at=now)`, and handle active rides/dispatches/trips.
- **Auth & Token Revocation (`backend/app/modules/auth/dependencies.py`, `repository.py`):**
  - `get_current_user` validates `user.is_active` and compares JWT `tv` against `user.token_version`, rejecting stale tokens immediately.
  - `require_admin` enforces `UserRole.ADMIN` + active account.
  - `RefreshTokenRepository.revoke_all_for_user(user_id, revoked_at)` atomically revokes all active refresh tokens for a user.
- **Admin Module (`backend/app/modules/admin/`):**
  - `AdminService` (`service.py`), `AdminRepository` (`repository.py`), and `router.py` manage drivers, vehicles, and `AdminAuditLog` (`/admin/drivers`, `/admin/vehicles`, `/admin/audit-logs`).
  - `AdminAuditLog` (`models.py`) is append-only (`created_at` only), already has `target_user_id` (nullable UUID FK to `users.id`), `reason` (`String(500)`), `previous_status`, `new_status`, and `audit_metadata` (`JSONB`).
  - However, `target_type` (`admin_audit_target_type` PostgreSQL ENUM) currently only allows `("driver_profile", "vehicle")`, and `action` (`admin_audit_action` PostgreSQL ENUM) only allows driver/vehicle actions.
- **Shared Pagination (`backend/app/schemas/pagination.py`):**
  - `PaginatedResponse[T]` (`items`, `total`, `limit`, `offset`) and `PaginationParams` (`limit` 1..100, `offset >= 0`) are ready for reuse.
- **Frontend Admin Console (`frontend/src/`):**
  - `/admin/passengers` is mounted in `frontend/src/app/router.tsx` and currently renders a capability notice in `AdminPassengersPage.tsx`.
  - `AdminDriversPage.tsx` + `AdminDriverDetailPage.tsx` provide the established search/filter/pagination/confirmation-with-reason UI pattern.

---

## 2. Confirmed Gaps & API Identifier Reconciliation

### M15.1 Confirmed Gaps
1. **No Admin Passenger Endpoints:** `GET /api/v1/admin/passengers`, `GET /api/v1/admin/passengers/{user_id}`, `POST /api/v1/admin/passengers/{user_id}/suspend`, and `POST /api/v1/admin/passengers/{user_id}/activate` do not exist.
2. **Audit Enum Coverage:** `admin_audit_target_type` and `admin_audit_action` PostgreSQL enums lack passenger target/action values (`passenger_user`, `passenger_suspended`, `passenger_activated`).
3. **Frontend Integration:** `AdminPassengersPage.tsx` has no API client, hooks, directory table, search/filter/pagination, detail route (`/admin/passengers/:userId`), or suspend/activate confirmation dialogs.

### API Identifier Reconciliation (`API-042` & `API-045`)
- **`API-042` Conflict Resolution:** Per `docs/m14/M14_1_BACKEND_API_GAP_MASTER_TRACKER.md`, **`API-032`** is *Admin Historical Payouts List (`GET /api/v1/admin/payouts`)* (completed in M14D.4), whereas **`API-042`** is *Global Admin Dispatch Queue List & Manual Reassignment (`GET /api/v1/admin/dispatches`)* (still pending for M15.2). M14D.4/M14E notes that referred to `API-042` as payouts were a numbering mix-up; `API-042` remains reserved exclusively for the Admin dispatch queue in M15.2.
- **`API-045` Distinction:** Financial audit date filtering (`created_from`/`created_to` on `GET /api/v1/admin/reconciliation/audit-logs`) was completed in M14D.5. General Admin audit date filtering (`created_from`/`created_to` on `GET /api/v1/admin/audit-logs`) remains planned for M15.2/M15.3; M15.1 will persist passenger audit events into `admin_audit_logs` cleanly so they appear in `GET /api/v1/admin/audit-logs`.

---

## 3. Proposed Backend Endpoint Contracts

All routes sit under `/api/v1/admin` with `Depends(require_admin)`:

1. **`GET /api/v1/admin/passengers`** (`API-006`)
   - **Query Params:** `q: str | None` (searches `User.email`, `User.full_name`, `PassengerProfile.full_name`, `PassengerProfile.phone_number` via case-insensitive `ILIKE`), `is_active: bool | None`, `has_profile: bool | None`, `limit: int = Query(20, ge=1, le=100)`, `offset: int = Query(0, ge=0)`.
   - **Response (`200`):** `PaginatedResponse[AdminPassengerSummary]` (`{ items, total, limit, offset }`), ordered deterministically by `(User.created_at.desc(), User.id.desc())`.
   - **Safe Fields (`AdminPassengerSummary`):** `user_id`, `email`, `user_full_name`, `is_active`, `email_verified_at`, `has_profile`, `passenger_profile_id`, `profile_full_name`, `phone_number`, `ride_count`, `created_at`, `updated_at`. Never exposes `hashed_password` or token hashes.

2. **`GET /api/v1/admin/passengers/{user_id}`** (`API-006`)
   - **Response (`200`):** `AdminPassengerDetail` (extends summary with `default_pickup_notes`, `emergency_contact_name`, `emergency_contact_phone`, `completed_trips_count`, `active_ride_id`, `recent_rides` summary or counts).
   - **Errors:** `404` if user does not exist or `user.role != UserRole.PASSENGER` (prevents inspecting Admin/Driver accounts through passenger endpoints).

3. **`POST /api/v1/admin/passengers/{user_id}/suspend`** (`API-007`)
   - **Request:** `AdminReasonRequest` (`reason: str`, `5–500` chars, `extra="forbid"`).
   - **Behavior (single DB transaction):**
     - Lock `User` row with `FOR UPDATE`.
     - Return `404` if not found; `409` if `user.id == admin_user.id` (self-suspension); `409`/`400` if `user.role != UserRole.PASSENGER`; `409` if `not user.is_active` (already suspended — clear conflict error, no duplicate audit noise).
     - Check active ride/trip/dispatch state: reject with `409` if passenger has an `in_progress` trip (or optionally cancel pending/created ride cleanly; recommending `409` on active `in_progress` trip matching `suspend_driver`, while allowing suspension when idle/completed).
     - Set `user.is_active = False`, `user.token_version += 1`, call `RefreshTokenRepository.revoke_all_for_user(user.id, revoked_at=now)`, and write `AdminAuditLog(target_type=PASSENGER_USER, target_user_id=user.id, action=PASSENGER_SUSPENDED, previous_status="active", new_status="suspended", reason=payload.reason)`.
   - **Response (`200`):** `AdminPassengerDetail`.

4. **`POST /api/v1/admin/passengers/{user_id}/activate`** (`API-007`)
   - **Request:** `AdminReasonRequest` (`reason: str`, `5–500` chars, `extra="forbid"`).
   - **Behavior (single DB transaction):**
     - Lock `User` row with `FOR UPDATE`.
     - Return `404` if not found; `409` if `user.role != UserRole.PASSENGER`; `409` if `user.is_active` (already active).
     - Set `user.is_active = True` and write `AdminAuditLog(target_type=PASSENGER_USER, target_user_id=user.id, action=PASSENGER_ACTIVATED, previous_status="suspended", new_status="active", reason=payload.reason)`.
   - **Response (`200`):** `AdminPassengerDetail`.

---

## 4. Data Model & Migration Assessment

- **Existing Tables Sufficient?** Almost — `users`, `passenger_profiles`, `refresh_tokens`, and `admin_audit_logs` already hold every required column (`admin_audit_logs.target_user_id` already exists!).
- **Migration Required:** **Yes, one minimal reversible Alembic migration** (`add_passenger_admin_audit_enums`) to extend PostgreSQL native enums:
  - `ALTER TYPE admin_audit_target_type ADD VALUE IF NOT EXISTS 'passenger_user'`
  - `ALTER TYPE admin_audit_action ADD VALUE IF NOT EXISTS 'passenger_suspended'`
  - `ALTER TYPE admin_audit_action ADD VALUE IF NOT EXISTS 'passenger_activated'`
  - *(Note: PostgreSQL enum `ADD VALUE` cannot run inside a transaction block in older patterns unless `autocommit_block()` is used in Alembic `upgrade()`; `downgrade()` can document enum value retention or recreate enum safely if no rows reference them.)*
- No changes to `users` or `passenger_profiles` tables are needed.

---

## 5. Security & Transaction Design

- **RBAC & IDOR:** `require_admin` on all 4 endpoints. Rejects unauthenticated (`401`) and Passenger/Driver (`403`). Non-passenger `user_id` targets return `404` on `GET` and `409` on `POST` mutations so Admin cannot accidentally suspend another Admin or Driver via passenger controls.
- **Immediate JWT & Refresh Revocation:** Incrementing `User.token_version` invalidates all existing access tokens on the very next `get_current_user` check; `revoke_all_for_user` prevents refresh-token rotation.
- **Concurrency & Atomicity:** `SELECT ... FOR UPDATE` on `User` serializes concurrent suspend/activate requests on the same passenger (`second` concurrent request sees updated `is_active` and returns `409` cleanly). `AdminAuditLog` is inserted in the same `async with self._transaction():` block — if audit insert fails, `is_active`, `token_version`, and refresh revocation roll back atomically.
- **Filter/Count Consistency:** `AdminRepository.list_passengers` will build a single shared `WHERE` predicate applied to both `SELECT count(distinct users.id)` and the paginated `LEFT OUTER JOIN passenger_profiles` query.

---

## 6. Frontend Implementation Plan

- **API Client (`frontend/src/api/admin/passengers.ts` + `types/admin.ts`):**
  - `listAdminPassengers`, `getAdminPassengerDetail`, `suspendAdminPassenger`, `activateAdminPassenger`.
- **Hooks (`frontend/src/hooks/admin/useAdminPassengers.ts`):**
  - `adminPassengerQueryKeys` (`list`, `detail`), `useAdminPassengersListQuery`, `useAdminPassengerDetailQuery`, `useSuspendAdminPassengerMutation`, `useActivateAdminPassengerMutation` (invalidating `["admin", "passengers"]` and `["admin", "audit-logs"]`).
- **Pages & Routing:**
  - `AdminPassengersPage.tsx`: Search input (`q`), `is_active` & `has_profile` filters, `PaginatedResponse` controls (`offset + items.length < total`, `Previous` enabled whenever `offset > 0`), loading/empty/error/retry states, and link to `/admin/passengers/:userId`.
  - `AdminPassengerDetailPage.tsx` (mounted at `/admin/passengers/:userId` in `router.tsx`): Safe identity/profile summary, ride counts, Suspend/Activate confirmation panel with 5–500 char reason validation, pending-button disable guard, and feedback/error banners.
  - `AdminAuditLogsPage.tsx`: Add `passenger_suspended`, `passenger_activated` and `passenger_user` options to the Admin Operations audit filter dropdowns.

---

## 7. Test Plan (`APP_ENV=testing`, `rideflow_test`)

- **Backend (`backend/tests/test_m15_1_admin_passengers.py`):**
  - RBAC matrix (`401` unauth, `403` passenger/driver, `200` admin).
  - Non-passenger target rejection (`404` on `GET`, `409` on `suspend`/`activate`), unknown UUID `404`, self-suspension `409`.
  - Directory search (`q` across email, user `full_name`, profile `full_name`, `phone_number`), `is_active` and `has_profile` filters, `PaginatedResponse` bounds (`limit=101 -> 422`, `offset=-1 -> 422`).
  - Suspend sets `is_active=False`, increments `token_version`, revokes all `RefreshToken`s, blocks existing JWT immediately (`401`/`403`), and writes `AdminAuditLog`.
  - Activate restores `is_active=True`, allows fresh login, writes `AdminAuditLog`.
  - Audit-log failure rolls back `is_active`, `token_version`, and refresh revocation atomically.
  - Concurrent `asyncio.gather` suspend + suspend / suspend + activate serialize cleanly (`[200, 409]`).
- **Frontend (`frontend/src/test/m15AdminPassengers.test.tsx`):**
  - Role guard (`403`/redirect for non-admin), directory search/filters/pagination, detail view, suspend/activate reason validation (`< 5` chars rejected), duplicate-submit disable, and cache invalidation.

---

## 8. Exact Implementation File List & Acceptance Criteria

- **Backend:**
  - `backend/migrations/versions/<rev>_add_passenger_admin_audit_enums.py` (new)
  - `backend/app/modules/admin/models.py` (add enum values)
  - `backend/app/modules/admin/schemas.py` (add `AdminPassengerSummary`, `AdminPassengerDetail`, `AdminPassengerListResponse`)
  - `backend/app/modules/admin/repository.py` (add `list_passengers`, `get_passenger_detail`, `get_passenger_user_for_update`)
  - `backend/app/modules/admin/service.py` (add `list_passengers`, `get_passenger_detail`, `suspend_passenger`, `activate_passenger`)
  - `backend/app/modules/admin/router.py` (mount 4 passenger endpoints)
  - `backend/tests/test_m15_1_admin_passengers.py` (new)
- **Frontend:**
  - `frontend/src/types/admin.ts`
  - `frontend/src/api/admin/passengers.ts` (new)
  - `frontend/src/hooks/admin/useAdminPassengers.ts` (new)
  - `frontend/src/pages/admin/AdminPassengersPage.tsx`
  - `frontend/src/pages/admin/AdminPassengerDetailPage.tsx` (new)
  - `frontend/src/pages/admin/AdminAuditLogsPage.tsx`
  - `frontend/src/app/router.tsx`
  - `frontend/src/test/m15AdminPassengers.test.tsx` (new)

**Acceptance Criteria:** All 4 endpoints + UI implemented, Alembic `check` clean, all backend & frontend tests pass (`rideflow_test`), `npm run typecheck` & `npm run build` clean, `git diff --check` clean.
