import { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Search, Users } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminDriversListQuery } from "@/hooks/admin";
import { useAdminAnalyticsSummaryQuery } from "@/hooks/admin/useAdminDashboard";
import { extractApiErrorMessage } from "@/lib/validation";

const PAGE_SIZE = 20;

function formatDateTime(iso: string | null): string {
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

function getApprovalVariant(
  status: string,
): "success" | "warning" | "danger" | "neutral" {
  switch (status) {
    case "approved":
      return "success";
    case "pending":
      return "warning";
    case "rejected":
    case "suspended":
      return "danger";
    default:
      return "neutral";
  }
}

function getAvailabilityVariant(
  status: string,
): "success" | "primary" | "neutral" {
  switch (status) {
    case "online":
      return "success";
    case "on_trip":
      return "primary";
    default:
      return "neutral";
  }
}

export function AdminDriversPage() {
  const [searchInput, setSearchInput] = useState("");
  const [cityFilter, setCityFilter] = useState("");
  const [approvalStatus, setApprovalStatus] = useState("");
  const [onboardingStatus, setOnboardingStatus] = useState("");
  const [availabilityStatus, setAvailabilityStatus] = useState("");
  const [offset, setOffset] = useState(0);

  const queryParams = {
    q: searchInput.trim() || undefined,
    city: cityFilter.trim() || undefined,
    approval_status: approvalStatus || undefined,
    onboarding_status: onboardingStatus || undefined,
    availability_status: availabilityStatus || undefined,
    limit: PAGE_SIZE,
    offset,
  };

  const analyticsSummaryQuery = useAdminAnalyticsSummaryQuery(24, true);
  const analyticsDrivers = analyticsSummaryQuery.data?.drivers;
  const driversQuery = useAdminDriversListQuery(queryParams, true);
  const drivers = driversQuery.data?.items ?? [];
  const total = driversQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + drivers.length < total;

  const handleClearFilters = () => {
    setSearchInput("");
    setCityFilter("");
    setApprovalStatus("");
    setOnboardingStatus("");
    setAvailabilityStatus("");
    setOffset(0);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-foreground">
            Driver Management
          </h1>
          <p className="text-body-sm text-secondary-text">
            Review driver onboarding queues, approval statuses, and operational availability.
          </p>
        </div>
        <Badge variant="neutral" className="tabular-nums">
          Total matching: {driversQuery.isLoading ? "—" : total}
        </Badge>
      </div>

      {/* Driver Summary KPI Cards (F-M15-02) */}
      {analyticsSummaryQuery.isError ? (
        <div className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container">
          <p role="alert">
            {extractApiErrorMessage(
              analyticsSummaryQuery.error,
              "Failed to load driver summary KPIs.",
            )}
          </p>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void analyticsSummaryQuery.refetch()}
          >
            Retry KPIs
          </Button>
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <Card>
            <CardHeader className="pb-2">
              <div className="text-body-sm text-secondary-text">Total Drivers</div>
              <CardTitle className="text-2xl font-bold tabular-nums">
                {analyticsSummaryQuery.isLoading
                  ? "—"
                  : (analyticsDrivers?.total_drivers ?? 0)}
              </CardTitle>
            </CardHeader>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <div className="text-body-sm text-secondary-text">
                Pending Drivers
              </div>
              <CardTitle className="text-2xl font-bold tabular-nums">
                {analyticsSummaryQuery.isLoading
                  ? "—"
                  : (analyticsDrivers?.pending_drivers ?? 0)}
              </CardTitle>
            </CardHeader>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <div className="text-body-sm text-secondary-text">
                Online Drivers
              </div>
              <CardTitle className="text-2xl font-bold tabular-nums">
                {analyticsSummaryQuery.isLoading
                  ? "—"
                  : (analyticsDrivers?.online_drivers ?? 0)}
              </CardTitle>
            </CardHeader>
          </Card>
          <Card>
            <CardHeader className="pb-2">
              <div className="text-body-sm text-secondary-text">
                On Trip Drivers
              </div>
              <CardTitle className="text-2xl font-bold tabular-nums">
                {analyticsSummaryQuery.isLoading
                  ? "—"
                  : (analyticsDrivers?.on_trip_drivers ?? 0)}
              </CardTitle>
            </CardHeader>
          </Card>
        </div>
      )}

      {/* Filters */}
      <Card>
        <CardContent className="pt-6">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
            <div>
              <label
                htmlFor="driver-search-q"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Search (Name, Email, Phone)
              </label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-secondary-text"
                  aria-hidden={true}
                />
                <input
                  id="driver-search-q"
                  type="text"
                  value={searchInput}
                  onChange={(e) => {
                    setSearchInput(e.target.value);
                    setOffset(0);
                  }}
                  placeholder="Search drivers..."
                  className="flex h-10 w-full rounded border border-border bg-surface pl-9 pr-3 text-body-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/20"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="driver-city-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                City
              </label>
              <input
                id="driver-city-filter"
                type="text"
                value={cityFilter}
                onChange={(e) => {
                  setCityFilter(e.target.value);
                  setOffset(0);
                }}
                placeholder="e.g. Bengaluru"
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/20"
              />
            </div>

            <div>
              <label
                htmlFor="driver-approval-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Approval Status
              </label>
              <select
                id="driver-approval-filter"
                value={approvalStatus}
                onChange={(e) => {
                  setApprovalStatus(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Approval States</option>
                <option value="pending">Pending Review</option>
                <option value="approved">Approved</option>
                <option value="rejected">Rejected</option>
                <option value="suspended">Suspended</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="driver-onboarding-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Onboarding Status
              </label>
              <select
                id="driver-onboarding-filter"
                value={onboardingStatus}
                onChange={(e) => {
                  setOnboardingStatus(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Onboarding</option>
                <option value="incomplete">Incomplete</option>
                <option value="submitted">Submitted</option>
                <option value="completed">Completed</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="driver-availability-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Availability
              </label>
              <select
                id="driver-availability-filter"
                value={availabilityStatus}
                onChange={(e) => {
                  setAvailabilityStatus(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Availability</option>
                <option value="online">Online</option>
                <option value="on_trip">On Trip</option>
                <option value="offline">Offline</option>
              </select>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Users className="h-5 w-5 text-primary" aria-hidden={true} />
            Driver Review Queue
          </CardTitle>
        </CardHeader>
        <CardContent>
          {driversQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading drivers...
            </p>
          ) : driversQuery.isError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
                <span>
                  {extractApiErrorMessage(
                    driversQuery.error,
                    "Unable to load driver list.",
                  )}
                </span>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void driversQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : drivers.length === 0 ? (
            <div className="py-10 text-center">
              <p className="text-base font-semibold text-foreground">
                No drivers match your filters
              </p>
              <p className="mt-1 text-body-sm text-secondary-text">
                Adjust search criteria or clear active filters to view all drivers.
              </p>
              <div className="mt-4 flex justify-center gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={handleClearFilters}
                >
                  Clear Filters
                </Button>
                {hasPrev ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setOffset((p) => Math.max(0, p - PAGE_SIZE))}
                  >
                    Previous Page
                  </Button>
                ) : null}
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-body-sm">
                  <thead>
                    <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                      <th className="py-3 pr-4 font-semibold">Driver</th>
                      <th className="py-3 pr-4 font-semibold">Contact &amp; City</th>
                      <th className="py-3 pr-4 font-semibold">Approval</th>
                      <th className="py-3 pr-4 font-semibold">Onboarding</th>
                      <th className="py-3 pr-4 font-semibold">Availability</th>
                      <th className="py-3 pr-4 font-semibold">Submitted</th>
                      <th className="py-3 text-right font-semibold">Actions</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {drivers.map((driver) => (
                      <tr key={driver.id}>
                        <td className="py-3 pr-4">
                          <div className="font-medium text-foreground">
                            {driver.full_name || "Unnamed Driver"}
                          </div>
                          <div className="font-mono text-xs text-secondary-text">
                            {driver.email}
                          </div>
                        </td>
                        <td className="py-3 pr-4 text-xs text-secondary-text">
                          <div>{driver.phone_number ?? "—"}</div>
                          <div>
                            {driver.city ?? "—"}
                            {driver.service_area ? ` · ${driver.service_area}` : ""}
                          </div>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4">
                          <Badge variant={getApprovalVariant(driver.approval_status)}>
                            {driver.approval_status}
                          </Badge>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4">
                          <Badge variant="neutral">
                            {driver.onboarding_status}
                          </Badge>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4">
                          <Badge
                            variant={getAvailabilityVariant(
                              driver.availability_status,
                            )}
                          >
                            {driver.availability_status}
                          </Badge>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text">
                          {formatDateTime(driver.submitted_at)}
                        </td>
                        <td className="whitespace-nowrap py-3 text-right">
                          <Link
                            to={`/admin/drivers/${driver.id}`}
                            className="inline-flex h-8 items-center justify-center rounded border border-border px-3 text-xs font-medium text-foreground hover:bg-surface-subtle"
                          >
                            Review
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex items-center justify-between border-t border-border pt-4">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasPrev || driversQuery.isFetching}
                  onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                  Previous
                </Button>
                <span className="text-xs text-secondary-text tabular-nums">
                  Showing {offset + 1}–{offset + drivers.length} of {total}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasNext || driversQuery.isFetching}
                  onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                >
                  Next
                  <ArrowRight className="h-4 w-4" aria-hidden={true} />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
