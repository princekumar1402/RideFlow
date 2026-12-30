import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Navigation,
  RefreshCw,
  Wifi,
  WifiOff,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { CoordinatePickerMap } from "@/components/passenger/CoordinatePickerMap";
import { StatusBadge } from "@/components/passenger/StatusBadge";
import { TripChatPanel } from "@/components/trips/TripChatPanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  isTerminalTripStatus,
  useCancelTripMutation,
  useRideRequestQuery,
  useTripDriverLocationQuery,
  useTripQuery,
  useTripTrackingWs,
} from "@/hooks/passenger";
import { extractApiErrorMessage } from "@/lib/validation";
import type { WsConnectionStatus } from "@/types/passenger";

function formatTime(iso?: string | null): string {
  if (!iso) {
    return "—";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleTimeString("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function getConnectionBadgeProps(status: WsConnectionStatus, attempt: number) {
  switch (status) {
    case "connected":
      return { label: "Live WS Connected", variant: "success" as const };
    case "connecting":
      return { label: "Connecting WS...", variant: "warning" as const };
    case "reconnecting":
      return {
        label: `Reconnecting (${attempt}) • REST Fallback`,
        variant: "warning" as const,
      };
    case "fallback_polling":
      return { label: "REST Fallback Active", variant: "warning" as const };
    case "terminal":
      return { label: "Trip Ended", variant: "neutral" as const };
    default:
      return { label: "Waiting for Trip Start", variant: "neutral" as const };
  }
}

interface ActiveTripTrackingPageProps {
  createWebSocket?: (url: string) => WebSocket;
  restPollIntervalMs?: number;
}

export function ActiveTripTrackingPage({
  createWebSocket,
  restPollIntervalMs = 5_000,
}: ActiveTripTrackingPageProps = {}) {
  const { tripId } = useParams<{ tripId: string }>();
  const cancelSubmittingRef = useRef(false);
  const [cancelError, setCancelError] = useState<string | null>(null);

  const [wsConnectedFlag, setWsConnectedFlag] = useState(false);

  const tripQuery = useTripQuery(tripId, {
    refetchIntervalMs: wsConnectedFlag ? false : restPollIntervalMs,
  });

  const trip = tripQuery.data;
  const isTrackable =
    trip?.status === "accepted" || trip?.status === "in_progress";
  const isTerminal = isTerminalTripStatus(trip?.status);
  const canCancel =
    trip?.status === "created" ||
    trip?.status === "accepted" ||
    trip?.status === "in_progress";

  const rideQuery = useRideRequestQuery(trip?.ride_request_id, {
    enabled: Boolean(trip?.ride_request_id),
  });

  const ws = useTripTrackingWs({
    tripId,
    tripStatus: trip?.status,
    enabled: Boolean(trip),
    createWebSocket,
  });

  const isWsConnected = ws.connectionStatus === "connected";
  useEffect(() => {
    setWsConnectedFlag(isWsConnected);
  }, [isWsConnected]);

  const locationQuery = useTripDriverLocationQuery(tripId, {
    enabled: Boolean(tripId) && isTrackable,
    pollIntervalMs: isWsConnected ? false : restPollIntervalMs,
  });

  const cancelTripMutation = useCancelTripMutation();

  const effectiveLocation = ws.liveLocation ?? locationQuery.data ?? null;
  const connBadge = getConnectionBadgeProps(
    ws.connectionStatus,
    ws.reconnectAttempt
  );

  const handleCancelTrip = () => {
    if (!tripId || cancelSubmittingRef.current || cancelTripMutation.isPending) {
      return;
    }
    cancelSubmittingRef.current = true;
    setCancelError(null);
    cancelTripMutation.mutate(
      {
        tripId,
        payload: { cancellation_reason: "Cancelled by passenger" },
      },
      {
        onSettled: () => {
          cancelSubmittingRef.current = false;
        },
        onError: (err) => {
          setCancelError(
            extractApiErrorMessage(err, "Unable to cancel this trip.")
          );
        },
      }
    );
  };

  if (tripQuery.isLoading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading active trip tracking"
        className="flex flex-col gap-gutter-lg"
      >
        <div className="h-8 w-64 animate-pulse rounded bg-surface-subtle" />
        <div className="h-80 w-full animate-pulse rounded-md border border-border bg-surface" />
      </div>
    );
  }

  if (tripQuery.isError || !trip) {
    return (
      <div
        role="alert"
        className="flex flex-col justify-between gap-3 rounded-md border border-danger/30 bg-danger-container p-gutter-lg sm:flex-row sm:items-center"
      >
        <div className="flex items-start gap-2.5">
          <AlertCircle
            className="mt-0.5 h-5 w-5 shrink-0 text-danger-on-container"
            aria-hidden="true"
          />
          <div>
            <p className="text-label-lg text-danger-on-container">
              Unable to load trip
            </p>
            <p className="text-body-sm text-danger-on-container">
              {extractApiErrorMessage(
                tripQuery.error,
                "Trip was not found or is unavailable."
              )}
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              void tripQuery.refetch();
            }}
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            <span>Retry</span>
          </Button>
          <Link
            to="/passenger"
            className="inline-flex h-10 items-center justify-center rounded border border-border bg-surface px-4 text-label-lg text-foreground hover:bg-surface-subtle"
          >
            Dashboard
          </Link>
        </div>
      </div>
    );
  }

  const ride = rideQuery.data;

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Header */}
      <div className="flex flex-col justify-between gap-gutter-sm sm:flex-row sm:items-center">
        <div>
          <Link
            to="/passenger"
            className="inline-flex items-center gap-1.5 text-label-sm text-secondary-text hover:text-foreground"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>Back to Dashboard</span>
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-2.5">
            <h1 className="text-headline-lg text-foreground">
              Active Trip Tracking
            </h1>
            <StatusBadge status={trip.status} />
            <Badge variant={connBadge.variant}>{connBadge.label}</Badge>
          </div>
          <p className="mt-1 font-mono text-mono-sm text-secondary-text">
            TRIP {trip.id}
          </p>
        </div>
      </div>

      {/* Terminal Trip Banners */}
      {trip.status === "completed" ? (
        <div
          role="status"
          className="flex flex-col justify-between gap-3 rounded-md border border-success/30 bg-success-container p-gutter-md sm:flex-row sm:items-center"
        >
          <div className="flex items-center gap-2.5 text-success-on-container">
            <CheckCircle2 className="h-5 w-5 shrink-0" aria-hidden="true" />
            <span className="text-body-md font-medium">
              Trip completed at {formatTime(trip.completed_at)}.
            </span>
          </div>
          <Link
            to="/passenger/book"
            className="inline-flex h-9 shrink-0 items-center justify-center rounded bg-surface px-3.5 text-label-sm text-foreground hover:bg-surface-subtle"
          >
            Book Another Ride
          </Link>
        </div>
      ) : null}

      {trip.status === "cancelled" ? (
        <div
          role="status"
          className="flex flex-col justify-between gap-3 rounded-md border border-border bg-surface-subtle p-gutter-md sm:flex-row sm:items-center"
        >
          <div className="text-body-sm text-surface-on-subtle">
            <strong>Trip cancelled</strong> at {formatTime(trip.cancelled_at)}.
            {trip.cancellation_reason
              ? ` Reason: ${trip.cancellation_reason}`
              : ""}
          </div>
          <Link
            to="/passenger/book"
            className="inline-flex h-9 shrink-0 items-center justify-center rounded bg-primary px-3.5 text-label-sm text-primary-foreground hover:bg-primary-hover"
          >
            Book Another Ride
          </Link>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-gutter-lg lg:grid-cols-12">
        {/* Map Column */}
        <div className="lg:col-span-8">
          {(() => {
            const pickupLat =
              ride?.pickup_latitude ?? trip.pickup_latitude ?? null;
            const pickupLng =
              ride?.pickup_longitude ?? trip.pickup_longitude ?? null;
            const dropoffLat =
              ride?.dropoff_latitude ?? trip.dropoff_latitude ?? null;
            const dropoffLng =
              ride?.dropoff_longitude ?? trip.dropoff_longitude ?? null;
            const hasDriverCoords =
              effectiveLocation?.latitude != null &&
              effectiveLocation?.longitude != null;
            const hasPickupCoords = pickupLat !== null && pickupLng !== null;
            const hasDropoffCoords = dropoffLat !== null && dropoffLng !== null;

            if (!hasPickupCoords && !hasDropoffCoords && !hasDriverCoords) {
              return (
                <div
                  role="status"
                  className="flex h-[260px] w-full items-center justify-center rounded-md border border-border bg-surface-subtle p-6 text-center text-body-sm text-secondary-text sm:h-[320px] lg:h-[400px]"
                >
                  Waiting for trip route coordinates...
                </div>
              );
            }

            return (
              <CoordinatePickerMap
                pickupLat={hasPickupCoords ? pickupLat : Number.NaN}
                pickupLng={hasPickupCoords ? pickupLng : Number.NaN}
                dropoffLat={hasDropoffCoords ? dropoffLat : Number.NaN}
                dropoffLng={hasDropoffCoords ? dropoffLng : Number.NaN}
                driverLat={effectiveLocation?.latitude ?? null}
                driverLng={effectiveLocation?.longitude ?? null}
                driverHeadingDeg={effectiveLocation?.heading_deg ?? null}
                driverFreshness={
                  effectiveLocation?.freshness_status ?? "unavailable"
                }
                interactive={false}
                caption="Live Trip Map"
              />
            );
          })()}

          <div className="mt-gutter-md">
            <TripChatPanel
              tripId={trip.id}
              tripStatus={trip.status}
              currentRole="passenger"
              counterpartName={trip.driver_name}
            />
          </div>
        </div>

        {/* Info & Controls Column */}
        <div className="flex flex-col gap-gutter-md lg:col-span-4">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
              <CardTitle>Trip &amp; Driver Telemetry</CardTitle>
              {isWsConnected ? (
                <Wifi className="h-4 w-4 text-success" aria-hidden="true" />
              ) : (
                <WifiOff
                  className="h-4 w-4 text-secondary-text"
                  aria-hidden="true"
                />
              )}
            </CardHeader>
            <CardContent className="space-y-4 pt-gutter-md text-body-sm">
              {ws.lastError && !isTerminal ? (
                <div
                  role="status"
                  className="rounded border border-warning/30 bg-warning-container p-2.5 text-warning-on-container"
                >
                  {ws.lastError}
                </div>
              ) : null}

              {cancelError ? (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded bg-danger-container p-2.5 text-danger-on-container"
                >
                  <AlertCircle
                    className="mt-0.5 h-4 w-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span>{cancelError}</span>
                </div>
              ) : null}

              {/* Route */}
              {ride || trip.pickup_address || trip.dropoff_address ? (
                <div className="space-y-2 rounded border border-border bg-surface-subtle/50 p-3">
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Pickup
                    </span>
                    <p className="text-foreground">
                      {ride?.pickup_address ?? trip.pickup_address ?? "—"}
                    </p>
                  </div>
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Destination
                    </span>
                    <p className="text-foreground">
                      {ride?.dropoff_address ?? trip.dropoff_address ?? "—"}
                    </p>
                  </div>
                </div>
              ) : null}

              {/* Driver & Live Location */}
              <dl className="space-y-2">
                {trip.driver_name ? (
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-secondary-text">Driver</dt>
                    <dd className="font-medium text-foreground">
                      {trip.driver_name}
                    </dd>
                  </div>
                ) : (
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-secondary-text">Driver Profile ID</dt>
                    <dd className="font-mono text-mono-sm text-foreground">
                      {trip.driver_profile_id}
                    </dd>
                  </div>
                )}
                {trip.vehicle_make ||
                trip.vehicle_model ||
                trip.vehicle_license_plate ? (
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-secondary-text">Vehicle</dt>
                    <dd className="text-right text-foreground">
                      {[
                        trip.vehicle_color,
                        trip.vehicle_make,
                        trip.vehicle_model,
                      ]
                        .filter(Boolean)
                        .join(" ")}
                      {trip.vehicle_license_plate
                        ? ` (${trip.vehicle_license_plate})`
                        : ""}
                    </dd>
                  </div>
                ) : null}
                {trip.estimated_fare_paise != null ? (
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-secondary-text">Estimated Fare</dt>
                    <dd className="font-medium text-foreground">
                      ₹{(trip.estimated_fare_paise / 100).toFixed(2)}
                    </dd>
                  </div>
                ) : null}
                {effectiveLocation?.eta_seconds != null ? (
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-secondary-text">Estimated ETA</dt>
                    <dd className="font-medium text-foreground">
                      {Math.max(
                        1,
                        Math.round(effectiveLocation.eta_seconds / 60)
                      )}{" "}
                      min
                    </dd>
                  </div>
                ) : null}
                {effectiveLocation?.remaining_distance_meters != null ? (
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-secondary-text">Remaining Distance</dt>
                    <dd className="text-foreground">
                      {(
                        effectiveLocation.remaining_distance_meters / 1000
                      ).toFixed(1)}{" "}
                      km
                    </dd>
                  </div>
                ) : null}
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-secondary-text">Location Freshness</dt>
                  <dd className="capitalize text-foreground">
                    {effectiveLocation?.freshness_status ?? "unavailable"}
                  </dd>
                </div>
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-secondary-text">Driver Coordinates</dt>
                  <dd className="font-mono text-mono-sm text-foreground">
                    {effectiveLocation?.latitude != null &&
                    effectiveLocation?.longitude != null
                      ? `${effectiveLocation.latitude.toFixed(5)}, ${effectiveLocation.longitude.toFixed(5)}`
                      : "Unavailable"}
                  </dd>
                </div>
                {effectiveLocation?.speed_mps != null ? (
                  <div className="flex items-center justify-between gap-2">
                    <dt className="text-secondary-text">Speed</dt>
                    <dd className="tabular-nums text-foreground">
                      {effectiveLocation.speed_mps.toFixed(1)} m/s
                    </dd>
                  </div>
                ) : null}
                <div className="flex items-center justify-between gap-2">
                  <dt className="text-secondary-text">Location Updated</dt>
                  <dd className="tabular-nums text-foreground">
                    {formatTime(
                      effectiveLocation?.recorded_at ??
                        effectiveLocation?.updated_at
                    )}
                  </dd>
                </div>
              </dl>

              {/* Progress Milestones */}
              <div className="space-y-1.5 border-t border-border pt-3">
                <span className="text-label-sm text-foreground">
                  Trip Progress
                </span>
                <dl className="space-y-1 text-body-sm">
                  <div className="flex justify-between">
                    <dt className="text-secondary-text">Created</dt>
                    <dd className="tabular-nums">{formatTime(trip.created_at)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-secondary-text">Accepted</dt>
                    <dd className="tabular-nums">{formatTime(trip.accepted_at)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-secondary-text">Started</dt>
                    <dd className="tabular-nums">{formatTime(trip.started_at)}</dd>
                  </div>
                  <div className="flex justify-between">
                    <dt className="text-secondary-text">Completed</dt>
                    <dd className="tabular-nums">{formatTime(trip.completed_at)}</dd>
                  </div>
                </dl>
              </div>

              {/* Actions */}
              <div className="flex flex-col gap-2 pt-1">
                {isTrackable ? (
                  <div className="flex gap-2">
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={locationQuery.isFetching}
                      onClick={() => {
                        void locationQuery.refetch();
                      }}
                      className="flex-1"
                    >
                      <Navigation className="h-4 w-4" aria-hidden="true" />
                      <span>Refresh Location</span>
                    </Button>
                    {!isWsConnected ? (
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={ws.reconnectNow}
                      >
                        Reconnect WS
                      </Button>
                    ) : null}
                  </div>
                ) : null}

                {canCancel ? (
                  <Button
                    type="button"
                    variant="danger"
                    disabled={cancelTripMutation.isPending}
                    onClick={handleCancelTrip}
                    className="w-full"
                  >
                    {cancelTripMutation.isPending
                      ? "Cancelling trip..."
                      : "Cancel Trip"}
                  </Button>
                ) : null}
              </div>
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
