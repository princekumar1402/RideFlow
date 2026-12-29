import { useEffect } from "react";
import type { GeoJSONSource } from "maplibre-gl";
import { useMapInstance, type LatLngPoint } from "@/components/maps/MapView";
import { isValidLatLng } from "@/lib/mapConfig";

export interface RouteLineLayerProps {
  id?: string;
  origin: LatLngPoint | null;
  destination: LatLngPoint | null;
  color?: string;
  width?: number;
  dashed?: boolean;
}

export function buildStraightLineGeoJson(
  origin: LatLngPoint,
  destination: LatLngPoint
) {
  return {
    type: "Feature" as const,
    properties: {},
    geometry: {
      type: "LineString" as const,
      // GeoJSON coordinate order is [longitude, latitude]
      coordinates: [
        [origin.lng, origin.lat],
        [destination.lng, destination.lat],
      ],
    },
  };
}

export function RouteLineLayer({
  id = "default",
  origin,
  destination,
  color = "#2563EB",
  width = 3,
  dashed = true,
}: RouteLineLayerProps) {
  const { map, styleReady, fallbackMode } = useMapInstance();

  const sourceId = `rf-route-src-${id}`;
  const layerId = `rf-route-layer-${id}`;

  const valid =
    origin !== null &&
    destination !== null &&
    isValidLatLng(origin.lat, origin.lng) &&
    isValidLatLng(destination.lat, destination.lng);

  useEffect(() => {
    if (fallbackMode || !map || !styleReady) {
      return;
    }

    if (!valid || !origin || !destination) {
      try {
        if (map.getLayer(layerId)) {
          map.removeLayer(layerId);
        }
        if (map.getSource(sourceId)) {
          map.removeSource(sourceId);
        }
      } catch {
        // Ignore teardown errors if map instance is already disposed.
      }
      return;
    }

    const data = buildStraightLineGeoJson(origin, destination);
    const existingSource = map.getSource(sourceId) as GeoJSONSource | undefined;

    if (existingSource && typeof existingSource.setData === "function") {
      existingSource.setData(data);
    } else {
      map.addSource(sourceId, {
        type: "geojson",
        data,
      });
    }

    if (!map.getLayer(layerId)) {
      map.addLayer({
        id: layerId,
        type: "line",
        source: sourceId,
        layout: {
          "line-join": "round",
          "line-cap": "round",
        },
        paint: {
          "line-color": color,
          "line-width": width,
          ...(dashed ? { "line-dasharray": [2, 1.5] } : {}),
        },
      });
    } else {
      map.setPaintProperty(layerId, "line-color", color);
      map.setPaintProperty(layerId, "line-width", width);
      if (dashed) {
        map.setPaintProperty(layerId, "line-dasharray", [2, 1.5]);
      }
    }

    return () => {
      try {
        if (map.getLayer(layerId)) {
          map.removeLayer(layerId);
        }
        if (map.getSource(sourceId)) {
          map.removeSource(sourceId);
        }
      } catch {
        // Ignore teardown errors if parent MapView already removed the map.
      }
    };
  }, [map, styleReady, fallbackMode, valid, origin, destination, sourceId, layerId, color, width, dashed]);

  return null;
}
