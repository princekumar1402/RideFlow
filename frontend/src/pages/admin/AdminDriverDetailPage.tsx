import { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Car,
  CheckCircle2,
  Info,
  ShieldCheck,
  Wallet,
} from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminDriverDetailQuery,
  useApproveAdminDriverMutation,
  useReinstateAdminDriverMutation,
  useRejectAdminDriverMutation,
  useSuspendAdminDriverMutation,
} from "@/hooks/admin";
import {
  useAdminDriverEarningsQuery,
  useAdminDriverLedgerQuery,
  useAdminDriverPayoutMethodsQuery,
} from "@/hooks/admin/useAdminPayouts";
import { adminReasonSchema } from "@/lib/adminValidation";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";

type PendingDriverAction = "approve" | "reject" | "suspend" | "reinstate" | null;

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

export function AdminDriverDetailPage() {
  const { driverId } = useParams<{ driverId: string }>();
  const [activeAction, setActiveAction] = useState<PendingDriverAction>(null);
  const [reasonInput, setReasonInput] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);
  const [ledgerOffset, setLedgerOffset] = useState(0);
  const LEDGER_PAGE_SIZE = 10;

  const detailQuery = useAdminDriverDetailQuery(driverId, Boolean(driverId));
  const driverEarningsQuery = useAdminDriverEarningsQuery(
    driverId,
    Boolean(driverId),
  );
  const driverPayoutMethodsQuery = useAdminDriverPayoutMethodsQuery(
    driverId,
    Boolean(driverId),
  );
  const driverLedgerQuery = useAdminDriverLedgerQuery(
    driverId,
    { limit: LEDGER_PAGE_SIZE, offset: ledgerOffset },
    Boolean(driverId),
  );
  const approveMutation = useApproveAdminDriverMutation(driverId);
  const rejectMutation = useRejectAdminDriverMutation(driverId);
  const suspendMutation = useSuspendAdminDriverMutation(driverId);
  const reinstateMutation = useReinstateAdminDriverMutation(driverId);

  const isMutating =
    approveMutation.isPending ||
    rejectMutation.isPending ||
    suspendMutation.isPending ||
    reinstateMutation.isPending;

  const driver = detailQuery.data;

  const canApproveOrReject = Boolean(
    driver &&
      driver.onboarding_status === "submitted" &&
      driver.approval_status === "pending",
  );
  const canSuspend = Boolean(
    driver &&
      driver.approval_status !== "suspended" &&
      driver.availability_status !== "on_trip",
  );
  const canReinstate = Boolean(
    driver &&
      driver.approval_status === "suspended" &&
      driver.onboarding_status === "completed",
  );

  const openActionPanel = (action: PendingDriverAction) => {
    setActiveAction(action);
    setReasonInput("");
    setValidationError(null);
    setActionError(null);
    setActionSuccess(null);
  };

  const handleConfirmAction = async () => {
    if (!driverId || !activeAction) {
      return;
    }
    setValidationError(null);
    setActionError(null);
    setActionSuccess(null);

    if (activeAction !== "approve") {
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
      if (activeAction === "approve") {
        await approveMutation.mutateAsync({
          id: driverId,
          payload: trimmedReason ? { reason: trimmedReason } : undefined,
        });
        setActionSuccess("Driver profile approved and logged to AdminAuditLog.");
      } else if (activeAction === "reject") {
        await rejectMutation.mutateAsync({
          id: driverId,
          payload: { reason: trimmedReason },
        });
        setActionSuccess("Driver application rejected and logged to AdminAuditLog.");
      } else if (activeAction === "suspend") {
        await suspendMutation.mutateAsync({
          id: driverId,
          payload: { reason: trimmedReason },
        });
        setActionSuccess("Driver account suspended and logged to AdminAuditLog.");
      } else if (activeAction === "reinstate") {
        await reinstateMutation.mutateAsync({
          id: driverId,
          payload: { reason: trimmedReason },
        });
        setActionSuccess("Driver account reinstated and logged to AdminAuditLog.");
      }
      setActiveAction(null);
      setReasonInput("");
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to complete driver review action."),
      );
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <Link
          to="/admin/drivers"
          className="inline-flex items-center gap-1.5 text-body-sm font-medium text-primary hover:underline"
        >
          <ArrowLeft className="h-4 w-4" aria-hidden={true} />
          Back to Driver Management
        </Link>
      </div>

      {detailQuery.isLoading ? (
        <Card>
          <CardContent className="py-12 text-center text-body-sm text-secondary-text">
            Loading driver details...
          </CardContent>
        </Card>
      ) : detailQuery.isError || !driver ? (
        <Card>
          <CardContent className="py-8">
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  detailQuery.error,
                  "Unable to load driver profile details.",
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
          {/* Summary Header */}
          <Card>
            <CardContent className="flex flex-col justify-between gap-4 pt-6 lg:flex-row lg:items-center">
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <h1 className="font-heading text-2xl font-bold text-foreground">
                    {driver.full_name || "Unnamed Driver"}
                  </h1>
                  <Badge variant={getApprovalVariant(driver.approval_status)}>
                    {driver.approval_status}
                  </Badge>
                  <Badge variant="neutral">{driver.onboarding_status}</Badge>
                  <Badge variant="neutral">{driver.availability_status}</Badge>
                </div>
                <p className="text-body-sm text-secondary-text">
                  <span className="font-mono">{driver.id}</span> · {driver.email} ·{" "}
                  {driver.phone_number ?? "No phone"} · {driver.city ?? "No city"}
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Button
                  type="button"
                  disabled={!canApproveOrReject || isMutating}
                  onClick={() => openActionPanel("approve")}
                >
                  <ShieldCheck className="h-4 w-4" aria-hidden={true} />
                  Approve Driver
                </Button>
                <Button
                  type="button"
                  variant="danger"
                  disabled={!canApproveOrReject || isMutating}
                  onClick={() => openActionPanel("reject")}
                >
                  Reject Driver
                </Button>
                {canSuspend ? (
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={isMutating}
                    onClick={() => openActionPanel("suspend")}
                  >
                    Suspend Driver
                  </Button>
                ) : null}
                {canReinstate ? (
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={isMutating}
                    onClick={() => openActionPanel("reinstate")}
                  >
                    Reinstate Driver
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

          {/* Confirmation & Reason Panel */}
          {activeAction ? (
            <Card className="border-primary/40">
              <CardHeader>
                <CardTitle className="capitalize">
                  Confirm {activeAction} Driver
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <p className="text-body-sm text-secondary-text">
                  {activeAction === "approve"
                    ? "Confirm approving this driver profile. An optional audit note may be recorded."
                    : `Provide a clear administrative reason (5–500 characters) to ${activeAction} this driver.`}
                </p>
                <div>
                  <label
                    htmlFor="driver-action-reason"
                    className="mb-1 block text-xs font-medium text-foreground"
                  >
                    {activeAction === "approve"
                      ? "Approval Note (optional)"
                      : "Reason (required)"}
                  </label>
                  <textarea
                    id="driver-action-reason"
                    rows={3}
                    value={reasonInput}
                    onChange={(e) => setReasonInput(e.target.value)}
                    placeholder="Enter administrative review reason..."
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

          {/* Explicit Unsupported Document Verification Notice */}
          <div
            role="note"
            className="flex items-start gap-2.5 rounded border border-border bg-surface-subtle px-4 py-3 text-body-sm text-foreground"
          >
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden={true} />
            <div>
              <p className="font-medium">
                KYC Document File Previews Unsupported by Backend
              </p>
              <p className="text-secondary-text">
                Driver verification is performed on profile and license metadata below. Uploaded document file storage and per-document verification endpoints are not available in FastAPI.
              </p>
            </div>
          </div>

          <div className="grid gap-6 lg:grid-cols-12">
            <Card className="lg:col-span-7">
              <CardHeader>
                <CardTitle>Identity &amp; License Metadata</CardTitle>
              </CardHeader>
              <CardContent>
                <dl className="grid gap-4 text-body-sm sm:grid-cols-2">
                  <div>
                    <dt className="text-xs text-secondary-text">Driving License Number</dt>
                    <dd className="mt-1 font-mono text-foreground">
                      {driver.license_number ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">License State / Country</dt>
                    <dd className="mt-1 text-foreground">
                      {driver.license_state ?? "—"} / {driver.license_country ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">License Expiry</dt>
                    <dd className="mt-1 text-foreground">
                      {driver.license_expiry_date ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Service Area</dt>
                    <dd className="mt-1 text-foreground">
                      {driver.service_area ?? "—"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Submitted At</dt>
                    <dd className="mt-1 text-foreground">
                      {formatDateTime(driver.submitted_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-secondary-text">Last Reviewed At</dt>
                    <dd className="mt-1 text-foreground">
                      {formatDateTime(driver.reviewed_at)}
                    </dd>
                  </div>
                  {driver.rejection_reason ? (
                    <div className="sm:col-span-2">
                      <dt className="text-xs text-danger">Rejection Reason</dt>
                      <dd className="mt-1 text-danger">{driver.rejection_reason}</dd>
                    </div>
                  ) : null}
                  {driver.suspension_reason ? (
                    <div className="sm:col-span-2">
                      <dt className="text-xs text-danger">Suspension Reason</dt>
                      <dd className="mt-1 text-danger">{driver.suspension_reason}</dd>
                    </div>
                  ) : null}
                </dl>
              </CardContent>
            </Card>

            <Card className="lg:col-span-5">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Car className="h-5 w-5 text-primary" aria-hidden={true} />
                  Registered Vehicles ({driver.vehicles.length})
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                {driver.vehicles.length === 0 ? (
                  <p className="text-body-sm text-secondary-text">
                    No vehicles registered for this driver.
                  </p>
                ) : (
                  driver.vehicles.map((vehicle) => (
                    <div
                      key={vehicle.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-border p-3 text-body-sm"
                    >
                      <div>
                        <div className="font-medium text-foreground">
                          {vehicle.make} {vehicle.model} ({vehicle.year})
                        </div>
                        <div className="font-mono text-xs text-secondary-text">
                          {vehicle.registration_number} · {vehicle.vehicle_type}
                        </div>
                      </div>
                      <div className="flex items-center gap-2">
                        <Badge variant={getApprovalVariant(vehicle.verification_status)}>
                          {vehicle.verification_status}
                        </Badge>
                        <Link
                          to={`/admin/vehicles/${vehicle.id}`}
                          className="text-xs font-medium text-primary hover:underline"
                        >
                          Inspect →
                        </Link>
                      </div>
                    </div>
                  ))
                )}
              </CardContent>
            </Card>
          </div>

          {/* Driver Financial Inspection (Earnings, Masked Payout Methods & Ledger) */}
          <div className="grid gap-6 lg:grid-cols-12">
            <Card className="lg:col-span-5">
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Wallet className="h-5 w-5 text-primary" aria-hidden={true} />
                  Earnings &amp; Masked Payout Methods
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-4 text-body-sm">
                {driverEarningsQuery.isLoading ? (
                  <p className="text-secondary-text">Loading earnings summary...</p>
                ) : driverEarningsQuery.isError ? (
                  <p role="alert" className="text-danger">
                    {extractApiErrorMessage(
                      driverEarningsQuery.error,
                      "Unable to load driver earnings.",
                    )}
                  </p>
                ) : driverEarningsQuery.data ? (
                  <dl className="grid grid-cols-2 gap-3 rounded border border-border bg-surface-subtle p-3">
                    <div>
                      <dt className="text-xs text-secondary-text">Available</dt>
                      <dd className="font-semibold tabular-nums text-foreground">
                        {formatInrFromPaise(
                          driverEarningsQuery.data.available_balance_paise,
                        )}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-secondary-text">Reserved</dt>
                      <dd className="font-semibold tabular-nums text-foreground">
                        {formatInrFromPaise(
                          driverEarningsQuery.data.reserved_payout_paise,
                        )}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-secondary-text">Settled</dt>
                      <dd className="tabular-nums text-foreground">
                        {formatInrFromPaise(
                          driverEarningsQuery.data.settled_payout_paise,
                        )}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-xs text-secondary-text">Lifetime Earned</dt>
                      <dd className="tabular-nums text-foreground">
                        {formatInrFromPaise(
                          driverEarningsQuery.data.lifetime_earned_paise,
                        )}
                      </dd>
                    </div>
                  </dl>
                ) : null}

                <div className="space-y-2">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-secondary-text">
                    Payout Methods (Masked)
                  </h3>
                  {driverPayoutMethodsQuery.isLoading ? (
                    <p className="text-secondary-text">Loading payout methods...</p>
                  ) : driverPayoutMethodsQuery.isError ? (
                    <p role="alert" className="text-danger">
                      {extractApiErrorMessage(
                        driverPayoutMethodsQuery.error,
                        "Unable to load payout methods.",
                      )}
                    </p>
                  ) : (driverPayoutMethodsQuery.data?.length ?? 0) === 0 ? (
                    <p className="text-secondary-text">
                      No payout methods registered for this driver.
                    </p>
                  ) : (
                    <div className="space-y-2">
                      {driverPayoutMethodsQuery.data!.map((method) => (
                        <div
                          key={method.id}
                          className="flex flex-wrap items-center justify-between gap-2 rounded border border-border p-3"
                        >
                          <div>
                            <div className="font-mono text-xs font-medium text-foreground">
                              {method.masked_account}
                            </div>
                            <div className="text-xs text-secondary-text">
                              {method.account_holder_name} · {method.method_type}
                            </div>
                          </div>
                          <div className="flex items-center gap-1.5">
                            {method.is_primary ? (
                              <Badge variant="primary">Primary</Badge>
                            ) : null}
                            <Badge variant="neutral">
                              {method.verification_status}
                            </Badge>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </CardContent>
            </Card>

            <Card className="lg:col-span-7">
              <CardHeader>
                <CardTitle>Driver Earnings Ledger</CardTitle>
              </CardHeader>
              <CardContent className="space-y-4 text-body-sm">
                {driverLedgerQuery.isLoading ? (
                  <p className="text-secondary-text">Loading ledger entries...</p>
                ) : driverLedgerQuery.isError ? (
                  <p role="alert" className="text-danger">
                    {extractApiErrorMessage(
                      driverLedgerQuery.error,
                      "Unable to load driver ledger.",
                    )}
                  </p>
                ) : (driverLedgerQuery.data?.items.length ?? 0) === 0 &&
                  ledgerOffset === 0 ? (
                  <p className="text-secondary-text">
                    No ledger entries recorded for this driver.
                  </p>
                ) : (
                  <>
                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-xs">
                        <thead>
                          <tr className="border-b border-border uppercase tracking-wider text-secondary-text">
                            <th className="py-2 pr-3 font-semibold">Date</th>
                            <th className="py-2 pr-3 font-semibold">Type</th>
                            <th className="py-2 pr-3 font-semibold">Description</th>
                            <th className="py-2 text-right font-semibold">Amount</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-border">
                          {driverLedgerQuery.data!.items.map((entry) => (
                            <tr key={entry.id}>
                              <td className="whitespace-nowrap py-2 pr-3 text-secondary-text">
                                {formatDateTime(entry.created_at)}
                              </td>
                              <td className="whitespace-nowrap py-2 pr-3 font-mono text-foreground">
                                {entry.entry_type}
                              </td>
                              <td className="py-2 pr-3 text-secondary-text">
                                {entry.description}
                              </td>
                              <td className="whitespace-nowrap py-2 text-right font-semibold tabular-nums text-foreground">
                                {entry.amount_paise >= 0 ? "+" : ""}
                                {formatInrFromPaise(entry.amount_paise)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>

                    <div className="flex items-center justify-between border-t border-border pt-3">
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        disabled={ledgerOffset === 0}
                        onClick={() =>
                          setLedgerOffset((prev) =>
                            Math.max(0, prev - LEDGER_PAGE_SIZE),
                          )
                        }
                      >
                        <ArrowLeft className="h-3.5 w-3.5" aria-hidden={true} />
                        Previous
                      </Button>
                      <span className="text-xs text-secondary-text">
                        Showing {driverLedgerQuery.data!.items.length} of{" "}
                        {driverLedgerQuery.data!.total}
                      </span>
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        disabled={
                          ledgerOffset + driverLedgerQuery.data!.items.length >=
                          driverLedgerQuery.data!.total
                        }
                        onClick={() =>
                          setLedgerOffset((prev) => prev + LEDGER_PAGE_SIZE)
                        }
                      >
                        Next
                        <ArrowRight className="h-3.5 w-3.5" aria-hidden={true} />
                      </Button>
                    </div>
                  </>
                )}
              </CardContent>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
