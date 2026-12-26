import { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Search, Users } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminPassengersListQuery } from "@/hooks/admin/useAdminPassengers";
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

export function AdminPassengersPage() {
  const [searchInput, setSearchInput] = useState("");
  const [submittedSearch, setSubmittedSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | "suspended">(
    "all",
  );
  const [profileFilter, setProfileFilter] = useState<"all" | "yes" | "no">(
    "all",
  );
  const [offset, setOffset] = useState(0);

  const passengersQuery = useAdminPassengersListQuery({
    q: submittedSearch || undefined,
    is_active:
      statusFilter === "all"
        ? undefined
        : statusFilter === "active",
    has_profile:
      profileFilter === "all"
        ? undefined
        : profileFilter === "yes",
    limit: PAGE_SIZE,
    offset,
  });

  const passengers = passengersQuery.data?.items ?? [];
  const totalPassengers = passengersQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + passengers.length < totalPassengers;

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setSubmittedSearch(searchInput.trim());
    setOffset(0);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-foreground">
            Passenger Management
          </h1>
          <p className="text-body-sm text-secondary-text">
            Search passenger accounts, inspect operational ride counts, and
            manage account suspension or reactivation.
          </p>
        </div>
        <Badge variant="neutral" className="tabular-nums">
          Total: {totalPassengers}
        </Badge>
      </div>

      {/* Search & Filters */}
      <Card>
        <CardContent className="pt-6">
          <form
            onSubmit={handleSearchSubmit}
            className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
          >
            <div className="relative lg:col-span-2">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-secondary-text"
                aria-hidden={true}
              />
              <input
                type="text"
                aria-label="Search passengers"
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search by email, name, or phone..."
                className="flex h-10 w-full rounded border border-border bg-surface pl-9 pr-3 text-body-sm text-foreground"
              />
            </div>

            <select
              aria-label="Account Status Filter"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(
                  e.target.value as "all" | "active" | "suspended",
                );
                setOffset(0);
              }}
              className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
            >
              <option value="all">All Account Statuses</option>
              <option value="active">Active</option>
              <option value="suspended">Suspended</option>
            </select>

            <div className="flex gap-2">
              <select
                aria-label="Profile Availability Filter"
                value={profileFilter}
                onChange={(e) => {
                  setProfileFilter(e.target.value as "all" | "yes" | "no");
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="all">All Profiles</option>
                <option value="yes">Profile Created</option>
                <option value="no">No Profile</option>
              </select>
              <Button type="submit">Search</Button>
            </div>
          </form>
        </CardContent>
      </Card>

      {/* Directory Table */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Users className="h-5 w-5 text-primary" aria-hidden={true} />
            Passenger Directory
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {passengersQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading passenger directory...
            </p>
          ) : passengersQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
                <span>
                  {extractApiErrorMessage(
                    passengersQuery.error,
                    "Unable to load passengers.",
                  )}
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => void passengersQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : passengers.length === 0 && offset === 0 ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              No passenger accounts match the selected filters.
            </p>
          ) : (
            <>
              {passengers.length === 0 ? (
                <p className="py-8 text-center text-body-sm text-secondary-text">
                  No more passengers on this page. Use Previous to return.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-body-sm">
                    <thead>
                      <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                        <th className="py-3 pr-4 font-semibold">Passenger</th>
                        <th className="py-3 pr-4 font-semibold">Phone</th>
                        <th className="py-3 pr-4 font-semibold">Status</th>
                        <th className="py-3 pr-4 font-semibold">Profile</th>
                        <th className="py-3 pr-4 text-right font-semibold">
                          Rides
                        </th>
                        <th className="py-3 pr-4 font-semibold">Joined</th>
                        <th className="py-3 text-right font-semibold">
                          Action
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {passengers.map((pax) => (
                        <tr key={pax.user_id}>
                          <td className="py-3 pr-4">
                            <div className="font-medium text-foreground">
                              {pax.profile_full_name ??
                                pax.user_full_name ??
                                "Unnamed Passenger"}
                            </div>
                            <div className="text-xs text-secondary-text">
                              {pax.email}
                            </div>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 font-mono text-xs text-secondary-text">
                            {pax.phone_number ?? "—"}
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <Badge
                              variant={pax.is_active ? "success" : "danger"}
                            >
                              {pax.is_active ? "Active" : "Suspended"}
                            </Badge>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <Badge
                              variant={pax.has_profile ? "primary" : "neutral"}
                            >
                              {pax.has_profile ? "Complete" : "Missing"}
                            </Badge>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-right tabular-nums text-foreground">
                            {pax.ride_count}
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text">
                            {formatDateTime(pax.created_at)}
                          </td>
                          <td className="whitespace-nowrap py-3 text-right">
                            <Link
                              to={`/admin/passengers/${pax.user_id}`}
                              className="inline-flex h-8 items-center justify-center rounded border border-border bg-surface px-3 text-xs font-medium text-foreground hover:bg-surface-subtle"
                            >
                              Inspect
                            </Link>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <div className="flex items-center justify-between border-t border-border pt-4">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasPrev || passengersQuery.isFetching}
                  onClick={() =>
                    setOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                  }
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                  Previous
                </Button>
                <span className="text-xs text-secondary-text">
                  Showing {passengers.length} of {totalPassengers}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasNext || passengersQuery.isFetching}
                  onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                >
                  Next
                  <ArrowRight className="h-4 w-4" aria-hidden={true} />
                </Button>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
