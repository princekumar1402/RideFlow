# RideFlow M14D.1 — Payments, Payouts & Financial Audit Architecture Review Report

**Repository:** `C:\Users\hp\Desktop\RideFlow`  
**Branch:** `feat/m14-backend-completion`  
**Mode:** Strictly Read-Only Architecture Review (No source code or migrations modified)  
**Companion Tracker:** `docs/m14/M14_D_FINANCIAL_GAP_MASTER_TRACKER.md`

---

## 1. Executive Summary

RideFlow already possesses a **remarkably strong core financial engine** under `backend/app/modules/payments/` and `backend/app/modules/fares/`:
- **3-Phase External Gateway Pattern** (`Tx 1 DB lease -> Phase 2 HTTP -> Tx 3 DB apply`) that never holds PostgreSQL row locks across network calls.
- **Canonical Lock Ordering** (`DriverProfile -> DriverBalance -> Trip -> Payment -> Refund -> DriverPayout -> WebhookEvent / FinancialDiscrepancy`).
- **PostgreSQL Immutability Triggers** (`trg_driver_ledger_entries_immutable`, `trg_financial_audit_logs_immutable`) preventing `UPDATE` or `DELETE` on ledger and audit rows.
- **Integer Minor-Unit Accounting** (`BigInteger` INR paise across all models + `Decimal` `ROUND_HALF_UP` intermediate math).
- **At-Most-Once External Submission** (`gateway_submission_started_at` + lease tokens on refunds and payouts) and **Raw-Body HMAC Webhook Deduplication** (`WebhookEvent` `(provider, event_id)` + `payload_sha256` conflict check).

However, **M14D cannot be considered production-ready** until key gaps are closed:
1. **Critical (`FIN-001` / `API-033`):** Admin financial mutations (`admin_adjust_balance`, `admin_verify_payout_method`, `approve_and_submit_payout`, `cancel_payout`, `create_online_refund`, `settle_cash_refund`, manual `reconcile_*`) do **not** write to `FinancialAuditLog`.
2. **Critical (`FIN-002` / `API-031`):** No real payout provider exists (`get_payout_gateway()` raises `NotImplementedError` for anything other than `"fake"` or `"disabled"`).
3. **Critical (`FIN-003` / `API-052`):** Razorpay checkout and webhooks have not been verified against live Razorpay Test Mode sandbox, and online checkout (`POST /trips/{id}/payments`, `/verify`) is unwired in `PaymentsPage.tsx`.
4. **High (`FIN-004`, `FIN-005`, `API-025`, `API-032`, `API-043`, `API-011`):** Provisional monetary constants (`DRIVER_COMMISSION_BPS`, cancel fees, payout limits) await owner sign-off; `CancellationCharge` has no settlement/waive flow; and key list/read endpoints (`GET /payments`, `GET /admin/payouts`, `GET /admin/payments`, `GET /admin/refunds`, `GET /admin/drivers/{id}/payout-methods`) are missing.
5. **Medium (`FIN-006`–`FIN-009`):** 7 financial endpoints return flat arrays instead of `PaginatedResponse[T]`; `ReconciliationRunType.SCHEDULED` has no running worker loop; cash deficit dispatch gating is unimplemented; and admin/passenger/driver UI pages retain read-only workarounds.

---

## 2. Current Architecture & Verified Inventory

### 2.1 Backend Modules & Mounted Endpoints
All financial logic is consolidated in `backend/app/modules/payments/` and `backend/app/modules/fares/`, mounted via `backend/app/api/v1/router.py`:

- **Fares (`/api/v1/fares`, `/api/v1/trips`):**
  - `POST /api/v1/fares/estimate` (rate-limited, `FareQuote` 15-min TTL)
  - `GET /api/v1/trips/{trip_id}/fare`
- **Payments & Refunds (`/api/v1/trips`, `/api/v1/payments`, `/api/v1/refunds`, `/api/v1/webhooks`):**
  - `POST /api/v1/trips/{trip_id}/payments` (requires `Idempotency-Key`)
  - `POST /api/v1/trips/{trip_id}/payments/verify`
  - `POST /api/v1/trips/{trip_id}/payments/cash`
  - `GET /api/v1/trips/{trip_id}/payment`
  - `GET /api/v1/trips/{trip_id}/cancellation-charge`
  - `POST /api/v1/trips/{trip_id}/refunds/cash` (Admin, requires `Idempotency-Key`)
  - `POST /api/v1/payments/{payment_id}/refunds` (Admin, requires `Idempotency-Key`)
  - `GET /api/v1/payments/{payment_id}/refunds` *(flat array)*
  - `GET /api/v1/refunds/{refund_id}`
  - `POST /api/v1/webhooks/razorpay` (rate-limited, `1 MiB` body cap)
- **Driver Earnings & Payouts (`/api/v1/drivers`):**
  - `GET /api/v1/drivers/me/earnings/summary`
  - `GET /api/v1/drivers/me/earnings/ledger` *(flat array)*
  - `POST /api/v1/drivers/me/payout-methods`, `GET /api/v1/drivers/me/payout-methods`, `POST /.../primary`, `DELETE /...`
  - `POST /api/v1/drivers/me/payouts` (requires `Idempotency-Key`), `GET /api/v1/drivers/me/payouts` *(flat array)*, `GET /api/v1/drivers/me/payouts/{payout_id}`, `POST /.../cancel`
- **Admin Finance & Reconciliation (`/api/v1/admin`):**
  - `POST /api/v1/admin/payments/{payment_id}/reconcile`, `POST /api/v1/admin/refunds/{refund_id}/reconcile`
  - `POST /api/v1/admin/drivers/{driver_profile_id}/adjustments`
  - `POST /api/v1/admin/payout-methods/{method_id}/verify`
  - `GET /api/v1/admin/payouts/pending` *(flat array)*, `GET /api/v1/admin/payouts/{payout_id}`, `POST /.../approve`, `POST /.../cancel`, `POST /.../reconcile`
  - `POST /api/v1/admin/reconciliation/runs`, `GET /runs` *(flat array)*, `GET /runs/{run_id}`, `GET /discrepancies` *(flat array)*, `GET /discrepancies/{discrepancy_id}`, `POST /discrepancies/{id}/resolve`, `GET /audit-logs` *(flat array)*

### 2.2 Database Models, Constraints & Triggers
- **Core Tables:** `fare_quotes`, `trip_fares`, `cancellation_charges`, `payments`, `payment_attempts`, `webhook_events`, `refunds`, `refund_attempts`, `driver_balances`, `driver_ledger_entries`, `driver_payout_methods`, `driver_payouts`, `driver_payout_attempts`, `financial_reconciliation_runs`, `financial_discrepancies`, `financial_reconciliation_run_findings`, `financial_audit_logs`.
- **Integrity Guards:**
  - Partial unique index `uq_payments_active_or_captured_trip` prevents multiple active/captured payments per trip.
  - Composite FK `fk_driver_payouts_method_owner` prevents cross-driver payout method usage.
  - `CheckConstraint("refunded_amount_paise <= captured_amount_paise", name="refunded_le_captured")` prevents over-refunds at DB level.
  - `uq_fin_discrepancies_open_dedupe` deduplicates open discrepancies by `dedupe_key`.
  - PostgreSQL `BEFORE UPDATE OR DELETE` triggers enforce append-only immutability on `driver_ledger_entries` and `financial_audit_logs`.

---

## 3. Financial Safety & Security Analysis

| Safety Control | Current State | Risk / Gap |
|---|---|---|
| **Webhook Signature Verification** | Constant-time `hmac.compare_digest` on raw request bytes (`webhooks.py`); JSON parsed after signature check. | Strong. Needs live Razorpay Test Mode replay check (`FIN-003`). |
| **Duplicate Webhook Delivery** | `uq_webhook_events_provider_event_id` + `payload_sha256` conflict detection (`409`) + 30s lease token. | Strong. |
| **Idempotency Keys** | Enforced via DB unique constraints on `payments`, `refunds`, `driver_payouts`, `driver_ledger_entries`, and `financial_audit_logs`. | Strong. |
| **Payment State Transitions** | `VALID_PAYMENT_TRANSITIONS` + `validate_payment_transition` under `FOR UPDATE` lock. | Strong. |
| **Atomic Ledger Entries** | `_append_entry_and_update_balance` updates `DriverLedgerEntry` + `DriverBalance` in one transaction with savepoint dedupe. | Strong; `CANCELLATION_SHARE_CREDIT` not yet wired (`FIN-005`). |
| **Refund Limits & Duplicate Refunds** | `sum_reserved_paise_for_payment` + DB check `refunded_le_captured` + write-once `gateway_submission_started_at`. | Strong. |
| **Payout Eligibility & Concurrency** | `DriverProfile -> DriverBalance` lock + full snapshot recomputation (`compute_driver_balance_snapshot`) + deficit check + `PAYOUT_RESERVE_DEBIT`. | Strong; `PAYOUT_MAX_CASH_DEFICIT_PAISE` dispatch gating unimplemented (`FIN-008`). |
| **Decimal Precision & INR** | Integer `BigInteger` paise in DB; `Decimal` + `ROUND_HALF_UP` in Python. | Strong. |
| **Failed / Pending / Reversed Handling** | `FAILED`/`REVERSED` payouts emit `PAYOUT_RELEASE_CREDIT` and decrement `reserved_payout_paise` or `settled_payout_paise`. | Strong; real provider adapter missing (`FIN-002`). |
| **Auditability of Mutations** | Only `resolve_discrepancy` logs to `FinancialAuditLog`. | **CRITICAL GAP (`FIN-001`)**: 9 admin financial mutations lack `FinancialAuditLog` entries. |

---

## 4. Proposed Architecture & M14D Sub-Milestone Breakdown

### Recommended Sub-Milestone Sequence
- **M14D.1 — Architecture and Gap Review** *(Current Milestone — Complete)*
- **M14D.2 — Financial Audit Completeness, Provisional Policy Lock & Cancellation Settlement**
  - Close `FIN-001` (`FinancialAuditLog` on all 9 admin financial mutations), `FIN-004` (owner-signed config values), `FIN-005` (`CancellationCharge` pay/waive + `CANCELLATION_SHARE_CREDIT`), and `FIN-008` (cash deficit dispatch blocker if approved).
- **M14D.3 — Payment & Refund List APIs, Lookup & Razorpay Sandbox Verification**
  - Implement `API-025` (`GET /payments`), `API-026` (`GET /refunds`), `API-043` (`GET /admin/payments`, `GET /admin/refunds`), `API-029` (`GET /payments/{id}`), and execute Razorpay Test Mode sandbox + webhook replay verification (`FIN-003`).
- **M14D.4 — Driver Payout Provider Integration & Earnings/Payout APIs**
  - Implement approved payout provider (`FIN-002` / `API-031`: RazorpayX adapter or manual bank-batch mode), `API-032` (`GET /admin/payouts`), `API-011` (`GET /admin/drivers/{id}/payout-methods`), and `API-012` (`GET /admin/drivers/{id}/earnings` & `/ledger`).
- **M14D.5 — Pagination Envelope Cutover, Scheduled Reconciliation Worker & Audit Date Filters**
  - Execute coordinated `PaginatedResponse[T]` cutover on all 7 flat-array endpoints (`FIN-006` / `API-034`), add `created_from`/`created_to` on financial audit logs (`API-045`), and implement the scheduled reconciliation worker loop (`FIN-007`).
- **M14D.6 — Security, Concurrency & Reliability Testing**
  - Dedicated backend concurrency/idempotency/audit-immutability/webhook-replay tests for all new M14D endpoints, real-adapter `httpx` transport mocks, and full `APP_ENV=testing` (`rideflow_test`) regression.
- **M14D.7 — Frontend Integration & M14D Acceptance**
  - Wire passenger checkout/verify, payment/refund history, cancellation charge settlement, driver payout method tokenization/provider types, admin financial mutations/lists/audit filters, and coordinated `PaginatedResponse[T]` pagination (`FIN-009`, `FIN-010`), followed by Vitest + typecheck + build + live Chrome E2E verification.

---

## 5. Dependency Map & Critical Blockers

### Critical Blockers Requiring Owner Decisions Before M14D.2–M14D.5 Coding
1. **Decision #5 (`FIN-004` / `API-053`):** Confirm production values for `DRIVER_COMMISSION_BPS`, `FARE_CANCEL_GRACE_SECONDS`, `FARE_*_CANCEL_FEE_PAISE`, `PAYOUT_MIN_AMOUNT_PAISE`, and `PAYOUT_MAX_CASH_DEFICIT_PAISE`, and whether cash-deficit drivers should be blocked from dispatch (`FIN-008`).
2. **Decision #6 (`FIN-002` / `API-031`):** Choose payout provider implementation — **RazorpayX Payouts API** vs **manual bank-batch + `/reconcile`** (zero-cost staging fallback).
3. **Decision #4 (`API-027`):** Confirm **Admin-initiated refunds only** for M14 (recommended) vs adding passenger `refund-disputes`.
4. **Decision #7 (`FIN-006` / `API-034`):** Confirm coordinated cutover of the 7 flat-array endpoints to `PaginatedResponse[T]`.

### Dependency Order
`M14D.1 (Review & Decisions)` → `M14D.2 (Audit Logs + Policy + Cancellation)` → `M14D.3 (Payment/Refund APIs + Razorpay Sandbox)` & `M14D.4 (Payout Provider + Admin Driver Finance)` → `M14D.5 (Pagination Cutover + Scheduled Worker)` → `M14D.6 (Concurrency & Reliability Tests)` → `M14D.7 (Frontend Wiring & Acceptance)`

---

## 6. Sub-Milestone Acceptance Criteria

- **M14D.2:** Every admin financial mutation writes an immutable `FinancialAuditLog`; `CancellationCharge` settles/waives atomically; zero provisional unvalidated settings remain.
- **M14D.3:** Passenger and Admin payment/refund list APIs pass role-isolation and pagination tests; Razorpay Test Mode order/verify/refund/webhook flow passes against sandbox or recorded fixtures.
- **M14D.4:** `get_payout_gateway` supports the approved provider without `NotImplementedError`; Admin can list all payouts and inspect driver payout methods/earnings/ledger.
- **M14D.5:** All 7 financial endpoints return `{ items, total, limit, offset }`; scheduled reconciliation worker runs cleanly with lease fencing.
- **M14D.6:** Full backend pytest suite passes on `rideflow_test` (`APP_ENV=testing`) with concurrency, idempotency, and RBAC assertions.
- **M14D.7:** Frontend `typecheck`, Vitest, production build, and live Chrome verification pass with no stale capability notices for implemented M14D features.
