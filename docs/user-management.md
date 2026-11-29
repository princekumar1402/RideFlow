# RideFlow — User & Passenger Management Guide

> **Milestone 5, Phase 1** — Passenger Profiles and Account Self-Deactivation.

---

## Overview

Phase 1 separates user **authentication identity** (`users` table) from **passenger profile data** (`passenger_profiles` table, 1:1 with `users.id`).

- **`User`** (`users`): Stores `id`, normalized `email`, Argon2id `hashed_password`, authoritative `role`, `is_active`, and timestamps.
- **`PassengerProfile`** (`passenger_profiles`): Stores `id`, `user_id` (`UNIQUE`, `FK -> users.id ON DELETE CASCADE`), `full_name`, `phone_number` (nullable unique), `emergency_contact_name`, `emergency_contact_phone`, `default_pickup_notes`, and timestamps.

---

## Validation Rules

All write schemas enforce `extra="forbid"`, rejecting unexpected fields (`id`, `user_id`, `email`, `role`, `is_active`, `hashed_password`, `created_at`, `updated_at`) with `422 Unprocessable Entity`:

| Field | Rules |
|:---|:---|
| `full_name` | Required on `PUT`. Trimmed length `2–100` chars. On `PATCH`, omitting preserves current value; `null` or blank is rejected (`422`). |
| `phone_number` | Optional. Must match E.164 format (`^\+[1-9]\d{6,14}$`, e.g. `+14155552671`). Unique across passenger profiles (`409 Conflict` on duplicates). |
| `emergency_contact_name` | Optional. If provided, trimmed length `2–100` chars. |
| `emergency_contact_phone` | Optional. If provided, must match E.164 format. |
| `default_pickup_notes` | Optional. Up to `255` chars; whitespace-only values normalize to `null`. |

---

## API Endpoints (`/api/v1/users`)

| Method & Path | Authorization | Behavior |
|:---|:---|:---|
| `GET /api/v1/users/me` | Any active user (`get_current_user`) | Returns safe user identity (`UserRead`). Preserved from Milestone 4. |
| `GET /api/v1/users/me/passenger-profile` | `PASSENGER` only (`require_passenger`) | Returns the passenger's profile (`200`), or `404` if not yet created. |
| `PUT /api/v1/users/me/passenger-profile` | `PASSENGER` only (`require_passenger`) | **Upsert / full replace:** creates profile (`201`) if missing, or replaces all fields (`200`, resetting omitted optional fields to `null`). |
| `PATCH /api/v1/users/me/passenger-profile` | `PASSENGER` only (`require_passenger`) | **Partial update:** updates only provided fields (`200`). Never silently creates a missing profile (`404` if missing). |
| `POST /api/v1/users/me/deactivate` | Any active user (`get_current_user`) | Requires `{"confirm": true}`. Atomically sets `is_active = False` and revokes all active refresh tokens for the user. |

### PUT vs. PATCH Semantics

- **`PUT`** is idempotent full replacement: `full_name` is required, and any omitted optional fields (`phone_number`, `emergency_contact_*`, `default_pickup_notes`) are set to `null`.
- **`PATCH`** applies partial updates using `exclude_unset=True`: omitted fields remain unchanged, `null` clears optional fields, and `full_name: null` is rejected (`422`).

---

## Self-Deactivation & Refresh-Token Revocation

Calling `POST /api/v1/users/me/deactivate` with `{"confirm": true}` runs inside a single database transaction:

1. Sets `users.is_active = False` for `current_user.id`.
2. Calls `RefreshTokenRepository.revoke_all_for_user(user_id, revoked_at=now)`, revoking every active refresh token owned by that user without affecting other users.
3. Subsequent requests using existing access tokens immediately receive `403 Forbidden`, login attempts receive `403 Forbidden`, and refresh attempts fail with `401 Unauthorized`.
4. When the account belongs to a `DRIVER` with an existing `DriverProfile`, `driver_profiles.availability_status` is atomically set to `offline` within the same transaction (while registered `vehicles` remain preserved).

---

## PowerShell Examples (Local Dev on Port 8001)

```powershell
# Create or replace Passenger Profile (PUT)
Invoke-RestMethod -Method Put -Uri "http://localhost:8001/api/v1/users/me/passenger-profile" `
  -Headers @{ Authorization = "Bearer $accessToken" } `
  -ContentType "application/json" `
  -Body '{"full_name":"Alice Rider","phone_number":"+14155552671","default_pickup_notes":"Gate B"}'

# Partially update Passenger Profile (PATCH)
Invoke-RestMethod -Method Patch -Uri "http://localhost:8001/api/v1/users/me/passenger-profile" `
  -Headers @{ Authorization = "Bearer $accessToken" } `
  -ContentType "application/json" `
  -Body '{"default_pickup_notes":"Main entrance"}'

# Self-deactivate account
Invoke-RestMethod -Method Post -Uri "http://localhost:8001/api/v1/users/me/deactivate" `
  -Headers @{ Authorization = "Bearer $accessToken" } `
  -ContentType "application/json" `
  -Body '{"confirm":true}'
```

### Error Responses

- `401 Unauthorized`: Missing, malformed, or expired Bearer token.
- `403 Forbidden`: Non-passenger role accessing `/me/passenger-profile`, or inactive account.
- `404 Not Found`: Passenger profile has not been created yet (`GET` or `PATCH`).
- `409 Conflict`: `phone_number` already belongs to another passenger profile.
- `422 Unprocessable Entity`: Invalid field values, invalid E.164 phone, unexpected extra fields, or missing/false deactivation confirmation.

---

## Running Phase 1 Tests (PowerShell)

From `RideFlow/backend`:

```powershell
$env:ANYIO_BACKEND = "asyncio"
.\.venv\Scripts\python.exe -m pytest tests/test_users_profile.py -v -p no:anyio
```
