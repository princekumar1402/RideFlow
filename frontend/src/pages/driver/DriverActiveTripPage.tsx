import { useEffect, useMemo, useRef, useState } from "react";
import axios from "axios";
import {
  AlertCircle,
  ArrowLeft,
  Banknote,
  CheckCircle2,
  Navigation,
  ShieldAlert,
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
  useCancelDriverTripMutation,
  useCompleteDriverTripMutation,
  useDriverGeolocation,
  useDriverLocationWs,
  useDriverProfileQuery,
  useDriverTripCancellationChargeQuery,
  useDriverTripFareQuery,
  useDriverTripLocationQuery,
  useDriverTripPaymentQuery,
  useDriverTripQuery,
  useSettleCashPaymentMutation,
  useStartDriverTripMutation,
} from "@/hooks/driver";
import { formatInrFromPaise } from "@/lib/currency";
import { isValidLatLng } from "@/lib/mapConfig";
import { extractApiErrorMessage } from "@/lib/validation";

function formatTimestamp(iso?: string | null): string {
  if (!iso) {
    return "—";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function generateIdempotencyKey(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `cash-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function DriverActiveTripPage() {
  const { tripId } = useParams<{ tripId: string }>();

  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  const [cancelReason, setCancelReason] = useState("");
  const [cashError, setCashError] = useState<string | null>(null);
  const [cashSuccess, setCashSuccess] = useState<string | null>(null);

  const cashIdempotencyKeyRef = useRef<string | null>(null);
  const tripMutatingRef = useRef(false);
  const cashMutatingRef = useRef(false);

  const prevTripIdRef = useRef<string | undefined>(tripId);
  useEffect(() => {
    if (prevTripIdRef.current !== tripId) {
      prevTripIdRef.current = tripId;
      cashIdempotencyKeyRef.current = null;
      setCashError(null);
      setCashSuccess(null);
    }
  }, [tripId]);

  const { data: profile } = useDriverProfileQuery(true);
  const {
    data: trip,
    isLoading: isTripLoading,
    isError: isTripError,
    error: tripError,
    refetch: refetchTrip,
  } = useDriverTripQuery(tripId, true);

  const isTripActive = Boolean(
    trip && (trip.status === "accepted" || trip.status === "in_progress"),
  );
  const isCompleted = trip?.status === "completed";
  const isCancelled = trip?.status === "cancelled";

  const geolocation = useDriverGeolocation({
    enabled: isTripActive,
  });

  const locationWs = useDriverLocationWs({
    driverProfileId: profile?.id,
    enabled: isTripActive,
    reading: geolocation.reading,
  });

  const { data: serverLocation } = useDriverTripLocationQuery(
    tripId,
    isTripActive,
  );

  const {
    data: fare,
    isLoading: isFareLoading,
    isError: isFareError,
    error: fareError,
  } = useDriverTripFareQuery(tripId, isCompleted);

  const {
    data: payment,
    isLoading: isPaymentLoading,
    isError: isPaymentError,
    error: paymentError,
  } = useDriverTripPaymentQuery(tripId, isCompleted);

  const { data: cancellationCharge } = useDriverTripCancellationChargeQuery(
    tripId,
    isCancelled,
  );

  const startMutation = useStartDriverTripMutation();
  const completeMutation = useCompleteDriverTripMutation();
  const cancelMutation = useCancelDriverTripMutation();
  const settleCashMutation = useSettleCashPaymentMutation();

  const isTripMutating =
    startMutation.isPending ||
    completeMutation.isPending ||
    cancelMutation.isPending;

  const isPaymentNotFound =
    isPaymentError &&
    axios.isAxiosError(paymentError) &&
    paymentError.response?.status === 404;

  const isPaymentSettled = useMemo(() => {
    if (!payment) {
      return false;
    }
    return payment.status === "captured";
  }, [payment]);

  const handleStartTrip = async () => {
    if (!tripId || tripMutatingRef.current || isTripMutating) {
      return;
    }
    tripMutatingRef.current = true;
    setActionError(null);
    setActionSuccess(null);
    try {
      await startMutation.mutateAsync(tripId);
      setActionSuccess("Trip started.");
    } catch (err) {
      setActionError(extractApiErrorMessage(err, "Unable to start trip."));
    } finally {
      tripMutatingRef.current = false;
    }
  };

  const handleCompleteTrip = async () => {
    if (!tripId || tripMutatingRef.current || isTripMutating) {
      return;
    }
    tripMutatingRef.current = true;
    setActionError(null);
    setActionSuccess(null);
    try {
      await completeMutation.mutateAsync(tripId);
      setActionSuccess("Trip completed.");
    } catch (err) {
      setActionError(extractApiErrorMessage(err, "Unable to complete trip."));
    } finally {
      tripMutatingRef.current = false;
    }
  };

  const handleConfirmCancelTrip = async () => {
    if (!tripId || tripMutatingRef.current || isTripMutating) {
      return;
    }
    tripMutatingRef.current = true;
    setActionError(null);
    setActionSuccess(null);
    try {
      await cancelMutation.mutateAsync({
        tripId,
        cancellationReason: cancelReason.trim() || undefined,
      });
      setConfirmCancelOpen(false);
      setActionSuccess("Trip cancelled.");
    } catch (err) {
      setActionError(extractApiErrorMessage(err, "Unable to cancel trip."));
    } finally {
      tripMutatingRef.current = false;
    }
  };

  const handleCollectCash = async () => {
    if (
      !tripId ||
      !fare ||
      cashMutatingRef.current ||
      settleCashMutation.isPending
    ) {
      return;
    }
    cashMutatingRef.current = true;
    setCashError(null);
    setCashSuccess(null);

    if (!cashIdempotencyKeyRef.current) {
      cashIdempotencyKeyRef.current = generateIdempotencyKey();
    }

    try {
      const settled = await settleCashMutation.mutateAsync({
        tripId,
        idempotencyKey: cashIdempotencyKeyRef.current,
      });
      cashIdempotencyKeyRef.current = null;
      setCashSuccess(
        `Cash payment ${settled.status} (${formatInrFromPaise(settled.amount_paise)}).`,
      );
    } catch (err) {
      setCashError(
        extractApiErrorMessage(err, "Unable to record cash payment."),
      );
    } finally {
      cashMutatingRef.current = false;
    }
  };

  const canStart = trip?.status === "accepted";
  const canComplete = trip?.status === "in_progress";
  const canCancel =
    trip?.status === "created" ||
    trip?.status === "accepted" ||
    trip?.status === "in_progress";

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div>
          <Link
            to="/driver"
            className="mb-2 inline-flex items-center gap-1.5 text-label-md text-primary hover:underline"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            Back to Driver Dashboard
          </Link>
          <h1 className="text-headline-md text-foreground">Active Trip</h1>
          <p className="font-mono text-body-sm text-secondary-text">
            {tripId ?? "—"}
          </p>
        </div>
        {trip ? <StatusBadge status={trip.status} /> : null}
      </div>

      {isTripLoading ? (
        <div className="h-48 animate-pulse rounded bg-surface-subtle" aria-busy="true" />
      ) : isTripError ? (
        <div
          role="alert"
          className="flex flex-col items-start gap-3 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {extractApiErrorMessage(tripError, "Unable to load trip details.")}
            </span>
          </div>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => {
              void refetchTrip();
            }}
          >
            Retry
          </Button>
        </div>
      ) : !trip ? (
        <Card>
          <CardContent className="py-8 text-center text-body-md text-secondary-text">
            Trip not found.
          </CardContent>
        </Card>
      ) : (
        <>
          {actionError ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-4 py-3 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{actionError}</span>
            </div>
          ) : null}

          {actionSuccess ? (
            <div
              role="status"
              className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-4 py-3 text-body-sm text-success-on-container"
            >
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{actionSuccess}</span>
            </div>
          ) : null}

          {/* Trip Summary & Lifecycle Actions */}
          <Card>
            <CardHeader>
              <CardTitle>Trip Details & Lifecycle</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-gutter-md">
              <div className="grid grid-cols-1 gap-gutter-md text-body-sm sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <span className="block text-secondary-text">Trip ID</span>
                  <span className="font-mono text-foreground">{trip.id}</span>
                </div>
                <div>
                  <span className="block text-secondary-text">Ride Request ID</span>
                  <span className="font-mono text-foreground">
                    {trip.ride_request_id}
                  </span>
                </div>
                <div>
                  <span className="block text-secondary-text">Dispatch ID</span>
                  <span className="font-mono text-foreground">
                    {trip.dispatch_id}
                  </span>
                </div>
                <div>
                  <span className="block text-secondary-text">Accepted At</span>
                  <span className="text-foreground">
                    {formatTimestamp(trip.accepted_at)}
                  </span>
                </div>
                <div>
                  <span className="block text-secondary-text">Started At</span>
                  <span className="text-foreground">
                    {formatTimestamp(trip.started_at)}
                  </span>
                </div>
                <div>
                  <span className="block text-secondary-text">Completed At</span>
                  <span className="text-foreground">
                    {formatTimestamp(trip.completed_at)}
                  </span>
                </div>
                {trip.passenger_name ? (
                  <div>
                    <span className="block text-secondary-text">Passenger</span>
                    <span className="text-foreground">{trip.passenger_name}</span>
                  </div>
                ) : null}
                {trip.ride_type ? (
                  <div>
                    <span className="block text-secondary-text">Ride Type</span>
                    <span className="capitalize text-foreground">
                      {trip.ride_type}
                    </span>
                  </div>
                ) : null}
                {trip.estimated_fare_paise != null ? (
                  <div>
                    <span className="block text-secondary-text">
                      Estimated Fare
                    </span>
                    <span className="text-foreground">
                      {formatInrFromPaise(trip.estimated_fare_paise)}
                    </span>
                  </div>
                ) : null}
                {trip.final_fare_paise != null ? (
                  <div>
                    <span className="block text-secondary-text">Final Fare</span>
                    <span className="text-foreground">
                      {formatInrFromPaise(trip.final_fare_paise)}
                    </span>
                  </div>
                ) : null}
              </div>

              {trip.pickup_address || trip.dropoff_address ? (
                <div className="grid grid-cols-1 gap-3 rounded border border-border bg-surface-subtle/50 p-3 text-body-sm sm:grid-cols-2">
                  <div>
                    <span className="block text-secondary-text">Pickup</span>
                    <span className="text-foreground">
                      {trip.pickup_address ?? "—"}
                    </span>
                  </div>
                  <div>
                    <span className="block text-secondary-text">Dropoff</span>
                    <span className="text-foreground">
                      {trip.dropoff_address ?? "—"}
                    </span>
                  </div>
                </div>
              ) : null}

              {trip.cancellation_reason ? (
                <p className="text-body-sm text-danger">
                  Cancellation reason: {trip.cancellation_reason}
                </p>
              ) : null}

              {canStart || canComplete || canCancel ? (
                <div className="flex flex-col gap-3 border-t border-border pt-4">
                  <div className="flex flex-wrap items-center gap-2">
                    {canStart ? (
                      <Button
                        type="button"
                        disabled={isTripMutating}
                        onClick={() => {
                          void handleStartTrip();
                        }}
                      >
                        {startMutation.isPending ? "Starting..." : "Start Trip"}
                      </Button>
                    ) : null}
                    {canComplete ? (
                      <Button
                        type="button"
                        disabled={isTripMutating}
                        onClick={() => {
                          void handleCompleteTrip();
                        }}
                      >
                        {completeMutation.isPending
                          ? "Completing..."
                          : "Complete Trip"}
                      </Button>
                    ) : null}
                    {canCancel && !confirmCancelOpen ? (
                      <Button
                        type="button"
                        variant="danger"
                        disabled={isTripMutating}
                        onClick={() => setConfirmCancelOpen(true)}
                      >
                        Cancel Trip
                      </Button>
                    ) : null}
                  </div>

                  {confirmCancelOpen ? (
                    <div
                      role="alert"
                      className="flex flex-col gap-3 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
                    >
                      <span className="font-medium">
                        Confirm cancelling this active trip?
                      </span>
                      <input
                        type="text"
                        aria-label="Cancellation reason (optional)"
                        placeholder="Optional cancellation reason"
                        value={cancelReason}
                        onChange={(e) => setCancelReason(e.target.value)}
                        className="h-9 rounded border border-border bg-surface px-3 text-body-sm text-foreground"
                      />
                      <div className="flex flex-wrap items-center gap-2">
                        <Button
                          type="button"
                          variant="danger"
                          size="sm"
                          disabled={isTripMutating}
                          onClick={() => {
                            void handleConfirmCancelTrip();
                          }}
                        >
                          {cancelMutation.isPending
                            ? "Cancelling..."
                            : "Confirm Cancel"}
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          disabled={isTripMutating}
                          onClick={() => setConfirmCancelOpen(false)}
                        >
                          Keep Trip
                        </Button>
                      </div>
                    </div>
                  ) : null}
                </div>
              ) : null}
            </CardContent>
          </Card>

          {/* GPS & Tracking Telemetry */}
          <Card>
            <CardHeader className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <CardTitle className="flex items-center gap-2">
                <Navigation className="h-5 w-5 text-primary" aria-hidden="true" />
                Trip GPS & Live Stream
              </CardTitle>
              <Badge
                variant={
                  locationWs.connectionStatus === "connected"
                    ? "success"
                    : locationWs.connectionStatus === "error"
                      ? "danger"
                      : "neutral"
                }
              >
                {locationWs.connectionStatus === "connected" ? (
                  <Wifi className="h-3.5 w-3.5" aria-hidden="true" />
                ) : (
                  <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />
                )}
                WS: {locationWs.connectionStatus}
              </Badge>
            </CardHeader>
            <CardContent className="flex flex-col gap-3 text-body-sm">
              {(() => {
                const pickupValid =
                  trip.pickup_latitude != null &&
                  trip.pickup_longitude != null &&
                  isValidLatLng(trip.pickup_latitude, trip.pickup_longitude);
                const dropoffValid =
                  trip.dropoff_latitude != null &&
                  trip.dropoff_longitude != null &&
                  isValidLatLng(trip.dropoff_latitude, trip.dropoff_longitude);

                const localGpsValid =
                  geolocation.reading !== null &&
                  isValidLatLng(
                    geolocation.reading.latitude,
                    geolocation.reading.longitude,
                  );
                const serverGpsValid =
                  serverLocation != null &&
                  serverLocation.latitude !== null &&
                  serverLocation.longitude !== null &&
                  isValidLatLng(
                    serverLocation.latitude,
                    serverLocation.longitude,
                  );

                const driverMapLat = localGpsValid
                  ? geolocation.reading!.latitude
                  : serverGpsValid
                    ? serverLocation!.latitude
                    : null;
                const driverMapLng = localGpsValid
                  ? geolocation.reading!.longitude
                  : serverGpsValid
                    ? serverLocation!.longitude
                    : null;
                const driverMapHeading = localGpsValid
                  ? geolocation.reading!.heading_deg
                  : serverGpsValid
                    ? serverLocation!.heading_deg
                    : null;
                const driverMapFreshness = localGpsValid
                  ? ("live" as const)
                  : serverGpsValid
                    ? serverLocation!.freshness_status
                    : ("unavailable" as const);

                const hasAnyPoint =
                  pickupValid || dropoffValid || driverMapLat !== null;

                if (!hasAnyPoint) {
                  return (
                    <p className="rounded border border-border bg-surface-subtle/50 p-3 text-secondary-text">
                      Route coordinates are unavailable for this trip.
                    </p>
                  );
                }

                return (
                  <CoordinatePickerMap
                    pickupLat={pickupValid ? trip.pickup_latitude! : Number.NaN}
                    pickupLng={pickupValid ? trip.pickup_longitude! : Number.NaN}
                    dropoffLat={
                      dropoffValid ? trip.dropoff_latitude! : Number.NaN
                    }
                    dropoffLng={
                      dropoffValid ? trip.dropoff_longitude! : Number.NaN
                    }
                    driverLat={driverMapLat}
                    driverLng={driverMapLng}
                    driverHeadingDeg={driverMapHeading}
                    driverFreshness={driverMapFreshness}
                    interactive={false}
                    caption="Trip Route & Live GPS"
                  />
                );
              })()}
              {isTripActive ? (
                <>
                  <p className="text-secondary-text">
                    Browser GPS ({geolocation.permissionStatus}) • Acquisition:{" "}
                    {geolocation.acquisitionStatus}
                    {locationWs.restFallbackActive ? " • REST fallback active" : ""}
                  </p>
                  {serverLocation &&
                  serverLocation.latitude !== null &&
                  serverLocation.longitude !== null ? (
                    <p className="font-mono text-foreground">
                      Server Snapshot: {serverLocation.latitude.toFixed(5)},{" "}
                      {serverLocation.longitude.toFixed(5)} (
                      {serverLocation.freshness_status}, source:{" "}
                      {serverLocation.source})
                    </p>
                  ) : null}
                  {geolocation.error ? (
                    <p role="alert" className="text-danger">
                      {geolocation.error}
                    </p>
                  ) : null}
                </>
              ) : (
                <p className="text-secondary-text">
                  GPS streaming stopped because trip is in terminal status ({trip.status}).
                </p>
              )}
            </CardContent>
          </Card>

          <TripChatPanel
            tripId={trip.id}
            tripStatus={trip.status}
            currentRole="driver"
            counterpartName={trip.passenger_name}
          />

          {/* Completed Trip Fare & Cash Settlement */}
          {isCompleted ? (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Banknote className="h-5 w-5 text-primary" aria-hidden="true" />
                  Final Fare & Cash Collection
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-gutter-md">
                {cashError ? (
                  <div
                    role="alert"
                    className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
                  >
                    <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{cashError}</span>
                  </div>
                ) : null}

                {cashSuccess ? (
                  <div
                    role="status"
                    className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-3 py-2 text-body-sm text-success-on-container"
                  >
                    <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>{cashSuccess}</span>
                  </div>
                ) : null}

                {isFareLoading ? (
                  <div className="h-16 animate-pulse rounded bg-surface-subtle" />
                ) : isFareError || !fare ? (
                  <p className="text-body-sm text-secondary-text">
                    {extractApiErrorMessage(
                      fareError,
                      "Final fare is unavailable. Cash collection requires a finalized fare.",
                    )}
                  </p>
                ) : (
                  <div className="grid grid-cols-1 gap-gutter-md text-body-sm sm:grid-cols-3">
                    <div>
                      <span className="block text-secondary-text">Total Payable</span>
                      <span className="text-title-md text-foreground">
                        {formatInrFromPaise(fare.total_amount_paise)} ({fare.currency})
                      </span>
                    </div>
                    <div>
                      <span className="block text-secondary-text">Distance</span>
                      <span className="text-foreground">
                        {(fare.actual_distance_meters / 1000).toFixed(2)} km
                      </span>
                    </div>
                    <div>
                      <span className="block text-secondary-text">Finalized At</span>
                      <span className="text-foreground">
                        {formatTimestamp(fare.finalized_at)}
                      </span>
                    </div>
                  </div>
                )}

                {isPaymentLoading ? (
                  <div className="h-10 animate-pulse rounded bg-surface-subtle" />
                ) : payment ? (
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded border border-border bg-surface-subtle/50 p-3 text-body-sm">
                    <div>
                      <span className="font-medium text-foreground">
                        Payment Status: {payment.status} ({payment.method})
                      </span>
                      <span className="block text-secondary-text">
                        Amount: {formatInrFromPaise(payment.amount_paise)}
                      </span>
                    </div>
                    <Badge variant={isPaymentSettled ? "success" : "warning"}>
                      {payment.status}
                    </Badge>
                  </div>
                ) : isPaymentNotFound ? (
                  <p className="text-body-sm text-secondary-text">
                    No payment recorded yet for this completed trip.
                  </p>
                ) : null}

                {!isPaymentSettled ? (
                  <div>
                    <Button
                      type="button"
                      disabled={!fare || settleCashMutation.isPending}
                      onClick={() => {
                        void handleCollectCash();
                      }}
                    >
                      {settleCashMutation.isPending
                        ? "Recording Cash..."
                        : "Collect Cash Payment"}
                    </Button>
                  </div>
                ) : null}
              </CardContent>
            </Card>
          ) : null}

          {/* Cancellation Charge (if cancelled) */}
          {isCancelled && cancellationCharge ? (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <ShieldAlert className="h-5 w-5 text-warning" aria-hidden="true" />
                  Cancellation Charge
                </CardTitle>
              </CardHeader>
              <CardContent className="text-body-sm">
                <p className="text-foreground">
                  Fee: {formatInrFromPaise(cancellationCharge.fee_paise)} (
                  {cancellationCharge.settlement_status})
                </p>
              </CardContent>
            </Card>
          ) : null}
        </>
      )}
    </div>
  );
}
