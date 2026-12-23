import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminTripFareQuery,
  useAdminTripLookupQuery,
} from "@/hooks/admin/useAdminOperations";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type TripLookupMode = "trip_id" | "ride_id";

function getTripStatusVariant(status: string) {
  switch (status) {
    case "completed":
      return "success";
    case "accepted":
    case "in_progress":
    case "started":
      return "primary";
    case "cancelled":
      return "danger";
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
  const [mode, setMode] = useState<TripLookupMode>("trip_id");
  const [inputValue, setInputValue] = useState("");
  const [submittedId, setSubmittedId] = useState("");
  const [submittedMode, setSubmittedMode] = useState<TripLookupMode>("trip_id");
  const [validationError, setValidationError] = useState<string | null>(null);

  const tripQuery = useAdminTripLookupQuery(
    submittedMode,
    submittedId,
    Boolean(submittedId),
  );
  const trip = tripQuery.data;
  const fareQuery = useAdminTripFareQuery(trip?.id, Boolean(trip?.id));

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

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-h1 font-bold text-primary-text">
            Ride &amp; Trip Monitoring
          </h1>
          <p className="mt-1 text-body-sm text-secondary-text">
            Inspect individual trip records and finalized fare breakdowns by Trip
            ID or Ride Request ID.
          </p>
        </div>
        <Badge variant="neutral">Read-Only Lookup</Badge>
      </div>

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
              Global ride/trip listing, live map fleet filtering, and pickup or
              dropoff street addresses are not exposed by the current{" "}
              <code className="rounded bg-surface-card px-1.5 py-0.5 font-mono text-caption text-primary-text">
                TripRead
              </code>{" "}
              schema or admin APIs. This screen provides read-only lookup for a
              specific Trip ID or Ride Request ID.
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
  );
}
