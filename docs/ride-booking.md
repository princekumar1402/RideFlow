# RideFlow — Ride Booking & Request Management Guide

> **Milestone 6 (Phases 1 & 2)** — PostGIS-backed Passenger Ride Requests, Validation, Lazy Expiration, Cancellation, and Account Deactivation Integration.

---

## Overview

Milestone 6 enables authenticated, active `PASSENGER` users to create, list, inspect, and cancel on-demand ride booking requests (`ride_requests` table) anchored with WGS84 coordinates and PostGIS `GEOGRAPHY(POINT, 4326)` points (`GIST`-indexed on pickup).

- **Phase 1 (Database & Spatial):** Migration `6f3368b976e5` (`create_ride_requests_table`, chaining from `b10a7b9bb65f`) using `GeoAlchemy2`.
- **Phase 2 (APIs & Lifecycle):** `/api/v1/rides` endpoints, PostGIS `ST_Distance` bounds, lazy expiration, `User` row locking, and automatic cancellation on passenger self-deactivation.

---

## Configuration (`app/core/config.py`)

Configurable through environment variables / `.env`:

| Setting | Default | Description |
|:---|:---|:---|
| `RIDE_REQUEST_TTL_MINUTES` | `15` | Validity duration in minutes from `requested_at` to `expires_at` |
| `RIDE_MIN_DISTANCE_METERS` | `25.0` | Minimum pickup-to-drop-off surface separation (PostGIS `ST_Distance`) |
| `RIDE_MAX_DISTANCE_METERS` | `200000.0` (`200 km`) | Maximum supported pickup-to-drop-off ride distance |

---

## Passenger Prerequisites

Before booking (`POST /api/v1/rides`), the passenger must:

1. Hold an active `PASSENGER` account (`require_passenger`).
2. Have an existing `PassengerProfile` (`PUT /api/v1/users/me/passenger-profile`).
3. Have a non-null, valid E.164 `phone_number` on that profile (`409 Conflict` otherwise; OTP verification is not yet implemented).

---

## Ride Categories & Validation Rules

All write schemas enforce `extra="forbid"`:

| Field | Rules |
|:---|:---|
| `pickup_address` / `dropoff_address` | Trimmed non-blank strings (`3–255` characters). |
| `pickup_latitude` / `dropoff_latitude` | Finite numbers (`float`/`int`, non-boolean, no `NaN`/`Infinity`) in `[-90.0, 90.0]`. |
| `pickup_longitude` / `dropoff_longitude` | Finite numbers (`float`/`int`, non-boolean, no `NaN`/`Infinity`) in `[-180.0, 180.0]`. |
| `ride_type` | `standard` (default), `premium`, or `xl`. |
| `passenger_count` | Integer `1–4` for `standard`/`premium`; `1–6` for `xl`. |
| **Distance** | PostGIS spheroidal `ST_Distance >= 25.0 m` and `<= RIDE_MAX_DISTANCE_METERS` (`422` if violated). |

---

## Ride Request Lifecycle, Lazy Expiration & Cancellation

- **States (`RideRequestStatus`):** `requested`, `cancelled`, `expired` (Dispatch `searching`/`accepted` and Trip states belong to future milestones).
- **One Active Ride Limit:** Partial unique index `uq_ride_requests_one_active_per_passenger` (`WHERE status = 'requested'`) guarantees at most one open `requested` ride per passenger (`409 Conflict`).
- **Lazy Expiration Policy:** No background worker runs in Milestone 6. Instead, overdue `requested` rides (`expires_at <= now`) transition cleanly to `status = 'expired'` with `expired_at = now` (recording transition processing time, distinct from the `expires_at` deadline) during:
  - `POST /api/v1/rides` (frees slot before checking active conflict)
  - `GET /api/v1/rides` (prior to counting/filtering/pagination)
  - `GET /api/v1/rides/{ride_id}`
  - `POST /api/v1/rides/{ride_id}/cancel` (persists & **commits** `EXPIRED` state **before** raising `409 Conflict`)
- **Cancellation (`POST /api/v1/rides/{ride_id}/cancel`):** Accepts an empty body, `{}`, or `{"cancellation_reason": "..."}` (`max 255` chars; whitespace normalizes to `null`). Cancelling an already `cancelled` or `expired` ride returns `409 Conflict`.

---

## Transaction, Concurrency & Account Deactivation

- **Canonical Lock Hierarchy (`User` -> `RideRequest`):**
  - Both `RideService.create_ride_request` and `UserService.deactivate_account` acquire `SELECT ... FOR UPDATE` on `users.id` first (`UserRepository.get_by_id_for_update`), preventing races between concurrent booking and account deactivation.
  - `cancel_ride_request` locks the owned `RideRequest` row (`SELECT ... FOR UPDATE`) to serialize concurrent cancellations.
- **Self-Deactivation Integration (`POST /api/v1/users/me/deactivate`):** Atomically sets `users.is_active = False`, revokes all active refresh tokens, forces `DriverProfile` `offline` (for drivers), and cancels any active `requested` ride with `cancellation_reason = "Passenger account deactivated"`.

---

## API Endpoints (`/api/v1/rides`)

| Method & Path | Role | Behavior | Status Codes |
|:---|:---|:---|:---|
| `POST /api/v1/rides` | Passenger | Create ride request (`requested`, 15-min TTL) | `201`, `401`, `403`, `409`, `422` |
| `GET /api/v1/rides` | Passenger | List own rides (`?status=`, `?limit=20`, `?offset=0`, newest first) | `200`, `401`, `403`, `422` |
| `GET /api/v1/rides/{ride_id}` | Passenger | Retrieve own ride (`404` for non-owned IDs) | `200`, `401`, `403`, `404` |
| `POST /api/v1/rides/{ride_id}/cancel` | Passenger | Cancel active `requested` ride | `200`, `401`, `403`, `404`, `409`, `422` |

---

## PowerShell Examples (Local Dev on Port 8001)

```powershell
$headers = @{ Authorization = "Bearer $($tokens.access_token)" }

# 1. Create a ride request
$ride = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/api/v1/rides" `
  -Headers $headers -ContentType "application/json" `
  -Body '{"pickup_address":"123 Market St","pickup_latitude":37.7749,"pickup_longitude":-122.4194,"dropoff_address":"456 Mission St","dropoff_latitude":37.7858,"dropoff_longitude":-122.4089,"ride_type":"standard","passenger_count":2}'

# 2. List own ride requests
Invoke-RestMethod -Method Get -Uri "http://127.0.0.1:8001/api/v1/rides?limit=20&offset=0" -Headers $headers

# 3. Cancel active ride
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8001/api/v1/rides/$($ride.id)/cancel" `
  -Headers $headers -ContentType "application/json" `
  -Body '{"cancellation_reason":"Plans changed"}'
```
