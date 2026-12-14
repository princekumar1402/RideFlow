import { useState } from "react";
import { MapPin } from "lucide-react";
import { cn } from "@/lib/utils";

interface CoordinatePickerMapProps {
  pickupLat: number;
  pickupLng: number;
  dropoffLat: number;
  dropoffLng: number;
  driverLat?: number | null;
  driverLng?: number | null;
  onSelectPickup?: (lat: number, lng: number) => void;
  onSelectDropoff?: (lat: number, lng: number) => void;
  interactive?: boolean;
  caption?: string;
}

const CENTER_LAT = 12.9716;
const CENTER_LNG = 77.5946;
const LAT_SPAN = 0.28;
const LNG_SPAN = 0.34;

function projectToPercent(lat: number, lng: number): { x: number; y: number } {
  const rawX = ((lng - (CENTER_LNG - LNG_SPAN / 2)) / LNG_SPAN) * 100;
  const rawY = (((CENTER_LAT + LAT_SPAN / 2) - lat) / LAT_SPAN) * 100;
  return {
    x: Math.max(6, Math.min(94, rawX)),
    y: Math.max(8, Math.min(92, rawY)),
  };
}

export function CoordinatePickerMap({
  pickupLat,
  pickupLng,
  dropoffLat,
  dropoffLng,
  driverLat = null,
  driverLng = null,
  onSelectPickup,
  onSelectDropoff,
  interactive = true,
  caption,
}: CoordinatePickerMapProps) {
  const [target, setTarget] = useState<"pickup" | "dropoff">("dropoff");

  const hasValidPickup =
    Number.isFinite(pickupLat) &&
    Number.isFinite(pickupLng) &&
    pickupLat >= -90 &&
    pickupLat <= 90 &&
    pickupLng >= -180 &&
    pickupLng <= 180;
  const hasValidDropoff =
    Number.isFinite(dropoffLat) &&
    Number.isFinite(dropoffLng) &&
    dropoffLat >= -90 &&
    dropoffLat <= 90 &&
    dropoffLng >= -180 &&
    dropoffLng <= 180;
  const hasValidDriver =
    driverLat !== null &&
    driverLng !== null &&
    Number.isFinite(driverLat) &&
    Number.isFinite(driverLng) &&
    driverLat >= -90 &&
    driverLat <= 90 &&
    driverLng >= -180 &&
    driverLng <= 180;

  const pPos = hasValidPickup
    ? projectToPercent(pickupLat, pickupLng)
    : { x: 30, y: 55 };
  const dPos = hasValidDropoff
    ? projectToPercent(dropoffLat, dropoffLng)
    : { x: 70, y: 38 };
  const drvPos = hasValidDriver
    ? projectToPercent(driverLat, driverLng)
    : null;

  const handleMapClick = (event: React.MouseEvent<SVGSVGElement>) => {
    if (!interactive) {
      return;
    }
    const rect = event.currentTarget.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) {
      return;
    }
    const xRatio = (event.clientX - rect.left) / rect.width;
    const yRatio = (event.clientY - rect.top) / rect.height;

    const lng = Number(
      (CENTER_LNG - LNG_SPAN / 2 + xRatio * LNG_SPAN).toFixed(6)
    );
    const lat = Number(
      (CENTER_LAT + LAT_SPAN / 2 - yRatio * LAT_SPAN).toFixed(6)
    );

    if (target === "pickup") {
      onSelectPickup?.(lat, lng);
    } else {
      onSelectDropoff?.(lat, lng);
    }
  };

  return (
    <div className="flex flex-col overflow-hidden rounded-md border border-border bg-surface shadow-card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-gutter-md py-3">
        <div className="flex items-center gap-2">
          <MapPin className="h-4 w-4 text-primary" aria-hidden="true" />
          <span className="text-label-lg text-foreground">
            {caption ?? "Route Coordinate Map"}
          </span>
        </div>

        {interactive ? (
          <div className="flex items-center gap-1.5">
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
          </div>
        ) : null}
      </div>

      <div className="relative bg-surface-subtle">
        <svg
          viewBox="0 0 100 64"
          role="img"
          aria-label="Interactive coordinate picker map"
          onClick={handleMapClick}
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

          {hasValidPickup && hasValidDropoff ? (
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

          {hasValidPickup ? (
            <g transform={`translate(${pPos.x}, ${(pPos.y / 100) * 64})`}>
              <circle r="2.6" fill="#16A34A" opacity="0.22" />
              <circle r="1.4" fill="#16A34A" stroke="#FFFFFF" strokeWidth="0.5" />
            </g>
          ) : null}

          {hasValidDropoff ? (
            <g transform={`translate(${dPos.x}, ${(dPos.y / 100) * 64})`}>
              <circle r="2.6" fill="#2563EB" opacity="0.22" />
              <circle r="1.4" fill="#2563EB" stroke="#FFFFFF" strokeWidth="0.5" />
            </g>
          ) : null}

          {drvPos ? (
            <g
              aria-label="Driver location marker"
              transform={`translate(${drvPos.x}, ${(drvPos.y / 100) * 64})`}
            >
              <circle r="3.1" fill="#D97706" opacity="0.24" />
              <circle r="1.6" fill="#D97706" stroke="#FFFFFF" strokeWidth="0.5" />
            </g>
          ) : null}
        </svg>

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
            {hasValidDriver ? (
              <span className="inline-flex items-center gap-1.5">
                <span className="inline-block h-2.5 w-2.5 rounded-full bg-warning" />
                <span>
                  Driver:{" "}
                  <span className="font-mono text-mono-sm text-foreground">
                    {driverLat.toFixed(4)}, {driverLng.toFixed(4)}
                  </span>
                </span>
              </span>
            ) : null}
          </div>
          {interactive ? (
            <span>Click map to set {target} coordinates</span>
          ) : (
            <span>Coordinate preview (non-tile schematic)</span>
          )}
        </div>
      </div>
    </div>
  );
}
