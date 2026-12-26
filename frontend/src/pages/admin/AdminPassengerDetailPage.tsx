import { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  ShieldAlert,
  ShieldCheck,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useActivateAdminPassengerMutation,
  useAdminPassengerDetailQuery,
  useSuspendAdminPassengerMutation,
} from "@/hooks/admin/useAdminPassengers";
import { adminReasonSchema } from "@/lib/adminValidation";
import { extractApiErrorMessage } from "@/lib/validation";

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

export function AdminPassengerDetailPage() {
  const { userId } = useParams<{ userId: string }>();
  const [activeAction, setActiveAction] = useState<"suspend" | "activate" | null>(
    null,
  );
  const [reasonInput, setReasonInput] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  const detailQuery = useAdminPassengerDetailQuery(userId, Boolean(userId));
  const suspendMutation = useSuspendAdminPassengerMutation(userId);
  const activateMutation = useActivateAdminPassengerMutation(userId);

  const isMutating = suspendMutation.isPending || activateMutation.isPending;
  const passenger = detailQuery.data;

  const openAction = (action: "suspend" | "activate") => {
    setActiveAction(action);
    setReasonInput("");
    setValidationError(null);
    setActionError(null);
    setActionSuccess(null);
  };

  const handleConfirmAction = async () => {
    if (!userId || !activeAction || isMutating) {
      return;
    }
    setValidationError(null);
    setActionError(null);
    setActionSuccess(null);

    const parsed = adminReasonSchema.safeParse({ reason: reasonInput });
    if (!parsed.success) {
      setValidationError(
        parsed.error.issues[0]?.message ??
          "Reason must be between 5 and 500 characters.",
      );
      return;
    }

    try {
      if (activeAction === "suspend") {
        await suspendMutation.mutateAsync({
          id: userId,
          payload: { reason: parsed.data.reason },
        });
        setActionSuccess(
          "Passenger suspended. Existing JWTs and refresh tokens have been revoked.",
        );
      } else {
        await activateMutation.mutateAsync({
          id: userId,
          payload: { reason: parsed.data.reason },
        });
        setActionSuccess("Passenger account reactivated.");
      }
      setActiveAction(null);
      setReasonInput("");
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to complete passenger action."),
      );
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <Link
          to="/admin/passengers"
          className="inline-flex items-center gap-1.5 text-body-sm font-medium text-secondary-text hover:text-foreground"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden={true} />
          Back to Passengers
        </Link>
      </div>

      {detailQuery.isLoading ? (
        <Card>
          <CardContent className="py-12 text-center text-body-sm text-secondary-text">
            Loading passenger details...
          </CardContent>
        </Card>
      ) : detailQuery.isError ? (
        <div
          role="alert"
          className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
        >
          <span>
            {extractApiErrorMessage(
              detailQuery.error,
              "Unable to load passenger details.",
            )}
          </span>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void detailQuery.refetch()}
          >
            Retry
          </Button>
        </div>
      ) : !passenger ? (
        <Card>
          <CardContent className="py-12 text-center text-body-sm text-secondary-text">
            Passenger account not found.
          </CardContent>
        </Card>
      ) : (
        <>
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <h1 className="font-heading text-2xl font-bold text-foreground">
                  {passenger.profile_full_name ??
                    passenger.user_full_name ??
                    passenger.email}
                </h1>
                <Badge variant={passenger.is_active ? "success" : "danger"}>
                  {passenger.is_active ? "Active" : "Suspended"}
                </Badge>
                <Badge variant={passenger.has_profile ? "primary" : "neutral"}>
                  {passenger.has_profile ? "Profile Complete" : "No Profile"}
                </Badge>
              </div>
              <p className="mt-1 font-mono text-xs text-secondary-text">
                {passenger.email} · User {passenger.user_id}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {passenger.is_active ? (
                <Button
                  type="button"
                  variant="danger"
                  disabled={isMutating}
                  onClick={() => openAction("suspend")}
                >
                  <ShieldAlert className="h-4 w-4" aria-hidden={true} />
                  Suspend Passenger
                </Button>
              ) : (
                <Button
                  type="button"
                  disabled={isMutating}
                  onClick={() => openAction("activate")}
                >
                  <ShieldCheck className="h-4 w-4" aria-hidden={true} />
                  Activate Passenger
                </Button>
              )}
            </div>
          </div>

          {actionSuccess ? (
            <div
              role="status"
              className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-4 py-3 text-body-sm text-success-on-container"
            >
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden={true} />
              <span>{actionSuccess}</span>
            </div>
          ) : null}

          {actionError ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-4 py-3 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
              <span>{actionError}</span>
            </div>
          ) : null}

          {activeAction ? (
            <Card className="border-primary/40">
              <CardHeader>
                <CardTitle className="capitalize">
                  Confirm {activeAction} Passenger
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <p className="text-body-sm text-secondary-text">
                  Provide a clear administrative reason (5–500 characters) to{" "}
                  {activeAction} this passenger account.
                </p>
                <div>
                  <label
                    htmlFor="passenger-action-reason"
                    className="mb-1 block text-xs font-medium text-foreground"
                  >
                    Reason (required)
                  </label>
                  <textarea
                    id="passenger-action-reason"
                    rows={3}
                    value={reasonInput}
                    onChange={(e) => setReasonInput(e.target.value)}
                    placeholder="Enter administrative reason..."
                    className="w-full rounded border border-border bg-surface p-3 text-body-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/20"
                  />
                  {validationError ? (
                    <p role="alert" className="mt-1 text-xs text-danger">
                      {validationError}
                    </p>
                  ) : null}
                </div>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={isMutating}
                    onClick={() => setActiveAction(null)}
                  >
                    Cancel
                  </Button>
                  <Button
                    type="button"
                    variant={activeAction === "suspend" ? "danger" : "default"}
                    disabled={isMutating}
                    onClick={() => void handleConfirmAction()}
                  >
                    {isMutating ? "Submitting..." : `Confirm ${activeAction}`}
                  </Button>
                </div>
              </CardContent>
            </Card>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle>Passenger Governance Summary</CardTitle>
            </CardHeader>
            <CardContent>
              <dl className="grid gap-4 text-body-sm sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <dt className="text-xs text-secondary-text">Phone Number</dt>
                  <dd className="mt-1 font-mono text-foreground">
                    {passenger.phone_number ?? "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-secondary-text">Email Verified</dt>
                  <dd className="mt-1 text-foreground">
                    {formatDateTime(passenger.email_verified_at)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-secondary-text">Total Rides</dt>
                  <dd className="mt-1 tabular-nums text-foreground">
                    {passenger.ride_count}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-secondary-text">
                    Completed Trips
                  </dt>
                  <dd className="mt-1 tabular-nums text-foreground">
                    {passenger.completed_trips_count}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-secondary-text">Active Ride</dt>
                  <dd className="mt-1 font-mono text-xs text-foreground">
                    {passenger.active_ride_id ?? "None"}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs text-secondary-text">Created At</dt>
                  <dd className="mt-1 text-foreground">
                    {formatDateTime(passenger.created_at)}
                  </dd>
                </div>
              </dl>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
