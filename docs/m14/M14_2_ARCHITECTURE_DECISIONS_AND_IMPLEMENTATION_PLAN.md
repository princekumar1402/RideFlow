# RideFlow M14.2 — Architecture Decisions & Implementation Plan

**Branch:** `main`  
**Latest Verified Commit:** `dbdc33d` (`Merge pull request #4 from princekumar1402/feat/m13-admin-frontend`)  
**Input Audit:** `docs/m14/M14_1_BACKEND_API_GAP_MASTER_TRACKER.md`  
**Status:** Architecture & Planning Only (No source code, schema, or migration changes made)

---

## 1. Executive Summary

This document validates the 54 API gaps identified in M14.1 (`API-001` through `API-054`), resolves router inventory discrepancies against the actual codebase (`backend/app/api/v1/router.py`), analyzes all 12 developer decisions without committing to paid external vendors or unapproved business pricing, refines the **M14A–M14F** execution roadmap, and provides an implementation-ready blueprint for **M14A (Security Hardening & Shared Pagination Foundation)**.

Key validation outcomes:
- **Exact Router Count Resolved:** `api/v1/router.py` mounts **18 `include_router(...)` sub-routers** sourced from **13 router modules** (**1** endpoint module `app/api/v1/endpoints/health.py` + **12** domain packages under `app/modules/`: `auth`, `users`, `drivers`, `vehicles`, `admin`, `rides`, `dispatch`, `trips`, `tracking`, `fares`, `payments` [5 mounts], `notifications` [2 mounts]), alongside `GET /` in `main.py` and **2** unmounted placeholder packages (`locations`, `pricing`). M14.1's Executive Summary text saying `"11 active domain routers"` followed by 13 names was a typo (`12` active domain modules + `health` = `13` modules, `18` mounted sub-routers).
- **Validated Issue Registry:** All `54` issue IDs (`API-001`–`API-054`) are unique and accounted for, with explicit de-duplication notes for overlapping items (`API-034`/`API-046`, `API-036`/`API-051`, `API-025`/`API-043`, `API-020`–`API-024`) and elevation of missing financial audit logging (`API-033`) to **P0 before live payouts** (`API-031`).
- **Ready for M14A:** M14A requires **zero developer billing/vendor decisions** and **zero Alembic migrations**, making it immediately safe to execute once approved.

---

## 2. M14.1 Validation & Clean Issue Registry

### 2.1 Ground-Truth Router Verification (`backend/app/api/v1/router.py`)
| # | Mount Call in `api/v1/router.py` | Source Module | Prefix under `/api/v1` |
|---|---|---|---|
| 1 | `health_router` | `app/api/v1/endpoints/health.py` | `/health` |
| 2 | `auth_router` | `app/modules/auth/router.py` | `/auth` |
| 3 | `users_router` | `app/modules/users/router.py` | `/users` |
| 4 | `drivers_router` | `app/modules/drivers/router.py` | `/drivers` |
| 5 | `vehicles_router` | `app/modules/vehicles/router.py` | `/drivers` |
| 6 | `admin_router` | `app/modules/admin/router.py` | `/admin` |
| 7 | `rides_router` | `app/modules/rides/router.py` | `/rides` |
| 8 | `dispatch_router` | `app/modules/dispatch/router.py` | `/dispatch` |
| 9 | `trips_router` | `app/modules/trips/router.py` | `/trips` |
| 10 | `tracking_router` | `app/modules/tracking/router.py` | `/ws` |
| 11 | `fares_router` | `app/modules/fares/router.py` | `/fares` |
| 12 | `payments_router` | `app/modules/payments/router.py` | `/trips` |
| 13 | `payment_webhooks_router` | `app/modules/payments/router.py` | `/webhooks` |
| 14 | `admin_payment_router` | `app/modules/payments/router.py` | `/admin` |
| 15 | `refunds_router` | `app/modules/payments/router.py` | `""` |
| 16 | `driver_earnings_router` | `app/modules/payments/router.py` | `/drivers` |
| 17 | `notifications_router` | `app/modules/notifications/router.py` | `/notifications` |
| 18 | `admin_notifications_router` | `app/modules/notifications/router.py` | `/admin/notifications` |

*(Unmounted placeholders: `app/modules/locations/router.py`, `app/modules/pricing/router.py`. Root route `GET /` lives in `app/main.py`.)*

### 2.2 Duplicate, Overlapping, Optional & Priority Adjustments
1. **Overlapping Issues (Conjointly Implemented):**
   - `API-034` & `API-046`: `API-046` defines the shared `PaginatedResponse[T]` contract and query bounds; `API-034` applies it specifically to the 7 legacy flat-array finance/audit endpoints (coordinated with frontend consumers).
   - `API-036` & `API-051`: `API-036` covers M14 email gate/worker activation; `API-051` covers the concrete external email provider adapter. Both belong together in **M14B**.
   - `API-025`/`API-026` & `API-043`: Passenger payment/refund list queries share repository query builders with Admin global payment/refund lists in **M14D** / **M14E**.
   - `API-020`–`API-023` & `API-041`: Passenger/Driver/Admin active-trip and trip-history endpoints all depend on shared enriched trip projections (`API-024`) in **M14C**.
2. **Priority Corrections:**
   - **`API-033` (Financial Audit Trail Coverage):** Re-classified from `High / P1` to **Critical / P0 (pre-live-payouts)** because payout approve/cancel/reconcile, payout method verification, refunds, and ledger adjustments currently lack `FinancialAuditLog` writes.
   - **`API-016` (Driver Offers Discovery Endpoint):** Clarified from `Critical / P1` to **High / P1** (current notification-backed discovery works in M12.4; `API-016` removes N+1 polling and enables direct sidebar routing).
3. **Optional / Deferrable Scope (10 items — implement only if approved):**
   - `API-005` (atomic signup — 2-step flow works), `API-009` (wallet/saved places), `API-013` (driver daily hours / `driver_availability_sessions`), `API-015` (driver vehicles pagination), `API-030` (invoice/receipt endpoint), `API-037` (SMS/Push channels), `API-038` (manual HTTP worker trigger), `API-039` (in-trip chat/masked relay), `API-050` (granular admin sub-roles).

### 2.3 Validated Priority Distribution Across All 54 Issues
- **Critical / P0 (5):** `API-031`, `API-033`, `API-036`, `API-047`, `API-051`, `API-052` *(6 items counting `API-033` elevation and paired `API-036`/`API-051`)*.
- **High / P1 (24):** `API-001`, `API-002`, `API-004` (pre-launch auth), `API-006`, `API-007`, `API-010`, `API-011`, `API-014`, `API-016`, `API-017`, `API-018`, `API-020`, `API-021`, `API-022`, `API-024`, `API-025`, `API-032`, `API-035`, `API-040`, `API-041`, `API-042`, `API-043`, `API-048`, `API-049`, `API-053`, `API-054`.
- **Medium / P2 (13):** `API-003`, `API-008`, `API-012`, `API-019`, `API-023`, `API-026`, `API-027`, `API-028`, `API-034`, `API-037`, `API-039`, `API-044`, `API-045`, `API-046`.
- **Low / P3 / Optional (9):** `API-005`, `API-009`, `API-013`, `API-015`, `API-029`, `API-030`, `API-038`, `API-050` (+ `API-019` can flex P1/P2).

*(Every single ID `API-001`..`API-054` is uniquely verified with zero gaps.)*

---

## 3. Architecture Decision Matrix (12 Developer Decisions)

> [!IMPORTANT]
> No paid external services, vendor contracts, or business pricing rules are selected automatically below. Every decision highlights a technical default recommendation alongside items explicitly requiring project-owner approval.

| # | Decision & Gap IDs | Available Options | Comparison (Cost / Complexity / Security / Maintenance) | Frontend & Backend Impact | Recommended Default & Approval Status |
|---|---|---|---|---|---|
| **1** | **User `full_name` & `PATCH /users/me`** (`API-003`) | **A:** Add nullable `full_name` on `users` + `PATCH /users/me` (`full_name` only; email read-only)<br>**B:** Allow `full_name` + email change (requires email re-verification)<br>**C:** Keep `users` auth-only (defer) | **A:** Free / Low / High (`role`/`is_active` locked) / Low<br>**B:** Free / Med / Med (token re-verify needed) / Med<br>**C:** Zero work; leaves Admin profile edit notice | Backend: 1 nullable column migration + schema/router; Frontend: wires `AdminProfilePage` form | **Recommend Option A** (`full_name` editable, email locked in M14). **Requires Approval.** |
| **2** | **Passenger Wallet & Saved Places** (`API-009`) | **A:** Defer both to M15<br>**B:** Add `saved_places` CRUD only; defer wallet<br>**C:** Build wallet ledger + top-up | **A:** $0 / None / High / Low<br>**B:** $0 / Low / High / Low<br>**C:** High compliance & reconciliation risk | Backend/Frontend: only adds routes if B or C picked; wallet touches `FinancialAuditLog` | **Recommend Option A** (or B if address presets UX needs saved places). **Requires Approval.** |
| **3** | **KYC Document Storage Backend** (`API-010`, `API-014`) | **A:** `MediaStorage` protocol: `LocalPrivateStorage` (dev/single-node) + `S3CompatibleStorage` (S3/R2/MinIO in prod)<br>**B:** Local disk only<br>**C:** Direct AWS S3 SDK only | **A:** Free in dev, S3 pay-as-you-go in prod / Med / High (private auth download, MIME/size validation) / Low<br>**B:** Free / Low / Poor durability on containers<br>**C:** Requires cloud account in dev | Backend: `driver_documents` & `vehicle_documents` migrations + upload/review routes; Frontend: removes unsupported notices on onboarding/detail | **Recommend Option A** (`LocalPrivateStorage` default, S3 adapter pluggable via env; no paid S3 configured until prod). **Requires Approval.** |
| **4** | **Passenger Refund Policy** (`API-027`) | **A:** Keep refunds strictly Admin-initiated (`POST /payments/{id}/refunds`)<br>**B:** Add Passenger `refund-disputes` request queue (`REQUESTED` -> Admin approves/rejects) | **A:** $0 / Zero / Highest (zero unauthorized refund risk) / Low<br>**B:** $0 / Med / High (two-step approval) / Med | Backend: B adds dispute table/status + endpoints; Frontend: A keeps `RefundStatusPage` read-only, B enables Stitch dispute form | **Recommend Option A** for M14 launch safety (or B in M14E if user dispute workflow is desired). **Requires Approval.** |
| **5** | **Provisional Monetary Defaults & Cancellation Settlement** (`API-028`, `API-053`) | **A:** Project owner signs off exact `DRIVER_COMMISSION_BPS`, grace seconds, cancel fees, payout min/deficit cap + add `POST /trips/{id}/cancellation-charge/pay` & admin `/waive`<br>**B:** Keep existing provisional numbers only for dev/test and block prod until signed off | **A/B:** Financial & legal policy decision — agent must **not** invent production rates | Backend: `.env` / `Settings` validation + cancel-charge payment/waive routes; Frontend: shows real pending charge settlement | **Blocked on Owner Sign-Off** (retain `PROVISIONAL` guard in non-dev until owner sets exact INR values). **Requires Owner Decision.** |
| **6** | **Live Payout Provider** (`API-031`) | **A:** RazorpayX Payouts API (`RazorpayXPayoutGatewayAdapter`, matches existing Razorpay checkout + webhook stack)<br>**B:** Manual admin bank-transfer batch export + manual `/reconcile` settlement<br>**C:** Other provider (Cashfree/Stripe) | **A:** Transaction fees (paid RazorpayX account) / Med / High (`provider_fund_account_token`, webhook parity) / Low<br>**B:** Free / Low / Med (manual ops error risk) / High ops work<br>**C:** Adds second vendor SDK | Backend: `payout_gateway.py` + `PayoutMethodCreateRequest` fund-account tokenization; Frontend: `DriverPayoutsPage` method form | **Recommend Option A (if using Razorpay ecosystem) or Option B as zero-cost staging fallback** — do not activate live payouts without credentials. **Requires Owner Approval.** |
| **7** | **Standardizing 7 Flat-Array Endpoints** (`API-034`, `API-046`) | **A:** Clean coordinated cutover to `PaginatedResponse[T]` (`{ items, total, limit, offset }`) updating all 7 backend routes, tests & 7 frontend pages together<br>**B:** Add opt-in query flag `?paginated=true` / v2 route first | **A:** $0 / Med / Clean / High long-term (single contract)<br>**B:** $0 / Low / Tech debt maintaining two schemas | Backend + Frontend: A updates 7 API modules + tests cleanly inside the monorepo | **Recommend Option A** (since RideFlow owns both frontend and backend in one repo) via a single atomic phase. **Requires Approval.** |
| **8** | **Transactional Email Provider** (`API-036`, `API-051`) | **A:** Generic `SmtpEmailProvider` (works with Mailpit locally & any SMTP relay) + keep `HttpEmailProvider` / add concrete REST adapter (e.g. Resend) when chosen<br>**B:** Vendor-specific SDK only (SES/SendGrid/Resend) | **A:** Free local testing (Mailpit already in `docker ps`!) + portable / Low / High (TLS + M14 gate) / Low<br>**B:** Vendor lock-in + paid key needed upfront | Backend: `email_provider.py` + `Settings` (`smtp` \| `http` \| `fake` \| `disabled`); Frontend: zero breaking changes | **Recommend Option A (`SmtpEmailProvider` using existing local `Mailpit` for staging/dev-verify + pluggable API adapter when vendor chosen)**. **Requires Approval.** |
| **9** | **SMS & Push Notifications** (`API-037`) | **A:** Defer SMS/Push to M15; keep `in_app` (WebSocket + inbox) & `email` for M14<br>**B:** Add Twilio/SNS SMS + FCM push now | **A:** $0 / Low / High / Low<br>**B:** Paid SMS per-message costs + mobile app keys needed | Backend: B requires enum migration + device token endpoints | **Recommend Option A** (web platform uses WS + Email; avoid paid SMS vendor before mobile/prod sign-off). **Requires Approval.** |
| **10** | **Admin Role Granularity** (`API-050`) | **A:** Keep single `admin` role + existing separation-of-duties (`creator != resolver`) + audit logging<br>**B:** Add `ops_admin`, `finance_admin`, `super_admin` sub-roles | **A:** $0 / Zero / High / Low<br>**B:** $0 / High / Slightly finer scoping / High migration + UI complexity | Backend & Frontend: B requires JWT/User schema + `ProtectedRoute` changes | **Recommend Option A** for M14; revisit only when ops team grows. **Requires Approval.** |
| **11** | **In-Trip Communication & Driver Hours Analytics** (`API-039`, `API-013`) | **A:** Add scoped trip chat (`POST/GET /trips/{id}/messages`) or participant phone masking during `accepted`/`in_progress`; defer `driver_availability_sessions`<br>**B:** Defer both to M15 | **A:** $0 / Med / High (participant-only, post-trip locked) / Med<br>**B:** $0 / Zero / None / Zero | Frontend: enables passenger-driver contact on active trip without exposing PII globally | **Recommend Option A for scoped contact/chat (privacy-safe), Option B (defer) for online-hours session tracking**. **Requires Approval.** |
| **12** | **Maps, Geocoding & Routing Provider** (`API-054`) | **A:** `LocationProvider` interface in `app/modules/locations/` with `FakeLocationProvider` (dev/test) + free/self-hostable OpenStreetMap (OSRM/Nominatim adapter) or paid Mapbox/Google adapter via config + Haversine fallback<br>**B:** Keep client Haversine + coordinate picker (defer external maps) | **A:** $0 with Nominatim/OSRM (rate-limit caveats) or paid API usage / Med / High (keys stay server-side + Redis cache) / Med<br>**B:** $0 / Zero / High / Low (stays schematic) | Backend: populates `app/modules/locations/`; Frontend: upgrades `BookRidePage` & `CoordinatePickerMap` | **Recommend Option A (`FakeLocationProvider` + interface ready for chosen map provider, defaulting to Haversine fallback until vendor key approved)**. **Requires Owner Approval.** |

---

## 4. Dependency Graph & Refined M14 Implementation Roadmap

```
[M14A: Security Hardening & Shared Pagination Helper]
   │
   ├──> [M14B: Email Provider (SMTP/HTTP), Auth Recovery (001-004) & Worker Runtime (035)]
   │
   ├──> [M14C: Enriched Trips/Dispatch (024,018), Active/History/Offers (016-023,008), Locations (054)]
   │       │
   │       └──> [M14D: Financial Audit Logs (033), Payout Provider (031), Finance Lists & Envelopes (025-029,032,034,052-053)]
   │               │
   │               └──> [M14E: Admin Passengers (006-007), Global Lists (040-043), Analytics (044-045) & KYC Docs (010,014)]
   │                       │
   │                       └──> [M14F: Frontend Wiring, Envelope Cutover, Staging Sandbox & E2E Verification]
```

### Phase-by-Phase Execution Plan

#### **M14A — Security Hardening & Shared Pagination Foundation**
- **Issue IDs:** `API-047`, `API-048`, `API-049`, `API-046` (shared schema + additive query validation `limit`/`offset` bounds only; non-breaking!)
- **Sequence:** (1) `PaginatedResponse[T]` schema & `Query(ge=1, le=100)` bounds -> (2) Trusted proxy/hosts + `ALLOWED_ORIGINS` prod validator + `X-Request-ID`/JSON logging -> (3) `SecurityHeadersMiddleware` & prod `/docs` gate -> (4) Redis sliding-window rate limiter on `/auth/*`, `/ws/tickets`, `/fares/estimate`, `/webhooks/razorpay`.
- **Dependencies:** None (safe starting point).
- **Files:** `backend/app/core/{config.py,logging.py,rate_limit.py,security_headers.py}`, `backend/app/main.py`, `backend/app/schemas/pagination.py`, router query annotations, `backend/tests/test_security_phase14a.py`.
- **Migrations:** **None.**
- **Tests:** Rate-limit `429` + `Retry-After` tests, header assertions, prod `/docs` 404, `X-Request-ID`, `Settings` prod checks, full 325+ pytest regression (`rideflow_test`).
- **Acceptance Criteria:** Zero breaking changes to M12/M13 frontend; all existing 325 + new M14A tests pass; `git diff --check` clean.
- **Risks & Rollback:** Risk of breaking test loops with tight rate limits -> disable or set high limit when `APP_ENV in {"test","testing"}` unless explicitly enabled by test fixture; rollback is isolated to middleware/dependency removal.

#### **M14B — Email Delivery, Auth Lifecycle & Worker Supervision**
- **Issue IDs:** `API-036`, `API-051`, `API-035`, `API-001`, `API-002`, `API-004`, `API-003` *(if Decision #1 approved)*
- **Dependencies:** `M14A` (`API-047` rate limiting for `/forgot-password`, `/change-password`, `/resend-verification`), `Decision #1`, `Decision #8`.
- **Expected Changes:** `email_provider.py` (`SmtpEmailProvider`/vendor adapter), `auth/{models,repository,service,router,schemas}.py` (`PasswordResetToken`, `email_verified_at`, forgot/reset/change password, verify-email), `users/{models,router,schemas}.py` (`PATCH /users/me`), `scripts/run_workers.py` & `docker-compose.yml` worker target.
- **Migrations:** **1 Alembic migration** (`password_reset_tokens` table, nullable `users.email_verified_at`, optional `users.full_name`).
- **Tests:** Auth recovery/change/verification flows, token single-use & expiry, session revocation, mocked/Mailpit SMTP delivery while preserving `APP_ENV=testing` zero-real-email gate.
- **Risks & Rollback:** Reversible migration; keep `REQUIRE_EMAIL_VERIFICATION=False` by default so existing test accounts stay active.

#### **M14C — Core Ride, Dispatch, Trip & Location APIs**
- **Issue IDs:** `API-024`, `API-018`, `API-016`, `API-017`, `API-019`, `API-020`, `API-021`, `API-022`, `API-023`, `API-008`, `API-054` *(plus `API-039` if Decision #11 approved)*
- **Dependencies:** `M14A`, `Decision #11`, `Decision #12`.
- **Expected Changes:** `trips/{schemas,service,router,repository}.py`, `dispatch/{models,schemas,service,router,repository}.py`, `rides/{service,router,repository,schemas}.py`, `fares/service.py`, `app/modules/locations/{router,schemas,service,providers}.py`, `api/v1/router.py` (mount `/locations`), `scripts/dispatch_expiry_worker.py`.
- **Migrations:** **1 Alembic migration** (`dispatches.offer_expires_at`, `dispatch_attempts` or rejection history, optional `ride_requests.fare_quote_id` index, optional `trip_messages`).
- **Tests:** Driver offers list + reject cascade, simultaneous accept vs expiry concurrency test, enriched `TripRead`/`DispatchRead` participant vs outsider RBAC (`403`), `/trips/active`, `/drivers/me/active-trip`, `/drivers/me/trips`, `/locations` cached proxy + Haversine fallback.
- **Risks & Rollback:** Extending `TripRead`/`DispatchRead` must keep all existing fields additive so M12/M13 clients never break.

#### **M14D — Payments, Payouts, Reconciliation & Financial Audit Completeness**
- **Issue IDs:** `API-033` *(P0)*, `API-031`, `API-052`, `API-053`, `API-025`, `API-026`, `API-028`, `API-029`, `API-032`, `API-034`/`API-046` *(finance envelope cutover)*, `API-011`, `API-012` *(optional `API-027` dispute per Decision #4)*
- **Dependencies:** `M14A` (`PaginatedResponse`), `M14C`, `Decisions #4, #5, #6, #7`.
- **Expected Changes:** `payments/{payout_gateway,service,router,schemas,repository}.py`, `config.py` (finalized monetary defaults), financial audit log calls on payout/refund/method/adjustment/reconcile mutations, passenger/admin payment & refund list endpoints, cancellation charge payment/waive endpoints, admin driver payout-methods/ledger read endpoints.
- **Migrations:** **0–1 Alembic migration** (optional `provider_contact_id` on `driver_payout_methods`; `financial_audit_logs` & `cancellation_charges` tables already support these flows).
- **Tests:** `FinancialAuditLog` creation tests for every admin financial mutation, `Idempotency-Key` replay tests, RazorpayX mocked transport + webhook tests, cancellation settlement/waive tests, RBAC isolation.
- **Risks & Rollback:** Envelope conversion (`API-034`) changes response shapes on 7 endpoints -> coordinate with frontend in `M14F` or gate behind `API-046` Decision #7.

#### **M14E — Admin Operations, Analytics, Passenger Governance & KYC Documents**
- **Issue IDs:** `API-006`, `API-007`, `API-040`, `API-041`, `API-042`, `API-043`, `API-044`, `API-045`, `API-010`, `API-014` *(optional `API-013`, `API-015`, `API-038`)*
- **Dependencies:** `M14A`, `M14C`, `M14D`, `Decision #3`, `Decision #10`.
- **Expected Changes:** `admin/{router,service,schemas,repository,models}.py` (`/admin/passengers` + suspend/activate, `/admin/rides`, `/admin/trips`, `/admin/dispatches`, `/admin/analytics/summary`, date filters on `/admin/audit-logs`), new shared media storage service + `drivers/vehicles` document upload/preview/review endpoints.
- **Migrations:** **1 Alembic migration** (`driver_documents`, `vehicle_documents`, optional `admin_audit_logs` generic target support + query indexes).
- **Tests:** Passenger suspend revokes tokens (`403`), global admin list filter/pagination tests, document MIME/size/RBAC tests, analytics count accuracy.
- **Risks & Rollback:** Strict file upload validation and private storage paths prevent unauthorized KYC exposure.

#### **M14F — Frontend Integration, Envelope Cutover & Staging E2E Verification**
- **Issue IDs:** Frontend integration for all M14B–M14E endpoints + `API-052` staging sandbox verification + M14 live email/payout smoke verification.
- **Dependencies:** `M14B`–`M14E`.
- **Expected Changes:** Update React `frontend/src/api/*`, `hooks/*`, `pages/*` (enable disabled sidebar items, replace capability notices & ledger/notification workarounds, wire password reset/change, KYC uploads, checkout/cancel-charge, Admin Passengers/Dispatch/Rides/Payments/Payouts lists, and `PaginatedResponse[T]` consumers), run full Vitest + pytest + Playwright/Chrome E2E + staging smoke suite.
- **Migrations:** **None.**

---

## 5. M14A Detailed Implementation Plan & Checklist

> **Scope:** Security Hardening + Shared Pagination Foundation (`API-047`, `API-048`, `API-049`, `API-046` foundation + additive `Query` bounds).  
> **Database Migrations Required:** None.  
> **Breaking API Changes:** None (all existing JSON responses preserve their exact shape in M14A).

### 5.1 Step-by-Step Implementation Specification

1. **Shared Pagination Foundation (`API-046` Foundation):**
   - Create `backend/app/schemas/pagination.py` (or `backend/app/core/pagination.py`):
     - Generic Pydantic model `PaginatedResponse[T]` with `items: list[T]`, `total: int`, `limit: int`, `offset: int`.
     - Reusable `PaginationParams` dependency or `LimitQuery = Query(default=50, ge=1, le=100)` / `OffsetQuery = Query(default=0, ge=0)`.
   - Add `Query(default=50, ge=1, le=100)` and `Query(default=0, ge=0)` validation **without changing response bodies yet** on the 7 flat-array endpoints (`list_payment_refunds`, `list_my_earnings_ledger`, `list_my_payouts`, `list_pending_payouts`, `list_reconciliation_runs`, `list_discrepancies`, `list_financial_audit_logs`) so oversized/negative bounds fail fast with `422`.

2. **Deployment Config & Correlation Logging (`API-049`):**
   - In `backend/app/core/config.py`:
     - Add `ALLOWED_HOSTS: str = "localhost,127.0.0.1"` + `@computed_field parsed_allowed_hosts` (reject `""` or `*` in `production`/`staging`).
     - Add `TRUSTED_PROXY_IPS: str = "127.0.0.1,::1"` (for `X-Forwarded-For` IP extraction in rate limiting).
     - Add `LOG_FORMAT: str = "text"` (`"text"` | `"json"`), `RATE_LIMIT_ENABLED: bool | None = None` (default `False` in `test`/`testing`, `True` otherwise).
     - Add validator in `validate_cors_settings` requiring non-empty `ALLOWED_ORIGINS` when `APP_ENV in {"production", "staging"}` *(verify existing `test_cors_phase12_1a.py` tests first before tightening to ensure no existing unit test instantiates prod `Settings` with empty `ALLOWED_ORIGINS`!)*.
   - In `backend/app/core/logging.py`:
     - Add `contextvars.ContextVar("request_id", default="-")` filter and optional structured JSON formatter when `LOG_FORMAT == "json"`.
   - In `backend/app/main.py`:
     - Add `X-Request-ID` HTTP middleware (reads validated incoming `X-Request-ID` or generates UUID4, binds ContextVar, sets `X-Request-ID` response header).
     - Register Starlette `TrustedHostMiddleware(allowed_hosts=settings.parsed_allowed_hosts)` when `APP_ENV not in {"test", "testing"}` or configured hosts include `"testserver"` cleanly.

3. **Security Headers & Production OpenAPI Gate (`API-048`):**
   - Create `backend/app/core/security_headers.py`:
     - `SecurityHeadersMiddleware` setting `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: geolocation=(), microphone=(), camera=()`, `Cache-Control: no-store` on `/api/v1/auth/*` and `/api/v1/trips/*/payments*`, and `Strict-Transport-Security: max-age=31536000; includeSubDomains` when `APP_ENV in {"production", "staging"}`.
   - In `backend/app/main.py`:
     - Set `docs_url`, `redoc_url`, `openapi_url` to `None` when `settings.APP_ENV.lower() == "production" and not settings.DEBUG`.

4. **Redis-Backed Rate Limiting (`API-047`):**
   - Create `backend/app/core/rate_limit.py`:
     - Atomic Redis sliding-window/fixed-window `INCR` + `EXPIRE` Lua helper using `get_redis_client()`, graceful fail-open (logged warning) if Redis is unavailable unless `fail_closed=True`.
     - Trusted client IP extraction helper respecting `TRUSTED_PROXY_IPS`.
     - Endpoint dependencies applied to:
       - `POST /api/v1/auth/login` (IP limit + normalized-email limit)
       - `POST /api/v1/auth/register` (IP limit)
       - `POST /api/v1/auth/refresh` (IP limit)
       - `POST /api/v1/ws/tickets` (user_id limit)
       - `POST /api/v1/fares/estimate` (user_id limit)
       - `POST /api/v1/webhooks/razorpay` (IP high-ceiling flood guard)

### 5.2 M14A Verification Checklist
- [ ] New unit & integration tests in `backend/tests/test_security_phase14a.py` covering `PaginatedResponse[T]`, `422` bounds on `limit`/`offset`, `429` + `Retry-After` rate-limit enforcement, `X-Request-ID` propagation, security headers, prod `/docs` gating, and `TrustedHost` / `ALLOWED_HOSTS`.
- [ ] Existing `backend/tests/test_cors_phase12_1a.py` and `backend/tests/test_main.py` continue passing with zero regressions.
- [ ] Full backend `pytest -q` (`APP_ENV=testing` against `rideflow_test`) passes (`325 + new tests`, `0` failed).
- [ ] Full frontend `npm test` (`20` files, `103` tests), `npm run typecheck`, `npm run build` still pass unchanged.
- [ ] `git diff --check` clean; zero changes to production database `rideflow`.

---

## 6. Restrictions & Git Status Note
- No source code, schemas, or migrations were edited in M14.2.
- No commits, pushes, or merges were performed (`main` remains at `dbdc33d`).
- Implementation of **M14A** awaits explicit developer approval (and decisions `#1`–`#12` remain open for M14B–M14E scoping).
