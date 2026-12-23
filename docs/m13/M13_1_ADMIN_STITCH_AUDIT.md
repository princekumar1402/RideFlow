# RideFlow M13.1 — Admin Stitch Design Audit

**Branch:** `feat/m13-admin-frontend`
**Base Commit:** `0471dba` (`Merge pull request #3 from princekumar1402/feat/m12-cors-configuration`)
**Audit Scope:** Complete read-only inspection of `docs/stitch/` (41 exported HTML screens + `rideflow_design_system.md`).

---

## 1. Stitch Export Screen Count Summary

| Batch Folder | Exact Path Prefix | Total HTML Screens | Other Files | Admin Screens |
|---|---|---:|---:|---:|
| `batch-1` | `docs/stitch/batch-1/stitch_rideflow_platform_design_system/` | 15 | `rideflow_design_system.md` | **1** (`admin_dashboard`) |
| `batch-2` | `docs/stitch/batch-2/stitch_rideflow_platform_design_system/` | 15 | 0 | **5** (`admin_login`, `admin_driver_management`, `admin_driver_details_approval`, `admin_driver_verification_documents`, `admin_vehicle_management`) |
| `bacth-3` *(sic)* | `docs/stitch/bacth-3/` | 11 | 0 | **11** (all screens in `bacth-3`) |
| **Total** | `docs/stitch/` | **41** | **1 MD** | **17 Admin screens** |

---

## 2. Design System & Shared Admin Shell

### 2.1 Design Tokens (`rideflow_design_system.md`)
All 17 Admin screens share the light-mode design system already configured in `frontend/tailwind.config.ts` and `frontend/src/index.css`:
- **Colors:** `background: #F8FAFC`, `surface: #FFFFFF`, `surface-subtle: #F1F5F9`, `border: #E2E8F0`, `border-strong: #CBD5E1`, `primary: #2563EB`, `primary-hover: #1D4ED8`, `primary-container: #DBE1FF`, `on-primary-container: #003EA8`, `on-surface: #0F172A`, `secondary-text: #64748B`, semantic `success` (`#16A34A` / `#C5FFC8`), `warning` (`#D97706` / `#FFEDE3`), `danger` (`#DC2626` / `#FFEDEA`).
- **Typography:** `Inter` (`display`, `headline`, `title`, `body`, `label`) + `Source Code Pro` (`mono`) with `tabular-nums` for currency (`₹`), IDs, dates, and counters.
- **Spacing & Radii:** `gutter-xs: 4px`, `gutter-sm: 8px`, `gutter-md: 16px`, `gutter-lg: 24px`, `gutter-xl: 32px`, `section: 40px`; radii `sm: 6px`, `DEFAULT: 8px`, `md: 12px`, `lg: 16px`, `full: 9999px`.

### 2.2 Shared Admin Layout (`AdminLayout`)
16 of the 17 Admin screens (all except `admin_login`) share an identical shell:
- **Left Sidebar (`w-64`, `hidden lg:flex`):**
  - Brand header (`h-16`): RideFlow logo + `Admin` badge.
  - 8 primary navigation items:
    1. `Dashboard` (`/admin`)
    2. `Drivers` (`/admin/drivers`) + pending count badge
    3. `Vehicles` (`/admin/vehicles`) + pending count badge
    4. `Payouts` (`/admin/payouts`) + pending count badge
    5. `Reconciliation` (`/admin/reconciliation`)
    6. `Discrepancies` (`/admin/discrepancies`) + open count badge
    7. `Notifications` (`/admin/notifications`)
    8. `Audit Logs` (`/admin/audit-logs`)
  - Secondary / lookup / preview pages (`Passengers`, `Dispatches`, `Trips`, `Payments`, `Profile & Settings`) are linked contextually or from the topbar user menu rather than cluttering the primary sidebar.
  - Sidebar footer: `API Connected` status pill + `Sign out` button (`/admin/login`).
- **Sticky Topbar (`h-16`):** Mobile drawer toggle, breadcrumb (`Admin / <Section>`), notification bell link (`/admin/notifications`), and Admin user menu linking to `/admin/profile`.
- **Mobile Navigation Drawer:** Overlay drawer for viewports `< lg`.

---

## 3. Complete Admin Screen Inventory (17 Screens)

### Batch 1 (1 Screen)

1. **`admin_dashboard`** (`docs/stitch/batch-1/stitch_rideflow_platform_design_system/admin_dashboard/code.html`)
   - **Title / Heading:** `Admin Dashboard — RideFlow` / `Operations Overview`
   - **Functionality:** Central operations console aggregating pending driver/vehicle/payout counts, open discrepancies, latest reconciliation run status, notification delivery summary, and recent admin audit logs. Explicitly displays a notice that live global ride/trip/passenger volume metrics are unsupported by backend APIs.
   - **UI Elements:** `Run Reconciliation` CTA; 4 KPI cards (`Pending Driver Approvals`, `Pending Vehicle Verifications`, `Pending Payouts`, `Open Discrepancies`); API gap banner; 2-column monitoring cards (`Financial Reconciliation Status`, `Notification Delivery Monitoring`); `Recent Admin Audit Activities` table (`Audit ID`, `Actor`, `Action`, `Target`, `Timestamp`).

### Batch 2 (5 Screens)

2. **`admin_login`** (`docs/stitch/batch-2/stitch_rideflow_platform_design_system/admin_login/code.html`)
   - **Title / Heading:** `Admin Login — RideFlow` / `Operations Console Sign In`
   - **Status:** **Already implemented** in `frontend/src/pages/auth/AdminLoginPage.tsx` (M12.2).
   - **UI Elements:** Centered auth card, `Administrator access required` error banner, email/password inputs with visibility toggle, `Sign In to Console` button, link to `/login`.

3. **`admin_driver_management`** (`docs/stitch/batch-2/stitch_rideflow_platform_design_system/admin_driver_management/code.html`)
   - **Title / Heading:** `Driver Management — RideFlow Admin` / `Driver Management`
   - **Functionality:** Searchable, filterable, paginated driver onboarding and status queue linking to individual driver detail/review.
   - **UI Elements:** 4 KPI cards (`Total Registered Drivers`, `Pending Approvals`, `Online & Available`, `On Active Trip`); search input (`q`) + verification status & availability `<select>` filters; table (`Driver`, `Contact & City`, `Verification`, `Availability`, `Submitted`, `Actions`); pagination controls; loading skeleton & empty state.

4. **`admin_driver_details_approval`** (`docs/stitch/batch-2/stitch_rideflow_platform_design_system/admin_driver_details_approval/code.html`)
   - **Title / Heading:** `Driver Details & Approval — RideFlow Admin` / `Arjun Nair` (`Drivers / DRV-2849`)
   - **Functionality:** Inspect driver profile, license metadata, registered vehicles, and approve/reject/suspend/reinstate actions with reason capture.
   - **UI Elements:** Summary header card with `Approve Driver` & `Reject Driver` buttons, inline rejection reason `<textarea>` drawer, success/error banners, `Identity & License Details` `<dl>`, `Registered Vehicles` cards (linking to vehicle verification), `Payout Settlement Account` card, `Verification Checklist` card.

5. **`admin_driver_verification_documents`** (`docs/stitch/batch-2/stitch_rideflow_platform_design_system/admin_driver_verification_documents/code.html`)
   - **Title / Heading:** `Driver Verification & Document Review — RideFlow Admin` / `Driver Verification & Document Review`
   - **Functionality:** Side-by-side KYC/license document review workspace.
   - **UI Elements:** Left document queue (`Commercial Driving License`, `Aadhaar / PAN KYC`, `Police Clearance Certificate`); right inspection canvas with checklist checkboxes (`Name matches Aadhaar & profile`, `Commercial badge clearly legible`) and `Flag & Reject Document` / `Mark Document Verified` buttons.
   - **Backend Note:** Backend has no document-upload/per-document verification API; driver approval/rejection operates at the `DriverProfile` level (`license_number`, `license_state`, `license_country`, `license_expiry_date`).

6. **`admin_vehicle_management`** (`docs/stitch/batch-2/stitch_rideflow_platform_design_system/admin_vehicle_management/code.html`)
   - **Title / Heading:** `Vehicle Management — RideFlow Admin` / `Vehicle Management`
   - **Functionality:** Fleet vehicle queue with search, vehicle type filter, verification status filter, and pagination.
   - **UI Elements:** Search input (`q`), Category `<select>`, Verification Status `<select>`; table (`Vehicle`, `Registration`, `Assigned Driver`, `Insurance Expiry`, `Status`, `Action`); pagination footer.

### Batch 3 (`bacth-3` — 11 Screens)

7. **`admin_vehicle_verification_approval`** (`docs/stitch/bacth-3/admin_vehicle_verification_approval/code.html`)
   - **Title / Heading:** `Vehicle Verification & Approval — RideFlow Admin` / `Maruti Suzuki Ertiga`
   - **Functionality:** Inspect vehicle specs and assigned driver summary; verify/reject/suspend/reinstate vehicle.
   - **UI Elements:** Summary header (`Approve Vehicle`, `Reject Vehicle`), inline feedback banner, 2-column grid (`Vehicle Specifications`, `RC, Permit & Insurance Documents`).

8. **`admin_passenger_management`** (`docs/stitch/bacth-3/admin_passenger_management/code.html`)
   - **Title / Heading:** `Passenger Management — RideFlow Admin` / `Passenger Management`
   - **Functionality:** Design preview for passenger directory (`Requires Future Backend Support`). Explicitly notes `GET /api/v1/admin/passengers` does not exist.
   - **UI Elements:** `Requires Future Backend Support` badge, notice banner, search/status filters, sample preview table with disabled `API Pending` actions.

9. **`admin_dispatch_monitoring`** (`docs/stitch/bacth-3/admin_dispatch_monitoring/code.html`)
   - **Title / Heading:** `Dispatch Monitoring — RideFlow Admin` / `Dispatch Monitoring`
   - **Functionality:** Direct lookup by `dispatch_id` (`GET /api/v1/dispatch/{dispatch_id}`) and notice that global `GET /api/v1/admin/dispatches` does not exist.
   - **UI Elements:** `Global List Requires Future Backend` badge, lookup `<form>` (`Lookup by Dispatch ID` + `Fetch Dispatch`), sample preview table.

10. **`admin_ride_trip_monitoring`** (`docs/stitch/bacth-3/admin_ride_trip_monitoring/code.html`)
    - **Title / Heading:** `Ride & Trip Monitoring — RideFlow Admin` / `Ride & Trip Monitoring`
    - **Functionality:** Direct lookup by `trip_id` (`GET /api/v1/trips/{trip_id}`, plus `fare`, `payment`, `driver-location`) and notice that global `/admin/rides` and `/admin/trips` lists do not exist.
    - **UI Elements:** `Global List Requires Future Backend` badge, lookup `<form>` (`Lookup by Trip ID` + `Fetch Trip`), sample preview table.

11. **`admin_payment_management`** (`docs/stitch/bacth-3/admin_payment_management/code.html`)
    - **Title / Heading:** `Payment Management — RideFlow Admin` / `Payment Management`
    - **Functionality:** Design preview noting global `GET /api/v1/admin/payments` is unavailable, linking to Financial Reconciliation.
    - **UI Elements:** `Requires Future Backend Support` badge, notice banner with link to Reconciliation, sample preview table.

12. **`admin_payout_management`** (`docs/stitch/bacth-3/admin_payout_management/code.html`)
    - **Title / Heading:** `Payout Management — RideFlow Admin` / `Payout Management`
    - **Functionality:** Pending payout approval queue (`GET /api/v1/admin/payouts/pending`) with approve, cancel, reconcile, and payout detail inspection.
    - **UI Elements:** 3 KPI cards (`Pending Approval Queue`, `Settled Today`, `Failed / Held`); table (`Payout ID`, `Driver`, `Destination Account`, `Amount`, `Status`, `Actions` with `Reject`/`Approve`).

13. **`admin_financial_reconciliation`** (`docs/stitch/bacth-3/admin_financial_reconciliation/code.html`)
    - **Title / Heading:** `Financial Reconciliation — RideFlow Admin` / `Financial Reconciliation`
    - **Functionality:** List reconciliation runs, view run detail, and trigger manual/dry-run reconciliation jobs (`POST /api/v1/admin/reconciliation/runs`).
    - **UI Elements:** `Trigger Reconciliation Run` button, feedback banner, 4 KPI cards (`Latest Run Status`, `Matched Entries`, `Open Discrepancies`, `Unresolved Delta`), runs table (`Run ID`, `Window`, `Matched`, `Discrepancies`, `Status`).

14. **`admin_reconciliation_discrepancies`** (`docs/stitch/bacth-3/admin_reconciliation_discrepancies/code.html`)
    - **Title / Heading:** `Reconciliation Discrepancies — RideFlow Admin` / `Reconciliation Discrepancies`
    - **Functionality:** Master-detail discrepancy table and resolution panel (`GET /api/v1/admin/reconciliation/discrepancies`, `POST .../resolve` with `Idempotency-Key` + `action` + `reason`).
    - **UI Elements:** 2-column master-detail (`Discrepancy ID`, `Type`, `Delta`, `Status` table + right panel with Gateway Expected vs Ledger Recorded, resolution action/note, `Mark Discrepancy Resolved` button).

15. **`admin_notification_delivery_monitoring`** (`docs/stitch/bacth-3/admin_notification_delivery_monitoring/code.html`)
    - **Title / Heading:** `Notification Delivery Monitoring — RideFlow Admin` / `Notification Delivery Monitoring`
    - **Functionality:** Monitor delivery stats (`GET /api/v1/admin/notifications/summary`), filterable deliveries/attempts lists, inspect delivery attempts, retry failed/dead-letter deliveries, and resolve `uncertain` deliveries.
    - **UI Elements:** 4 KPI cards (`Delivered`, `Failed`, `Retryable`, `Uncertain`); deliveries table (`Delivery ID`, `Channel & Event`, `Failure Reason`, `Status`, `Action` with `Retry Now`).

16. **`admin_audit_logs`** (`docs/stitch/bacth-3/admin_audit_logs/code.html`)
    - **Title / Heading:** `Audit Logs — RideFlow Admin` / `Audit Logs & Admin Activity History`
    - **Functionality:** Immutable administrative audit log viewer (`GET /api/v1/admin/audit-logs`) plus financial reconciliation audit logs (`GET /api/v1/admin/reconciliation/audit-logs`).
    - **UI Elements:** 4-column filter bar (search/actor ID, `action` `<select>`, `target_type` `<select>`, date), audit table (`Audit ID`, `Actor`, `Action`, `Resource`, `Timestamp`).

17. **`admin_profile_settings`** (`docs/stitch/bacth-3/admin_profile_settings/code.html`)
    - **Title / Heading:** `Admin Profile & Settings — RideFlow Admin` / `Admin Profile & Settings`
    - **Functionality:** Read-only identity display (`GET /api/v1/users/me`), session status, explicit backend gap notice for profile editing / password reset / role management, and `Sign Out of Console` / account deactivation.
    - **UI Elements:** 2-column grid (identity card + security/session card with `Sign Out of Console`).

---

## 4. Reusable Frontend Components & Patterns

From inspecting `frontend/src/`:
- **Existing UI Primitives (`frontend/src/components/ui/`):** `Badge` (`neutral`, `primary`, `success`, `warning`, `danger`), `Button` (`default`, `secondary`, `danger`, `ghost`), `Card` (`Card`, `CardHeader`, `CardTitle`, `CardContent`).
- **Existing Utilities (`frontend/src/lib/`):** `formatInrFromPaise` (`currency.ts`), `extractApiErrorMessage` (`validation.ts`), `cn` (`utils.ts`).
- **Existing Auth & Real-Time:** `AuthContext`, `ProtectedRoute` (`allowedRoles={["admin"]}`, `loginPath="/admin/login"`), `apiClient` (Axios with single-flight refresh), `useNotificationWs` (reusable in `AdminLayout` without duplicate WebSocket connections).
- **New Reusable Admin Primitives Needed:** `AdminLayout` (sidebar + topbar + mobile drawer), `KpiCard`, `PaginationBar` (with `offset > 0` empty-page Previous support), `ReasonActionModal` / inline reason panel (for reject/suspend/reinstate/resolve/retry actions requiring 5–500 or 10–500 char reasons).
