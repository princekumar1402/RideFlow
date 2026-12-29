import { env } from "@/lib/env";

/**
 * Default geographic center aligned with existing RideFlow presets (Bengaluru).
 * Overridable via VITE_MAP_DEFAULT_LAT / VITE_MAP_DEFAULT_LNG / VITE_MAP_DEFAULT_ZOOM.
 */
export const DEFAULT_MAP_CENTER_LAT = 12.9716;
export const DEFAULT_MAP_CENTER_LNG = 77.5946;
export const DEFAULT_MAP_ZOOM = 12;

export const MIN_MAP_ZOOM = 1;
export const MAX_MAP_ZOOM = 20;

/**
 * OpenFreeMap Liberty — ₹0 public OpenStreetMap vector tile style (no API key,
 * billing, or credit card required; commercial use allowed; best-effort, no SLA).
 * Override via VITE_MAP_STYLE_URL (e.g., future self-hosted PMTiles style URL).
 */
export const DEFAULT_MAP_STYLE_URL =
  "https://tiles.openfreemap.org/styles/liberty";

export const DEFAULT_MAP_ATTRIBUTION = "© OpenStreetMap contributors";
export const DEFAULT_MAP_ATTRIBUTION_URL =
  "https://www.openstreetmap.org/copyright";
export const DEFAULT_MAP_ATTRIBUTION_HTML =
  `<a href="https://openfreemap.org" target="_blank" rel="noopener noreferrer">OpenFreeMap</a> &copy; <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener noreferrer">OpenMapTiles</a> Data from <a href="${DEFAULT_MAP_ATTRIBUTION_URL}" target="_blank" rel="noopener noreferrer">OpenStreetMap</a> contributors`;

/**
 * Minimal offline-safe MapLibre Style Spec v8 object with zero external tile
 * requests. Used as a safe fallback for tests, offline mode, or style errors.
 */
export const FALLBACK_BLANK_MAP_STYLE = {
  version: 8 as const,
  name: "RideFlow Offline Fallback",
  sources: {},
  layers: [
    {
      id: "background",
      type: "background" as const,
      paint: {
        "background-color": "#F8FAFC",
      },
    },
  ],
};

export interface MapRuntimeConfig {
  styleUrl: string;
  defaultCenter: {
    lat: number;
    lng: number;
  };
  defaultZoom: number;
  attribution: string;
  attributionUrl: string;
  attributionHtml: string;
  fallbackStyle: typeof FALLBACK_BLANK_MAP_STYLE;
}

function clamp(value: number, min: number, max: number): number {
  return Math.max(min, Math.min(max, value));
}

export function isValidLatLng(lat: number, lng: number): boolean {
  return (
    Number.isFinite(lat) &&
    Number.isFinite(lng) &&
    lat >= -90 &&
    lat <= 90 &&
    lng >= -180 &&
    lng <= 180
  );
}

/**
 * Allow only safe http(s) URLs or same-origin relative paths for map styles.
 * Rejects javascript:, data:, or malformed values and falls back cleanly.
 */
export function resolveMapStyleUrl(candidate?: string): string {
  const trimmed = candidate?.trim();
  if (!trimmed) {
    return DEFAULT_MAP_STYLE_URL;
  }
  if (trimmed.startsWith("/")) {
    return trimmed;
  }
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return trimmed;
    }
  } catch {
    // Fall through to safe default
  }
  return DEFAULT_MAP_STYLE_URL;
}

export function getMapConfig(overrides?: {
  styleUrl?: string;
  defaultLat?: number;
  defaultLng?: number;
  defaultZoom?: number;
}): MapRuntimeConfig {
  const rawLat = overrides?.defaultLat ?? env.mapDefaultLat;
  const rawLng = overrides?.defaultLng ?? env.mapDefaultLng;
  const rawZoom = overrides?.defaultZoom ?? env.mapDefaultZoom;

  const lat =
    rawLat !== undefined && Number.isFinite(rawLat) && rawLat >= -90 && rawLat <= 90
      ? rawLat
      : DEFAULT_MAP_CENTER_LAT;
  const lng =
    rawLng !== undefined && Number.isFinite(rawLng) && rawLng >= -180 && rawLng <= 180
      ? rawLng
      : DEFAULT_MAP_CENTER_LNG;
  const defaultZoom =
    rawZoom !== undefined && Number.isFinite(rawZoom)
      ? clamp(rawZoom, MIN_MAP_ZOOM, MAX_MAP_ZOOM)
      : DEFAULT_MAP_ZOOM;

  return {
    styleUrl: resolveMapStyleUrl(overrides?.styleUrl ?? env.mapStyleUrl),
    defaultCenter: { lat, lng },
    defaultZoom,
    attribution: DEFAULT_MAP_ATTRIBUTION,
    attributionUrl: DEFAULT_MAP_ATTRIBUTION_URL,
    attributionHtml: DEFAULT_MAP_ATTRIBUTION_HTML,
    fallbackStyle: FALLBACK_BLANK_MAP_STYLE,
  };
}

export const mapConfig: MapRuntimeConfig = getMapConfig();
