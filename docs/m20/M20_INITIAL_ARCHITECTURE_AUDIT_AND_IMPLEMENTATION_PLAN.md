# RideFlow M20 — Initial Architecture Audit & Implementation Plan

**Milestone:** M20 — Passenger Saved Places, Wallet & Refund Disputes (`API-009`, `API-027`)  
**Repository:** `https://github.com/princekumar1402/RideFlow.git` (`C:\Users\hp\Desktop\RideFlow`)  
**Current Local Branch:** `feat/m19-notification-reliability` (`000ce16714295b0b59507c7aba8eb5156c426b0e`)  
**Remote `origin/main`:** `2ea8a9c` (`Merge pull request #11 from princekumar1402/feat/m19-notification-reliability`, includes `000ce16`)  
**Audit Mode:** Strictly Read-Only (no code, schema, or Git modifications performed)

---

## 1. Executive Summary

M19 (`000ce16`) is verified merged into `origin/main` (`2ea8a9c`). The immediate M20 implementation target is **Passenger Saved Places CRUD (`API-009`)** and its integration into `BookRidePage.tsx` and passenger profile/navigation, while **Passenger Wallet (`Decision #2`)** and **Passenger Refund Dispute Queue (`Decision #4`)** remain explicitly deferred pending product approval.

Before implementing M20.1, local `main` should be fast-forwarded to `origin/main` (`2ea8a9c`) and a dedicated feature branch (e.g., `feat/m20-saved-places`) created from `main`.

---

## 2. Existing Implementation Findings

### Git & Repository State
- Current local branch: `feat/m19-notification-reliability` at `000ce16714295b0b59507c7aba8eb5156c426b0e`.
- `git merge-base --is-ancestor 000ce16714295b0b59507c7aba8eb5156c426b0e origin/main` exited `0` (`origin/main` is at `2ea8a9c`, PR #11 merged).
- Pre-existing untracked items (`M19_3_INDEPENDENT_CODE_REVIEW.zip`, `docs/ROADMAP_M15_M22_CURRENT_STATUS_AUDIT.md`, `docs/m13/`, `docs/m17/`, `docs/m18b/`, `docs/stitch/`, `frontend/tsconfig*.tsbuildinfo`) remain preserved.

### Backend Findings
- `backend/app/modules/users/` owns `User` (`UserRole.PASSENGER`, `users` table) and `PassengerProfile` (`passenger_profiles` table, 1:1 with `users.id`).
- `users_router` is mounted at `/api/v1/users` and already exposes passenger-scoped endpoints under `/api/v1/users/me/passenger-profile`.
- `backend/app/modules/rides/schemas.py` and `backend/app/utils/validators.py` already standardize:
  - `validate_coordinate(value, field_name, min_val, max_val)` (rejects `bool`, `NaN`, `Infinity`, and out-of-range lat/lng).
  - `validate_trimmed_text(value, field_name, min_len, max_len)` (`address` `3..255` chars).
- No `saved_places` model, table, or endpoint currently exists.

### Frontend Findings
- `BookRidePage.tsx` currently uses static `BENGALURU_LOCATION_PRESETS` from `frontend/src/lib/passengerPresets.ts` (`LocationPreset`: `id`, `label`, `address`, `latitude`, `longitude`) for default pickup/dropoff and quick-destination preset buttons, plus `CoordinatePickerMap` (MapLibre GL JS + SVG fallback) and debounced `useFareEstimateQuery` (`250ms`).
- `PassengerLayout.tsx` has sidebar navigation (`Dashboard`, `Book a Ride`, `Ride Requests`, `Active Trip`, `Payments`, `Refunds`, `Notifications`, `Profile`) and no Saved Places page/section yet.

---

## 3. Existing Architecture & Reusable Components

- **Backend Reuse:**
  - `require_passenger` (`app.modules.auth.dependencies`) for strict passenger-only RBAC and active-account enforcement.
  - `validate_coordinate`, `validate_trimmed_text`, `validate_optional_notes` (`app.utils.validators`).
  - `UUIDPrimaryKeyMixin`, `TimestampMixin` (`app.database.base`).
  - Existing offset/limit pagination patterns (`limit` / `offset` + `total` + `items`).
- **Frontend Reuse:**
  - `apiClient` (`@/api/client`), `passengerQueryKeys` (`@/hooks/passenger/usePassengerProfile`), React Query `useQuery` / `useMutation`.
  - `CoordinatePickerMap` / `MapView` (`@/components/maps`) for interactive coordinate picking.
  - `applyDestinationPreset`-style form `setValue(..., { shouldValidate: true })` in `BookRidePage.tsx` (preserving `rideBookingFormSchema` and `useFareEstimateQuery` debouncing).
  - `BENGALURU_LOCATION_PRESETS` retained as fallback/starter presets alongside passenger-saved places.

---

## 4. Proposed Database Design (`saved_places`)

Create table `saved_places` (revising Alembic head `f19a3b0d9e12`):

- `id`: `UUID` PK (`UUIDPrimaryKeyMixin`)
- `user_id`: `UUID` `ForeignKey("users.id", ondelete="CASCADE")`, `nullable=False`, indexed
- `place_type`: PostgreSQL `Enum("home", "work", "custom", name="saved_place_type")` (or normalized `String(16)` with `CheckConstraint`), `nullable=False`, default `"custom"`
- `label`: `String(60)`, `nullable=False` (e.g., `"Home"`, `"Work"`, or custom name; normalized trimmed length `1..60`)
- `address`: `String(255)`, `nullable=False` (trimmed `3..255`)
- `landmark`: `String(120)`, `nullable=True` (optional)
- `latitude`: `Float` (double precision), `nullable=False` with `CheckConstraint("latitude >= -90.0 AND latitude <= 90.0")`
- `longitude`: `Float` (double precision), `nullable=False` with `CheckConstraint("longitude >= -180.0 AND longitude <= 180.0")`
- `created_at`, `updated_at`: `DateTime(timezone=True)` (`TimestampMixin`)

**Constraints & Indexes:**
- `ix_saved_places_user_id_updated_at` (`user_id`, `updated_at DESC`) for fast paginated listing.
- Case-insensitive uniqueness per user on label: `uq_saved_places_user_label_lower` (`user_id, lower(label)`), preventing duplicate labels for the same passenger while allowing different passengers to use `"Home"`/`"Work"`.
- Optional partial unique index (if desired) or service-level rule: at most one `"home"` and one `"work"` `place_type` per user, and maximum **20** saved places per passenger (`MAX_SAVED_PLACES_PER_USER = 20`, enforced atomically by locking the user row `FOR UPDATE` before insert).

---

## 5. Proposed API Contracts (`API-009`)

Mounted under `/api/v1/users/me/saved-places` (matching `/api/v1/users/me/passenger-profile`), protected by `require_passenger`:

1. `POST /api/v1/users/me/saved-places` (`201 Created`) — Create saved place; returns `409 Conflict` on duplicate label (or duplicate `home`/`work` type) and `422 Unprocessable Entity` on invalid coordinates/address or exceeding max 20 saved places.
2. `GET /api/v1/users/me/saved-places` (`200 OK`) — Paginated list (`limit: 1..50` default `20`, `offset >= 0`, optional `place_type` filter) returning `{ items, total, limit, offset }`, strictly scoped to `current_user.id`.
3. `GET /api/v1/users/me/saved-places/{place_id}` (`200 OK` / `404 Not Found`) — Retrieve single saved place owned by `current_user.id` (returns `404` for both missing and cross-user IDs to prevent ID enumeration).
4. `PATCH /api/v1/users/me/saved-places/{place_id}` (`200 OK` / `404` / `409` / `422`) — Partial update (`label`, `place_type`, `address`, `landmark`, `latitude`, `longitude`).
5. `DELETE /api/v1/users/me/saved-places/{place_id}` (`204 No Content` / `404 Not Found`) — Hard delete owned saved place.

---

## 6. Frontend Integration Design

1. **API & Hooks:**
   - Add `frontend/src/api/passenger/savedPlaces.ts` and `useSavedPlaces.ts` (`savedPlaces` query keys under `passengerQueryKeys`), Zod validation schema (`savedPlaceFormSchema`).
2. **Saved Places Management UI:**
   - Reusable `SavedPlacesManager` component integrated into `PassengerProfilePage` (or dedicated `/passenger/saved-places` route linked from Profile & Booking) supporting list, create (with `MapView` pin picker + address + Home/Work/Custom label + optional landmark), edit, delete, loading/empty/error states, and max-limit feedback.
3. **Booking Integration (`BookRidePage.tsx`):**
   - Display passenger's Saved Places alongside `BENGALURU_LOCATION_PRESETS` as selectable **Pickup** and **Drop-off** chips/selectors (plus a "Save current pickup/drop-off" quick modal/action).
   - Selecting a saved place populates `pickup_*` or `dropoff_*` via `setValue(..., { shouldValidate: true })`, preserving manual address editing, map pin dragging, debounced `useFareEstimateQuery`, and `createRideMutation` unchanged.

---

## 7. Security Considerations

- Strictly enforce `require_passenger` (`401` unauthenticated, `403` driver/admin/inactive).
- Always scope queries and mutations by `SavedPlace.user_id == current_user.id`; return `404` on cross-user access.
- Validate finite coordinates (`-90..90`, `-180..180`), trimmed non-empty strings, and enforce `MAX_SAVED_PLACES_PER_USER` with `SELECT ... FOR UPDATE` on the parent `User` row to prevent race-condition limit bypass.
- Avoid storing unnecessary PII beyond label, address, optional landmark, and coordinates.

---

## 8. Migration Strategy

- Single additive, reversible Alembic migration revising `f19a3b0d9e12`:
  - `upgrade()`: create `saved_place_type` enum (if enum used) + `saved_places` table + `uq_saved_places_user_label_lower` + `ix_saved_places_user_id_updated_at`.
  - `downgrade()`: drop indexes/table/enum cleanly.
- Verify on `rideflow_test` (`APP_ENV=testing`) via `alembic upgrade head`, `alembic downgrade -1`, `alembic upgrade head`, and `alembic check`.

---

## 9. M20 Phase Breakdown

- **M20.1 — Saved Places Backend Architecture, Migration & CRUD APIs:**
  - Model, repository, service, schemas, router (`/api/v1/users/me/saved-places`), Alembic migration, and Pytest suite.
- **M20.2 — Saved Places Frontend UI & Passenger Profile Integration:**
  - API client, React Query hooks, Zod schema, `SavedPlacesManager` UI, profile integration, and Vitest tests.
- **M20.3 — Booking Integration (`BookRidePage.tsx`):**
  - Saved pickup & drop-off selectors, quick-save from booking form, preserving fare estimate & presets, and Vitest tests.
- **M20.4 — Security, Regression & Integration Verification:**
  - Cross-user/ownership/limit tests, migration round-trip, full backend/frontend regression, `tsc`, `vite build`, and independent review.

---

## 10. Acceptance Criteria

- All 5 CRUD endpoints operational with `require_passenger`, `404` cross-user isolation, `409` duplicate label protection, `422` validation, and `20`-place limit.
- `BookRidePage.tsx` supports selecting saved places for both pickup and drop-off while preserving existing presets, map picker, fare estimation, and ride submission.
- Zero regressions in ride booking, auth, payments, or notifications.

---

## 11. Testing Strategy

- **Backend (`APP_ENV=testing`, `rideflow_test`):** CRUD lifecycle, passenger-only RBAC (`401`/`403`), cross-user `404` isolation, invalid lat/lng (`NaN`/bool/out-of-bounds), invalid/blank address/label, case-insensitive duplicate label (`409`), max 20 places limit, pagination (`limit`/`offset`), migration upgrade/downgrade/re-upgrade.
- **Frontend (Vitest + RTL):** Create/edit/delete saved places UI, validation errors, `BookRidePage` pickup/drop-off selection updating form & triggering fare estimate, existing `passengerBooking.test.tsx` regression, `tsc --noEmit`, `npm run build`.

---

## 12. Dependencies & Unresolved Decisions

- **M14D Payment/Refund Infrastructure:** `payments`, `refunds`, `cancellation_charges`, and `driver_ledger_entries` exist in `backend/app/modules/payments/models.py`. **Not modified in M20.1–M20.4.**
- **Decision #2 (Passenger Wallet — `API-009`):** Deferred. Requires product approval on wallet funding source, ledger accounting rules, and refund-to-wallet vs original-payment-method policy.
- **Decision #4 (Passenger Refund Dispute Queue — `API-027`):** Deferred. Requires product approval on dispute SLA, evidence schema, and admin resolution workflow.

---

## 13. Risks & Recommendations

- **Git Baseline Alignment:** Before starting M20.1, switch to `main`, `git pull --ff-only origin main` (to sync with `2ea8a9c` / PR #11), and create `feat/m20-saved-places`.
- **Concurrency on Max Limit:** Serialize `POST /saved-places` inserts by locking `User` (`get_by_id_for_update`) inside the transaction before counting existing rows.
