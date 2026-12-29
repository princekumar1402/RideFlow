import { useEffect, useRef } from "react";
import { Marker } from "maplibre-gl";
import { useMapInstance } from "@/components/maps/MapView";
import { isValidLatLng } from "@/lib/mapConfig";

export interface LocationPinMarkerProps {
  kind: "pickup" | "dropoff";
  latitude: number;
  longitude: number;
  label?: string;
  draggable?: boolean;
  onDragEnd?: (lat: number, lng: number) => void;
}

function createPinElement(kind: "pickup" | "dropoff", label: string): HTMLDivElement {
  const isPickup = kind === "pickup";
  const color = isPickup ? "#16A34A" : "#2563EB";
  const halo = isPickup ? "rgba(22, 163, 74, 0.22)" : "rgba(37, 99, 235, 0.22)";

  const el = document.createElement("div");
  el.setAttribute("role", "img");
  el.setAttribute("aria-label", label);
  el.setAttribute("title", label);
  el.setAttribute("data-marker-kind", kind);
  el.style.width = "28px";
  el.style.height = "28px";
  el.style.borderRadius = "9999px";
  el.style.backgroundColor = halo;
  el.style.display = "flex";
  el.style.alignItems = "center";
  el.style.justifyContent = "center";
  el.style.cursor = "pointer";

  const inner = document.createElement("div");
  inner.style.width = "14px";
  inner.style.height = "14px";
  inner.style.borderRadius = "9999px";
  inner.style.backgroundColor = color;
  inner.style.border = "2.5px solid #FFFFFF";
  inner.style.boxShadow = "0 1px 4px rgba(15, 23, 42, 0.35)";
  el.appendChild(inner);

  return el;
}

export function LocationPinMarker({
  kind,
  latitude,
  longitude,
  label,
  draggable = false,
  onDragEnd,
}: LocationPinMarkerProps) {
  const { map, fallbackMode } = useMapInstance();
  const markerRef = useRef<Marker | null>(null);
  const onDragEndRef = useRef(onDragEnd);
  onDragEndRef.current = onDragEnd;

  const valid = isValidLatLng(latitude, longitude);
  const resolvedLabel =
    label ?? (kind === "pickup" ? "Pickup location" : "Drop-off location");

  useEffect(() => {
    if (fallbackMode || !map || !valid) {
      if (markerRef.current) {
        markerRef.current.remove();
        markerRef.current = null;
      }
      return;
    }

    const element = createPinElement(kind, resolvedLabel);
    const marker = new Marker({
      element,
      draggable,
      anchor: "center",
    })
      .setLngLat([longitude, latitude])
      .addTo(map);

    const handleDragEnd = () => {
      const lngLat = marker.getLngLat();
      if (isValidLatLng(lngLat.lat, lngLat.lng) && onDragEndRef.current) {
        onDragEndRef.current(
          Number(lngLat.lat.toFixed(6)),
          Number(lngLat.lng.toFixed(6))
        );
      }
    };

    marker.on("dragend", handleDragEnd);
    markerRef.current = marker;

    return () => {
      marker.off("dragend", handleDragEnd);
      marker.remove();
      markerRef.current = null;
    };
    // Marker instance lifecycle tied to map/kind/label; coords/draggable updated below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, fallbackMode, valid, kind, resolvedLabel]);

  useEffect(() => {
    if (markerRef.current && valid) {
      markerRef.current.setLngLat([longitude, latitude]);
    }
  }, [latitude, longitude, valid]);

  useEffect(() => {
    if (markerRef.current) {
      markerRef.current.setDraggable(draggable);
    }
  }, [draggable]);

  return null;
}
