import { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  CreditCard,
  Info,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminPendingPayoutsQuery } from "@/hooks/admin";
import {
  useAdminPayoutDetailQuery,
  useApproveAdminPayoutMutation,
  useCancelAdminPayoutMutation,
  useReconcileAdminPayoutMutation,
} from "@/hooks/admin/useAdminPayouts";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type { AdminPayoutRead } from "@/types/admin";

const PAGE_SIZE = 20;

type PendingPayoutAction =
  | { type: "approve"; payout: AdminPayoutRead }
  | { type: "cancel"; payout: AdminPayoutRead }
  | { type: "reconcile"; payout: AdminPayoutRead }
  | null;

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

function getPayoutStatusVariant(
  status: string,
): "success" | "warning" | "danger" | "primary" | "neutral" {
  switch (status) {
    case "paid":
      return "success";
    case "pending":
      return "warning";
    case "approved":
    case "processing":
      return "primary";
    case "failed":
    case "reversed":
    case "cancelled":
      return "danger";
    default:
      return "neutral";
  }
}

export function AdminPayoutsPage() {
  const [offset, setOffset] = useState(0);
  const [selectedPayoutId, setSelectedPayoutId] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingPayoutAction>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const payoutsQuery = useAdminPendingPayoutsQuery(PAGE_SIZE, offset, true);
  const detailQuery = useAdminPayoutDetailQuery(
    selectedPayoutId ?? undefined,
    Boolean(selectedPayoutId),
  );

  const approveMutation = useApproveAdminPayoutMutation(
    selectedPayoutId ?? undefined,
  );
  const cancelMutation = useCancelAdminPayoutMutation(
    selectedPayoutId ?? undefined,
  );
  const reconcileMutation = useReconcileAdminPayoutMutation(
    selectedPayoutId ?? undefined,
  );

  const isMutating =
    approveMutation.isPending ||
    cancelMutation.isPending ||
    reconcileMutation.isPending;

  const payouts = payoutsQuery.data ?? [];
  const hasPrev = offset > 0;
  const hasNext = payouts.length === PAGE_SIZE;

  const pageTotalPaise = payouts.reduce((sum, p) => sum + p.amount_paise, 0);
  const detailPayout =
    detailQuery.data ?? payouts.find((p) => p.id === selectedPayoutId);

  const openAction = (action: PendingPayoutAction) => {
    setPendingAction(action);
    setCancelReason("");
    setActionError(null);
    setActionFeedback(null);
  };

  const handleConfirmAction = async () => {
    if (!pendingAction || isMutating) {
      return;
    }
    setActionError(null);
    setActionFeedback(null);

    try {
      if (pendingAction.type === "approve") {
        const updated = await approveMutation.mutateAsync(pendingAction.payout.id);
        setActionFeedback(
          `Payout ${formatInrFromPaise(updated.amount_paise)} approved (${updated.status}).`,
        );
      } else if (pendingAction.type === "cancel") {
        const updated = await cancelMutation.mutateAsync({
          id: pendingAction.payout.id,
          payload: cancelReason.trim() ? { reason: cancelReason.trim() } : undefined,
        });
        setActionFeedback(
          `Payout ${formatInrFromPaise(updated.amount_paise)} cancelled.`,
        );
      } else if (pendingAction.type === "reconcile") {
        const result = await reconcileMutation.mutateAsync(pendingAction.payout.id);
        setActionFeedback(
          `Payout reconciliation outcome: ${result.outcome}${result.detail ? ` — ${result.detail}` : ""}`,
        );
      }
      setPendingAction(null);
      setCancelReason("");
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to complete payout action."),
      );
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-foreground">
            Payout Management
          </h1>
          <p className="text-body-sm text-secondary-text">
            Review pending driver payout requests, approve disbursements, or cancel/reconcile queued payouts.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="neutral" className="tabular-nums">
            Page Total: {formatInrFromPaise(pageTotalPaise)}
          </Badge>
        </div>
      </div>

      <div
        role="note"
        className="flex items-start gap-2.5 rounded border border-border bg-surface-subtle px-4 py-3 text-body-sm text-foreground"
      >
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden={true} />
        <div>
          <p className="font-medium">Pending Payout Queue Only</p>
          <p className="text-secondary-text">
            FastAPI exposes <code className="font-mono">GET /api/v1/admin/payouts/pending</code> for queued payouts. Historical settled/failed payout lists and driver payout-method read endpoints are not yet supported.
          </p>
        </div>
      </div>

      {actionFeedback ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-4 py-3 text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden={true} />
          <span>{actionFeedback}</span>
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

      {pendingAction ? (
        <Card className="border-primary/40">
          <CardHeader>
            <CardTitle className="capitalize">
              Confirm {pendingAction.type} Payout ({formatInrFromPaise(pendingAction.payout.amount_paise)})
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <p className="text-body-sm text-secondary-text">
              Payout ID <span className="font-mono">{pendingAction.payout.id}</span> · Provider{" "}
              <span className="font-medium text-foreground">{pendingAction.payout.provider}</span>
            </p>
            {pendingAction.type === "cancel" ? (
              <div>
                <label
                  htmlFor="admin-payout-cancel-reason"
                  className="mb-1 block text-xs font-medium text-foreground"
                >
                  Cancellation Reason (optional)
                </label>
                <input
                  id="admin-payout-cancel-reason"
                  type="text"
                  value={cancelReason}
                  onChange={(e) => setCancelReason(e.target.value)}
                  placeholder="Optional reason for cancelling payout..."
                  className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/20"
                />
              </div>
            ) : null}
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={isMutating}
                onClick={() => setPendingAction(null)}
              >
                Keep
              </Button>
              <Button
                type="button"
                variant={pendingAction.type === "cancel" ? "danger" : "default"}
                disabled={isMutating}
                onClick={() => void handleConfirmAction()}
              >
                {isMutating ? "Processing..." : `Confirm ${pendingAction.type}`}
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <CreditCard className="h-5 w-5 text-primary" aria-hidden={true} />
            Pending Approval Queue
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {payoutsQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading pending payouts...
            </p>
          ) : payoutsQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  payoutsQuery.error,
                  "Unable to load pending payouts.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void payoutsQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : payouts.length === 0 && offset === 0 ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              No pending payout requests in the queue.
            </p>
          ) : (
            <div className="space-y-4">
              {payouts.length === 0 ? (
                <p className="py-8 text-center text-body-sm text-secondary-text">
                  No more pending payouts on this page. Use Previous to return.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-body-sm">
                    <thead>
                      <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                        <th className="py-3 pr-4 font-semibold">Payout</th>
                        <th className="py-3 pr-4 font-semibold">Driver</th>
                        <th className="py-3 pr-4 font-semibold">Provider</th>
                        <th className="py-3 pr-4 font-semibold">Status</th>
                        <th className="py-3 pr-4 text-right font-semibold">Amount</th>
                        <th className="py-3 text-right font-semibold">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {payouts.map((payout) => (
                        <tr key={payout.id}>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <div className="font-mono text-xs text-foreground">
                              {payout.id.slice(0, 8)}
                            </div>
                            <div className="text-[11px] text-secondary-text">
                              {formatDateTime(payout.created_at)}
                            </div>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-xs">
                            <Link
                              to={`/admin/drivers/${payout.driver_profile_id}`}
                              className="font-mono text-primary hover:underline"
                            >
                              {payout.driver_profile_id.slice(0, 8)}
                            </Link>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text">
                            {payout.provider}
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <div className="flex items-center gap-1.5">
                              <Badge variant={getPayoutStatusVariant(payout.status)}>
                                {payout.status}
                              </Badge>
                              {payout.manual_review_required ? (
                                <Badge variant="warning">Manual Review</Badge>
                              ) : null}
                            </div>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-right font-semibold tabular-nums text-foreground">
                            {formatInrFromPaise(payout.amount_paise)}
                          </td>
                          <td className="whitespace-nowrap py-3 text-right">
                            <div className="inline-flex items-center gap-1.5">
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                onClick={() =>
                                  setSelectedPayoutId((prev) =>
                                    prev === payout.id ? null : payout.id,
                                  )
                                }
                              >
                                {selectedPayoutId === payout.id ? "Hide" : "Details"}
                              </Button>
                              {payout.status === "pending" ? (
                                <>
                                  <Button
                                    type="button"
                                    size="sm"
                                    disabled={isMutating}
                                    onClick={() =>
                                      openAction({ type: "approve", payout })
                                    }
                                  >
                                    Approve
                                  </Button>
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="danger"
                                    disabled={isMutating}
                                    onClick={() =>
                                      openAction({ type: "cancel", payout })
                                    }
                                  >
                                    Cancel
                                  </Button>
                                </>
                              ) : null}
                              <Button
                                type="button"
                                size="sm"
                                variant="secondary"
                                disabled={isMutating}
                                onClick={() =>
                                  openAction({ type: "reconcile", payout })
                                }
                              >
                                Reconcile
                              </Button>
                            </div>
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
                  disabled={!hasPrev || payoutsQuery.isFetching}
                  onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                  Previous
                </Button>
                <span className="text-xs text-secondary-text">
                  Page {Math.floor(offset / PAGE_SIZE) + 1}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasNext || payoutsQuery.isFetching}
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

      {selectedPayoutId && detailPayout ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Payout Details</CardTitle>
              <p className="font-mono text-xs text-secondary-text">
                {detailPayout.id}
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setSelectedPayoutId(null)}
            >
              Close
            </Button>
          </CardHeader>
          <CardContent className="grid gap-4 text-body-sm sm:grid-cols-3">
            <div>
              <span className="block text-xs text-secondary-text">Amount</span>
              <span className="font-semibold tabular-nums">
                {formatInrFromPaise(detailPayout.amount_paise)}
              </span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">Status</span>
              <span className="capitalize">{detailPayout.status}</span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">Gateway Ref</span>
              <span className="font-mono text-xs">
                {detailPayout.gateway_payout_id ?? "—"}
              </span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">Payout Method ID</span>
              <span className="font-mono text-xs">{detailPayout.payout_method_id}</span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">Approved At</span>
              <span>{formatDateTime(detailPayout.approved_at)}</span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">Paid At</span>
              <span>{formatDateTime(detailPayout.paid_at)}</span>
            </div>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
