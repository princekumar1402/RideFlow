# RideFlow M14.1 — Backend API Gap Master Tracker

**Branch:** `main`  
**Latest Verified Commit:** `dbdc33d` (`Merge pull request #4 from princekumar1402/feat/m13-admin-frontend`)  
**Audit Scope:** Complete read-only audit of all 12 backend modules (`backend/app/`), external provider integrations, frontend API consumers (`frontend/src/`), M13 reports (`docs/m13/`), and all 41 Google Stitch design screens (`docs/stitch/`).

---

## 1. Executive Summary

RideFlow's FastAPI modular monolith (`backend/app/main.py`, `backend/app/api/v1/router.py`) currently implements **69 REST endpoints** (plus `/` and 3 WebSocket endpoints) across 11 active domain routers (`health`, `auth`, `users`, `drivers`, `vehicles`, `admin`, `rides`, `dispatch`, `trips`, `tracking`, `fares`, `payments`, `notifications`), backed by **325 passing pytest tests** and Alembic head `90ed1dd9a922`.

However, cross-referencing the backend against the Passenger (M12.3), Driver (M12.4), Admin (M13) React apps and the 41 Stitch screens exposes **54 actionable gaps (`API-001` through `API-054`)**:

- **Production Blockers / Critical (P0):**
  1. **Live Payout Execution Stubbed (`API-031`):** `PAYOUT_PROVIDER="bank_transfer"` raises `NotImplementedError` and prod/staging default `"disabled"` raises `RuntimeError`, blocking `POST /api/v1/admin/payouts/{payout_id}/approve` outside test/fake mode.
  2. **Email Real Sending M14-Gated (`API-036` / `API-051`):** `NOTIFICATION_EMAIL_DELIVERY_ENABLED=False` and `NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=False`; `HttpEmailProvider` targets a generic JSON HTTP relay rather than a concrete SMTP/SES/Resend/SendGrid provider, and outbox/email/retention workers are CLI-only.
  3. **No API Rate Limiting / Brute-Force Protection (`API-047`):** `/auth/login`, `/auth/register`, `/auth/refresh`, `/ws/tickets`, and `/webhooks/razorpay` have zero throttling or lockout.
  4. **Razorpay Live Verification & Worker Automation (`API-052` / `API-035`):** `RazorpayGatewayAdapter` has only been tested against mocks/FakeGateway; webhook recovery and financial reconciliation run only via manual CLI scripts.

- **High-Impact UX & Operational Gaps (P1):**
  - Missing participant/list read APIs forcing frontend workarounds or capability notices:
    - Active trip discovery (`GET /api/v1/trips/active`, `GET /api/v1/drivers/me/active-trip`) — disables `Active Trip` nav links (`API-020`, `API-021`).
    - Driver incoming offers list & server-side reject (`GET /api/v1/drivers/me/dispatches`, `POST /api/v1/dispatch/{dispatch_id}/decline`) (`API-016`, `API-017`).
    - Trip history lists (`GET /api/v1/trips`, `GET /api/v1/drivers/me/trips`, `GET /api/v1/admin/trips`) (`API-022`, `API-023`, `API-041`).
    - Global Admin operational & financial lists (`GET /admin/passengers`, `GET /admin/dispatches`, `GET /admin/rides`, `GET /admin/payments`, `GET /admin/refunds`, `GET /admin/payouts`) (`API-040`..`API-043`, `API-032`).
    - `TripRead` / `DispatchRead` missing addresses, coordinates, participant names, estimated fare, and expiry (`API-018`, `API-024`).
  - Missing auth lifecycle (`forgot-password` / `reset-password` / `change-password`, email verification, `PATCH /users/me`) (`API-001`..`API-004`).
  - Missing pagination envelopes (`{ items, total, limit, offset }`) on 7 flat-array endpoints (`API-034`, `API-046`).
  - Missing KYC document storage/review for drivers & vehicles (`API-010`, `API-014`).
  - Missing maps/geocoding/routing integration (`API-054`; `app/modules/locations` and `app/modules/pricing` are empty 2-line placeholders).

---

## 2. Existing Backend API Inventory

### 2.1 Root, Health & Mounted Routers
- **Root (`app/main.py`):** `GET /` (Public)
- **Health (`app/api/v1/endpoints/health.py`, `/api/v1/health`):** `GET /api/v1/health` (Public; DB `SELECT 1` probe)
- **Unmounted Placeholders (`app/modules/locations/`, `app/modules/pricing/`):** 2-line `"placeholder"` files; **not mounted** in `api/v1/router.py`.

### 2.2 `auth` (`/api/v1/auth`)
| Method | Path | Auth / RBAC | Response / Notes |
|---|---|---|---|
| `POST` | `/api/v1/auth/register` | Public | `UserRegisterRequest` (forbids `admin`) → `UserRead` (`201`) |
| `POST` | `/api/v1/auth/login` | Public | `UserLoginRequest` → `TokenPairResponse` (`200`) |
| `POST` | `/api/v1/auth/refresh` | Public (refresh token body) | `RefreshTokenRequest` → rotated `TokenPairResponse` (`200`) |
| `POST` | `/api/v1/auth/logout` | Public (refresh token body) | `LogoutRequest` → `LogoutResponse` (`200`, idempotent) |

### 2.3 `users` (`/api/v1/users`)
| Method | Path | Auth / RBAC | Response / Notes |
|---|---|---|---|
| `GET` | `/api/v1/users/me` | `get_current_user` | `UserRead` |
| `GET` | `/api/v1/users/me/passenger-profile` | `require_passenger` | `PassengerProfileRead` (`404` if missing) |
| `PUT` | `/api/v1/users/me/passenger-profile` | `require_passenger` | `PassengerProfileUpsert` (`201` create / `200` replace) |
| `PATCH` | `/api/v1/users/me/passenger-profile` | `require_passenger` | `PassengerProfileUpdate` |
| `POST` | `/api/v1/users/me/deactivate` | `get_current_user` | `AccountDeactivateRequest` (`confirm: true`), revokes refresh tokens |

### 2.4 `drivers` & `vehicles` (`/api/v1/drivers`)
| Method | Path | Auth / RBAC | Response / Notes |
|---|---|---|---|
| `GET` | `/api/v1/drivers/access` | `require_driver` | `DriverAccessResponse` |
| `POST` | `/api/v1/drivers/me/profile` | `require_driver` | `DriverProfileCreate` → `DriverProfileRead` (`201`) |
| `GET` | `/api/v1/drivers/me/profile` | `require_driver` | `DriverProfileRead` |
| `PATCH` | `/api/v1/drivers/me/profile` | `require_driver` | `DriverProfileUpdate` (license edit resets approval) |
| `POST` | `/api/v1/drivers/me/submit` | `require_driver` | Submits onboarding → `DriverProfileRead` |
| `GET` | `/api/v1/drivers/me/availability` | `require_driver` | `DriverAvailabilityRead` (`can_go_online`, `blockers`) |
| `PATCH` | `/api/v1/drivers/me/availability` | `require_driver` | `DriverAvailabilityUpdate` (`online` \| `offline`) |
| `GET` | `/api/v1/drivers/me/location` | `require_driver` | `DriverLocationRead` |
| `PUT` | `/api/v1/drivers/me/location` | `require_driver` | `DriverLocationUpdate` |
| `POST` | `/api/v1/drivers/me/vehicles` | `require_driver` | `VehicleCreate` → `VehicleRead` (`201`) |
| `GET` | `/api/v1/drivers/me/vehicles` | `require_driver` | `VehicleListResponse { items, total, primary_vehicle_id }` (no `limit`/`offset`) |
| `GET` | `/api/v1/drivers/me/vehicles/{vehicle_id}` | `require_driver` | `VehicleRead` |
| `PATCH` | `/api/v1/drivers/me/vehicles/{vehicle_id}` | `require_driver` | `VehicleUpdate` (resets verification to `pending`) |
| `PATCH` | `/api/v1/drivers/me/vehicles/{vehicle_id}/primary` | `require_driver` | Promotes primary vehicle |
| `POST` | `/api/v1/drivers/me/vehicles/{vehicle_id}/deactivate` | `require_driver` | Soft-deactivates vehicle |

### 2.5 `rides`, `dispatch`, `trips`, `tracking`, `fares`
| Method | Path | Auth / RBAC | Response / Notes |
|---|---|---|---|
| `POST` | `/api/v1/rides` | `require_passenger` | `RideRequestCreate` → `RideRequestRead` (`201`) |
| `GET` | `/api/v1/rides` | `require_passenger` | `status` (`status_filter`), `limit`, `offset` → `RideRequestListResponse` |
| `GET` | `/api/v1/rides/{ride_id}` | `require_passenger` | `RideRequestRead` |
| `POST` | `/api/v1/rides/{ride_id}/cancel` | `require_passenger` | Cancels `requested` ride |
| `POST` | `/api/v1/rides/{ride_id}/dispatch` | `require_passenger` | Delegates to `DispatchService.request_dispatch` |
| `GET` | `/api/v1/rides/{ride_id}/dispatch` | `require_passenger` | Delegates to `DispatchService.get_dispatch_for_ride` |
| `POST` | `/api/v1/dispatch/rides/{ride_id}` | `get_current_user` (owner/admin) | `DispatchRead` |
| `GET` | `/api/v1/dispatch/rides/{ride_id}` | `get_current_user` (owner/driver/admin) | `DispatchRead` (UUIDs/status only; no route/fare/expiry) |
| `GET` | `/api/v1/dispatch/{dispatch_id}` | `get_current_user` (owner/driver/admin) | `DispatchRead` |
| `POST` | `/api/v1/dispatch/{dispatch_id}/cancel` | `get_current_user` (owner/driver/admin) | Cancels dispatch |
| `POST` | `/api/v1/trips/from-dispatch/{dispatch_id}` | `get_current_user` (participant/admin) | `TripRead` (`created`) |
| `GET` | `/api/v1/trips/rides/{ride_id}` | `get_current_user` (participant/admin) | `TripRead` (UUIDs/status/timestamps only) |
| `GET` | `/api/v1/trips/{trip_id}` | `get_current_user` (participant/admin) | `TripRead` |
| `POST` | `/api/v1/trips/{trip_id}/accept` | `require_driver` (assigned) | `created → accepted` |
| `POST` | `/api/v1/trips/{trip_id}/start` | `require_driver` (assigned) | `accepted → in_progress` |
| `POST` | `/api/v1/trips/{trip_id}/complete` | `require_driver` (assigned) | `in_progress → completed` + finalizes `TripFare` |
| `POST` | `/api/v1/trips/{trip_id}/cancel` | `get_current_user` (participant/admin) | Cancels trip + creates `CancellationCharge` if eligible |
| `GET` | `/api/v1/trips/{trip_id}/driver-location` | `get_current_user` (participant/admin) | `TripDriverLocationRead` |
| `GET` | `/api/v1/trips/{trip_id}/location-history` | `get_current_user` (participant/admin) | `TripLocationHistoryPage` |
| `GET` | `/api/v1/trips/{trip_id}/fare` | `get_current_user` (participant/admin) | `TripFareRead` |
| `POST` | `/api/v1/ws/tickets` | `get_current_user` | Single-use Redis ticket (`201`, `503` if Redis down) |
| `WS` | `/api/v1/ws/drivers/location` | `?ticket=` (`driver_location`) | Driver GPS ingestion |
| `WS` | `/api/v1/ws/trips/{trip_id}/tracking` | `?ticket=` (`trip_tracking`) | Live trip tracking Pub/Sub |
| `WS` | `/api/v1/ws/notifications` | `?ticket=` (`user_notifications`) | Live unread snapshot + Pub/Sub |
| `POST` | `/api/v1/fares/estimate` | `require_role(PASSENGER, ADMIN)` | Straight-line Haversine `FareQuoteRead` (`201`) |

### 2.6 `payments`, `payouts`, `reconciliation`
| Method | Path | Auth / RBAC | Response / Notes |
|---|---|---|---|
| `POST` | `/api/v1/trips/{trip_id}/payments` | `get_current_user` (passenger owner) | Required `Idempotency-Key` → `PaymentInitiateResponse` |
| `POST` | `/api/v1/trips/{trip_id}/payments/cash` | `get_current_user` (driver/admin) | Optional `Idempotency-Key` → `PaymentRead` |
| `GET` | `/api/v1/trips/{trip_id}/payment` | `get_current_user` (participant/admin) | `PaymentRead` |
| `POST` | `/api/v1/trips/{trip_id}/payments/verify` | `get_current_user` (passenger owner) | `PaymentVerifyRequest` → `PaymentRead` |
| `POST` | `/api/v1/trips/{trip_id}/refunds/cash` | `require_admin` | Required `Idempotency-Key` → `RefundRead` |
| `GET` | `/api/v1/trips/{trip_id}/cancellation-charge` | `get_current_user` (participant/admin) | `CancellationChargeRead` |
| `POST` | `/api/v1/webhooks/razorpay` | Public + `X-Razorpay-Signature` HMAC | `WebhookAckResponse` (`413` over max bytes) |
| `POST` | `/api/v1/payments/{payment_id}/refunds` | `require_admin` | Required `Idempotency-Key` → `RefundRead` |
| `GET` | `/api/v1/payments/{payment_id}/refunds` | `get_current_user` (participant/admin) | **Flat array** `list[RefundRead]` |
| `GET` | `/api/v1/refunds/{refund_id}` | `get_current_user` (participant/admin) | `RefundRead` |
| `GET` | `/api/v1/drivers/me/earnings/summary` | `require_driver` | `DriverEarningsSummaryRead` |
| `GET` | `/api/v1/drivers/me/earnings/ledger` | `require_driver` | **Flat array** `list[DriverLedgerEntryRead]` |
| `POST` | `/api/v1/drivers/me/payout-methods` | `require_driver` | Masked label only → `DriverPayoutMethodRead` |
| `GET` | `/api/v1/drivers/me/payout-methods` | `require_driver` | **Flat array** `list[DriverPayoutMethodRead]` |
| `POST` | `/api/v1/drivers/me/payout-methods/{method_id}/primary` | `require_driver` | `DriverPayoutMethodRead` |
| `DELETE` | `/api/v1/drivers/me/payout-methods/{method_id}` | `require_driver` | Soft-deactivate `DriverPayoutMethodRead` |
| `POST` | `/api/v1/drivers/me/payouts` | `require_driver` | Required `Idempotency-Key` → `DriverPayoutRead` |
| `GET` | `/api/v1/drivers/me/payouts` | `require_driver` | **Flat array** `list[DriverPayoutRead]` |
| `GET` | `/api/v1/drivers/me/payouts/{payout_id}` | `require_driver` | `DriverPayoutRead` |
| `POST` | `/api/v1/drivers/me/payouts/{payout_id}/cancel` | `require_driver` | `DriverPayoutRead` |

### 2.7 `admin` & `notifications`
| Method | Path | Auth / RBAC | Response / Notes |
|---|---|---|---|
| `GET` | `/api/v1/admin/status` | `require_admin` | `AdminStatusResponse` |
| `GET/GET/POST*4` | `/api/v1/admin/drivers*` | `require_admin` | List (envelope), detail, `approve`, `reject`, `suspend`, `reinstate` |
| `GET/GET/POST*4` | `/api/v1/admin/vehicles*` | `require_admin` | List (envelope), detail, `verify`, `reject`, `suspend`, `reinstate` |
| `GET` | `/api/v1/admin/audit-logs` | `require_admin` | `AdminAuditLogListResponse` (driver/vehicle ops only; no date filters) |
| `POST` | `/api/v1/admin/payments/{payment_id}/reconcile` | `require_admin` | `ReconciliationResultRead` |
| `POST` | `/api/v1/admin/refunds/{refund_id}/reconcile` | `require_admin` | `RefundReconcileResultRead` |
| `POST` | `/api/v1/admin/drivers/{driver_profile_id}/adjustments` | `require_admin` | Required `Idempotency-Key` → `DriverLedgerEntryRead` |
| `POST` | `/api/v1/admin/payout-methods/{method_id}/verify` | `require_admin` | `DriverPayoutMethodRead` |
| `GET/GET/POST*3` | `/api/v1/admin/payouts*` | `require_admin` | `pending` (**flat array**), detail, `approve`, `cancel`, `reconcile` |
| `POST/GET/GET` | `/api/v1/admin/reconciliation/runs*` | `require_admin` | Trigger (supports `dry_run`), list (**flat array**), detail |
| `GET/GET/POST` | `/api/v1/admin/reconciliation/discrepancies*` | `require_admin` | List (**flat array**), detail, `resolve` (`Idempotency-Key`) |
| `GET` | `/api/v1/admin/reconciliation/audit-logs` | `require_admin` | **Flat array** `list[FinancialAuditLogRead]` |
| `GET/POST*4/PUT` | `/api/v1/notifications*` | `get_current_user` | List (envelope), `unread-count`, `read`, `read-all`, `preferences` (flat array) |
| `GET*4/POST*2` | `/api/v1/admin/notifications/*` | `require_admin` | `deliveries` (envelope), detail, `attempts` (envelope), `summary`, `retry`, `resolve-uncertain` (`Idempotency-Key`) |

---

## 3. Complete Backend API Gap Registry (`API-001` – `API-054`)

### Module 1: Authentication and User Management

#### `API-001` — Self-Service Forgot / Reset Password
- **Module and Feature:** Authentication / Account Recovery
- **Existing or Missing Endpoint:** Missing: `POST /api/v1/auth/forgot-password`, `POST /api/v1/auth/reset-password`
- **Current Implementation Status:** Not implemented. `LoginPage.tsx` and `AdminLoginPage.tsx` display `"Self-service password reset requires future backend support."`
- **Expected Behavior:** User requests a single-use expiring reset token sent via email outbox; submitting token + new password updates `User.hashed_password` (Argon2id) and revokes all active `RefreshToken` families.
- **Frontend Dependency:** `LoginPage.tsx:157-159`, `AdminLoginPage.tsx:167-168`, Stitch `login` & `admin_login`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** Add `password_reset_tokens` table (`id`, `user_id` FK, `token_hash` SHA-256 unique, `expires_at`, `used_at`, `created_at`) or Redis-stored hashed single-use token with PG audit trail.
- **Security & Authorization Requirements:** Public endpoints; generic `200/202` response regardless of email existence to prevent user enumeration; strict per-IP and per-email rate limiting (`API-047`); invalidate all refresh tokens on password change; enforce `validate_password_policy` (`6–128` chars).
- **Dependencies:** `API-036` / `API-051` (real email delivery), `API-047` (rate limiting)
- **Required Automated Tests:** Token issuance (valid/unknown email timing parity), expiry, single-use enforcement, refresh-token revocation on reset, invalid password policy rejection.
- **Recommended Implementation Approach:** Implement SHA-256 hashed single-use tokens (`30m` TTL) dispatched via `NotificationService` outbox email event (`auth.password_reset`) inside the same transaction.

#### `API-002` — Authenticated Change Password
- **Module and Feature:** Authentication / Account Security
- **Existing or Missing Endpoint:** Missing: `POST /api/v1/auth/change-password`
- **Current Implementation Status:** Not implemented. `PassengerProfilePage.tsx`, `DriverProfilePage.tsx`, and `AdminProfilePage.tsx` state password change is unavailable.
- **Expected Behavior:** Authenticated user provides `current_password` and `new_password`; backend verifies Argon2id hash, rejects password reuse, updates `hashed_password`, and optionally revokes other refresh token families.
- **Frontend Dependency:** `PassengerProfilePage.tsx:480-497`, `DriverProfilePage.tsx:140-144`, `AdminProfilePage.tsx:95-100`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (optional `password_changed_at` column on `users` for auditability).
- **Security & Authorization Requirements:** `get_current_user`; constant-time `verify_password` check on current password; `401` on mismatch; rate limited.
- **Dependencies:** `API-047` (rate limiting)
- **Required Automated Tests:** Valid change, wrong current password `401`, inactive user `403`, policy failure `422`, new login succeeds / old password fails.
- **Recommended Implementation Approach:** Add `AuthService.change_password` reusing `validate_password_policy`, `verify_password`, and `hash_password`.

#### `API-003` — Self-Service Account Email / Identity Update (`PATCH /api/v1/users/me`)
- **Module and Feature:** User Management / Admin & Account Settings
- **Existing or Missing Endpoint:** Missing: `PATCH /api/v1/users/me`
- **Current Implementation Status:** `users/router.py` only exposes `GET /users/me` and `POST /users/me/deactivate`. `AdminProfilePage.tsx:95-100` and Stitch `admin_profile_settings` expect email/name updates.
- **Expected Behavior:** Authenticated users (especially Admins who have no separate `PassengerProfile`/`DriverProfile`) can inspect/update permitted identity attributes (e.g., `full_name` if added, or email change with re-verification).
- **Frontend Dependency:** `AdminProfilePage.tsx:95-100`, Stitch `admin_profile_settings/code.html`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** Optional `display_name` / `full_name` column on `users` (recall `User` currently has no `full_name` field, discovered in M13.5A!).
- **Security & Authorization Requirements:** `get_current_user`; must NOT allow changing `role` or `is_active` (`extra="forbid"`); email changes must enforce `uq_users_email_lower` (`409`) and re-verification.
- **Dependencies:** `API-004` (email verification) if email edits are permitted
- **Required Automated Tests:** Update allowed fields (`200`), reject `role`/`is_active` mass-assignment (`422`), duplicate email `409`.
- **Recommended Implementation Approach:** Decision required (`Decision #1`) on whether `users` gets `full_name` or remains strict auth identity; if yes, add nullable `full_name` migration + `PATCH /api/v1/users/me`.

#### `API-004` — Email Verification Flow on Registration
- **Module and Feature:** Authentication / Account Verification
- **Existing or Missing Endpoint:** Missing: `POST /api/v1/auth/verify-email`, `POST /api/v1/auth/resend-verification`
- **Current Implementation Status:** `POST /api/v1/auth/register` immediately activates the account (`is_active=True`) with no `email_verified` flag or verification email.
- **Expected Behavior:** Send verification link/OTP on signup (`is_email_verified=False` initially), verify via token, and allow resend with cooldown.
- **Frontend Dependency:** Registration flow (`RegisterPage.tsx`), `M14` production readiness
- **Severity and Priority:** **Medium / P1 (Pre-launch)**
- **Database/Model Changes Required:** Add `email_verified_at: DateTime | None` on `users` + verification token hash table/Redis key.
- **Security & Authorization Requirements:** Prevent token reuse; rate-limit resend endpoint; constant-time comparison / hashed lookup.
- **Dependencies:** `API-036` / `API-051` (real email sending), `API-047`
- **Required Automated Tests:** Registration issues verification token, verify marks verified, expired/reused token rejected.
- **Recommended Implementation Approach:** Implement non-blocking `email_verified_at` verification or configurable enforcement toggle (`REQUIRE_EMAIL_VERIFICATION`).

#### `API-005` — Atomic Registration + Profile Bootstrap (Optional UX Improvement)
- **Module and Feature:** Authentication / Onboarding
- **Existing or Missing Endpoint:** Existing `POST /api/v1/auth/register`, `PUT /api/v1/users/me/passenger-profile`, `POST /api/v1/drivers/me/profile`
- **Current Implementation Status:** Requires 3 sequential calls (`register` → `login` → profile create), forcing frontend `profileBootstrapPending` recovery (`RegisterPage.tsx`).
- **Expected Behavior:** Support either atomic passenger/driver initial profile creation or clean transactional rollback/resume guidance.
- **Frontend Dependency:** `RegisterPage.tsx:111-147`, `AuthContext.tsx`
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Preserve `AdminRegistrationForbiddenError`.
- **Dependencies:** None.
- **Required Automated Tests:** End-to-end atomic registration test + conflict rollback test.
- **Recommended Implementation Approach:** Keep existing endpoints for backwards compatibility; optionally accept optional `full_name`/`phone_number` on `/auth/register` or keep frontend 2-step flow as-is.

---

### Module 2: Passenger Management

#### `API-006` — Admin Passenger Directory & Detail Endpoints
- **Module and Feature:** Admin / Passenger Management
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/passengers`, `GET /api/v1/admin/passengers/{user_id}`
- **Current Implementation Status:** Completely absent. `AdminPassengersPage.tsx` renders `"Passenger List & Management Endpoints Are Not Implemented"`.
- **Expected Behavior:** Paginated list (`{ items, total, limit, offset }`) filtering by `q` (email/name/phone), `is_active`, `has_profile`, plus detail view joining `User`, `PassengerProfile`, ride counts, and recent rides/payments summary.
- **Frontend Dependency:** `AdminPassengersPage.tsx`, `AdminDashboardPage.tsx`, Stitch `admin_passenger_management/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (joins `users`, `passenger_profiles`, aggregates `ride_requests`).
- **Security & Authorization Requirements:** `require_admin`; never return `hashed_password` or token hashes; write read/filter indices carefully for PII privacy.
- **Dependencies:** `API-046` (standard pagination envelope)
- **Required Automated Tests:** Pagination, search by email/name/phone, RBAC (`403` for passenger/driver, `401` unauth), detail `404`.
- **Recommended Implementation Approach:** Add `AdminService.list_passengers` / `get_passenger_detail` in `backend/app/modules/admin/` using outer join on `PassengerProfile` so registered passengers without completed profiles still appear.

#### `API-007` — Admin Passenger Account Suspend / Activate Controls
- **Module and Feature:** Admin / Passenger Account Governance
- **Existing or Missing Endpoint:** Missing: `POST /api/v1/admin/passengers/{user_id}/suspend`, `POST /api/v1/admin/passengers/{user_id}/activate`
- **Current Implementation Status:** Not implemented. `User.is_active` can only be set `False` by the user via `POST /users/me/deactivate`.
- **Expected Behavior:** Admin suspends or reactivates a passenger account with mandatory reason (`5–500` chars), atomically revoking active `RefreshToken` sessions and logging `AdminAuditLog`.
- **Frontend Dependency:** Stitch `admin_passenger_management/code.html`, `AdminPassengersPage.tsx`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** Optional `suspended_reason` / `suspended_at` columns or reuse `AdminAuditLog` (`target_type="passenger_user"`).
- **Security & Authorization Requirements:** `require_admin`; disallow self-suspension and disallow targeting non-passenger accounts (`409`/`400`); immediately revoke refresh tokens on suspend.
- **Dependencies:** `API-006`, `API-045` (unified/extended `AdminAuditLog`)
- **Required Automated Tests:** Suspend revokes tokens + blocks `get_current_user` (`403`), activate restores login, audit log persisted, RBAC checks.
- **Recommended Implementation Approach:** Follow the exact confirmation/reason + `AdminAuditLog` pattern used in `AdminService.suspend_driver`.

#### `API-008` — Passenger Ride History Server-Side Search & Fare Estimate Summary
- **Module and Feature:** Passenger / Ride Requests History
- **Existing or Missing Endpoint:** Incomplete: `GET /api/v1/rides`
- **Current Implementation Status:** Supports `status`, `limit`, `offset` only. No `q` text search over addresses/IDs, no `in_progress`/`matched` status distinction, and `RideRequestRead` has no fare estimate field. `RideHistoryPage.tsx:58-70` filters only the loaded 10-item page client-side.
- **Expected Behavior:** Support optional `q` (ILIKE on `pickup_address`/`dropoff_address`/ID), `created_from`/`created_to`, and attach associated/quoted estimated fare (`estimated_fare_paise` / linked `fare_quote_id`) when available.
- **Frontend Dependency:** `RideHistoryPage.tsx:58-70, 134`, Stitch `ride_requests_history/code.html`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** Add optional `fare_quote_id` FK (nullable) or `estimated_fare_paise` snapshot on `ride_requests`.
- **Security & Authorization Requirements:** `require_passenger`; always scope to `current_user.id` so passengers never search other users' rides.
- **Dependencies:** `API-024` (`FareQuote` linkage)
- **Required Automated Tests:** `q` search across pages, date filtering, tenant isolation (another passenger's ride never returned).
- **Recommended Implementation Approach:** Extend `RideRepository.list_for_passenger` with optional search/date predicates and optional `estimated_fare_paise`.

#### `API-009` — Passenger Saved Addresses / Wallet Capabilities Decision
- **Module and Feature:** Passenger / Profile & Wallet
- **Existing or Missing Endpoint:** Missing: `/api/v1/users/me/saved-places`, `/api/v1/users/me/wallet`
- **Current Implementation Status:** Absent. `PassengerProfilePage.tsx:480-497` and `PaymentsPage.tsx` state passenger wallet/stored cards are unsupported.
- **Expected Behavior:** Either keep deferred or implement saved places (`Home`/`Work`) and wallet ledger.
- **Frontend Dependency:** `PassengerProfilePage.tsx`, `PaymentsPage.tsx`, `BookRidePage.tsx`
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** New `passenger_saved_places` table (and `passenger_wallet_entries` if wallet is desired).
- **Security & Authorization Requirements:** `require_passenger`, strict owner checks.
- **Dependencies:** `Decision #2` (confirm whether wallet is in M14 scope).
- **Required Automated Tests:** CRUD ownership isolation tests.
- **Recommended Implementation Approach:** Defer wallet unless approved; consider lightweight `saved_places` CRUD only if Stitch parity is prioritized.

---

### Module 3: Driver Profiles, Onboarding and Documents

#### `API-010` — Driver KYC Document Storage, Upload & Per-Document Review
- **Module and Feature:** Driver Onboarding / Admin KYC Review
- **Existing or Missing Endpoint:** Missing: `POST/GET /api/v1/drivers/me/documents`, `GET /api/v1/admin/drivers/{driver_id}/documents`, `POST /api/v1/admin/drivers/{driver_id}/documents/{doc_id}/verify|reject`
- **Current Implementation Status:** `DriverProfile` stores only text license metadata (`license_number`, `license_state`, `license_country`, `license_expiry_date`). `AdminDriverDetailPage.tsx:345-359` and `DriverOnboardingPage.tsx` display notices that KYC file previews/uploads are unsupported.
- **Expected Behavior:** Drivers upload KYC files (Commercial DL, ID/Aadhaar/PAN, Police Clearance) via pre-signed object-storage URLs or validated multipart upload; Admins preview documents securely and approve/reject individual documents with notes.
- **Frontend Dependency:** `AdminDriverDetailPage.tsx:345-359`, `DriverOnboardingPage.tsx`, Stitch `admin_driver_verification_documents/code.html`, `driver_onboarding_verification/code.html`
- **Severity and Priority:** **High / P1 (Pre-launch)**
- **Database/Model Changes Required:** New `driver_documents` table (`id`, `driver_profile_id` FK, `document_type`, `storage_key`, `content_type`, `file_size_bytes`, `status`, `rejection_reason`, `reviewed_by`, `reviewed_at`, timestamps).
- **Security & Authorization Requirements:** Validate MIME types (`image/jpeg`, `image/png`, `application/pdf`) and max size (`<= 5–10 MB`); store outside webroot (private S3/MinIO or signed time-limited download URLs); never expose public static URLs for PII KYC docs; `require_driver` (own docs) / `require_admin` (review).
- **Dependencies:** `Decision #3` (local filesystem vs S3/MinIO storage backend)
- **Required Automated Tests:** Upload validation (type/size), signed read URL authorization (cross-driver `403`, admin allowed), per-document verify/reject + audit log.
- **Recommended Implementation Approach:** Store object metadata in `driver_documents` with pluggable storage backend (`LocalMediaStorage` for dev, `S3Storage` for prod) and authenticated short-lived download endpoints.

#### `API-011` — Admin Read Endpoint for Driver Payout Methods
- **Module and Feature:** Admin / Driver Detail & Payout Verification
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/drivers/{driver_id}/payout-methods`
- **Current Implementation Status:** Backend has `POST /api/v1/admin/payout-methods/{method_id}/verify`, but Admin has **no endpoint to list** a driver's payout methods first (`AdminDriverDetailPage.tsx:464-468`).
- **Expected Behavior:** Admin fetches all payout methods (`method_type`, `masked_account`, `account_holder_name`, `verification_status`, `is_primary`, `is_active`, timestamps) for a `driver_profile_id`.
- **Frontend Dependency:** `AdminDriverDetailPage.tsx:464-468`, `AdminPayoutsPage.tsx` (enables wiring existing `POST /admin/payout-methods/{id}/verify`)
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (`driver_payout_methods` already exists).
- **Security & Authorization Requirements:** `require_admin`; return strictly masked account strings + status (`DriverPayoutMethodRead`), never raw bank/IFSC/tokens.
- **Dependencies:** None.
- **Required Automated Tests:** Admin list for driver (`200`), `404` unknown driver, `403` non-admin.
- **Recommended Implementation Approach:** Add `GET /api/v1/admin/drivers/{driver_profile_id}/payout-methods` on `admin_payment_router` reusing `DriverPayoutMethodRead`.

#### `API-012` — Admin Read Endpoint for Driver Earnings Summary & Ledger
- **Module and Feature:** Admin / Driver Finance Inspection & Adjustments
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/drivers/{driver_id}/earnings`, `GET /api/v1/admin/drivers/{driver_id}/ledger`
- **Current Implementation Status:** Backend has `POST /api/v1/admin/drivers/{driver_profile_id}/adjustments` (`admin_payment_router`), but Admin cannot view the driver's balance, deficit, or ledger history before/after applying an adjustment.
- **Expected Behavior:** Return `DriverEarningsSummaryRead` and paginated `DriverLedgerEntryRead` items for the specified `driver_profile_id`.
- **Frontend Dependency:** `AdminDriverDetailPage.tsx`, `AdminPayoutsPage.tsx`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** None (`driver_ledger_entries` already exists).
- **Security & Authorization Requirements:** `require_admin`.
- **Dependencies:** `API-046` (paginated envelope)
- **Required Automated Tests:** Summary & ledger consistency after ride earning + admin adjustment + payout, RBAC checks.
- **Recommended Implementation Approach:** Expose `PayoutService.get_earnings_summary` and paginated ledger query via `admin_payment_router`.

#### `API-013` — Driver Dashboard Period Metrics (Today / Weekly Earnings & Online Hours)
- **Module and Feature:** Driver / Analytics & Dashboard
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/drivers/me/earnings/breakdown` (or query range on `GET /drivers/me/earnings/summary`)
- **Current Implementation Status:** `GET /drivers/me/earnings/summary` only returns lifetime/cumulative balances. Stitch `driver_dashboard/code.html` expects Today's Earnings, Today's Completed Trips, Online Hours, and a Mon–Sun Daily Bar Chart.
- **Expected Behavior:** Aggregate settled trip earnings, trip counts by day/window (using `Asia/Kolkata` or configurable timezone / UTC bounds), plus online session duration if tracked.
- **Frontend Dependency:** `DriverDashboardPage.tsx`, Stitch `driver_dashboard/code.html`
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** Optional `driver_availability_sessions` table if online hours are required (not currently tracked on `DriverProfile`).
- **Security & Authorization Requirements:** `require_driver`, scoped to `current_user`.
- **Dependencies:** None.
- **Required Automated Tests:** Multi-day ledger aggregation + timezone boundary tests.
- **Recommended Implementation Approach:** Aggregate `driver_ledger_entries` (`entry_type='trip_earning'`) and `trips` (`completed_at`) grouped by date; explicitly defer `online_hours` unless `driver_availability_sessions` tracking is added.

---

### Module 4: Vehicle Management

#### `API-014` — Vehicle Compliance Document Upload & Verification (RC / Insurance / PUC)
- **Module and Feature:** Driver Vehicles / Admin Vehicle Verification
- **Existing or Missing Endpoint:** Missing: `POST/GET /api/v1/drivers/me/vehicles/{vehicle_id}/documents`, `GET /api/v1/admin/vehicles/{vehicle_id}/documents`, `POST /api/v1/admin/vehicles/{vehicle_id}/documents/{doc_id}/verify|reject`
- **Current Implementation Status:** `Vehicle` stores registration/make/model/year/color/type only. `AdminVehicleDetailPage.tsx:359-364` explicitly states document uploads are unsupported.
- **Expected Behavior:** Drivers attach RC, Commercial Insurance, and Fitness/PUC documents with expiry dates; Admins preview and verify/reject per document.
- **Frontend Dependency:** `VehicleManagementPage.tsx`, `AdminVehicleDetailPage.tsx:359-364`, Stitch `admin_vehicle_verification_approval/code.html`
- **Severity and Priority:** **High / P1 (Pre-launch)**
- **Database/Model Changes Required:** New `vehicle_documents` table (`id`, `vehicle_id` FK, `document_type`, `storage_key`, `expiry_date`, `status`, `rejection_reason`, timestamps).
- **Security & Authorization Requirements:** Same validated media/storage controls as `API-010`; `require_driver` (vehicle owner) / `require_admin`.
- **Dependencies:** `API-010` (shared document storage abstraction), `Decision #3`
- **Required Automated Tests:** Cross-driver ownership `403`, expiry date validation, admin review + audit log.
- **Recommended Implementation Approach:** Share `MediaDocumentService` with `API-010`.

#### `API-015` — Driver Vehicles Pagination Standardization
- **Module and Feature:** Driver / Vehicles
- **Existing or Missing Endpoint:** Existing: `GET /api/v1/drivers/me/vehicles`
- **Current Implementation Status:** Returns `{ items, total, primary_vehicle_id }` without `limit`/`offset` params. Usually drivers have 1–5 vehicles, so low risk, but inconsistent with paginated endpoints.
- **Expected Behavior:** Support optional `limit`/`offset` (defaults e.g. `50`/`0`) while preserving `primary_vehicle_id`.
- **Frontend Dependency:** `VehicleManagementPage.tsx` (currently compatible, low impact)
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** `require_driver`.
- **Dependencies:** None.
- **Required Automated Tests:** `limit`/`offset` test preserving `primary_vehicle_id`.
- **Recommended Implementation Approach:** Optional additive `limit`/`offset` query params without breaking response schema.

---

### Module 5: Dispatch and Real-Time Matching

#### `API-016` — Driver Incoming Ride Offers Discovery Endpoint (`GET /api/v1/drivers/me/dispatches`)
- **Module and Feature:** Driver / Incoming Ride Offers
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/drivers/me/dispatches`
- **Current Implementation Status:** Drivers have **no dispatch list endpoint**. `useDriverOffers.ts:69-140` works around this by polling `GET /notifications?category=dispatch`, parsing `dispatch_id` from notification payloads, filtering cancelled notifications, and firing N+1 `GET /dispatch/{dispatch_id}` requests.
- **Expected Behavior:** Return active/pending dispatch offers assigned to the authenticated driver (`status` filter, active non-expired offers, enriched with route/fare/expiry metadata).
- **Frontend Dependency:** `useDriverOffers.ts:69-140`, `DriverDashboardPage.tsx`, `DriverLayout.tsx` (sidebar `"Ride Offers"` disabled), Stitch `incoming_ride_offers/code.html`
- **Severity and Priority:** **Critical / P1**
- **Database/Model Changes Required:** Optional `expires_at` / `offered_at` column on `dispatches` if offers should have explicit server-side TTL (see `API-018`).
- **Security & Authorization Requirements:** `require_driver`; strictly filter by `driver_profile_id == current_driver.id`.
- **Dependencies:** `API-018` (`DispatchRead` enrichment & TTL)
- **Required Automated Tests:** Returns only active offers for authenticated driver; excludes cancelled/expired/other drivers' offers.
- **Recommended Implementation Approach:** Add `GET /api/v1/drivers/me/dispatches` returning enriched offer DTOs (`DispatchOfferRead`) ordered newest-first.

#### `API-017` — Driver Server-Side Offer Decline / Reject & Automated Re-Matching
- **Module and Feature:** Dispatch / Offer Rejection & Cascade
- **Existing or Missing Endpoint:** Missing: `POST /api/v1/dispatch/{dispatch_id}/decline` (or `reject`)
- **Current Implementation Status:** Currently `POST /dispatch/{dispatch_id}/cancel` cancels the dispatch *completely* (transitioning to cancelled without automatically cascading to the next candidate driver), so `DriverDashboardPage.tsx:635` uses a `"Dismiss (Local Only)"` button that leaves the dispatch assigned on the server until manually cancelled or expired!
- **Expected Behavior:** Assigned driver can decline an offered dispatch; server transitions/records the decline in `dispatch_attempts` / excluded candidates list, notifies/re-matches the next nearest eligible online driver (if candidates remain), or cancels/transitions to `no_drivers_found` when exhausted.
- **Frontend Dependency:** `DriverDashboardPage.tsx:635`, Stitch `incoming_ride_offers/code.html` (`Reject` button)
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** Track declined/timed-out `driver_profile_id`s on dispatch attempt history (`dispatch_attempts` table or `rejected_driver_ids` / status) so re-matching skips declining drivers.
- **Security & Authorization Requirements:** `require_driver`; only the currently assigned candidate driver can decline while dispatch is in `offered`/`matched` state (`409` otherwise).
- **Dependencies:** `API-016`, `API-018`
- **Required Automated Tests:** Driver A declines -> re-matches Driver B; all candidates exhausted -> `no_drivers_found` + passenger notification; non-assigned driver `403`.
- **Recommended Implementation Approach:** Add `DispatchService.decline_offer()` using row-level lock (`FOR UPDATE`), recording attempt rejection, and invoking candidate matcher excluding prior rejected/timed-out drivers.

#### `API-018` — Enrich `DispatchRead` with Route, Fare, Passenger & Server Offer Expiry
- **Module and Feature:** Dispatch / Offer Preview
- **Existing or Missing Endpoint:** Incomplete: `GET /api/v1/dispatch/{dispatch_id}`, `GET /api/v1/dispatch/rides/{ride_id}` (`DispatchRead` schema)
- **Current Implementation Status:** `DispatchRead` returns UUIDs (`id`, `ride_request_id`, `driver_profile_id`), `status`, `candidate_distance`, and notes — **no** `pickup_address`, `dropoff_address`, coordinates, `ride_type`, `estimated_fare_paise`, `estimated_distance_meters`, `estimated_duration_seconds`, or `expires_at`. `DriverDashboardPage.tsx:524-527, 610-613` displays `"Unavailable (not in dispatch API)"`.
- **Expected Behavior:** Include pickup/dropoff addresses & coordinates, ride type, passenger count, estimated trip distance/duration/fare, and server `offer_expires_at` on driver-facing dispatch responses (while keeping passenger PII minimal until accepted).
- **Frontend Dependency:** `DriverDashboardPage.tsx:524-613`, Stitch `incoming_ride_offers/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** Add `offer_expires_at: DateTime | None` on `dispatches`; join `RideRequest` (and optional `FareQuote`) for route/fare summary.
- **Security & Authorization Requirements:** Only expose `passenger_first_name` / pickup-dropoff area (mask full passenger phone/email prior to acceptance if privacy-sensitive).
- **Dependencies:** `API-016`, `API-024`, `API-039` (offer expiration worker)
- **Required Automated Tests:** Verify enriched fields match `RideRequest`; verify uninvolved driver receives `403`.
- **Recommended Implementation Approach:** Add `DispatchOfferSummary` / extend `DispatchRead` cleanly with backward-compatible optional fields.

#### `API-019` — Real-Time Dispatch Offer Push Channel via WebSocket + Offer Expiry Timeout Worker
- **Module and Feature:** Dispatch / Real-Time Matching
- **Existing or Missing Endpoint:** Partial: `WS /api/v1/ws/notifications` + missing background expiry worker
- **Current Implementation Status:** `dispatch.offer_created` goes through PostgreSQL outbox -> Redis Pub/Sub -> `ws/notifications`, which works for active WebSocket clients if outbox relay is running, but **there is no background timeout worker** expiring unanswered offers (`offer_expires_at`) and cascading to the next driver.
- **Expected Behavior:** Server-side timeout sweeps expired offers automatically, re-offers to the next candidate, and emits real-time events over WebSocket without requiring manual client cancellation.
- **Frontend Dependency:** `useDriverOffers.ts`, `FindingDriverPage.tsx`, `DriverDashboardPage.tsx`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** Uses `offer_expires_at` index on `dispatches`.
- **Security & Authorization Requirements:** Atomic DB state transition with `SKIP LOCKED` to prevent double assignment when expiry races with acceptance.
- **Dependencies:** `API-017`, `API-018`
- **Required Automated Tests:** Concurrency test: simultaneous accept vs timeout expiry resolves cleanly (`200` accept OR `409` expired, never both).
- **Recommended Implementation Approach:** Add a bounded async worker (`dispatch_expiry_worker.py`) runnable via CLI / supervisor alongside `outbox_relay.py`.

---

### Module 6: Ride and Trip Lifecycle

#### `API-020` — Passenger Active Ride / Active Trip Discovery Endpoint
- **Module and Feature:** Rides & Trips / Passenger Navigation
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/rides/active` and/or `GET /api/v1/trips/active`
- **Current Implementation Status:** Absent. `PassengerLayout.tsx:104` disables the `"Active Trip"` nav link, and `PassengerHomePage.tsx:37-40` only queries `GET /rides?status=requested&limit=1` (missing rides once dispatched/in-progress).
- **Expected Behavior:** Single lightweight endpoint returning the passenger's current non-terminal ride/trip (`requested`, `matched`, `created`, `accepted`, `in_progress`) or `null`/`204`/`404` when idle.
- **Frontend Dependency:** `PassengerLayout.tsx:104`, `PassengerHomePage.tsx:37-40`, Stitch `passenger_dashboard`, `active_trip_tracking`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (or optionally reflect `matched` / `in_progress` in `RideRequestStatus` if synced — check enum migration trade-offs).
- **Security & Authorization Requirements:** `require_passenger`; strictly filter by `passenger_id == current_user.id`.
- **Dependencies:** `API-024` (enriched `TripRead`)
- **Required Automated Tests:** Returns active ride/trip across `requested` -> `in_progress`, returns null after `completed`/`cancelled`/`expired`.
- **Recommended Implementation Approach:** Implement `GET /api/v1/trips/active` (for `get_current_user`, returning the active passenger or driver trip!) AND `GET /api/v1/rides/active` (`require_passenger`, covering pre-trip `requested` state).

#### `API-021` — Driver Active Trip Discovery Endpoint (`GET /api/v1/drivers/me/active-trip`)
- **Module and Feature:** Trips / Driver Navigation
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/drivers/me/active-trip` (or shared `GET /api/v1/trips/active`)
- **Current Implementation Status:** Absent. `DriverLayout.tsx:97-110` disables the `"Active Trip"` sidebar nav item because the app has no direct way to fetch the currently active `trip_id` without going through notifications/offers.
- **Expected Behavior:** Return the driver's currently active trip (`created`, `accepted`, `in_progress`) with enriched route/passenger info, or `null` when none is active.
- **Frontend Dependency:** `DriverLayout.tsx:97-110`, `DriverDashboardPage.tsx`, `DriverActiveTripPage.tsx`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** `require_driver`; filter by `driver_profile_id == current_driver.id`.
- **Dependencies:** `API-024`
- **Required Automated Tests:** Returns active trip in `created`/`accepted`/`in_progress`; excludes `completed`/`cancelled`.
- **Recommended Implementation Approach:** Expose `GET /api/v1/drivers/me/active-trip` (or unified `GET /api/v1/trips/active` handling both `PASSENGER` and `DRIVER` roles).

#### `API-022` — Driver Trip History Endpoint (`GET /api/v1/drivers/me/trips`)
- **Module and Feature:** Trips / Driver Trip History
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/drivers/me/trips`
- **Current Implementation Status:** Absent. `DriverTripHistoryPage.tsx:41-46, 69-74` uses `GET /drivers/me/earnings/ledger` as a workaround, meaning cancelled or zero-earning unsettled trips never appear, and route/status cannot be displayed.
- **Expected Behavior:** Paginated `{ items, total, limit, offset }` list of all trips assigned to the driver (filtering by `status`, date range), including route addresses, status, timestamps, and finalized fare.
- **Frontend Dependency:** `DriverTripHistoryPage.tsx:41-74`, Stitch `driver_trip_history/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (joins `trips` with `ride_requests` and `trip_fares`).
- **Security & Authorization Requirements:** `require_driver`; strictly scoped to `current_driver.id`.
- **Dependencies:** `API-024`, `API-046`
- **Required Automated Tests:** Includes completed + cancelled trips, status filter, pagination envelope, cross-driver isolation.
- **Recommended Implementation Approach:** Add `GET /api/v1/drivers/me/trips` returning enriched `TripSummaryRead` items in a standard `Page` envelope.

#### `API-023` — Passenger Trip History Endpoint (`GET /api/v1/trips`)
- **Module and Feature:** Trips / Passenger Trip History
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/trips` (for passenger; or shared scoped list)
- **Current Implementation Status:** Only `GET /trips/{trip_id}` and `GET /trips/rides/{ride_id}` exist. Passengers have to fetch `GET /rides` then resolve `/trips/rides/{ride_id}` per ride (`PaymentsPage.tsx`).
- **Expected Behavior:** Paginated list of trips belonging to the authenticated passenger (or driver/admin per role, or separate endpoints).
- **Frontend Dependency:** `PaymentsPage.tsx`, `RideHistoryPage.tsx`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** `get_current_user`; role-scoped query (`passenger_id` for passenger, `driver_profile_id` for driver, unrestricted for admin).
- **Dependencies:** `API-024`, `API-046`
- **Required Automated Tests:** Role isolation for passenger, driver, admin; status filtering and pagination.
- **Recommended Implementation Approach:** Mount `GET /api/v1/trips` returning paginated `EnrichedTripRead` scoped by `current_user.role` (solves passenger, driver, AND admin trip listing cleanly if desired, or pair with `/admin/trips`).

#### `API-024` — Enrich `TripRead` & `TripDriverLocationRead` + Link `FareQuote` to `RideRequest`/`TripFare`
- **Module and Feature:** Trips & Fares / Participant Detail Hydration
- **Existing or Missing Endpoint:** Incomplete: `GET /api/v1/trips/{trip_id}`, `GET /api/v1/trips/rides/{ride_id}`, `GET /api/v1/trips/{trip_id}/driver-location`, `POST /api/v1/fares/estimate`, `POST /api/v1/rides`
- **Current Implementation Status:**
  - `TripRead` returns only raw UUIDs, `status`, timestamps, and `cancellation_reason` — **no** pickup/dropoff addresses or coordinates, `ride_type`, driver name, vehicle make/model/plate, passenger display name, or estimated/finalized fare. `ActiveTripTrackingPage.tsx` makes a second `GET /rides/{id}` call (which Drivers aren't even allowed to call!) and displays raw `driver_profile_id` UUIDs; `DriverActiveTripPage.tsx:385-391` displays a notice that addresses and passenger details are unavailable.
  - `TripDriverLocationRead` has no `eta_seconds` / `remaining_distance_meters`.
  - `FareQuote` is never linked to `RideRequest` (`ride_request_id=None`) or `TripFare` (`fare_quote_id=None`).
- **Expected Behavior:** Enrich `TripRead` (or add `TripDetailRead` fields) with pickup/dropoff addresses & coordinates, `ride_type`, estimated fare, finalized fare summary, vehicle summary, and participant display info (masking phone appropriately); accept optional `fare_quote_id` on `RideRequestCreate` so `FareQuote` links end-to-end; include distance-based ETA on `TripDriverLocationRead`.
- **Frontend Dependency:** `ActiveTripTrackingPage.tsx:290-348`, `DriverActiveTripPage.tsx:385-391`, `TripDetailsPage.tsx`, `AdminRidesPage.tsx`, Stitch `active_trip_tracking`, `driver_active_trip_gps`, `book_a_ride`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** Optional `fare_quote_id` FK on `ride_requests` (already exists as nullable column on `fare_quotes` and `trip_fares` — verify/wire in services).
- **Security & Authorization Requirements:** Expose only necessary participant fields to trip participants/admin (mask email; restrict phone contact to active trip statuses `accepted`/`in_progress` if enabled).
- **Dependencies:** `API-054` (routing/ETA if external routing enabled; otherwise Haversine ETA estimate)
- **Required Automated Tests:** Driver reads trip with pickup/dropoff addresses (`200`), passenger reads driver name & vehicle plate (`200`), outsider gets `403`, `FareQuote` linked to `TripFare`.
- **Recommended Implementation Approach:** Join `RideRequest`, `DriverProfile`, `Vehicle`, `PassengerProfile`, and `TripFare` inside `TripService` read queries using `selectinload`.

---

### Module 7: Payments and Refunds

#### `API-025` — Passenger Payment History List Endpoint (`GET /api/v1/payments`)
- **Module and Feature:** Payments / Passenger Payment History
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/payments` (or `GET /api/v1/passengers/me/payments`)
- **Current Implementation Status:** Absent. `PaymentsPage.tsx:103-141` notices `"Per-Trip Payment Lookup Only: The backend does not expose a passenger-wide GET /payments list endpoint"` and works around it by fetching `GET /rides?status=completed&limit=10` and resolving each trip and payment individually.
- **Expected Behavior:** Paginated list `{ items, total, limit, offset }` of payments belonging to the authenticated passenger, filterable by `status` and `method`.
- **Frontend Dependency:** `PaymentsPage.tsx:50-141`, Stitch `payments_history/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (`payments.passenger_id` is indexed).
- **Security & Authorization Requirements:** `require_passenger`; strictly scoped to `passenger_id == current_user.id`.
- **Dependencies:** `API-046`
- **Required Automated Tests:** Filter by `status`/`method`, pagination envelope, cross-passenger isolation.
- **Recommended Implementation Approach:** Add `GET /api/v1/payments` (scoped by role: passenger sees own, admin sees all, resolving `API-042` at the same time — or dedicated `/passengers/me/payments` + `/admin/payments`).

#### `API-026` — Passenger Refund History List Endpoint (`GET /api/v1/refunds`)
- **Module and Feature:** Refunds / Passenger Refund History
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/refunds`
- **Current Implementation Status:** Absent. `RefundStatusPage.tsx:109-125` notices `"no passenger-wide refund list endpoint exists. Look up refunds using a Payment ID or Refund ID."`
- **Expected Behavior:** Paginated `{ items, total, limit, offset }` list of refunds for the authenticated passenger (filterable by `status`), plus `GET /api/v1/admin/refunds` for admins.
- **Frontend Dependency:** `RefundStatusPage.tsx:109-125`, Stitch `refund_status/code.html`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** None (`refunds.passenger_id` exists).
- **Security & Authorization Requirements:** `get_current_user`; passenger scoped to `passenger_id == current_user.id`, admin unrestricted (`require_driver` `403`).
- **Dependencies:** `API-046`
- **Required Automated Tests:** Passenger own refunds only, pagination envelope, driver `403`.
- **Recommended Implementation Approach:** Add `GET /api/v1/refunds` on `refunds_router` returning `RefundPage`.

#### `API-027` — Passenger Online Checkout Wiring & Refund Request Policy Decision
- **Module and Feature:** Payments & Refunds / Passenger Checkout & Dispute Request
- **Existing or Missing Endpoint:** Existing `POST /api/v1/trips/{trip_id}/payments` & `POST /api/v1/trips/{trip_id}/payments/verify`; Missing (if passenger-requested refunds desired): `POST /api/v1/payments/{payment_id}/refund-requests`
- **Current Implementation Status:**
  - `POST /trips/{trip_id}/payments` and `verify` exist in backend (`payments/router.py`), and `initiateTripOnlinePayment` is defined in `api/passenger/payments.ts:21`, but `PaymentsPage.tsx` does not wire Checkout / Verify UI.
  - Stitch `refund_status/code.html` expects a `"Request a Refund"` form, whereas `POST /payments/{payment_id}/refunds` is `require_admin`.
- **Expected Behavior:** Either keep refunds strictly admin-initiated (documenting Stitch difference) OR introduce a passenger refund-dispute request endpoint reviewed by Admin. Also wire `verify` / Razorpay checkout cleanly.
- **Frontend Dependency:** `PaymentsPage.tsx`, `RefundStatusPage.tsx`, Stitch `payments_history`, `refund_status`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** Only if passenger refund *disputes* are added (e.g. `refund_disputes` or `RefundStatus.REQUESTED`).
- **Security & Authorization Requirements:** Never let passengers self-approve monetary refunds; Admin approval required before calling gateway refund API.
- **Dependencies:** `Decision #4` (admin-only refunds vs passenger dispute ticket)
- **Required Automated Tests:** If added: passenger can request dispute (`pending_review`), only Admin can approve/execute refund.
- **Recommended Implementation Approach:** Keep direct `POST /payments/{id}/refunds` Admin-only; confirm in `Decision #4` whether to add a `refund-disputes` flow.

#### `API-028` — Cancellation Charge Payment / Settlement Flow
- **Module and Feature:** Payments / Cancellation Charges
- **Existing or Missing Endpoint:** Missing: `POST /api/v1/trips/{trip_id}/cancellation-charge/pay` (or `POST /cancellation-charges/{id}/settle` + auto-deduction)
- **Current Implementation Status:** `TripsService.cancel_trip` creates `CancellationCharge` (`settlement_status="pending"`), and `GET /trips/{trip_id}/cancellation-charge` reads it, **but there is no endpoint or payment workflow to collect/settle or waive a pending `CancellationCharge`!** (Plus `FARE_CANCEL_GRACE_SECONDS` / `FARE_*_CANCEL_FEE_PAISE` are marked `PROVISIONAL / UNAPPROVED DEFAULTS` in `config.py`).
- **Expected Behavior:** Either waive/settle cancellation fees via online payment or deduct from driver/passenger balance or next ride checkout, plus Admin waive endpoint.
- **Frontend Dependency:** `TripDetailsPage.tsx`, `PaymentsPage.tsx` (displays charge status only)
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** None (`cancellation_charges` already has `payment_id`, `settlement_status`, `settled_at`).
- **Security & Authorization Requirements:** `Idempotency-Key` required for payment/waive; Admin-only waive (`AdminAuditLog` + `FinancialAuditLog`); prevent double settlement.
- **Dependencies:** `Decision #5` (finalize cancellation fee amounts & collection policy)
- **Required Automated Tests:** Online settlement transitions `pending -> settled`, idempotency replay, admin waive logs audit entry.
- **Recommended Implementation Approach:** Add `POST /api/v1/trips/{trip_id}/cancellation-charge/pay` (passenger) + `POST /api/v1/admin/trips/{trip_id}/cancellation-charge/waive` (admin).

#### `API-029` — Payment & Refund Detail Lookup + Admin Manual Action Wiring
- **Module and Feature:** Payments & Refunds / Admin & Operations
- **Existing or Missing Endpoint:** Existing backend endpoints not wired in Frontend (`AdminPaymentsPage.tsx`): `POST /api/v1/payments/{payment_id}/refunds`, `POST /api/v1/trips/{trip_id}/refunds/cash`, `POST /api/v1/admin/payments/{payment_id}/reconcile`, `POST /api/v1/admin/refunds/{refund_id}/reconcile`; Missing: `GET /api/v1/payments/{payment_id}`
- **Current Implementation Status:** Backend has `GET /trips/{trip_id}/payment` and `GET /refunds/{refund_id}`, **but no `GET /api/v1/payments/{payment_id}`**. And `AdminPaymentsPage.tsx` is read-only without wiring refund creation or reconcile actions.
- **Expected Behavior:** Add `GET /api/v1/payments/{payment_id}` for participant/admin lookup by `payment_id`. (Frontend wiring of existing Admin refund/reconcile actions is a follow-up UI task.)
- **Frontend Dependency:** `AdminPaymentsPage.tsx`, `RefundStatusPage.tsx`
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** `get_current_user` + participant/admin check.
- **Dependencies:** None.
- **Required Automated Tests:** Owner & admin read (`200`), outsider `403`, missing `404`.
- **Recommended Implementation Approach:** Expose `GET /api/v1/payments/{payment_id}` on `refunds_router` / `payments_router`.

#### `API-030` — Financial Receipt / Invoice Generation (Optional / Future)
- **Module and Feature:** Payments / Receipts
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/trips/{trip_id}/receipt`
- **Current Implementation Status:** Not implemented. Stitch `trip_details` and `payments_history` show fare & payment breakdowns (which frontend builds from `TripFareRead` + `PaymentRead`), with no downloadable PDF/structured tax receipt endpoint.
- **Expected Behavior:** Structured receipt summary (or printable breakdown) combining trip, fare, payment, and refund status.
- **Frontend Dependency:** `TripDetailsPage.tsx`, `PaymentsPage.tsx`
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Participant or Admin only.
- **Dependencies:** `API-024`
- **Required Automated Tests:** Participant read, outsider `403`.
- **Recommended Implementation Approach:** Frontend already composes `TripRead` + `TripFareRead` + `PaymentRead`; add combined receipt endpoint only if GST/tax invoice numbering is needed.

---

### Module 8: Driver Payouts and Reconciliation

#### `API-031` — Production Payout Provider Integration (RazorpayX / Bank Transfer)
- **Module and Feature:** Driver Payouts / External Settlement
- **Existing or Missing Endpoint:** Existing endpoints `POST /api/v1/admin/payouts/{payout_id}/approve`, `POST /api/v1/admin/payouts/{payout_id}/reconcile`, `POST /api/v1/drivers/me/payout-methods`
- **Current Implementation Status:** **BLOCKED IN PRODUCTION/STAGING.** `app/modules/payments/payout_gateway.py` raises `RuntimeError` when `PAYOUT_PROVIDER="disabled"` (the required non-fake default in staging/prod) and raises `NotImplementedError("Real payout provider 'bank_transfer' is not integrated yet.")`. Also `PayoutService.add_payout_method()` never captures real bank account/IFSC/UPI or creates a `provider_fund_account_token`, leaving it `None` so `approve_and_submit_payout()` fails with `409`.
- **Expected Behavior:** Real payout gateway adapter (e.g., RazorpayX Contact + Fund Account + Payouts API) creates tokenized `provider_fund_account_token` without storing raw account numbers, submits idempotent payouts on Admin approve, and reconciles status cleanly.
- **Frontend Dependency:** `DriverPayoutsPage.tsx`, `AdminPayoutsPage.tsx`
- **Severity and Priority:** **Critical / P0 (Production Launch Blocker)**
- **Database/Model Changes Required:** `DriverPayoutMethod` schema/input extensions (`beneficiary_account` / `ifsc` / `upi_vpa` transient-only in request payload -> tokenized via RazorpayX, storing only `provider_contact_id`, `provider_fund_account_token`, `masked_account`).
- **Security & Authorization Requirements:** Never store raw bank account numbers or full UPI handles in DB or logs; `PAYOUT_FAKE_GATEWAY_ENABLED=False` in prod/staging; `Idempotency-Key` forwarded to provider.
- **Dependencies:** `Decision #6` (confirm RazorpayX vs alternative bank payout provider), `API-052`
- **Required Automated Tests:** Mocked HTTP transport tests for RazorpayX contact/fund-account/payout creation, timeout -> `pending`/`reconcile` recovery, webhook `payout.processed`/`payout.failed` updates.
- **Recommended Implementation Approach:** Implement `RazorpayXPayoutGatewayAdapter(PayoutGateway)` in `payout_gateway.py` matching the existing `FakePayoutGatewayAdapter` protocol and webhook handlers in `payments/webhooks.py`.

#### `API-032` — Admin Historical Payouts List (`GET /api/v1/admin/payouts`)
- **Module and Feature:** Admin / Payout Management
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/payouts` (only `GET /api/v1/admin/payouts/pending` exists)
- **Current Implementation Status:** `AdminPayoutsPage.tsx:171-175` notices `"Historical settled/failed payout lists ... are not yet supported."`
- **Expected Behavior:** Paginated `{ items, total, limit, offset }` list of all driver payouts filterable by `status` (`initiated`, `processing`, `settled`, `failed`, `cancelled`, `reversed`), `driver_profile_id`, date range, plus summary totals (`pending_total_paise`, `settled_today_paise`).
- **Frontend Dependency:** `AdminPayoutsPage.tsx:171-175`, Stitch `admin_payout_management/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (`driver_payouts` already has `status`, `created_at`, `settled_at`, `driver_profile_id`).
- **Security & Authorization Requirements:** `require_admin`; never expose unmasked destination details.
- **Dependencies:** `API-046`
- **Required Automated Tests:** Status/driver/date filters, pagination envelope, RBAC `403`.
- **Recommended Implementation Approach:** Add `GET /api/v1/admin/payouts` alongside `/pending` (keep `/pending` for compatibility or unify).

#### `API-033` — Payout & Refund Audit Trail Coverage (`AdminAuditLog` / `FinancialAuditLog`)
- **Module and Feature:** Admin / Financial Auditability
- **Existing or Missing Endpoint:** Incomplete: `POST /api/v1/admin/payouts/{id}/approve|cancel|reconcile`, `POST /api/v1/payments/{id}/refunds`, `POST /api/v1/trips/{id}/refunds/cash`, `POST /api/v1/admin/payout-methods/{id}/verify`, `POST /api/v1/admin/drivers/{id}/adjustments`, `POST /api/v1/admin/payments/{id}/reconcile`, `POST /api/v1/admin/refunds/{id}/reconcile`
- **Current Implementation Status:** Per `docs/m13/M13_1_ADMIN_API_AUDIT.md:14`, `FinancialAuditLog` currently logs discrepancy resolutions (`discrepancy_resolved` / `repair_*`) and `AdminAuditLog` logs driver/vehicle actions — **payout approve/cancel/reconcile, payout method verification, refunds, and payment reconcile do NOT write entries to `AdminAuditLog` or `FinancialAuditLog`!**
- **Expected Behavior:** Every state-changing financial admin mutation writes an immutable `FinancialAuditLog` (or `AdminAuditLog`) record with `admin_user_id`, `action`, `entity_type`, `entity_id`, `reason`, `before_state`, `after_state`.
- **Frontend Dependency:** `AdminAuditLogsPage.tsx`, `AdminPayoutsPage.tsx`, `AdminPaymentsPage.tsx`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (`financial_audit_logs` has nullable `discrepancy_id` and arbitrary `entity_type`/`entity_id`/`action`).
- **Security & Authorization Requirements:** Audit log writes must commit atomically in the same DB transaction as the financial mutation; append-only (`UPDATE`/`DELETE` blocked).
- **Dependencies:** `API-045`
- **Required Automated Tests:** Verify `FinancialAuditLog` row created with accurate `before_state`/`after_state` on payout approve/cancel, refund, method verify, and ledger adjustment.
- **Recommended Implementation Approach:** Emit `FinancialAuditLog` inside `PayoutService` and `PaymentService` admin methods using existing `FinancialReconciliationRepository.create_audit_log`.

#### `API-034` — Pagination Envelope & Query Validation on Finance List Endpoints
- **Module and Feature:** Payments & Reconciliation / API Consistency
- **Existing or Missing Endpoint:** Incomplete: `GET /api/v1/payments/{id}/refunds`, `GET /api/v1/drivers/me/earnings/ledger`, `GET /api/v1/drivers/me/payouts`, `GET /api/v1/admin/payouts/pending`, `GET /api/v1/admin/reconciliation/runs`, `GET /api/v1/admin/reconciliation/discrepancies`, `GET /api/v1/admin/reconciliation/audit-logs`
- **Current Implementation Status:** All 7 endpoints return **flat arrays (`list[...]`)** with no `total` count and no `Query(ge=1, le=100)` validation in the router signature. Frontend pages (`AdminPayoutsPage`, `AdminReconciliationPage`, `AdminDiscrepanciesPage`, `DriverTripHistoryPage`, `DriverEarningsPage`, `DriverPayoutsPage`) have to guess `hasNext = items.length === PAGE_SIZE`.
- **Expected Behavior:** Standard `{ items, total, limit, offset }` pagination envelope with validated `limit` (`1..100`) and `offset` (`>= 0`), or versioned/opt-in envelope parameter so existing tests/clients aren't broken silently.
- **Frontend Dependency:** 6 Driver & Admin list pages + `AdminAuditLogsPage.tsx` (Financial tab)
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Bounds `limit` to prevent unbounded table scans (`le=100`).
- **Dependencies:** `API-046`, `Decision #7` (break-or-version flat arrays vs `?envelope=true` / v2)
- **Required Automated Tests:** Exact `total` accuracy, `limit`/`offset` validation (`422` on negative/excessive limit).
- **Recommended Implementation Approach:** Add `Query(ge=1, le=100)` immediately; coordinate envelope transition with frontend tests in a dedicated phase (`Decision #7`).

#### `API-035` — Automated Worker Scheduling (Reconciliation, Webhook Recovery, Tracking & Notification Workers)
- **Module and Feature:** Operations & Reliability / Background Workers
- **Existing or Missing Endpoint:** Missing runtime supervision / scheduler integration for `outbox_relay.py`, `email_worker.py`, `retention_worker.py`, `reconcile.py`, `recover_webhooks.py`, and tracking history purge.
- **Current Implementation Status:** All 6 operational workers exist only as standalone CLI scripts and are **not started or scheduled** by the FastAPI application or Docker Compose services.
- **Expected Behavior:** Dedicated worker container(s) or scheduler entrypoint runs outbox relay, email delivery, webhook recovery, scheduled reconciliation, and retention purges continuously in staging/production with health metrics.
- **Frontend Dependency:** Live WebSocket notifications (`AdminLayout`, `PassengerLayout`, `DriverLayout`), Email delivery monitoring (`/admin/notifications`), Scheduled reconciliation runs (`/admin/reconciliation`)
- **Severity and Priority:** **High / P1 (Pre-launch)**
- **Database/Model Changes Required:** None (lease-fenced PostgreSQL locking already implemented in M11!).
- **Security & Authorization Requirements:** Run with least-privilege env config; `NOTIFICATION_EMAIL_ALLOW_REAL_SENDING` stays `False` in dev/testing.
- **Dependencies:** `API-036`, `API-051`
- **Required Automated Tests:** Worker CLI smoke tests & Docker Compose worker service startup verification.
- **Recommended Implementation Approach:** Add a `backend/scripts/run_workers.py` entrypoint or Docker Compose worker services (keeping API process stateless and horizontally scalable).

---

### Module 9: Notifications and Communication

#### `API-036` — Production Email Provider Adapter & M14 Delivery Gate Activation
- **Module and Feature:** Notifications / Email Delivery
- **Existing or Missing Endpoint:** Existing `HttpEmailProvider` (`app/modules/notifications/email_provider.py`)
- **Current Implementation Status:** Real email sending is blocked by M14 safety gates (`NOTIFICATION_EMAIL_DELIVERY_ENABLED=False`, `NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=False`). `HttpEmailProvider` posts generic JSON to `NOTIFICATION_EMAIL_HTTP_BASE_URL` with Bearer key — requires either an HTTP email bridge/adapter or a concrete provider adapter (Resend/SendGrid/Postmark/SES/SMTP).
- **Expected Behavior:** Staging/production can send real transactional emails (receipts, driver approval, payout status, password reset) via a verified provider adapter with bounce/message-ID tracking and safe non-prod kill switch.
- **Frontend Dependency:** All email notification categories, `AdminNotificationsPage.tsx` (`deliveries`, `attempts`), `API-001`, `API-004`
- **Severity and Priority:** **Critical / P0 (M14 Goal)**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Preserve `Settings` validator prohibiting `NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=True` in `development`/`test`/`testing`; TLS-only HTTP/SMTP; never log recipient email content/tokens in plaintext debug logs.
- **Dependencies:** `Decision #8` (choose concrete email provider / SMTP vs Resend/SendGrid/SES), `API-035`
- **Required Automated Tests:** Mocked HTTP/SMTP transport tests for concrete provider (2xx message ID, 429/5xx retryable vs 4xx permanent error mapping, timeout -> `UNCERTAIN`), keeping `FakeEmailProvider` for E2E.
- **Recommended Implementation Approach:** Implement vendor adapter(s) (e.g. `ResendEmailProvider` or `SmtpEmailProvider`) implementing `EmailProvider` protocol alongside `HttpEmailProvider`.

#### `API-037` — Notification Preferences Response Standardization & SMS/Push Channels
- **Module and Feature:** Notifications / Channels & Preferences
- **Existing or Missing Endpoint:** Incomplete: `GET/PUT /api/v1/notifications/preferences`; Missing: SMS / Push channels
- **Current Implementation Status:** `NotificationChannel` enum only has `IN_APP` and `EMAIL`. Zero SMS (OTP/ride alerts) or Push (FCM/APNs) implementation exists. `GET /preferences` returns a flat array without `{ items }` wrapper.
- **Expected Behavior:** Keep `IN_APP` + `EMAIL` for M14 web launch or add FCM/SMS channels if mobile push/OTP is targeted.
- **Frontend Dependency:** `NotificationsPreferencesPage.tsx`, `AdminNotificationsPage.tsx` (`Channel` filter currently has `in_app` / `email`)
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** Enum migration on `notification_channel` (`sms`, `push`) + `user_devices` push-token table if FCM/APNs added.
- **Security & Authorization Requirements:** Never store or log raw OTP codes; authenticate device token registration (`get_current_user`).
- **Dependencies:** `Decision #9` (whether SMS/Push are in M14 or M15)
- **Required Automated Tests:** Channel preference opt-out enforcement & dispatch/trip event suppression tests.
- **Recommended Implementation Approach:** Defer SMS/Push to M15 unless required for web launch; keep `in_app` + `email` rock-solid for M14.

#### `API-038` — Admin Notification Worker Manual Trigger Endpoint (Optional)
- **Module and Feature:** Admin / Notification Operations
- **Existing or Missing Endpoint:** Missing route for existing schemas `AdminWorkerRunRequest` / `AdminWorkerRunResponse` (`notifications/schemas.py`)
- **Current Implementation Status:** Schemas exist in `backend/app/modules/notifications/schemas.py`, but no HTTP route is mounted on `admin_notifications_router`.
- **Expected Behavior:** Either remove unused schema or expose `POST /api/v1/admin/notifications/worker/run-once` for controlled admin/ops batch drainage.
- **Frontend Dependency:** None currently (optional ops enhancement for `AdminNotificationsPage.tsx`)
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** `require_admin`, bounded `batch_size` (`<= 100`), audited via `AdminAuditLog`.
- **Dependencies:** None.
- **Required Automated Tests:** Dry/bounded batch run (`200`), RBAC `403`.
- **Recommended Implementation Approach:** Rely on background workers (`API-035`) for production; optionally mount `run-once` or clean up unused schema.

#### `API-039` — In-Trip Passenger–Driver Masked Communication / Relay (Optional)
- **Module and Feature:** Communication / Safety
- **Existing or Missing Endpoint:** Missing: in-trip chat or masked call relay
- **Current Implementation Status:** Not implemented. Drivers cannot see passenger phone numbers (`API-024`), and passengers only see driver IDs without contact info.
- **Expected Behavior:** During `accepted` and `in_progress` trip states, allow safe participant communication (in-trip text chat over Redis/WebSocket or masked phone display/relay).
- **Frontend Dependency:** `ActiveTripTrackingPage.tsx`, `DriverActiveTripPage.tsx`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** New `trip_messages` table if persisted chat is added.
- **Security & Authorization Requirements:** Strictly active trip participants (`accepted`/`in_progress`), zero access after terminal state (`completed`/`cancelled`), rate-limited messages.
- **Dependencies:** `API-024`
- **Required Automated Tests:** Only active trip participants can send/read (`403` for outsiders, `409` after trip completed).
- **Recommended Implementation Approach:** At minimum, expose masked/scoped contact or in-app trip messages during `accepted`/`in_progress` trips.

---

### Module 10: Admin Management and Analytics

#### `API-040` — Global Admin Ride Request List (`GET /api/v1/admin/rides`)
- **Module and Feature:** Admin / Ride Monitoring
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/rides`
- **Current Implementation Status:** Absent. `AdminRidesPage.tsx` & `AdminDashboardPage.tsx` notice global ride lists and volume KPIs are unsupported.
- **Expected Behavior:** Paginated `{ items, total, limit, offset }` list of all ride requests filterable by `status`, `ride_type`, `passenger_id`, `q` (ID/address), `created_from`/`created_to`.
- **Frontend Dependency:** `AdminRidesPage.tsx`, `AdminDashboardPage.tsx`, Stitch `admin_ride_trip_monitoring/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (indexes on `ride_requests(status, created_at)` recommended).
- **Security & Authorization Requirements:** `require_admin`.
- **Dependencies:** `API-046`
- **Required Automated Tests:** Filters, pagination envelope, RBAC `403`.
- **Recommended Implementation Approach:** Add `GET /api/v1/admin/rides` returning `RideRequestListResponse` (or enriched summary with `trip_id`/`dispatch_id`).

#### `API-041` — Global Admin Trip List (`GET /api/v1/admin/trips`) + Enriched Trip Monitoring
- **Module and Feature:** Admin / Trip Monitoring
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/trips`
- **Current Implementation Status:** Absent. `AdminRidesPage.tsx:97-109` currently performs ID-only lookup (`GET /trips/{id}` / `GET /trips/rides/{id}`).
- **Expected Behavior:** Paginated `{ items, total, limit, offset }` list of all trips filterable by `status`, `driver_profile_id`, `passenger_id`, `created_from`/`created_to`, returning enriched route addresses, participant names, and fare total.
- **Frontend Dependency:** `AdminRidesPage.tsx`, `AdminDashboardPage.tsx`, Stitch `admin_ride_trip_monitoring/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** `require_admin`.
- **Dependencies:** `API-024`, `API-046`
- **Required Automated Tests:** Filters, enriched fields, pagination envelope, RBAC `403`.
- **Recommended Implementation Approach:** Add `GET /api/v1/admin/trips` joining `RideRequest`, `DriverProfile`, `PassengerProfile`, and `TripFare`.

#### `API-042` — Global Admin Dispatch Queue List & Manual Reassignment (`GET /api/v1/admin/dispatches`)
- **Module and Feature:** Admin / Dispatch Monitoring
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/dispatches`, `POST /api/v1/admin/dispatches/{dispatch_id}/reassign` (optional), `POST /api/v1/admin/dispatches/{dispatch_id}/retry`
- **Current Implementation Status:** Absent. `AdminDispatchPage.tsx:94-102` performs UUID-only lookup and notices global queue listing, manual reassignment, cancellation, and retry actions are unavailable.
- **Expected Behavior:** Paginated `{ items, total, limit, offset }` dispatch queue filterable by `status`, `driver_profile_id`, `created_from`/`created_to`; optional Admin manual retry/reassign with reason + `AdminAuditLog`.
- **Frontend Dependency:** `AdminDispatchPage.tsx:94-102`, `AdminDashboardPage.tsx`, Stitch `admin_dispatch_monitoring/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (optional audit target `"dispatch"` in `AdminAuditLog`).
- **Security & Authorization Requirements:** `require_admin`; reassign/cancel must enforce atomic lock, validate target driver online/approved/eligible, and record `AdminAuditLog` reason (`5–500` chars).
- **Dependencies:** `API-018`, `API-045`, `API-046`
- **Required Automated Tests:** Queue filtering, pagination, manual retry/reassign eligibility guards + audit log.
- **Recommended Implementation Approach:** Implement `GET /api/v1/admin/dispatches` first; add `/retry` and `/reassign` with strict `FOR UPDATE` guards.

#### `API-043` — Global Admin Payments & Refunds Lists (`GET /api/v1/admin/payments`, `GET /api/v1/admin/refunds`)
- **Module and Feature:** Admin / Payment & Refund Management
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/payments`, `GET /api/v1/admin/refunds`
- **Current Implementation Status:** Absent. `AdminPaymentsPage.tsx:123-130` relies strictly on Trip UUID or Refund UUID lookup.
- **Expected Behavior:** Paginated `{ items, total, limit, offset }` lists of payments (filterable by `status`, `method`, `provider`, `passenger_id`, `trip_id`, date range) and refunds (filterable by `status`, `manual_review_required`, `payment_id`, date range).
- **Frontend Dependency:** `AdminPaymentsPage.tsx:123-130`, Stitch `admin_payment_management/code.html`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (`payments` and `refunds` already indexed).
- **Security & Authorization Requirements:** `require_admin`; never expose raw gateway secrets or sensitive card/UPI payloads.
- **Dependencies:** `API-046`
- **Required Automated Tests:** Status/method/manual-review filters, pagination envelope, RBAC `403`.
- **Recommended Implementation Approach:** Add both list endpoints on `admin_payment_router` returning `AdminPaymentPage` and `AdminRefundPage`.

#### `API-044` — Admin Platform Analytics & Queue Summary Endpoint (`GET /api/v1/admin/analytics/summary`)
- **Module and Feature:** Admin / Dashboard & Driver Queue KPIs
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/admin/analytics/summary` (and `GET /api/v1/admin/drivers/summary`)
- **Current Implementation Status:** `AdminDashboardPage.tsx` makes 7 separate API calls and displays `"Live Ride, Trip & Passenger Volume Metrics Unavailable"`. `AdminDriversPage.tsx` shows only `Total matching` instead of 4 Stitch KPI cards (`Total Registered`, `Pending Approvals`, `Online`, `On Trip`).
- **Expected Behavior:** Single lightweight summary endpoint returning counts/aggregates for passengers, drivers (by approval/availability status), vehicles (by verification status), active/completed rides & trips, pending payouts (count + total paise), open discrepancies, and revenue volume (`24h`/`7d`/`30d` lookback).
- **Frontend Dependency:** `AdminDashboardPage.tsx`, `AdminDriversPage.tsx`, Stitch `admin_dashboard`, `admin_driver_management`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** None (SQL `COUNT(*)` / `SUM(...)` aggregate queries).
- **Security & Authorization Requirements:** `require_admin`.
- **Dependencies:** None.
- **Required Automated Tests:** Accurate totals matching seeded counts across time windows, RBAC `403`.
- **Recommended Implementation Approach:** Add read-only `GET /api/v1/admin/analytics/summary?lookback_hours=24` using `FILTER (WHERE ...)` SQL aggregations.

#### `API-045` — Audit Logs Date-Range Filters & Expanded Action Coverage
- **Module and Feature:** Admin / Audit Logs
- **Existing or Missing Endpoint:** Incomplete: `GET /api/v1/admin/audit-logs`, `GET /api/v1/admin/reconciliation/audit-logs`
- **Current Implementation Status:** Neither endpoint supports `created_from` / `created_to` date-range parameters; `AdminAuditLog` also has FK/model framing tailored to `driver_profile_id`/`vehicle_id` rather than general passenger/dispatch/trip actions, and `/admin/reconciliation/audit-logs` returns a flat array.
- **Expected Behavior:** Both endpoints support `created_from` and `created_to` (ISO-8601 UTC datetimes) and consistent pagination envelopes; all Admin actions (passenger suspend/activate, dispatch override, financial mutations) are audited.
- **Frontend Dependency:** `AdminAuditLogsPage.tsx`, Stitch `admin_audit_logs/code.html`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** Optional nullable `target_user_id` / `target_entity_id` on `admin_audit_logs` (or keep polymorphic `target_type` + `target_id` string).
- **Security & Authorization Requirements:** `require_admin`; audit logs remain strictly append-only (`GET` only).
- **Dependencies:** `API-007`, `API-033`, `API-042`, `API-046`
- **Required Automated Tests:** Date-range filtering precision, new action categories persisted, RBAC `403`.
- **Recommended Implementation Approach:** Add `created_from`/`created_to` filters to both endpoints + widen `AdminAuditLog` metadata support if passenger/dispatch actions are added.

#### `API-046` — Unified Paginated Response Envelope Standard (`Page[T]`)
- **Module and Feature:** Cross-Cutting API Contracts / Admin & Driver Lists
- **Existing or Missing Endpoint:** All 7 flat-array list endpoints (`API-034`) + `GET /api/v1/notifications/preferences`
- **Current Implementation Status:** Mix of `{ items, total, limit, offset }` envelopes and raw `list[...]` arrays causes frontend pagination heuristics (`items.length === PAGE_SIZE`) and empty next-page dead-ends.
- **Expected Behavior:** All paginated list endpoints return `{ items, total, limit, offset }` (and enforce `limit` 1..100, `offset >= 0` in FastAPI `Query`).
- **Frontend Dependency:** `AdminPayoutsPage`, `AdminReconciliationPage`, `AdminDiscrepanciesPage`, `AdminAuditLogsPage`, `DriverTripHistoryPage`, `DriverEarningsPage`, `DriverPayoutsPage`
- **Severity and Priority:** **Medium / P2**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Prevent DoS via huge `limit` query params (`Query(ge=1, le=100)`).
- **Dependencies:** `Decision #7`
- **Required Automated Tests:** Update/verify contract tests asserting `total`, `items`, `limit`, `offset`, and `422` on out-of-range pagination params.
- **Recommended Implementation Approach:** Introduce a shared Pydantic `PaginatedResponse[T]` generic schema for all new list endpoints and migrate the 7 legacy flat-array endpoints with coordinated frontend updates.

---

### Module 11: Security and Authorization

#### `API-047` — API Rate Limiting & Brute-Force Protection
- **Module and Feature:** Security / Traffic & Auth Hardening
- **Existing or Missing Endpoint:** Missing across all endpoints (`app/main.py`, `auth/router.py`, `tracking/router.py`, `payments/router.py`)
- **Current Implementation Status:** Zero rate limiting exists anywhere in the backend. Attackers can brute-force `/auth/login`, spam `/auth/register`, flood `/ws/tickets` or `/fares/estimate`, or flood `/webhooks/razorpay`.
- **Expected Behavior:** Redis-backed sliding-window or token-bucket rate limiter enforced on sensitive routes (e.g., `/auth/login` per IP + email, `/auth/register`, `/auth/forgot-password`, `/auth/refresh`, `/ws/tickets`, `/fares/estimate`, `/webhooks/razorpay`), returning HTTP `429 Too Many Requests` + `Retry-After`.
- **Frontend Dependency:** `api/client.ts` (handles non-401 HTTP errors cleanly; UI alerts display error detail)
- **Severity and Priority:** **Critical / P0 (Pre-launch)**
- **Database/Model Changes Required:** None (uses existing Redis instance).
- **Security & Authorization Requirements:** Fail-safe behavior when Redis is unavailable (configurable fail-open vs fail-closed per endpoint sensitivity); key by trusted client IP (`ProxyHeaders` / `X-Forwarded-For` from trusted proxies only) + normalized email for login.
- **Dependencies:** `API-049` (trusted proxy handling so spoofed `X-Forwarded-For` cannot bypass rate limits)
- **Required Automated Tests:** Exceeding threshold returns `429` with `Retry-After`, separate buckets don't collide, reset after window expires.
- **Recommended Implementation Approach:** Implement an async Redis-backed FastAPI dependency (`RateLimiter(max_requests, window_seconds, key_fn)`) using atomic Lua/INCR+EXPIRE scripts; keep limits disabled/generous under `APP_ENV=testing` unless explicitly testing rate limiting.

#### `API-048` — Security Response Headers Middleware
- **Module and Feature:** Security / HTTP Hardening
- **Existing or Missing Endpoint:** Middleware in `app/main.py`
- **Current Implementation Status:** Only `CORSMiddleware` is registered. Missing `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Strict-Transport-Security` (HSTS in prod/staging HTTPS), and API `Cache-Control: no-store` on sensitive auth/payment responses.
- **Expected Behavior:** Every API response includes hardened security headers; `/docs` and `/redoc` disabled when `APP_ENV == "production"` (`DEBUG=False`).
- **Frontend Dependency:** All frontend API calls (transparent enhancement)
- **Severity and Priority:** **Medium / P1 (Pre-launch)**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Do not disable Swagger/OpenAPI blindly in development; disable `/docs`, `/redoc`, `/openapi.json` automatically when `APP_ENV == "production"` and `DEBUG == False`.
- **Dependencies:** None.
- **Required Automated Tests:** Response header assertions on `/api/v1/health`, `/api/v1/auth/login`; `/docs` returns `404` when `APP_ENV="production"`.
- **Recommended Implementation Approach:** Add lightweight `SecurityHeadersMiddleware` in `app/main.py` and gate `docs_url`/`redoc_url`/`openapi_url` on `settings.DEBUG or settings.APP_ENV == "development"`.

#### `API-049` — Deployment Hardening: `ALLOWED_ORIGINS` Prod Guard, `TrustedHostMiddleware` & Structured JSON Logging + Correlation ID
- **Module and Feature:** Security & Observability / Production Readiness
- **Existing or Missing Endpoint:** `app/core/config.py`, `app/core/logging.py`, `app/main.py`
- **Current Implementation Status:**
  - `ALLOWED_ORIGINS` defaults to `""` (`[]`) without rejecting empty `ALLOWED_ORIGINS` in prod/staging (which would block browser access if misconfigured).
  - No `TrustedHostMiddleware` (`ALLOWED_HOSTS`) to prevent Host header poisoning.
  - `app/core/logging.py` uses basic stdlib formatting without request correlation IDs or JSON formatting.
- **Expected Behavior:** Validate non-empty explicit `ALLOWED_ORIGINS` and `ALLOWED_HOSTS` in `production`/`staging`; attach `X-Request-ID` correlation middleware and JSON-structured logging (redacting auth headers/tokens/secrets).
- **Frontend Dependency:** Production CORS & distributed debugging
- **Severity and Priority:** **Medium / P1 (Pre-launch)**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Never log `Authorization`, cookies, passwords, or refresh tokens; propagate `X-Request-ID` safely (alphanumeric sanitized).
- **Dependencies:** `API-047` (trusted proxy IP extraction)
- **Required Automated Tests:** `Settings` validation rejects invalid `ALLOWED_HOSTS` / missing prod `ALLOWED_ORIGINS` (preserve existing M12 CORS test behavior), `X-Request-ID` echoed on responses.
- **Recommended Implementation Approach:** Add `X-Request-ID` middleware + optional JSON log formatter (`LOG_FORMAT=json` in prod) + `TrustedHostMiddleware` driven by `ALLOWED_HOSTS`.

#### `API-050` — Admin Account Management & Multi-Role / Granular Permission Guard
- **Module and Feature:** Security / Admin RBAC
- **Existing or Missing Endpoint:** Existing CLI `backend/scripts/create_admin.py` + `require_admin`
- **Current Implementation Status:** Single coarse `UserRole.ADMIN` boolean/enum check (`require_admin`). No super-admin vs ops-support vs finance-admin scoping, and no audit event when a CLI `bootstrap_admin` creates/promotes an admin.
- **Expected Behavior:** Keep `require_admin` as baseline; optionally record CLI admin provisioning in `AdminAuditLog` and clarify whether granular sub-roles (Finance Admin vs Ops Reviewer) are needed beyond current separation-of-duties checks (`creator != resolver`).
- **Frontend Dependency:** `AdminProfilePage.tsx:95-100`
- **Severity and Priority:** **Low / P3**
- **Database/Model Changes Required:** Only if granular admin sub-roles/permissions table is desired (`Decision #10`).
- **Security & Authorization Requirements:** Never expose public admin creation endpoints; keep CLI provisioning only.
- **Dependencies:** `Decision #10`
- **Required Automated Tests:** Existing separation-of-duties `403` tests + CLI audit test if added.
- **Recommended Implementation Approach:** Keep single `admin` role + existing separation-of-duties enforcement for M14 unless multi-team RBAC is explicitly required (`Decision #10`).

---

### Module 12: External Integrations

#### `API-051` — Real Email Provider Integration Verification (`HttpEmailProvider` / Concrete Provider)
- **Module and Feature:** External Integrations / Transactional Email
- **Existing or Missing Endpoint:** `app/modules/notifications/email_provider.py` + `email_worker.py`
- **Current Implementation Status:** `FakeEmailProvider` works in dev/test; `HttpEmailProvider` only implements a generic webhook-style POST contract (`{"from", "to", "subject", "text", "metadata"}`) which does **not** directly match Resend (`html`/`text`), SendGrid (`personalizations`), AWS SES, or SMTP without an adapter.
- **Expected Behavior:** Production-ready email provider adapter(s) configured via `.env` (e.g. SMTP or Resend/SendGrid/SES API) plus automated delivery verification in staging/production when M14 email gate is opened.
- **Frontend Dependency:** All email notifications (`AdminNotificationsPage.tsx`, password reset, receipts)
- **Severity and Priority:** **Critical / P0 (M14 Goal)**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Keep M14 safety gate (`NOTIFICATION_EMAIL_ALLOW_REAL_SENDING=False` in dev/test); sanitize HTML/text content; verify provider TLS and error classification (`SENT` vs `FAILED` retryable vs `FAILED` permanent vs `UNCERTAIN`).
- **Dependencies:** `API-036`, `Decision #8`
- **Required Automated Tests:** Unit tests with mocked provider HTTP responses/SMTP server + E2E safety-gate assertion proving zero real emails sent in `APP_ENV=testing`.
- **Recommended Implementation Approach:** Implement concrete `SmtpEmailProvider` and/or `ResendEmailProvider` in `email_provider.py` selectable via `NOTIFICATION_EMAIL_PROVIDER`.

#### `API-052` — Razorpay Live Sandbox Integration & Webhook Replay Verification
- **Module and Feature:** External Integrations / Payments & Refunds
- **Existing or Missing Endpoint:** `app/modules/payments/gateway.py` (`RazorpayGatewayAdapter`), `POST /api/v1/webhooks/razorpay`
- **Current Implementation Status:** Implemented using `httpx` against Razorpay v1 REST APIs and HMAC-SHA256 verification, **but only exercised against `FakePaymentGatewayAdapter` and mocked transports in pytest** — never verified end-to-end against Razorpay Test/Sandbox keys or ngrok webhook delivery.
- **Expected Behavior:** Verified checkout order creation, Checkout signature verification (`/payments/verify`), real refund creation, and signed webhook processing against Razorpay Sandbox keys in `staging` before prod launch.
- **Frontend Dependency:** `PaymentsPage.tsx` (checkout button wiring), `AdminPaymentsPage.tsx`
- **Severity and Priority:** **Critical / P0 (Pre-launch)**
- **Database/Model Changes Required:** None.
- **Security & Authorization Requirements:** Store `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` strictly in secrets/env; verify raw-body HMAC signature; preserve `PAYMENT_FAKE_GATEWAY_ENABLED=False` in staging/prod.
- **Dependencies:** `API-031` (RazorpayX payouts if using Razorpay ecosystem)
- **Required Automated Tests:** Keep mocked adapter unit tests + run manual staging sandbox checklist before production go-live.
- **Recommended Implementation Approach:** Verify `RazorpayGatewayAdapter` error mapping and webhook payloads against Razorpay Test Mode during M14 staging verification.

#### `API-053` — Finalize Provisional Financial & Operational Policy Configuration
- **Module and Feature:** External Integrations & Configuration / Business Rules
- **Existing or Missing Endpoint:** `app/core/config.py` (`FARE_CANCEL_GRACE_SECONDS`, `FARE_*_CANCEL_FEE_PAISE`, `DRIVER_COMMISSION_BPS`, `PAYOUT_MIN_AMOUNT_PAISE`, `PAYOUT_MAX_CASH_DEFICIT_PAISE`, `RAZORPAY_BASE_URL`, `PAYOUT_PROVIDER`)
- **Current Implementation Status:** Multiple monetary defaults in `app/core/config.py` are explicitly commented `PROVISIONAL / UNAPPROVED DEFAULTS`.
- **Expected Behavior:** Product/finance sign-off on exact commission basis points, cancellation grace seconds/fees, minimum payout threshold, and cash deficit cap, configured via environment/policy table before launch.
- **Frontend Dependency:** `FareQuoteCard.tsx`, `DriverEarningsPage.tsx`, `DriverPayoutsPage.tsx`, `TripDetailsPage.tsx`
- **Severity and Priority:** **High / P1 (Pre-launch)**
- **Database/Model Changes Required:** None if env-configured (unless dynamic admin-editable pricing table is desired later).
- **Security & Authorization Requirements:** Reject invalid negative or >100% commission settings via `Settings` validator.
- **Dependencies:** `Decision #11`
- **Required Automated Tests:** Boundary tests on finalized config values.
- **Recommended Implementation Approach:** Confirm values in `Decision #11` and document production `.env.production.example`.

#### `API-054` — Maps, Geocoding / Place Autocomplete & Road-Distance Routing Integration
- **Module and Feature:** External Integrations / Maps & Location (`app/modules/locations`, `app/modules/pricing`, `app/modules/fares`)
- **Existing or Missing Endpoint:** Missing: `GET /api/v1/locations/autocomplete`, `GET /api/v1/locations/geocode`, `GET /api/v1/locations/reverse`, `POST /api/v1/locations/route-preview`; placeholders `app/modules/locations/*` and `app/modules/pricing/*` are unmounted.
- **Current Implementation Status:** No maps/geocoding/routing provider exists. `BookRidePage.tsx` uses 6 hardcoded Bengaluru coordinates (`BENGALURU_LOCATION_PRESETS`) + schematic preview map (`CoordinatePickerMap.tsx`); `FareService` estimates fare using straight-line Haversine * `1.0` (`straight_line_haversine`) rather than actual road distance/traffic duration.
- **Expected Behavior:** Backend-proxied (cached/rate-limited) places autocomplete, reverse geocoding, and route polyline/distance/duration preview so `FareService` and frontend maps use real road distances and arbitrary addresses.
- **Frontend Dependency:** `BookRidePage.tsx`, `PassengerHomePage.tsx`, `CoordinatePickerMap.tsx`, `ActiveTripTrackingPage.tsx`, Stitch `book_a_ride`, `fare_estimate`, `active_trip_tracking`
- **Severity and Priority:** **High / P1**
- **Database/Model Changes Required:** None (Redis caching for geocode/route responses recommended to minimize external API cost).
- **Security & Authorization Requirements:** Keep third-party map/routing API keys strictly server-side (never expose unrestricted keys in frontend `.env` if billing-sensitive); require `get_current_user` + rate limiting (`API-047`) on proxy endpoints.
- **Dependencies:** `Decision #12` (Google Maps / Mapbox / OpenRouteService / OSRM+Nominatim), `API-047`, `API-024`
- **Required Automated Tests:** Mocked provider adapter tests (autocomplete, reverse geocode, route fallback to Haversine if external provider times out), caching tests, rate-limit tests.
- **Recommended Implementation Approach:** Populate the existing placeholder `app/modules/locations/` module with a `RoutingAndGeocodingProvider` protocol (`FakeLocationProvider` for dev/test + OSRM/Mapbox/Google adapter) with Redis caching and automatic Haversine fallback.

---

## 4. Frontend-to-Backend & Stitch Dependency Mapping

| App / Screen | Frontend Workaround / Notice Today | Gap ID(s) |
|---|---|---|
| `LoginPage`, `AdminLoginPage` | Notice: self-service password reset unsupported | `API-001`, `API-047` |
| `RegisterPage` | 2-step auth register + profile creation; no email verification | `API-004`, `API-005`, `API-047` |
| `PassengerLayout`, `PassengerHomePage` | `"Active Trip"` nav item disabled; dashboard checks `status=requested` only | `API-020`, `API-024` |
| `BookRidePage`, `CoordinatePickerMap` | 6 hardcoded Bengaluru presets + non-tile schematic map + Haversine fare | `API-054`, `API-024` |
| `ActiveTripTrackingPage` | Shows raw `driver_profile_id` UUID; extra `GET /rides/{id}` call; no ETA/vehicle/name | `API-024`, `API-039`, `API-054` |
| `RideHistoryPage` | Client-side search on loaded page only; no fare column | `API-008` |
| `PaymentsPage` | Notice: no `GET /payments`; resolves completed rides N+1; checkout not wired; no wallet | `API-025`, `API-027`, `API-009`, `API-028`, `API-052` |
| `RefundStatusPage` | Notice: no `GET /refunds`; read-only refund lookup by ID | `API-026`, `API-027`, `API-029` |
| `PassengerProfilePage` | Notice: password change & wallet unavailable | `API-002`, `API-009` |
| `DriverLayout` | 4 sidebar items disabled (`Availability`, `Ride Offers`, `Active Trip`, `Notifications`) | `API-016`, `API-021`, `API-037` |
| `DriverDashboardPage`, `useDriverOffers` | Polls notifications -> N+1 `GET /dispatch/{id}`; no route/fare/expiry; `"Dismiss (Local Only)"`; cumulative earnings only | `API-016`, `API-017`, `API-018`, `API-019`, `API-013` |
| `DriverActiveTripPage` | Notice: `TripRead` lacks pickup/dropoff addresses & passenger contact | `API-024`, `API-039` |
| `DriverTripHistoryPage` | Ledger workaround misses zero-earning/cancelled trips; guesses pagination | `API-022`, `API-034`, `API-046` |
| `DriverEarningsPage`, `DriverPayoutsPage` | Flat-array pagination heuristic; masked account only; real payout stubbed | `API-031`, `API-034`, `API-046` |
| `DriverProfilePage`, `DriverOnboardingPage`, `VehicleManagementPage` | No password change; text-only KYC/vehicle fields (no file upload) | `API-002`, `API-010`, `API-014` |
| `AdminDashboardPage` | 7 calls; notice: ride/trip/passenger volume KPIs unavailable | `API-040`, `API-041`, `API-044` |
| `AdminDriversPage`, `AdminDriverDetailPage` | Single total badge; notices: KYC document previews & payout-method read unavailable | `API-010`, `API-011`, `API-012`, `API-044` |
| `AdminVehicleDetailPage` | Notice: vehicle document uploads unsupported | `API-014` |
| `AdminPayoutsPage`, `AdminReconciliationPage`, `AdminDiscrepanciesPage` | Queue-only payouts (no history); flat-array pagination; prod payout stubbed; missing financial audit log coverage | `API-031`, `API-032`, `API-033`, `API-034`, `API-046` |
| `AdminNotificationsPage` | `FakeEmailProvider` / real sending gated; no SMS/Push; worker CLI-only | `API-035`, `API-036`, `API-037`, `API-038`, `API-051` |
| `AdminAuditLogsPage` | Separated tabs, no date-range filters, Financial tab flat-array | `API-033`, `API-045`, `API-046` |
| `AdminDispatchPage`, `AdminRidesPage`, `AdminPaymentsPage` | UUID lookup only + scope notices for missing global lists / addresses / mutations | `API-040`, `API-041`, `API-042`, `API-043` |
| `AdminPassengersPage` | Capability notice: `GET /admin/passengers` missing (0 calls) | `API-006`, `API-007` |
| `AdminProfilePage` | Notice: `PATCH /users/me`, password change, role mgmt unavailable | `API-002`, `API-003`, `API-050` |

---

## 5. Security & Infrastructure Gaps Consolidated

1. **Zero Rate Limiting (`API-047`):** Exposed auth, WS ticket, fare, and webhook endpoints lack Redis throttling.
2. **Missing HTTP Security Headers & Prod Docs Gate (`API-048`):** No `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `HSTS`, or automatic `/docs` hiding when `APP_ENV=production`.
3. **Missing `TrustedHostMiddleware`, Proxy IP Trust & Empty `ALLOWED_ORIGINS` Prod Check (`API-049`):** `ALLOWED_ORIGINS` can accidentally remain `""` in prod/staging; `app/core/logging.py` lacks structured JSON + `X-Request-ID` correlation.
4. **Incomplete Financial Audit Coverage (`API-033`):** Payout approvals/cancellations/reconciliation, method verification, refunds, and ledger adjustments do not log to `FinancialAuditLog` / `AdminAuditLog`.
5. **Account Recovery & Verification (`API-001`, `API-002`, `API-004`):** No password reset, password change, or email verification flow.
6. **KYC Document Security (`API-010`, `API-014`):** Upcoming file uploads require strict MIME/size checks and private authenticated storage (no public static directory).

---

## 6. Dependency Analysis & Proposed M14 Implementation Order

### Critical Dependency Graph
- `API-049` (Trusted Proxy) → `API-047` (Rate Limiting) → `API-001` / `API-002` / `API-004` (Auth recovery/verification)
- `API-036` / `API-051` (Real Email Provider) → `API-001` (Password Reset) & `API-004` (Email Verification) & `API-035` (Background Workers)
- `API-046` (Pagination Envelope) → `API-006`, `API-012`, `API-022`, `API-023`, `API-025`, `API-026`, `API-032`, `API-040`–`API-043`
- `API-024` (Enriched `TripRead` + `FareQuote` link) → `API-018` (`DispatchRead`), `API-020`/`API-021` (Active Trip), `API-022`/`API-023` (Trip History), `API-041` (Admin Trips)
- `API-018` (`DispatchRead` + TTL) → `API-016` (Driver Offers List) → `API-017` (Driver Reject/Re-match) → `API-019` (Offer Expiry Worker)
- `API-010` (Media/Storage layer) → `API-014` (Vehicle Documents)
- `API-031` (Real Payout Provider) → Staging/Prod Payout Approval (`POST /admin/payouts/{id}/approve`)

### Recommended M14 Sub-Milestones

| Phase | Target Scope | Gap IDs | Purpose |
|---|---|---|---|
| **M14A** | **Security, Hardening & Shared Pagination Foundation** | `API-047`, `API-048`, `API-049`, `API-046` (helper) | Add Redis rate limiting, security headers, prod `ALLOWED_ORIGINS`/`TrustedHost` guards, `X-Request-ID` JSON logging, and shared `PaginatedResponse[T]`. |
| **M14B** | **External Communication & Live Worker Runtime** | `API-036`, `API-051`, `API-035`, `API-001`, `API-002`, `API-004`, `API-003` | Implement real Email provider adapter + M14 staging unlock, password reset/change, email verification, `PATCH /users/me`, and Docker worker supervisor. |
| **M14C** | **Core Ride, Dispatch & Trip Participant APIs** | `API-024`, `API-018`, `API-016`, `API-017`, `API-019`, `API-020`, `API-021`, `API-022`, `API-023`, `API-008`, `API-054` | Enrich `TripRead`/`DispatchRead`, add active-trip & trip-history endpoints, driver offer list + server-side decline + expiry cascade, and `locations` geocoding/routing proxy. |
| **M14D** | **Payments, Refunds, RazorpayX Payouts & Audit Completeness** | `API-031`, `API-052`, `API-053`, `API-025`, `API-026`, `API-028`, `API-029`, `API-032`, `API-033`, `API-034`, `API-011`, `API-012` | Integrate real payout gateway, finalize provisional financial defaults, add passenger payment/refund lists, wire cancellation-fee settlement, close financial audit-log gaps, standardize envelopes. |
| **M14E** | **Admin Operations, Analytics, Passenger Governance & KYC Documents** | `API-006`, `API-007`, `API-040`, `API-041`, `API-042`, `API-043`, `API-044`, `API-045`, `API-010`, `API-014` | Add `/admin/passengers` + suspend/activate, global `/admin/rides`, `/trips`, `/dispatches`, `/payments`, `/refunds`, `/analytics/summary`, audit date filters, and Driver/Vehicle KYC document upload + review. |
| **M14F** | **Full-Stack M14 Frontend Wiring, Staging Sandbox & Go-Live Verification** | All wired UI + `API-039`, `API-013` (if approved) | Connect newly implemented endpoints in React, run full pytest (`rideflow_test`) + Vitest + staging Razorpay/Email sandbox tests. |

---

## 7. Items Requiring Developer Decisions Before Coding

1. **Decision #1 (`API-003`):** Should `users` gain a `full_name` column + `PATCH /api/v1/users/me`, or should Admin remain email-only?
2. **Decision #2 (`API-009`):** Is a Passenger Wallet / Stored Payment Methods feature required in M14 or deferred post-MVP?
3. **Decision #3 (`API-010`, `API-014`):** Which storage backend should host Driver/Vehicle KYC documents — local private volume (`LocalMediaStorage`) or S3-compatible storage (AWS S3 / Cloudflare R2 / MinIO)?
4. **Decision #4 (`API-027`):** Should refunds remain strictly Admin-initiated (`POST /payments/{id}/refunds`), or should Passengers have a `refund-disputes` request endpoint?
5. **Decision #5 (`API-028`, `API-053`):** Confirm final production monetary values for all `PROVISIONAL` settings (`DRIVER_COMMISSION_BPS`, cancellation fees/grace seconds, `PAYOUT_MIN_AMOUNT_PAISE`, `PAYOUT_MAX_CASH_DEFICIT_PAISE`) and cancellation-charge collection flow.
6. **Decision #6 (`API-031`):** Which payout provider should `payout_gateway.py` integrate in M14 (RazorpayX Payouts API vs Cashfree / manual bank batch)?
7. **Decision #7 (`API-034`, `API-046`):** For the 7 existing flat-array endpoints, migrate directly to `{ items, total, limit, offset }` (updating existing frontend/test consumers in sync) or introduce a version/query toggle to stay backwards-compatible?
8. **Decision #8 (`API-036`, `API-051`):** Which transactional email service will M14 use in staging/production (Resend, SendGrid, AWS SES, SMTP relay, or custom HTTP relay matching `HttpEmailProvider`)?
9. **Decision #9 (`API-037`):** Are SMS (OTP/ride alerts) and Mobile Push (FCM/APNs) deferred to M15, keeping M14 focused on `in_app` + `email`?
10. **Decision #10 (`API-050`):** Is the single `admin` role + separation-of-duties (`creator != resolver`) sufficient for M14, or are granular sub-roles (Finance vs Ops) needed now?
11. **Decision #11 (`API-039`, `API-013`):** Include in-trip masked phone / chat and `driver_availability_sessions` online-hours tracking in M14 or defer?
12. **Decision #12 (`API-054`):** Which maps/geocoding/routing provider should power `app/modules/locations/` (OSRM + Nominatim, Mapbox, Google Maps Routes/Places, or keep Leaflet + Haversine)?

---

## 8. M14C.6 Low-Severity Findings Log

Recorded during M14C.6 final integration verification:

1. **`F-M14C6-L01` (Stale offer copy in `DriverDashboardPage.tsx`):** Static info notice referenced old notification-based discovery without route/fare details. *(Remediated in M14C.6.1).*
2. **`F-M14C6-L02` (Offer WS invalidation):** `useNotificationWs` does not invalidate `["driver", "offers"]` on `dispatch.offer_created`, so offer discovery relies on 8s/15s polling.
3. **`F-M14C6-L03` (Passenger trip history UI):** `usePassengerTripsQuery` (`GET /api/v1/trips`) is implemented but not yet wired to a passenger trip history page (`RideHistoryPage` queries `GET /api/v1/rides`).
4. **`F-M14C6-L04` (`fare_quote_id` on `GET /rides` & `GET /rides/{id}`):** `RideRequestRead` returns `fare_quote_id: null` on list/detail ride endpoints because only `POST /rides` and `GET /rides/active` join `FareQuote`.
5. **`F-M14C6-L05` (TypeScript union precision & `created` filter):** Hydrated nullable fields use optional `?: ... | null`, `ride_type`/`vehicle_type` use `string | null` in `driver.ts`/`passenger.ts`, and `DriverTripHistoryPage` `STATUS_OPTIONS` omitted `"created"` *(added in M14C.6.1)*.
