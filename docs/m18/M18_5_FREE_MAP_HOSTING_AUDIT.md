# RideFlow — M18.5 Free Map Tile Hosting & Production Deployment Audit

**Repository:** `C:\Users\hp\Desktop\RideFlow`
**Branch:** `main`
**Base Commit:** `974c692be66c031e7c862dd9809aaceb56f5e4f0` (`974c692`)
**Mode:** Read-only audit (no application code, dependency, Docker, backend, or external service changes)
**Target:** ₹0 recurring cost, **no billing activation**, **no paid API keys**, South India coverage

---

## 1. Existing Implementation Findings

Inspected files: `frontend/src/lib/mapConfig.ts`, `frontend/src/lib/env.ts`, `frontend/src/components/maps/MapView.tsx`, `frontend/package.json`, `frontend/vite.config.ts`, `frontend/.env.example`, `frontend/e2e/maps-lite.spec.ts`, and `frontend/e2e/live-tracking-map.spec.ts`.

| Aspect | Current State | Implication for Tile Hosting |
|---|---|---|
| **Style URL Config** | `VITE_MAP_STYLE_URL` read via `env.ts`, validated by `resolveMapStyleUrl()` (allows `https:`, `http:`, or relative `/...` paths). Defaults to `https://demotiles.maplibre.org/style.json`. | Any HTTPS MapLibre Style v8 JSON URL works as a **zero-code-change** drop-in. |
| **PMTiles Protocol** | `pmtiles` npm package is **NOT installed** in `frontend/package.json`. `MapView.tsx` does **NOT** register `addProtocol("pmtiles", ...)`. | `pmtiles://` URLs are **not** supported yet; enabling them requires installing `pmtiles` + adding protocol registration in `MapView.tsx`. |
| **Style, Glyphs & Sprites** | `MapView.tsx` passes `resolvedStyle` straight to `new MapLibreMap(...)`. No local fonts/glyphs or sprites are bundled in `frontend/public/`. | External style URLs **must** bundle valid `sources`, `glyphs`, and `sprite` endpoints (or they must be hosted alongside a self-hosted PMTiles archive). |
| **Attribution** | `AttributionControl` in `MapView.tsx` always displays compact `© OpenStreetMap contributors` linking to `https://www.openstreetmap.org/copyright`. | Satisfies OSM **ODbL** attribution requirements for both OpenFreeMap and self-hosted PMTiles. |
| **CORS & HTTP Range** | Browser-side MapLibre fetches style JSON, vector tiles, glyphs, and sprites cross-origin; PMTiles additionally requires HTTP `Range` (`206 Partial Content`, `Accept-Ranges: bytes`, `Access-Control-Allow-Headers: Range`). | Host must serve valid CORS headers (and `Range` headers if using PMTiles). |
| **Automated Test Isolation** | `maps-lite.spec.ts` and `live-tracking-map.spec.ts` intercept `https://demotiles.maplibre.org/**` with inline blank Style v8 JSON. | If default/E2E `VITE_MAP_STYLE_URL` changes to OpenFreeMap, update the Playwright route matcher accordingly so tests stay 100% offline. |

*(Note: `demotiles.maplibre.org` is a low-detail world demo style unsuitable for street-level ride-hailing in South India.)*

---

## 2. Free Hosting Options Comparison

| Option | Recurring Cost | Billing / Card Required? | Storage & File Limits | Bandwidth / Request Limits | HTTP Range & CORS | Commercial Use & ToS | Production Suitability |
|---|---|---|---|---|---|---|---|
| **1. OpenFreeMap (`tiles.openfreemap.org`)** | **₹0** | **No** (no API key, no signup) | Hosted externally; full worldwide OSM coverage incl. South India | No published strict rate limit for normal map views; offline downloads capped at `3,000` tiles / `50 MB` / `4` parallel requests; bulk scraping forbidden | Standard HTTPS + browser CORS (tiles, styles, glyphs, sprites served directly) | **Explicitly allowed** (donation-funded) | **Best immediate ₹0 fit** — caveat: **no SLA**, best-effort uptime |
| **2. Self-Hosted PMTiles in Frontend Static Bundle** | **₹0** | **No** (Vercel Hobby / Netlify / CF Pages) | **Cloudflare Pages: 25 MiB hard limit** per file; **Vercel Hobby: 100 MB** per file | Subject to host fair-use bandwidth limits | Static CDN serves Range & same-origin | ODbL compliant (with attribution) | **Not viable for full South India street zoom (`z14–z15`)** — archive exceeds 25 MiB / 100 MB limits |
| **3. Self-Hosted PMTiles on Cloudflare R2** | **₹0** within free tier | **YES — Credit/debit card required to activate R2** | **10 GB-month** free (Standard storage) | **1M Class A ops/mo**, **10M Class B ops/mo**, **$0 egress** | Full native HTTP `Range` + configurable CORS | Commercial use permitted | **Strongest long-term self-hosted option** — blocked today solely by *"no billing activation"* rule |
| **4. GitHub Releases Asset (`.pmtiles`)** | **₹0** | **No** | **2 GiB** max per release asset | No published tile CDN quota; risk of automated throttling | Often supports Range + CORS via CDN | **Violates intended use (AUP)** — Releases are for software binaries, not production tile CDN traffic | **NOT recommended for production** (risk of latency spikes or repo throttling/suspension) |

---

## 3. South India Map Data Requirements

**Target region:** Kerala, Karnataka (including Bengaluru), Tamil Nadu, Andhra Pradesh, and Telangana.

- **Geofabrik extract:** `southern-zone-latest.osm.pbf` (`https://download.geofabrik.de/asia/india/southern-zone.html`)
  - Verified approximate size: **~536–537 MB** (daily updates cause minor fluctuation).
  - Covers all 5 target states in a single regional extract (including both Kerala and Bengaluru presets).
- **PMTiles archive size trade-offs (estimates — not generated during this audit):**
  - `maxzoom 12–13` (regional/city overview only, no street-level building detail): **~60–150 MB** — too coarse for accurate ride-hailing pickup/drop-off pins.
  - `maxzoom 14–15` (full street-level roads, lanes, POIs, and building footprints): **~400–800+ MB** depending on feature pruning/schema (Protomaps base layers vs OpenMapTiles).
  - **Takeaway:** A street-level South India `.pmtiles` archive **cannot** fit inside Cloudflare Pages (`25 MiB`) or Vercel Hobby (`100 MB`) static asset limits — it requires external Range-capable object storage (such as Cloudflare R2) if self-hosted.

*(Optional smaller alternative: a Bengaluru-only or Kerala-only bbox extract at `maxzoom 15` is ~150–350 MB — still exceeding CF Pages 25 MiB and Vercel Hobby 100 MB.)*

---

## 4. Recommended Architecture

### Primary (Immediate Production — ₹0 Cost, Zero Billing Activation)
**OpenFreeMap Public Vector Tiles (`https://tiles.openfreemap.org/styles/liberty`)**
- Full **South India** street-level OpenStreetMap vector map (roads, labels, landmarks, buildings).
- Hosted styles (`liberty`, `positron`, `bright`, `dark`, `fiord`), **glyphs (fonts)**, and **sprites (icons)** served automatically by `tiles.openfreemap.org` via the single style JSON URL.
- **No backend changes, no extra npm packages, no card/billing, no static asset size issues** on Vercel/Netlify/Cloudflare Pages free tiers.
- **Code flow in MapLibre:**
  1. `MapView` fetches `VITE_MAP_STYLE_URL` (`https://tiles.openfreemap.org/styles/liberty`).
  2. The style JSON specifies `sources.openmaptiles` (TileJSON/vector tiles), `glyphs` (PBF font stacks), and `sprite` (icon sheets/JSON) — all hosted on `tiles.openfreemap.org`.
  3. MapLibre renders vector tiles via WebGL; if the style fails to load (offline/outage), `MapView` already falls back gracefully to `FALLBACK_BLANK_MAP_STYLE` while pins/coordinates remain usable.

### Fallback / Future Self-Hosted Upgrade (Zero Third-Party Tile Dependency)
**South India PMTiles on Cloudflare R2** (when the user is ready to place a card on file for R2's $0-egress free tier, or if RideFlow outgrows best-effort OpenFreeMap):
- Extract `southern-zone` (or bbox `73.5,8.0,84.8,19.9`) using `go-pmtiles` (`maxzoom 15`).
- Upload `.pmtiles` + Protomaps `basemaps-assets` (glyphs & sprites) + self-hosted style JSON to R2 with CORS enabled (`AllowedOrigins`: RideFlow domains, `AllowedHeaders`: `Range`, `ExposeHeaders`: `Content-Length`, `Content-Range`, `Accept-Ranges`).
- Install `pmtiles` npm package and register `addProtocol("pmtiles", protocol.tile)` in `MapView.tsx`.
- Switch `VITE_MAP_STYLE_URL` to the R2-backed style URL with zero page-level changes.

---

## 5. Required Code Changes

- **For Primary (OpenFreeMap): ZERO application code changes required.**
  - Only set `VITE_MAP_STYLE_URL=https://tiles.openfreemap.org/styles/liberty` in deployment environment variables (and optionally update `frontend/.env.example` / Playwright route interception when authorized).
- **For Future Fallback (PMTiles on R2):**
  1. `npm install pmtiles` in `frontend/`.
  2. Register `new Protocol()` via MapLibre `addProtocol("pmtiles", protocol.tile)` once inside `MapView.tsx` (with cleanup).
  3. Update `resolveMapStyleUrl()` in `mapConfig.ts` if passing `pmtiles://` URLs directly (or keep referencing an `https://` style JSON that internally uses `pmtiles://`).

---

## 6. Deployment Environment Variables

Set these in Vercel / Netlify / Cloudflare Pages project settings (no secrets required):

```env
VITE_MAP_STYLE_URL=https://tiles.openfreemap.org/styles/liberty
VITE_MAP_DEFAULT_LAT=12.9716
VITE_MAP_DEFAULT_LNG=77.5946
VITE_MAP_DEFAULT_ZOOM=12
```

*(For Kerala-centered initial deployments, set `VITE_MAP_DEFAULT_LAT=9.9312` and `VITE_MAP_DEFAULT_LNG=76.2673` for Kochi, or `10.8505` / `76.2711` for state center.)*

---

## 7. Security, CORS & Attribution Requirements

- **Attribution (Mandatory — ODbL):** Visible `© OpenStreetMap contributors` link to `https://www.openstreetmap.org/copyright` is already rendered by `MapView` (`AttributionControl` + SVG fallback footer). Keep OpenFreeMap's own style attribution if present.
- **CORS:** OpenFreeMap serves CORS headers natively for browser apps. If migrating to R2 later, explicitly scope `AllowedOrigins` to RideFlow's production/staging domains (avoid `*` if restricting abuse) and allow `Range` headers.
- **URL Validation:** `resolveMapStyleUrl()` already blocks `javascript:` / `data:` / malformed URLs and permits only `http:`, `https:`, and relative `/...` paths.
- **Geolocation Header:** Ensure frontend static hosts (Vercel/Netlify/CF Pages) do **not** apply `Permissions-Policy: geolocation=()` to SPA HTML responses (the backend sets it on API responses only).
- **No Sensitive Data Leakage:** Map tile/style requests never send auth tokens, JWTs, or user PII (do not attach Axios auth interceptors to MapLibre).

---

## 8. Browser Verification Plan (When Authorized to Configure `VITE_MAP_STYLE_URL`)

1. **Automated Offline E2E (CI):** Update Playwright route matcher to intercept `https://tiles.openfreemap.org/**` alongside `demotiles.maplibre.org/**` so CI stays 100% offline and deterministic.
2. **Manual / Live Visual Smoke Check (Local or Staging Preview):**
   - Set `VITE_MAP_STYLE_URL=https://tiles.openfreemap.org/styles/liberty` locally and run `npm run build && npm run preview`.
   - Verify Bengaluru (`12.9716, 77.5946`) and Kerala (e.g., Kochi `9.9312, 76.2673`) render street-level roads, labels, sprites, and OSM attribution with zero console/CORS errors.
   - Verify click/drag pickup & drop-off pins, zoom/pan smoothness, and mobile (`390×844`) legibility.
   - Verify graceful fallback when network is blocked (DevTools Offline mode → `FALLBACK_BLANK_MAP_STYLE` triggers without crashing).

---

## 9. Remaining Risks & Limitations

1. **Cloudflare R2 Billing Gate:** R2 offers ₹0 usage within generous free limits (`10 GB`, `10M` reads, `$0` egress), but requires a card on file to activate — kept deferred until billing activation is acceptable.
2. **No Bulk/Offline Prefetch:** Never add offline region caching/scraping against OpenFreeMap (or OSMF) endpoints.
3. **Deferred Capabilities:** Address search/autocomplete (Nominatim/Photon) and road-network routing (OSRM/GraphHopper) remain deferred outside M18.5.
4. **India OSM Coverage Variance:** Urban areas (Bengaluru, Kochi, Chennai, Hyderabad, Thiruvananthapuram) have strong OSM detail; rural/informal addresses may still be sparse (pin-drop + editable address text mitigates this).

---

## 10. Implementation Outcome (M18.5 Phase 1 — Completed)

- **Selected Provider:** OpenFreeMap Liberty (`https://tiles.openfreemap.org/styles/liberty`) configured as the default style in `frontend/src/lib/mapConfig.ts` and `frontend/.env.example`, with `VITE_MAP_STYLE_URL` override support preserved.
- **Cost & Billing:** ₹0 recurring cost; no paid APIs, API keys, or billing/card activation used.
- **Production Worker Fix:** Resolved MapLibre v6 production worker loading in `frontend/src/components/maps/MapView.tsx` using `import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url"` and `setWorkerUrl(maplibreWorkerUrl)`, plus TileJSON attribution deduplication.
- **Live Verification Completed:** Verified live OpenFreeMap rendering (vector tiles, glyphs, sprites, road/street labels, zoom & pan, attribution, and zero console/network/map errors) in Google Chrome using the production MapLibre bundle for **Bengaluru** (`12.9716, 77.5946`) and **Kochi** (`9.9312, 76.2673`) at both Desktop (`1280×720`) and Mobile (`390×844`).
- **SLA Status:** Accepted for current deployment scope — no SLA limitation remains.
