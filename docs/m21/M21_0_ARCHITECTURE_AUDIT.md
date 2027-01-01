# RideFlow — M21.0 Architecture Audit: Driver Earnings & Settlement Management

**Audit Date:** 2027-01-01  
**Repository:** `C:\Users\hp\Desktop\RideFlow` (`https://github.com/princekumar1402/RideFlow.git`)  
**Current Local Branch:** `feat/m20-saved-places` (`e10c9bd3ad859e7e371fd67ac662b311ed87b152`)  
**Local `main`:** `2ea8a9c9ad652d72cd1a0a2b3d55b2a3db7e9cfe`  
**Remote `origin/main`:** `ebd1f898440a32e39a69d8ef9507ee0e2fdbfca9` (PR #12 merged M20)  
**Audit Mode:** Strictly Read-Only (no code, migration, or Git state changes)

---

## 1. Repository State (Step 1)

- **Current Branch & HEAD:** `feat/m20-saved-places` at `e10c9bd3ad859e7e371fd67ac662b311ed87b152`.
- **Synchronization Finding:** **Local `main` (`2ea8a9c`) is behind `origin/main` (`ebd1f89`)** following the merge of M20 PR #12. Per audit rules, no branch switch or `git pull` was executed; `main` should be synchronized (`git switch main && git pull --ff-only origin main`) before creating any M21 feature branch.
- **Preserved Untracked Files:**
  - `docs/m20/M20_FINAL_COMMIT_EXECUTION_REPORT.md`
  - `M19_3_INDEPENDENT_CODE_REVIEW.zip`
  - `docs/ROADMAP_M15_M22_CURRENT_STATUS_AUDIT.md`
  - `docs/m13/M13_POST_MERGE_VERIFICATION_REPORT.md`
  - `docs/m17/M17_POST_MERGE_VERIFICATION_REPORT.md`
  - `docs/m18b/M18B_POST_MERGE_VERIFICATION_REPORT.md`
  - `docs/stitch/`
  - `frontend/tsconfig.node.tsbuildinfo`, `frontend/tsconfig.tsbuildinfo`

---

## 2. Existing Architecture Findings (Steps 2–5)

RideFlow already has a substantial financial foundation built in **M10 (Phases 2–5)**, **M14D**, and **M18B.5** that M21 **must reuse** rather than duplicate:

### 2.1 Payment & Refund System (`backend/app/modules/payments/`)
- **Models (`models.py`):**
  - `Payment` (1-active-or-captured per `Trip`; `PaymentMethod`: `online_gateway | cash`; `PaymentProvider`: `razorpay | fake | cash`; explicit `PaymentStatus` state machine: `pending -> authorized -> captured -> partially_refunded / refunded`).
  - `PaymentAttempt` (append-only gateway attempt audit log) & `WebhookEvent` (persisted webhook idempotency/lease).
  - `Refund` (`pending -> processing -> succeeded / failed / cancelled`, supporting proportional and full-remainder refunds).
- **Gateway & Idempotency:** `PaymentGateway` (`gateway.py`) supports Razorpay checkout/verify/refund (`FakePaymentGatewayAdapter` in dev/test; Razorpay credentials remain deferred under `LIM-M14-01`). All mutations enforce `Idempotency-Key` and PostgreSQL row locks.

### 2.2 Ride Completion & Authoritative Final Fare (`backend/app/modules/trips/service.py`)
- **`TripService.complete_trip()`** (lines 836–955) is the single authoritative completion path:
  1. Locks `RideRequest -> RideDispatch -> DriverProfile -> Trip`.
  2. Transitions `Trip` `IN_PROGRESS -> COMPLETED` and restores `DriverProfile` `ON_TRIP -> ONLINE` (closing/opening M18B.4 availability sessions).
  3. Calls **`FareService(self.session).finalize_trip_fare(trip=trip, ride=ride, finalized_at=now)`** — this persisted `TripFare` (`total_amount_paise`, `platform_fee_paise`, `currency`) is the **authoritative final fare** for a completed ride.
  4. Immediately calls **`EarningsService(self.session).record_trip_earning_in_tx(trip_id=trip.id)`** inside the same transaction.

### 2.3 Existing Driver Earnings, Ledger & Payouts (`earnings.py`, `payouts.py`, `payout_gateway.py`, `analytics.py`)
- **Immutable Ledger & Balance (`models.py`, `earnings.py`):**
  - `DriverLedgerEntry` (immutable append-only rows with unique `idempotency_key`; types: `trip_earning_credit`, `cash_commission_debit`, `refund_reversal_debit`, `cash_refund_credit`, `cancellation_share_credit`, `payout_reserve_debit`, `payout_release_credit`, `admin_adjustment`).
  - `calculate_trip_earning()` computes integer-paise commission using `Decimal` + `ROUND_HALF_UP` on `(gross_fare_paise - platform_fee_paise)` at `DRIVER_COMMISSION_BPS` (currently `2000` = 20%, marked provisional).
  - `DriverBalance` materializes `available_balance_paise`, `reserved_payout_paise`, `settled_payout_paise`, `pending_earnings_paise`, `lifetime_earnings_paise`, and `cash_commission_owed_paise`.
  - Handles both `complete_trip -> capture` and `capture -> complete_trip`, plus proportional `REFUND_REVERSAL_DEBIT` / `CASH_REFUND_CREDIT` (including negative/deficit balances).
- **Payouts & Gateway (`payouts.py`, `payout_gateway.py`):**
  - `DriverPayoutMethod`, `DriverPayout` (`pending -> approved -> processing -> paid | failed | reversed | cancelled`), `DriverPayoutAttempt`, and `FinancialAuditLog`.
  - Enforces canonical lock order (`DriverProfile -> DriverPayout -> DriverBalance -> DriverLedgerEntry`), `PAYOUT_RESERVE_DEBIT` / `PAYOUT_RELEASE_CREDIT`, write-once `gateway_submission_started_at` in Tx 1, and lease-expiry fencing in Tx 2.
  - `PayoutGateway` protocol with `FakePayoutGatewayAdapter` (dev/test offline simulation) and `ManualBankTransferPayoutGatewayAdapter` (`bank_transfer`).
- **Period Analytics (`analytics.py`):** M18B.5 `DriverEarningsAnalyticsService` aggregates IST daily/weekly/monthly earnings, completed trips, and online hours.

### 2.4 Admin & Driver Frontend
- **Admin (`backend/app/modules/payments/router.py` `admin_payment_router`, `frontend/src/pages/admin/AdminPayoutsPage.tsx`):**
  - Existing endpoints: `/admin/payout-methods/{id}/verify`, `/admin/payouts/pending`, `/admin/payouts`, `/admin/payouts/{id}`, `/admin/payouts/{id}/approve`, `/admin/payouts/{id}/cancel`, `/admin/payouts/{id}/reconcile`, `/admin/payouts/batches/prepare`, `/admin/payouts/{id}/settle-manual`, `/admin/reconciliation/runs`, `/admin/ledger/adjustments`.
  - `AdminPayoutsPage.tsx` supports pending/all tabs, approve, cancel, reconcile, ephemeral manual batch prepare, and manual settle.
- **Driver (`frontend/src/pages/driver/DriverEarningsPage.tsx`, `DriverPayoutsPage.tsx`):**
  - `DriverEarningsPage.tsx` displays `Available Balance`, `Pending`, `Total Settled`, and paginated `DriverLedgerEntry` history.
  - `DriverPayoutsPage.tsx` displays payout method management, payout request form (with client `idempotency_key`), and payout history/detail/cancel.

---

## 3. Missing Capabilities for M21

1. **Persisted Settlement Batches (`settlement_batches` & `settlement_batch_items`):**
   - `POST /admin/payouts/batches/prepare` currently returns an ephemeral `ManualPayoutBatchRead` without persisting a batch record, batch status lifecycle, item membership, or downloadable/auditable settlement summary.
2. **Automated / Simulated Settlement Sweep & Batch Processing:**
   - Currently drivers must manually submit each payout request (`POST /drivers/me/payouts`). There is no admin-triggered or scheduled **settlement run** that identifies eligible drivers (`available_balance_paise >= PAYOUT_MIN_AMOUNT_PAISE` with verified primary payout method), creates/groups `DriverPayout` records under a `SettlementBatch`, and executes simulated (`FakePayoutGatewayAdapter`) or manual (`ManualBankTransferPayoutGatewayAdapter`) payouts with at-most-once retry and partial-failure tracking.
3. **Ride-Wise Earning Breakdown API / UI Visibility:**
   - `DriverLedgerEntry` stores `trip_id` and `amount_paise`, but `DriverEarningsPage` does not yet expose:
     - M18B.5 period analytics (`/drivers/me/earnings/analytics`) charts/breakdowns, or
     - Per-ride earning breakdown (gross fare, platform fee, commission bps, commission paise, net driver earning) linked from trip/earnings views.
4. **Business Rule Finalization (`LIM-M14-07`) & Cash-Deficit Gating:**
   - `DRIVER_COMMISSION_BPS = 2000`, `PAYOUT_MIN_AMOUNT_PAISE = 10000`, and `PAYOUT_MAX_CASH_DEFICIT_PAISE = 100000` remain provisional; cash-deficit dispatch gating is not enforced.

---

## 4. Proposed M21 Data Architecture (Step 6)

Reuse `DriverLedgerEntry`, `DriverBalance`, `DriverPayout`, `DriverPayoutAttempt`, and `FinancialAuditLog` **without duplicating payment or ledger tables**. Add only:

1. **`settlement_batches` table:**
   - `id` (UUID PK), `batch_reference` (unique, e.g. `rf_batch_YYYYMMDD_<short>`), `idempotency_key` (unique), `provider` (`fake | bank_transfer`), `status` (`created | processing | completed | partially_failed | failed`), `total_payouts_count`, `succeeded_count`, `failed_count`, `total_amount_paise`, `currency` (`INR`), `created_by_user_id` (FK `users.id`), `started_at`, `completed_at`, `notes`, `created_at`, `updated_at`.
2. **`settlement_batch_items` table:**
   - `id` (UUID PK), `batch_id` (FK `settlement_batches.id` ON DELETE CASCADE), `payout_id` (unique FK `driver_payouts.id` — guarantees a payout belongs to at most one batch), `driver_profile_id` (FK `driver_profiles.id`), `amount_paise`, `item_status` (`pending | processing | paid | failed | skipped`), `error_message` (sanitized), `created_at`, `updated_at`.
3. **Immutable Ride-Wise Earning Metadata:**
   - Reuse `DriverLedgerEntry` (`trip_id`, `payment_id`, `refund_id`, `amount_paise`, `metadata_json` storing `gross_fare_paise`, `platform_fee_paise`, `commission_bps`, `commission_paise`, `net_earning_paise`). Expose a read-only projection/endpoint rather than creating a redundant `ride_earnings` table.
4. **Refunds, Cancellations & Reversals:**
   - Preserve existing M10 rules: `REFUND_REVERSAL_DEBIT` / `CASH_REFUND_CREDIT` adjust `available_balance_paise` immediately (even negative). Drivers with `available_balance_paise < PAYOUT_MIN_AMOUNT_PAISE` (or negative balance) are automatically excluded from settlement batches until future earnings cover the deficit.

---

## 5. Proposed API Endpoints & Frontend Structure

### 5.1 Backend APIs (Admin & Driver)
- `POST /api/v1/admin/settlements/batches` (`require_admin`, `Idempotency-Key`) — Create & optionally execute a simulated/manual settlement batch across eligible drivers (or selected `payout_ids`), persisting `SettlementBatch` + `SettlementBatchItem` + `FinancialAuditLog`.
- `GET /api/v1/admin/settlements/batches` (`require_admin`) — Paginated list of settlement batches with status/provider/date filters.
- `GET /api/v1/admin/settlements/batches/{batch_id}` (`require_admin`) — Batch detail including item breakdown.
- `POST /api/v1/admin/settlements/batches/{batch_id}/retry-failed` (`require_admin`, `Idempotency-Key`) — Retry only `failed` items using existing at-most-once `PayoutService` lease fencing.
- `GET /api/v1/drivers/me/earnings/trips` (`require_driver`) — Paginated ride-wise earning breakdown (gross fare, platform fee, commission, net earning, payment status) derived from `TripFare` + `DriverLedgerEntry`.

### 5.2 Frontend Structure
- **Driver:** Enhance `DriverEarningsPage.tsx` with M18B.5 period breakdown cards/table (`useDriverEarningsAnalyticsQuery`) and ride-wise earning breakdown tab; keep `DriverPayoutsPage.tsx` for on-demand payout methods and payout history.
- **Admin:** Add `SettlementBatches` section/tab in `AdminPayoutsPage.tsx` (or dedicated `AdminSettlementsPage.tsx` under `AdminLayout`) to run simulated settlement batches, inspect batch items, and retry failed items.

---

## 6. Business Rules Requiring Approval (Step 7)

| Rule | Proposed Default | Needs Approval? |
| --- | --- | --- |
| **Platform Commission (`DRIVER_COMMISSION_BPS`)** | `2000` bps (20% of `gross_fare - platform_fee`, `ROUND_HALF_UP`) | **Yes** (`LIM-M14-07`) |
| **Earning Eligibility** | Online trips: upon `Trip.COMPLETED` + `Payment.CAPTURED`; Cash trips: upon `Trip.COMPLETED` (with `CASH_COMMISSION_DEBIT`) | Confirm existing M10 rule |
| **Minimum Settlement Threshold (`PAYOUT_MIN_AMOUNT_PAISE`)** | `10000` paise (₹100) | **Yes** (`LIM-M14-07`) |
| **Settlement Frequency** | Admin-triggered / daily batch at 23:00 IST (simulated offline in dev/test via `FakePayoutGatewayAdapter`) | **Yes** |
| **Failed Payout Handling** | Atomic `PAYOUT_RELEASE_CREDIT` restores `available_balance_paise`; item marked `failed`; retryable via `retry-failed` with new attempt | Confirm existing M10 rule |
| **Duplicate Payout Prevention** | Unique `DriverPayout.idempotency_key`, unique `SettlementBatchItem.payout_id`, `DriverProfile -> DriverPayout -> DriverBalance` row locks, `gateway_submission_started_at` | Confirm existing M10 rule |
| **Full & Partial Refunds** | Proportional `REFUND_REVERSAL_DEBIT` (online) or `CASH_REFUND_CREDIT` (cash); post-payout refunds create negative balance recovered from future rides | Confirm existing M10 rule |
| **Cash-Deficit Dispatch Gating (`PAYOUT_MAX_CASH_DEFICIT_PAISE`)** | `100000` paise (₹1,000) threshold before restricting cash/online dispatch | **Yes** (`LIM-M14-07`) |

---

## 7. Security Considerations & Testing Strategy (Step 8)

- **Security:** Strictly `require_admin` on all `/admin/settlements/*` routes and `require_driver` + `driver_profile_id` ownership scoping on `/drivers/me/earnings/*`. Preserve `FakePayoutGatewayAdapter` guard (`APP_ENV in {production, staging}` refuses initialization) so simulated payouts can never run in production.
- **Testing (`rideflow_test`, `APP_ENV=testing`):**
  - **Unit & Financial Calculation:** Integer-paise `Decimal` + `ROUND_HALF_UP` edge cases, negative balance exclusion from settlement batches, partial/full refund reversals.
  - **Integration & Concurrency:** Concurrent `POST /admin/settlements/batches` with same/different `Idempotency-Key`, lock-order safety, simulated `success` / `failure` / `timeout` / `lost_response` modes, `retry-failed` recovery.
  - **Authorization:** 401/403 for passenger/driver on admin settlement endpoints; 403 for passenger/admin on driver earnings endpoints.
  - **Frontend (Vitest + `tsc` + `vite build`):** Driver period/ride-wise earnings rendering, Admin batch trigger/detail/retry flows, error/empty/loading states.

---

## 8. Recommended Implementation Phases & Risks

1. **M21.1:** `SettlementBatch` & `SettlementBatchItem` models, Alembic migration (from `g20a1b0d9e13`), batch service + admin endpoints + ride-wise earnings endpoint + backend tests.
2. **M21.2:** Driver `DriverEarningsPage` period analytics & ride-wise breakdown + Admin `AdminPayoutsPage` settlement batch UI + Vitest suites.
3. **M21.3:** Final security, concurrency, regression & Git acceptance review.

- **Key Risks:** Synchronizing local `main` to `ebd1f89` before branching; preserving canonical lock order (`DriverProfile -> DriverPayout -> DriverBalance -> DriverLedgerEntry`) when locking multiple drivers in a batch (always sort `driver_profile_id`s deterministically to prevent deadlocks!).
