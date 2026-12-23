# RideFlow M13.1 — Admin Backend API & Permission Audit

**Audit Scope:** Read-only inspection of `backend/app/api/v1/router.py`, `backend/app/modules/auth/dependencies.py`, `backend/app/modules/admin/`, `backend/app/modules/payments/`, `backend/app/modules/notifications/`, `backend/app/modules/rides/`, `backend/app/modules/dispatch/`, `backend/app/modules/trips/`, `backend/app/modules/users/`, and `backend/app/modules/fares/`.

---

## 1. Authentication, RBAC & Safety Controls

- **Auth Dependency (`backend/app/modules/auth/dependencies.py`):**
  - `get_current_user` (`L43-87`): Validates Bearer JWT, verifies user exists and `user.is_active == True` (`401` on invalid/expired token, `403` if inactive).
  - `require_admin = require_role(UserRole.ADMIN)` (`L113`): Enforces `current_user.role == UserRole.ADMIN`, returning `403 Forbidden` for `passenger` or `driver` tokens.
- **Self-Review Prevention (`backend/app/modules/admin/service.py:112-116`):** Admin driver/vehicle review actions (`approve`, `reject`, `suspend`, `reinstate`, `verify`) explicitly reject self-review (`403 Forbidden`).
- **Separation of Duties (`backend/app/modules/payments/reconciliation_admin.py`):** Discrepancy resolution enforces separation-of-duties (`403`) where applicable and requires `Idempotency-Key`.
- **Immutable Audit Logging:**
  - Driver & Vehicle admin mutations write `AdminAuditLog` atomically (`admin/service.py`).
  - Discrepancy resolution and Notification manual retry / uncertain resolution write `FinancialAuditLog` atomically.
  - Note: Payout approval/cancellation, refunds, and payment/payout reconciliation do **not** currently write `AdminAuditLog` or `FinancialAuditLog` entries.

---

## 2. Admin-Only Endpoints (`Depends(require_admin)`)

### 2.1 Core Admin Module (`backend/app/modules/admin/router.py`, `/api/v1/admin`)

| Method & Path | Query / Request Schema | Response Schema | Key Errors & Audit |
|---|---|---|---|
| `GET /api/v1/admin/status` | — | `AdminStatusResponse` (`status`, `user_id`, `role`) | `401`, `403` |
| `GET /api/v1/admin/drivers` | `approval_status`, `onboarding_status`, `availability_status`, `city`, `q`, `limit` (`1..100`, def `20`), `offset` (`>=0`) | `AdminDriverListResponse` (`items`, `total`, `limit`, `offset`) | `401`, `403`, `422` |
| `GET /api/v1/admin/drivers/{driver_id}` | — | `AdminDriverDetail` (includes `license_number`, `license_state`, `vehicles[]`) | `401`, `403`, `404` |
| `POST /api/v1/admin/drivers/{driver_id}/approve` | `AdminOptionalReasonRequest` (`reason?: str <=500`) | `AdminDriverDetail` | `401`, `403`, `404`, `409`, `422` + `AdminAuditLog` |
| `POST /api/v1/admin/drivers/{driver_id}/reject` | `AdminReasonRequest` (`reason: str 5..500`) | `AdminDriverDetail` | `401`, `403`, `404`, `409`, `422` + `AdminAuditLog` |
| `POST /api/v1/admin/drivers/{driver_id}/suspend` | `AdminReasonRequest` (`reason: str 5..500`) | `AdminDriverDetail` | `401`, `403`, `404`, `409` (`ON_TRIP`), `422` + `AdminAuditLog` |
| `POST /api/v1/admin/drivers/{driver_id}/reinstate` | `AdminReasonRequest` (`reason: str 5..500`) | `AdminDriverDetail` | `401`, `403`, `404`, `409`, `422` + `AdminAuditLog` |
| `GET /api/v1/admin/vehicles` | `verification_status`, `vehicle_type`, `is_active`, `driver_profile_id`, `q`, `limit` (`1..100`, def `20`), `offset` (`>=0`) | `AdminVehicleListResponse` (`items`, `total`, `limit`, `offset`) | `401`, `403`, `422` |
| `GET /api/v1/admin/vehicles/{vehicle_id}` | — | `AdminVehicleDetail` (includes `driver: AdminVehicleDriverSummary`) | `401`, `403`, `404` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/verify` | `AdminOptionalReasonRequest` (`reason?: str <=500`) | `AdminVehicleDetail` | `401`, `403`, `404`, `409`, `422` + `AdminAuditLog` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/reject` | `AdminReasonRequest` (`reason: str 5..500`) | `AdminVehicleDetail` | `401`, `403`, `404`, `409`, `422` + `AdminAuditLog` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/suspend` | `AdminReasonRequest` (`reason: str 5..500`) | `AdminVehicleDetail` | `401`, `403`, `404`, `409`, `422` + `AdminAuditLog` |
| `POST /api/v1/admin/vehicles/{vehicle_id}/reinstate` | `AdminReasonRequest` (`reason: str 5..500`) | `AdminVehicleDetail` | `401`, `403`, `404`, `409`, `422` + `AdminAuditLog` |
| `GET /api/v1/admin/audit-logs` | `action`, `target_type`, `admin_user_id`, `target_driver_profile_id`, `target_vehicle_id`, `limit` (`1..100`, def `50`), `offset` (`>=0`) | `AdminAuditLogListResponse` (`items`, `total`, `limit`, `offset`) | `401`, `403`, `422` |

### 2.2 Admin Payments, Refunds, Payouts & Reconciliation (`backend/app/modules/payments/router.py`)

| Method & Path | Query / Request Schema | Response Schema | Notes |
|---|---|---|---|
| `POST /api/v1/admin/payments/{payment_id}/reconcile` | — | `ReconciliationResultRead` | `409` lease conflict |
| `POST /api/v1/admin/refunds/{refund_id}/reconcile` | — | `RefundReconcileResultRead` | `409` lease conflict |
| `POST /api/v1/payments/{payment_id}/refunds` | Header `Idempotency-Key`; `RefundCreateRequest` (`amount_paise?`, `reason`) | `RefundRead` (`201`/`200`) | `409`, `422`, `502`, `504` |
| `POST /api/v1/trips/{trip_id}/refunds/cash` | Header `Idempotency-Key`; `CashRefundRequest` (`amount_paise?`, `reason`, `settlement_reference`) | `RefundRead` (`201`/`200`) | `409`, `422` |
| `POST /api/v1/admin/drivers/{driver_profile_id}/adjustments` | Header `Idempotency-Key`; `AdminLedgerAdjustmentRequest` (`amount_paise != 0`, `reason`) | `DriverLedgerEntryRead` (`201`/`200`) | Immutable ledger entry |
| `POST /api/v1/admin/payout-methods/{method_id}/verify` | `PayoutMethodVerifyRequest` (`status: verified \| rejected`) | `DriverPayoutMethodRead` | `409` if inactive |
| `GET /api/v1/admin/payouts/pending` | `limit=50`, `offset=0` | `list[DriverPayoutRead]` *(flat array)* | Pending queue only |
| `GET /api/v1/admin/payouts/{payout_id}` | — | `DriverPayoutRead` | `404` |
| `POST /api/v1/admin/payouts/{payout_id}/approve` | — | `DriverPayoutRead` | Sets `approved_by_user_id` |
| `POST /api/v1/admin/payouts/{payout_id}/cancel` | `PayoutCancelRequest?` (`reason`) | `DriverPayoutRead` | `409` if gateway started |
| `POST /api/v1/admin/payouts/{payout_id}/reconcile` | — | `PayoutReconcileResultRead` | `409` lease conflict |
| `POST /api/v1/admin/reconciliation/runs` | `ReconciliationRunCreateRequest?` (`dry_run`, `lookback_hours`, `batch_size`, `grace_seconds`) | `ReconciliationRunExecuteResponse` (`201`/`200`) | Persists run unless `dry_run` |
| `GET /api/v1/admin/reconciliation/runs` | `run_status`, `run_type`, `started_from`, `started_to`, `limit=50`, `offset=0` | `list[FinancialReconciliationRunRead]` *(flat array)* | Sorted `started_at DESC` |
| `GET /api/v1/admin/reconciliation/runs/{run_id}` | — | `FinancialReconciliationRunDetailRead` | `404` |
| `GET /api/v1/admin/reconciliation/discrepancies` | `disc_status`, `severity`, `discrepancy_code`, `entity_type`, `limit=50`, `offset=0` | `list[FinancialDiscrepancyRead]` *(flat array)* | Sorted `created_at DESC` |
| `GET /api/v1/admin/reconciliation/discrepancies/{discrepancy_id}` | — | `FinancialDiscrepancyDetailRead` | `404` |
| `POST /api/v1/admin/reconciliation/discrepancies/{discrepancy_id}/resolve` | Header `Idempotency-Key`; `DiscrepancyResolveRequest` (`action`, `reason 10..500`) | `FinancialDiscrepancyRead` | Writes `FinancialAuditLog` |
| `GET /api/v1/admin/reconciliation/audit-logs` | `action`, `entity_type`, `entity_id`, `admin_user_id`, `limit=50`, `offset=0` | `list[FinancialAuditLogRead]` *(flat array)* | Read-only |

### 2.3 Admin Notifications (`backend/app/modules/notifications/router.py`, `/api/v1/admin/notifications`)

| Method & Path | Query / Request Schema | Response Schema | Notes |
|---|---|---|---|
| `GET /api/v1/admin/notifications/deliveries` | `notification_id`, `recipient_user_id`, `category`, `channel`, `status`, `provider_name`, `created_from`, `created_to`, `limit=20`, `offset=0` | `AdminDeliveryPage` (`total`, `limit`, `offset`, `items`) | Sorted `created_at DESC` |
| `GET /api/v1/admin/notifications/deliveries/{delivery_id}` | — | `AdminDeliveryDetailRead` (includes `attempts[]`) | `404` |
| `GET /api/v1/admin/notifications/attempts` | `delivery_id`, `notification_id`, `category`, `event_type`, `provider_name`, `limit=20`, `offset=0` | `AdminDeliveryAttemptPage` (`total`, `limit`, `offset`, `items`) | Immutable attempt log |
| `GET /api/v1/admin/notifications/summary` | `lookback_hours` (`1..8760`, def `24`) | `AdminDeliverySummaryStats` (`lookback_hours`, `total`, `by_status`, `by_channel`, `by_category`) | KPI aggregation |
| `POST /api/v1/admin/notifications/deliveries/{delivery_id}/retry` | Header `Idempotency-Key`; `AdminDeliveryRetryRequest` (`reason 10..500`, `allow_dead_letter_override`) | `AdminDeliveryActionResponse` | Writes `FinancialAuditLog` |
| `POST /api/v1/admin/notifications/deliveries/{delivery_id}/resolve-uncertain` | Header `Idempotency-Key`; `AdminUncertainResolveRequest` (`resolution`, `reason 10..500`, `provider_message_id?`) | `AdminDeliveryActionResponse` | Writes `FinancialAuditLog` |

---

## 3. Shared Endpoints Accessible to Admin

- **Auth & Identity:** `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, `GET /api/v1/users/me`, `POST /api/v1/users/me/deactivate`.
- **Direct ID Lookup & Operations:** `GET /api/v1/dispatch/{dispatch_id}`, `GET /api/v1/dispatch/rides/{ride_id}`, `POST /api/v1/dispatch/{dispatch_id}/cancel`, `GET /api/v1/trips/{trip_id}`, `GET /api/v1/trips/rides/{ride_id}`, `POST /api/v1/trips/{trip_id}/cancel`, `GET /api/v1/trips/{trip_id}/driver-location`, `GET /api/v1/trips/{trip_id}/location-history`, `GET /api/v1/trips/{trip_id}/fare`, `GET /api/v1/trips/{trip_id}/payment`, `GET /api/v1/trips/{trip_id}/cancellation-charge`, `GET /api/v1/payments/{payment_id}/refunds`, `GET /api/v1/refunds/{refund_id}`.
- **Admin's Own User Notifications & WS:** `/api/v1/notifications/*`, `POST /api/v1/ws/tickets` (`user_notifications`, `trip_tracking`).

---

## 4. Missing & Unsupported Backend Capabilities

1. **No Admin Passenger / User Management:** No `GET /api/v1/admin/passengers` or `GET /api/v1/admin/users`, no user suspension/activation, no admin creation via API (`POST /auth/register` forbids `admin`).
2. **No Global Ride, Dispatch, or Trip List Endpoints:** `GET /api/v1/rides` is `require_passenger` only; `trips` and `dispatch` only support lookup by known `trip_id`, `ride_id`, or `dispatch_id`.
3. **No Global Payment, Refund, or Full Payout History Endpoints:** No `GET /api/v1/admin/payments`, no `GET /api/v1/admin/refunds`, and `/admin/payouts/pending` only lists pending payouts (no `GET /api/v1/admin/payouts` with status filter for settled/failed payouts).
4. **No Admin Driver Earnings / Ledger / Payout-Method Read Endpoints:** Only `POST /admin/drivers/{id}/adjustments` and `POST /admin/payout-methods/{id}/verify` exist; admins cannot list a driver's payout methods or ledger via admin endpoints.
5. **No Admin Profile Update or Password Change/Reset API:** `GET /api/v1/users/me` is read-only for admins (`PATCH /me` does not exist).
6. **No Driver Document Upload / Per-Document KYC API:** Driver verification is profile-field based (`license_number`, `license_state`, `license_country`, `license_expiry_date`), not uploaded document files.
7. **No Notification Worker Manual Trigger Endpoint:** `AdminWorkerRunRequest` schema exists in `notifications/schemas.py`, but no route is mounted.
