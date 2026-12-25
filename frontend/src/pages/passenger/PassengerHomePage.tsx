import {
  AlertCircle,
  ArrowRight,
  MapPin,
  Navigation,
  RefreshCw,
} from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { StatusBadge } from "@/components/passenger/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCancelRideMutation,
  usePassengerProfileQuery,
  useRideRequestsQuery,
} from "@/hooks/passenger";
import { useActiveRideQuery } from "@/hooks/passenger/usePassengerRides";
import { useActivePassengerTripQuery } from "@/hooks/passenger/usePassengerTrips";
import { BENGALURU_LOCATION_PRESETS } from "@/lib/passengerPresets";
import { extractApiErrorMessage } from "@/lib/validation";

function formatShortDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleDateString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

export function PassengerHomePage() {
  const { user } = useAuth();
  const navigate = useNavigate();

  const profileQuery = usePassengerProfileQuery(Boolean(user));
  const activeRidesQuery = useActiveRideQuery(Boolean(user));
  const activeTripQuery = useActivePassengerTripQuery(Boolean(user));
  const recentRidesQuery = useRideRequestsQuery(
    { limit: 5, offset: 0 },
    Boolean(user)
  );
  const cancelRideMutation = useCancelRideMutation();

  const profile = profileQuery.data;
  const activeRide = activeRidesQuery.data ?? null;
  const activeTrip = activeTripQuery.data ?? null;
  const recentRides = recentRidesQuery.data?.items ?? [];

  const displayName = profile?.full_name || user?.email || "Passenger";
  const missingPhonePrerequisite =
    profile === null || (profile !== undefined && !profile.phone_number);

  return (
    <div className="flex flex-col gap-gutter-lg">
      {/* Welcome Header */}
      <div className="flex flex-col justify-between gap-gutter-md sm:flex-row sm:items-center">
        <div>
          <span className="text-label-sm uppercase tracking-wide text-secondary-text">
            Passenger Workspace
          </span>
          <h1 className="mt-0.5 text-headline-lg text-foreground">
            Welcome, {displayName}
          </h1>
          <p className="text-body-md text-secondary-text">
            Request rides, review backend fare estimates, and track driver
            dispatch status.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Link
            to="/passenger/book"
            className="inline-flex h-10 items-center justify-center gap-2 rounded bg-primary px-4 text-label-lg text-primary-foreground transition-colors duration-state hover:bg-primary-hover"
          >
            <span>Book a Ride</span>
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </Link>
          <Link
            to="/passenger/profile"
            className="inline-flex h-10 items-center justify-center rounded border border-border bg-surface px-4 text-label-lg text-foreground transition-colors duration-state hover:bg-surface-subtle"
          >
            Manage Profile
          </Link>
        </div>
      </div>

      {/* Profile Phone Prerequisite Notice */}
      {missingPhonePrerequisite ? (
        <div
          role="status"
          className="flex flex-col justify-between gap-3 rounded-md border border-warning/30 bg-warning-container p-gutter-md sm:flex-row sm:items-center"
        >
          <span className="text-body-sm text-warning-on-container">
            Add your phone number in Passenger Profile before creating a ride
            request.
          </span>
          <Link
            to="/passenger/profile"
            className="inline-flex shrink-0 items-center justify-center rounded border border-warning/40 bg-surface px-3 py-1.5 text-label-sm text-foreground hover:bg-surface-subtle"
          >
            Complete Profile
          </Link>
        </div>
      ) : null}

      {/* Active Ride & Quick Booking Shortcuts */}
      <div className="grid grid-cols-1 gap-gutter-lg lg:grid-cols-12">
        <Card className="lg:col-span-7">
          <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
            <CardTitle>Current Ride Status</CardTitle>
            {activeRide ? (
              <StatusBadge status={activeRide.status} />
            ) : (
              <Badge variant="neutral">Idle</Badge>
            )}
          </CardHeader>
          <CardContent className="pt-gutter-md">
            {activeRidesQuery.isLoading || activeTripQuery.isLoading ? (
              <div
                aria-busy="true"
                className="h-24 animate-pulse rounded bg-surface-subtle"
              />
            ) : activeRidesQuery.isError && activeTripQuery.isError ? (
              <div
                role="alert"
                className="flex items-center justify-between gap-2 rounded bg-danger-container p-3 text-body-sm text-danger-on-container"
              >
                <span>
                  {extractApiErrorMessage(
                    activeRidesQuery.error ?? activeTripQuery.error,
                    "Unable to check active ride status."
                  )}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    void activeRidesQuery.refetch();
                    void activeTripQuery.refetch();
                  }}
                >
                  <RefreshCw className="h-4 w-4" aria-hidden="true" />
                  <span>Retry</span>
                </Button>
              </div>
            ) : activeTrip ? (
              <div className="flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-mono-sm text-secondary-text">
                    TRIP {activeTrip.id}
                  </span>
                  <StatusBadge status={activeTrip.status} />
                </div>
                <div className="grid grid-cols-1 gap-2 rounded border border-border bg-surface-subtle/50 p-3 text-body-sm sm:grid-cols-2">
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Pickup
                    </span>
                    <p className="text-foreground">
                      {activeTrip.pickup_address ?? "Pickup location"}
                    </p>
                  </div>
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Destination
                    </span>
                    <p className="text-foreground">
                      {activeTrip.dropoff_address ?? "Dropoff location"}
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    to={`/passenger/trips/${activeTrip.id}`}
                    className="inline-flex h-9 items-center justify-center gap-1.5 rounded bg-primary px-3.5 text-label-sm text-primary-foreground hover:bg-primary-hover"
                  >
                    <Navigation className="h-4 w-4" aria-hidden="true" />
                    <span>Track Active Trip</span>
                  </Link>
                </div>
              </div>
            ) : activeRide ? (
              <div className="flex flex-col gap-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-mono-sm text-secondary-text">
                    RIDE {activeRide.id}
                  </span>
                  <StatusBadge status={activeRide.trip_status ?? activeRide.dispatch_status ?? activeRide.status} />
                </div>
                <div className="grid grid-cols-1 gap-2 rounded border border-border bg-surface-subtle/50 p-3 text-body-sm sm:grid-cols-2">
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Pickup
                    </span>
                    <p className="text-foreground">{activeRide.pickup_address}</p>
                  </div>
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Destination
                    </span>
                    <p className="text-foreground">
                      {activeRide.dropoff_address}
                    </p>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    to={
                      activeRide.trip_id
                        ? `/passenger/trips/${activeRide.trip_id}`
                        : `/passenger/rides/${activeRide.id}/finding`
                    }
                    className="inline-flex h-9 items-center justify-center gap-1.5 rounded bg-primary px-3.5 text-label-sm text-primary-foreground hover:bg-primary-hover"
                  >
                    <Navigation className="h-4 w-4" aria-hidden="true" />
                    <span>
                      {activeRide.trip_id
                        ? "Track Active Trip"
                        : "View Dispatch Status"}
                    </span>
                  </Link>
                  {activeRide.status === "requested" ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="danger"
                      disabled={cancelRideMutation.isPending}
                      onClick={() => {
                        cancelRideMutation.mutate({
                          rideId: activeRide.id,
                          payload: {
                            cancellation_reason: "Cancelled from dashboard",
                          },
                        });
                      }}
                    >
                      {cancelRideMutation.isPending
                        ? "Cancelling..."
                        : "Cancel Request"}
                    </Button>
                  ) : null}
                </div>
                {cancelRideMutation.isError ? (
                  <div
                    role="alert"
                    className="flex items-start gap-2 rounded bg-danger-container p-3 text-body-sm text-danger-on-container"
                  >
                    <AlertCircle
                      className="mt-0.5 h-4 w-4 shrink-0"
                      aria-hidden="true"
                    />
                    <span>
                      {extractApiErrorMessage(
                        cancelRideMutation.error,
                        "Unable to cancel ride request."
                      )}
                    </span>
                  </div>
                ) : null}
              </div>
            ) : (
              <div className="flex flex-col items-start gap-3 py-2">
                <p className="text-body-sm text-secondary-text">
                  You have no active ride requests right now.
                </p>
                <Link
                  to="/passenger/book"
                  className="inline-flex h-9 items-center justify-center rounded border border-border bg-surface px-3.5 text-label-sm text-foreground hover:bg-surface-subtle"
                >
                  Start a New Booking
                </Link>
              </div>
            )}
          </CardContent>
        </Card>

        <Card className="lg:col-span-5">
          <CardHeader className="border-b border-border pb-3">
            <CardTitle>Quick Booking Shortcuts</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-2 pt-gutter-md">
            <p className="text-body-sm text-secondary-text">
              Jump straight to ride booking with a preset Bengaluru destination:
            </p>
            <div className="flex flex-col gap-2">
              {BENGALURU_LOCATION_PRESETS.slice(1, 4).map((preset) => (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() =>
                    navigate("/passenger/book", {
                      state: { destinationPreset: preset },
                    })
                  }
                  className="flex items-center justify-between rounded border border-border bg-surface px-3 py-2 text-left text-body-sm transition-colors duration-state hover:bg-surface-subtle"
                >
                  <span className="flex items-center gap-2 text-foreground">
                    <MapPin
                      className="h-4 w-4 text-primary"
                      aria-hidden="true"
                    />
                    <span>{preset.label}</span>
                  </span>
                  <ArrowRight
                    className="h-4 w-4 text-secondary-text"
                    aria-hidden="true"
                  />
                </button>
              ))}
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Recent Ride Requests (from GET /api/v1/rides) */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
          <CardTitle>Recent Ride Requests</CardTitle>
          {recentRidesQuery.data ? (
            <span className="text-body-sm text-secondary-text">
              Showing {recentRides.length} of {recentRidesQuery.data.total}
            </span>
          ) : null}
        </CardHeader>
        <CardContent className="pt-gutter-md">
          {recentRidesQuery.isLoading ? (
            <div
              aria-busy="true"
              className="h-32 animate-pulse rounded bg-surface-subtle"
            />
          ) : recentRidesQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-2 rounded bg-danger-container p-3 text-body-sm text-danger-on-container"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  {extractApiErrorMessage(
                    recentRidesQuery.error,
                    "Unable to load recent ride requests."
                  )}
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => {
                  void recentRidesQuery.refetch();
                }}
              >
                Retry
              </Button>
            </div>
          ) : recentRides.length === 0 ? (
            <div className="py-4 text-center">
              <p className="text-body-sm text-secondary-text">
                No ride requests yet. Book your first ride to see it here.
              </p>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-body-sm">
                <thead>
                  <tr className="border-b border-border text-label-sm text-secondary-text">
                    <th className="py-2 pr-4 font-medium">Route</th>
                    <th className="py-2 pr-4 font-medium">Type</th>
                    <th className="py-2 pr-4 font-medium">Status</th>
                    <th className="py-2 pr-4 font-medium">Created</th>
                    <th className="py-2 text-right font-medium">Action</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {recentRides.map((item) => (
                    <tr key={item.id}>
                      <td className="py-3 pr-4">
                        <div className="font-medium text-foreground">
                          {item.pickup_address} &rarr; {item.dropoff_address}
                        </div>
                        <div className="font-mono text-mono-sm text-secondary-text">
                          {item.id}
                        </div>
                      </td>
                      <td className="py-3 pr-4 capitalize text-surface-on-subtle">
                        {item.ride_type} ({item.passenger_count})
                      </td>
                      <td className="py-3 pr-4">
                        <StatusBadge status={item.status} />
                      </td>
                      <td className="py-3 pr-4 text-secondary-text">
                        {formatShortDate(item.created_at)}
                      </td>
                      <td className="py-3 text-right">
                        <Link
                          to={`/passenger/rides/${item.id}/finding`}
                          className="text-label-sm text-primary hover:text-primary-hover"
                        >
                          {item.status === "requested" ? "Track" : "View"}
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
