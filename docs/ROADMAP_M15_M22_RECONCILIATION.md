# RideFlow — M15–M22 Roadmap Reconciliation

**Date:** 2026-12-25  
**Branch:** `feat/m14-backend-completion`  
**Mode:** Audit & Planning Only (No Code or Schema Changes)

---

## 1. Executive Summary

Prior to M14, `M14_1_BACKEND_API_GAP_MASTER_TRACKER.md` and `M14_2_ARCHITECTURE_DECISIONS_AND_IMPLEMENTATION_PLAN.md` deferred non-core capabilities to **M15+** (and M14E was deferred during M14 execution). No separate pre-existing M15–M22 specification files exist in `docs/`.

This document reconciles:
- Completed **M14A–M14D** work (so it is never re-implemented),
- Deferred **M14E** Admin/KYC scope,
- Remaining staging/verification gaps (`LIM-M14-01`–`07`), and
- Deferred product capabilities (`API-009` Saved Places/Wallet, `API-037` SMS/Push, `API-039` In-Trip Chat, `API-013` Driver Online Hours, `API-027` Passenger Refund Disputes, and Production/Observability readiness) into a clean, non-duplicative **M15–M22** roadmap.

---

## 2. Classification of Existing & Deferred Scope

| Area / Original Reference | Classification | Current Reality in Codebase | Target Milestone |
|---|---|---|---|
| **M14A** Security Hardening & Pagination | **COMPLETE** | `security_headers.py`, `rate_limit.py`, `PaginatedResponse` | Done (`M14`) |
| **M14B** Email Infra & Auth Lifecycle | **COMPLETE** | `SmtpEmailProvider`, forgot/reset/change password, email verify, `/users/me` | Done (`M14`) |
| **M14C** Ride, Dispatch & Trip Lifecycle | **COMPLETE** | Active recovery, Haversine ETA, offer expiry/reassignment, atomic accept | Done (`M14`) |
| **M14D** Payments, Refunds, Payouts & Audit | **COMPLETE** (mock Razorpay) | Cancellation settlement, payment/refund lists, manual bank-batch payouts, worker | Done (`M14`) |
| **M14E-1** Admin Passengers (`API-006/007`) & Global Ops (`API-040/041/042`) | **NOT STARTED** | Capability notices / UUID-only lookup in Admin UI | **M15** |
| **M14E-2** Admin Analytics (`API-044`) & General Audit Filters (`API-045`) | **PARTIALLY COMPLETE** | Financial audit has dates; general `/admin/audit-logs` & `/analytics/summary` missing | **M15** |
| **M14E-3** Driver & Vehicle KYC Documents (`API-010/014`) | **NOT STARTED** | Text-only license/vehicle metadata; `driver_documents` & `vehicle_documents` missing | **M16** |
| **M14 Staging Verification** (`LIM-M14-01`..`04`) | **PARTIALLY COMPLETE** | Unit/integration tests pass; live `rzp_test_` & live Chrome financial E2E pending | **M17** |
| **In-Trip Comms & Driver Analytics** (`API-039`, `API-013`, `API-008`) | **NOT STARTED / DEFERRED** | Masked contact only; no trip chat, online-hours tracking, or ride search `q` | **M18** |
| **SMS & Mobile Push Notifications** (`API-037`) | **DEFERRED** | `in_app` (WS) + `email` complete; SMS/FCM/APNs not started | **M19** |
| **Passenger Saved Places, Wallet & Disputes** (`API-009`, `API-027`) | **DEFERRED** | Presets only; no `saved_places`, wallet, or passenger refund dispute queue | **M20** |
| **Automated Payouts (RazorpayX) & Live Gateway Cutover** | **DEFERRED** | `bank_transfer` manual batch implemented behind `PayoutGateway` abstraction | **M21** |
| **Production Observability, Load Testing & Launch Readiness** | **NOT STARTED** | Health endpoint + JSON correlation logs exist; SLOs/dashboards/load tests pending | **M22** |

---

## 3. Revised M15–M22 Roadmap

### M15 — Admin Governance, Global Operations Lists & Analytics (Deferred M14E Part 1)
- **Objective:** Close `API-006`, `API-007`, `API-040`, `API-041`, `API-042` (dispatch queue), `API-044`, and `API-045` (general audit date filters) without duplicating M14D financial lists.
- **Backend Scope:**
  - `GET /api/v1/admin/passengers`, `GET /api/v1/admin/passengers/{user_id}`, `POST /api/v1/admin/passengers/{user_id}/suspend|activate` (with `token_version` increment + refresh revocation + `AdminAuditLog`).
  - `GET /api/v1/admin/rides`, `GET /api/v1/admin/trips`, `GET /api/v1/admin/dispatches` (+ optional `/retry`, `/reassign`).
  - `GET /api/v1/admin/analytics/summary` and `created_from`/`created_to` on `GET /api/v1/admin/audit-logs`.
- **Frontend Scope:** Connect `AdminPassengersPage.tsx`, `AdminRidesPage.tsx`, `AdminDispatchPage.tsx`, `AdminDashboardPage.tsx`, `AdminDriversPage.tsx`, and `AdminAuditLogsPage.tsx` (Admin Operations tab).
- **DB/Migrations:** Optional migration extending `admin_audit_logs` target types (`passenger_user`, `dispatch`) and read indexes.
- **Acceptance Criteria:** RBAC (`403` non-admin), `PaginatedResponse` bounds, immediate JWT revocation on passenger suspend, backend + Vitest coverage.
- **Dependencies:** Completed M14A–M14D.
- **Deliverables & DoD:** Endpoints, frontend wiring, migrations (if needed), passing backend + frontend suites, `M15` report.

### M16 — Driver & Vehicle KYC Document Management (Deferred M14E Part 2)
- **Objective:** Implement `API-010` and `API-014` for secure KYC & compliance document upload and Admin verification.
- **Backend Scope:** Pluggable `MediaDocumentService` (`LocalMediaStorage` dev / S3-compatible prod), `driver_documents` & `vehicle_documents` CRUD, authenticated download/presigned URLs, per-document `verify`/`reject` with `AdminAuditLog`.
- **Frontend Scope:** File upload & status views in `DriverOnboardingPage.tsx` and `VehicleManagementPage.tsx`; secure preview & per-document review in `AdminDriverDetailPage.tsx` and `AdminVehicleDetailPage.tsx`.
- **DB/Migrations:** New tables `driver_documents` and `vehicle_documents`.
- **Acceptance Criteria:** MIME/size validation, private storage (no public static URLs), cross-driver `403` isolation, audit logging.
- **Dependencies:** **Decision #3** (storage backend) + M15 (`AdminAuditLog` patterns).
- **Deliverables & DoD:** Migration, storage adapter, endpoints, UI, security tests.

### M17 — Staging Sandbox, Live Razorpay Test Mode & Full Chrome E2E Verification
- **Objective:** Close verification gaps `LIM-M14-01`, `LIM-M14-02`, `LIM-M14-03`, and `LIM-M14-04`.
- **Scope:** Configure staging `rzp_test_...` credentials + webhook secret, execute live Razorpay Test Mode checkout/refund/webhook E2E, run full Chrome E2E across Passenger, Driver (approved test driver + live WS), and Admin (including M14D.7 financial screens + M15/M16), fix standalone `test_notifications_phase11e_worker.py` mapper import (`LIM-M14-04`).
- **DB/Migrations:** None.
- **Acceptance Criteria:** 100% live sandbox & Chrome E2E workflows verified with zero console/network errors.
- **Dependencies:** M14, M15, M16 + staging Razorpay test keys.

### M18 — In-Trip Communication, Ride Search & Driver Session Analytics
- **Objective:** Implement `API-039` (scoped in-trip chat/masked contact), `API-008` (server-side ride search `q` + quoted fare snapshot), and `API-013` (driver daily/weekly earnings breakdown & optional online-hours sessions).
- **DB/Migrations:** `trip_messages` table, optional `ride_requests.fare_quote_id`, optional `driver_availability_sessions`.
- **Dependencies:** M14C, M14D, **Decision #11**.

### M19 — SMS & Mobile Push Notifications (`API-037`)
- **Objective:** Extend M11/M14B notification outbox/worker pipeline with `sms` and `push` channels (Twilio/SNS + FCM/APNs), device token registration, and user channel preferences.
- **DB/Migrations:** Notification channel enum extension + `user_push_devices` table.
- **Dependencies:** M14B, **Decision #9** (vendor credentials).

### M20 — Passenger Saved Places, Wallet & Refund Disputes (`API-009`, `API-027`)
- **Objective:** Add `saved_places` CRUD; optionally add Passenger refund dispute queue (`API-027`) and/or Passenger wallet ledger (`API-009`) if approved.
- **DB/Migrations:** `saved_places`, optional `refund_disputes` / `passenger_wallets`.
- **Dependencies:** M14D, **Decisions #2 & #4**.

### M21 — Automated Payouts (RazorpayX) & Cash-Deficit Policy Enforcement
- **Objective:** Implement `RazorpayXPayoutGateway` behind existing `PayoutGateway` abstraction, validate finalized monetary thresholds (`LIM-M14-07`), and implement cash-deficit dispatch gating if business-approved.
- **Dependencies:** M14D.4/D.6, M17, RazorpayX account credentials.

### M22 — Production Observability, Load Testing & Launch Readiness
- **Objective:** Address `LIM-M14-06` (`F-M14A-02`–`04` config/rate-limit hardening), Prometheus/OpenTelemetry metrics, worker supervision alerts, k6/Locust load testing on dispatch & telemetry, and production deployment runbook.
- **Dependencies:** M15–M21.

---

## 4. Traceability Table

| Original Requirement / Gap | Completed in M14? | Current Code / Report Reference | Target Milestone |
|---|---|---|---|
| `API-001`–`005` Auth & User Identity | **Yes (M14B)** | `auth/router.py`, `users/router.py` | Done (`M14`) |
| `API-016`–`024`, `054` Dispatch & Trips | **Yes (M14C)** | `dispatch/`, `trips/`, `rides/` | Done (`M14`) |
| `API-025`–`034`, `042(payouts)`, `043`, `046` Finance | **Yes (M14D)** | `payments/router.py`, `M14D_7_IMPLEMENTATION_REPORT.md` | Done (`M14`) |
| `API-047`–`050` Security & Pagination | **Yes (M14A)** | `security_headers.py`, `rate_limit.py` | Done (`M14`) |
| `API-006`, `API-007` Admin Passengers | **No** | `AdminPassengersPage.tsx` (notice) | **M15** |
| `API-040`, `API-041`, `API-042` (Dispatches) | **No** | `AdminRidesPage.tsx`, `AdminDispatchPage.tsx` (lookup only) | **M15** |
| `API-044` Analytics & `API-045` General Audit Dates | **Partial** | `AdminDashboardPage.tsx`, `admin/router.py` | **M15** |
| `API-010`, `API-014` KYC & Vehicle Docs | **No** | `AdminDriverDetailPage.tsx`, `AdminVehicleDetailPage.tsx` | **M16** |
| `LIM-M14-01`..`04` Live Razorpay & Chrome E2E | **No** | `M14_FINAL_ACCEPTANCE_REPORT.md` §12 | **M17** |
| `API-008`, `API-013`, `API-039` | **Deferred** | `M14_2` Decisions #11 | **M18** |
| `API-037` SMS & Push | **Deferred** | `M14_2` Decision #9 | **M19** |
| `API-009`, `API-027` Saved Places / Wallet / Disputes | **Deferred** | `M14_2` Decisions #2, #4 | **M20** |
| Automated RazorpayX Payouts & Threshold Sign-off | **Deferred** | `PayoutGateway`, `LIM-M14-07` | **M21** |
| `F-M14A-02`–`04` & Production Launch Hardening | **Deferred** | `M14A_FINAL_REVIEW_AND_ACCEPTANCE_REPORT.md` | **M22** |

---

## 5. Unresolved Architectural Decisions Requiring Approval

1. **Decision #3 (M16):** KYC document storage backend — `LocalMediaStorage` (private volume) vs S3-compatible object storage (AWS S3 / Cloudflare R2 / MinIO).
2. **Decision #2 & #4 (M20):** Whether Passenger Wallet (`API-009`) and Passenger Refund Dispute Queue (`API-027`) will be built or remain out of scope (`saved_places` only).
3. **Decision #9 (M19):** SMS/Push vendor selection (Twilio/AWS SNS + FCM/APNs).
4. **Business Sign-off (`LIM-M14-07` / M21):** Finalize provisional `PAYOUT_MIN_AMOUNT_PAISE` (`₹100`) and `PAYOUT_MAX_CASH_DEFICIT_PAISE` (`₹1,000`) and decide whether cash-deficit should gate dispatch eligibility.
