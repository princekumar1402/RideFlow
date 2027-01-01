# RideFlow M21.1 — Backend Settlement Infrastructure Implementation Report

**Milestone:** M21 — Driver Earnings & Settlement Management  
**Phase:** M21.1 — Settlement Batch Backend + Ride-Wise Earnings API  
**Branch:** `feat/m21-settlement-infrastructure`  
**Base Commit:** `ebd1f898440a32e39a69d8ef9507ee0e2fdbfca9` (`main` after M20 PR #12 merge)  
**Alembic Head:** `h21a1b0d9e14` (revises `g20a1b0d9e13`)  
**Status:** Implementation & Testing Complete (Pending Independent Review)

---

## 1. Architecture Decisions

- **Reused Existing Financial Infrastructure:** Built directly on `DriverLedgerEntry`, `DriverBalance`, `DriverPayout`, `DriverPayoutMethod`, `DriverPayoutAttempt`, `FinancialAuditLog`, `EarningsService`, `PayoutService`, and `PayoutGateway` (`FakePayoutGatewayAdapter` / `ManualBankTransferPayoutGatewayAdapter`) without duplicating payment, ledger, or balance tables.
- **Canonical Lock Order & Deadlock Prevention:** Multi-driver settlement sweeps and explicit-payout batches sort `driver_profile_id`s deterministically and acquire locks in `DriverProfile -> DriverPayout -> DriverBalance -> DriverLedgerEntry` order.
- **Two-Transaction Gateway Safety:** `SettlementService` stages `SettlementBatch` + `SettlementBatchItem` + `DriverPayout` (`PAYOUT_RESERVE_DEBIT`) in Tx 1, commits, and then invokes `PayoutService.approve_and_submit_payout` outside any outer transaction so `PayoutGateway.create_payout` is never called inside an open DB transaction and `gateway_submission_started_at` + lease-expiry fencing remain intact.
- **Read-Only Ride-Wise Earnings Projection:** `GET /api/v1/drivers/me/earnings/trips` projects directly from `Trip`, `TripFare`, `Payment`, and `DriverLedgerEntry` without creating a redundant `ride_earnings` table.

---

## 2. Files Created & Modified

### Modified Files (4)
- `backend/app/modules/payments/models.py` — Added `SettlementBatchStatus`, `SettlementBatchItemStatus`, `SettlementBatch`, and `SettlementBatchItem`.
- `backend/app/modules/payments/schemas.py` — Added `SettlementBatchCreateRequest`, `SettlementBatchItemRead`, `SettlementBatchRead`, `SettlementBatchDetailRead`, and `DriverRideEarningRead`.
- `backend/app/modules/payments/earnings.py` — Added `EarningsService.list_driver_ride_earnings`.
- `backend/app/modules/payments/router.py` — Added `POST/GET /admin/settlements/batches`, `GET /admin/settlements/batches/{batch_id}`, `POST /admin/settlements/batches/{batch_id}/retry-failed`, and `GET /drivers/me/earnings/trips`.

### New Files (4)
- `backend/app/modules/payments/settlements.py` — `SettlementService` & `sanitize_settlement_error`.
- `backend/migrations/versions/h21a1b0d9e14_add_settlement_batches.py` — Alembic migration creating `settlement_batches` and `settlement_batch_items`.
- `backend/tests/test_m21_1_settlements.py` — M21.1 integration, concurrency, idempotency, timeout-recovery, and ride-wise earnings tests.
- `docs/m21/M21_1_BACKEND_IMPLEMENTATION_REPORT.md` — This report.

---

## 3. Database Migration Details

- **Revision:** `h21a1b0d9e14` (`revises: g20a1b0d9e13`)
- **Tables & Constraints:**
  - `settlement_batches`: `batch_reference` (unique), `idempotency_key` (unique), `provider` (`payout_provider`), `status` (`settlement_batch_status`), counts & `total_amount_paise` check constraints (`>= 0`), `created_by_user_id` FK `users.id` (`RESTRICT`).
  - `settlement_batch_items`: `batch_id` FK `settlement_batches.id` (`CASCADE`), `payout_id` unique FK `driver_payouts.id` (`RESTRICT` — enforces at most one batch per payout), `driver_profile_id` FK `driver_profiles.id` (`RESTRICT`), `amount_paise > 0`, `item_status` (`settlement_batch_item_status`), `error_message` (sanitized, max 500 chars).
- **Round-Trip Verification (`rideflow_test`, `APP_ENV=testing`):**
  - `alembic upgrade head` -> `downgrade -1` -> `upgrade head` -> `current`/`heads` = `h21a1b0d9e14 (head)` -> `alembic check` = `No new upgrade operations detected.`

---

## 4. API Endpoints & Examples

1. **`POST /api/v1/admin/settlements/batches`** (`require_admin`, `Idempotency-Key` required):
   - Request: `{"driver_profile_ids": ["..."], "limit": 50, "notes": "M21 sweep"}` or `{"payout_ids": ["..."]}`
   - Response (`201 Created`, or `200 OK` on idempotent replay): `SettlementBatchDetailRead` with `status`, counts, `total_amount_paise`, and `items`.
2. **`GET /api/v1/admin/settlements/batches`** (`require_admin`):
   - Query params: `status`, `provider`, `created_from`, `created_to`, `limit`, `offset` -> `PaginatedResponse[SettlementBatchRead]`.
3. **`GET /api/v1/admin/settlements/batches/{batch_id}`** (`require_admin`):
   - Returns `SettlementBatchDetailRead` (`404` if not found).
4. **`POST /api/v1/admin/settlements/batches/{batch_id}/retry-failed`** (`require_admin`, `Idempotency-Key` required):
   - Retries only `failed` items (creating a fresh `DriverPayout` + reservation for terminal `FAILED` payouts, or running read-only recovery lookup for `PROCESSING`/uncertain payouts); never retries `paid` items (`409` if no failed items exist).
5. **`GET /api/v1/drivers/me/earnings/trips`** (`require_driver`):
   - Query params: `date_from`, `date_to`, `limit`, `offset` -> `PaginatedResponse[DriverRideEarningRead]` with `gross_fare_paise`, `platform_fee_paise`, `commission_bps`, `commission_paise`, `original_net_earning_paise`, `adjustments_paise`, `net_driver_earning_paise`, `payment_method`, `payment_status`, and `has_adjustments`.

---

## 5. Security & Idempotency Protections

- **RBAC & Ownership:** `require_admin` on all `/admin/settlements/*` routes; `require_driver` + `driver_profile_id` scoping on `/drivers/me/earnings/trips`.
- **Idempotency & Concurrency:** Unique `SettlementBatch.idempotency_key`, unique `SettlementBatchItem.payout_id`, `FinancialAuditLog` replay guard on `retry-failed`, and deterministic `DriverProfile -> DriverPayout -> DriverBalance` locking.
- **Eligibility & Deficit Protection:** Excludes negative-balance drivers (`deficit_paise > 0`), balances `< PAYOUT_MIN_AMOUNT_PAISE` (`10000` paise), and drivers lacking an active `VERIFIED` primary payout method matching the active provider.
- **Error Sanitization & Prod Guard:** `sanitize_settlement_error` redacts `rzp_*` / `Bearer ...` tokens before persistence; `FakePayoutGatewayAdapter` refuses initialization in `production` or `staging`.

---

## 6. Test & Regression Results (`rideflow_test`, `APP_ENV=testing`)

```powershell
cd backend; $env:APP_ENV = 'testing'; .\.venv\Scripts\alembic.exe check; .\.venv\Scripts\python.exe -m pytest tests/test_m21_1_settlements.py tests/test_payments_phase5a.py tests/test_payments_phase5b.py tests/test_payments_phase5c.py tests/test_m14d4_manual_payouts_and_driver_finance.py tests/test_m18b5_driver_earnings_analytics.py -v
```

- **`alembic check`:** `No new upgrade operations detected.` (exit `0`)
- **`pytest`:** **24 passed in 70.46s (0:01:10)** (`0 failed`, `0 skipped`):
  - `tests/test_m21_1_settlements.py`: **2 passed**
  - `tests/test_payments_phase5a.py`: **5 passed**
  - `tests/test_payments_phase5b.py`: **4 passed**
  - `tests/test_payments_phase5c.py`: **8 passed**
  - `tests/test_m14d4_manual_payouts_and_driver_finance.py`: **2 passed**
  - `tests/test_m18b5_driver_earnings_analytics.py`: **3 passed**
- **`git diff --check`:** exited `0`

---

## 7. Known Limitations & Deviations

- **Simulated Payouts Only:** Uses `FakePayoutGatewayAdapter` (`dev`/`testing`) and `ManualBankTransferPayoutGatewayAdapter` (`bank_transfer`); live RazorpayX payouts and scheduled settlement automation remain out of scope for M21.1.
- **Targeted Regression Scope:** Ran M21.1 plus all 5 payment/payout/earnings regression suites (24 tests) rather than the full 400+ test backend suite.
- **No Deviations:** Follows M21.0 approved architecture and business rules (`DRIVER_COMMISSION_BPS = 2000`, `PAYOUT_MIN_AMOUNT_PAISE = 10000`).


---

## 8. Independent Review Remediation (`F-M21.1-01` & `F-M21.1-02`)

Following `docs/m21/M21_1_INDEPENDENT_CODE_REVIEW.md`:

- **`F-M21.1-01` (Medium) Fixed in `backend/app/modules/payments/settlements.py`:**
  - `SettlementService.retry_failed_items` now acquires `SELECT ... FOR UPDATE` (`with_for_update().execution_options(populate_existing=True)`) on `SettlementBatch` at the start of Tx 1, rejects already-processing batches (`409 Conflict`), and locks/reloads `SettlementBatchItem` rows (`with_for_update().execution_options(populate_existing=True)`) in deterministic `(driver_profile_id, id)` order before inspecting `item_status == FAILED`.
  - `_execute_batch_items` also locks `SettlementBatch` `FOR UPDATE` in Tx 2 before finalizing item and batch statuses.
  - Preserves canonical lock order (`SettlementBatch -> SettlementBatchItem -> DriverProfile -> DriverPayout -> DriverBalance -> DriverLedgerEntry`) and `PayoutService` lease-expiry fencing.

- **`F-M21.1-02` (Low) Fixed in `backend/app/modules/payments/earnings.py`:**
  - `EarningsService.list_driver_ride_earnings` now selects the authoritative `Payment` per `trip_id` deterministically using status priority (`captured > partially_refunded > refunded > authorized > pending > failed/cancelled`) with tie-breaking on `(created_at, id)`.
  - Also fixed `ist_day_window_utc(date_from, date_from)` / `ist_day_window_utc(date_to, date_to)` 2-argument invocation caught by the new date-filter test.

- **New Targeted Tests (`backend/tests/test_m21_1_settlements.py`):**
  - Added `test_concurrent_batch_retry_and_authoritative_payment_selection_with_filters` covering:
    - 2-way concurrent `retry-failed` with different `Idempotency-Key`s on a driver with `>= 2x` available balance (`[200, 409]`, single retry payout created, zero orphaned payouts, exact balance & ledger integrity).
    - Earlier `failed` + later `captured` `Payment` on the same trip reporting `payment_status == "captured"`.
    - Pagination (`limit`/`offset`) and IST `date_from`/`date_to` filtering on `GET /api/v1/drivers/me/earnings/trips`.

- **Updated Verification (`rideflow_test`, `APP_ENV=testing`):**
  - `alembic check`: `No new upgrade operations detected.` (no schema change required)
  - `pytest` (M21.1 + 5 regression suites): **25 passed in 80.13s (0:01:20)** (`test_m21_1_settlements.py`: **3 passed**)
  - `git diff --check`: exited `0`
