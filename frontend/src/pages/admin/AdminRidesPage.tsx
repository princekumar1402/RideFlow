import { useState } from "react";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminRidesListQuery,
  useAdminTripFareQuery,
  useAdminTripLookupQuery,
  useAdminTripsListQuery,
} from "@/hooks/admin/useAdminOperations";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";

const PAGE_SIZE = 20;
const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type TripLookupMode = "trip_id" | "ride_id";
type AdminRidesTab = "rides" | "trips" | "lookup";

function getTripStatusVariant(status: string) {
  switch (status) {
    case "completed":
      return "success";
    case "accepted":
    case "in_progress":
    case "started":
      return "primary";
    case "cancelled":
    case "expired":
      return "danger";
    case "requested":
      return "warning";
    default:
      return "neutral";
  }
}

function formatDateTime(value: string | null): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function AdminRidesPage() {
  const [activeTab, setActiveTab] = useState<AdminRidesTab>("rides");

  // Global rides list state
  const [ridesOffset, setRidesOffset] = useState(0);
  const [rideStatus, setRideStatus] = useState("");
  const [rideType, setRideType] = useState("");
  const [rideSearchInput, setRideSearchInput] = useState("");
  const [rideSearchQuery, setRideSearchQuery] = useState("");

  // Global trips list state
  const [tripsOffset, setTripsOffset] = useState(0);
  const [tripStatus, setTripStatus] = useState("");
  const [tripSearchInput, setTripSearchInput] = useState("");
  const [tripSearchQuery, setTripSearchQuery] = useState("");

  // Direct lookup state
  const [mode, setMode] = useState<TripLookupMode>("trip_id");
  const [inputValue, setInputValue] = useState("");
  const [submittedId, setSubmittedId] = useState("");
  const [submittedMode, setSubmittedMode] = useState<TripLookupMode>("trip_id");
  const [validationError, setValidationError] = useState<string | null>(null);

  const ridesListQuery = useAdminRidesListQuery(
    {
      status: rideStatus || undefined,
      ride_type: rideType || undefined,
      q: rideSearchQuery || undefined,
      limit: PAGE_SIZE,
      offset: ridesOffset,
    },
    activeTab === "rides",
  );

  const tripsListQuery = useAdminTripsListQuery(
    {
      status: tripStatus || undefined,
      q: tripSearchQuery || undefined,
      limit: PAGE_SIZE,
      offset: tripsOffset,
    },
    activeTab === "trips",
  );

  const tripQuery = useAdminTripLookupQuery(
    submittedMode,
    submittedId,
    activeTab === "lookup" && Boolean(submittedId),
  );
  const trip = tripQuery.data;
  const fareQuery = useAdminTripFareQuery(
    trip?.id,
    activeTab === "lookup" && Boolean(trip?.id),
  );

  function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = inputValue.trim();
    if (!UUID_REGEX.test(trimmed)) {
      setValidationError(
        `Enter a valid UUID for ${mode === "trip_id" ? "Trip ID" : "Ride Request ID"}.`,
      );
      return;
    }
    setValidationError(null);
    setSubmittedMode(mode);
    setSubmittedId(trimmed);
  }

  function handleReset() {
    setInputValue("");
    setSubmittedId("");
    setValidationError(null);
  }

  function openTripInLookup(targetId: string, targetMode: TripLookupMode) {
    setMode(targetMode);
    setSubmittedMode(targetMode);
    setInputValue(targetId);
    setSubmittedId(targetId);
    setValidationError(null);
    setActiveTab("lookup");
  }

  const rideItems = ridesListQuery.data?.items ?? [];
  const totalRides = ridesListQuery.data?.total ?? 0;
  const hasPrevRides = ridesOffset > 0;
  const hasNextRides = ridesOffset + rideItems.length < totalRides;

  const tripItems = tripsListQuery.data?.items ?? [];
  const totalTrips = tripsListQuery.data?.total ?? 0;
  const hasPrevTrips = tripsOffset > 0;
  const hasNextTrips = tripsOffset + tripItems.length < totalTrips;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-h1 font-bold text-primary-text">
            Ride &amp; Trip Monitoring
          </h1>
          <p className="mt-1 text-body-sm text-secondary-text">
            Browse global ride requests and trips or inspect individual records
            and fare breakdowns by UUID.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant={activeTab === "rides" ? "default" : "secondary"}
            onClick={() => setActiveTab("rides")}
          >
            Rides List
          </Button>
          <Button
            type="button"
            size="sm"
            variant={activeTab === "trips" ? "default" : "secondary"}
            onClick={() => setActiveTab("trips")}
          >
            Trips List
          </Button>
          <Button
            type="button"
            size="sm"
            variant={activeTab === "lookup" ? "default" : "secondary"}
            onClick={() => setActiveTab("lookup")}
          >
            Direct Lookup
          </Button>
        </div>
      </div>

      {activeTab === "rides" ? (
        <Card>
          <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <CardTitle>All Ride Requests</CardTitle>
            <div className="flex flex-wrap items-center gap-2">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setRideSearchQuery(rideSearchInput.trim());
                  setRidesOffset(0);
                }}
                className="flex items-center gap-2"
              >
                <input
                  type="text"
                  aria-label="Search rides"
                  value={rideSearchInput}
                  onChange={(e) => setRideSearchInput(e.target.value)}
                  placeholder="Search address, name, or UUID"
                  className="h-9 w-52 rounded border border-border-default bg-surface-card px-2.5 text-xs text-primary-text focus:border-primary focus:outline-none"
                />
                <Button type="submit" size="sm" variant="secondary">
                  Search
                </Button>
              </form>
              <select
                aria-label="Filter rides by status"
                value={rideStatus}
                onChange={(e) => {
                  setRideStatus(e.target.value);
                  setRidesOffset(0);
                }}
                className="h-9 rounded border border-border-default bg-surface-card px-2.5 text-xs text-primary-text"
              >
                <option value="">All Statuses</option>
                <option value="requested">requested</option>
                <option value="completed">completed</option>
                <option value="cancelled">cancelled</option>
                <option value="expired">expired</option>
              </select>
              <select
                aria-label="Filter rides by type"
                value={rideType}
                onChange={(e) => {
                  setRideType(e.target.value);
                  setRidesOffset(0);
                }}
                className="h-9 rounded border border-border-default bg-surface-card px-2.5 text-xs text-primary-text"
              >
                <option value="">All Ride Types</option>
                <option value="standard">standard</option>
                <option value="premium">premium</option>
                <option value="xl">xl</option>
              </select>
            </div>
          </CardHeader>
          <CardContent>
            {ridesListQuery.isLoading ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                Loading rides...
              </p>
            ) : ridesListQuery.isError ? (
              <div className="space-y-3 py-4">
                <p role="alert" className="text-body-sm text-danger">
                  {extractApiErrorMessage(
                    ridesListQuery.error,
                    "Failed to load ride requests.",
                  )}
                </p>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => void ridesListQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : rideItems.length === 0 ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                No ride requests found for the selected filters.
              </p>
            ) : (
              <div className="space-y-4">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-border-default text-secondary-text">
                        <th className="py-2 pr-3 font-medium">Ride ID</th>
                        <th className="py-2 pr-3 font-medium">Passenger</th>
                        <th className="py-2 pr-3 font-medium">Pickup &amp; Dropoff</th>
                        <th className="py-2 pr-3 font-medium">Type</th>
                        <th className="py-2 pr-3 font-medium">Status</th>
                        <th className="py-2 pr-3 font-medium">Requested</th>
                        <th className="py-2 font-medium">Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {rideItems.map((ride) => (
                        <tr
                          key={ride.id}
                          className="border-b border-border-default/60"
                        >
                          <td className="py-2.5 pr-3 font-mono text-[11px] text-primary-text">
                            {ride.id.slice(0, 8)}...
                          </td>
                          <td className="py-2.5 pr-3 text-primary-text">
                            {ride.passenger_display_name ?? ride.passenger_id.slice(0, 8)}
                          </td>
                          <td className="py-2.5 pr-3 text-primary-text">
                            <div className="max-w-xs truncate">
                              {ride.pickup_address}
                            </div>
                            <div className="max-w-xs truncate text-secondary-text">
                              → {ride.dropoff_address}
                            </div>
                          </td>
                          <td className="py-2.5 pr-3 text-primary-text">
                            {ride.ride_type} ({ride.passenger_count})
                          </td>
                          <td className="py-2.5 pr-3">
                            <Badge variant={getTripStatusVariant(ride.status)}>
                              {ride.status}
                            </Badge>
                          </td>
                          <td className="py-2.5 pr-3 text-secondary-text">
                            {formatDateTime(ride.requested_at)}
                          </td>
                          <td className="py-2.5">
                            {ride.trip_id ? (
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                onClick={() =>
                                  openTripInLookup(ride.trip_id!, "trip_id")
                                }
                              >
                                Inspect Trip
                              </Button>
                            ) : (
                              <span className="text-secondary-text">—</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="flex items-center justify-between pt-2 text-xs text-secondary-text">
                  <span>
                    Showing {ridesOffset + 1}–{ridesOffset + rideItems.length} of{" "}
                    {totalRides}
                  </span>
                  <div className="flex gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasPrevRides}
                      onClick={() =>
                        setRidesOffset(Math.max(0, ridesOffset - PAGE_SIZE))
                      }
                    >
                      <ArrowLeft className="mr-1 h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasNextRides}
                      onClick={() => setRidesOffset(ridesOffset + PAGE_SIZE)}
                    >
                      Next
                      <ArrowRight className="ml-1 h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      ) : activeTab === "trips" ? (
        <Card>
          <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <CardTitle>All Trips</CardTitle>
            <div className="flex flex-wrap items-center gap-2">
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  setTripSearchQuery(tripSearchInput.trim());
                  setTripsOffset(0);
                }}
                className="flex items-center gap-2"
              >
                <input
                  type="text"
                  aria-label="Search trips"
                  value={tripSearchInput}
                  onChange={(e) => setTripSearchInput(e.target.value)}
                  placeholder="Search address, name, or UUID"
                  className="h-9 w-52 rounded border border-border-default bg-surface-card px-2.5 text-xs text-primary-text focus:border-primary focus:outline-none"
                />
                <Button type="submit" size="sm" variant="secondary">
                  Search
                </Button>
              </form>
              <select
                aria-label="Filter trips by status"
                value={tripStatus}
                onChange={(e) => {
                  setTripStatus(e.target.value);
                  setTripsOffset(0);
                }}
                className="h-9 rounded border border-border-default bg-surface-card px-2.5 text-xs text-primary-text"
              >
                <option value="">All Statuses</option>
                <option value="created">created</option>
                <option value="accepted">accepted</option>
                <option value="in_progress">in_progress</option>
                <option value="completed">completed</option>
                <option value="cancelled">cancelled</option>
              </select>
            </div>
          </CardHeader>
          <CardContent>
            {tripsListQuery.isLoading ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                Loading trips...
              </p>
            ) : tripsListQuery.isError ? (
              <div className="space-y-3 py-4">
                <p role="alert" className="text-body-sm text-danger">
                  {extractApiErrorMessage(
                    tripsListQuery.error,
                    "Failed to load trips.",
                  )}
                </p>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => void tripsListQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : tripItems.length === 0 ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                No trips found for the selected filters.
              </p>
            ) : (
              <div className="space-y-4">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-border-default text-secondary-text">
                        <th className="py-2 pr-3 font-medium">Trip ID</th>
                        <th className="py-2 pr-3 font-medium">Passenger</th>
                        <th className="py-2 pr-3 font-medium">Driver</th>
                        <th className="py-2 pr-3 font-medium">Route</th>
                        <th className="py-2 pr-3 font-medium">Status</th>
                        <th className="py-2 pr-3 font-medium">Fare</th>
                        <th className="py-2 pr-3 font-medium">Created</th>
                        <th className="py-2 font-medium">Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {tripItems.map((row) => (
                        <tr
                          key={row.id}
                          className="border-b border-border-default/60"
                        >
                          <td className="py-2.5 pr-3 font-mono text-[11px] text-primary-text">
                            {row.id.slice(0, 8)}...
                          </td>
                          <td className="py-2.5 pr-3 text-primary-text">
                            {row.passenger_display_name ?? row.passenger_id.slice(0, 8)}
                          </td>
                          <td className="py-2.5 pr-3 text-primary-text">
                            {row.driver_display_name ?? row.driver_profile_id.slice(0, 8)}
                          </td>
                          <td className="py-2.5 pr-3 text-primary-text">
                            <div className="max-w-xs truncate">
                              {row.pickup_address ?? "—"}
                            </div>
                            <div className="max-w-xs truncate text-secondary-text">
                              → {row.dropoff_address ?? "—"}
                            </div>
                          </td>
                          <td className="py-2.5 pr-3">
                            <Badge variant={getTripStatusVariant(row.status)}>
                              {row.status}
                            </Badge>
                          </td>
                          <td className="py-2.5 pr-3 font-medium text-primary-text">
                            {row.total_amount_paise !== null
                              ? formatInrFromPaise(row.total_amount_paise)
                              : "—"}
                          </td>
                          <td className="py-2.5 pr-3 text-secondary-text">
                            {formatDateTime(row.created_at)}
                          </td>
                          <td className="py-2.5">
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              onClick={() => openTripInLookup(row.id, "trip_id")}
                            >
                              Inspect
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <div className="flex items-center justify-between pt-2 text-xs text-secondary-text">
                  <span>
                    Showing {tripsOffset + 1}–{tripsOffset + tripItems.length} of{" "}
                    {totalTrips}
                  </span>
                  <div className="flex gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasPrevTrips}
                      onClick={() =>
                        setTripsOffset(Math.max(0, tripsOffset - PAGE_SIZE))
                      }
                    >
                      <ArrowLeft className="mr-1 h-3.5 w-3.5" />
                      Previous
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasNextTrips}
                      onClick={() => setTripsOffset(tripsOffset + PAGE_SIZE)}
                    >
                      Next
                      <ArrowRight className="ml-1 h-3.5 w-3.5" />
                    </Button>
                  </div>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      ) : (
        <div className="space-y-6">
          <Card>
            <CardContent className="pt-6">
              <div
                role="note"
                className="rounded-lg border border-border-default bg-surface-muted p-4 text-body-sm text-secondary-text"
              >
                <p className="font-semibold text-primary-text">
                  Backend Scope Notice
                </p>
                <p className="mt-1">
                  Live map fleet filtering and pickup or dropoff street addresses
                  are not exposed by the{" "}
                  <code className="rounded bg-surface-card px-1.5 py-0.5 font-mono text-caption text-primary-text">
                    TripRead
                  </code>{" "}
                  detail schema. Use the Rides List or Trips List tabs to browse
                  global records, or look up a specific Trip ID or Ride Request
                  ID below.
                </p>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Lookup Trip Record</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleSubmit} className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-3">
                  <div>
                    <label
                      htmlFor="trip-lookup-mode"
                      className="mb-1.5 block text-body-sm font-medium text-primary-text"
                    >
                      Lookup By
                    </label>
                    <select
                      id="trip-lookup-mode"
                      value={mode}
                      onChange={(e) => {
                        setMode(e.target.value as TripLookupMode);
                        setValidationError(null);
                      }}
                      className="w-full rounded-lg border border-border-default bg-surface-card px-3 py-2 text-body-sm text-primary-text focus:border-primary focus:outline-none"
                    >
                      <option value="trip_id">Trip ID</option>
                      <option value="ride_id">Ride Request ID</option>
                    </select>
                  </div>

                  <div className="sm:col-span-2">
                    <label
                      htmlFor="trip-lookup-id"
                      className="mb-1.5 block text-body-sm font-medium text-primary-text"
                    >
                      {mode === "trip_id" ? "Trip UUID" : "Ride Request UUID"}
                    </label>
                    <input
                      id="trip-lookup-id"
                      type="text"
                      value={inputValue}
                      onChange={(e) => setInputValue(e.target.value)}
                      placeholder="e.g. 550e8400-e29b-41d4-a716-446655440000"
                      className="w-full rounded-lg border border-border-default bg-surface-card px-3 py-2 font-mono text-body-sm text-primary-text focus:border-primary focus:outline-none"
                    />
                  </div>
                </div>

                {validationError && (
                  <p role="alert" className="text-body-sm text-danger">
                    {validationError}
                  </p>
                )}

                <div className="flex flex-wrap gap-3">
                  <Button type="submit" disabled={tripQuery.isFetching}>
                    {tripQuery.isFetching ? "Looking up..." : "Lookup Trip"}
                  </Button>
                  {submittedId && (
                    <Button type="button" variant="secondary" onClick={handleReset}>
                      Clear
                    </Button>
                  )}
                </div>
              </form>
            </CardContent>
          </Card>

          {!submittedId && (
            <Card>
              <CardContent className="py-10 text-center text-body-sm text-secondary-text">
                Enter a Trip UUID or Ride Request UUID above to inspect trip details
                and fare breakdown.
              </CardContent>
            </Card>
          )}

          {submittedId && tripQuery.isLoading && (
            <Card>
              <CardContent className="py-10 text-center text-body-sm text-secondary-text">
                Loading trip record...
              </CardContent>
            </Card>
          )}

          {submittedId && tripQuery.isError && (
            <Card>
              <CardContent className="space-y-3 py-6">
                <p role="alert" className="text-body-sm text-danger">
                  {extractApiErrorMessage(
                    tripQuery.error,
                    "Failed to load trip record.",
                  )}
                </p>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void tripQuery.refetch()}
                >
                  Retry
                </Button>
              </CardContent>
            </Card>
          )}

          {trip && (
            <div className="space-y-6">
              <Card>
                <CardHeader className="flex flex-row items-center justify-between gap-4">
                  <CardTitle>Trip Details</CardTitle>
                  <Badge variant={getTripStatusVariant(trip.status)}>
                    {trip.status}
                  </Badge>
                </CardHeader>
                <CardContent>
                  <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Trip ID
                      </dt>
                      <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                        {trip.id}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Ride Request ID
                      </dt>
                      <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                        {trip.ride_request_id}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Dispatch ID
                      </dt>
                      <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                        {trip.dispatch_id}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Passenger ID
                      </dt>
                      <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                        {trip.passenger_id}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Driver Profile ID
                      </dt>
                      <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                        {trip.driver_profile_id}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Accepted At
                      </dt>
                      <dd className="mt-1 text-body-sm text-primary-text">
                        {formatDateTime(trip.accepted_at)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Started At
                      </dt>
                      <dd className="mt-1 text-body-sm text-primary-text">
                        {formatDateTime(trip.started_at)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Completed At
                      </dt>
                      <dd className="mt-1 text-body-sm text-primary-text">
                        {formatDateTime(trip.completed_at)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption font-medium text-secondary-text">
                        Cancelled At
                      </dt>
                      <dd className="mt-1 text-body-sm text-primary-text">
                        {formatDateTime(trip.cancelled_at)}
                      </dd>
                    </div>
                    <div className="sm:col-span-2 lg:col-span-3">
                      <dt className="text-caption font-medium text-secondary-text">
                        Cancellation Reason
                      </dt>
                      <dd className="mt-1 text-body-sm text-primary-text">
                        {trip.cancellation_reason ?? "—"}
                      </dd>
                    </div>
                  </dl>
                </CardContent>
              </Card>

              <Card>
                <CardHeader>
                  <CardTitle>Trip Fare Breakdown</CardTitle>
                </CardHeader>
                <CardContent>
                  {fareQuery.isLoading && (
                    <p className="text-body-sm text-secondary-text">
                      Loading fare breakdown...
                    </p>
                  )}
                  {fareQuery.isError && (
                    <p className="text-body-sm text-secondary-text">
                      {extractApiErrorMessage(
                        fareQuery.error,
                        "Fare breakdown is not available for this trip yet.",
                      )}
                    </p>
                  )}
                  {fareQuery.data && (
                    <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Total Amount
                        </dt>
                        <dd className="mt-1 text-h3 font-semibold text-primary-text">
                          {formatInrFromPaise(fareQuery.data.total_amount_paise)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Base Fare
                        </dt>
                        <dd className="mt-1 text-body-sm text-primary-text">
                          {formatInrFromPaise(fareQuery.data.base_fare_paise)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Distance Fare
                        </dt>
                        <dd className="mt-1 text-body-sm text-primary-text">
                          {formatInrFromPaise(fareQuery.data.distance_fare_paise)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Time Fare
                        </dt>
                        <dd className="mt-1 text-body-sm text-primary-text">
                          {formatInrFromPaise(fareQuery.data.time_fare_paise)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Platform Fee
                        </dt>
                        <dd className="mt-1 text-body-sm text-primary-text">
                          {formatInrFromPaise(fareQuery.data.platform_fee_paise)}
                        </dd>
                      </div>
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Ride Type &amp; Surge
                        </dt>
                        <dd className="mt-1 text-body-sm text-primary-text">
                          {fareQuery.data.ride_type} ({fareQuery.data.surge_multiplier}x)
                        </dd>
                      </div>
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Distance / Duration
                        </dt>
                        <dd className="mt-1 text-body-sm text-primary-text">
                          {(fareQuery.data.actual_distance_meters / 1000).toFixed(2)} km /{" "}
                          {Math.round(fareQuery.data.actual_duration_seconds / 60)} min
                        </dd>
                      </div>
                      <div>
                        <dt className="text-caption font-medium text-secondary-text">
                          Finalized At
                        </dt>
                        <dd className="mt-1 text-body-sm text-primary-text">
                          {formatDateTime(fareQuery.data.finalized_at)}
                        </dd>
                      </div>
                    </dl>
                  )}
                </CardContent>
              </Card>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
