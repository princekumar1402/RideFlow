# RideFlow M20.3 — Passenger Saved Places Booking Integration Implementation Report

**Milestone:** M20.3 — Passenger Saved Places Booking Integration (API-009)  
**Branch:** `feat/m20-saved-places`  
**Base Commit:** `2ea8a9c` (`main` + preserved M20.1 & M20.2 changes)  
**Status:** Implementation & Verification Complete (Pending Independent Review)

---

## 1. Files Created and Modified

### Modified Files (1)
- `frontend/src/pages/passenger/BookRidePage.tsx` — Integrated `useSavedPlacesQuery`, pickup and drop-off saved-place `<select>` selectors, map synchronization, deletion/unavailable cleanup without overwriting manual fields, and loading/empty/error fallback UI.

### New Files (2)
- `frontend/src/test/savedPlacesBooking.test.tsx` — Focused Vitest integration suite for M20.3 saved-places booking flows.
- `docs/m20/M20_3_BOOKING_INTEGRATION_IMPLEMENTATION_REPORT.md` — This implementation report.

All M20.1 backend files, M20.2 frontend files, and pre-existing untracked files were preserved untouched.

---

## 2. Architecture & State-Management Decisions

- **Reuse of M20.2 Hooks:** `BookRidePage` fetches saved places via `useSavedPlacesQuery({ limit: 50, offset: 0 }, Boolean(authUser))` from `@/hooks/passenger`, sharing the React Query cache (`passengerQueryKeys.savedPlaces`) with `SavedPlacesPage`.
- **Non-Destructive Form State:** `BookRidePage` tracks `selectedPickupPlaceId` and `selectedDropoffPlaceId` separately from `react-hook-form` fields (`pickup_address`, `pickup_latitude`, `pickup_longitude`, `dropoff_address`, `dropoff_latitude`, `dropoff_longitude`).
- **Background Refetch Safety:** Background refetches of `savedPlacesQuery` never overwrite the form fields. If a previously selected saved place ID disappears from `validSavedPlaces`, only `selectedPickupPlaceId` / `selectedDropoffPlaceId` is reset to `""` while the passenger's current address and coordinates remain intact.
- **Manual / Map / Preset Switching:** Editing any address or coordinate input (`register(..., { onChange })`), clicking `CoordinatePickerMap`, or clicking a Bengaluru preset clears the corresponding `selected*PlaceId` back to `""` (`Choose a saved place (manual entry)`).

---

## 3. Saved-Place Pickup & Drop-off Integration

- **Pickup Selector (`#book-pickup-saved-place`):** Populates `pickup_address`, `pickup_latitude`, and `pickup_longitude` via `setValue(..., { shouldValidate: true })`.
- **Drop-off Selector (`#book-dropoff-saved-place`):** Populates `dropoff_address`, `dropoff_latitude`, and `dropoff_longitude` via `setValue(..., { shouldValidate: true })`.
- **Validation & Filtering:** Only saved places passing `isValidLatLng(place.latitude, place.longitude)` are listed.
- **Preserved Booking Behavior:** Manual address/coordinate entry, Bengaluru presets (`BENGALURU_LOCATION_PRESETS`), debounced Haversine fare estimation (`useFareEstimateQuery`), and ride submission (`POST /api/v1/rides`) remain unchanged.

---

## 4. Map Synchronization Details

- Selecting a saved place updates `pickup_latitude`/`pickup_longitude` or `dropoff_latitude`/`dropoff_longitude` in `react-hook-form`, which `BookRidePage` watches and passes directly to `CoordinatePickerMap` (`pickupLat`, `pickupLng`, `dropoffLat`, `dropoffLng`).
- Selecting coordinates directly on `CoordinatePickerMap` clears `selectedPickupPlaceId` / `selectedDropoffPlaceId` and updates the form coordinates, keeping map and form synchronized in both directions.

---

## 5. Error & Fallback Handling

- **Loading State:** Selectors show `"Loading saved places..."` and are disabled until the initial query settles.
- **API Error State:** Displays a non-intrusive `aria-live="polite"` notice (`"Saved places could not be loaded. You can still enter addresses manually or use presets."`) without using `role="alert"` (preventing collision with booking submission error alerts) and without blocking manual entry, map selection, presets, or booking submission.
- **Empty State:** Displays `"No saved places yet."` with a link to `/passenger/saved-places` while keeping manual entry and Bengaluru presets enabled.

---

## 6. Tests Executed & Exact Results

Executed in `frontend/`:

1. **TypeScript Check (`npx tsc --noEmit`):** **PASSED** (exit `0`)
2. **Production Build (`npm run build`):** **PASSED** (`1874 modules transformed`, `built in 23.43s`)
3. **Vitest Suites (`--no-file-parallelism`):**
   ```powershell
   npx vitest run src/test/savedPlacesBooking.test.tsx src/test/passengerBooking.test.tsx src/test/savedPlaces.test.tsx src/test/mapsComponents.test.tsx src/test/rideSearch.test.tsx --no-file-parallelism
   ```
   - **Result:** **5 test files passed (5), 25 tests passed (25)** in `83.13s` (exit `0`):
     - `src/test/savedPlacesBooking.test.tsx` (2 passed: pickup/dropoff selection, map sync, switching between saved places, background-refetch deletion safety, map click fallback, Bengaluru preset fallback, ride submission, loading/empty/error states)
     - `src/test/passengerBooking.test.tsx` (passed)
     - `src/test/savedPlaces.test.tsx` (passed)
     - `src/test/mapsComponents.test.tsx` (6 passed)
     - `src/test/rideSearch.test.tsx` (passed)

---

## 7. Git Status & Diff Summary

- **Branch:** `feat/m20-saved-places` (`2ea8a9c`)
- **`git diff --check`:** exited `0`
- **`BookRidePage.tsx` diff:** `+161 / -5` lines

---

## 8. Known Limitations

- **Live Browser E2E Deferred:** Browser E2E verification across backend + frontend (`M20.4`) is deferred to the next milestone.
- **Targeted Vitest Scope:** Verification ran the 5 booking, saved-places, map, and ride-search suites rather than the entire repository test suite.
