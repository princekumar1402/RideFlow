import { useEffect, useRef, useState } from "react";
import type {
  GeolocationPermissionStatus,
  GeolocationReading,
} from "@/types/driver";

export const DEFAULT_MAX_GPS_AGE_MS = 60_000;

export interface UseDriverGeolocationOptions {
  enabled: boolean;
  maxAgeMs?: number;
  geolocation?: Geolocation;
}

export interface UseDriverGeolocationResult {
  permissionStatus: GeolocationPermissionStatus;
  acquisitionStatus: "idle" | "watching" | "active" | "error";
  reading: GeolocationReading | null;
  error: string | null;
}

function isValidCoordinate(lat: number, lng: number): boolean {
  return (
    Number.isFinite(lat) &&
    Number.isFinite(lng) &&
    lat >= -90 &&
    lat <= 90 &&
    lng >= -180 &&
    lng <= 180
  );
}

function sanitizePositive(val: number | null | undefined): number | null {
  if (typeof val !== "number" || !Number.isFinite(val) || val <= 0) {
    return null;
  }
  return val;
}

function sanitizeNonNegative(val: number | null | undefined): number | null {
  if (typeof val !== "number" || !Number.isFinite(val) || val < 0) {
    return null;
  }
  return val;
}

function sanitizeHeading(val: number | null | undefined): number | null {
  if (typeof val !== "number" || !Number.isFinite(val) || val < 0) {
    return null;
  }
  const normalized = val >= 360 ? val % 360 : val;
  return normalized >= 0 && normalized < 360 ? normalized : null;
}

export function useDriverGeolocation({
  enabled,
  maxAgeMs = DEFAULT_MAX_GPS_AGE_MS,
  geolocation,
}: UseDriverGeolocationOptions): UseDriverGeolocationResult {
  const geo =
    geolocation ??
    (typeof navigator !== "undefined" ? navigator.geolocation : undefined);

  const [permissionStatus, setPermissionStatus] =
    useState<GeolocationPermissionStatus>(geo ? "prompt" : "unsupported");
  const [acquisitionStatus, setAcquisitionStatus] = useState<
    "idle" | "watching" | "active" | "error"
  >("idle");
  const [reading, setReading] = useState<GeolocationReading | null>(null);
  const [error, setError] = useState<string | null>(null);

  const lastTimestampMsRef = useRef<number>(0);

  useEffect(() => {
    if (!enabled) {
      setAcquisitionStatus("idle");
      setError(null);
      return;
    }

    if (!geo) {
      setPermissionStatus("unsupported");
      setAcquisitionStatus("error");
      setError("Browser geolocation is not supported on this device.");
      return;
    }

    setAcquisitionStatus("watching");
    setError(null);

    const watchId = geo.watchPosition(
      (position) => {
        const { latitude, longitude, accuracy, speed, heading } =
          position.coords;
        const ts = position.timestamp;

        if (!isValidCoordinate(latitude, longitude)) {
          setAcquisitionStatus("error");
          setError("Received invalid GPS coordinates from browser.");
          return;
        }

        if (!Number.isFinite(ts) || ts <= 0) {
          setAcquisitionStatus("error");
          setError("Received invalid GPS timestamp.");
          return;
        }

        if (Date.now() - ts > maxAgeMs) {
          setAcquisitionStatus("error");
          setError("Ignored stale GPS reading.");
          return;
        }

        if (ts <= lastTimestampMsRef.current) {
          return;
        }

        lastTimestampMsRef.current = ts;
        setPermissionStatus("granted");
        setAcquisitionStatus("active");
        setError(null);
        setReading({
          latitude,
          longitude,
          accuracy_meters: sanitizePositive(accuracy),
          speed_mps: sanitizeNonNegative(speed),
          heading_deg: sanitizeHeading(heading),
          recorded_at: new Date(ts).toISOString(),
          timestamp_ms: ts,
        });
      },
      (geoError) => {
        setAcquisitionStatus("error");
        if (geoError.code === 1) {
          setPermissionStatus("denied");
          setError("Location permission denied. Enable browser location access.");
        } else if (geoError.code === 2) {
          setError("GPS position is currently unavailable.");
        } else if (geoError.code === 3) {
          setError("GPS location request timed out.");
        } else {
          setError(geoError.message || "Unable to acquire GPS location.");
        }
      },
      {
        enableHighAccuracy: true,
        maximumAge: 10_000,
        timeout: 15_000,
      },
    );

    return () => {
      geo.clearWatch(watchId);
    };
  }, [enabled, geo, maxAgeMs]);

  return {
    permissionStatus,
    acquisitionStatus,
    reading,
    error,
  };
}
