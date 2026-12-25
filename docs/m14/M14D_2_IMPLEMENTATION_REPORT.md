# RideFlow — M14D.2 Implementation & Verification Report

**Milestone:** M14D.2 — Financial Audit Completeness, Policy Configuration & Cancellation Settlement  
**Branch:** `feat/m14-backend-completion`  
**Isolated Test Environment:** `APP_ENV=testing`, Database `rideflow_test`, Redis  
**Date:** 2026-12-25  

---

## 1. Original Stall Diagnosis

During the initial full backend pytest run (`task-11749`, `364` collected items), execution progressed normally through `182/364` tests (`50%`, `test_admin_phase4.py` through `test_notifications_phase11c.py`, including `test_m14d2_audit_and_cancellation.py` `6/6` passed) and stalled at the first test of `tests/test_notifications_phase11d.py` (`test_user_notifications_ws_ticket_live_relay_isolation_and_cleanup`):

- **Process telemetry:** `python.exe` (PID `14028`) showed `0.0000s` CPU advance over a 3-second sample (`CPU1=454.96875`, `CPU2=454.96875`) with threads waiting in `UserRequest` / `EventPairLow` and no log output for >7.5 minutes.
- **Database & Redis state:** `pg_stat_activity` showed zero blocked PostgreSQL queries (`BLOCKERS: []`), but `notification_outbox_events` in `rideflow_test` contained **14,244 `pending`**, **191 `processing`**, and **12,579 `published`** orphaned rows left behind by prior test runs. Meanwhile, Redis held two active Pub/Sub `subscribe` connections (`idle=497s`) for the two WebSocket test users.
- **Later progression:** Before termination, `task-11749` eventually timed out on the WebSocket tests and emitted `FF.FF` for `test_notifications_phase11d.py`.

---

## 2. Process Termination Details

1. Checked `task-11749` via `manage_task(status)` and terminated it via `manage_task(kill)`.
2. Verified via `Get-CimInstance Win32_Process` that all `pytest` processes (PIDs `5204`, `33400`, `14028`) had exited (`NO_PYTEST_PROCESSES_RUNNING`).
3. Left Docker Desktop, PostgreSQL, and Redis untouched.

---

## 3. Database Cleanup Performed

Executed a guarded cleanup script against `rideflow_test` only (`assert os.environ.get("APP_ENV") == "testing"` and `assert url.rstrip("/").endswith("/rideflow_test")`):

- Temporarily disabled append-only triggers `trg_notification_delivery_attempts_no_update` and `trg_notification_delivery_attempts_no_delete` inside a single transaction and re-enabled both in `finally:`.
- Deleted only notification tables in FK-safe order:
  - `notification_delivery_attempts`: `18,851` rows deleted (`0` remaining)
  - `notification_deliveries`: `54,008` rows deleted (`0` remaining)
  - `notification_outbox_events`: `27,012` rows deleted (`0` remaining)
  - `notifications`: `27,012` rows deleted (`0` remaining)
- Unrelated financial, payment, trip, dispatch, and user tables were not modified.

---

## 4. Root Cause and Test Fix

### Root Cause
1. **FIFO outbox starvation:** Prior test suites enqueued notifications into `rideflow_test` without clearing `notification_outbox_events`, accumulating >14,000 `pending` rows. `test_user_notifications_ws_ticket_live_relay_isolation_and_cleanup` ran `NotificationOutboxRelay().run_once(batch_size=200)` up to 20 times (at most `4,000` FIFO rows), failing to reach newly enqueued test events; `test_outbox_relay_concurrency_fencing_retries_dead_letter_and_crash_recovery` (`batch_size=1`) also claimed stale backlog events instead of its test events.
2. **WebSocket keeper-thread teardown deadlock:** Daemon keeper threads `t1`/`t2` calling `ws_client.receive_json()` inside `TestClient` could remain blocked indefinitely on `receive_json()` when exiting `try ... finally` before `ws1`/`ws2` were closed, causing Starlette `WebSocketTestSession` teardown to hang.

### Test Fix (`backend/tests/test_notifications_phase11d.py`)
- Added an `autouse=True` fixture `_isolate_notification_outbox` that clears `notification_outbox_events` before each test in `test_notifications_phase11d.py` so stale outbox rows from earlier test suites cannot starve 11D relay tests.
- Updated `_service_ws` to check `stop_event.is_set()` before `ws_client.receive_json()` and ignore expected disconnect errors once `stop_event.is_set()` is set.
- Updated the `finally:` block to join `t1`/`t2` (`timeout=2.0`) and explicitly close `ws1`/`ws2` if either reader thread is still alive so blocked `receive_json()` calls unblock immediately.
- No production code was modified for this fix, and no tests or assertions were skipped or weakened.

---

## 5. Files Changed

### M14D.2 Implementation & Policy Configuration
- `.env.example` — Documented approved M14D.2 commission/cancellation defaults and provisional payout settings.
- `backend/app/core/config.py` — Marked approved M14D.2 defaults (`DRIVER_COMMISSION_BPS=2000`, `FARE_CANCEL_GRACE_SECONDS=120`, `FARE_STANDARD_CANCEL_FEE_PAISE=5000`, `FARE_PREMIUM_CANCEL_FEE_PAISE=8000`, `FARE_XL_CANCEL_FEE_PAISE=10000`), added bounded validation (`0 <= FARE_CANCEL_GRACE_SECONDS <= 3600`, `0 <= cancel_fee <= 1_000_000`), and preserved provisional payout guardrails (`PAYOUT_MIN_AMOUNT_PAISE=10000`, `PAYOUT_MAX_CASH_DEFICIT_PAISE=100000`).
- `backend/app/modules/payments/audit.py` *(new)* — Shared `normalize_audit_reason` and `record_financial_audit_log_in_tx` helper for atomic `FinancialAuditLog` persistence.
- `backend/app/modules/payments/earnings.py` — Recorded atomic `FinancialAuditLog` on `admin_adjust_balance`.
- `backend/app/modules/payments/payouts.py` — Recorded atomic `FinancialAuditLog` on `admin_verify_payout_method`, `approve_and_submit_payout`, and Admin `cancel_payout`.
- `backend/app/modules/payments/refunds.py` — Recorded atomic `FinancialAuditLog` on `create_online_refund` and `settle_cash_refund`.
- `backend/app/modules/payments/reconcile.py` — Added `actor_user_id` support and atomic `FinancialAuditLog` recording on `reconcile_payment`, `reconcile_refund`, and `reconcile_payout`.
- `backend/app/modules/payments/reconciliation_audit.py` — Recorded atomic `FinancialAuditLog` on persisted manual reconciliation runs (`trigger_reconciliation_run`) and excluded `policy_snapshot["admin_waived"] == True` from `CANCELLATION_CHARGE_MISMATCH`.
- `backend/app/modules/payments/reconciliation_admin.py` — Excluded `policy_snapshot["admin_waived"] == True` from `CANCELLATION_CHARGE_MISMATCH`.
- `backend/app/modules/payments/schemas.py` — Added `CancellationChargePayResponse` and `CancellationChargeWaiveRequest` (reason >= 10 non-whitespace chars).
- `backend/app/modules/fares/cancellation.py` — Set `provisional_policy=False` (`policy_version="m14d2_approved"`) and implemented `admin_waive_cancellation_charge` with canonical lock order `DriverProfile -> Trip -> Payment -> CancellationCharge` and atomic `FinancialAuditLog`.
- `backend/app/modules/payments/service.py` — Implemented `initiate_cancellation_charge_payment`, `settle_cancellation_charge_on_payment_capture_in_tx`, and capture-time cancellation settlement in `verify_online_payment` (without driver `CANCELLATION_SHARE_CREDIT`).
- `backend/app/modules/payments/webhooks.py` — Routed captured payments on `TripStatus.CANCELLED` trips to `settle_cancellation_charge_on_payment_capture_in_tx` instead of `EarningsService.record_trip_earning_in_tx`.
- `backend/app/modules/payments/router.py` — Added `POST /api/v1/trips/{trip_id}/cancellation-charge/pay` and `POST /api/v1/admin/trips/{trip_id}/cancellation-charge/waive`, and passed `admin_user.id` to manual payment/refund/payout reconcile calls.

### Tests & Documentation
- `backend/tests/test_m14d2_audit_and_cancellation.py` *(new)* — Focused suite covering FIN-001, FIN-004, FIN-005, and FIN-008.
- `backend/tests/test_payments_phase3.py`, `test_payments_phase4.py`, `test_payments_phase5b.py`, `test_payments_phase5c.py`, `test_payments_phase6a.py`, `test_payments_phase6b.py` — Updated test cleanup (`_cleanup`) for `FinancialAuditLog` immutability trigger handling and reconciliation audit log counts.
- `backend/tests/test_notifications_phase11d.py` — Fixed outbox backlog isolation and WebSocket keeper-thread teardown deadlock.
- `docs/m14/M14D_2_IMPLEMENTATION_REPORT.md` *(this report)*.

---

## 6. Notification Standalone Test Results

Command: `pytest tests/test_notifications_phase11d.py -v` (`APP_ENV=testing`, `rideflow_test`)  
Result: **5 passed in 17.84s** (`0` failed, `0` skipped).

---

## 7. M14D.2 Focused Test Results

Command: `pytest tests/test_m14d2_audit_and_cancellation.py -v` (`APP_ENV=testing`, `rideflow_test`)  
Result: **6 passed in 30.45s** (`0` failed, `0` skipped):
- `test_approved_monetary_defaults_and_bounds` — PASSED
- `test_all_9_admin_mutation_paths_write_atomic_audit_logs` — PASSED
- `test_audit_log_failure_rolls_back_domain_mutation` — PASSED
- `test_cancellation_charge_pay_verify_and_webhook_no_driver_credit` — PASSED
- `test_admin_waive_reconciliation_safety_and_pay_vs_waive_race` — PASSED
- `test_cash_deficit_does_not_block_driver_availability` — PASSED

---

## 8. Payment Regression Test Results

Command: `pytest tests/test_payments_phase2.py tests/test_payments_phase3.py tests/test_payments_phase3b.py tests/test_payments_phase3c_3d.py tests/test_payments_phase4.py tests/test_payments_phase5a.py tests/test_payments_phase5b.py tests/test_payments_phase5c.py tests/test_payments_phase6a.py tests/test_payments_phase6b.py -q` (`APP_ENV=testing`, `rideflow_test`)  
Result: **54 passed in 188.70s (0:03:08)** (`0` failed, `0` skipped).

---

## 9. Full Backend Suite Status

- Earlier run `task-11749` passed `182/364` tests (`test_admin_phase4.py` through `test_notifications_phase11c.py`, including `test_m14d2_audit_and_cancellation.py`) before hitting the `test_notifications_phase11d.py` deadlock diagnosed above.
- Per explicit user instruction, **re-running the complete backend pytest suite after the Stage 1–3 fixes was deferred to final M14 acceptance**.

---

## 10. Alembic & Git Diff Verification

- `alembic current`: `a14c3b0d9e07 (head)`
- `alembic heads`: `a14c3b0d9e07 (head)`
- `alembic check`: `No new upgrade operations detected.`
- `git diff --check`: exited with code `0`.

---

## 11. Approved Decisions, Remaining Failures & Limitations

- **Approved M14D.2 business decisions verified intact:**
  - Driver commission: `20%` (`DRIVER_COMMISSION_BPS=2000`)
  - Cancellation grace period: `120` seconds (`FARE_CANCEL_GRACE_SECONDS=120`)
  - Standard cancellation fee: ₹50 (`5000` paise)
  - Premium cancellation fee: ₹80 (`8000` paise)
  - XL cancellation fee: ₹100 (`10000` paise)
  - No driver `CANCELLATION_SHARE_CREDIT` on cancellation charge settlement
  - No new cash-deficit dispatch restriction (`FIN-008` verified in `DriverService._compute_blockers` and `test_cash_deficit_does_not_block_driver_availability`)
  - Payout minimum (`10000` paise) and cash-deficit cap (`100000` paise) remain provisional and unfinalized.
- **Limitations:**
  - Full backend pytest suite re-run after fixing `test_notifications_phase11d.py` is deferred to final M14 acceptance.

---

## 12. Git Status Confirmation

- Branch: `feat/m14-backend-completion`
- **All changes remain uncommitted and unstaged.** No `git add`, `git commit`, `git push`, `git merge`, or branch switches were performed.
