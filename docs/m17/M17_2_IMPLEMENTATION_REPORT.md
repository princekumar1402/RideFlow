# RideFlow M17.2 — Mapper Fix, Local Staging & Playwright Foundation Report

**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `feat/m17-staging-e2e`
**Base Commit:** `24fca57`
**Alembic Head:** `c16a1b0d9e09` (`add_kyc_documents_and_audit_enums` — no migrations added)
**Verdict:** **PASS**

---

## 1. Files Created & Modified

### Created Files
- `.env.staging.example` — Placeholder-only `APP_ENV=staging` template with isolated `rideflow_staging` DB, Redis DB index `1`, explicit `ALLOWED_HOSTS`/`ALLOWED_ORIGINS`, Razorpay Test Mode placeholder variables, disabled fake providers, and private `KYC_LOCAL_STORAGE_DIR` outside webroot.
- `frontend/playwright.config.ts` — Playwright configuration (`testDir: "./e2e"`, Chromium project, `workers: 1`, Vite `webServer` on `127.0.0.1:5173`).
- `frontend/.env.e2e.example` — Local Playwright E2E URL overrides template.
- `frontend/e2e/fixtures/auth.ts` — Reusable `passengerPage`, `driverPage`, `adminPage` fixtures plus disposable user registration/login helpers.
- `frontend/e2e/helpers/kycUpload.ts` — Synthetic magic-byte-valid PNG/JPEG/PDF buffer helpers (`createSyntheticKycFile`, `attachSyntheticKycFile`) for M17.4 KYC E2E tests.
- `frontend/e2e/smoke.spec.ts` — Public auth route (`/login`, `/register`, `/admin/login`) and fixture/helper smoke tests.

### Modified Files
- `backend/app/database/registry.py` — Added `import app.modules.documents.models` to `register_all_models()`.
- `backend/tests/conftest.py` — Called `register_all_models()` during pytest bootstrap so string-based SQLAlchemy relationships resolve in standalone test runs.
- `compose.yaml` — Added opt-in `staging` profile (`staging_api` bound to `127.0.0.1:8002`, `staging_frontend` bound to `127.0.0.1:4173`, `staging_kyc_storage` volume, isolated Redis DB `1`).
- `.gitignore` — Preserved `!.env.staging.example` while keeping `.env` and `.env.staging` ignored; ignored `playwright-report/` and `blob-report/`.
- `frontend/package.json` & `frontend/package-lock.json` — Added `@playwright/test` devDependency and `test:e2e`, `test:e2e:headed`, `test:e2e:ui` scripts.
- `frontend/vite.config.ts` — Scoped Vitest `include: ["src/**/*.{test,spec}.{ts,tsx}"]` and `exclude: ["node_modules/**", "dist/**", "e2e/**"]`.

---

## 2. Mapper Root Cause & Fix (`LIM-M14-04`)

- **Root Cause:** `User` in `backend/app/modules/users/models.py` defines `refresh_tokens: Mapped[list["RefreshToken"]]` while `from app.modules.auth.models import RefreshToken` is guarded under `if TYPE_CHECKING:`. When `tests/test_notifications_phase11e_worker.py` ran standalone, `User` was imported without `app.modules.auth.models`, and `tests/conftest.py` never called `register_all_models()` from `app/database/registry.py` (which also lacked `app.modules.documents.models`).
- **Fix:** Added `app.modules.documents.models` to `register_all_models()` and invoked `register_all_models()` in `backend/tests/conftest.py` without importing `app.main`.

---

## 3. Targeted Backend Test Results (`APP_ENV=testing`, `rideflow_test`)

Per M17.2 policy (deferring the full 392-test suite to M17.5):
1. **Standalone Notification Worker (`pytest tests/test_notifications_phase11e_worker.py -v`):** **4 passed, 0 failed** in `203.82s (0:03:23)`.
2. **Auth Models, Auth API & Notification Providers (`pytest tests/test_auth_models.py tests/test_auth_api.py tests/test_notifications_phase11e_providers.py -v`):** **26 passed, 0 failed** in `15.08s`.

---

## 4. Frontend & Playwright Verification

- `npm run typecheck` (`tsc --noEmit`): **0 errors**.
- `npm run build` (`tsc --noEmit && vite build`): **Succeeded** in `18.22s`.
- `npx vitest run --maxWorkers=1`: **28 test files passed, 128 tests passed, 0 failed** in `344.48s`.
- `npx playwright install chromium`: Installed Chromium `161.0.8219.4` (`chromium-1260`), `chromium_headless_shell-1260`, `ffmpeg-1013`, `winldd-1007`.
- `npm run test:e2e` (`playwright test`): **2 passed, 0 failed** in `18.1s`.

---

## 5. Staging, Docker Compose & Alembic Verification

- **Docker Compose Profiles:** `docker compose --profile dev config -q`, `docker compose --profile workers config -q`, and `docker compose --profile staging config -q` all exited with code `0` (`COMPOSE_PROFILES_OK`).
- **Staging Config & Health Check:** `Settings(APP_ENV="staging", ...)` passed all fail-closed staging validators with dummy non-production values (`STAGING_SETTINGS_VALIDATED_OK`), and `GET /api/v1/health` returned `200 {'status': 'healthy', ...}`.
- **Alembic (`rideflow_test`):**
  - `alembic current`: `c16a1b0d9e09 (head)`
  - `alembic heads`: `c16a1b0d9e09 (head)`
  - `alembic check`: `No new upgrade operations detected.`

---

## 6. Security, Isolation & Git Status

- `.env` and `.env.staging` remain gitignored; `.env.staging.example` and `.env.e2e.example` contain placeholders only.
- `staging_kyc_storage` mounts outside webroot (`/var/lib/rideflow/private_kyc_storage`).
- Staging ports are bound strictly to `127.0.0.1` (`8002`, `4173`).
- `git diff --check` exited with code `0`.
- All four pre-existing untracked items (`docs/m13/M13_POST_MERGE_VERIFICATION_REPORT.md`, `docs/stitch/`, `frontend/tsconfig.node.tsbuildinfo`, `frontend/tsconfig.tsbuildinfo`) remain preserved; no commits or pushes performed.

---

## 7. Remaining Limitations & Recommended M17.3 Next Step

- **Limitations:** Full 392-test backend regression is deferred to M17.5; live Razorpay Test Mode (`rzp_test_...`) verification awaits user-supplied local credentials; comprehensive multi-role E2E workflows belong to M17.4.
- **Recommended M17.3 Next Step:** Implement **M17.3 — Live Razorpay Test Mode Verification Harness** (guarded so tests skip cleanly when `rzp_test_...` credentials are not configured) or proceed to **M17.4 — Comprehensive Playwright Multi-Role E2E Workflows** if Razorpay test keys remain deferred.
