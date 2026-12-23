import { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  CheckCircle2,
  Info,
  ShieldCheck,
  User,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminVehicleDetailQuery,
  useReinstateAdminVehicleMutation,
  useRejectAdminVehicleMutation,
  useSuspendAdminVehicleMutation,
  useVerifyAdminVehicleMutation,
} from "@/hooks/admin";
import { adminReasonSchema } from "@/lib/adminValidation";
import { extractApiErrorMessage } from "@/lib/validation";

type PendingVehicleAction = "verify" | "reject" | "suspend" | "reinstate" | null;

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

export function AdminVehicleDetailPage() {
  const { vehicleId } = useParams<{ vehicleId: string }>();
  const [activeAction, setActiveAction] = useState<PendingVehicleAction>(null);
  const [reasonInput, setReasonInput] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);

  const detailQuery = useAdminVehicleDetailQuery(vehicleId, Boolean(vehicleId));
  const verifyMutation = useVerifyAdminVehicleMutation(vehicleId);
  const rejectMutation = useRejectAdminVehicleMutation(vehicleId);
  const suspendMutation = useSuspendAdminVehicleMutation(vehicleId);
  const reinstateMutation = useReinstateAdminVehicleMutation(vehicleId);

  const isMutating =
    verifyMutation.isPending ||
    rejectMutation.isPending ||
    suspendMutation.isPending ||
    reinstateMutation.isPending;

  const vehicle = detailQuery.data;

  const canVerifyOrReject = Boolean(
    vehicle &&
      vehicle.is_active &&
      vehicle.verification_status === "pending",
  );
  const canSuspend = Boolean(
    vehicle &&
      vehicle.is_active &&
      vehicle.verification_status !== "suspended",
  );
  const canReinstate = Boolean(
    vehicle &&
      vehicle.is_active &&
      vehicle.verification_status === "suspended",
  );

  const openActionPanel = (action: PendingVehicleAction) => {
    setActiveAction(action);
    setReasonInput("");
    setValidationError(null);
    setActionError(null);
    setActionSuccess(null);
  };

  const handleConfirmAction = async () => {
    if (!vehicleId || !activeAction) {
      return;
    }
    setValidationError(null);
    setActionError(null);
    setActionSuccess(null);

    if (activeAction !== "verify") {
      const parsed = adminReasonSchema.safeParse({ reason: reasonInput });
      if (!parsed.success) {
        setValidationError(
          parsed.error.issues[0]?.message ?? "Reason must be 5–500 characters.",
        );
        return;
      }
    }

    try {
      const trimmedReason = reasonInput.trim();
      if (activeAction === "verify") {
        await verifyMutation.mutateAsync({
          id: vehicleId,
          payload: trimmedReason ? { reason: trimmedReason } : undefined,
        });
        setActionSuccess("Vehicle verified and logged to AdminAuditLog.");
      } else if (activeAction === "reject") {
        await rejectMutation.mutateAsync({
          id: vehicleId,
          payload: { reason: trimmedReason },
        });
        setActionSuccess("Vehicle rejected and logged to AdminAuditLog.");
      } else if (activeAction === "suspend") {
        await suspendMutation.mutateAsync({
          id: vehicleId,
          payload: { reason: trimmedReason },
        });
        setActionSuccess("Vehicle suspended and logged to AdminAuditLog.");
      } else if (activeAction === "reinstate") {
        await reinstateMutation.mutateAsync({
          id: vehicleId,
          payload: { reason: trimmedReason },
        });
        setActionSuccess("Vehicle reinstated and logged to AdminAuditLog.");
      }
      setActiveAction(null);
      setReasonInput("");
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to complete vehicle verification action."),
      );
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <Link
          to="/admin/vehicles"
          className="inline-flex items-center gap-1.5 text-body-sm font-medium text-primary hover:underline"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden={true} />
          Back to Vehicle Management
        </Link>
      </div>

      {detailQuery.isLoading ? (
        <Card>
          <CardContent className="py-12 text-center text-body-sm text-secondary-text">
            Loading vehicle details...
          </CardContent>
        </Card>
      ) : detailQuery.isError || !vehicle ? (
        <Card>
          <CardContent className="py-8">
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  detailQuery.error,
                  "Unable to load vehicle details.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void detailQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : (
        <>
          <Card>
            <CardContent className="flex flex-col justify-between gap-4 pt-6 lg:flex-row lg:items-center">
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="font-heading text-2xl font-bold text-foreground">
                    {vehicle.make} {vehicle.model} ({vehicle.year})
                  </h1>
                  <Badge variant={getVerificationVariant(vehicle.verification_status)}>
                    {vehicle.verification_status}
                  </Badge>
                  <Badge variant={vehicle.is_active ? "neutral" : "danger"}>
                    {vehicle.is_active ? "Active" : "Inactive"}
                  </Badge>
                  <Badge
                    variant={
                      vehicle.is_eligible_for_dispatch ? "success" : "neutral"
                    }
                  >
                    {vehicle.is_eligible_for_dispatch
                      ? "Dispatch Eligible"
                      : "Not Eligible"}
                  </Badge>
                </div>
                <p className="text-body-sm text-secondary-text">
                  Plate <span className="font-mono font-medium text-foreground">{vehicle.registration_number}</span> ·{" "}
                  <span className="font-mono">{vehicle.id}</span>
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  disabled={!canVerifyOrReject || isMutating}
                  onClick={() => openActionPanel("verify")}
                >
                  <ShieldCheck className="h-4 w-4" aria-hidden={true} />
                  Verify Vehicle
                </Button>
                <Button
                  type="button"
                  variant="danger"
                  disabled={!canVerifyOrReject || isMutating}
                  onClick={() => openActionPanel("reject")}
                >
                  Reject Vehicle
                </Button>
                {canSuspend ? (
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={isMutating}
                    onClick={() => openActionPanel("suspend")}
                  >
                    Suspend Vehicle
                  </Button>
                ) : null}
                {canReinstate ? (
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={isMutating}
                    onClick={() => openActionPanel("reinstate")}
                  >
                    Reinstate Vehicle
                  </Button>
                ) : null}
              </div>
            </CardContent>
          </Card>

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
                  Confirm {activeAction} Vehicle
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <p className="text-body-sm text-secondary-text">
                  {activeAction === "verify"
                    ? "Confirm vehicle-level verification. An optional audit note may be recorded."
                    : `Provide a clear administrative reason (5–500 characters) to ${activeAction} this vehicle.`}
                </p>
                <div>
                  <label
                    htmlFor="vehicle-action-reason"
                    className="mb-1 block text-xs font-medium text-foreground"
                  >
                    {activeAction === "verify"
                      ? "Verification Note (optional)"
                      : "Reason (required)"}
                  </label>
                  <textarea
                    id="vehicle-action-reason"
                    rows={3}
                    value={reasonInput}
                    onChange={(e) => setReasonInput(e.target.value)}
                    placeholder="Enter administrative verification reason..."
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
                    variant={
                      activeAction === "reject" || activeAction === "suspend"
                        ? "danger"
                        : "default"
                    }
                    disabled={isMutating}
                    onClick={() => void handleConfirmAction()}
                  >
                    {isMutating ? "Submitting..." : `Confirm ${activeAction}`}
                  </Button>
                </div>
              </CardContent>
            </Card>
          ) : null}

          <div
            role="note"
            className="flex items-start gap-2.5 rounded border border-border bg-surface-subtle px-4 py-3 text-body-sm text-foreground"
          >
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden={true} />
            <div>
              <p className="font-medium">
                Vehicle-Level Verification (Document Uploads Unsupported)
              </p>
              <p className="text-secondary-text">
                Administrative approval updates vehicle verification status and writes an{" "}
                <code className="font-mono">AdminAuditLog</code> record. Individual RC, insurance, and permit file uploads are not stored or verified separately by the backend.
              </p>
            </div>
          </div>

          <div className="grid gap-6 lg:grid-cols-12">
            <Card className="lg:col-span-6">
              <CardHeader>
                <CardTitle>Vehicle Specifications</CardTitle>
              </CardHeader>
              <CardContent>
                <dl className="grid gap-4 text-body-sm sm:grid-cols-2">
                  <div>
                    <dt className="text-xs text-secondary-text">Vehicle Type</dt>
                    <dd className="mt-1 capitalize text-foreground">
                      {vehicle.vehicle_type}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Color</dt>
                    <dd className="mt-1 text-foreground">{vehicle.color}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Seating Capacity</dt>
                    <dd className="mt-1 text-foreground">
                      {vehicle.seating_capacity} seats
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Primary Vehicle</dt>
                    <dd className="mt-1 text-foreground">
                      {vehicle.is_primary ? "Yes" : "No"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">VIN</dt>
                    <dd className="mt-1 font-mono text-xs text-foreground">
                      {vehicle.vin ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Reviewed At</dt>
                    <dd className="mt-1 text-foreground">
                      {formatDateTime(vehicle.reviewed_at)}
                    </dd>
                  </div>
                  {vehicle.rejection_reason ? (
                    <div className="sm:col-span-2">
                      <dt className="text-xs text-danger">Rejection Reason</dt>
                      <dd className="mt-1 text-danger">{vehicle.rejection_reason}</dd>
                    </div>
                  ) : null}
                  {vehicle.suspension_reason ? (
                    <div className="sm:col-span-2">
                      <dt className="text-xs text-danger">Suspension Reason</dt>
                      <dd className="mt-1 text-danger">{vehicle.suspension_reason}</dd>
                    </div>
                  ) : null}
                </dl>
              </CardContent>
            </Card>

            <Card className="lg:col-span-6">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <User className="h-5 w-5 text-primary" aria-hidden={true} />
                  Assigned Driver
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4 text-body-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="font-medium text-foreground">
                      {vehicle.driver.full_name || "Unnamed Driver"}
                    </div>
                    <div className="font-mono text-xs text-secondary-text">
                      {vehicle.driver.email}
                    </div>
                  </div>
                  <Link
                    to={`/admin/drivers/${vehicle.driver.driver_profile_id}`}
                    className="inline-flex h-8 items-center justify-center rounded border border-border px-3 text-xs font-medium text-primary hover:bg-surface-subtle"
                  >
                    Open Driver Profile →
                  </Link>
                </div>

                <dl className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <dt className="text-xs text-secondary-text">City</dt>
                    <dd className="mt-1 text-foreground">
                      {vehicle.driver.city ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Driver Approval</dt>
                    <dd className="mt-1">
                      <Badge
                        variant={getVerificationVariant(
                          vehicle.driver.approval_status,
                        )}
                      >
                        {vehicle.driver.approval_status}
                      </Badge>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Onboarding</dt>
                    <dd className="mt-1">
                      <Badge variant="neutral">
                        {vehicle.driver.onboarding_status}
                      </Badge>
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Availability</dt>
                    <dd className="mt-1">
                      <Badge variant="neutral">
                        {vehicle.driver.availability_status}
                      </Badge>
                    </dd>
                  </div>
                </dl>
              </CardContent>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
