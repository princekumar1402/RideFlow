import { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Car, Search } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminVehiclesListQuery } from "@/hooks/admin";
import { extractApiErrorMessage } from "@/lib/validation";

const PAGE_SIZE = 20;

function getVerificationVariant(
  status: string,
): "success" | "warning" | "danger" | "neutral" {
  switch (status) {
    case "verified":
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

export function AdminVehiclesPage() {
  const [searchInput, setSearchInput] = useState("");
  const [vehicleType, setVehicleType] = useState("");
  const [verificationStatus, setVerificationStatus] = useState("");
  const [activeFilter, setActiveFilter] = useState<"" | "true" | "false">("");
  const [offset, setOffset] = useState(0);

  const queryParams = {
    q: searchInput.trim() || undefined,
    vehicle_type: vehicleType || undefined,
    verification_status: verificationStatus || undefined,
    is_active:
      activeFilter === ""
        ? undefined
        : activeFilter === "true",
    limit: PAGE_SIZE,
    offset,
  };

  const vehiclesQuery = useAdminVehiclesListQuery(queryParams, true);
  const vehicles = vehiclesQuery.data?.items ?? [];
  const total = vehiclesQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + vehicles.length < total;

  const handleClearFilters = () => {
    setSearchInput("");
    setVehicleType("");
    setVerificationStatus("");
    setActiveFilter("");
    setOffset(0);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-foreground">
            Vehicle Management
          </h1>
          <p className="text-body-sm text-secondary-text">
            Inspect fleet vehicles, verification queues, and dispatch eligibility.
          </p>
        </div>
        <Badge variant="neutral" className="tabular-nums">
          Total matching: {vehiclesQuery.isLoading ? "—" : total}
        </Badge>
      </div>

      <Card>
        <CardContent className="pt-6">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div>
              <label
                htmlFor="vehicle-search-q"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Search (Plate, VIN, Make/Model, Driver)
              </label>
              <div className="relative">
                <Search
                  className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-secondary-text"
                  aria-hidden={true}
                />
                <input
                  id="vehicle-search-q"
                  type="text"
                  value={searchInput}
                  onChange={(e) => {
                    setSearchInput(e.target.value);
                    setOffset(0);
                  }}
                  placeholder="Search vehicles..."
                  className="flex h-10 w-full rounded border border-border bg-surface pl-9 pr-3 text-body-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/20"
                />
              </div>
            </div>

            <div>
              <label
                htmlFor="vehicle-type-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Vehicle Type
              </label>
              <select
                id="vehicle-type-filter"
                value={vehicleType}
                onChange={(e) => {
                  setVehicleType(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Types</option>
                <option value="sedan">Sedan</option>
                <option value="hatchback">Hatchback</option>
                <option value="suv">SUV</option>
                <option value="van">Van</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="vehicle-verification-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Verification Status
              </label>
              <select
                id="vehicle-verification-filter"
                value={verificationStatus}
                onChange={(e) => {
                  setVerificationStatus(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Verification States</option>
                <option value="pending">Pending Verification</option>
                <option value="verified">Verified</option>
                <option value="rejected">Rejected</option>
                <option value="suspended">Suspended</option>
              </select>
            </div>

            <div>
              <label
                htmlFor="vehicle-active-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Active State
              </label>
              <select
                id="vehicle-active-filter"
                value={activeFilter}
                onChange={(e) => {
                  setActiveFilter(e.target.value as "" | "true" | "false");
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All</option>
                <option value="true">Active Only</option>
                <option value="false">Inactive Only</option>
              </select>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Car className="h-5 w-5 text-primary" aria-hidden={true} />
            Fleet Vehicles
          </CardTitle>
        </CardHeader>
        <CardContent>
          {vehiclesQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading vehicles...
            </p>
          ) : vehiclesQuery.isError ? (
            <div
              role="alert"
              className="flex flex-wrap items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
                <span>
                  {extractApiErrorMessage(
                    vehiclesQuery.error,
                    "Unable to load vehicle list.",
                  )}
                </span>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void vehiclesQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : vehicles.length === 0 ? (
            <div className="py-10 text-center">
              <p className="text-base font-semibold text-foreground">
                No vehicles match your filters
              </p>
              <p className="mt-1 text-body-sm text-secondary-text">
                Adjust your search or clear active filters to view fleet vehicles.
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
                      <th className="py-3 pr-4 font-semibold">Vehicle</th>
                      <th className="py-3 pr-4 font-semibold">Registration</th>
                      <th className="py-3 pr-4 font-semibold">Driver Profile</th>
                      <th className="py-3 pr-4 font-semibold">Verification</th>
                      <th className="py-3 pr-4 font-semibold">Dispatch</th>
                      <th className="py-3 text-right font-semibold">Action</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {vehicles.map((vehicle) => (
                      <tr key={vehicle.id}>
                        <td className="py-3 pr-4">
                          <div className="font-medium text-foreground">
                            {vehicle.make} {vehicle.model} ({vehicle.year})
                          </div>
                          <div className="text-xs text-secondary-text">
                            {vehicle.color} · {vehicle.vehicle_type} · {vehicle.seating_capacity} seats
                          </div>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4">
                          <div className="font-mono text-xs font-medium text-foreground">
                            {vehicle.registration_number}
                          </div>
                          {vehicle.vin ? (
                            <div className="font-mono text-[11px] text-secondary-text">
                              VIN: {vehicle.vin}
                            </div>
                          ) : null}
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4 text-xs">
                          <Link
                            to={`/admin/drivers/${vehicle.driver_profile_id}`}
                            className="font-mono text-primary hover:underline"
                          >
                            {vehicle.driver_profile_id.slice(0, 8)}
                          </Link>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <Badge
                              variant={getVerificationVariant(
                                vehicle.verification_status,
                              )}
                            >
                              {vehicle.verification_status}
                            </Badge>
                            {!vehicle.is_active ? (
                              <Badge variant="neutral">Inactive</Badge>
                            ) : null}
                          </div>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4">
                          <Badge
                            variant={
                              vehicle.is_eligible_for_dispatch ? "success" : "neutral"
                            }
                          >
                            {vehicle.is_eligible_for_dispatch ? "Eligible" : "Not Eligible"}
                          </Badge>
                        </td>
                        <td className="whitespace-nowrap py-3 text-right">
                          <Link
                            to={`/admin/vehicles/${vehicle.id}`}
                            className="inline-flex h-8 items-center justify-center rounded border border-border px-3 text-xs font-medium text-foreground hover:bg-surface-subtle"
                          >
                            Inspect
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
                  disabled={!hasPrev || vehiclesQuery.isFetching}
                  onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                  Previous
                </Button>
                <span className="text-xs text-secondary-text tabular-nums">
                  Showing {offset + 1}–{offset + vehicles.length} of {total}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasNext || vehiclesQuery.isFetching}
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
