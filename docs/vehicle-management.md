# RideFlow — Vehicle Management Guide

> **Milestone 5, Phase 3** — Driver-Owned Vehicles, Primary Vehicle Selection, Verification Lifecycle, Soft Deactivation, and Real Dispatch Eligibility Integration.

---

## Overview

Phase 3 introduces the `Vehicle` domain entity (`vehicles` table, `N:1` linked to `driver_profiles.id`) and replaces the Phase 2 fail-closed vehicle eligibility stub with real PostgreSQL-backed enforcement via `DatabaseVehicleEligibilityChecker`.

- **`Vehicle`** (`vehicles`): Owned strictly by a single `DriverProfile` (`FK -> driver_profiles.id ON DELETE CASCADE`). Supports multiple vehicles per driver, soft deactivation (`is_active = false`), at most one primary vehicle (`uq_vehicles_one_primary_per_driver`), and server-controlled verification states.
- **Migration Revision:** `9e3b9fb1f0b7` (`create_vehicles_table`, chaining after `195ddefb1988`).

---

## Data Model, Validation & Database Constraints

All write schemas set `extra="forbid"`, rejecting client attempts to assign `id`, `driver_profile_id`, `is_primary`, `is_active`, `verification_status`, or `rejection_reason` (`422 Unprocessable Entity`).

| Field | Rules & Normalization |
|:---|:---|
| `make` | Required on create; trimmed `2–50` chars. `null` rejected on PATCH (`422`). |
| `model` | Required on create; trimmed `2–50` chars. `null` rejected on PATCH (`422`). |
| `year` | Integer `1995` through `current UTC year + 1` (`1995–2100` DB check). Booleans rejected. |
| `color` | Required on create; trimmed `2–30` chars. Changing color triggers re-verification. |
| `vehicle_type` | PG enum `vehicle_type`: `sedan`, `hatchback`, `suv`, `van`. |
| `registration_number` | Normalized uppercase with whitespace collapsed/stripped (`^(?=.*[A-Z0-9])[A-Z0-9-]{3,20}$`). |
| `vin` | Optional (`null` or blank normalizes to `null`). Strict ISO 3779: 17 uppercase alphanumeric characters excluding `I`, `O`, `Q`. |
| `seating_capacity` | Integer `1–8` (`SmallInteger`). Booleans rejected. |

### PostgreSQL Indexes & Constraints

- **`uq_vehicles_one_primary_per_driver`:** Partial unique index `(driver_profile_id) WHERE is_primary = true`.
- **`ck_vehicles_primary_requires_active`:** Check constraint `NOT is_primary OR is_active`.
- **`uq_vehicles_active_registration_number`:** Partial unique index `upper(btrim(registration_number)) WHERE is_active = true`.
- **`uq_vehicles_active_vin`:** Partial unique index `upper(btrim(vin)) WHERE vin IS NOT NULL AND is_active = true`.
- Check constraints for `year_range`, `seating_capacity_range`, minimum text lengths, and ISO 3779 VIN format.

---

## Ownership & Security

- Only authenticated, active `DRIVER` accounts (`require_driver`) with an existing `DriverProfile` can access vehicle endpoints (`401` unauthenticated, `403` wrong role/inactive user, `404` missing `DriverProfile`).
- Every single-vehicle query scopes by **both** `vehicle_id` and `driver_profile_id`. Accessing another driver's vehicle UUID always returns `404 Not Found` to prevent IDOR enumeration.

---

## Primary Vehicle & Concurrency Control

- **First Registered Vehicle:** Automatically promoted (`is_primary = true`) with `is_active = true` and `verification_status = 'pending'`. Even though it is primary, it cannot be used to go `online` until verified.
- **Additional Vehicles:** Default to `is_primary = false`.
- **Canonical Lock Order:** Write mutations (`register_vehicle`, `update_vehicle`, `set_primary_vehicle`, `deactivate_vehicle`) always lock the owning `DriverProfile` row (`SELECT ... FOR UPDATE`) **before** locking any `Vehicle` rows, avoiding deadlocks and serializing concurrent switches with availability transitions.
- **Switching Primary (`PATCH /me/vehicles/{vehicle_id}/primary`):** Demotes and flushes any prior primary (`is_primary = false`) before promoting and flushing the target (`is_primary = true`). Rejects inactive/suspended targets and blocks switches while `on_trip` (`409 Conflict`).
- **Soft Deactivation (`POST /me/vehicles/{vehicle_id}/deactivate`):** Sets `is_active = false` and `is_primary = false` idempotently without auto-promoting another vehicle, preserving historical data and freeing active plate/VIN uniqueness slots.

---

## Verification Lifecycle & Availability Consistency

- **`VehicleVerificationStatus`:** `pending`, `verified`, `rejected`, `suspended`.
- **Compliance Reset:** Modifying any compliance field (`make`, `model`, `year`, `color`, `vehicle_type`, `registration_number`, `vin`, `seating_capacity`) on a `verified` vehicle resets `verification_status = 'pending'`, clears `rejection_reason`, and—if it is the primary vehicle while the driver is `online`—atomically forces `driver_profile.availability_status = 'offline'`.
- **Rejected Correction:** Updating an active `rejected` vehicle clears `rejection_reason` and returns `verification_status` to `'pending'`.
- **Suspended / Inactive Immutability:** Suspended or deactivated vehicles reject edits and primary promotions (`409 Conflict`).
- **Dispatch Eligibility (`DatabaseVehicleEligibilityChecker`):** Replaces `DefaultPhase2VehicleEligibilityChecker` in `drivers/router.py`. Going `online` fails closed (`409 Conflict`) unless the driver is active, approved, onboarding-completed, holds a valid non-expired license, AND owns a vehicle with `is_primary = true`, `is_active = true`, and `verification_status = 'verified'`.

---

## API Endpoints (`/api/v1/drivers`)

| Method & Path | Role | Purpose | Status Codes |
|:---|:---|:---|:---|
| `POST /api/v1/drivers/me/vehicles` | Driver | Register vehicle (first auto-primary) | `201`, `401`, `403`, `404`, `409`, `422` |
| `GET /api/v1/drivers/me/vehicles` | Driver | List vehicles (`?include_inactive=false`) | `200`, `401`, `403`, `404` |
| `GET /api/v1/drivers/me/vehicles/{vehicle_id}` | Driver | Get single owned vehicle | `200`, `401`, `403`, `404` |
| `PATCH /api/v1/drivers/me/vehicles/{vehicle_id}` | Driver | Partial update & compliance resets | `200`, `401`, `403`, `404`, `409`, `422` |
| `PATCH /api/v1/drivers/me/vehicles/{vehicle_id}/primary` | Driver | Atomic primary vehicle switch | `200`, `401`, `403`, `404`, `409` |
| `POST /api/v1/drivers/me/vehicles/{vehicle_id}/deactivate` | Driver | Soft-deactivate vehicle | `200`, `401`, `403`, `404`, `409` |

---

## Account Self-Deactivation Behavior

Calling `POST /api/v1/users/me/deactivate` (`{"confirm": true}`) continues to set `users.is_active = False`, revoke all active refresh tokens, and force `driver_profiles.availability_status = 'offline'`, while preserving registered `vehicles` intact in the database. Inactive drivers are blocked from all vehicle endpoints (`403 Forbidden`).

---

## Local Examples (PowerShell, Port 8001)

```powershell
# Register a primary vehicle for an authenticated driver
$headers = @{ Authorization = "Bearer $($tokens.access_token)" }
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/api/v1/drivers/me/vehicles" `
  -Headers $headers -ContentType "application/json" `
  -Body '{"make":"Toyota","model":"Camry","year":2023,"color":"Silver","vehicle_type":"sedan","registration_number":"CA-9RF123","vin":"1HGCM82633A004352","seating_capacity":4}'

# List active vehicles
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8001/api/v1/drivers/me/vehicles" -Headers $headers
```
