# RideFlow M13.1 — Admin Frontend Implementation Roadmap

**Branch:** `feat/m13-admin-frontend`
**Prerequisite Baseline:** M12.8 verified on `main` (`0471dba`: 82 frontend tests, 325 backend tests, typecheck & build passing).

---

## 1. Architecture Reuse Strategy

The Admin Application will be built strictly inside `frontend/src/` without duplicating infrastructure:
- **Authentication & Guards:** Reuse `AuthContext`, `AdminLoginPage` (`/admin/login`), and `ProtectedRoute` (`allowedRoles={["admin"]}`, `loginPath="/admin/login"`).
- **HTTP Client:** Reuse `apiClient` (`frontend/src/api/client.ts`) with existing Bearer injection and single-flight refresh.
- **State & Caching:** Reuse `queryClient` (TanStack Query) with `driver`/`passenger`-style query key factories (`adminQueryKeys`) and `shouldRetryAdminQuery` (no retries on `401`/`403`/`404`).
- **Real-time Notifications:** Reuse `useNotificationWs` in `AdminLayout` for the admin's own notification bell/unread badge (single WS connection per authenticated session).
- **UI & Utilities:** Reuse `Badge`, `Button`, `Card`, `formatInrFromPaise`, `extractApiErrorMessage`, and design tokens from `tailwind.config.ts` / `index.css`.

---

## 2. Recommended M13 Sub-Milestones

### M13.2A — Admin Shell, Foundation, Dashboard & Profile
- **Scope:**
  - `frontend/src/types/admin.ts`
  - `frontend/src/api/admin/` (`client` modules: `dashboard.ts`, `drivers.ts`, `vehicles.ts`, `payouts.ts`, `reconciliation.ts`, `notifications.ts`, `audit.ts`, `operations.ts`)
  - `frontend/src/lib/adminValidation.ts` (Zod schemas for reason lengths `5..500` / `10..500`, ledger adjustment `amount_paise != 0`, refund `amount_paise > 0`, UUID lookup)
  - `frontend/src/layouts/AdminLayout.tsx` (responsive sidebar, mobile drawer, topbar, breadcrumbs, notification badge, sign out)
  - `frontend/src/pages/admin/AdminDashboardPage.tsx` (replaces `AdminHomePage` placeholder; connects real `/admin/drivers`, `/admin/vehicles`, `/admin/payouts/pending`, `/admin/reconciliation/*`, `/admin/notifications/summary`, `/admin/audit-logs`, plus explicit notice for unsupported ride/trip/passenger KPIs)
  - `frontend/src/pages/admin/AdminProfilePage.tsx` (identity via `GET /users/me`, session info, logout, deactivation confirmation, explicit notice for missing `PATCH /users/me` & password reset)
  - Route wiring in `frontend/src/app/router.tsx`
- **Tests:** `adminFoundation.test.tsx` (role protection, AdminLayout, dashboard KPIs/notices, profile).

### M13.2B — Driver & Vehicle Review Queues
- **Scope:**
  - `AdminDriversPage.tsx` (`/admin/drivers`) — search (`q`, `city`), status filters, pagination (`limit`/`offset`).
  - `AdminDriverDetailPage.tsx` (`/admin/drivers/:driverId`) — profile/license view, vehicle links, `approve`/`reject`/`suspend`/`reinstate` with reason modal, self-review `403` handling, explicit notice for unsupported document uploads and missing admin payout-method read.
  - `AdminVehiclesPage.tsx` (`/admin/vehicles`) — search (`q`), type/status/active filters, pagination.
  - `AdminVehicleDetailPage.tsx` (`/admin/vehicles/:vehicleId`) — vehicle specs + driver summary, `verify`/`reject`/`suspend`/`reinstate` with reason modal.
- **Tests:** `adminDriversVehicles.test.tsx`.

### M13.2C — Payouts, Financial Reconciliation & Discrepancies
- **Scope:**
  - `AdminPayoutsPage.tsx` (`/admin/payouts`) — pending queue (`/admin/payouts/pending`), payout detail panel, `approve`/`cancel`/`reconcile`, payout method verification (`/admin/payout-methods/{id}/verify`), driver ledger adjustment form (`Idempotency-Key`), explicit notice that historical settled payouts lack a list endpoint.
  - `AdminReconciliationPage.tsx` (`/admin/reconciliation`) — trigger run (`dry_run` toggle + parameters), runs list + detail panel.
  - `AdminDiscrepanciesPage.tsx` (`/admin/discrepancies`) — master-detail discrepancy list + resolution form (`action`, `reason` 10..500, `Idempotency-Key`, separation-of-duties `403` handling).
- **Tests:** `adminFinance.test.tsx` (INR formatting, idempotency reuse/reset, conflict & 403 handling).

### M13.2D — Notification Delivery Monitoring & Audit Logs
- **Scope:**
  - `AdminNotificationsPage.tsx` (`/admin/notifications`) — `summary` KPI cards (`lookback_hours` selector), `deliveries` & `attempts` tabs with filters/pagination, delivery detail drawer with attempts, manual `retry` (`allow_dead_letter_override`, `reason` 10..500, `Idempotency-Key`) and `resolve-uncertain` (`resolution`, `reason`, `Idempotency-Key`).
  - `AdminAuditLogsPage.tsx` (`/admin/audit-logs`) — tabbed viewer for `AdminAuditLog` (`/admin/audit-logs`) and `FinancialAuditLog` (`/admin/reconciliation/audit-logs`) with filter controls and pagination.
- **Tests:** `adminNotificationsAudit.test.tsx`.

### M13.2E — Operations Lookup Consoles & Unsupported Screen Placeholders
- **Scope:**
  - `AdminTripsLookupPage.tsx` (`/admin/trips`), `AdminDispatchesLookupPage.tsx` (`/admin/dispatches`), `AdminPaymentsLookupPage.tsx` (`/admin/payments`) — real ID-lookup workflows (`GET /trips/{id}`, `GET /dispatch/{id}`, `GET /trips/{id}/payment`, cancel trip/dispatch, initiate online/cash refund with `Idempotency-Key`, reconcile payment/refund) paired with clear notices that global list endpoints do not exist.
  - `AdminPassengersPage.tsx` (`/admin/passengers`) — clear `Requires Future Backend Support` empty/preview page (no fake passenger records).
- **Tests:** `adminOperationsLookup.test.tsx`.

### M13.2F — Admin Integration, Regression & End-to-End Verification
- **Scope:** Full frontend suite, TypeScript typecheck, production build, full backend pytest suite against `rideflow_test`, and browser E2E verification (with safe test admin credentials if available, or documented as blocked if no admin account exists).

---

## 3. Backend Dependencies & Deferred Capabilities

If full parity with the 17 Stitch screens is desired in a future backend milestone (M13.B / M14), the following endpoints would be required:
1. `GET /api/v1/admin/passengers` and user suspension endpoints.
2. `GET /api/v1/admin/rides`, `GET /api/v1/admin/dispatches`, `GET /api/v1/admin/trips` global paginated list endpoints.
3. `GET /api/v1/admin/payouts` (all statuses), `GET /api/v1/admin/payments`, `GET /api/v1/admin/refunds`.
4. `GET /api/v1/admin/drivers/{id}/payout-methods` & `.../ledger`.
5. `PATCH /api/v1/users/me` and password change/reset APIs.
6. Driver/vehicle KYC document storage & per-document verification endpoints.

---

## 4. Risks & Blockers

1. **Flat-array vs. Envelope Pagination:** Core Admin endpoints (`/admin/drivers`, `/admin/vehicles`, `/admin/audit-logs`, `/admin/notifications/deliveries`, `/admin/notifications/attempts`) return `{ items, total, limit, offset }`, whereas Payment/Reconciliation endpoints (`/admin/payouts/pending`, `/admin/reconciliation/runs`, `/admin/reconciliation/discrepancies`, `/admin/reconciliation/audit-logs`) return **flat arrays** without `total`. `PaginationBar` must support both patterns cleanly (including `Previous` on empty pages when `offset > 0`).
2. **Idempotency-Key Requirements:** `POST /payments/{id}/refunds`, `POST /trips/{id}/refunds/cash`, `POST /admin/drivers/{id}/adjustments`, `POST /admin/reconciliation/discrepancies/{id}/resolve`, `POST /admin/notifications/deliveries/{id}/retry`, and `.../resolve-uncertain` all require `Idempotency-Key` headers. Every mutation must reuse the same key on retry and reset on success or input change.
3. **E2E Admin Account Availability:** `POST /auth/register` forbids creating `admin` accounts. Browser E2E verification of Admin routes requires an existing seeded/development admin account in `rideflow_test`.
