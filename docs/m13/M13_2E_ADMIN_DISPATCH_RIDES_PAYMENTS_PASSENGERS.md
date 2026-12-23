# M13.2E — Admin Dispatch, Ride/Trip, Payment & Passenger Screens

## Scope Implemented

1. **Dispatch Monitoring (`/admin/dispatch`)**
   - Component: `frontend/src/pages/admin/AdminDispatchPage.tsx`
   - Supported backend endpoints:
     - `GET /api/v1/dispatch/{dispatch_id}`
     - `GET /api/v1/dispatch/rides/{ride_id}`
   - Behavior: Read-only UUID lookup with client-side UUID validation, status badge, candidate distance, timestamps, cancellation reason, notes, error retry, and a clear scope notice that global dispatch listing and reassignment/cancel/retry mutations are not exposed by the backend.

2. **Ride & Trip Monitoring (`/admin/rides`)**
   - Component: `frontend/src/pages/admin/AdminRidesPage.tsx`
   - Supported backend endpoints:
     - `GET /api/v1/trips/{trip_id}`
     - `GET /api/v1/trips/rides/{ride_id}`
     - `GET /api/v1/trips/{trip_id}/fare`
   - Behavior: Read-only UUID lookup displaying `TripRead` fields and finalized `TripFareRead` breakdown formatted in INR via `formatInrFromPaise`, plus a scope notice that global trip lists and street addresses are not exposed by `TripRead`.

3. **Payment & Refund Management (`/admin/payments`)**
   - Component: `frontend/src/pages/admin/AdminPaymentsPage.tsx`
   - Supported backend endpoints:
     - `GET /api/v1/trips/{trip_id}/payment`
     - `GET /api/v1/payments/{payment_id}/refunds`
     - `GET /api/v1/refunds/{refund_id}`
   - Behavior: Read-only UUID lookup by Trip ID (payment + associated refunds) or Refund ID, formatting all paise fields in INR via `formatInrFromPaise`, with a scope notice that global payment/refund list endpoints do not exist.

4. **Passenger Management (`/admin/passengers`)**
   - Component: `frontend/src/pages/admin/AdminPassengersPage.tsx`
   - Behavior: Honest capability notice explaining that `GET /api/v1/admin/passengers` and admin passenger management endpoints are not implemented in the FastAPI backend. No mock rows or unrelated endpoint calls are rendered.

## Shared Infrastructure Updated

- Types: `frontend/src/types/admin.ts`
- API client: `frontend/src/api/admin/operations.ts`, `frontend/src/api/admin/index.ts`
- Hooks: `frontend/src/hooks/admin/useAdminOperations.ts`, `frontend/src/hooks/admin/index.ts`
- Pages & Routing: `frontend/src/pages/admin/index.ts`, `frontend/src/layouts/AdminLayout.tsx`, `frontend/src/app/router.tsx`
- Tests: `frontend/src/test/adminOperations.test.tsx`

## Verification Results

- `npm run typecheck` (`tsc --noEmit`): PASS (0 errors)
- `npm run build` (`tsc --noEmit && vite build`): PASS (`dist/assets/index-DjRFP4PU.js` 992.58 kB, built in 17.46s)
- `npm test` (`vitest run`): PASS (`20` test files passed, `102` tests passed, `0` failed, `0` skipped; includes `5` new tests in `src/test/adminOperations.test.tsx`)
- `git diff --check`: PASS (no whitespace errors)
