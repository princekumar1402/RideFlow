# RideFlow — M18.1 Zero-Cost Interactive Maps Architecture & Provider Selection Review

**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `main`
**Base Commit (`HEAD` == `origin/main`):** `974c692be66c031e7c862dd9809aaceb56f5e4f0` (`974c692`)
**Mode:** Read-only architecture review (no code, dependencies, migrations, or Docker changes)
**Target Operating Cost:** ₹0 recurring third-party API / provider cost

---

## 1. Preflight & Repository Safety

- **Active branch:** `main`, synchronized with `origin/main` at `974c692be66c031e7c862dd9809aaceb56f5e4f0` (M17 PR #8 merged).
- **Post-merge reference:** `docs/m17/M17_POST_MERGE_VERIFICATION_REPORT.md` reviewed (`VERIFIED WITH LIMITATIONS`: `LIM-M14-01` live Razorpay Test Mode pending credentials; post-merge targeted backend rerun interrupted while pre-merge full suite passed `394 passed, 1 deselected`).
- **Preserved untracked items (untouched):**
  - `docs/m13/M13_POST_MERGE_VERIFICATION_REPORT.md`
  - `docs/m17/M17_POST_MERGE_VERIFICATION_REPORT.md`
  - `docs/stitch/`
  - `frontend/tsconfig.node.tsbuildinfo`
  - `frontend/tsconfig.tsbuildinfo`
- **Local hardware inspection note:** `Get-CimInstance` was denied in the command sandbox (`Access to a CIM resource was not available`), and `Get-PSDrive C` reported `0` free/used inside the sandboxed view. Actual host CPU, RAM, and SSD free space must be verified directly before starting self-hosted Nominatim/OSRM containers.

---

## 2. Existing RideFlow Location Infrastructure Audit

### 2.1 Backend — Already Built & Reusable As-Is

RideFlow already has a production-grade geospatial, GPS ingestion, and real-time tracking backend inside the FastAPI modular monolith:

| Capability | Existing Implementation | Reuse Status |
|---|---|---|
| **Driver GPS Ingestion (WS)** | `WS /api/v1/ws/drivers/location` (`tracking/router.py`, `DriverWsLocationService.ingest_frame` in `tracking/service.py`) with single-use SHA-256 hashed tickets (`POST /api/v1/ws/tickets`, TTL `30s`). | **Reuse unchanged** |
| **Telemetry Validation** | `DriverService.validate_telemetry_bounds` & `evaluate_location_delta` (`TRACKING_MAX_ACCURACY_METERS=200.0`, `TRACKING_MAX_AGE_SECONDS=60`, `TRACKING_MAX_FUTURE_SKEW_SECONDS=10`, `TRACKING_MAX_PLAUSIBLE_SPEED_MPS=60.0`, `TRACKING_DUPLICATE_DISTANCE_METERS=1.0`). | **Reuse unchanged** |
| **Atomic Redis Location Store** | `atomic_upsert_driver_location` (`core/redis.py`) using a monotonic Lua script on `driver:location:{driver_profile_id}` with TTL `TRACKING_REDIS_TTL_SECONDS=120`. Rejects `out_of_order` and deduplicates identical updates. | **Reuse unchanged** |
| **Throttled PostgreSQL Persistence** | Upserts `driver_locations` every `TRACKING_DB_SYNC_INTERVAL_SECONDS=10` (or when Redis is unavailable). | **Reuse unchanged** |
| **Route Breadcrumb History** | `TripLocationHistory` (`tracking/models.py`) samples `IN_PROGRESS` WGS84 coordinates every `15s` or `50m` (`TRACKING_HISTORY_SAMPLE_SECONDS=15`, `TRACKING_HISTORY_SAMPLE_METERS=50.0`), indexed by `(trip_id, recorded_at)`, purged in batches of `1000` after `30` days (`tracking/purge.py`). | **Reuse unchanged** |
| **Live Passenger Tracking (WS + REST)** | `WS /api/v1/ws/trips/{trip_id}/tracking` (`TripConnectionManager` in `tracking/manager.py` via Redis Pub/Sub `trip:location:{trip_id}` with heartbeats every `25s`, timeout `10s`, stale threshold `30s`) + `GET /api/v1/trips/{trip_id}/driver-location` (Redis-first with PostgreSQL fallback and lazy cache heal). | **Reuse unchanged** |
| **PostGIS Spatial Indexing & Dispatch** | `RideRequest.pickup_location` / `dropoff_location` (`rides/models.py`) and `DriverLocation.location` use `GEOGRAPHY(POINT, 4326)` with GIST indexes. `DispatchRepository.find_eligible_candidates` (`dispatch/repository.py`) runs `ST_DWithin` (`DISPATCH_SEARCH_RADIUS_METERS=5000.0`) and `ST_Distance` with 13 eligibility gates. | **Reuse unchanged** |
| **Haversine Distance & ETA** | `_haversine_meters` used in `FareService.estimate_fare` (`distance_source="straight_line_haversine"`, `FARE_ESTIMATED_AVERAGE_SPEED_MPS=8.33` ≈ 30 km/h) and `TripTrackingService._compute_eta` (emits `eta_seconds` and `remaining_distance_meters` on both REST and WS `location_update` frames). | **Reuse as fallback** |

### 2.2 Backend — Missing Capabilities (Gaps for M18)

1. **Address Geocoding & Reverse Geocoding API:** No endpoint or adapter exists to convert free-text search queries to `(lat, lng)` or `(lat, lng)` pin drops to human-readable addresses.
2. **Road-Network Routing API:** No endpoint or adapter exists to return road-snapped polyline geometry (GeoJSON / encoded polyline), road distance, or road-based duration between two points. `FareQuote` records `distance_source="straight_line_haversine"` and `TripTrackingService._compute_eta` uses straight-line distance.
3. **Optional PostGIS Trip Path Exposure:** `TripLocationHistory` stores waypoints and exposes `TripLocationHistoryPage` (`limit`/`offset`), which can feed completed-trip actual-route polylines directly without schema changes.

### 2.3 Frontend — Exact Current State & Gaps

| File | Current Implementation | Exact Gap |
|---|---|---|
| `frontend/src/components/passenger/CoordinatePickerMap.tsx` | Static **SVG grid placeholder** hardcoded around Bengaluru (`CENTER_LAT=12.9716`, `CENTER_LNG=77.5946`, `LAT_SPAN=0.28`, `LNG_SPAN=0.34`), straight dashed `<line>`, and circle dots. | No real map tiles, pan/zoom, road route geometry, marker heading/rotation, attribution, or geolocation centering. |
| `frontend/src/pages/passenger/BookRidePage.tsx` | Uses hardcoded `BENGALURU_LOCATION_PRESETS` + manual form inputs and `CoordinatePickerMap`. | No address autocomplete / search (`LocationSearch`), no reverse geocoding when dragging/clicking the pin, no road route preview or road distance/ETA before booking. |
| `frontend/src/pages/passenger/ActiveTripTrackingPage.tsx` | Connects `useTripTrackingWs` (with REST polling fallback every `5s`) and passes `ws.liveLocation ?? locationQuery.data` into read-only `CoordinatePickerMap`. | Placeholder SVG only; no road polyline from driver → pickup (during `accepted`) or driver → dropoff (during `in_progress`), no heading-rotated vehicle marker, no fit-bounds controls. |
| `frontend/src/pages/driver/DriverActiveTripPage.tsx` | Runs `useDriverGeolocation` + `useDriverLocationWs` + `useDriverTripLocationQuery`, renders status cards and fare/payment actions. | **No map component rendered at all** — driver cannot visually inspect pickup, dropoff, route, or own GPS pin. |
| `frontend/package.json` | No map library installed (`react 19.1.0`, `vite`, `tailwindcss`, `lucide-react`, `@tanstack/react-query`). | Needs selected map renderer dependency (e.g., `maplibre-gl` + optionally `pmtiles` or `react-map-gl`). |

---

## 3. Zero-Cost Map Rendering Evaluation

### 3.1 Option A — MapLibre GL JS (Recommended)

- **Official Docs:** https://maplibre.org/
- **License:** **BSD 3-Clause** (permissive, commercial use allowed, no mandatory fees or copyleft).
- **Rendering:** GPU-accelerated WebGL vector tile renderer (also supports raster tile sources).
- **React Integration:** Either a thin custom `useRef`/`useEffect` wrapper (preferred for React 19 compatibility and minimal abstraction bloat) or `react-map-gl/maplibre` (`vis.gl`).
- **RideFlow Fit:**
  - Crisp Retina/high-DPI rendering at any zoom level on mobile and desktop.
  - Native GeoJSON layers for road polylines (dashed pickup approach + solid active trip route).
  - Smooth hardware-accelerated marker updates and `heading_deg` bearing rotation for the driver icon.
  - Native support for **PMTiles** (`pmtiles://`) protocol via Protomaps, enabling **serverless/zero-tile-server static hosting** of vector tiles.
- **Limitations:** Requires WebGL support (present on virtually all modern mobile/desktop browsers; graceful fallback to coordinate cards/list if WebGL context fails). Bundle size is larger than Leaflet (~200–250 kB gzipped; mitigated via Vite lazy chunking for map routes).

### 3.2 Option B — Leaflet

- **Official Docs:** https://leafletjs.com/
- **License:** **BSD 2-Clause** (permissive, commercial use allowed).
- **Rendering:** DOM/SVG/Canvas 2D raster tile renderer.
- **React Integration:** `react-leaflet` (note: verify peer-dependency compatibility with React 19 before adopting; vanilla wrapper avoids peer conflicts).
- **RideFlow Fit:** Very lightweight (~40 kB gzipped), works without WebGL, simple setup for raster tiles, markers, and polylines.
- **Limitations:** Raster tiles are blurry on fractional zoom and lack rotation/pitch; self-hosting raster tiles (`renderd`/Mapnik) consumes far more CPU and disk cache than serving static PMTiles vector tiles; default marker icons need Vite asset bundling fixes.

### 3.3 OpenStreetMap Data & Tile Serving Policies

- **Data License:** Open Data Commons Open Database License (**ODbL**). Free for commercial use.
- **Mandatory Attribution:** https://www.openstreetmap.org/copyright — Visible `© OpenStreetMap contributors` notice linking to `https://www.openstreetmap.org/copyright` is required on every map view regardless of whether tiles are public or self-hosted.
- **Public OSMF Tile Servers (`tile.openstreetmap.org`):** https://operations.osmfoundation.org/policies/tiles/
  - **NOT unrestricted production infrastructure.** Strict fair-use policy, no SLA, access can be blocked without notice.
  - Requires custom descriptive `User-Agent` (and valid `Referer` on web), respecting HTTP cache headers, and **strictly forbids bulk downloading/scraping/offline prefetching**.
  - Suitable **only** for low-volume early local prototyping — **never** for production traffic or automated E2E CI suites hitting public servers.
- **Self-Hosted Tile Options:**
  1. **Protomaps PMTiles (Recommended):** Single static `.pmtiles` archive served via HTTP Range Requests (Nginx, Caddy, local FastAPI static/range endpoint in dev, or Cloudflare R2 / object storage in prod). **Zero tile-server RAM/CPU overhead.**
     - Estimated **Kerala** extract (`bbox 74.85,8.18,77.42,12.80`, `maxzoom 15`): **~150 MB – 350 MB** (under **50 MB** at `maxzoom 12–13`).
     - Estimated **South India / All-India**: significantly larger (All-India `india-latest.osm.pbf` is ~1.6 GB; PMTiles archive roughly proportional by zoom level — measure during M18.2 extract build).
  2. **Raster Tile Server (`openstreetmap-carto` + `mod_tile`/`renderd`):** Requires PostgreSQL + Mapnik + heavy RAM/CPU for on-the-fly PNG rendering. Overkill compared to PMTiles.
  3. **TileServer GL / Martin:** Open-source vector tile server containers if dynamic PostGIS vector tiles are ever needed later; unnecessary initially when serving static PMTiles.

---

## 4. Zero-Cost Geocoding Evaluation

### 4.1 OSMF Public Nominatim Policy

- **Policy:** https://operations.osmfoundation.org/policies/nominatim/
- **Strict rate limit:** **1 request/second maximum** across the entire application combined.
- **Autocomplete / Search-as-you-type:** **Explicitly prohibited** on `nominatim.openstreetmap.org` (violators receive HTTP 403/429 blocks).
- **Descriptive `User-Agent` / `Referer` + contact email required.**
- **Conclusion:** Public Nominatim **cannot** power interactive booking autocomplete in production.

### 4.2 Self-Hosted Options Comparison

| Engine | License | Strengths | Resource Profile (Kerala ~170–180 MB PBF) | Limitations |
|---|---|---|---|---|
| **Nominatim** (https://nominatim.org/) | GPL-2.0 (network-service self-hosting permitted commercially; keep attribution) | Gold-standard OSM address hierarchy & reverse geocoding; mature Docker images; supports India/Kerala PBF (`kerala-latest.osm.pbf`). | **4–8 GB RAM**, **10–15 GB SSD** (PostgreSQL + PostGIS gazetteer expansion). No RAM disk needed for Kerala. Whole India (`~1.6 GB` PBF) needs substantially more RAM/SSD and longer import. | Not designed for fuzzy type-ahead autocomplete out of the box; backend should debounce (`>=400ms`), require `>=3` chars, and cache results in Redis. |
| **Photon** (Komoot, OpenSearch/Elasticsearch) | Apache 2.0 | **Built specifically for fast autocomplete / search-as-you-type and typo tolerance** over OSM data (can even import from a Nominatim DB or prebuilt dumps). | Higher JVM/OpenSearch RAM footprint (**~2–4 GB+ RAM** for regional extract; larger for full India). | Less accurate on complex Indian structured reverse-geocoding edge cases than Nominatim; heavier JVM footprint on modest dev laptops. |

### 4.3 Pragmatic Zero-Cost Recommendation for Geocoding

- **Backend `GeocodingProvider` protocol** with three interchangeable adapters:
  1. **`FakeGeocodingProvider`** (for automated pytest/Playwright E2E — deterministic, offline, zero network).
  2. **`NominatimGeocodingProvider`** (pointing to **self-hosted** local/staging Nominatim instance by default; Redis-cached by normalized query / rounded `(lat, lng)` to slash lookup load).
  3. **Optional future `PhotonGeocodingProvider`** behind the same interface if fuzzy autocomplete quality becomes a priority (no code rewrite required).
- **Note on dev ergonomics:** Keep **explicit submit/debounced search** (`Enter` or 500ms+ debounce, minimum 3 chars) and **pin-drop reverse geocoding** so the app never spams even a self-hosted geocoder. Never point automated tests or production traffic at public `nominatim.openstreetmap.org`.

---

## 5. Zero-Cost Routing Evaluation

| Criterion | OSRM (https://project-osrm.org/) | GraphHopper OSS (https://github.com/graphhopper/graphhopper) |
|---|---|---|
| **License** | **BSD 2-Clause** | **Apache 2.0** |
| **Language** | C++ (minimal runtime overhead) | Java (JVM overhead) |
| **Kerala (~170–180 MB PBF) RAM** | **< 1 GB RAM** (preprocessing comfortably under 4–8 GB RAM) | **~1–2 GB RAM** (including JVM heap) |
| **Query Latency** | Sub-millisecond to low-ms (Contraction Hierarchies / MLD) | Low-ms (CH / flexible A*) |
| **Turn-by-Turn & Geometry** | GeoJSON/polyline route geometry, distance, duration, steps | GeoJSON/polyline, route alternatives, flexible custom weights |
| **India / Kerala Road Nuances** | Excellent raw speed; rigid weights once preprocessed | Easier custom runtime profiles (e.g., penalizing narrow rural roads / two-wheelers) without full re-preprocessing |
| **Deployment Simplicity** | Very simple 3-step Docker preprocessing (`extract` → `partition` → `customize` or `contract`) + `osrm-routed` | Simple Docker container; JVM tuning required for tight RAM limits |

### Recommendation for Routing

- **Primary choice: Self-hosted OSRM (`car` profile, MLD or CH pipeline)** behind a backend `RoutingProvider` protocol:
  - Smallest RAM/CPU footprint (< 1 GB runtime RAM for Kerala; easy to colocate on the same VPS/dev machine as RideFlow).
  - BSD 2-Clause license, commercial-safe, zero API cost.
  - Fastest point-to-point route geometry, road distance, and road duration.
- **Fallback (always enabled): Existing Haversine calculation (`_haversine_meters` + `FARE_ESTIMATED_AVERAGE_SPEED_MPS`)**:
  - If OSRM is disabled or temporarily unreachable, `GET /api/v1/maps/route` and `FareService` / `TripTrackingService` degrade gracefully to straight-line Haversine (and explicitly report `distance_source: "straight_line_haversine"` vs `"osrm"` so billing transparency is preserved).
- **Important Fare Policy Guardrail:** Do **not** silently switch persisted `FareQuote` / `TripFare` calculations from Haversine to OSRM until road-distance fares are explicitly validated and approved, because existing M10/M14 financial tests and pricing assumptions assume `straight_line_haversine` unless configured via a feature flag (e.g., `ROUTING_USE_FOR_FARE_ESTIMATES=false` initially).

---

## 6. Proposed Provider-Independent Architecture

Keep RideFlow as a **FastAPI modular monolith** + **React SPA**. No microservices redesign.

### 6.1 Backend (New `maps` Module — Minimal Adapters Only)

```text
backend/app/modules/maps/
├── __init__.py
├── providers.py      # GeocodingProvider & RoutingProvider Protocols
│                     # + Fake/Disabled adapters (tests)
│                     # + NominatimGeocodingProvider (self-hosted HTTP + Redis cache)
│                     # + OsrmRoutingProvider (self-hosted HTTP + Haversine fallback)
├── schemas.py        # GeocodeResult, ReverseGeocodeResult, RouteResponse (GeoJSON LineString)
├── service.py        # Input validation, rate-limit integration, Redis caching, fallback logic
└── router.py         # GET /api/v1/maps/geocode
                      # GET /api/v1/maps/reverse
                      # GET /api/v1/maps/route
```

- **Reuse unchanged:** Driver GPS WS ingestion, Redis monotonic Lua hash, throttled `driver_locations` sync, `TripLocationHistory`, Pub/Sub `trip:location:{trip_id}`, PostGIS `ST_DWithin` dispatch, and `_haversine_meters`.
- **Caching:** Cache geocoding results (normalized query, TTL e.g. 24h) and reverse geocoding (lat/lng rounded to 4 decimals ≈ 11m, TTL 24h) in existing Redis.
- **No database migration required** for M18.1–M18.6 (all coordinates already stored in `ride_requests`, `driver_locations`, and `trip_location_history`).

### 6.2 Frontend (Provider Abstraction & Reusable Components)

```text
frontend/src/components/maps/
├── MapProvider.tsx        # Reads config (tile/style URL, attribution, fallback mode, default center)
├── MapView.tsx            # MapLibre GL JS container (lazy-loaded, WebGL error boundary, attribution)
├── DriverMarker.tsx       # Smooth position update + heading_deg bearing rotation + stale indicator
├── PickupMarker.tsx       # Accessible pickup pin (draggable when interactive)
├── DropoffMarker.tsx      # Accessible drop-off pin (draggable when interactive)
├── RoutePolyline.tsx      # GeoJSON LineString layer (solid active route, dashed straight-line fallback)
└── LocationSearch.tsx     # Debounced search box calling /api/v1/maps/geocode + keyboard selection

frontend/src/hooks/maps/
├── useMapLocation.ts      # Manages pickup/dropoff selection, pin drag, reverse geocode sync
└── useDriverTracking.ts   # Thin adapter combining useTripTrackingWs + REST fallback + optional route ETA refresh
```

- Keep `CoordinatePickerMap`'s prop contract compatible (or migrate `BookRidePage` and `ActiveTripTrackingPage` behind the new `MapView`) so existing Vitest suites continue passing cleanly with mocked/non-WebGL environments (jsdom has no WebGL).

---

## 7. Live Tracking Architecture

Reuse the existing WebSocket pipeline end-to-end without duplicate GPS ingestion or higher polling frequency:

```text
Driver browser (useDriverGeolocation)
   │  existing GPS watchPosition (no frequency increase)
   ▼
useDriverLocationWs  ──WS /api/v1/ws/drivers/location──►  DriverWsLocationService
                                                            ├─ Redis monotonic Lua upsert
                                                            ├─ Throttled DB upsert (10s)
                                                            ├─ TripLocationHistory sample (15s / 50m)
                                                            └─ Redis Pub/Sub trip:location:{trip_id}
                                                                         │
Passenger browser (useTripTrackingWs + useDriverTracking) ◄──────────────┘
   ├─ DriverMarker updates position + heading_deg directly from WS frame
   ├─ ETA & remaining distance shown from WS/REST (straight-line Haversine immediate;
   │   optional throttled OSRM route refresh every 20–30s or >150m displacement only)
   └─ Reconnect backoff / stale (>30s) badge / REST fallback (5s) preserved verbatim
```

- **Why not call OSRM on every GPS frame?** Calling routing on every 1–2s GPS tick wastes driver/passenger bandwidth and server CPU. Refresh road route geometry only on: (a) initial trip load, (b) trip status transition (`accepted` → `in_progress`), or (c) significant deviation / throttled interval (e.g., ≥ 20–30s and ≥ 150m moved).

---

## 8. Zero-Cost Deployment & Resource Evaluation

### 8.1 Geographic Scope Mismatch Alert (Kerala vs Bengaluru)

> **Important codebase finding:** Existing `CoordinatePickerMap.tsx`, `BENGALURU_LOCATION_PRESETS`, and passenger E2E specs are centered on **Bengaluru, Karnataka (`12.9716, 77.5946`)**, whereas this review evaluates **Kerala (`74.85, 8.18, 77.42, 12.80`)** as an example initial operating area.
>
> **Recommendation:** Parameterize `MAP_DEFAULT_CENTER_LAT`, `MAP_DEFAULT_CENTER_LNG`, `MAP_DEFAULT_ZOOM`, and optional `MAP_BOUNDS` via environment variables. Choose **either**:
> - **Kerala-only extract** (smallest footprint, ~170–180 MB PBF) if operating strictly in Kerala and updating dev presets, **OR**
> - **Geofabrik `southern-zone-latest.osm.pbf` (South India: Karnataka + Kerala + TN + AP + TS)** so both **existing Bengaluru test/preset coordinates** and **Kerala** work out of the box.

### 8.2 Incremental Deployment Profile (Opt-In Docker Compose `--profile maps`)

Do **not** bundle heavy map services into the default `docker compose up` stack or download large datasets automatically.

| Service | Dev Footprint (Kerala extract, ~170–180 MB PBF) | Production Notes (All-India `~1.6 GB` PBF) |
|---|---|---|
| **MapLibre Frontend** | Browser-side (~200–250 kB gzipped lazy chunk). **0 server RAM.** | Same static SPA bundle. |
| **PMTiles Vector Archive** | Static file (`kerala.pmtiles`, ~150–350 MB at z15; <50 MB at z12–13). Served via local Nginx/range endpoint. **~10–30 MB RAM.** | Host on S3-compatible storage with HTTP Range + CORS (e.g., Cloudflare R2 for $0 egress within free tier, or existing CDN/VPS Nginx). |
| **Nominatim (Self-Hosted)** | **4–8 GB RAM**, **10–15 GB SSD**, import completes quickly on SSD (no RAM disk needed for Kerala). | Needs substantially more RAM (16–64 GB+), fast NVMe, and hours of import for full India. |
| **OSRM (Self-Hosted, `car`)** | **< 1 GB runtime RAM** (preprocessing < 4–8 GB RAM), **~1–2 GB disk**. Very fast startup & microsecond/ms queries. | Larger RAM footprint for full-India CH/MLD graph (multi-GB RAM, NVMe recommended). |

- **Updates:** Manual/scheduled monthly or weekly re-download of Geofabrik `.osm.pbf` → rebuild `.osrm` / `.pmtiles` / Nominatim DB off-peak and swap volume atomically.
- **Dev machine strategy:** Develop and run all CI/Playwright tests against **`FakeGeocodingProvider` + `FakeRoutingProvider` + blank/local style** (zero downloads, zero RAM penalty). Opt into `--profile maps` only when actively verifying real tiles/geocoding/routing locally.

---

## 9. Cost Comparison Table

Software license cost, third-party API cost, and infrastructure/hosting cost are separated explicitly:

| Component | Recommended Option | Software License Cost | Third-Party API Cost | Hosting / Infra Cost | Key Limitations |
|---|---|---|---|---|---|
| **Map rendering** | MapLibre GL JS (BSD 3-Clause) | ₹0 | ₹0 | ₹0 (client-side WebGL; minor static JS bundle bytes) | Requires WebGL; larger JS bundle than Leaflet (~200–250 kB gz, lazy-loaded). |
| **Map data & tiles** | OpenStreetMap (ODbL) via **self-hosted PMTiles** | ₹0 | ₹0 | Self-hosted disk (~150–350 MB Kerala z15) + egress bandwidth (VPS or object storage) | Mandatory `© OpenStreetMap contributors` attribution. Public `tile.openstreetmap.org` is **not** guaranteed free prod infra. |
| **Geocoding** | **Nominatim** (self-hosted, GPL-2.0) behind `GeocodingProvider` (optional future Photon) | ₹0 | ₹0 | Self-hosted **4–8 GB RAM + 10–15 GB SSD** (Kerala); larger for All-India | Public Nominatim bans autocomplete & caps at 1 req/s. Self-hosted Nominatim is weaker at typo-tolerant type-ahead than Photon. |
| **Routing** | **OSRM** (self-hosted, BSD 2-Clause) behind `RoutingProvider` + Haversine fallback | ₹0 | ₹0 | Self-hosted **< 1 GB runtime RAM + ~1–2 GB disk** (Kerala); larger for All-India | No live traffic data; rigid weights after preprocessing. (GraphHopper OSS is an Apache 2.0 alternative if custom weights needed.) |
| **Live tracking** | Existing RideFlow GPS WS + Redis Lua/Pub-Sub + PostGIS + `TripLocationHistory` | ₹0 (owned) | ₹0 | Existing RideFlow backend/Redis/Postgres (no extra infra) | Straight-line ETA between throttled OSRM refreshes; no background mobile OS service in browser-only PWA. |

> **Honest ₹0 Assessment:** Recurring **third-party API / provider cost is ₹0** with no billing activation or usage-based API surprises. However, self-hosted tiles, Nominatim, and OSRM **do consume real RAM, SSD, CPU, and network egress** once deployed outside localhost. For a single small operating area (like Kerala), total footprint fits comfortably on a single modest VPS alongside RideFlow. **No paid API is required for M18.**

---

## 10. Licensing, Attribution, Security & Privacy

1. **ODbL Attribution:** Every rendered map (`MapView`) must display a visible `© OpenStreetMap contributors` attribution linking to `https://www.openstreetmap.org/copyright`.
2. **Backend Proxy Boundary:** Frontend never calls self-hosted Nominatim/OSRM directly over raw internal URLs; requests go through authenticated/rate-limited `/api/v1/maps/*` endpoints:
   - Protects internal Docker service addresses (`nominatim`, `osrm`) from direct public exposure.
   - Prevents SSRF (provider base URLs come strictly from server `Settings`, never user input).
   - Validates coordinate bounds (`-90..90`, `-180..180`), query length, and applies existing Redis rate limiting.
   - Enables centralized caching and fail-open Haversine fallback.
3. **PMTiles Security:** Static `.pmtiles` bucket/Nginx endpoint must serve public geographic tile data only (never user PII or KYC files — keep `staging_kyc_storage` strictly separate) with scoped CORS for `ALLOWED_ORIGINS` and HTTP `Range` support.
4. **Coordinate Privacy:** Trip tracking and route history remain strictly gated by existing RBAC/IDOR checks (owning passenger, assigned driver, or admin only). Do not log raw geocoding queries or passenger home addresses in unredacted info logs.

---

## 11. Proposed M18 Milestone Sequence

The requested sequence is sound and matches backend-to-frontend dependencies:

- **M18.1 (Current):** Architecture review, zero-cost provider selection, resource audit, and user decision sign-off.
- **M18.2:** Backend `maps` module (`GeocodingProvider` / `RoutingProvider` + fake/Nominatim/OSRM adapters + Redis cache + `/api/v1/maps/*` + unit tests) **and** Frontend `MapProvider` / `MapView` / marker / polyline foundation (MapLibre GL JS, lazy-loaded, attribution, WebGL fallback, jsdom mocks) + opt-in `--profile maps` Compose template (without auto-downloading PBFs).
- **M18.3:** Passenger booking integration (`LocationSearch`, draggable `PickupMarker`/`DropoffMarker`, pin-drop reverse geocoding, pre-booking road route preview; configurable default center/bounds).
- **M18.4:** Driver map integration (`DriverActiveTripPage` & `DriverDashboardPage` pickup/dropoff/route/live GPS visualization using existing `useDriverGeolocation` + `useDriverLocationWs`).
- **M18.5:** Passenger live tracking map (`ActiveTripTrackingPage` real map, heading-rotated `DriverMarker`, throttled OSRM route refresh, Haversine fallback, completed-trip actual breadcrumb polyline from `TripLocationHistory`).
- **M18.6:** Mobile responsiveness, bundle/perf budget check, stale/offline/WebGL-fallback hardening, Playwright E2E coverage (using fake offline map adapters), and final acceptance review.

---

## 12. Key Risks & Limitations

1. **No Live Traffic:** Open-source OSRM/GraphHopper compute free-flow / OSM-tagged speed ETAs, not Google/Waze real-time congestion ETAs. Mitigation: clearly label ETAs as estimates and allow configurable speed scaling factors.
2. **India Address Quality in OSM:** Rural/informal Indian addresses and landmarks may be missing or inconsistently formatted in OSM. Mitigation: always allow direct pin-drop selection on the map + editable human-readable address text field (already supported by `RideRequestCreate.pickup_address` / `dropoff_address`).
3. **Browser Geolocation & WebGL:** Browser `watchPosition` stops when the screen locks/backgrounds on many mobile OSes, and jsdom lacks WebGL. Mitigation: document native-app wrapper as post-MVP; ensure non-WebGL graceful fallback and clean Vitest mocks.
4. **Disk & RAM Growth for All-India:** Expanding from Kerala (`~170–180 MB` PBF) to All-India (`~1.6 GB` PBF) increases Nominatim/OSRM build time, SSD, and RAM requirements significantly. Mitigation: keep geographic extracts modular and rebuild on CI/build box, deploying only preprocessed artifacts.
5. **Fare Engine Consistency:** Switching `FareQuote` distance from Haversine to OSRM affects fare totals. Mitigation: keep `ROUTING_USE_FOR_FARE_ESTIMATES=false` by default until explicitly approved.

---

## 13. Decisions Requiring Explicit User Approval

Before beginning **M18.2**, please confirm these 8 decisions:

1. **Map Renderer:** **MapLibre GL JS** (recommended, BSD 3-Clause, vector tiles/PMTiles, smooth heading rotation) vs Leaflet (BSD 2-Clause, raster tiles).
2. **Tile Infrastructure:** **Self-hosted Protomaps PMTiles** (recommended, static file via HTTP Range, zero tile server CPU/RAM, dev uses local/minimal style) vs raster tile server vs temporary OSMF dev tiles (dev-only).
3. **Geocoding Engine:** **Self-hosted Nominatim** behind `GeocodingProvider` + Redis cache (recommended, 4–8 GB RAM for Kerala; `FakeGeocodingProvider` for CI/E2E) — or add **Photon** for fuzzy autocomplete?
4. **Routing Engine:** **Self-hosted OSRM** behind `RoutingProvider` + existing Haversine fallback (recommended, <1 GB RAM for Kerala, BSD 2-Clause) vs GraphHopper OSS (Apache 2.0, ~1–2 GB RAM, custom weights).
5. **Initial Geographic Scope:** **Kerala-only** (`kerala-latest.osm.pbf`, ~170–180 MB; smallest footprint, requires updating Bengaluru presets if strict) **vs South India** (`southern-zone-latest.osm.pbf`, covers both Kerala and existing Bengaluru test presets)?
6. **Local Resource Confirmation:** Confirm your development machine's actual RAM and free SSD space before enabling the opt-in `--profile maps` Compose services (sandbox blocked `Get-CimInstance`).
7. **Fare Distance Policy:** Keep `FareQuote` / `TripFare` on **`straight_line_haversine`** initially (`ROUTING_USE_FOR_FARE_ESTIMATES=false`) and show OSRM route distance/ETA visually first, or switch fare quotes to OSRM road distance once deployed?
8. **Zero-Paid-Services Confirmation:** Confirm keeping M18 at **₹0 third-party API cost** with **no paid APIs**, **no billing activation**, and **no credentials** (none are genuinely unavoidable for M18).
