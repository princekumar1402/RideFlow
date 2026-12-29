import { useEffect, useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Loader2,
  Radar,
  RefreshCw,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { CoordinatePickerMap } from "@/components/passenger/CoordinatePickerMap";
import { StatusBadge } from "@/components/passenger/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  DISPATCH_POLL_INTERVAL_MS,
  useCancelRideMutation,
  useInitiateDispatchMutation,
  useRideDispatchQuery,
  useRideRequestQuery,
  useTripByRideQuery,
} from "@/hooks/passenger";
import { extractApiErrorMessage } from "@/lib/validation";

interface FindingDriverPageProps {
  pollIntervalMs?: number;
}

export function FindingDriverPage({
  pollIntervalMs = DISPATCH_POLL_INTERVAL_MS,
}: FindingDriverPageProps = {}) {
  const { rideId } = useParams<{ rideId: string }>();
  const autoInitiatedForRideRef = useRef<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const rideQuery = useRideRequestQuery(rideId, {
    refetchIntervalMs: pollIntervalMs,
  });

  const ride = rideQuery.data;
  const dispatchQuery = useRideDispatchQuery(rideId, {
    enabled: Boolean(ride),
    pollIntervalMs,
    pollWhileActive: ride?.status === "requested",
  });

  const initiateDispatchMutation = useInitiateDispatchMutation();
  const cancelRideMutation = useCancelRideMutation();

  const dispatch = dispatchQuery.data;
  const isMatched =
    dispatch?.status === "matched" || dispatch?.status === "completed";
  const tripByRideQuery = useTripByRideQuery(
    rideId,
    Boolean(isMatched),
    pollIntervalMs,
  );
  const matchedTrip = tripByRideQuery.data;

  // Automatically initiate dispatch once when entering for a fresh `requested` ride with no dispatch yet (404 -> null).
  useEffect(() => {
    if (
      rideId &&
      ride?.status === "requested" &&
      dispatch === null &&
      !dispatchQuery.isLoading &&
      !dispatchQuery.isError &&
      !initiateDispatchMutation.isPending &&
      autoInitiatedForRideRef.current !== rideId
    ) {
      autoInitiatedForRideRef.current = rideId;
      initiateDispatchMutation.mutate(
        { rideId },
        {
          onError: (err) => {
            setActionError(
              extractApiErrorMessage(
                err,
                "Unable to initiate driver dispatch."
              )
            );
          },
        }
      );
    }
  }, [
    rideId,
    ride?.status,
    dispatch,
    dispatchQuery.isLoading,
    dispatchQuery.isError,
    initiateDispatchMutation,
  ]);

  const handleRetryDispatch = async () => {
    if (!rideId || initiateDispatchMutation.isPending) {
      return;
    }
    setActionError(null);
    try {
      await initiateDispatchMutation.mutateAsync({ rideId });
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to restart driver search.")
      );
    }
  };

  const handleCancelRide = async () => {
    if (!rideId || cancelRideMutation.isPending) {
      return;
    }
    setActionError(null);
    try {
      await cancelRideMutation.mutateAsync({
        rideId,
        payload: { cancellation_reason: "Cancelled by passenger while waiting" },
      });
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to cancel ride request.")
      );
    }
  };

  if (rideQuery.isLoading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading ride dispatch status"
        className="flex flex-col gap-gutter-lg"
      >
        <div className="h-8 w-64 animate-pulse rounded bg-surface-subtle" />
        <div className="h-64 w-full animate-pulse rounded-md border border-border bg-surface" />
      </div>
    );
  }

  if (rideQuery.isError || !ride) {
    return (
      <div className="flex flex-col gap-gutter-md">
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
                Could not load ride request
              </p>
              <p className="text-body-sm text-danger-on-container">
                {extractApiErrorMessage(
                  rideQuery.error,
                  "Ride request was not found or is unavailable."
                )}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                void rideQuery.refetch();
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
      </div>
    );
  }

  const isSearching = dispatch?.status === "searching";
  const isNoDrivers = dispatch?.status === "no_drivers_found";
  const canCancelRide = ride.status === "requested";
  const canRetryDispatch =
    ride.status === "requested" &&
    (dispatch === null ||
      dispatch?.status === "no_drivers_found" ||
      dispatch?.status === "expired");

  return (
    <div className="flex flex-col gap-gutter-lg">
      <div>
        <Link
          to="/passenger"
          className="inline-flex items-center gap-1.5 text-label-sm text-secondary-text hover:text-foreground"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden="true" />
          <span>Back to Dashboard</span>
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-headline-lg text-foreground">
            Finding a Driver
          </h1>
          <StatusBadge status={dispatch?.status ?? ride.status} />
        </div>
        <p className="mt-1 font-mono text-mono-sm text-secondary-text">
          RIDE {ride.id}
        </p>
      </div>

      <div className="grid grid-cols-1 gap-gutter-lg lg:grid-cols-12">
        <div className="flex flex-col gap-gutter-md lg:col-span-5">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
              <CardTitle>Dispatch Status</CardTitle>
              <StatusBadge status={dispatch?.status ?? ride.status} />
            </CardHeader>
            <CardContent className="space-y-4 pt-gutter-md">
              {actionError ? (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded bg-danger-container p-3 text-body-sm text-danger-on-container"
                >
                  <AlertCircle
                    className="mt-0.5 h-4 w-4 shrink-0"
                    aria-hidden="true"
                  />
                  <span>{actionError}</span>
                </div>
              ) : null}

              {dispatchQuery.isError ? (
                <div
                  role="alert"
                  className="flex items-center justify-between gap-2 rounded bg-danger-container p-3 text-body-sm text-danger-on-container"
                >
                  <span>
                    {extractApiErrorMessage(
                      dispatchQuery.error,
                      "Unable to refresh dispatch status."
                    )}
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      void dispatchQuery.refetch();
                    }}
                  >
                    Retry
                  </Button>
                </div>
              ) : null}

              {/* Status Banner */}
              {isSearching || initiateDispatchMutation.isPending ? (
                <div
                  role="status"
                  className="flex items-center gap-3 rounded border border-warning/30 bg-warning-container p-gutter-md text-warning-on-container"
                >
                  <Radar className="h-5 w-5 animate-pulse" aria-hidden="true" />
                  <div>
                    <p className="text-label-lg">
                      Searching for nearby eligible drivers...
                    </p>
                    <p className="text-body-sm">
                      Checking dispatch availability automatically.
                    </p>
                    {dispatch?.attempt_count != null ? (
                      <p className="mt-1 text-label-sm">
                        Dispatch attempt: {dispatch.attempt_count}
                      </p>
                    ) : null}
                    {dispatch?.offer_expires_at ? (
                      <p className="text-label-sm">
                        Offer expires at{" "}
                        {new Date(dispatch.offer_expires_at).toLocaleTimeString(
                          "en-IN"
                        )}
                      </p>
                    ) : null}
                    {dispatch?.estimated_fare_paise != null ? (
                      <p className="text-label-sm">
                        Estimated fare: ₹
                        {(dispatch.estimated_fare_paise / 100).toFixed(2)}
                      </p>
                    ) : null}
                  </div>
                </div>
              ) : null}

              {isMatched && dispatch ? (
                <div
                  role="status"
                  className="flex items-start gap-3 rounded border border-success/30 bg-success-container p-gutter-md text-success-on-container"
                >
                  <CheckCircle2
                    className="mt-0.5 h-5 w-5 shrink-0"
                    aria-hidden="true"
                  />
                  <div className="space-y-1">
                    <p className="text-label-lg">Driver provisionally matched</p>
                    {dispatch.driver_profile_id ? (
                      <p className="font-mono text-mono-sm">
                        Driver Profile ID: {dispatch.driver_profile_id}
                      </p>
                    ) : null}
                    {dispatch.candidate_distance !== null ? (
                      <p className="text-body-sm">
                        Candidate distance:{" "}
                        {(dispatch.candidate_distance / 1000).toFixed(2)} km
                      </p>
                    ) : null}
                    {dispatch.estimated_fare_paise != null ? (
                      <p className="text-body-sm">
                        Estimated fare: ₹
                        {(dispatch.estimated_fare_paise / 100).toFixed(2)}
                      </p>
                    ) : null}
                    {matchedTrip ? (
                      <div className="pt-2">
                        <Link
                          to={`/passenger/trips/${matchedTrip.id}`}
                          className="inline-flex h-9 items-center justify-center rounded bg-primary px-3.5 text-label-sm text-primary-foreground hover:bg-primary-hover"
                        >
                          Track Active Trip
                        </Link>
                      </div>
                    ) : (
                      <p className="text-body-sm">
                        Waiting for trip initialization...
                      </p>
                    )}
                  </div>
                </div>
              ) : null}

              {isNoDrivers ? (
                <div
                  role="status"
                  className="flex items-start gap-2.5 rounded border border-danger/30 bg-danger-container p-gutter-md text-danger-on-container"
                >
                  <AlertCircle
                    className="mt-0.5 h-5 w-5 shrink-0"
                    aria-hidden="true"
                  />
                  <div>
                    <p className="text-label-lg">No drivers found</p>
                    <p className="text-body-sm">
                      {dispatch?.notes ??
                        "No eligible drivers are currently available near your pickup location."}
                    </p>
                  </div>
                </div>
              ) : null}

              {dispatch?.status === "expired" &&
              ride.status !== "cancelled" &&
              ride.status !== "expired" ? (
                <div
                  role="status"
                  className="rounded border border-warning/30 bg-warning-container p-gutter-md text-body-sm text-warning-on-container"
                >
                  The previous driver offer expired. You can retry dispatch or
                  cancel your ride request.
                </div>
              ) : null}

              {ride.status === "cancelled" || ride.status === "expired" ? (
                <div
                  role="status"
                  className="rounded border border-border bg-surface-subtle p-gutter-md text-body-sm text-surface-on-subtle"
                >
                  This ride request is <strong>{ride.status}</strong>.
                  {ride.cancellation_reason
                    ? ` Reason: ${ride.cancellation_reason}`
                    : ""}
                </div>
              ) : null}

              {/* Route Summary */}
              <div className="space-y-2 rounded border border-border bg-surface-subtle/50 p-3 text-body-sm">
                <div>
                  <span className="text-label-sm text-secondary-text">
                    Pickup
                  </span>
                  <p className="text-foreground">{ride.pickup_address}</p>
                </div>
                <div>
                  <span className="text-label-sm text-secondary-text">
                    Destination
                  </span>
                  <p className="text-foreground">{ride.dropoff_address}</p>
                </div>
                <div className="flex items-center justify-between pt-1 text-secondary-text">
                  <span>Ride type: {ride.ride_type}</span>
                  <span>Passengers: {ride.passenger_count}</span>
                </div>
              </div>

              {/* Actions */}
              <div className="flex flex-col gap-2 sm:flex-row">
                {canRetryDispatch ? (
                  <Button
                    type="button"
                    disabled={initiateDispatchMutation.isPending}
                    onClick={() => {
                      void handleRetryDispatch();
                    }}
                    className="flex-1"
                  >
                    {initiateDispatchMutation.isPending ? (
                      <>
                        <Loader2
                          className="h-4 w-4 animate-spin"
                          aria-hidden="true"
                        />
                        <span>Searching...</span>
                      </>
                    ) : (
                      <span>
                        {dispatch === null
                          ? "Start Driver Search"
                          : "Retry Driver Search"}
                      </span>
                    )}
                  </Button>
                ) : null}

                {canCancelRide ? (
                  <Button
                    type="button"
                    variant="danger"
                    disabled={cancelRideMutation.isPending}
                    onClick={() => {
                      void handleCancelRide();
                    }}
                    className="flex-1"
                  >
                    {cancelRideMutation.isPending
                      ? "Cancelling..."
                      : "Cancel Ride Request"}
                  </Button>
                ) : null}

                {ride.status !== "requested" ? (
                  <Link
                    to="/passenger/book"
                    className="inline-flex h-10 flex-1 items-center justify-center rounded bg-primary px-4 text-label-lg text-primary-foreground hover:bg-primary-hover"
                  >
                    Book Another Ride
                  </Link>
                ) : null}
              </div>
            </CardContent>
          </Card>
        </div>

        <div className="lg:col-span-7">
          <CoordinatePickerMap
            pickupLat={ride.pickup_latitude}
            pickupLng={ride.pickup_longitude}
            dropoffLat={ride.dropoff_latitude}
            dropoffLng={ride.dropoff_longitude}
            interactive={false}
            caption="Requested Ride Route"
          />
        </div>
      </div>
    </div>
  );
}
