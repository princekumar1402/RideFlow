import { describe, expect, it } from "vitest";
import {
  DEFAULT_MAP_ATTRIBUTION,
  DEFAULT_MAP_ATTRIBUTION_URL,
  DEFAULT_MAP_CENTER_LAT,
  DEFAULT_MAP_CENTER_LNG,
  DEFAULT_MAP_STYLE_URL,
  DEFAULT_MAP_ZOOM,
  FALLBACK_BLANK_MAP_STYLE,
  MAX_MAP_ZOOM,
  MIN_MAP_ZOOM,
  getMapConfig,
  isValidLatLng,
  resolveMapStyleUrl,
} from "@/lib/mapConfig";

describe("M18.2 Phase 1 — mapConfig", () => {
  it("provides zero-cost OpenFreeMap defaults aligned with RideFlow presets", () => {
    const cfg = getMapConfig();
    expect(cfg.styleUrl).toBe("https://tiles.openfreemap.org/styles/liberty");
    expect(cfg.styleUrl).toBe(DEFAULT_MAP_STYLE_URL);
    expect(cfg.defaultCenter).toEqual({
      lat: DEFAULT_MAP_CENTER_LAT,
      lng: DEFAULT_MAP_CENTER_LNG,
    });
    expect(cfg.defaultZoom).toBe(DEFAULT_MAP_ZOOM);
    expect(cfg.attribution).toBe(DEFAULT_MAP_ATTRIBUTION);
    expect(cfg.attributionUrl).toBe(DEFAULT_MAP_ATTRIBUTION_URL);
    expect(cfg.attributionHtml).toContain("OpenFreeMap");
    expect(cfg.attributionHtml).toContain("OpenMapTiles");
    expect(cfg.attributionHtml).toContain("OpenStreetMap");
    expect(cfg.fallbackStyle).toBe(FALLBACK_BLANK_MAP_STYLE);
    expect(cfg.fallbackStyle.sources).toEqual({});
  });

  it("allows safe http(s) and relative style URLs and rejects unsafe schemes", () => {
    expect(resolveMapStyleUrl("https://example.com/style.json")).toBe(
      "https://example.com/style.json"
    );
    expect(resolveMapStyleUrl("http://localhost:8080/style.json")).toBe(
      "http://localhost:8080/style.json"
    );
    expect(resolveMapStyleUrl("/maps/style.json")).toBe("/maps/style.json");
    expect(resolveMapStyleUrl("javascript:alert(1)")).toBe(DEFAULT_MAP_STYLE_URL);
    expect(resolveMapStyleUrl("data:text/plain,hello")).toBe(
      DEFAULT_MAP_STYLE_URL
    );
    expect(resolveMapStyleUrl("not-a-valid-url")).toBe(DEFAULT_MAP_STYLE_URL);
    expect(resolveMapStyleUrl("   ")).toBe(DEFAULT_MAP_STYLE_URL);
  });

  it("validates and clamps override coordinates and zoom", () => {
    const valid = getMapConfig({
      defaultLat: 10.8505,
      defaultLng: 76.2711,
      defaultZoom: 14,
    });
    expect(valid.defaultCenter).toEqual({ lat: 10.8505, lng: 76.2711 });
    expect(valid.defaultZoom).toBe(14);

    const outOfRange = getMapConfig({
      defaultLat: 999,
      defaultLng: -999,
      defaultZoom: 99,
    });
    expect(outOfRange.defaultCenter).toEqual({
      lat: DEFAULT_MAP_CENTER_LAT,
      lng: DEFAULT_MAP_CENTER_LNG,
    });
    expect(outOfRange.defaultZoom).toBe(MAX_MAP_ZOOM);

    const tooLow = getMapConfig({ defaultZoom: -5 });
    expect(tooLow.defaultZoom).toBe(MIN_MAP_ZOOM);
  });

  it("validates lat/lng pairs strictly", () => {
    expect(isValidLatLng(12.9716, 77.5946)).toBe(true);
    expect(isValidLatLng(90, 180)).toBe(true);
    expect(isValidLatLng(-90, -180)).toBe(true);
    expect(isValidLatLng(91, 0)).toBe(false);
    expect(isValidLatLng(0, 181)).toBe(false);
    expect(isValidLatLng(Number.NaN, 77)).toBe(false);
    expect(isValidLatLng(12, Number.POSITIVE_INFINITY)).toBe(false);
  });
});
