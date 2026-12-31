# RideFlow M20.2 — Passenger Saved Places Frontend Implementation Report

**Milestone:** M20.2 — Passenger Saved Places Frontend (API-009)  
**Branch:** `feat/m20-saved-places`  
**Base Commit:** `2ea8a9c` (`main` + M20.1 backend changes preserved)  
**Status:** Implementation & Verification Complete (Pending Independent Review)

---

## 1. Architecture Followed

The Saved Places frontend follows RideFlow's existing React 19 + TypeScript + React Query + Zod + Tailwind CSS modular structure:

- **Dedicated Passenger Route (`/passenger/saved-places`):** Consistent with `PaymentsPage`, `RefundStatusPage`, `RideHistoryPage`, and `NotificationsPreferencesPage`, `SavedPlacesPage` is registered under `/passenger` in `frontend/src/app/router.tsx`, linked in `PassengerLayout.tsx` sidebar navigation, and linked from `PassengerProfilePage.tsx` via a "Saved Places" shortcut card. Keeping `/passenger/saved-places` on its own route also avoids altering `PassengerProfilePage`'s existing API call lifecycle and regression tests.
- **API & React Query Layer:** Reuses `apiClient` (`@/api/client`) and `passengerQueryKeys` (`@/hooks/passenger/usePassengerProfile.ts`), with query invalidation on create, update, and delete mutations.
- **No Booking Integration:** `BookRidePage.tsx` and ride-booking flows remain untouched (deferred to M20.3).

---

## 2. Files Created and Modified

### New Files (4)
- `frontend/src/api/passenger/savedPlaces.ts` — API client functions (`listSavedPlaces`, `getSavedPlace`, `createSavedPlace`, `updateSavedPlace`, `deleteSavedPlace`).
- `frontend/src/hooks/passenger/useSavedPlaces.ts` — React Query hooks (`useSavedPlacesQuery`, `useSavedPlaceQuery`, `useCreateSavedPlaceMutation`, `useUpdateSavedPlaceMutation`, `useDeleteSavedPlaceMutation`).
- `frontend/src/pages/passenger/SavedPlacesPage.tsx` — Responsive Saved Places management page with list, filter tabs, add/edit form, `CoordinatePickerMap` integration, `MapErrorBoundary`, and delete confirmation dialog.
- `frontend/src/test/savedPlaces.test.tsx` — Vitest suite covering API functions, hooks, loading/error/retry/empty states, create + map click, validation, 409 conflicts, edit + landmark clearing, filter, delete confirmation, and 20/20 limit handling.

### Modified Frontend Files (6)
- `frontend/src/types/passenger.ts` — Added `SavedPlaceType`, `SavedPlaceRead`, `SavedPlacePage`, `SavedPlaceCreate`, `SavedPlaceUpdate`, and `SavedPlaceListParams`.
- `frontend/src/lib/validation.ts` — Added `MAX_SAVED_PLACES_PER_USER = 20`, `savedPlaceFormSchema`, and `SavedPlaceFormValues`.
- `frontend/src/hooks/passenger/usePassengerProfile.ts` — Added `savedPlaces` and `savedPlace` entries to `passengerQueryKeys`.
- `frontend/src/hooks/passenger/index.ts` — Re-exported Saved Places hooks.
- `frontend/src/pages/passenger/index.ts` — Exported `SavedPlacesPage`.
- `frontend/src/app/router.tsx` — Registered `/passenger/saved-places`.
- `frontend/src/layouts/PassengerLayout.tsx` — Added "Saved Places" sidebar nav link and breadcrumb label.
- `frontend/src/pages/passenger/PassengerProfilePage.tsx` — Added "Saved Places" shortcut card linking to `/passenger/saved-places`.

All M20.1 backend files, migrations, tests, and pre-existing untracked files were preserved untouched.

---

## 3. API Integration Details

`frontend/src/api/passenger/savedPlaces.ts` integrates with `/api/v1/users/me/saved-places` via `apiClient`:

- `listSavedPlaces(params?)` -> `GET /users/me/saved-places`
- `getSavedPlace(placeId)` -> `GET /users/me/saved-places/{placeId}`
- `createSavedPlace(payload)` -> `POST /users/me/saved-places`
- `updateSavedPlace(placeId, payload)` -> `PATCH /users/me/saved-places/{placeId}`
- `deleteSavedPlace(placeId)` -> `DELETE /users/me/saved-places/{placeId}`

`frontend/src/hooks/passenger/useSavedPlaces.ts`:
- `useSavedPlacesQuery` and `useSavedPlaceQuery` skip retries on `401`/`403`/`404` and retry once on transient errors.
- `useCreateSavedPlaceMutation`, `useUpdateSavedPlaceMutation`, and `useDeleteSavedPlaceMutation` update/remove the individual `savedPlace(id)` cache entry and invalidate `["passenger", "saved-places"]`.

---

## 4. UI Functionality

`frontend/src/pages/passenger/SavedPlacesPage.tsx` implements:
- **Display:** Renders Home (`Home`), Work (`Briefcase`), and Custom (`MapPin`) cards with type badge, label, address, optional landmark, coordinates, `{total} / 20 saved` badge, and `All` / `Home` / `Work` / `Custom` filter buttons.
- **Loading, Error & Empty States:** Accessible skeleton (`aria-busy="true"`), error banner with `Retry` button, and empty state CTA.
- **Add & Edit:** Responsive form supporting place type, label, address, optional landmark, numeric coordinates, and map selection. Edit mode populates existing values, computes a partial `PATCH` diff (preserving coordinates unless changed), and sends `landmark: null` when cleared.
- **Delete:** Inline confirmation dialog (`role="alertdialog"`) with `Cancel` and `Confirm Delete`, disabling buttons while pending.
- **Notifications & Submission Guard:** Inline `role="status"` success and `role="alert"` error banners using `extractApiErrorMessage`; submit buttons disable while `isSubmitting || createMutation.isPending || updateMutation.isPending`.

---

## 5. Validation Implementation

`savedPlaceFormSchema` in `frontend/src/lib/validation.ts` mirrors M20.1 backend rules:
- `place_type`: `home | work | custom`
- `label`: trimmed, `1–60` characters
- `address`: trimmed, `3–255` characters
- `landmark`: optional, trimmed, max `120` characters (converted to `null` when empty via `emptyToNull`)
- `latitude`: finite number in `[-90, 90]`
- `longitude`: finite number in `[-180, 180]`
- `MAX_SAVED_PLACES_PER_USER = 20`: disables "Add Saved Place" and shows a limit banner when `total >= 20`.

---

## 6. Map Integration

- Reuses `CoordinatePickerMap` (`@/components/passenger/CoordinatePickerMap`) with `onSelectPickup` and `onSelectDropoff` both wired to update `latitude` and `longitude` form fields (`setValue(..., { shouldValidate: true, shouldDirty: true })`).
- Existing saved coordinates are displayed on the map when editing, while manual address and coordinate inputs remain editable.
- Wrapped in `MapErrorBoundary` so any map rendering failure degrades to a manual-entry notice without crashing the page.

---

## 7. Test Results

- **TypeScript Check & Production Build (`npm run build`):**
  - `npx tsc --noEmit` — **PASSED** (0 errors)
  - `vite build` — **PASSED** (`1874 modules transformed`, `built in 22.76s`)
- **M20.2 Vitest Suite (`npx vitest run src/test/savedPlaces.test.tsx`):**
  - **4 passed (4)** in `5.42s`:
    1. API endpoint path & payload verification (`GET`, `POST`, `PATCH`, `DELETE`)
    2. Loading state, 500 error + retry flow, and empty state
    3. Create with `CoordinatePickerMap` SVG fallback click, client validation, 409 conflict handling, edit + clearing landmark (`landmark: null`), type filtering, and delete confirmation
    4. 20/20 limit enforcement (`Add Saved Place` disabled + limit banner)

---

## 8. Regression Results

Executed via:
```powershell
cd frontend; npx vitest run src/test/savedPlaces.test.tsx src/test/passengerProfile.test.tsx src/test/passengerBooking.test.tsx src/test/passengerHistoryPayments.test.tsx src/test/passengerNotifications.test.tsx src/test/rideSearch.test.tsx src/test/authFlows.test.tsx src/test/mapsComponents.test.tsx --no-file-parallelism
```
- `src/test/passengerProfile.test.tsx`: **PASSED** (all tests)
- `src/test/passengerBooking.test.tsx`: **PASSED** (all tests)
- `src/test/passengerHistoryPayments.test.tsx`: **PASSED** (all tests)
- `src/test/passengerNotifications.test.tsx`: **PASSED** (all tests)
- `src/test/rideSearch.test.tsx`: **PASSED** (all tests)
- `src/test/authFlows.test.tsx`: **PASSED** (all tests)
- `src/test/mapsComponents.test.tsx`: **PASSED** (all tests)
- `src/test/savedPlaces.test.tsx`: **PASSED** (4/4 after retry-timeout adjustment, re-verified alongside `npm run build`)

---

## 9. Known Limitations

- **Booking Integration Deferred:** `BookRidePage.tsx` saved-places picker integration is intentionally deferred to M20.3.
- **Full Frontend Suite / Live E2E:** Regression run covered all passenger, auth, ride search, and map component Vitest suites (8 files); full driver/admin Vitest files and Playwright live browser E2E were not run in M20.2.

---

## 10. Git Status

- **Branch:** `feat/m20-saved-places` (`2ea8a9c` base)
- **`git diff --check`:** exited `0` (no whitespace or conflict marker issues)
- **Modified tracked files:** M20.1 backend wiring (`backend/app/api/v1/router.py`, `backend/app/database/registry.py`, `backend/migrations/env.py`) + M20.2 frontend files (`frontend/src/app/router.tsx`, `frontend/src/hooks/passenger/index.ts`, `frontend/src/hooks/passenger/usePassengerProfile.ts`, `frontend/src/layouts/PassengerLayout.tsx`, `frontend/src/lib/validation.ts`, `frontend/src/pages/passenger/PassengerProfilePage.tsx`, `frontend/src/pages/passenger/index.ts`, `frontend/src/types/passenger.ts`)
- **Untracked M20.1/M20.2 files:** `backend/app/modules/saved_places/`, `backend/migrations/versions/g20a1b0d9e13_add_saved_places.py`, `backend/tests/test_m20_1_saved_places.py`, `docs/m20/`, `frontend/src/api/passenger/savedPlaces.ts`, `frontend/src/hooks/passenger/useSavedPlaces.ts`, `frontend/src/pages/passenger/SavedPlacesPage.tsx`, `frontend/src/test/savedPlaces.test.tsx`
- **Preserved pre-existing untracked items:** `M19_3_INDEPENDENT_CODE_REVIEW.zip`, `docs/ROADMAP_M15_M22_CURRENT_STATUS_AUDIT.md`, `docs/m13/M13_POST_MERGE_VERIFICATION_REPORT.md`, `docs/m17/M17_POST_MERGE_VERIFICATION_REPORT.md`, `docs/m18b/M18B_POST_MERGE_VERIFICATION_REPORT.md`, `docs/stitch/`, `frontend/tsconfig.node.tsbuildinfo`, `frontend/tsconfig.tsbuildinfo`
