# RideFlow M18B.5 — Driver Earnings Period Breakdown Implementation Report

**Milestone:** M18B.5 — Driver Earnings Period Breakdown (`API-013` Part B)  
**Branch:** `main` (uncommitted working tree, following M18B.1–M18B.4)  
**Approved Migration Head:** `e18b4a0d9e11` (no new migration required)  
**Database Target Used for Verification:** Isolated `rideflow_test` (`APP_ENV=testing`)

---

## 1. Existing Financial Architecture

- **Immutable Ledger (`DriverLedgerEntry`):** Append-only, DB-trigger-protected (`trg_driver_ledger_entries_immutable`) signed integer-paise entries (`amount_paise != 0`, `created_at` UTC `TIMESTAMPTZ`).
- **Materialized Balance (`DriverBalance`):** Stores currency (`INR`) and `pending_earnings_paise`; `DriverBalanceSnapshot` (`compute_driver_balance_snapshot`) derives `lifetime_earned_paise`, `available_balance_paise`, `reserved_payout_paise`, `settled_payout_paise`, and `deficit_paise` from immutable ledger entries and payouts.
- **Existing Earnings Endpoints Preserved:** `GET /api/v1/drivers/me/earnings/summary` and `GET /api/v1/drivers/me/earnings/ledger` remain unchanged.

---

## 2. Ledger Entry Semantics

Preserves `_EARNING_ENTRY_TYPES` defined in `backend/app/modules/payments/models.py`:

| `LedgerEntryType` | Sign | Included in Period Earnings? | Meaning |
|---|---|---|---|
| `trip_earning_credit` | `+` | Yes | Net driver earning on online trip (`gross_fare - platform_fee - commission`) |
| `cash_commission_debit` | `-` | Yes | Platform fee + commission debit on cash trip |
| `refund_reversal_debit` | `-` | Yes | Driver earning reversal on online refund |
| `cash_refund_credit` | `+` | Yes | Cash commission credit on cash refund |
| `cancellation_share_credit` | `+` | Yes | Driver share of cancellation charge |
| `admin_adjustment` | `+/-` | Yes | Admin manual balance adjustment |
| `payout_reserve_debit` | `-` | **No** | Payout reservation cash-flow movement |
| `payout_release_credit` | `+` | **No** | Payout failure/reversal release cash-flow movement |

- **`total_earnings_paise`**: Net driver earnings (`SUM(amount_paise)` over `_EARNING_ENTRY_TYPES`), matching `lifetime_earned_paise` semantics.
- **`gross_credits_paise`**: `SUM(amount_paise WHERE amount_paise > 0)` over `_EARNING_ENTRY_TYPES`.
- **`deductions_and_reversals_paise`**: `SUM(amount_paise WHERE amount_paise < 0)` over `_EARNING_ENTRY_TYPES` (`<= 0`).

---

## 3. Earnings Aggregation Methodology

To avoid loading historical ledger rows into Python memory and prevent join-induced duplicate counting:
1. **`DriverEarningsAnalyticsRepository.aggregate_daily_ledger_earnings`** queries `driver_ledger_entries` directly using SQL `GROUP BY DATE(timezone('Asia/Kolkata', created_at))` with `SUM` + `CASE` expressions over `_EARNING_ENTRY_TYPES` inside `[window_start_utc, window_end_utc)`.
2. **`DriverEarningsAnalyticsRepository.aggregate_daily_completed_trips`** queries `trips` directly using `COUNT(trips.id)` grouped by `DATE(timezone('Asia/Kolkata', completed_at))` for `TripStatus.COMPLETED`.
3. **`DriverAvailabilitySessionRepository.list_overlapping_window` + `compute_online_hours_from_sessions`** (M18B.4) computes exact per-IST-day `online_seconds`.
4. **`DriverEarningsAnalyticsService`** rolls up the resulting daily buckets into `daily`, `weekly`, or `monthly` periods (`<= 366` days max).

---

## 4. Daily / Weekly / Monthly Reporting

- **`daily`**: One bucket per IST calendar date (`period_start == period_end`). Default range: trailing 7 IST days inclusive.
- **`weekly`**: Contiguous IST ISO weeks (`Monday`–`Sunday`), clipped to `[date_from, date_to]`. Default range: trailing 4 ISO weeks including current week.
- **`monthly`**: Contiguous IST calendar months, clipped to `[date_from, date_to]`. Default range: trailing 6 IST calendar months including current month.
- **Empty periods:** Included with `0` earnings, `0` trips, `0` online seconds, and `earnings_per_online_hour_paise = None`.

---

## 5. IST Calculations

- `ist_day_window_utc(resolved_from, resolved_to)` converts inclusive `Asia/Kolkata` dates into half-open UTC bounds `[start_utc, end_utc)`.
- SQL aggregation groups ledger `created_at` and trip `completed_at` via `timezone('Asia/Kolkata', ...)`, matching M18B.4 `IST_ZONE` (`+05:30`) boundaries so late-night IST events (e.g., `23:30 IST` = `18:00 UTC`) fall on the exact IST calendar date and month.

---

## 6. Online-Hours Integration

- Reuses M18B.4 `DriverAvailabilitySessionRepository` and `compute_online_hours_from_sessions()` without altering session storage.
- Cross-midnight and cross-period sessions are split at IST midnight; active open sessions (`ended_at IS NULL`) are clipped at evaluation `now_utc` without mutating DB records.
- `compute_earnings_per_online_hour_paise(total_earnings_paise, online_seconds)` computes `ROUND_HALF_UP((total_earnings_paise * 3600) / online_seconds)` when `online_seconds > 0`, and returns `None` when `online_seconds <= 0` (no division by zero).

---

## 7. Completed-Trip Counting

- Counts only `Trip.status == TripStatus.COMPLETED` with non-null `Trip.completed_at` in `[window_start_utc, window_end_utc)` scoped to `driver_profile_id`.
- Cancelled, created, accepted, and in-progress trips are excluded; querying `trips` independently of `driver_ledger_entries` and `driver_availability_sessions` prevents fan-out multiplication.

---

## 8. API Changes

- **New Endpoint:** `GET /api/v1/drivers/me/analytics/earnings` (`backend/app/modules/drivers/router.py`)
  - Query params: `granularity` (`daily | weekly | monthly`, default `daily`), `date_from` (`YYYY-MM-DD`), `date_to` (`YYYY-MM-DD`).
  - Authorization: `require_driver` (`401` unauthenticated, `403` non-driver/inactive, `404` missing driver profile, `422` inverted or `> 366`-day range).
  - Driver identity is derived exclusively from `current_driver.id`.
- **New Schemas (`backend/app/modules/payments/schemas.py`):**
  - `EarningsAnalyticsGranularity`
  - `DriverEarningsPeriodItem`
  - `DriverEarningsAnalyticsRead`

---

## 9. Files Modified and Created

### Created
- `backend/app/modules/payments/analytics.py`
- `backend/tests/test_m18b5_driver_earnings_analytics.py`
- `docs/m18b/M18B_5_DRIVER_EARNINGS_BREAKDOWN_IMPLEMENTATION_REPORT.md`

### Modified
- `backend/app/modules/payments/schemas.py`
- `backend/app/modules/drivers/router.py`

---

## 10. Tests and Actual Results (`rideflow_test`)

Command executed:
```powershell
$env:APP_ENV = 'testing'
.\.venv\Scripts\pytest.exe tests/test_m18b5_driver_earnings_analytics.py tests/test_m18b4_driver_online_hours.py tests/test_payments_phase5b.py tests/test_m14d4_manual_payouts_and_driver_finance.py tests/test_trips_phase4.py -v
```

Result: **26 passed, 0 failed in 54.36s**:
- `tests/test_m18b5_driver_earnings_analytics.py`: **3 passed**
  - `test_earnings_per_online_hour_zero_safety`
  - `test_daily_weekly_monthly_earnings_ist_boundaries_and_ledger_semantics`
  - `test_earnings_analytics_open_session_auth_and_validation`
- `tests/test_m18b4_driver_online_hours.py`: **5 passed**
- `tests/test_payments_phase5b.py`: **4 passed**
- `tests/test_m14d4_manual_payouts_and_driver_finance.py`: **2 passed**
- `tests/test_trips_phase4.py`: **12 passed**

---

## 11. Known Limitations

- Backend-only milestone (`M18B.5`); frontend earnings dashboard consumption is deferred.
- `DriverEarningsPeriodItem.earnings_per_online_hour_paise` uses integer paise per online hour (`ROUND_HALF_UP` from exact `online_seconds`) and is `null` when `online_seconds == 0`.
- `DriverBalance.currency` defaults to `"INR"` if no `DriverBalance` row exists yet for the driver.

---

## 12. Git Status

- `git diff --check`: **0 issues**.
- All M18B.1–M18B.5 changes remain uncommitted on `main`; unrelated untracked files (`docs/m13/`, `docs/m17/`, `docs/stitch/`, `frontend/tsconfig*.tsbuildinfo`) remain preserved.
