# RideFlow — M14E Deferred Scope Audit

**Date:** 2026-12-25  
**Branch:** `feat/m14-backend-completion`  
**Mode:** Audit & Planning Only (No Code or Schema Changes)

---

## 1. Executive Summary

Following the M14 Final Acceptance Gate (**PASS WITH LIMITATIONS**), this audit verifies the exact implementation status of every deferred **M14E** capability against the actual FastAPI codebase (`backend/app/modules/admin/router.py`, `backend/app/modules/payments/router.py`) and React frontend (`frontend/src/pages/admin/`).

- **Already Implemented in M14D (Remove from M14E backlog):**
  - `API-043` (`GET /api/v1/admin/payments`, `GET /api/v1/admin/refunds`) — implemented in M14D.3, integrated in `AdminPaymentsPage.tsx` (M14D.7).
  - `API-042` Payouts (`GET /api/v1/admin/payouts`, `/pending`, `/batches/prepare`, `/settle-manual`) — implemented in M14D.4, integrated in `AdminPayoutsPage.tsx` (M14D.7).
  - `API-045` Financial Audit Date Filters (`created_from`/`created_to` on `GET /api/v1/admin/reconciliation/audit-logs`) — implemented in M14D.5, integrated in `AdminAuditLogsPage.tsx` (M14D.7).
- **Genuinely Missing / Deferred M14E Scope:**
  1. `API-006` / `API-007`: Admin Passenger Directory & Account Suspend/Activate.
  2. `API-040` / `API-041` (+ `API-042` Dispatch Queue): Global Admin Ride, Trip, and Dispatch lists.
  3. `API-044` / `API-045` (General Audit): Admin Platform Analytics Summary & `created_from`/`created_to` + expanded `target_type` on `GET /api/v1/admin/audit-logs`.
  4. `API-010` / `API-014`: Driver KYC & Vehicle Compliance Document Storage, Upload, and Per-Document Review.

---

## 2. Detailed Requirement-by-Requirement Audit

### A. `API-006` / `API-007` — Admin Passenger List & Account Governance
- **Status:** **MISSING**
- **Backend Routes:** None in `backend/app/modules/admin/router.py`. Missing:
  - `GET /api/v1/admin/passengers`
  - `GET /api/v1/admin/passengers/{user_id}`
  - `POST /api/v1/admin/passengers/{user_id}/suspend`
  - `POST /api/v1/admin/passengers/{user_id}/activate`
- **Frontend State:** `frontend/src/pages/admin/AdminPassengersPage.tsx` renders an honest `"Passenger List & Management Endpoints Are Not Implemented"` capability notice.
- **Database / Migrations:**
  - `API-006` requires **no schema changes** (left outer join `users` + `passenger_profiles` + aggregate `ride_requests`).
  - `API-007` can reuse `User.is_active` + `User.token_version` (atomic increment on suspend to invalidate JWTs immediately) + `RefreshToken` revocation + `AdminAuditLog` (or add nullable `suspended_reason`/`suspended_at` if desired). Expanding `AdminAuditLog` to support `passenger_user` target requires a small Alembic migration if `target_type` is an enum/check constraint.
- **Security & Authorization:** `require_admin`; never return `hashed_password` or token hashes; disallow self-suspension or targeting non-passenger roles (`409`/`400`); mandatory reason (`5–500` chars).
- **Pagination, Filtering & Audit:** `PaginatedResponse[AdminPassengerRead]` (`{ items, total, limit, offset }`), `limit` 1..100, filters `q` (email/name/phone), `is_active`, `has_profile`, deterministic sort (`created_at DESC, id DESC`).
- **Tests:** Missing (0 backend tests; frontend has role-guard + capability notice test in `adminOperations.test.tsx`).
- **Dependencies:** `API-045` (if `AdminAuditLog` is extended for passenger targets).

### B. `API-040` / `API-041` (+ `API-042` Dispatch List) — Global Admin Ride, Trip & Dispatch Lists
- **Status:** **MISSING**
- **Backend Routes:** `backend/app/modules/admin/router.py` has no ride, trip, or dispatch endpoints. Missing:
  - `GET /api/v1/admin/rides`
  - `GET /api/v1/admin/trips`
  - `GET /api/v1/admin/dispatches` (and optional `POST /api/v1/admin/dispatches/{dispatch_id}/retry|reassign`)
- **Frontend State:**
  - `frontend/src/pages/admin/AdminRidesPage.tsx` supports UUID-only lookup (`GET /trips/{id}`, `GET /trips/rides/{id}`).
  - `frontend/src/pages/admin/AdminDispatchPage.tsx` supports UUID-only lookup (`GET /dispatch/{id}`, `GET /dispatch/rides/{id}`).
- **Database / Migrations:** None required for read-only list endpoints (optional composite indexes on `(status, created_at)` for scale). Optional dispatch override requires `AdminAuditLog` target support.
- **Security & Authorization:** `require_admin`; mask sensitive participant contact details where not operationally required; manual dispatch overrides require `FOR UPDATE` locking and mandatory audit reason.
- **Pagination, Filtering & Audit:** `PaginatedResponse` (`limit` 1..100, `offset >= 0`), filters for `status`, `ride_type`, `driver_profile_id`, `passenger_id`, `created_from`, `created_to`, `q`, sorted `created_at DESC`.
- **Tests:** Missing (frontend has UUID lookup tests in `adminOperations.test.tsx`).
- **Dependencies:** Uses M14C enriched `TripRead` / `DispatchRead` projections.

### C. `API-044` / `API-045` — Admin Analytics & General Audit Date Filters
- **Status:** **PARTIALLY IMPLEMENTED**
  - `API-045` (Financial Audit): **IMPLEMENTED** (`GET /api/v1/admin/reconciliation/audit-logs` supports `created_from`/`created_to` and `PaginatedResponse`).
  - `API-045` (General Admin Audit): **INCOMPLETE** (`GET /api/v1/admin/audit-logs` lacks `created_from`/`created_to`, and `AdminAuditTargetType` covers only `driver_profile` and `vehicle`).
  - `API-044` (Platform Analytics): **MISSING** (`GET /api/v1/admin/analytics/summary` does not exist).
- **Frontend State:**
  - `AdminDashboardPage.tsx` shows `"Live Ride, Trip & Passenger Volume Metrics Unavailable"`.
  - `AdminDriversPage.tsx` shows only `Total matching` rather than 4 status KPI cards.
  - `AdminAuditLogsPage.tsx` has date filters on the Financial tab, not the Admin Operations tab.
- **Database / Migrations:** None for `API-044` (SQL `COUNT(*)` / `SUM(...)` aggregations); optional migration for `admin_audit_logs` if extending target columns/constraints for passenger/dispatch actions.
- **Security & Authorization:** `require_admin`; audit logs remain strictly append-only (`GET` only).
- **Tests:** Missing for `API-044` and `GET /admin/audit-logs` date-range filtering.
- **Dependencies:** `API-007` and `API-042` (if auditing passenger/dispatch actions).

### D. `API-010` / `API-014` — Driver KYC & Vehicle Compliance Document Storage
- **Status:** **MISSING**
- **Backend Routes:** None. Missing:
  - Driver KYC: `POST/GET /api/v1/drivers/me/documents`, `GET /api/v1/admin/drivers/{driver_id}/documents`, `POST /api/v1/admin/drivers/{driver_id}/documents/{doc_id}/verify|reject` (plus secure authenticated download/presigned URL).
  - Vehicle Docs: `POST/GET /api/v1/drivers/me/vehicles/{vehicle_id}/documents`, `GET /api/v1/admin/vehicles/{vehicle_id}/documents`, `POST /api/v1/admin/vehicles/{vehicle_id}/documents/{doc_id}/verify|reject`.
- **Frontend State:** `AdminDriverDetailPage.tsx` (`"KYC Document File Previews Unsupported by Backend"`), `AdminVehicleDetailPage.tsx`, `DriverOnboardingPage.tsx`, and `VehicleManagementPage.tsx` operate on text metadata only.
- **Database / Migrations:** **Required** — new `driver_documents` and `vehicle_documents` tables (`storage_key`, `document_type`, `content_type`, `file_size_bytes`, `expiry_date`, `status`, `rejection_reason`, `reviewed_by`, `reviewed_at`).
- **Security & Authorization:** Strict MIME allowlist (`image/jpeg`, `image/png`, `application/pdf`), max size cap (e.g., `<= 5–10 MB`), private non-public storage (never static `/uploads`), ownership checks (`require_driver` own docs only; `require_admin` review), and audit logging.
- **Tests:** Missing completely.
- **Dependencies:** **Unresolved Architecture Decision (`Decision #3`)** — `LocalMediaStorage` (private volume) vs S3-compatible object storage (S3 / R2 / MinIO).

---

## 3. Summary Matrix

| Capability | Status | Backend Routes | DB Migration Needed? | Priority |
|---|---|---|---|---|
| `API-043` Admin Payments & Refunds Lists | **Complete (M14D)** | `GET /admin/payments`, `/refunds` | No | Done |
| `API-042` Admin Payouts & Manual Batch | **Complete (M14D)** | `GET/POST /admin/payouts*` | No | Done |
| `API-045` Financial Audit Date Filters | **Complete (M14D)** | `GET /admin/reconciliation/audit-logs` | No | Done |
| `API-006` / `API-007` Admin Passengers | **Missing** | 0 routes | Optional (`AdminAuditLog` target) | P1 |
| `API-040` / `API-041` (+ `042` Dispatches) | **Missing** | 0 routes | No (optional indexes) | P1 |
| `API-044` Analytics & `045` General Audit | **Partial / Missing** | `GET /admin/audit-logs` (no dates) | Optional (`AdminAuditLog` target) | P2 |
| `API-010` / `API-014` KYC & Vehicle Docs | **Missing** | 0 routes | **Yes** (`driver_documents`, `vehicle_documents`) | P1 (Pre-launch) |
