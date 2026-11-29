# RideFlow — Admin Management & Integration Guide

> **Milestone 5, Phase 4** — Administrative Review Queues, Driver Approval/Suspension/Reinstatement, Vehicle Verification Lifecycle, and Append-Only Audit Logging.

---

## Overview

Phase 4 completes Milestone 5 by connecting the driver onboarding and vehicle registration workflows to Admin review and enforcement APIs under `/api/v1/admin`:

- **`AdminAuditLog`** (`admin_audit_logs`): Append-only PostgreSQL audit trail recording every successful Admin decision atomically alongside target status transitions.
- **Review Metadata on Entities:** Added nullable `reviewed_at`, `reviewed_by_admin_id`, and `suspension_reason` columns to both `driver_profiles` and `vehicles`.
- **Migration Revision:** `b10a7b9bb65f` (`add_admin_audit_logs_and_review_metadata`, chaining after `9e3b9fb1f0b7`).

---

## Admin Authorization & Security

- All routes under `/api/v1/admin` require the `require_admin` dependency (`UserRole.ADMIN` + `is_active = True` verified directly from PostgreSQL on every request).
- Deactivating or demoting an Admin user in PostgreSQL takes effect immediately on the next request (`403 Forbidden`), even before the JWT expires.
- **Self-Review Defense-in-Depth:** `AdminService` explicitly forbids an Admin (`admin_user.id == target_user_id`) from approving, rejecting, suspending, verifying, or reinstating their own driver or vehicle record (`403 Forbidden`).

---

## Driver Review Lifecycle

- **Approve (`POST /drivers/{driver_id}/approve`):** Requires `onboarding_status == 'submitted'` and `approval_status == 'pending'`, all mandatory fields present, and non-expired future `license_expiry_date` (`422` if incomplete/expired). Transitions to `onboarding_status = 'completed'`, `approval_status = 'approved'`, clears reasons, leaves driver `offline`.
- **Reject (`POST /drivers/{driver_id}/reject`):** Requires mandatory `reason` (`5–500` chars). Valid on `submitted` + `pending`. Sets `approval_status = 'rejected'`, stores `rejection_reason`, enforces `offline`. Drivers may resubmit via `POST /api/v1/drivers/me/submit`, while `admin_audit_logs` permanently preserves prior rejection history.
- **Suspend (`POST /drivers/{driver_id}/suspend`):** Requires mandatory `reason` (`5–500` chars). Rejects suspension while `availability_status == 'on_trip'` (`409 Conflict`). Forces `ONLINE` drivers `OFFLINE`, sets `approval_status = 'suspended'`, and stores `suspension_reason` while preserving `users.is_active`.
- **Reinstate (`POST /drivers/{driver_id}/reinstate`):** Requires mandatory `reason` (`5–500` chars) and `approval_status == 'suspended'`. Blocks reinstatement with `422 Unprocessable Entity` if the driver's license is missing or expired. Reinstates eligible drivers to `approved` (`completed`) while keeping `availability_status = 'offline'`.

---

## Vehicle Review Lifecycle

- **Verify (`POST /vehicles/{vehicle_id}/verify`):** Permitted independently of driver approval when the vehicle is `active` and `pending` and the owning driver is not `suspended`. Dispatch eligibility (`DatabaseVehicleEligibilityChecker`) still enforces both approved driver profile and verified primary active vehicle.
- **Reject (`POST /vehicles/{vehicle_id}/reject`):** Requires mandatory `reason` (`5–500` chars) on an active `pending` vehicle; forces `ONLINE` driver `OFFLINE` if primary.
- **Suspend (`POST /vehicles/{vehicle_id}/suspend`):** Requires mandatory `reason` (`5–500` chars). Rejects suspending a primary vehicle while driver is `on_trip` (`409`). Forces `ONLINE` driver `OFFLINE` if primary; non-primary suspension does not disturb an `ONLINE` driver.
- **Reinstate (`POST /vehicles/{vehicle_id}/reinstate`):** Requires mandatory `reason` (`5–500` chars). Strictly returns suspended active vehicles to **`pending`**, requiring explicit re-verification before they can regain dispatch eligibility.

---

## Canonical Concurrency Locking & Availability Invariants

Every mutating workflow across `drivers`, `vehicles`, and `admin` follows a canonical lock hierarchy to prevent deadlocks:

1. Lock owning **`DriverProfile`** (`SELECT ... FOR UPDATE`) first.
2. Lock **`Vehicle`** (`SELECT ... FOR UPDATE`) second (for vehicle actions).
3. Validate preconditions, update entity status, and enforce `OFFLINE` transitions when needed.
4. Flush entity changes, insert `AdminAuditLog`, and commit atomically.

No Admin approval, verification, or reinstatement ever transitions a driver to `ONLINE`; drivers must explicitly switch online via `PATCH /api/v1/drivers/me/availability`.

---

## Append-Only Audit Logging (`admin_audit_logs`)

Every successful Admin mutation writes a row in `admin_audit_logs` containing `id`, `admin_user_id`, `target_type` (`driver_profile` | `vehicle`), `target_user_id`, `target_driver_profile_id`, `target_vehicle_id`, `action`, `previous_status`, `new_status`, `reason`, `audit_metadata` (JSONB), and immutable `created_at`. Failed transitions roll back cleanly and emit zero audit records.

---

## API Endpoints (`/api/v1/admin`)

| Method & Path | Purpose | Status Codes |
|:---|:---|:---|
| `GET /api/v1/admin/status` | Admin RBAC check (Milestone 4) | `200`, `401`, `403` |
| `GET /api/v1/admin/drivers` | Paginated driver review queue (filters + search) | `200`, `401`, `403` |
| `GET /api/v1/admin/drivers/{driver_id}` | Driver detail view + vehicles | `200`, `401`, `403`, `404` |
| `POST /api/v1/admin/drivers/{driver_id}/approve` | Approve submitted driver | `200`, `401`, `403`, `404`, `409`, `422` |
| `POST /api/v1/admin/drivers/{driver_id}/reject` | Reject submitted driver | `200`, `401`, `403`, `404`, `409`, `422` |
| `POST /api/v1/admin/drivers/{driver_id}/suspend` | Suspend driver profile | `200`, `401`, `403`, `404`, `409`, `422` |
| `POST /api/v1/admin/drivers/{driver_id}/reinstate` | Reinstate suspended driver | `200`, `401`, `403`, `404`, `409`, `422` |
| `GET /api/v1/admin/vehicles` | Paginated vehicle review queue | `200`, `401`, `403` |
| `GET /api/v1/admin/vehicles/{vehicle_id}` | Vehicle detail + driver summary | `200`, `401`, `403`, `404` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/verify` | Verify pending active vehicle | `200`, `401`, `403`, `404`, `409`, `422` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/reject` | Reject pending active vehicle | `200`, `401`, `403`, `404`, `409`, `422` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/suspend` | Suspend active vehicle | `200`, `401`, `403`, `404`, `409`, `422` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/reinstate` | Reinstate suspended vehicle -> `pending` | `200`, `401`, `403`, `404`, `409`, `422` |
| `GET /api/v1/admin/audit-logs` | Query append-only audit log entries | `200`, `401`, `403` |
