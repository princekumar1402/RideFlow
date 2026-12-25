# RideFlow M14D — Financial Gap Master Tracker

**Branch:** `feat/m14-backend-completion`  
**Scope:** Payments, Refunds, Driver Payouts, Earnings Ledger, Financial Reconciliation, Financial Audit Trails, and Frontend Financial Integration  
**Status:** Read-Only Architecture Review Complete (M14D.1)

---

## 1. Gap Summary Matrix

| ID | Category | Priority | Summary | Existing M14 Ref |
|---|---|---|---|---|
| **FIN-001** | Financial Audit | **Critical** | Incomplete `FinancialAuditLog` coverage on admin financial mutations | `API-033` |
| **FIN-002** | Payout Provider | **Critical** | No real payout provider (`get_payout_gateway` raises `NotImplementedError`) | `API-031` |
| **FIN-003** | Payment Provider | **Critical** | Razorpay checkout & webhook untested against live sandbox; no webhook/reconcile background scheduler | `API-052`, `API-035` |
| **FIN-004** | Config / Policy | **High** | Provisional monetary constants (`DRIVER_COMMISSION_BPS`, cancel fees, payout minimums, cash deficit cap) | `API-053` |
| **FIN-005** | Cancellation Settlement | **High** | `CancellationCharge` (`PENDING`) has no settlement/waive flow; `CANCELLATION_SHARE_CREDIT` unused | `API-028` |
| **API-025** | Passenger Payments | **High** | Missing `GET /api/v1/payments` passenger payment history list endpoint | `API-025` |
| **API-032** | Admin Payouts | **High** | Missing `GET /api/v1/admin/payouts` historical payouts list (queue-only today) | `API-032` |
| **API-043** | Admin Finance | **High** | Missing `GET /api/v1/admin/payments` and `GET /api/v1/admin/refunds` global list endpoints | `API-043` |
| **API-011** | Admin Driver Finance | **High** | Missing `GET /api/v1/admin/drivers/{driver_id}/payout-methods` | `API-011` |
| **FIN-006** | Pagination Envelope | **Medium** | 7 financial/reconciliation list endpoints return flat arrays instead of `{ items, total, limit, offset }` | `API-034`, `API-046` |
| **API-026** | Passenger Refunds | **Medium** | Missing `GET /api/v1/refunds` passenger refund history list endpoint | `API-026` |
| **API-012** | Admin Driver Finance | **Medium** | Missing `GET /api/v1/admin/drivers/{driver_id}/earnings` and `/ledger` | `API-012` |
| **API-045** | Audit Filtering | **Medium** | Missing `created_from`/`created_to` date-range filters on `GET /admin/reconciliation/audit-logs` | `API-045` |
| **FIN-007** | Reconciliation Runtime | **Medium** | `ReconciliationRunType.SCHEDULED` defined, but no worker/cron executes pending payment/refund/payout/detection loops | `API-035` |
| **FIN-008** | Cash Deficit Gating | **Medium** | `PAYOUT_MAX_CASH_DEFICIT_PAISE` (`100000`) is defined in `config.py` but not enforced in dispatch/eligibility | `API-053` |
| **FIN-009** | Frontend Wiring | **Medium** | Existing backend endpoints (`POST /trips/{id}/payments`, `/verify`, `/payments/{id}/refunds`, `/admin/payout-methods/{id}/verify`, `/admin/drivers/{id}/adjustments`, `/reconcile`) are not wired in React UI | `API-027`, `API-029` |
| **API-029** | Payment Lookup | **Low** | Missing `GET /api/v1/payments/{payment_id}` direct lookup by payment UUID | `API-029` |
| **FIN-010** | Frontend Typing | **Low** | `PayoutProvider` missing `"razorpayx"`/`"disabled"`; `AdminPaymentRead`/`AdminRefundRead` use `string` instead of literal unions | — |
| **API-027** | Refund Policy | **Low** | Decide whether refunds stay Admin-only (recommended for M14) or add passenger dispute requests | `API-027` |

---

## 2. Detailed Issue Specifications

### `FIN-001` — Complete `FinancialAuditLog` Coverage Across All Financial Mutations (`API-033`)
- **Priority:** Critical
- **Existing Behavior:** Only `FinancialReconciliationAdminService.resolve_discrepancy` (and notification admin actions) write to `financial_audit_logs`. Admin balance adjustments (`POST /admin/drivers/{id}/adjustments`), payout method verification (`POST /admin/payout-methods/{id}/verify`), payout approval (`POST /admin/payouts/{id}/approve`), payout cancellation (`POST /admin/payouts/{id}/cancel`), online/cash refunds (`POST /payments/{id}/refunds`, `POST /trips/{id}/refunds/cash`), manual reconcile triggers (`POST /admin/payments/{id}/reconcile`, `POST /admin/refunds/{id}/reconcile`, `POST /admin/payouts/{id}/reconcile`), and manual reconciliation runs (`POST /admin/reconciliation/runs`) do not insert `FinancialAuditLog` rows.
- **Required Behavior:** Every admin-initiated financial state mutation or ledger/balance modification atomically writes an append-only `FinancialAuditLog` record in the same database transaction, capturing `actor_user_id`, `action`, `entity_type`, `entity_id`, `reason` (>= 10 chars or standardized descriptive audit reason), `before_state`, `after_state`, and scoped `idempotency_key`.
- **Dependencies:** None (existing `financial_audit_logs` table and `trg_financial_audit_logs_immutable` trigger already exist).
- **Acceptance Criteria:**
  - All 9 admin financial mutation paths create immutable `FinancialAuditLog` rows in the same commit as the mutation.
  - Idempotent retries do not fail on `uq_fin_audit_logs_action_entity_idem`.
  - Updates/deletes to `financial_audit_logs` remain blocked by PostgreSQL trigger.

### `FIN-002` — Production Payout Provider Integration & Fund-Account Tokenization (`API-031`)
- **Priority:** Critical
- **Existing Behavior:** `backend/app/modules/payments/payout_gateway.py` only implements `FakePayoutGatewayAdapter` (`"fake"`) and `"disabled"`. Calling `get_payout_gateway()` in staging/production or with `"bank_transfer"` raises `RuntimeError` or `NotImplementedError`. `DriverPayoutMethod` only stores `masked_account` and `account_holder_name` (no RazorpayX contact/fund-account IDs).
- **Required Behavior:** Implement the approved payout gateway strategy (Decision #6: **RazorpayX Payouts API** adapter implementing `PayoutGateway`, or **manual bank-batch + `/reconcile`** mode for zero-cost staging), add encrypted/tokenized fund-account reference fields on `driver_payout_methods` if RazorpayX is chosen, and verify `payout.processed`, `payout.failed`, and `payout.reversed` webhooks against `RazorpayPayoutGatewayAdapter`.
- **Dependencies:** Developer Decision #6 (`API-031`).
- **Acceptance Criteria:**
  - Staging/production startup passes `Settings.validate_payout_settings()` with the configured provider.
  - At-most-once `gateway_submission_started_at` + `submission_lease_token` fencing works identically with the real adapter.
  - No raw bank account numbers or PANs are logged or returned in API responses.

### `FIN-003` — Razorpay Online Checkout & Webhook Replay Verification (`API-052`)
- **Priority:** Critical
- **Existing Behavior:** `RazorpayGatewayAdapter` (`gateway.py`) and `WebhookService` (`webhooks.py`) are implemented and verified against `FakePaymentGatewayAdapter` and mocked `httpx` transports, with `POST /trips/{id}/payments` and `POST /trips/{id}/payments/verify` unwired in `PaymentsPage.tsx`.
- **Required Behavior:** Verify `RazorpayGatewayAdapter` order creation, checkout signature verification, `fetch_payment`, refund creation, and `POST /api/v1/webhooks/razorpay` raw-body HMAC verification against Razorpay Test Mode sandbox (without real money movement), and wire passenger online checkout + verification into `PaymentsPage.tsx`.
- **Dependencies:** Test-mode Razorpay credentials (`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`), `FIN-009`.
- **Acceptance Criteria:**
  - Sandbox order creation, signature verification, duplicate webhook `200` ack, and conflicting payload `409` rejection pass.
  - `PaymentsPage.tsx` initiates and verifies online payments in fake/sandbox mode cleanly.

### `FIN-004` — Finalize Provisional Monetary Defaults (`API-053`)
- **Priority:** High
- **Existing Behavior:** `backend/app/core/config.py` marks `DRIVER_COMMISSION_BPS` (`2000`), `FARE_CANCEL_GRACE_SECONDS` (`120`), `FARE_{STANDARD,PREMIUM,XL}_CANCEL_FEE_PAISE` (`5000`/`8000`/`10000`), `PAYOUT_MIN_AMOUNT_PAISE` (`10000`), and `PAYOUT_MAX_CASH_DEFICIT_PAISE` (`100000`) as `PROVISIONAL`.
- **Required Behavior:** Confirm final production values via owner sign-off (Decision #5) and add explicit startup validation ensuring positive non-zero/bounded values in production/staging.
- **Dependencies:** Developer Decision #5 (`API-053`).
- **Acceptance Criteria:** Settings updated/confirmed in `config.py` and `.env.example` with unit tests verifying bounds.

### `FIN-005` — Cancellation Charge Settlement & Driver Share Accounting (`API-028`)
- **Priority:** High
- **Existing Behavior:** `CancellationChargeService.compute_and_persist_charge` creates `CancellationCharge` (`PENDING` or `WAIVED`), but `settlement_status` is never transitioned to `SETTLED` or `DEDUCTED_FROM_REFUND`, `FareService.finalize_trip_fare` never includes unpaid cancellation fees (`cancellation_fee_paise` defaults to `0`), and `LedgerEntryType.CANCELLATION_SHARE_CREDIT` is never emitted.
- **Required Behavior:** Implement passenger cancellation-charge settlement (`POST /api/v1/trips/{trip_id}/cancellation-charge/pay`) and admin waive (`POST /api/v1/admin/trips/{trip_id}/cancellation-charge/waive` with `FinancialAuditLog`), and optionally credit driver share (`CANCELLATION_SHARE_CREDIT`) under canonical lock order `DriverProfile -> Trip -> Payment -> CancellationCharge`.
- **Dependencies:** `FIN-001`, `FIN-004`.
- **Acceptance Criteria:**
  - Settling or waiving transitions `CancellationCharge.settlement_status` atomically and idempotently.
  - Driver cancellation share (if enabled by policy) credits `DriverBalance` via `CANCELLATION_SHARE_CREDIT` with idempotency key `cancel_share:trip:{trip_id}`.

### `API-025` — Passenger Payment History List Endpoint (`GET /api/v1/payments`)
- **Priority:** High
- **Existing Behavior:** Absent. `PaymentsPage.tsx` fetches `GET /rides?status=completed` and resolves `GET /trips/rides/{ride_id}` + `GET /trips/{trip_id}/payment` per row.
- **Required Behavior:** Add `GET /api/v1/payments` (`require_passenger`, filters: `status`, `method`, `limit`, `offset`) returning `PaginatedResponse[PaymentRead]` ordered newest-first.
- **Dependencies:** `FIN-006`.
- **Acceptance Criteria:** Cross-passenger isolation (`403`/scoped to `current_user.id`), filters and pagination envelope verified.

### `API-032` — Admin Historical Payouts List (`GET /api/v1/admin/payouts`)
- **Priority:** High
- **Existing Behavior:** Only `GET /api/v1/admin/payouts/pending` exists; settled, failed, reversed, and cancelled payouts cannot be listed by admins.
- **Required Behavior:** Add `GET /api/v1/admin/payouts` (`require_admin`, filters: `status`, `driver_profile_id`, `manual_review_required`, `limit`, `offset`) returning `PaginatedResponse[DriverPayoutRead]`.
- **Dependencies:** `FIN-006`.
- **Acceptance Criteria:** Admin can inspect all payout states; non-admin receives `403`.

### `API-043` — Global Admin Payment & Refund Lists (`GET /api/v1/admin/payments`, `GET /api/v1/admin/refunds`)
- **Priority:** High
- **Existing Behavior:** Absent. `AdminPaymentsPage.tsx` requires exact `Trip ID` or `Refund ID` UUID lookup.
- **Required Behavior:** Add `GET /api/v1/admin/payments` (filters: `status`, `method`, `provider`, `trip_id`, `passenger_id`, `manual_review_required`) and `GET /api/v1/admin/refunds` (filters: `status`, `payment_id`, `manual_review_required`), returning `PaginatedResponse[...]`.
- **Dependencies:** `FIN-006`.
- **Acceptance Criteria:** Paginated lists work with filters; non-admin gets `403`.

### `API-011` — Admin Read Driver Payout Methods (`GET /api/v1/admin/drivers/{driver_id}/payout-methods`)
- **Priority:** High
- **Existing Behavior:** Absent. `AdminDriverDetailPage.tsx` shows `"Payout Account Read Unavailable"` even though `POST /admin/payout-methods/{method_id}/verify` exists.
- **Required Behavior:** Add `GET /api/v1/admin/drivers/{driver_id}/payout-methods` (`require_admin`) returning masked payout methods (`DriverPayoutMethodRead`) for that driver.
- **Dependencies:** None.
- **Acceptance Criteria:** Returns only masked accounts (`****4321`), never raw account numbers; `404` for unknown driver.

### `FIN-006` — Coordinated Pagination Envelope Cutover (`API-034`, `API-046`)
- **Priority:** Medium
- **Existing Behavior:** 7 financial endpoints return flat JSON arrays (`list_payment_refunds`, `list_my_earnings_ledger`, `list_my_payouts`, `list_pending_payouts`, `list_reconciliation_runs`, `list_discrepancies`, `list_financial_audit_logs`), forcing frontend pages to use `items.length === PAGE_SIZE` heuristics.
- **Required Behavior:** Convert all 7 endpoints to return `PaginatedResponse[T]` (`{ items, total, limit, offset }`) using `backend/app/schemas/pagination.py` (`limit: 1..100`, `offset >= 0`), and update frontend API clients, pages, and tests in sync.
- **Dependencies:** Developer Decision #7 (`API-034`, `API-046`).
- **Acceptance Criteria:** All 7 endpoints return `{ items, total, limit, offset }` and frontend pagination uses `offset + items.length < total`.

### `API-026` — Passenger Refund History List (`GET /api/v1/refunds`)
- **Priority:** Medium
- **Existing Behavior:** Absent. `RefundStatusPage.tsx` requires `Payment ID` or `Refund ID`.
- **Required Behavior:** Add `GET /api/v1/refunds` (`require_passenger`, filters: `status`, `limit`, `offset`) returning `PaginatedResponse[RefundRead]` scoped to `passenger_id == current_user.id`.
- **Dependencies:** `FIN-006`.
- **Acceptance Criteria:** Scoped to owning passenger; driver/outsider cannot read another user's refunds.

### `API-012` — Admin Read Driver Earnings & Ledger (`GET /api/v1/admin/drivers/{driver_id}/earnings`, `/ledger`)
- **Priority:** Medium
- **Existing Behavior:** Absent. Admin cannot view a driver's balance breakdown or ledger history before issuing adjustments or resolving balance drift.
- **Required Behavior:** Add `GET /api/v1/admin/drivers/{driver_id}/earnings` (`DriverEarningsSummaryRead`) and `GET /api/v1/admin/drivers/{driver_id}/ledger` (`PaginatedResponse[DriverLedgerEntryRead]`).
- **Dependencies:** `FIN-006`.
- **Acceptance Criteria:** Returns exact snapshot and append-only ledger entries for the requested `driver_profile_id`.

### `API-045` — Date-Range Filters on Financial Audit Logs
- **Priority:** Medium
- **Existing Behavior:** `GET /admin/reconciliation/audit-logs` supports `action`, `entity_type`, `entity_id`, `limit`, `offset` without date filtering.
- **Required Behavior:** Add optional `created_from: datetime | None` and `created_to: datetime | None` query parameters.
- **Dependencies:** None.
- **Acceptance Criteria:** Filters accurately on `FinancialAuditLog.created_at` (UTC) and validates `created_from <= created_to` (`422` otherwise).

### `FIN-007` — Scheduled Reconciliation & Webhook/Payout Recovery Worker Runtime (`API-035`)
- **Priority:** Medium
- **Existing Behavior:** `reconcile_pending_payments`, `reconcile_pending_refunds`, `reconcile_pending_payouts`, `recover_stuck_webhook_events`, and `FinancialReconciliationDetectionService` exist, but only run via manual CLI (`python -m app.modules.payments.reconcile`) or admin API. `ReconciliationRunType.SCHEDULED` has no worker loop.
- **Required Behavior:** Provide a dedicated worker entrypoint / Compose worker service (matching the M14B.1 worker pattern) that periodically executes payment/refund/payout gateway reconciliation, stuck webhook recovery, and `SCHEDULED` financial audit detection with distributed lease safety.
- **Dependencies:** `FIN-002`, `FIN-003`.
- **Acceptance Criteria:** Worker starts cleanly, respects lease TTLs (`FOR UPDATE SKIP LOCKED`), and shuts down gracefully without duplicating runs.

### `FIN-008` — Cash Deficit Dispatch Gating Enforcement (`PAYOUT_MAX_CASH_DEFICIT_PAISE`)
- **Priority:** Medium
- **Existing Behavior:** `PAYOUT_MAX_CASH_DEFICIT_PAISE = 100000` (₹1,000.00) is configured in `config.py` with comment *"Reserved for future cash-ride dispatch gating"*, but `DriverService._compute_blockers` / `DispatchService` do not check `DriverBalance` deficits.
- **Required Behavior:** Confirm policy in `FIN-004`; if enforced, block drivers whose negative `available_balance_paise` exceeds `PAYOUT_MAX_CASH_DEFICIT_PAISE` from going online or receiving cash rides, and expose the blocker in `GET /drivers/me/availability`.
- **Dependencies:** `FIN-004`.
- **Acceptance Criteria:** Driver with deficit > threshold is blocked cleanly with clear availability blocker message.

### `FIN-009` — Frontend Wiring for Existing & New M14D Financial Flows
- **Priority:** Medium
- **Existing Behavior:** `initiateTripOnlinePayment` / `verifyOnlinePayment`, admin refund creation (`POST /payments/{id}/refunds`, `POST /trips/{id}/refunds/cash`), manual reconcile triggers, payout method verification (`POST /admin/payout-methods/{id}/verify`), and admin driver ledger adjustments (`POST /admin/drivers/{id}/adjustments`) are not wired in UI.
- **Required Behavior:** Wire passenger payment history (`GET /payments`), online checkout/verify, refund history (`GET /refunds`), cancellation charge pay/waive, admin driver payout methods & ledger/adjustments, admin payment/refund lists & refund/reconcile actions, and `PaginatedResponse[T]` consumers.
- **Dependencies:** `FIN-001`–`FIN-006`, `API-011`, `API-012`, `API-025`, `API-026`, `API-032`, `API-043`.
- **Acceptance Criteria:** All capability notices for implemented features removed; Vitest + typecheck + build pass; live Chrome verification passes.

### `API-029` — Direct Payment Lookup (`GET /api/v1/payments/{payment_id}`)
- **Priority:** Low
- **Existing Behavior:** Payments can only be fetched by `trip_id` (`GET /trips/{trip_id}/payment`).
- **Required Behavior:** Add `GET /api/v1/payments/{payment_id}` (owning passenger or ADMIN) for direct lookup from audit logs, discrepancies, and refund pages.
- **Dependencies:** None.
- **Acceptance Criteria:** Owning passenger and Admin receive `200`; other users receive `403`; unknown ID returns `404`.

### `FIN-010` — Frontend Financial Type Narrowing
- **Priority:** Low
- **Existing Behavior:** `frontend/src/types/driver.ts` types `PayoutProvider` as `"fake" | "bank_transfer"`; `frontend/src/types/admin.ts` types `AdminPaymentRead.method`/`provider`/`status` and `AdminRefundRead.status` as `string`.
- **Required Behavior:** Align `PayoutProvider` with backend enum (`"fake" | "disabled" | "razorpayx" | "bank_transfer"`) and narrow `AdminPaymentRead` / `AdminRefundRead` unions.
- **Dependencies:** `FIN-002`.
- **Acceptance Criteria:** `npm run typecheck` passes with zero errors.

### `API-027` — Refund Initiation Policy (Admin-Only vs Passenger Dispute)
- **Priority:** Low
- **Existing Behavior:** Refunds are strictly Admin-initiated (`POST /payments/{id}/refunds`, `POST /trips/{id}/refunds/cash`), and `RefundStatusPage.tsx` documents this honestly.
- **Required Behavior:** Per M14.2 Decision #4, keep refunds Admin-initiated for M14 launch safety unless the owner explicitly requests a passenger `refund-disputes` workflow.
- **Dependencies:** Developer Decision #4 (`API-027`).
- **Acceptance Criteria:** Documented decision confirmed; no unauthorized refund initiation by passengers or drivers.
