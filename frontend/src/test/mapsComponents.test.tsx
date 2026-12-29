import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import {
  DriverMarker,
  LocationPinMarker,
  MapView,
  RouteLineLayer,
  buildStraightLineGeoJson,
  normalizeDriverHeading,
  projectToFallbackPercent,
  supportsWebGL,
  unprojectFromFallbackRatio,
} from "@/components/maps";
import { DEFAULT_MAP_ATTRIBUTION_URL } from "@/lib/mapConfig";

describe("M18.2 Phase 2 — Reusable Map Components", () => {
  it("detects missing WebGL cleanly in jsdom without throwing", () => {
    expect(supportsWebGL()).toBe(false);
  });

  it("renders SVG fallback with attribution, pins, heading arrow, and stale driver marker", () => {
    render(
      <MapView
        ariaLabel="Test trip map"
        fallbackPickup={{ lat: 12.9784, lng: 77.6408 }}
        fallbackDropoff={{ lat: 12.9756, lng: 77.6066 }}
        fallbackDriver={{
          lat: 12.977,
          lng: 77.62,
          headingDeg: 90,
          freshnessStatus: "stale",
        }}
      >
        <LocationPinMarker kind="pickup" latitude={12.9784} longitude={77.6408} />
        <LocationPinMarker kind="dropoff" latitude={12.9756} longitude={77.6066} />
        <DriverMarker
          latitude={12.977}
          longitude={77.62}
          headingDeg={90}
          freshnessStatus="stale"
        />
        <RouteLineLayer
          origin={{ lat: 12.9784, lng: 77.6408 }}
          destination={{ lat: 12.9756, lng: 77.6066 }}
        />
      </MapView>
    );

    const svg = screen.getByRole("img", { name: "Test trip map" });
    expect(svg).toBeInTheDocument();

    const modeWrapper = svg.closest("[data-map-mode]");
    expect(modeWrapper).toHaveAttribute("data-map-mode", "fallback");

    const attrLink = screen.getByRole("link", {
      name: /OpenStreetMap contributors/i,
    });
    expect(attrLink).toHaveAttribute("href", DEFAULT_MAP_ATTRIBUTION_URL);

    expect(screen.getByLabelText("Pickup marker")).toBeInTheDocument();
    expect(screen.getByLabelText("Drop-off marker")).toBeInTheDocument();

    const driverEl = screen.getByLabelText("Driver location marker (stale)");
    expect(driverEl).toHaveAttribute("data-freshness", "stale");
    expect(driverEl.querySelector("polygon")).toHaveAttribute(
      "transform",
      "rotate(90)"
    );
  });

  it("emits validated coordinates on fallback map click and suppresses clicks when non-interactive", () => {
    const onMapClick = vi.fn();
    const { rerender } = render(
      <MapView
        ariaLabel="Clickable fallback map"
        interactive
        onMapClick={onMapClick}
      />
    );

    const svg = screen.getByRole("img", { name: "Clickable fallback map" });
    vi.spyOn(svg, "getBoundingClientRect").mockReturnValue({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 200,
      bottom: 100,
      width: 200,
      height: 100,
      toJSON: () => ({}),
    });

    fireEvent.click(svg, { clientX: 100, clientY: 50 });
    expect(onMapClick).toHaveBeenCalledTimes(1);
    expect(onMapClick).toHaveBeenCalledWith(12.9716, 77.5946);

    rerender(
      <MapView
        ariaLabel="Clickable fallback map"
        interactive={false}
        onMapClick={onMapClick}
      />
    );
    fireEvent.click(svg, { clientX: 100, clientY: 50 });
    expect(onMapClick).toHaveBeenCalledTimes(1);
  });

  it("normalizes driver headings and handles non-finite inputs safely", () => {
    expect(normalizeDriverHeading(0)).toBe(0);
    expect(normalizeDriverHeading(450)).toBe(90);
    expect(normalizeDriverHeading(-90)).toBe(270);
    expect(normalizeDriverHeading(null)).toBeNull();
    expect(normalizeDriverHeading(undefined)).toBeNull();
    expect(normalizeDriverHeading(Number.NaN)).toBeNull();
    expect(normalizeDriverHeading(Number.POSITIVE_INFINITY)).toBeNull();
  });

  it("builds GeoJSON LineString in [longitude, latitude] order", () => {
    const geo = buildStraightLineGeoJson(
      { lat: 12.9784, lng: 77.6408 },
      { lat: 12.9756, lng: 77.6066 }
    );
    expect(geo.type).toBe("Feature");
    expect(geo.geometry.type).toBe("LineString");
    expect(geo.geometry.coordinates).toEqual([
      [77.6408, 12.9784],
      [77.6066, 12.9756],
    ]);
  });

  it("projects and unprojects fallback coordinates symmetrically and clamps edges", () => {
    const projected = projectToFallbackPercent(12.9716, 77.5946, 12.9716, 77.5946);
    expect(projected.x).toBeCloseTo(50, 5);
    expect(projected.y).toBeCloseTo(50, 5);

    const clamped = projectToFallbackPercent(80, 170, 12.9716, 77.5946);
    expect(clamped.x).toBe(94);
    expect(clamped.y).toBe(8);

    const unprojected = unprojectFromFallbackRatio(0.5, 0.5, 12.9716, 77.5946);
    expect(unprojected).toEqual({ lat: 12.9716, lng: 77.5946 });
  });
});
