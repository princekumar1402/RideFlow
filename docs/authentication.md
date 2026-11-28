# RideFlow — Authentication & Authorization Guide

> **Milestone 4** — Security Core, User & Token Persistence, Authentication Services, RBAC, and API Endpoints.

---

## Architecture Overview

RideFlow uses a **Stateless Access Token + Stateful Rotating Refresh Token** design:

- **Access Tokens:** Short-lived HS256 JWTs (`sub`, `role`, `type="access"`, `jti`, `iat`, `exp`, `iss="rideflow"`), defaulting to `ACCESS_TOKEN_EXPIRE_MINUTES = 30`.
- **Refresh Tokens:** High-entropy 384-bit opaque tokens (`secrets.token_urlsafe(48)`), defaulting to `REFRESH_TOKEN_EXPIRE_DAYS = 7`. Only the 64-character SHA-256 hex digest is persisted in PostgreSQL (`refresh_tokens`).
- **Password Hashing:** Argon2id (`argon2-cffi`) with `memory_cost=32768` KiB (32 MiB), `time_cost=2`, `parallelism=1`, `salt_len=16`, `hash_len=32`.
- **Production Configuration Guard:** In `production` or `staging`, startup validation rejects known placeholder secrets, `SECRET_KEY` shorter than 32 characters, placeholder DB credentials, and `DEBUG=True` in production.

---

## Password Policy

Enforced consistently in [`app.core.security.validate_password_policy`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/core/security.py), Pydantic schemas (`UserRegisterRequest`, `UserLoginRequest` max length), and the admin bootstrap CLI:

- **Minimum length:** `6` characters
- **Maximum length:** `128` characters
- **Allowed characters:** Full Unicode, spaces, and passphrases
- **No arbitrary composition rules:** No forced uppercase/lowercase/digit/symbol checklists
- **No silent truncation:** Passwords exceeding 128 characters are explicitly rejected

---

## Token Lifecycle & Concurrency Guarantees

Implemented in [`app.modules.auth.service.AuthService`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/modules/auth/service.py):

1. **Registration (`POST /api/v1/auth/register`):**
   - Supports `passenger` and `driver` roles only; public `admin` registration is rejected (`422` at schema validation, `403` defense-in-depth in service).
   - Emails are normalized (`strip().lower()`) and protected by PostgreSQL unique index `uq_users_email_lower`.
   - Concurrent duplicate registrations are safely caught via database `IntegrityError` handling (`409 Conflict`).
2. **Login (`POST /api/v1/auth/login`):**
   - Uses uniform generic errors (`401` `"Invalid email or password."`) and constant-time dummy hash verification on unknown emails to prevent account enumeration.
   - Inactive accounts (`is_active=False`) are rejected with `403 Forbidden` only after valid password verification.
   - Creates a new session `family_id` and persists only the SHA-256 hash of the refresh token.
3. **Atomic Refresh-Token Rotation (`POST /api/v1/auth/refresh`):**
   - Runs inside a PostgreSQL transaction using `SELECT ... FOR UPDATE` row-level locking on `refresh_tokens`.
   - Concurrent refresh requests using the same token serialize on the lock; only the first succeeds and links `replaced_by_id` to the new token.
   - Replaying any already-revoked token triggers **reuse detection**, atomically revoking the entire `family_id` (`revoked_at = now`) and committing the revocation before returning `401 Unauthorized`.
4. **Logout (`POST /api/v1/auth/logout`):**
   - Revokes the token family associated with the supplied refresh token (`revoked_at = now`).
   - Does not require a valid access token and is strictly idempotent (`200 OK`).

---

## Role-Based Access Control (RBAC)

Implemented in [`app.modules.auth.dependencies`](file:///c:/Users/hp/Desktop/RideFlow/backend/app/modules/auth/dependencies.py):

- `get_current_user`: Extracts the `Authorization: Bearer <token>` header, verifies JWT signature, expiration, issuer (`rideflow`), and `type == "access"`, then loads the `User` row from PostgreSQL. Missing/invalid/expired tokens return `401 Unauthorized`; inactive accounts return `403 Forbidden`.
- **Database Authoritative Role:** Authorization decisions always inspect the database-loaded `current_user.role`, never trusting stale or spoofed JWT `role` claims. Role updates and account deactivations take effect immediately on the next request.
- **Reusable Dependencies:** `require_role(*roles)`, `require_passenger`, `require_driver`, and `require_admin` return `403 Forbidden` when the user's database role is insufficient. FastAPI caches `get_current_user` per request, avoiding duplicate DB lookups.

---

## API Endpoints & Examples

| Method | Path | Auth | Purpose |
|:---|:---|:---|:---|
| `POST` | `/api/v1/auth/register` | Public | Register Passenger or Driver (`201`) |
| `POST` | `/api/v1/auth/login` | Public | Issue JWT access + refresh token pair (`200`) |
| `POST` | `/api/v1/auth/refresh` | Public (Refresh token) | Atomically rotate refresh token (`200`) |
| `POST` | `/api/v1/auth/logout` | Public (Refresh token) | Idempotently revoke token family (`200`) |
| `GET` | `/api/v1/users/me` | Bearer JWT | Return current user's safe profile (`200`) |
| `GET` | `/api/v1/drivers/access` | Driver Bearer JWT | Minimal Driver-only RBAC verification (`200`) |
| `GET` | `/api/v1/admin/status` | Admin Bearer JWT | Minimal Admin-only RBAC verification (`200`) |

### Example PowerShell Requests (Local Dev on Port 8001)

```powershell
# Register a Passenger
Invoke-RestMethod -Method Post -Uri "http://localhost:8001/api/v1/auth/register" `
  -ContentType "application/json" `
  -Body '{"email":"rider@rideflow.example.com","password":"ride flow secret","role":"passenger"}'

# Login
$tokens = Invoke-RestMethod -Method Post -Uri "http://localhost:8001/api/v1/auth/login" `
  -ContentType "application/json" `
  -Body '{"email":"rider@rideflow.example.com","password":"ride flow secret"}'

# Access protected profile
Invoke-RestMethod -Method Get -Uri "http://localhost:8001/api/v1/users/me" `
  -Headers @{ Authorization = "Bearer $($tokens.access_token)" }

# Refresh token pair
$rotated = Invoke-RestMethod -Method Post -Uri "http://localhost:8001/api/v1/auth/refresh" `
  -ContentType "application/json" `
  -Body (@{ refresh_token = $tokens.refresh_token } | ConvertTo-Json)

# Logout (revokes session family)
Invoke-RestMethod -Method Post -Uri "http://localhost:8001/api/v1/auth/logout" `
  -ContentType "application/json" `
  -Body (@{ refresh_token = $rotated.refresh_token } | ConvertTo-Json)
```

---

## Creating the Initial Admin Account (Bootstrap)

Public signup never permits creating `admin` accounts. To create the initial Admin user safely, use [`backend/scripts/create_admin.py`](file:///c:/Users/hp/Desktop/RideFlow/backend/scripts/create_admin.py).

### Interactive Mode (Recommended for Local Development)

From `RideFlow/backend`:

```powershell
.\.venv\Scripts\python.exe -m scripts.create_admin
```

You will be prompted for the admin email and securely prompted (hidden input via `getpass`) for the password.

### Non-Interactive Mode (Environment Variables)

```powershell
$env:RIDEFLOW_ADMIN_EMAIL = "admin@rideflow.example.com"
$env:RIDEFLOW_ADMIN_PASSWORD = "your-secure-passphrase"
.\.venv\Scripts\python.exe -m scripts.create_admin
Remove-Item Env:RIDEFLOW_ADMIN_EMAIL, Env:RIDEFLOW_ADMIN_PASSWORD
```

### Existing-Account Safeguards

- If the email already belongs to an `admin` user, no changes are made.
- If the email belongs to an existing `passenger` or `driver` user, **silent promotion is refused**. You must pass `--promote-existing` (or confirm interactively in a TTY) to deliberately promote an existing account.

---

## Running Authentication & Security Tests (PowerShell)

From `RideFlow/backend`:

```powershell
$env:ANYIO_BACKEND = "asyncio"

# Run all Milestone 4 auth & security tests
.\.venv\Scripts\python.exe -m pytest tests/test_security.py tests/test_auth_models.py tests/test_auth_service.py tests/test_auth_api.py tests/test_auth_e2e.py -v -p no:anyio

# Run the complete backend test suite
.\.venv\Scripts\python.exe -m pytest tests/ -v -p no:anyio
```
