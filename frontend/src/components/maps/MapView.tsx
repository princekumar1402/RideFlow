import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type ReactNode,
} from "react";
import {
  AttributionControl,
  LngLatBounds,
  Map as MapLibreMap,
  NavigationControl,
  setWorkerUrl,
  type MapMouseEvent,
  type StyleSpecification,
} from "maplibre-gl";
import maplibreWorkerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import "maplibre-gl/dist/maplibre-gl.css";
import {
  FALLBACK_BLANK_MAP_STYLE,
  isValidLatLng,
  mapConfig,
  resolveMapStyleUrl,
} from "@/lib/mapConfig";
import { cn } from "@/lib/utils";

export interface LatLngPoint {
  lat: number;
  lng: number;
}

export interface MapInstanceContextValue {
  map: MapLibreMap | null;
  styleReady: boolean;
  fallbackMode: boolean;
}

const MapInstanceContext = createContext<MapInstanceContextValue>({
  map: null,
  styleReady: false,
  fallbackMode: true,
});

export function useMapInstance(): MapInstanceContextValue {
  return useContext(MapInstanceContext);
}

// Ensure MapLibre v6 resolves its self-contained worker bundle in Vite dev & production builds.
if (typeof window !== "undefined" && typeof setWorkerUrl === "function") {
  setWorkerUrl(maplibreWorkerUrl);
}

/**
 * Safely detect WebGL support without throwing in jsdom or restricted browsers.
 */
export function supportsWebGL(): boolean {
  if (typeof window === "undefined" || typeof document === "undefined") {
    return false;
  }
  try {
    const canvas = document.createElement("canvas");
    if (typeof canvas.getContext !== "function") {
      return false;
    }
    const gl =
      canvas.getContext("webgl2") ??
      canvas.getContext("webgl") ??
      canvas.getContext("experimental-webgl");
    return Boolean(gl);
  } catch {
    return false;
  }
}

export const FALLBACK_LAT_SPAN = 0.28;
export const FALLBACK_LNG_SPAN = 0.34;

export function projectToFallbackPercent(
  lat: number,
  lng: number,
  centerLat: number,
  centerLng: number,
  latSpan = FALLBACK_LAT_SPAN,
  lngSpan = FALLBACK_LNG_SPAN
): { x: number; y: number } {
  const rawX = ((lng - (centerLng - lngSpan / 2)) / lngSpan) * 100;
  const rawY = ((centerLat + latSpan / 2 - lat) / latSpan) * 100;
  return {
    x: Math.max(6, Math.min(94, rawX)),
    y: Math.max(8, Math.min(92, rawY)),
  };
}

export function unprojectFromFallbackRatio(
  xRatio: number,
  yRatio: number,
  centerLat: number,
  centerLng: number,
  latSpan = FALLBACK_LAT_SPAN,
  lngSpan = FALLBACK_LNG_SPAN
): LatLngPoint {
  const lng = Number((centerLng - lngSpan / 2 + xRatio * lngSpan).toFixed(6));
  const lat = Number((centerLat + latSpan / 2 - yRatio * latSpan).toFixed(6));
  return { lat, lng };
}

export interface MapViewProps {
  /** Initial center override; falls back to mapConfig.defaultCenter */
  initialCenter?: LatLngPoint;
  /** Initial zoom override; falls back to mapConfig.defaultZoom */
  initialZoom?: number;
  /** Optional style URL override or inline StyleSpecification */
  styleUrl?: string | StyleSpecification;
  /** Enable click/pan/zoom interactions */
  interactive?: boolean;
  /** Callback invoked with validated coordinates when map is clicked */
  onMapClick?: (lat: number, lng: number) => void;
  /** Points used to fit bounds on initial load or when recenterKey changes */
  boundsPoints?: readonly LatLngPoint[];
  /** Increment to explicitly refit bounds without fighting user pan */
  recenterKey?: number;
  /** Force non-WebGL SVG fallback (useful for deterministic tests or fallback UI) */
  forceFallback?: boolean;
  /** Schematic fallback overlays (only rendered when WebGL is unavailable) */
  fallbackPickup?: LatLngPoint | null;
  fallbackDropoff?: LatLngPoint | null;
  fallbackDriver?: (LatLngPoint & {
    headingDeg?: number | null;
    freshnessStatus?: "live" | "stale" | "unavailable";
  }) | null;
  className?: string;
  ariaLabel?: string;
  children?: ReactNode;
}

function normalizeHeading(heading?: number | null): number | null {
  if (typeof heading !== "number" || !Number.isFinite(heading)) {
    return null;
  }
  const normalized = ((heading % 360) + 360) % 360;
  return normalized;
}

function styleHasSourceAttribution(map: MapLibreMap): boolean {
  try {
    const sources = map.getStyle()?.sources;
    if (!sources) {
      return false;
    }
    return Object.keys(sources).some((sourceId) => {
      const source = map.getSource(sourceId) as
        | { attribution?: string }
        | undefined;
      return (
        typeof source?.attribution === "string" &&
        source.attribution.trim().length > 0
      );
    });
  } catch {
    return false;
  }
}

export function MapView({
  initialCenter,
  initialZoom,
  styleUrl,
  interactive = true,
  onMapClick,
  boundsPoints,
  recenterKey = 0,
  forceFallback = false,
  fallbackPickup = null,
  fallbackDropoff = null,
  fallbackDriver = null,
  className,
  ariaLabel = "Interactive map",
  children,
}: MapViewProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<MapLibreMap | null>(null);
  const onMapClickRef = useRef(onMapClick);
  onMapClickRef.current = onMapClick;
  const interactiveRef = useRef(interactive);
  interactiveRef.current = interactive;
  const styleFallbackAppliedRef = useRef(false);

  const safeCenter = useMemo<LatLngPoint>(() => {
    if (
      initialCenter &&
      isValidLatLng(initialCenter.lat, initialCenter.lng)
    ) {
      return initialCenter;
    }
    return mapConfig.defaultCenter;
  }, [initialCenter]);

  const safeZoom =
    typeof initialZoom === "number" && Number.isFinite(initialZoom)
      ? Math.max(1, Math.min(20, initialZoom))
      : mapConfig.defaultZoom;

  const [fallbackMode, setFallbackMode] = useState<boolean>(
    () => forceFallback || !supportsWebGL()
  );
  const [mapInstance, setMapInstance] = useState<MapLibreMap | null>(null);
  const [styleReady, setStyleReady] = useState(false);

  useEffect(() => {
    if (forceFallback) {
      setFallbackMode(true);
    }
  }, [forceFallback]);

  const resolvedStyle = useMemo<string | StyleSpecification>(() => {
    if (typeof styleUrl === "object" && styleUrl !== null) {
      return styleUrl;
    }
    if (typeof styleUrl === "string") {
      return resolveMapStyleUrl(styleUrl);
    }
    return mapConfig.styleUrl;
  }, [styleUrl]);

  useEffect(() => {
    if (fallbackMode) {
      return;
    }
    const container = containerRef.current;
    if (!container) {
      return;
    }

    styleFallbackAppliedRef.current = false;
    let map: MapLibreMap;
    try {
      map = new MapLibreMap({
        container,
        style: resolvedStyle,
        center: [safeCenter.lng, safeCenter.lat],
        zoom: safeZoom,
        interactive: true,
        attributionControl: false,
      });
    } catch {
      setFallbackMode(true);
      return;
    }

    mapRef.current = map;
    setMapInstance(map);
    setStyleReady(false);

    let attribControl: AttributionControl | null = null;
    let attribUsesCustom: boolean | null = null;
    const syncAttributionControl = (useCustom: boolean) => {
      if (attribUsesCustom === useCustom && attribControl) {
        return;
      }
      if (attribControl) {
        try {
          map.removeControl(attribControl);
        } catch {
          // Ignore if control was already detached.
        }
      }
      attribControl = new AttributionControl({
        compact: true,
        ...(useCustom ? { customAttribution: mapConfig.attributionHtml } : {}),
      });
      attribUsesCustom = useCustom;
      map.addControl(attribControl, "bottom-right");
    };

    // Start without customAttribution so TileJSON source attribution (e.g. OpenFreeMap)
    // is not duplicated; attach fallback attribution only if loaded style has none.
    syncAttributionControl(false);
    map.addControl(
      new NavigationControl({ showCompass: true, showZoom: true }),
      "top-right"
    );

    const handleLoad = () => {
      syncAttributionControl(!styleHasSourceAttribution(map));
      setStyleReady(true);
    };
    const handleStyleData = () => {
      if (map.isStyleLoaded()) {
        syncAttributionControl(!styleHasSourceAttribution(map));
        setStyleReady(true);
      }
    };
    const handleSourceData = () => {
      if (styleHasSourceAttribution(map)) {
        syncAttributionControl(false);
      }
    };
    const handleError = () => {
      if (!styleFallbackAppliedRef.current && !map.isStyleLoaded()) {
        styleFallbackAppliedRef.current = true;
        try {
          map.setStyle(FALLBACK_BLANK_MAP_STYLE as StyleSpecification);
          syncAttributionControl(true);
        } catch {
          setFallbackMode(true);
        }
      }
    };
    const handleClick = (event: MapMouseEvent) => {
      if (!interactiveRef.current || !onMapClickRef.current) {
        return;
      }
      const { lat, lng } = event.lngLat;
      if (!isValidLatLng(lat, lng)) {
        return;
      }
      onMapClickRef.current(Number(lat.toFixed(6)), Number(lng.toFixed(6)));
    };

    map.on("load", handleLoad);
    map.on("styledata", handleStyleData);
    map.on("sourcedata", handleSourceData);
    map.on("error", handleError);
    map.on("click", handleClick);

    return () => {
      map.off("load", handleLoad);
      map.off("styledata", handleStyleData);
      map.off("sourcedata", handleSourceData);
      map.off("error", handleError);
      map.off("click", handleClick);
      map.remove();
      mapRef.current = null;
      setMapInstance(null);
      setStyleReady(false);
    };
    // Initialize MapLibre once per mount / style change; center & zoom changes handled below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fallbackMode, resolvedStyle]);

  // Fit bounds when explicitly requested (or on initial style ready when boundsPoints provided)
  const initialFitDoneRef = useRef(false);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !styleReady || !boundsPoints || boundsPoints.length === 0) {
      return;
    }
    if (initialFitDoneRef.current && recenterKey === 0) {
      return;
    }
    const validPoints = boundsPoints.filter((p) => isValidLatLng(p.lat, p.lng));
    if (validPoints.length === 0) {
      return;
    }
    if (validPoints.length === 1) {
      map.easeTo({
        center: [validPoints[0].lng, validPoints[0].lat],
        zoom: safeZoom,
      });
    } else {
      const bounds = new LngLatBounds(
        [validPoints[0].lng, validPoints[0].lat],
        [validPoints[0].lng, validPoints[0].lat]
      );
      for (let i = 1; i < validPoints.length; i += 1) {
        bounds.extend([validPoints[i].lng, validPoints[i].lat]);
      }
      map.fitBounds(bounds, { padding: 48, maxZoom: 15, duration: 300 });
    }
    initialFitDoneRef.current = true;
  }, [boundsPoints, recenterKey, safeZoom, styleReady]);

  const contextValue = useMemo<MapInstanceContextValue>(
    () => ({ map: mapInstance, styleReady, fallbackMode }),
    [mapInstance, styleReady, fallbackMode]
  );

  if (fallbackMode) {
    const hasPickup =
      fallbackPickup !== null &&
      isValidLatLng(fallbackPickup.lat, fallbackPickup.lng);
    const hasDropoff =
      fallbackDropoff !== null &&
      isValidLatLng(fallbackDropoff.lat, fallbackDropoff.lng);
    const hasDriver =
      fallbackDriver !== null &&
      isValidLatLng(fallbackDriver.lat, fallbackDriver.lng);

    const pPos = hasPickup
      ? projectToFallbackPercent(
          fallbackPickup.lat,
          fallbackPickup.lng,
          safeCenter.lat,
          safeCenter.lng
        )
      : null;
    const dPos = hasDropoff
      ? projectToFallbackPercent(
          fallbackDropoff.lat,
          fallbackDropoff.lng,
          safeCenter.lat,
          safeCenter.lng
        )
      : null;
    const drvPos = hasDriver
      ? projectToFallbackPercent(
          fallbackDriver.lat,
          fallbackDriver.lng,
          safeCenter.lat,
          safeCenter.lng
        )
      : null;
    const driverHeading = hasDriver
      ? normalizeHeading(fallbackDriver.headingDeg)
      : null;
    const driverStale =
      hasDriver && fallbackDriver.freshnessStatus === "stale";

    const handleFallbackClick = (event: ReactMouseEvent<SVGSVGElement>) => {
      if (!interactive || !onMapClick) {
        return;
      }
      const rect = event.currentTarget.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) {
        return;
      }
      const xRatio = (event.clientX - rect.left) / rect.width;
      const yRatio = (event.clientY - rect.top) / rect.height;
      const point = unprojectFromFallbackRatio(
        xRatio,
        yRatio,
        safeCenter.lat,
        safeCenter.lng
      );
      if (isValidLatLng(point.lat, point.lng)) {
        onMapClick(point.lat, point.lng);
      }
    };

    return (
      <MapInstanceContext.Provider value={contextValue}>
        <div
          data-map-mode="fallback"
          className={cn("relative bg-surface-subtle", className)}
        >
          <svg
            viewBox="0 0 100 64"
            role="img"
            aria-label={ariaLabel}
            onClick={handleFallbackClick}
            className={cn(
              "block h-[260px] w-full sm:h-[320px] lg:h-[400px]",
              interactive ? "cursor-crosshair" : "cursor-default"
            )}
          >
            <defs>
              <pattern
                id="rf-map-grid"
                width="10"
                height="10"
                patternUnits="userSpaceOnUse"
              >
                <path
                  d="M 10 0 L 0 0 0 10"
                  fill="none"
                  stroke="#E2E8F0"
                  strokeWidth="0.35"
                />
              </pattern>
            </defs>
            <rect width="100" height="64" fill="#F8FAFC" />
            <rect width="100" height="64" fill="url(#rf-map-grid)" />

            {pPos && dPos ? (
              <line
                x1={pPos.x}
                y1={(pPos.y / 100) * 64}
                x2={dPos.x}
                y2={(dPos.y / 100) * 64}
                stroke="#2563EB"
                strokeWidth="0.9"
                strokeDasharray="2 1.4"
              />
            ) : null}

            {pPos ? (
              <g
                aria-label="Pickup marker"
                transform={`translate(${pPos.x}, ${(pPos.y / 100) * 64})`}
              >
                <circle r="2.6" fill="#16A34A" opacity="0.22" />
                <circle
                  r="1.4"
                  fill="#16A34A"
                  stroke="#FFFFFF"
                  strokeWidth="0.5"
                />
              </g>
            ) : null}

            {dPos ? (
              <g
                aria-label="Drop-off marker"
                transform={`translate(${dPos.x}, ${(dPos.y / 100) * 64})`}
              >
                <circle r="2.6" fill="#2563EB" opacity="0.22" />
                <circle
                  r="1.4"
                  fill="#2563EB"
                  stroke="#FFFFFF"
                  strokeWidth="0.5"
                />
              </g>
            ) : null}

            {drvPos ? (
              <g
                aria-label={
                  driverStale
                    ? "Driver location marker (stale)"
                    : "Driver location marker"
                }
                data-freshness={driverStale ? "stale" : "live"}
                transform={`translate(${drvPos.x}, ${(drvPos.y / 100) * 64})`}
              >
                <circle
                  r="3.1"
                  fill={driverStale ? "#94A3B8" : "#D97706"}
                  opacity="0.28"
                  stroke={driverStale ? "#64748B" : "none"}
                  strokeDasharray={driverStale ? "0.9 0.7" : undefined}
                  strokeWidth={driverStale ? "0.35" : undefined}
                />
                {driverHeading !== null ? (
                  <polygon
                    points="0,-2.6 1.1,-0.8 -1.1,-0.8"
                    fill={driverStale ? "#64748B" : "#B45309"}
                    transform={`rotate(${driverHeading})`}
                  />
                ) : null}
                <circle
                  r="1.6"
                  fill={driverStale ? "#64748B" : "#D97706"}
                  stroke="#FFFFFF"
                  strokeWidth="0.5"
                />
              </g>
            ) : null}
          </svg>
          <a
            href={mapConfig.attributionUrl}
            target="_blank"
            rel="noopener noreferrer"
            className="absolute bottom-1.5 right-2 rounded bg-surface/90 px-1.5 py-0.5 text-[10px] text-secondary-text hover:underline"
          >
            {mapConfig.attribution}
          </a>
          {children}
        </div>
      </MapInstanceContext.Provider>
    );
  }

  return (
    <MapInstanceContext.Provider value={contextValue}>
      <div
        data-map-mode="maplibre"
        className={cn("relative h-[260px] w-full sm:h-[320px] lg:h-[400px]", className)}
      >
        <div
          ref={containerRef}
          aria-label={ariaLabel}
          className="h-full w-full"
        />
        {children}
      </div>
    </MapInstanceContext.Provider>
  );
}
