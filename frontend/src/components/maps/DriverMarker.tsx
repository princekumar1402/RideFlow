import { useEffect, useRef } from "react";
import { Marker } from "maplibre-gl";
import { useMapInstance } from "@/components/maps/MapView";
import { isValidLatLng } from "@/lib/mapConfig";

export interface DriverMarkerProps {
  latitude: number | null | undefined;
  longitude: number | null | undefined;
  headingDeg?: number | null;
  freshnessStatus?: "live" | "stale" | "unavailable";
  label?: string;
}

export function normalizeDriverHeading(heading?: number | null): number | null {
  if (typeof heading !== "number" || !Number.isFinite(heading)) {
    return null;
  }
  return ((heading % 360) + 360) % 360;
}

function createDriverElement(): {
  root: HTMLDivElement;
  halo: HTMLDivElement;
  core: HTMLDivElement;
  arrow: HTMLDivElement;
} {
  const root = document.createElement("div");
  root.setAttribute("role", "img");
  root.setAttribute("data-marker-kind", "driver");
  root.style.position = "relative";
  root.style.width = "36px";
  root.style.height = "36px";
  root.style.display = "flex";
  root.style.alignItems = "center";
  root.style.justifyContent = "center";

  const halo = document.createElement("div");
  halo.style.position = "absolute";
  halo.style.inset = "0";
  halo.style.borderRadius = "9999px";
  root.appendChild(halo);

  const arrow = document.createElement("div");
  arrow.setAttribute("data-heading-arrow", "true");
  arrow.style.position = "absolute";
  arrow.style.inset = "0";
  arrow.style.display = "none";
  arrow.style.alignItems = "flex-start";
  arrow.style.justifyContent = "center";
  arrow.style.transition = "transform 250ms linear";
  const triangle = document.createElement("div");
  triangle.style.width = "0";
  triangle.style.height = "0";
  triangle.style.marginTop = "-3px";
  triangle.style.borderLeft = "5px solid transparent";
  triangle.style.borderRight = "5px solid transparent";
  triangle.style.borderBottom = "8px solid #B45309";
  arrow.appendChild(triangle);
  root.appendChild(arrow);

  const core = document.createElement("div");
  core.style.position = "relative";
  core.style.width = "16px";
  core.style.height = "16px";
  core.style.borderRadius = "9999px";
  core.style.border = "2.5px solid #FFFFFF";
  core.style.boxShadow = "0 1px 5px rgba(15, 23, 42, 0.4)";
  root.appendChild(core);

  return { root, halo, core, arrow };
}

function applyDriverVisuals(
  els: {
    root: HTMLDivElement;
    halo: HTMLDivElement;
    core: HTMLDivElement;
    arrow: HTMLDivElement;
  },
  heading: number | null,
  freshnessStatus: "live" | "stale" | "unavailable",
  label: string
): void {
  const isStale = freshnessStatus === "stale";
  els.root.setAttribute("data-freshness", freshnessStatus);
  els.root.setAttribute("aria-label", isStale ? `${label} (stale)` : label);
  els.root.setAttribute("title", isStale ? `${label} (stale)` : label);

  els.halo.style.backgroundColor = isStale
    ? "rgba(148, 163, 184, 0.28)"
    : "rgba(217, 119, 6, 0.24)";
  els.halo.style.border = isStale ? "1.5px dashed #64748B" : "none";
  els.core.style.backgroundColor = isStale ? "#64748B" : "#D97706";

  if (heading !== null) {
    els.arrow.style.display = "flex";
    els.arrow.style.transform = `rotate(${heading}deg)`;
    const tri = els.arrow.firstElementChild as HTMLDivElement | null;
    if (tri) {
      tri.style.borderBottomColor = isStale ? "#475569" : "#B45309";
    }
  } else {
    els.arrow.style.display = "none";
  }
}

export function DriverMarker({
  latitude,
  longitude,
  headingDeg = null,
  freshnessStatus = "live",
  label = "Driver location",
}: DriverMarkerProps) {
  const { map, fallbackMode } = useMapInstance();
  const markerRef = useRef<Marker | null>(null);
  const elementsRef = useRef<ReturnType<typeof createDriverElement> | null>(
    null
  );

  const valid =
    typeof latitude === "number" &&
    typeof longitude === "number" &&
    isValidLatLng(latitude, longitude);
  const heading = normalizeDriverHeading(headingDeg);

  useEffect(() => {
    if (fallbackMode || !map || !valid) {
      if (markerRef.current) {
        markerRef.current.remove();
        markerRef.current = null;
      }
      elementsRef.current = null;
      return;
    }

    const els = createDriverElement();
    applyDriverVisuals(els, heading, freshnessStatus, label);

    const marker = new Marker({
      element: els.root,
      anchor: "center",
    })
      .setLngLat([longitude, latitude])
      .addTo(map);

    markerRef.current = marker;
    elementsRef.current = els;

    return () => {
      marker.remove();
      markerRef.current = null;
      elementsRef.current = null;
    };
    // Lifecycle bound to map/validity; updates handled in effects below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, fallbackMode, valid]);

  useEffect(() => {
    if (markerRef.current && valid) {
      markerRef.current.setLngLat([longitude, latitude]);
    }
  }, [latitude, longitude, valid]);

  useEffect(() => {
    if (elementsRef.current) {
      applyDriverVisuals(elementsRef.current, heading, freshnessStatus, label);
    }
  }, [heading, freshnessStatus, label]);

  return null;
}
