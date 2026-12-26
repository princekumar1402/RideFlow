import { useState } from "react";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminDispatchLookupQuery,
  useAdminDispatchesListQuery,
} from "@/hooks/admin/useAdminOperations";
import { extractApiErrorMessage } from "@/lib/validation";

const PAGE_SIZE = 20;
const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type DispatchLookupMode = "dispatch_id" | "ride_id";
type AdminDispatchTab = "queue" | "lookup";

function getDispatchStatusVariant(status: string) {
  switch (status) {
    case "assigned":
    case "accepted":
    case "matched":
    case "completed":
      return "success";
    case "searching":
    case "offered":
      return "warning";
    case "cancelled":
    case "expired":
    case "failed":
    case "no_drivers_found":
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

export function AdminDispatchPage() {
  const [activeTab, setActiveTab] = useState<AdminDispatchTab>("queue");

  // Global dispatch queue state
  const [queueOffset, setQueueOffset] = useState(0);
  const [queueStatus, setQueueStatus] = useState("");
  const [rideFilterInput, setRideFilterInput] = useState("");
  const [rideFilterUuid, setRideFilterUuid] = useState("");
  const [queueFilterError, setQueueFilterError] = useState<string | null>(null);

  // Direct lookup state
  const [mode, setMode] = useState<DispatchLookupMode>("dispatch_id");
  const [inputValue, setInputValue] = useState("");
  const [submittedId, setSubmittedId] = useState("");
  const [submittedMode, setSubmittedMode] =
    useState<DispatchLookupMode>("dispatch_id");
  const [validationError, setValidationError] = useState<string | null>(null);

  const dispatchesQuery = useAdminDispatchesListQuery(
    {
      status: queueStatus || undefined,
      ride_request_id: rideFilterUuid || undefined,
      limit: PAGE_SIZE,
      offset: queueOffset,
    },
    activeTab === "queue",
  );

  const dispatchQuery = useAdminDispatchLookupQuery(
    submittedMode,
    submittedId,
    activeTab === "lookup" && Boolean(submittedId),
  );

  function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = inputValue.trim();
    if (!UUID_REGEX.test(trimmed)) {
      setValidationError(
        `Enter a valid UUID for ${mode === "dispatch_id" ? "Dispatch ID" : "Ride Request ID"}.`,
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

  function openDispatchInLookup(dispatchId: string) {
    setMode("dispatch_id");
    setSubmittedMode("dispatch_id");
    setInputValue(dispatchId);
    setSubmittedId(dispatchId);
    setValidationError(null);
    setActiveTab("lookup");
  }

  const dispatch = dispatchQuery.data;
  const queueItems = dispatchesQuery.data?.items ?? [];
  const totalQueue = dispatchesQuery.data?.total ?? 0;
  const hasPrevQueue = queueOffset > 0;
  const hasNextQueue = queueOffset + queueItems.length < totalQueue;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-h1 font-bold text-primary-text">
            Dispatch Monitoring
          </h1>
          <p className="mt-1 text-body-sm text-secondary-text">
            Browse the global read-only dispatch queue or inspect individual
            dispatch records by Dispatch ID or Ride Request ID.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant={activeTab === "queue" ? "default" : "secondary"}
            onClick={() => setActiveTab("queue")}
          >
            Dispatch Queue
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

      {activeTab === "queue" ? (
        <div className="space-y-6">
          <Card>
            <CardContent className="pt-6">
              <div
                role="note"
                className="rounded-lg border border-border-default bg-surface-muted p-4 text-body-sm text-secondary-text"
              >
                <p className="font-semibold text-primary-text">
                  Read-Only Dispatch Queue
                </p>
                <p className="mt-1">
                  Manual driver reassignment, dispatch cancellation, and retry
                  actions are not exposed by the FastAPI backend. This queue
                  provides read-only operational visibility.
                </p>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <CardTitle>Dispatch Queue</CardTitle>
              <div className="flex flex-wrap items-center gap-2">
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const trimmed = rideFilterInput.trim();
                    if (trimmed && !UUID_REGEX.test(trimmed)) {
                      setQueueFilterError("Enter a valid Ride Request UUID.");
                      return;
                    }
                    setQueueFilterError(null);
                    setRideFilterUuid(trimmed);
                    setQueueOffset(0);
                  }}
                  className="flex items-center gap-2"
                >
                  <input
                    type="text"
                    aria-label="Filter dispatches by Ride Request UUID"
                    value={rideFilterInput}
                    onChange={(e) => setRideFilterInput(e.target.value)}
                    placeholder="Ride Request UUID"
                    className="h-9 w-56 rounded border border-border-default bg-surface-card px-2.5 font-mono text-xs text-primary-text focus:border-primary focus:outline-none"
                  />
                  <Button type="submit" size="sm" variant="secondary">
                    Filter
                  </Button>
                </form>
                <select
                  aria-label="Filter dispatches by status"
                  value={queueStatus}
                  onChange={(e) => {
                    setQueueStatus(e.target.value);
                    setQueueOffset(0);
                  }}
                  className="h-9 rounded border border-border-default bg-surface-card px-2.5 text-xs text-primary-text"
                >
                  <option value="">All Statuses</option>
                  <option value="searching">searching</option>
                  <option value="matched">matched</option>
                  <option value="completed">completed</option>
                  <option value="no_drivers_found">no_drivers_found</option>
                  <option value="cancelled">cancelled</option>
                  <option value="expired">expired</option>
                </select>
              </div>
            </CardHeader>
            <CardContent>
              {queueFilterError && (
                <p role="alert" className="mb-3 text-xs text-danger">
                  {queueFilterError}
                </p>
              )}
              {dispatchesQuery.isLoading ? (
                <p className="py-6 text-center text-body-sm text-secondary-text">
                  Loading dispatch queue...
                </p>
              ) : dispatchesQuery.isError ? (
                <div className="space-y-3 py-4">
                  <p role="alert" className="text-body-sm text-danger">
                    {extractApiErrorMessage(
                      dispatchesQuery.error,
                      "Failed to load dispatch queue.",
                    )}
                  </p>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => void dispatchesQuery.refetch()}
                  >
                    Retry
                  </Button>
                </div>
              ) : queueItems.length === 0 ? (
                <p className="py-6 text-center text-body-sm text-secondary-text">
                  No dispatch records found for the selected filters.
                </p>
              ) : (
                <div className="space-y-4">
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-xs">
                      <thead>
                        <tr className="border-b border-border-default text-secondary-text">
                          <th className="py-2 pr-3 font-medium">Dispatch ID</th>
                          <th className="py-2 pr-3 font-medium">Ride ID</th>
                          <th className="py-2 pr-3 font-medium">Driver</th>
                          <th className="py-2 pr-3 font-medium">Status</th>
                          <th className="py-2 pr-3 font-medium">Attempts</th>
                          <th className="py-2 pr-3 font-medium">Distance</th>
                          <th className="py-2 pr-3 font-medium">Created</th>
                          <th className="py-2 font-medium">Action</th>
                        </tr>
                      </thead>
                      <tbody>
                        {queueItems.map((row) => (
                          <tr
                            key={row.id}
                            className="border-b border-border-default/60"
                          >
                            <td className="py-2.5 pr-3 font-mono text-[11px] text-primary-text">
                              {row.id.slice(0, 8)}...
                            </td>
                            <td className="py-2.5 pr-3 font-mono text-[11px] text-secondary-text">
                              {row.ride_request_id.slice(0, 8)}...
                            </td>
                            <td className="py-2.5 pr-3 text-primary-text">
                              {row.driver_display_name ??
                                (row.driver_profile_id
                                  ? row.driver_profile_id.slice(0, 8)
                                  : "—")}
                            </td>
                            <td className="py-2.5 pr-3">
                              <Badge variant={getDispatchStatusVariant(row.status)}>
                                {row.status}
                              </Badge>
                            </td>
                            <td className="py-2.5 pr-3 text-primary-text">
                              {row.attempt_count}
                              {row.latest_attempt_number !== null
                                ? ` (#${row.latest_attempt_number})`
                                : ""}
                            </td>
                            <td className="py-2.5 pr-3 text-primary-text">
                              {row.candidate_distance !== null
                                ? `${row.candidate_distance} km`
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
                                onClick={() => openDispatchInLookup(row.id)}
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
                      Showing {queueOffset + 1}–{queueOffset + queueItems.length} of{" "}
                      {totalQueue}
                    </span>
                    <div className="flex gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        disabled={!hasPrevQueue}
                        onClick={() =>
                          setQueueOffset(Math.max(0, queueOffset - PAGE_SIZE))
                        }
                      >
                        <ArrowLeft className="mr-1 h-3.5 w-3.5" />
                        Previous
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        disabled={!hasNextQueue}
                        onClick={() => setQueueOffset(queueOffset + PAGE_SIZE)}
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
        </div>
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
                  Manual driver reassignment, dispatch cancellation, and retry
                  actions are not exposed by the current FastAPI backend. This
                  screen provides read-only lookup for a specific Dispatch ID or
                  Ride Request ID.
                </p>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Lookup Dispatch Record</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={handleSubmit} className="space-y-4">
                <div className="grid gap-4 sm:grid-cols-3">
                  <div>
                    <label
                      htmlFor="dispatch-lookup-mode"
                      className="mb-1.5 block text-body-sm font-medium text-primary-text"
                    >
                      Lookup By
                    </label>
                    <select
                      id="dispatch-lookup-mode"
                      value={mode}
                      onChange={(e) => {
                        setMode(e.target.value as DispatchLookupMode);
                        setValidationError(null);
                      }}
                      className="w-full rounded-lg border border-border-default bg-surface-card px-3 py-2 text-body-sm text-primary-text focus:border-primary focus:outline-none"
                    >
                      <option value="dispatch_id">Dispatch ID</option>
                      <option value="ride_id">Ride Request ID</option>
                    </select>
                  </div>

                  <div className="sm:col-span-2">
                    <label
                      htmlFor="dispatch-lookup-id"
                      className="mb-1.5 block text-body-sm font-medium text-primary-text"
                    >
                      {mode === "dispatch_id"
                        ? "Dispatch UUID"
                        : "Ride Request UUID"}
                    </label>
                    <input
                      id="dispatch-lookup-id"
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
                  <Button type="submit" disabled={dispatchQuery.isFetching}>
                    {dispatchQuery.isFetching ? "Looking up..." : "Lookup Dispatch"}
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
                Enter a Dispatch UUID or Ride Request UUID above to inspect its
                dispatch record.
              </CardContent>
            </Card>
          )}

          {submittedId && dispatchQuery.isLoading && (
            <Card>
              <CardContent className="py-10 text-center text-body-sm text-secondary-text">
                Loading dispatch record...
              </CardContent>
            </Card>
          )}

          {submittedId && dispatchQuery.isError && (
            <Card>
              <CardContent className="space-y-3 py-6">
                <p role="alert" className="text-body-sm text-danger">
                  {extractApiErrorMessage(
                    dispatchQuery.error,
                    "Failed to load dispatch record.",
                  )}
                </p>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void dispatchQuery.refetch()}
                >
                  Retry
                </Button>
              </CardContent>
            </Card>
          )}

          {dispatch && (
            <Card>
              <CardHeader className="flex flex-row items-center justify-between gap-4">
                <CardTitle>Dispatch Details</CardTitle>
                <Badge variant={getDispatchStatusVariant(dispatch.status)}>
                  {dispatch.status}
                </Badge>
              </CardHeader>
              <CardContent>
                <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Dispatch ID
                    </dt>
                    <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                      {dispatch.id}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Ride Request ID
                    </dt>
                    <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                      {dispatch.ride_request_id}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Driver Profile ID
                    </dt>
                    <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                      {dispatch.driver_profile_id ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Candidate Distance
                    </dt>
                    <dd className="mt-1 text-body-sm text-primary-text">
                      {dispatch.candidate_distance !== null
                        ? `${dispatch.candidate_distance} km`
                        : "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Assigned At
                    </dt>
                    <dd className="mt-1 text-body-sm text-primary-text">
                      {formatDateTime(dispatch.assigned_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Cancelled At
                    </dt>
                    <dd className="mt-1 text-body-sm text-primary-text">
                      {formatDateTime(dispatch.cancelled_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Cancellation Reason
                    </dt>
                    <dd className="mt-1 text-body-sm text-primary-text">
                      {dispatch.cancellation_reason ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Notes
                    </dt>
                    <dd className="mt-1 text-body-sm text-primary-text">
                      {dispatch.notes ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption font-medium text-secondary-text">
                      Created / Updated
                    </dt>
                    <dd className="mt-1 text-body-sm text-primary-text">
                      {formatDateTime(dispatch.created_at)} /{" "}
                      {formatDateTime(dispatch.updated_at)}
                    </dd>
                  </div>
                </dl>
              </CardContent>
            </Card>
          )}
        </div>
      )}
    </div>
  );
}
