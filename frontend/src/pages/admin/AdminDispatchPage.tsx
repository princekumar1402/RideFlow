import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminDispatchLookupQuery } from "@/hooks/admin/useAdminOperations";
import { extractApiErrorMessage } from "@/lib/validation";

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type DispatchLookupMode = "dispatch_id" | "ride_id";

function getDispatchStatusVariant(status: string) {
  switch (status) {
    case "assigned":
    case "accepted":
      return "success";
    case "searching":
    case "offered":
      return "warning";
    case "cancelled":
    case "expired":
    case "failed":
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
  const [mode, setMode] = useState<DispatchLookupMode>("dispatch_id");
  const [inputValue, setInputValue] = useState("");
  const [submittedId, setSubmittedId] = useState("");
  const [submittedMode, setSubmittedMode] = useState<DispatchLookupMode>("dispatch_id");
  const [validationError, setValidationError] = useState<string | null>(null);

  const dispatchQuery = useAdminDispatchLookupQuery(
    submittedMode,
    submittedId,
    Boolean(submittedId),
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

  const dispatch = dispatchQuery.data;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-h1 font-bold text-primary-text">
            Dispatch Monitoring
          </h1>
          <p className="mt-1 text-body-sm text-secondary-text">
            Inspect individual dispatch records by Dispatch ID or Ride Request ID.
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
              Global dispatch queue listing, manual driver reassignment, dispatch
              cancellation, and retry actions are not exposed by the current
              FastAPI backend. This screen provides read-only lookup for a
              specific Dispatch ID or Ride Request ID.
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
                  {mode === "dispatch_id" ? "Dispatch UUID" : "Ride Request UUID"}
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
  );
}
