import { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Navigation } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useDriverProfileQuery } from "@/hooks/driver";
import { useDriverTripsQuery } from "@/hooks/driver/useDriverTrips";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type { DriverTripStatus } from "@/types/driver";

const PAGE_SIZE = 20;

const STATUS_OPTIONS: Array<{ value: "" | DriverTripStatus; label: string }> = [
  { value: "", label: "All statuses" },
  { value: "created", label: "Created" },
  { value: "accepted", label: "Accepted" },
  { value: "in_progress", label: "In Progress" },
  { value: "completed", label: "Completed" },
  { value: "cancelled", label: "Cancelled" },
];

function statusBadgeVariant(
  status: DriverTripStatus,
): "success" | "warning" | "danger" | "neutral" | "primary" {
  switch (status) {
    case "completed":
      return "success";
    case "in_progress":
    case "accepted":
      return "primary";
    case "cancelled":
      return "danger";
    default:
      return "neutral";
  }
}

function formatDateTime(iso: string | null | undefined): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function DriverTripHistoryPage() {
  const [offset, setOffset] = useState(0);
  const [statusFilter, setStatusFilter] = useState<"" | DriverTripStatus>("");
  const { data: profile, isLoading: profileLoading } = useDriverProfileQuery();
  const tripsQuery = useDriverTripsQuery(
    {
      limit: PAGE_SIZE,
      offset,
      ...(statusFilter ? { status: statusFilter } : {}),
    },
    Boolean(profile),
  );

  const items = tripsQuery.data?.items ?? [];
  const total = tripsQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + items.length < total;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-slate-900">
            Trip History
          </h1>
          <p className="text-sm text-slate-500">
            All trips assigned to you with route, passenger, status, and fare details.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-sm text-slate-700">
            <span>Status:</span>
            <select
              aria-label="Filter trips by status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as "" | DriverTripStatus);
                setOffset(0);
              }}
              className="h-10 rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-900"
            >
              {STATUS_OPTIONS.map((opt) => (
                <option key={opt.value || "all"} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <Link
            to="/driver/earnings"
            className="inline-flex h-10 items-center justify-center rounded-xl border border-slate-200 bg-white px-4 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            View Earnings Summary
          </Link>
        </div>
      </div>

      {profileLoading || tripsQuery.isLoading ? (
        <Card>
          <CardContent className="py-12 text-center text-sm text-slate-500">
            Loading trip history...
          </CardContent>
        </Card>
      ) : tripsQuery.isError ? (
        <Card>
          <CardContent className="py-8">
            <div
              role="alert"
              className="flex flex-col items-start justify-between gap-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 sm:flex-row sm:items-center"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  {extractApiErrorMessage(
                    tripsQuery.error,
                    "Unable to load trip history right now.",
                  )}
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => {
                  void tripsQuery.refetch();
                }}
              >
                Retry
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : items.length === 0 ? (
        <Card>
          <CardContent className="space-y-4 py-12 text-center">
            <Navigation
              className="mx-auto h-10 w-10 text-slate-300"
              aria-hidden="true"
            />
            <p className="text-base font-medium text-slate-900">
              {offset > 0 ? "No more trips on this page" : "No trips found"}
            </p>
            <p className="text-sm text-slate-500">
              {statusFilter
                ? "Try clearing the status filter to view all trips."
                : "Accepted, active, completed, and cancelled trips will appear here."}
            </p>
            {offset > 0 ? (
              <div className="flex justify-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                  <span>Previous</span>
                </Button>
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-2">
            <CardTitle>Trips ({total})</CardTitle>
            <span className="text-sm text-slate-500">
              Showing {offset + 1}–{offset + items.length} of {total}
            </span>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="divide-y divide-slate-100">
              {items.map((trip) => {
                const displayFare =
                  trip.final_fare_paise ?? trip.estimated_fare_paise;
                return (
                  <div
                    key={trip.id}
                    className="flex flex-col justify-between gap-3 py-4 first:pt-0 last:pb-0 sm:flex-row sm:items-center"
                  >
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={statusBadgeVariant(trip.status)}>
                          {trip.status}
                        </Badge>
                        {trip.ride_type ? (
                          <span className="text-xs font-medium uppercase text-slate-500">
                            {trip.ride_type}
                          </span>
                        ) : null}
                        <span className="font-mono text-xs text-slate-500">
                          {trip.id}
                        </span>
                      </div>
                      <p className="text-sm font-medium text-slate-900">
                        {trip.pickup_address ?? "Pickup"} →{" "}
                        {trip.dropoff_address ?? "Dropoff"}
                      </p>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
                        {trip.passenger_name ? (
                          <span>Passenger: {trip.passenger_name}</span>
                        ) : null}
                        <span>Created: {formatDateTime(trip.created_at)}</span>
                        {trip.completed_at ? (
                          <span>
                            Completed: {formatDateTime(trip.completed_at)}
                          </span>
                        ) : null}
                      </div>
                    </div>

                    <div className="flex items-center gap-3 self-end sm:self-center">
                      {displayFare != null ? (
                        <span className="text-base font-semibold text-slate-900">
                          {formatInrFromPaise(displayFare)}
                        </span>
                      ) : null}
                      <Link
                        to={`/driver/trips/${trip.id}`}
                        className="inline-flex h-9 items-center justify-center rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-700 hover:bg-slate-50"
                      >
                        View Trip
                      </Link>
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="flex items-center justify-between border-t border-slate-100 pt-4">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={!hasPrev}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              >
                <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                <span>Previous</span>
              </Button>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={!hasNext}
                onClick={() => setOffset(offset + PAGE_SIZE)}
              >
                <span>Next</span>
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
