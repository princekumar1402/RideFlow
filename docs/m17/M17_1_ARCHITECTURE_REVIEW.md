# RideFlow M17.1 — Architecture & Staging Readiness Review

**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `feat/m17-staging-e2e`
**Base Commit:** `24fca57` (`Merge pull request #7 from princekumar1402/feat/m16-kyc-document-management`)
**Alembic Head:** `c16a1b0d9e09` (`add_kyc_documents_and_audit_enums`)
**Mode:** Read-Only Architecture & Planning Review (No application code or migrations modified)

---

## 1. Executive Summary

Per `docs/ROADMAP_M15_M22_RECONCILIATION.md`, **Milestone 17 (M17)** is **Staging Sandbox, Live Razorpay Test Mode & Full E2E Verification**. Its purpose is to close the remaining verification and staging-readiness gaps carried forward from M14 (`LIM-M14-01` through `LIM-M14-04`) and M16 (`L-M16-01`), without duplicating already-implemented backend or frontend features from M14–M16.

**Key finding:** The backend already enforces strict `APP_ENV=staging` fail-closed configuration guards (`backend/app/core/config.py`), Docker Compose infrastructure (`compose.yaml`), and full Razorpay HTTP/webhook adapters (`backend/app/modules/payments/`). What is missing is a reproducible staging/sandbox environment configuration, live `rzp_test_...` credential verification (user-supplied, never committed), an automated browser E2E runner (e.g., Playwright, since Chrome DevTools MCP blocks `upload_file` and `evaluate_script`), and fixing the standalone SQLAlchemy mapper import issue (`LIM-M14-04`).

---

## 2. Verified Current Architecture & Baseline

All baseline items below are **verified facts** from repository inspection and M16 post-merge verification:
- **Git & Branch:** `feat/m17-staging-e2e` branched cleanly from `main` at `24fca57` (matching `origin/main`); pre-existing untracked items (`docs/m13/M13_POST_MERGE_VERIFICATION_REPORT.md`, `docs/stitch/`, `frontend/tsconfig.node.tsbuildinfo`, `frontend/tsconfig.tsbuildinfo`) preserved.
- **Database & Migrations:** Alembic `current`, `heads`, and `check` all pass on `rideflow_test` at `c16a1b0d9e09` with `No new upgrade operations detected.`
- **Automated Test Baseline (M16.5):**
  - Backend: **392 passed, 0 failed, 0 skipped** (`pytest --tb=short` on `rideflow_test`).
  - Frontend: **28 test files, 128 tests passed, 0 failed** (`vitest`), `tsc --noEmit` 0 errors, `vite build` succeeded.
- **Backend Architecture:** FastAPI modular monolith (`auth`, `users`, `drivers`, `vehicles`, `rides`, `dispatch`, `trips`, `fares`, `payments`, `notifications`, `admin`, `documents`), PostgreSQL 16 + PostGIS 3 (host port `5436`), Redis 7 (host port `6380`).
- **Frontend Architecture:** React 19, TypeScript, Vite, Tailwind, TanStack Query, React Router v7 (`vitest` + `@testing-library/react` in `frontend/package.json`; no browser E2E framework installed yet).

---

## 3. Existing Capabilities (No Re-Implementation Needed)

1. **Staging Fail-Closed Config (`backend/app/core/config.py`):**
   - `APP_ENV=staging` already validates non-placeholder `SECRET_KEY` and DB passwords, rejects wildcard `*` in `ALLOWED_ORIGINS` and `ALLOWED_HOSTS`, enforces HTTPS `RAZORPAY_BASE_URL`, blocks `PAYMENT_FAKE_GATEWAY_ENABLED=True`, `PAYOUT_PROVIDER=fake`, and `NOTIFICATION_EMAIL_PROVIDER=fake`, and requires `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, and `RAZORPAY_WEBHOOK_SECRET`.
2. **Container & Worker Infrastructure (`compose.yaml`, `backend/Dockerfile`):**
   - `postgres`, `redis`, `mailpit` (`dev`/`workers` profiles), and notification worker services are already defined.
3. **Payment & Webhook Pipeline (`backend/app/modules/payments/`):**
   - `RazorpayGateway` and webhook signature verification are already implemented and tested against mock HTTP transports (`test_payments_phase3b.py`, `test_m14d3_payment_refund_apis_and_razorpay.py`).
4. **Core Product Flows:**
   - Auth/email verification (M14B), dispatch offers/WS tracking (M14C), payments/refunds/payouts/reconciliation (M14D), Admin governance/analytics (M15), and Driver/Vehicle/Admin KYC documents (M16) are all implemented.

---

## 4. Proposed M17 Scope & Milestone Breakdown

| Sub-Milestone | Proposed Scope | Addresses |
|---|---|---|
| **M17.1 (Current)** | Branch setup & Architecture Readiness Review | Planning & baseline lock |
| **M17.2 (Proposed)** | Standalone mapper-order fix (`RefreshToken` / `app.database.models` registration), staging `.env.staging.example` template, staging `compose.yaml` profile / `api` + `frontend` readiness check, and Playwright (or equivalent) E2E harness setup | `LIM-M14-04`, staging readiness |
| **M17.3 (Proposed)** | Live Razorpay Test Mode (`rzp_test_...`) checkout, refund, and webhook signature verification in isolated staging/test mode (skipped cleanly when secrets are absent) | `LIM-M14-01` |
| **M17.4 (Proposed)** | Full automated browser E2E suite covering critical Passenger, Driver (approved driver, live offers/WS, KYC upload), and Admin (finance, governance, KYC review) workflows | `LIM-M14-02`, `LIM-M14-03`, `L-M16-01` |
| **M17.5 (Proposed)** | Final M17 regression, staging runbook, and acceptance gate | M17 closure |

*Note:* Deployment to external cloud infrastructure, automated RazorpayX payouts (M21), and Prometheus/k6 load testing (M22) remain out of scope for M17.

---

## 5. Dependencies & Prerequisites

1. **Razorpay Test Mode Credentials (External Prerequisite):** Live `rzp_test_...` Key ID, Key Secret, and Webhook Secret must be supplied out-of-band in local/staging `.env` (never committed) to execute `LIM-M14-01`.
2. **Database & Redis:** Isolated PostgreSQL + PostGIS (`rideflow_test` or dedicated staging DB) and Redis 7 (`6380`).
3. **Browser E2E Tooling Decision:** Install Playwright (`@playwright/test`) or run an explicit browser E2E script so file uploads (`input[type="file"]`) and multi-role sessions (Passenger + Driver + Admin) run deterministically without Chrome DevTools MCP `upload_file`/`evaluate_script` restrictions.

---

## 6. Security & Environment Isolation

- **Zero Credential Leakage:** `.env`, `.env.staging`, and `rzp_test_*` keys must remain gitignored and never appear in logs, test fixtures, or reports.
- **Database Isolation:** All automated tests continue to run strictly against `rideflow_test` (`APP_ENV=testing`). Note that `Settings()` in `config.py` does not automatically swap `DATABASE_URL` to `TEST_DATABASE_URL` outside `conftest.py`, so any standalone staging/E2E launcher script must explicitly bind `DATABASE_URL` and `DATABASE_URL_SYNC` to the isolated test/staging DB and assert `SELECT current_database()`.
- **CORS / Hosts:** Staging configuration must specify explicit `ALLOWED_ORIGINS` and `ALLOWED_HOSTS` (no `*`).
- **Private KYC Storage:** Staging/E2E runs must use a dedicated, non-public `KYC_LOCAL_STORAGE_DIR` outside webroot.

---

## 7. Database & Migration Impact

- **Proposed Schema/Migration Impact:** **None.** All M14–M16 tables, constraints, and audit enums are already at Alembic head `c16a1b0d9e09`.
- **Test/Seed Hygiene:** Any E2E seed helpers must use `@rideflow.example.com` disposable accounts and clean up created rows/files after execution.

---

## 8. Testing & Acceptance Criteria

1. **Standalone Worker Test Fix (`LIM-M14-04`):** `pytest tests/test_notifications_phase11e_worker.py` passes standalone without requiring `app.main` to be imported first.
2. **Staging Config Validation:** Booting FastAPI with `APP_ENV=staging` and valid non-placeholder settings passes startup validators and `/api/v1/health`.
3. **Live Razorpay Test Mode (`LIM-M14-01`):** Creating a test order, verifying payment/webhook HMAC signature, and issuing a test refund succeed against `https://api.razorpay.com/v1` with `rzp_test_...` (when configured).
4. **Full E2E Workflows (`LIM-M14-02`, `LIM-M14-03`, `L-M16-01`):**
   - **Passenger:** Register/login, fare estimate, book ride, live trip WS tracking, payment/refund history.
   - **Driver:** Onboarding + Driving Licence upload/replace, Vehicle + RC upload, go online, accept/decline ride offer, start/complete trip, earnings/payouts.
   - **Admin:** Dashboard analytics, driver/vehicle/passenger governance, KYC document queue/inspect/download/approve/reject, payouts/reconciliation/discrepancies, audit logs.
5. **Regression Gate:** Full backend pytest suite (392+ passing) and full frontend `typecheck`, `build`, and `vitest` (128+ passing) remain green.

---

## 9. Risks & Limitations

| Risk / Limitation | Impact | Mitigation |
|---|---|---|
| Missing `rzp_test_...` keys in local env | Blocks live Razorpay Test Mode verification (`LIM-M14-01`) | Gate live Razorpay smoke tests behind an explicit env flag/skip guard and request user-supplied test keys when ready for M17.3. |
| Chrome DevTools MCP blocks `upload_file` & `evaluate_script` | Blocks full KYC & multi-tab WS E2E via MCP | Adopt Playwright (`@playwright/test`) in `frontend/` for deterministic, multi-role browser E2E including file uploads. |
| `Settings()` uses `.env` `DATABASE_URL` even when `APP_ENV=testing` | Risk of standalone scripts hitting `rideflow` dev DB | Always set `DATABASE_URL` / `DATABASE_URL_SYNC` explicitly and assert `current_database()`. |

---

## 10. Unresolved Decisions & Recommended Next Step

### Decisions Requiring Approval Before M17.2
1. **Browser E2E Runner:** Approve adding `@playwright/test` (devDependency in `frontend/package.json`) for automated multi-role E2E (Passenger + Driver + Admin + file upload), or keep browser E2E manual/external.
2. **Staging Docker Compose Service:** Approve adding an optional `staging` profile (`api` + `frontend` preview/nginx) to `compose.yaml` + `.env.staging.example`, or keep FastAPI/Vite launched directly on host.
3. **Razorpay Test Mode (`LIM-M14-01`):** Confirm whether you will provide `rzp_test_...` credentials for M17.3 or defer live gateway verification.

### Recommended M17.2 Next Step
Proceed with **M17.2 — Standalone Mapper Fix (`LIM-M14-04`), Staging Config Template & Playwright E2E Harness Setup** once the decisions above are confirmed.
