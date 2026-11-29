# RideFlow — Driver Profiles, Onboarding & Availability Guide

> **Milestone 5, Phase 2** — Driver Profile Lifecycle, Onboarding Submission, Compliance Resets, and Fail-Closed Operational Availability.

---

## Overview

Phase 2 models a driver's business profile (`driver_profiles` table, 1:1 with `users.id`) independently from authentication identity (`users`). Only authenticated, active users with `UserRole.DRIVER` (`require_driver`) can access driver profile, onboarding, and availability endpoints.

- **`DriverProfile`** (`driver_profiles`): Stores `id`, `user_id` (`UNIQUE`, `FK -> users.id ON DELETE CASCADE`), personal/license application details, three independent server-controlled lifecycle enums (`onboarding_status`, `approval_status`, `availability_status`), `submitted_at`, `rejection_reason`, `suspension_reason`, `reviewed_at`, `reviewed_by_admin_id` (populated during Phase 4 Admin review; see [admin-management.md](./admin-management.md)), and timestamps.
- **Migration Revision:** `195ddefb1988` (`create_driver_profiles_table`, revising `f1062b6247f3`; extended in Phase 4 by `b10a7b9bb65f`).

---

## Data Model & Field Rules

All write schemas enforce `extra="forbid"`, rejecting client attempts to supply `id`, `user_id`, `onboarding_status`, `approval_status`, `availability_status`, `submitted_at`, `rejection_reason`, `suspension_reason`, `reviewed_at`, or `reviewed_by_admin_id` (`422 Unprocessable Entity`).

| Field | Create (`POST /me/profile`) | Update (`PATCH /me/profile`) | Rules & Normalization |
|:---|:---|:---|:---|
| `full_name` | Optional (nullable draft) | Mandatory once set (`null` rejected `422`) | Trimmed length `2–100` chars. |
| `phone_number` | Optional (nullable draft) | Mandatory once set (`null` rejected `422`) | E.164 format (`^\+[1-9]\d{6,14}$`). Partial unique index when non-null (`409` on duplicate). |
| `license_number` | Optional (nullable draft) | Mandatory once set (`null` rejected `422`) | Uppercase + trimmed, `4–50` `[A-Z0-9-]`. |
| `license_state` | Optional | Optional (`null` or blank clears to `null`) | Uppercase + trimmed, `2–64` chars when non-empty. |
| `license_country` | Optional (nullable draft) | Mandatory once set (`null` rejected `422`) | Uppercase 2-letter ISO 3166-1 alpha-2 (`^[A-Z]{2}$`). |
| `license_expiry_date` | Optional (nullable draft) | Mandatory once set (`null` rejected `422`) | Strict future date (`> today` UTC). |
| `city` | Optional (nullable draft) | Mandatory once set (`null` rejected `422`) | Trimmed length `2–80` chars. |
| `service_area` | Optional | Optional (`null` or blank clears to `null`) | Trimmed, max `100` chars. |

### Uniqueness Indexes

- `uq_driver_profiles_user_id`: 1:1 ownership per `users.id`.
- `uq_driver_profiles_phone_number`: Partial unique index `WHERE phone_number IS NOT NULL`.
- `uq_driver_profiles_license_identity`: Partial unique functional index on `(upper(btrim(license_country)), COALESCE(upper(btrim(license_state)), ''), upper(btrim(license_number))) WHERE license_country IS NOT NULL AND license_number IS NOT NULL`.

---

## Three-Axis Lifecycle Model

Phase 2 separates onboarding progress, compliance approval, and dispatch availability into three PostgreSQL native enum columns:

1. **`onboarding_status`** (`driver_onboarding_status`):
   - `incomplete` (default on creation)
   - `submitted` (set by `POST /me/submit`)
   - `completed` (set when Admin completes approval in Phase 4)
2. **`approval_status`** (`driver_approval_status`):
   - `pending` (default on creation & submission)
   - `approved` (Admin-only in Phase 4)
   - `rejected` (Admin-only in Phase 4; may resubmit via `POST /me/submit`)
   - `suspended` (Admin-only in Phase 4; cannot submit or go online)
3. **`availability_status`** (`driver_availability_status`):
   - `offline` (default)
   - `online` (driver-togglable only when all eligibility checks pass)
   - `on_trip` (system-managed during active rides; drivers cannot set or override it directly)

Database check constraint `ck_driver_profiles_online_requires_approved_and_completed` enforces at the PostgreSQL layer that `availability_status = 'online'` is impossible unless `approval_status = 'approved'` and `onboarding_status = 'completed'`.

---

## API Endpoints (`/api/v1/drivers`)

| Method & Path | Authorization | Behavior |
|:---|:---|:---|
| `GET /api/v1/drivers/access` | `DRIVER` only (`require_driver`) | Milestone 4 role verification endpoint (preserved). |
| `POST /api/v1/drivers/me/profile` | `DRIVER` only (`require_driver`) | Create an initial `INCOMPLETE` / `PENDING` / `OFFLINE` draft (`201`). Returns `409` if profile, phone, or license already exists. |
| `GET /api/v1/drivers/me/profile` | `DRIVER` only (`require_driver`) | Return the authenticated driver's own profile (`200`), or `404` if not created. |
| `PATCH /api/v1/drivers/me/profile` | `DRIVER` only (`require_driver`) | Partially update profile (`200`). Uses `SELECT ... FOR UPDATE` and triggers license compliance reset if needed. |
| `POST /api/v1/drivers/me/submit` | `DRIVER` only (`require_driver`) | Validate all 6 mandatory fields + non-expired license (`422` if incomplete/expired) and submit or resubmit (`200`). |
| `GET /api/v1/drivers/me/availability` | `DRIVER` only (`require_driver`) | Return current `availability_status`, lifecycle states, `can_go_online`, and list of server-computed `blockers` (`200`). |
| `PATCH /api/v1/drivers/me/availability` | `DRIVER` only (`require_driver`) | Atomically transition availability between `offline` and `online` using `SELECT ... FOR UPDATE` (`200`), or `409` if blockers exist / `on_trip`. |

---

## Submission, Resubmission & License Compliance Resets

### Application Submission (`POST /api/v1/drivers/me/submit`)

- Requires `full_name`, `phone_number`, `license_number`, `license_country`, `license_expiry_date`, and `city` to all be present (`422` otherwise).
- Verifies `license_expiry_date > today (UTC)` (`422` if expired).
- Rejects duplicate submissions while `submitted` + `pending`, or when `approved` / `completed` / `suspended` (`409 Conflict`).
- Allows resubmission when `approval_status == 'rejected'`: resets `approval_status = 'pending'`, `onboarding_status = 'submitted'`, `availability_status = 'offline'`, clears `rejection_reason = None`, and stamps fresh UTC `submitted_at`.

### License Compliance Reset (`PATCH /api/v1/drivers/me/profile`)

When a driver modifies any compliance-sensitive license field (`license_number`, `license_state`, `license_country`, `license_expiry_date`) to a different value:

- If currently `approval_status == 'approved'`, the server automatically resets `approval_status = 'pending'`, `onboarding_status = 'submitted'`, forces `availability_status = 'offline'`, and refreshes `submitted_at`.
- If currently `onboarding_status == 'submitted'`, `submitted_at` is refreshed.
- Non-license updates (`full_name`, `phone_number`, `city`, `service_area`) preserve existing approval and online status.

---

## Fail-Closed Availability Gate & Vehicle Eligibility

Going `online` requires ALL of the following server-verified conditions:

1. `users.is_active == True`
2. `profile.approval_status == 'approved'`
3. `profile.onboarding_status == 'completed'`
4. `profile.license_expiry_date > today (UTC)`
5. `await VehicleEligibilityChecker.has_eligible_vehicle(profile.id) == True`
6. Driver is not currently `on_trip`

### Vehicle Eligibility Integration (`DatabaseVehicleEligibilityChecker`)

In Phase 2, `get_vehicle_eligibility_checker()` returned the fail-closed `DefaultPhase2VehicleEligibilityChecker` stub. As of **Milestone 5, Phase 3**, it returns `DatabaseVehicleEligibilityChecker`, which verifies in PostgreSQL that the driver owns an active, primary, `verified` vehicle (still failing closed with `409 Conflict` when none exists). See [vehicle-management.md](./vehicle-management.md) for full vehicle eligibility details.

### Self-Deactivation Integration

Calling `POST /api/v1/users/me/deactivate` (`{"confirm": true}`) now executes atomically in one transaction:

1. Sets `users.is_active = False`.
2. Calls `RefreshTokenRepository.revoke_all_for_user(user.id, revoked_at=now)`.
3. If the user owns a `DriverProfile`, sets `driver_profiles.availability_status = 'offline'`.

---

## Local Verification Examples (PowerShell, Port 8001)

```powershell
# 1. Login as a registered driver user
$tokens = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/api/v1/auth/login" `
  -ContentType "application/json" `
  -Body '{"email":"driver@example.com","password":"secret123"}'
$headers = @{ Authorization = "Bearer $($tokens.access_token)" }

# 2. Create an initial profile draft
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/api/v1/drivers/me/profile" `
  -Headers $headers -ContentType "application/json" -Body '{}'

# 3. Complete profile fields and submit application
Invoke-RestMethod -Method Patch -Uri "http://127.0.0.1:8001/api/v1/drivers/me/profile" `
  -Headers $headers -ContentType "application/json" `
  -Body '{"full_name":"Alex Driver","phone_number":"+14155550199","license_number":"CA-998877","license_state":"CA","license_country":"US","license_expiry_date":"2029-12-31","city":"San Francisco"}'
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/api/v1/drivers/me/submit" -Headers $headers

# 4. Inspect availability blockers (requires approved driver + verified primary vehicle)
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8001/api/v1/drivers/me/availability" -Headers $headers
```
