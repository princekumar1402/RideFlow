# RideFlow M18 Lite — Pre-Implementation Audit & Implementation Plan

**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `main`
**HEAD:** `974c692be66c031e7c862dd9809aaceb56f5e4f0` (`974c692`)
**Mode:** Read-only pre-implementation audit (no code, dependency, migration, Docker, or Git modifications)
**Scope:** M18 Lite — Essential Interactive Maps using **MapLibre GL JS** at **₹0 API/provider cost**

---

## 1. Current Implementation Status

### 1.1 Git & Environment State
- Active branch is `main` at `974c692be66c031e7c862dd9809aaceb56f5e4f0`.
- Preserved untracked items (all untouched):
  - `docs/m13/M13_POST_MERGE_VERIFICATION_REPORT.md`
  - `docs/m17/M17_POST_MERGE_VERIFICATION_REPORT.md`
  - `docs/m18/M18_1_MAPS_ARCHITECTURE_REVIEW.md`
  - `docs/stitch/`
  - `frontend/tsconfig.node.tsbuildinfo`
  - `frontend/tsconfig.tsbuildinfo`
- No map library (`maplibre-gl`, `leaflet`, `pmtiles`) is installed in `frontend/package.json`.
- No frontend hosting manifest (`vercel.json`, `netlify.toml`, etc.) exists; local staging runs via `npm run build && npm run preview` (`compose.yaml` `staging_frontend`).

### 1.2 Explicitly Postponed (Out of Scope for M18 Lite)
- Self-hosted **Nominatim** geocoding / address autocomplete.
- Self-hosted **OSRM** road-network routing / turn-by-turn geometry.
- Any paid map APIs, billing activation, API credentials, or large self-hosted map infrastructure.

### 1.3 Existing Location, GPS & WebSocket Contracts (No Backend Changes Needed)

| Layer | Existing Contract / File | Verified Fields & Behavior |
|---|---|---|
| **WS Ticket Issuance** | `POST /api/v1/ws/tickets` (`backend/app/modules/tracking/router.py`) | Issues 30s single-use SHA-256 hashed ticket for `driver_location` or `trip_tracking`. |
| **Driver GPS Ingestion** | `WS /api/v1/ws/drivers/location` + `DriverWsLocationService.ingest_frame` (`backend/app/modules/tracking/service.py`) | Accepts `latitude`, `longitude`, `accuracy_meters`, `speed_mps`, `heading_deg`, `recorded_at`. Validates bounds, updates Redis via monotonic Lua script, syncs Postgres every `10s`, records `TripLocationHistory` every `15s`/`50m`. |
| **Passenger Live Tracking** | `WS /api/v1/ws/trips/{trip_id}/tracking` + `GET /api/v1/trips/{trip_id}/driver-location` | Streams `snapshot` & `location_update` frames containing `latitude`, `longitude`, `accuracy_meters`, `speed_mps`, `heading_deg`, `recorded_at`, `updated_at`, `freshness_status` (`live`/`stale`/`unavailable`), `eta_seconds`, `remaining_distance_meters` (Haversine). |
| **Trip Payload (`TripRead`)** | `backend/app/modules/trips/schemas.py` | **Already hydrated** with `pickup_address`, `pickup_latitude`, `pickup_longitude`, `dropoff_address`, `dropoff_latitude`, `dropoff_longitude`, `driver_name`, `vehicle_*`, `estimated_fare_paise`, `final_fare_paise`. |
| **Fare Estimation** | `POST /api/v1/fares/estimate` (`backend/app/modules/fares/service.py`) | Preserves `distance_source="straight_line_haversine"` and `FARE_ESTIMATED_AVERAGE_SPEED_MPS=8.33`. Unchanged in M18 Lite. |

### 1.4 Existing Map Placeholder & Usage Audit

`frontend/src/components/passenger/CoordinatePickerMap.tsx` is a static **SVG grid placeholder** hardcoded to Bengaluru (`CENTER_LAT=12.9716`, `CENTER_LNG=77.5946`, `LAT_SPAN=0.28`, `LNG_SPAN=0.34`) with straight dashed line and circle dots.

Exact usages discovered across `frontend/src/`:
1. `frontend/src/pages/passenger/BookRidePage.tsx:493` — Interactive pickup/drop-off selection; wired to `setValue("pickup_latitude" | "pickup_longitude" | "dropoff_latitude" | "dropoff_longitude")` and debounced `useFareEstimateQuery`.
2. `frontend/src/pages/passenger/FindingDriverPage.tsx:466` — Non-interactive route preview (`ride.pickup_*`, `ride.dropoff_*`).
3. `frontend/src/pages/passenger/ActiveTripTrackingPage.tsx:273` — Non-interactive live tracking map (`ride?.pickup_*`, `ride?.dropoff_*`, `driverLat`/`driverLng` from `ws.liveLocation ?? locationQuery.data`). Note: does **not** currently pass `heading_deg` or `freshness_status` into the map.
4. `frontend/src/pages/passenger/TripDetailsPage.tsx:287` — Non-interactive historical trip route preview (`ride.pickup_*`, `ride.dropoff_*`).
5. `frontend/src/test/passengerBooking.test.tsx:590` — Unit test directly rendering `<CoordinatePickerMap />`, clicking `role="img"` (`"Interactive coordinate picker map"`), and asserting `onSelectDropoff(12.9716, 77.5946)` and `onSelectPickup(...)`.

Missing map views:
- `frontend/src/pages/driver/DriverActiveTripPage.tsx` — Runs `useDriverGeolocation`, `useDriverLocationWs`, and `useDriverTripLocationQuery`, but renders **no map**.
- `frontend/src/pages/driver/DriverDashboardPage.tsx` — Runs `useDriverGeolocation` and `useDriverLocationWs`, but renders **no map** (optional compact live-position card).

---

## 2. Files & Components to Reuse Unchanged

| Path | Why Reused Unchanged |
|---|---|
| All `backend/` files | GPS ingestion, Redis Lua upsert, Pub/Sub fan-out, PostGIS `ST_DWithin` dispatch, `TripRead` hydration, and Haversine fare/ETA calculations are already complete. |
| `frontend/src/hooks/passenger/useTripTrackingWs.ts` | Already handles single-use WS ticket acquisition, monotonic timestamp filtering, stale/heartbeat status, exponential backoff reconnect, and terminal-trip close. |
| `frontend/src/hooks/driver/useDriverGeolocation.ts` | Already wraps `navigator.geolocation.watchPosition` with validation, monotonicity, and permission states. |
| `frontend/src/hooks/driver/useDriverLocationWs.ts` | Already streams GPS frames to `/ws/drivers/location` with REST fallback (`5s`). |
| `frontend/src/hooks/passenger/useFareEstimate.ts` & `usePassengerTrips.ts` | Preserve Haversine fare quote fetching and trip/ride polling without changes. |
| `frontend/src/lib/passengerPresets.ts` | Keep `BENGALURU_LOCATION_PRESETS` so existing presets, `BookRidePage`, `PassengerHomePage`, and tests remain intact. |

---

## 3. Files to Create or Modify

### 3.1 New Files to Create

| File | Purpose / Why Needed |
|---|---|
| `frontend/src/lib/mapConfig.ts` | Centralizes configurable map settings (`VITE_MAP_STYLE_URL`, optional attribution text/URL, default center/zoom) with safe free-tier defaults and zero paid keys. |
| `frontend/src/components/maps/MapView.tsx` | Reusable **MapLibre GL JS** wrapper (`useRef`/`useEffect`, lazy-loaded to protect initial bundle size), exposing click/pan/bounds fitting, mandatory OSM attribution (`© OpenStreetMap contributors`), and an automatic **non-WebGL fallback** (used automatically in jsdom tests or devices without WebGL). |
| `frontend/src/components/maps/DriverMarker.tsx` | Renders the live driver pin with smooth CSS transition, optional `heading_deg` bearing rotation arrow, and visual stale indicator (`freshness_status === "stale"`). |
| `frontend/src/components/maps/LocationPinMarker.tsx` | Reusable pickup (green) / drop-off (blue) pin component supporting optional drag-to-reposition (`draggable`, `onDragEnd`) for `BookRidePage`. |
| `frontend/src/components/maps/RouteLineLayer.tsx` | Draws a dashed straight-line GeoJSON `LineString` connecting pickup → drop-off (and optional driver → target during active trips) with explicit visual styling that communicates straight-line preview (no fake turn-by-turn road claims). |
| `frontend/src/components/maps/index.ts` | Barrel export for clean imports across passenger and driver pages. |
| `frontend/src/test/mapsLite.test.tsx` | Unit/integration tests covering `mapConfig`, WebGL fallback behavior, pickup/drop-off selection, driver marker heading/stale states, and `DriverActiveTripPage` map rendering. |

### 3.2 Existing Files to Modify

| File | Minimal Change | Why Needed |
|---|---|---|
| `frontend/package.json` & `frontend/package-lock.json` | Add `maplibre-gl` (BSD 3-Clause) only — **no** `react-map-gl` wrapper needed with React 19 (avoids peer-dep friction and keeps bundle minimal). | Required dependency for MapLibre GL JS rendering and CSS. |
| `frontend/vite.config.ts` | Add `build.rollupOptions.output.manualChunks` to isolate `maplibre-gl` into its own async chunk (optional, recommended). | Prevents inflating the main `index-*.js` chunk (`902.95 kB` currently) and speeds up non-map routes (auth, admin). |
| `frontend/src/lib/env.ts` | Add optional `mapStyleUrl` (`VITE_MAP_STYLE_URL`) and `mapTileAttribution` config accessors. | Keeps map styling configurable per environment (local, free-tier host, future self-hosted PMTiles) with zero hardcoded secrets. |
| `frontend/.env.example` | Document optional `VITE_MAP_STYLE_URL`, `VITE_MAP_DEFAULT_LAT`, `VITE_MAP_DEFAULT_LNG`, `VITE_MAP_DEFAULT_ZOOM`. | Clear developer and free-tier deployment setup without adding secrets. |
| `frontend/src/components/passenger/CoordinatePickerMap.tsx` | Upgrade internals to delegate to the new reusable `MapView` (lazy-loaded with the existing SVG schematic preserved as the automatic non-WebGL / loading fallback). Add optional `driverHeadingDeg` and `driverFreshness` props. | Upgrades **all 4 passenger pages** (`BookRidePage`, `FindingDriverPage`, `ActiveTripTrackingPage`, `TripDetailsPage`) in one place while preserving the exact prop API and `passengerBooking.test.tsx` compatibility. |
| `frontend/src/pages/passenger/ActiveTripTrackingPage.tsx` | Pass `driverHeadingDeg={effectiveLocation?.heading_deg}` and `driverFreshness={effectiveLocation?.freshness_status}` and use `trip.pickup_latitude ?? ride?.pickup_latitude` fallback chain instead of hardcoded Bengaluru fallback coords when `ride` is still loading. | Displays real-time driver rotation/staleness and avoids showing bogus Bengaluru pins before `rideQuery` resolves. |
| `frontend/src/pages/driver/DriverActiveTripPage.tsx` | Render the reusable read-only map (`CoordinatePickerMap` / `MapView`) showing `trip.pickup_*`, `trip.dropoff_*`, and the driver's live pin (`geolocation.reading ?? serverLocation`), plus `heading_deg`. | Closes the driver visibility gap using coordinates already hydrated on `TripRead` — zero backend changes. |
| `frontend/src/pages/driver/DriverDashboardPage.tsx` | *(Optional, small)* Show a compact current-location map pin when `geolocation.reading` is active and driver is online. | Lets online drivers confirm their broadcast GPS location visually before accepting an offer. |

---

## 4. Proposed Component Architecture

```text
frontend/src/components/maps/
├── MapView.tsx            # Core MapLibre GL JS container + auto WebGL fallback
├── LocationPinMarker.tsx  # Pickup / drop-off pins (draggable when interactive)
├── DriverMarker.tsx       # Live driver pin (heading_deg rotation + stale ring)
├── RouteLineLayer.tsx     # Straight-line GeoJSON preview (dashed, clearly non-routed)
└── index.ts

frontend/src/components/passenger/CoordinatePickerMap.tsx
└── Preserved public adapter/toolbar (Pick Pickup / Pick Destination + legend)
    ├── WebGL available  → lazy-loaded <MapView /> (MapLibre GL JS)
    └── Loading / no-WebGL (jsdom, restricted devices) → existing SVG schematic fallback
```

**Why this adapter architecture?**
- Zero duplication across the 4 passenger pages and 1–2 driver pages.
- Keeps existing props (`pickupLat`, `pickupLng`, `dropoffLat`, `dropoffLng`, `driverLat`, `driverLng`, `onSelectPickup`, `onSelectDropoff`, `interactive`, `caption`) intact.
- When M18 Full adds Nominatim/OSRM later, `RouteLineLayer` can accept a real GeoJSON road polyline and `LocationSearch` can sit beside `MapView` with zero page rewrites.

---

## 5. Passenger, Driver & Live Tracking Integration Plans

### 5.1 Passenger Booking (`BookRidePage.tsx`)
- Continues using existing `react-hook-form` fields, `BENGALURU_LOCATION_PRESETS`, and `useFareEstimateQuery` (Haversine).
- Clicking the map sets the active target (`pickup` or `dropoff`) via `onSelectPickup` / `onSelectDropoff`; dragging either pin updates the same form coordinates.
- Coordinate changes automatically trigger the existing 250ms debounced `POST /api/v1/fares/estimate` request.
- Fit-bounds keeps both pins comfortably visible when presets are clicked.

### 5.2 Passenger Finding Driver (`FindingDriverPage.tsx`) & Trip Details (`TripDetailsPage.tsx`)
- Automatically upgraded via `CoordinatePickerMap` adapter with `interactive={false}`: displays real map context, pickup & drop-off pins, and dashed straight-line preview with zero page-level logic changes.

### 5.3 Passenger Live Tracking (`ActiveTripTrackingPage.tsx`)
- Continues using `useTripTrackingWs` (with `5s` REST polling fallback) — **no extra polling or duplicate WS connections**.
- Passes `driverLat`, `driverLng`, `driverHeadingDeg`, and `driverFreshness` directly to `CoordinatePickerMap` → `DriverMarker`.
- Re-centers/fits bounds cleanly on first location arrival without yanking the map away if the user manually pans (expose a small "Recenter" button).
- Shows clear stale indicator (`freshness_status === "stale"`) and keeps existing `eta_seconds` and `remaining_distance_meters` telemetry card (Haversine).

### 5.4 Driver Trip View (`DriverActiveTripPage.tsx`)
- Uses `trip.pickup_latitude/longitude` and `trip.dropoff_latitude/longitude` (already hydrated on `TripRead`).
- Live driver marker source priority: `geolocation.reading` (instant local GPS) → `serverLocation` (Redis/Postgres snapshot fallback).
- Renders a clean card directly above or alongside "Trip GPS & Live Stream" on desktop (`lg:grid-cols-12`) and stacked on mobile.

---

## 6. Dependency, Tile Strategy & Free-Tier Deployment Requirements

- **New Dependency:** `maplibre-gl` (BSD 3-Clause, commercial-safe, ₹0 license). No paid SDKs or API keys.
- **No `react-map-gl` needed:** Avoids React 19 peer dependency conflicts and extra bundle weight.
- **Map Style / Tiles (Zero-Cost & Policy-Safe):**
  - Configure via `VITE_MAP_STYLE_URL` environment variable.
  - **Automated tests / Playwright E2E:** Use a local/blank inline MapLibre style (or the automatic SVG fallback) so tests make **zero external network calls** and never flake or hit rate limits.
  - **Development / demo preview:** Default to the official open MapLibre demo style (`https://demotiles.maplibre.org/style.json`) or documented OSM-compatible raster dev style — clearly labeled with `© OpenStreetMap contributors` attribution (`https://www.openstreetmap.org/copyright`) when OSM data is used. Do **not** hardcode `tile.openstreetmap.org` as unrestricted production infrastructure.
  - **Future production:** Swap `VITE_MAP_STYLE_URL` to a self-hosted **PMTiles** style URL (no code change required).
- **Free-Tier Static Hosting Compatibility:**
  - 100% static JS/CSS SPA — compatible with Vercel Hobby, Netlify Starter, Cloudflare Pages, and local `vite preview`.
  - Lazy-loading `maplibre-gl` + Vite `manualChunks` ensures non-map pages stay fast.
- **HTTP Header Note:** `backend/app/core/security_headers.py:86` sets `Permissions-Policy: geolocation=(), microphone=(), camera=()` on API responses. Confirm your frontend host/reverse proxy does **not** inherit `geolocation=()` on the SPA HTML document, or browser `navigator.geolocation` will be blocked for drivers.

---

## 7. Testing & Acceptance Criteria

### 7.1 Automated Tests (Targeted — Offline Only)
- **Existing tests (must remain green):**
  - `src/test/passengerBooking.test.tsx` (including the `CoordinatePickerMap` click callback test at line 590).
  - `src/test/tripTracking.test.tsx`
  - `src/test/m14c5DispatchLifecycle.test.tsx`
  - `src/test/driverAvailabilityGps.test.tsx`
- **New tests (`src/test/mapsLite.test.tsx`):**
  - Renders non-WebGL fallback safely in jsdom without runtime errors.
  - Verifies pickup/drop-off selection callbacks and coordinate bounds validation.
  - Verifies `DriverMarker` heading/stale state display and graceful null-location handling.
  - Verifies `DriverActiveTripPage` renders the map when `TripRead` carries pickup/dropoff coordinates and hides/handles gracefully when coords are null.
- **Typecheck & Build:** `npm run typecheck` and `npm run build` pass with `maplibre-gl` cleanly chunked.
- **Playwright E2E:** Run `npm run test:e2e` against isolated `rideflow_test` (using offline/fallback style — no external tile requests causing flakiness).

### 7.2 Acceptance Criteria
1. All 4 passenger pages and `DriverActiveTripPage` render real interactive MapLibre GL JS maps in WebGL-capable browsers with zoom/pan and attribution.
2. Booking click/drag updates pickup/drop-off coordinates and triggers existing Haversine fare quote (`distance_source="straight_line_haversine"`).
3. Passenger live tracking updates driver marker position (and heading when present) over existing WS with zero extra polling and clean stale indicator.
4. No paid APIs, keys, billing, Nominatim, or OSRM dependencies added.
5. Full compatibility with free-tier static hosting and existing non-WebGL Vitest suites.

---

## 8. Potential Conflicts, Risks & Limitations

| Risk / Conflict | Mitigation |
|---|---|
| **`passengerBooking.test.tsx:590` fails without WebGL in jsdom** | Preserve the SVG schematic renderer inside `MapView` as the automatic non-WebGL fallback with the same `role="img"` aria-label and linear projection. |
| **Bundle size bloat on initial load** | Dynamically `import()` `MapView` (`React.lazy` + `Suspense`) and isolate `maplibre-gl` in Vite `manualChunks`. |
| **User pan fighting live WS updates** | Only auto-fit bounds on initial load / route change; provide a "Recenter" button instead of snapping the camera on every GPS frame. |
| **Public tile reliability / OSMF policy** | Keep `VITE_MAP_STYLE_URL` configurable; never hit `tile.openstreetmap.org` in CI/E2E or high-traffic prod; use inline/fallback style in tests. |
| **Driver GPS `geolocation=()` header conflict** | Do not copy backend `Permissions-Policy: geolocation=()` onto the frontend HTML reverse-proxy config. |
| **Straight-line vs road route expectations** | Style route lines as dashed previews labeled "Direct route preview (Haversine estimate)" until OSRM is added in a later milestone. |
| **Unresolved `DriverTripRead` null coords** | `TripRead` allows optional `pickup_latitude`/`dropoff_latitude` (`null` on legacy rows); guard map rendering cleanly if coordinates are missing. |

---

## 9. Proposed Implementation Sequence

1. **Step 1 — Dependency & Config Foundation:** Install `maplibre-gl`, add `mapConfig.ts`, update `env.ts`, `.env.example`, and `vite.config.ts` (`manualChunks`).
2. **Step 2 — Reusable Map Primitives:** Build `MapView` (with WebGL detection + SVG fallback), `LocationPinMarker`, `DriverMarker`, `RouteLineLayer`, and `index.ts`.
3. **Step 3 — Upgrade `CoordinatePickerMap` Adapter:** Delegate to lazy-loaded `MapView` (preserving prop API + `driverHeadingDeg` / `driverFreshness`), automatically upgrading `BookRidePage`, `FindingDriverPage`, `ActiveTripTrackingPage`, and `TripDetailsPage`.
4. **Step 4 — Wire Tracking Metadata & Driver Map:** Update `ActiveTripTrackingPage` to pass heading/freshness and remove hardcoded Bengaluru fallback coordinates; integrate live map into `DriverActiveTripPage` (and optionally compact GPS preview in `DriverDashboardPage`).
5. **Step 5 — Tests, Build & Verification:** Add `mapsLite.test.tsx`, run targeted Vitest tests, `typecheck`, `build`, and Playwright E2E (offline style), and verify mobile responsiveness in Chromium.

**Blockers:** **None.** All required backend APIs, WebSocket streams, and `TripRead` coordinates already exist. Waiting for explicit approval to begin implementation.
