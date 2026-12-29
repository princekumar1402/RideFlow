import { useCallback, useMemo, useState } from "react";
import { MapPin, RotateCcw } from "lucide-react";
import {
  DriverMarker,
  LocationPinMarker,
  MapView,
  RouteLineLayer,
  type LatLngPoint,
} from "@/components/maps";
import { isValidLatLng, mapConfig } from "@/lib/mapConfig";
import { cn } from "@/lib/utils";

interface CoordinatePickerMapProps {
  pickupLat: number;
  pickupLng: number;
  dropoffLat: number;
  dropoffLng: number;
  driverLat?: number | null;
  driverLng?: number | null;
  driverHeadingDeg?: number | null;
  driverFreshness?: "live" | "stale" | "unavailable";
  onSelectPickup?: (lat: number, lng: number) => void;
  onSelectDropoff?: (lat: number, lng: number) => void;
  interactive?: boolean;
  caption?: string;
}

export function CoordinatePickerMap({
  pickupLat,
  pickupLng,
  dropoffLat,
  dropoffLng,
  driverLat = null,
  driverLng = null,
  driverHeadingDeg = null,
  driverFreshness = "live",
  onSelectPickup,
  onSelectDropoff,
  interactive = true,
  caption,
}: CoordinatePickerMapProps) {
  const [target, setTarget] = useState<"pickup" | "dropoff">("dropoff");
  const [recenterKey, setRecenterKey] = useState(0);

  const hasValidPickup = isValidLatLng(pickupLat, pickupLng);
  const hasValidDropoff = isValidLatLng(dropoffLat, dropoffLng);
  const hasValidDriver =
    driverLat !== null &&
    driverLng !== null &&
    isValidLatLng(driverLat, driverLng);

  const pickupPoint = useMemo<LatLngPoint | null>(
    () => (hasValidPickup ? { lat: pickupLat, lng: pickupLng } : null),
    [hasValidPickup, pickupLat, pickupLng]
  );

  const dropoffPoint = useMemo<LatLngPoint | null>(
    () => (hasValidDropoff ? { lat: dropoffLat, lng: dropoffLng } : null),
    [hasValidDropoff, dropoffLat, dropoffLng]
  );

  const driverFallback = useMemo(
    () =>
      hasValidDriver && driverLat !== null && driverLng !== null
        ? {
            lat: driverLat,
            lng: driverLng,
            headingDeg: driverHeadingDeg,
            freshnessStatus: driverFreshness,
          }
        : null,
    [hasValidDriver, driverLat, driverLng, driverHeadingDeg, driverFreshness]
  );

  // Exclude live driver ticks from auto-fit bounds so updates never fight user pan.
  const boundsPoints = useMemo<readonly LatLngPoint[]>(() => {
    const pts: LatLngPoint[] = [];
    if (pickupPoint) {
      pts.push(pickupPoint);
    }
    if (dropoffPoint) {
      pts.push(dropoffPoint);
    }
    return pts;
  }, [pickupPoint, dropoffPoint]);

  const initialCenter = useMemo<LatLngPoint>(
    () => ({
      lat: mapConfig.defaultCenter.lat,
      lng: mapConfig.defaultCenter.lng,
    }),
    []
  );

  const handleMapClick = useCallback(
    (lat: number, lng: number) => {
      if (!interactive) {
        return;
      }
      if (target === "pickup") {
        onSelectPickup?.(lat, lng);
      } else {
        onSelectDropoff?.(lat, lng);
      }
    },
    [interactive, target, onSelectPickup, onSelectDropoff]
  );

  const handlePickupDragEnd = useCallback(
    (lat: number, lng: number) => {
      if (interactive) {
        onSelectPickup?.(lat, lng);
      }
    },
    [interactive, onSelectPickup]
  );

  const handleDropoffDragEnd = useCallback(
    (lat: number, lng: number) => {
      if (interactive) {
        onSelectDropoff?.(lat, lng);
      }
    },
    [interactive, onSelectDropoff]
  );

  return (
    <div className="flex flex-col overflow-hidden rounded-md border border-border bg-surface shadow-card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-gutter-md py-3">
        <div className="flex items-center gap-2">
          <MapPin className="h-4 w-4 text-primary" aria-hidden="true" />
          <span className="text-label-lg text-foreground">
            {caption ?? "Route Coordinate Map"}
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          {boundsPoints.length > 0 ? (
            <button
              type="button"
              onClick={() => setRecenterKey((k) => k + 1)}
              aria-label="Recenter map on route"
              title="Recenter map on route"
              className="inline-flex items-center gap-1 rounded border border-border bg-surface px-2 py-1 text-label-sm text-secondary-text transition-colors duration-state hover:bg-surface-subtle hover:text-foreground"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Recenter</span>
            </button>
          ) : null}

          {interactive ? (
            <>
              <button
                type="button"
                onClick={() => setTarget("pickup")}
                aria-pressed={target === "pickup"}
                className={cn(
                  "rounded px-2.5 py-1 text-label-sm transition-colors duration-state",
                  target === "pickup"
                    ? "bg-success-container text-success-on-container"
                    : "border border-border bg-surface text-secondary-text hover:bg-surface-subtle"
                )}
              >
                Pick Pickup
              </button>
              <button
                type="button"
                onClick={() => setTarget("dropoff")}
                aria-pressed={target === "dropoff"}
                className={cn(
                  "rounded px-2.5 py-1 text-label-sm transition-colors duration-state",
                  target === "dropoff"
                    ? "bg-primary-container text-primary-on-container"
                    : "border border-border bg-surface text-secondary-text hover:bg-surface-subtle"
                )}
              >
                Pick Destination
              </button>
            </>
          ) : null}
        </div>
      </div>

      <MapView
        initialCenter={initialCenter}
        interactive={interactive}
        onMapClick={handleMapClick}
        boundsPoints={boundsPoints}
        recenterKey={recenterKey}
        fallbackPickup={pickupPoint}
        fallbackDropoff={dropoffPoint}
        fallbackDriver={driverFallback}
        ariaLabel="Interactive coordinate picker map"
      >
        <RouteLineLayer
          id="pickup-dropoff-preview"
          origin={pickupPoint}
          destination={dropoffPoint}
          color="#2563EB"
          width={3}
          dashed
        />
        {pickupPoint ? (
          <LocationPinMarker
            kind="pickup"
            latitude={pickupPoint.lat}
            longitude={pickupPoint.lng}
            draggable={interactive}
            onDragEnd={handlePickupDragEnd}
          />
        ) : null}
        {dropoffPoint ? (
          <LocationPinMarker
            kind="dropoff"
            latitude={dropoffPoint.lat}
            longitude={dropoffPoint.lng}
            draggable={interactive}
            onDragEnd={handleDropoffDragEnd}
          />
        ) : null}
        {hasValidDriver ? (
          <DriverMarker
            latitude={driverLat}
            longitude={driverLng}
            headingDeg={driverHeadingDeg}
            freshnessStatus={driverFreshness}
          />
        ) : null}
      </MapView>

      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-surface px-gutter-md py-2 text-body-sm text-secondary-text">
        <div className="flex flex-wrap items-center gap-4">
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full bg-success" />
            <span>
              Pickup:{" "}
              <span className="font-mono text-mono-sm text-foreground">
                {hasValidPickup
                  ? `${pickupLat.toFixed(4)}, ${pickupLng.toFixed(4)}`
                  : "—"}
              </span>
            </span>
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-full bg-primary" />
            <span>
              Drop-off:{" "}
              <span className="font-mono text-mono-sm text-foreground">
                {hasValidDropoff
                  ? `${dropoffLat.toFixed(4)}, ${dropoffLng.toFixed(4)}`
                  : "—"}
              </span>
            </span>
          </span>
          {hasValidDriver && driverLat !== null && driverLng !== null ? (
            <span className="inline-flex items-center gap-1.5">
              <span
                className={cn(
                  "inline-block h-2.5 w-2.5 rounded-full",
                  driverFreshness === "stale" ? "bg-secondary-text" : "bg-warning"
                )}
              />
              <span>
                Driver:{" "}
                <span className="font-mono text-mono-sm text-foreground">
                  {driverLat.toFixed(4)}, {driverLng.toFixed(4)}
                </span>
                {driverFreshness === "stale" ? " (stale)" : ""}
              </span>
            </span>
          ) : null}
        </div>
        {interactive ? (
          <span>Click map or drag pin to set {target}</span>
        ) : (
          <span>Direct route preview (Haversine estimate)</span>
        )}
      </div>
    </div>
  );
}
