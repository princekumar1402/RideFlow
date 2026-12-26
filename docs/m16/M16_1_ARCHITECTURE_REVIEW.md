# RideFlow M16.1 — KYC Document Management Architecture Review

**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `feat/m16-kyc-document-management`
**Base Commit:** `542c55a` (M15 merged into `main`)
**Mode:** Read-Only Architecture & Requirements Review (No code or migrations modified)
**Verdict:** **APPROVED (Development-Phase Decisions Confirmed)**

---

## 1. Executive Summary

RideFlow currently verifies drivers and vehicles using text-only metadata (`DriverProfile` license fields and `Vehicle` registration/VIN fields). Neither file storage nor per-document review exists in the backend or frontend (`API-010` and `API-014` in `docs/m14/M14_1_BACKEND_API_GAP_MASTER_TRACKER.md`).

Based on confirmed product decisions, M16 will deliver:
- **Two initial KYC document categories** (`driving_license` for Drivers, `registration_certificate` for Vehicles) backed by a **configurable document-type registry** (`String(64)` column) so deferred categories can be enabled later without enum migrations.
- **Private local filesystem storage** (`LocalPrivateDocumentStorage`, outside webroot) behind a pluggable `DocumentStorageProvider` abstraction; **S3 integration and `boto3` are deferred** until production storage is needed.
- **Authorized backend document streaming** (`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`), **5 MB** configurable size limit, and **magic-byte validation** (`JPEG`, `PNG`, `PDF`).
- **Independent per-document review** (`pending_review`, `approved`, `rejected`, `superseded`) with mandatory Admin rejection reasons, full replacement history, and **no mandatory approval gating** on `DriverProfile` or `Vehicle`.

---

## 2. Confirmed Product Decisions

| # | Decision Area | Confirmed Requirement |
|---|---|---|
| 1 | **Initial Required Categories** | Driver: `driving_license`. Vehicle: `registration_certificate` (RC). |
| 2 | **Deferred Categories** | `identity_document`, `address_proof`, `profile_photo`, `vehicle_insurance`, `pollution_certificate`, `fitness_permit`. |
| 3 | **Extensibility** | Configurable document-type registry in application code + `String(64)` DB column so future categories require zero enum migrations. |
| 4 | **Dev/Test Storage** | Private local filesystem storage outside webroot/frontend directories (`LocalPrivateDocumentStorage`). |
| 5 | **Production Storage** | Keep `DocumentStorageProvider` abstraction; defer actual S3 implementation and `boto3` dependency until required. |
| 6 | **Size & Format Validation** | Configurable `5 MB` limit (`5 * 1024 * 1024` bytes); `JPEG`, `PNG`, `PDF` validated via server-side magic bytes. |
| 7 | **Approval Independence** | Per-document review stays independent of overall `DriverProfile` / `Vehicle` approval; no mandatory approval gating in M16. |
| 8 | **History & Rejection** | Preserve replacement version history (`superseded`); require Admin rejection reason (`5–500` chars). |
| 9 | **Malware Scanning** | Defer implementation; preserve an optional scanner hook/interface (`scan_status` / `DocumentScanner` protocol). |
| 10 | **Download Mechanism** | Authorized backend document streaming (`GET .../download`) with `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. |

---

## 3. Existing Implementation Findings (Verified)

| Area | Verified File Path(s) | Current State |
|---|---|---|
| **Driver Model & Lifecycle** | `backend/app/modules/drivers/models.py` | `DriverProfile` stores text-only `license_number`, `license_state`, `license_country`, `license_expiry_date`, plus `onboarding_status`, `approval_status`, `availability_status`, `rejection_reason`, `suspension_reason`, `reviewed_at`, `reviewed_by_admin_id`. |
| **Vehicle Model & Lifecycle** | `backend/app/modules/vehicles/models.py` | `Vehicle` stores `make`, `model`, `year`, `color`, `vehicle_type`, `registration_number`, `vin`, `seating_capacity`, `is_primary`, `is_active`, `verification_status`, `rejection_reason`, `suspension_reason`, `reviewed_at`, `reviewed_by_admin_id`. |
| **Driver & Vehicle Routers** | `backend/app/modules/drivers/router.py`, `backend/app/modules/vehicles/router.py` | Exposes profile/onboarding (`/me/profile`, `/me/submit`) and vehicle CRUD (`/me/vehicles*`). Zero document upload/list/download routes exist. |
| **Admin Audit & Router** | `backend/app/modules/admin/models.py`, `router.py` | `AdminAuditLog` uses native PostgreSQL enums `admin_audit_target_type` (`driver_profile`, `vehicle`, `passenger_user`) and `admin_audit_action`. |
| **Security & Caching** | `backend/app/main.py`, `backend/app/core/security_headers.py`, `backend/app/modules/auth/dependencies.py` | Only `/api/v1` is mounted (no `StaticFiles` public mount). `require_role` enforces `DRIVER` / `ADMIN`. `_SENSITIVE_CACHE_SEGMENTS` sets `Cache-Control: no-store` on auth/financial paths (extend with `"documents"`). |
| **Dependencies** | `backend/requirements.txt` | Missing `python-multipart` (needed for FastAPI `UploadFile`). `boto3` will **not** be added in M16. |
| **Frontend Notices** | `frontend/src/pages/admin/AdminDriverDetailPage.tsx` (L367–380), `AdminVehicleDetailPage.tsx` (L358–365) | Explicitly display notices that KYC/vehicle file uploads and per-document verification are unsupported. |

---

## 4. Configurable Document-Type Registry & Lifecycle

- **Registry (`backend/app/modules/documents/registry.py`):**
  - Maps `category_key` (`"driving_license"`, `"registration_certificate"`) → `{ owner_type, label, enabled, supports_expiry, allowed_mime_types, max_size_bytes }`.
  - Disabled/deferred categories can be added or toggled in configuration without altering PostgreSQL `ENUM` types.
- **Per-Document Lifecycle:**
  - `not_uploaded` (computed UI state when no active row exists).
  - `pending_review` → `approved` or `rejected` (mandatory `rejection_reason` 5–500 chars).
  - `superseded` (automatically set on prior version when driver replaces a document).
  - Optional `expires_at: date | None`.

---

## 5. Proposed Storage Architecture

- **Database:** Stores metadata and `storage_key` only (no binary blobs).
- **Storage Interface (`DocumentStorageProvider`):**
  - `put_object(key, data, content_type)`, `open_stream(key)`, `delete_object(key)`.
  - Future S3 providers can implement the same protocol without changing service or router code.
- **Local Private Storage (`LocalPrivateDocumentStorage`):**
  - Root configured via `KYC_LOCAL_STORAGE_DIR` (outside webroot/frontend; isolated temp directory in pytest).
  - Keys generated server-side: `kyc/{owner_type}/{owner_id}/{category}/{uuid4}.{ext}`.
  - `Path.resolve()` containment check prevents path traversal.
- **Validation & Safety:**
  - Configurable `KYC_MAX_FILE_SIZE_BYTES: int = 5 * 1024 * 1024` (5 MB) enforced while reading stream.
  - Magic-byte inspection validates actual content (`\xFF\xD8\xFF` JPEG, `\x89PNG\r\n\x1a\n` PNG, `%PDF-` PDF) regardless of client `Content-Type` or extension.
  - `sha256_checksum` computed on upload; best-effort object deletion if DB commit fails.
  - Optional `DocumentScanner` no-op hook preserved for future malware scanning.

---

## 6. Database Schema & Constraint Proposal

### 6.1 `vehicles` Composite Uniqueness Support
- Add `UniqueConstraint("id", "driver_profile_id", name="uq_vehicles_id_driver_profile")` on `vehicles` so child tables can enforce owner consistency at the database level.

### 6.2 `kyc_documents`
- `id` (`UUID`, PK)
- `owner_type` (`Enum('driver', 'vehicle')`, not null, indexed)
- `driver_profile_id` (`UUID`, FK `driver_profiles.id` `ON DELETE CASCADE`, not null, indexed)
- `vehicle_id` (`UUID`, nullable, indexed)
- **Cross-Driver Integrity Constraint:** Composite FK `ForeignKeyConstraint(["vehicle_id", "driver_profile_id"], ["vehicles.id", "vehicles.driver_profile_id"], ondelete="CASCADE")` + `CheckConstraint("(owner_type = 'driver' AND vehicle_id IS NULL) OR (owner_type = 'vehicle' AND vehicle_id IS NOT NULL)")` — guarantees at the PostgreSQL layer that a vehicle document can **never** reference a vehicle belonging to another driver.
- `document_category` (`String(64)`, not null, indexed; validated against the configurable registry)
- `version` (`Integer`, not null, default `1`, `CHECK (version >= 1)`)
- `is_current` (`Boolean`, not null, default `true`, indexed)
- `replaces_document_id` (`UUID`, FK `kyc_documents.id` `ON DELETE SET NULL`, nullable)
- `storage_provider` (`String(32)`, not null, default `'local'`)
- `storage_key` (`String(512)`, not null, unique)
- `original_filename` (`String(255)`, sanitized basename for display only)
- `content_type` (`String(100)`, not null)
- `file_size_bytes` (`BigInteger`, not null, `CHECK (file_size_bytes > 0)`)
- `sha256_checksum` (`String(64)`, not null, `CHECK (char_length(sha256_checksum) = 64)`)
- `status` (`Enum('pending_review', 'approved', 'rejected', 'superseded')`, not null, indexed)
- `expires_at` (`Date`, nullable)
- `rejection_reason` (`String(500)`, nullable)
- `reviewed_by_admin_id` (`UUID`, FK `users.id` `ON DELETE SET NULL`, nullable)
- `reviewed_at` (`DateTime(timezone=True)`, nullable)
- `created_at`, `updated_at` (`DateTime(timezone=True)`, not null)
- **Partial Unique Indexes:**
  - `uq_kyc_docs_current_driver_cat` on `(driver_profile_id, document_category)` WHERE `owner_type = 'driver' AND is_current = true`
  - `uq_kyc_docs_current_vehicle_cat` on `(vehicle_id, document_category)` WHERE `owner_type = 'vehicle' AND is_current = true`

### 6.3 Audit Integration & PostgreSQL Enum Downgrade Note
- Extend `AdminAuditTargetType` with `kyc_document` and `AdminAuditAction` with `kyc_document_approved` / `kyc_document_rejected` (plus optional `target_kyc_document_id` or `audit_metadata["kyc_document_id"]`).
- **Enum Downgrade Limitation:** PostgreSQL does not support dropping individual enum values via `ALTER TYPE`. Following `b15a1c0d9e08`, the `ALTER TYPE ... ADD VALUE IF NOT EXISTS` statements run inside `op.get_context().autocommit_block()` and `downgrade()` documents the enum no-op limitation while cleanly dropping `kyc_documents` and `uq_vehicles_id_driver_profile`.

---

## 7. API Contract Proposal

### Driver Endpoints (`Depends(require_driver)`, scoped to `DriverProfile.user_id == current_user.id`)
1. `POST /api/v1/drivers/me/documents` — Upload driver document (`driving_license`, `file`, optional `expires_at`). `201 Created`.
2. `GET /api/v1/drivers/me/documents` — List driver's documents (`?include_history=false`). `200 OK`.
3. `POST /api/v1/drivers/me/documents/{document_id}/replace` — Replace owned driver document (`version + 1`, marks prior `superseded`). `201 Created`.
4. `POST /api/v1/drivers/me/vehicles/{vehicle_id}/documents` — Upload vehicle document (`registration_certificate`) for an owned vehicle. `201 Created`.
5. `GET /api/v1/drivers/me/vehicles/{vehicle_id}/documents` — List documents for an owned vehicle. `200 OK`.
6. `POST /api/v1/drivers/me/vehicles/{vehicle_id}/documents/{document_id}/replace` — Replace owned vehicle document. `201 Created`.
7. `GET /api/v1/drivers/me/documents/{document_id}/download` — Authorized streaming download for own document (`403`/`404` otherwise).

### Admin Endpoints (`Depends(require_admin)`)
8. `GET /api/v1/admin/documents` — Paginated (`{ items, total, limit, offset }`) KYC document queue (`owner_type`, `status`, `category`, `driver_profile_id`, `vehicle_id`, `is_current`).
9. `GET /api/v1/admin/drivers/{driver_id}/documents` — List documents for a driver.
10. `GET /api/v1/admin/vehicles/{vehicle_id}/documents` — List documents for a vehicle.
11. `GET /api/v1/admin/documents/{document_id}` — Document metadata + version history.
12. `GET /api/v1/admin/documents/{document_id}/download` — Authorized backend streaming download (`Cache-Control: no-store`, `X-Content-Type-Options: nosniff`).
13. `POST /api/v1/admin/documents/{document_id}/approve` — Approve `pending_review` document (`AdminOptionalReasonRequest`), atomic `AdminAuditLog`, self-review blocked (`403`).
14. `POST /api/v1/admin/documents/{document_id}/reject` — Reject `pending_review` document (`AdminReasonRequest` 5–500 chars), atomic `AdminAuditLog`.

---

## 8. Security, Caching & Rate Limiting

- **Authorization & IDOR:** Driver endpoints verify `driver_profile.user_id == current_user.id` and `vehicle.driver_profile_id == driver_profile.id`; Admin endpoints enforce `require_admin`.
- **Headers:** Extend `SecurityHeadersMiddleware._SENSITIVE_CACHE_SEGMENTS` with `"documents"` so all upload/list/download routes receive `Cache-Control: no-store`, and streaming responses set `X-Content-Type-Options: nosniff` and safe `Content-Disposition`.
- **Rate Limiting:** Apply Redis rate limiting (`RATE_LIMIT_KYC_UPLOAD_LIMIT`, e.g., 10/min per user+IP) on upload/replace endpoints.
- **Zero Public Exposure:** Local storage directory is outside static/webroot paths; no raw file bytes or storage paths are logged.

---

## 9. Frontend Integration Proposal

- `DriverOnboardingPage.tsx`: **Driving Licence Document** (`driving_license`) upload/replace, expiry date, status badge, and rejection reason display.
- `VehicleManagementPage.tsx`: Per-vehicle **Registration Certificate (RC)** (`registration_certificate`) upload/replace, status badge, and rejection reason display.
- `AdminDriverDetailPage.tsx` & `AdminVehicleDetailPage.tsx`: Replace unsupported-document notices with per-document review tables (secure download/preview + independent Approve / Reject with reason dialog), preserving all existing driver/vehicle approval and suspension controls.

---

## 10. Revised Implementation Sequence (M16.2 Onward)

- **M16.2 — Backend Storage Abstraction, Schema, Migration & Driver Upload/Download APIs** (`python-multipart`, `kyc_documents` + `uq_vehicles_id_driver_profile`, `LocalPrivateDocumentStorage`, configurable registry, magic-byte validation, driver/vehicle upload/replace/list/stream endpoints, Redis upload rate limit, `SecurityHeadersMiddleware` `"documents"` segment, focused tests on `rideflow_test`).
- **M16.3 — Admin Per-Document Review & Audit Integration** (`GET/POST /admin/documents*`, `AdminAuditLog` integration, focused tests).
- **M16.4 — Driver & Admin Frontend Integration** (`DriverOnboardingPage`, `VehicleManagementPage`, `AdminDriverDetailPage`, `AdminVehicleDetailPage`, Vitest tests).
- **M16.5 — Final M16 Acceptance, Full Regression & Live Chrome E2E**.

---

## 11. Remaining Unresolved / Deferred Items

- **Deferred to Future Production Rollout:** `S3DocumentStorage` (`boto3`) implementation, async malware scanning (`ClamAV`/cloud scanner), and automated retention/purge jobs for rejected/superseded documents.
- **Deferred Categories:** `identity_document`, `address_proof`, `profile_photo`, `vehicle_insurance`, `pollution_certificate`, `fitness_permit` (ready to enable via the registry when product requires them).
