import { useEffect, useState } from "react";
import { AlertCircle, ArrowRight, RotateCcw, Search } from "lucide-react";
import { Link } from "react-router-dom";
import { StatusBadge } from "@/components/passenger/StatusBadge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCancelRideMutation,
  useRideRequestsQuery,
} from "@/hooks/passenger";
import { cn } from "@/lib/utils";
import { extractApiErrorMessage } from "@/lib/validation";
import type { RideRequestStatus, RideType } from "@/types/passenger";

const PAGE_LIMIT = 10;
const SEARCH_DEBOUNCE_MS = 300;

const STATUS_TABS: ReadonlyArray<{
  label: string;
  value: RideRequestStatus | "all";
}> = [
  { label: "All", value: "all" },
  { label: "Requested", value: "requested" },
  { label: "Completed", value: "completed" },
  { label: "Cancelled", value: "cancelled" },
  { label: "Expired", value: "expired" },
];

function formatDateTime(iso: string): string {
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

export function RideHistoryPage() {
  const [statusFilter, setStatusFilter] = useState<RideRequestStatus | "all">(
    "all"
  );
  const [rideTypeFilter, setRideTypeFilter] = useState<RideType | "all">(
    "all"
  );
  const [createdFrom, setCreatedFrom] = useState("");
  const [createdTo, setCreatedTo] = useState("");
  const [offset, setOffset] = useState(0);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");

  useEffect(() => {
    const trimmed = searchInput.trim();
    if (trimmed === debouncedQ) {
      return;
    }
    const timer = setTimeout(() => {
      setDebouncedQ(trimmed);
      setOffset(0);
    }, SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(timer);
  }, [debouncedQ, searchInput]);

  const dateRangeInvalid =
    Boolean(createdFrom) &&
    Boolean(createdTo) &&
    createdFrom > createdTo;

  const ridesQuery = useRideRequestsQuery(
    {
      status: statusFilter === "all" ? undefined : statusFilter,
      q: debouncedQ || undefined,
      ride_type: rideTypeFilter === "all" ? undefined : rideTypeFilter,
      created_from: createdFrom ? `${createdFrom}T00:00:00Z` : undefined,
      created_to: createdTo ? `${createdTo}T23:59:59.999Z` : undefined,
      limit: PAGE_LIMIT,
      offset,
    },
    !dateRangeInvalid
  );

  const cancelRideMutation = useCancelRideMutation();

  const items = ridesQuery.data?.items ?? [];
  const total = ridesQuery.data?.total ?? 0;

  const hasActiveFilters =
    statusFilter !== "all" ||
    rideTypeFilter !== "all" ||
    Boolean(searchInput.trim()) ||
    Boolean(createdFrom) ||
    Boolean(createdTo);

  const handleStatusChange = (next: RideRequestStatus | "all") => {
    setStatusFilter(next);
    setOffset(0);
  };

  const handleClearFilters = () => {
    setStatusFilter("all");
    setRideTypeFilter("all");
    setCreatedFrom("");
    setCreatedTo("");
    setSearchInput("");
    setDebouncedQ("");
    setOffset(0);
  };

  const hasPrevious = offset > 0;
  const hasNext = offset + items.length < total;

  return (
    <div className="flex flex-col gap-gutter-lg">
      <div className="flex flex-col justify-between gap-gutter-md sm:flex-row sm:items-center">
        <div>
          <h1 className="text-headline-lg text-foreground">Ride Requests</h1>
          <p className="text-body-md text-secondary-text">
            Paginated ride request history from{" "}
            <span className="font-mono text-mono-sm">GET /api/v1/rides</span>.
          </p>
        </div>
        <Link
          to="/passenger/book"
          className="inline-flex h-10 items-center justify-center gap-2 rounded bg-primary px-4 text-label-lg text-primary-foreground transition-colors duration-state hover:bg-primary-hover"
        >
          <span>Book New Ride</span>
          <ArrowRight className="h-4 w-4" aria-hidden="true" />
        </Link>
      </div>

      {/* Filter & Search Bar */}
      <Card>
        <CardContent className="flex flex-col gap-gutter-md p-gutter-md">
          <div className="flex flex-col justify-between gap-gutter-md md:flex-row md:items-center">
            <div
              className="flex flex-wrap items-center gap-1.5"
              role="group"
              aria-label="Filter rides by status"
            >
              {STATUS_TABS.map((tab) => (
                <button
                  key={tab.value}
                  type="button"
                  aria-pressed={statusFilter === tab.value}
                  onClick={() => handleStatusChange(tab.value)}
                  className={cn(
                    "rounded-full px-3 py-1.5 text-label-sm transition-colors duration-state",
                    statusFilter === tab.value
                      ? "bg-primary text-primary-foreground"
                      : "border border-border bg-surface text-surface-on-subtle hover:bg-surface-subtle"
                  )}
                >
                  {tab.label}
                </button>
              ))}
            </div>

            <div className="relative w-full md:w-72">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-secondary-text"
                aria-hidden="true"
              />
              <input
                type="search"
                aria-label="Search rides by pickup or drop-off address"
                placeholder="Search pickup or drop-off..."
                maxLength={100}
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                className="w-full rounded border border-border bg-surface py-2 pl-9 pr-3 text-body-sm text-foreground placeholder:text-secondary-text focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary-container"
              />
            </div>
          </div>

          <div className="flex flex-wrap items-end gap-3 border-t border-border pt-3">
            <div className="flex flex-col gap-1">
              <label
                htmlFor="ride-history-type-filter"
                className="text-label-sm text-secondary-text"
              >
                Ride Type
              </label>
              <select
                id="ride-history-type-filter"
                aria-label="Filter by ride type"
                value={rideTypeFilter}
                onChange={(e) => {
                  setRideTypeFilter(e.target.value as RideType | "all");
                  setOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary-container"
              >
                <option value="all">All Types</option>
                <option value="standard">Standard</option>
                <option value="premium">Premium</option>
                <option value="xl">XL</option>
              </select>
            </div>

            <div className="flex flex-col gap-1">
              <label
                htmlFor="ride-history-from-date"
                className="text-label-sm text-secondary-text"
              >
                From Date
              </label>
              <input
                id="ride-history-from-date"
                type="date"
                aria-label="Filter from date"
                value={createdFrom}
                onChange={(e) => {
                  setCreatedFrom(e.target.value);
                  setOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary-container"
              />
            </div>

            <div className="flex flex-col gap-1">
              <label
                htmlFor="ride-history-to-date"
                className="text-label-sm text-secondary-text"
              >
                To Date
              </label>
              <input
                id="ride-history-to-date"
                type="date"
                aria-label="Filter to date"
                value={createdTo}
                onChange={(e) => {
                  setCreatedTo(e.target.value);
                  setOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary-container"
              />
            </div>

            {hasActiveFilters ? (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={handleClearFilters}
                className="h-9"
              >
                <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
                <span>Clear Filters</span>
              </Button>
            ) : null}
          </div>

          {dateRangeInvalid ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>From Date cannot be after To Date.</span>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {cancelRideMutation.isError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-md border border-danger/20 bg-danger-container p-gutter-md text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>
            {extractApiErrorMessage(
              cancelRideMutation.error,
              "Unable to cancel ride request."
            )}
          </span>
        </div>
      ) : null}

      {/* Table Card */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
          <CardTitle>Ride History</CardTitle>
          {ridesQuery.data ? (
            <span className="text-body-sm text-secondary-text">
              {total === 0
                ? "0 rides"
                : `Showing ${offset + 1}–${offset + items.length} of ${total}`}
            </span>
          ) : null}
        </CardHeader>
        <CardContent className="pt-gutter-md">
          {ridesQuery.isLoading ? (
            <div
              aria-busy="true"
              aria-label="Loading ride history"
              className="space-y-3"
            >
              <div className="h-10 w-full animate-pulse rounded bg-surface-subtle" />
              <div className="h-10 w-full animate-pulse rounded bg-surface-subtle" />
              <div className="h-10 w-full animate-pulse rounded bg-surface-subtle" />
            </div>
          ) : ridesQuery.isError ? (
            <div
              role="alert"
              className="flex flex-col justify-between gap-3 rounded bg-danger-container p-gutter-md text-body-sm text-danger-on-container sm:flex-row sm:items-center"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  {extractApiErrorMessage(
                    ridesQuery.error,
                    "Unable to load ride requests."
                  )}
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => {
                  void ridesQuery.refetch();
                }}
              >
                Retry
              </Button>
            </div>
          ) : items.length === 0 ? (
            <div className="flex flex-col items-center gap-3 py-8 text-center">
              <p className="text-body-md text-secondary-text">
                {Boolean(searchInput.trim()) ||
                rideTypeFilter !== "all" ||
                Boolean(createdFrom) ||
                Boolean(createdTo)
                  ? "No ride requests match your search or filters."
                  : "No ride requests found for this status."}
              </p>
              {hasActiveFilters ? (
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={handleClearFilters}
                >
                  Clear Filters
                </Button>
              ) : (
                <Link
                  to="/passenger/book"
                  className="inline-flex h-9 items-center justify-center rounded border border-border bg-surface px-4 text-label-sm text-foreground hover:bg-surface-subtle"
                >
                  Book a Ride
                </Link>
              )}
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-body-sm">
                <thead>
                  <tr className="border-b border-border text-label-sm text-secondary-text">
                    <th className="py-2 pr-4 font-medium">Ride &amp; Route</th>
                    <th className="py-2 pr-4 font-medium">Type</th>
                    <th className="py-2 pr-4 font-medium">Status</th>
                    <th className="py-2 pr-4 font-medium">Created</th>
                    <th className="py-2 text-right font-medium">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {items.map((ride) => (
                    <tr key={ride.id}>
                      <td className="py-3 pr-4">
                        <div className="font-medium text-foreground">
                          {ride.pickup_address} &rarr; {ride.dropoff_address}
                        </div>
                        <div className="font-mono text-mono-sm text-secondary-text">
                          {ride.id}
                        </div>
                      </td>
                      <td className="py-3 pr-4 capitalize text-surface-on-subtle">
                        {ride.ride_type} ({ride.passenger_count})
                      </td>
                      <td className="py-3 pr-4">
                        <StatusBadge status={ride.status} />
                      </td>
                      <td className="py-3 pr-4 text-secondary-text">
                        {formatDateTime(ride.created_at)}
                      </td>
                      <td className="py-3 text-right">
                        <div className="inline-flex items-center justify-end gap-3">
                          {ride.status === "requested" ? (
                            <>
                              <Link
                                to={`/passenger/rides/${ride.id}/finding`}
                                className="text-label-sm text-primary hover:text-primary-hover"
                              >
                                Track
                              </Link>
                              <button
                                type="button"
                                disabled={cancelRideMutation.isPending}
                                onClick={() => {
                                  cancelRideMutation.mutate({
                                    rideId: ride.id,
                                    payload: {
                                      cancellation_reason:
                                        "Cancelled from ride history",
                                    },
                                  });
                                }}
                                className="text-label-sm text-danger hover:underline disabled:opacity-50"
                              >
                                Cancel
                              </button>
                            </>
                          ) : null}
                          <Link
                            to={`/passenger/rides/${ride.id}/details`}
                            className="text-label-sm text-foreground hover:text-primary"
                          >
                            View Details
                          </Link>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {/* Pagination */}
          {total > PAGE_LIMIT ? (
            <div className="mt-gutter-md flex items-center justify-between border-t border-border pt-gutter-sm">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={!hasPrevious}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))}
              >
                Previous
              </Button>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={!hasNext}
                onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
              >
                Next
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
