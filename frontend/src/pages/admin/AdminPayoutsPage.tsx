import { useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  CreditCard,
  Info,
} from "lucide-react";
import { Link } from "react-router-dom";
import type { ManualPayoutBatchRead } from "@/api/admin/payouts";
import { AdminSettlementBatchesPanel } from "@/components/admin/AdminSettlementBatchesPanel";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useAdminPendingPayoutsQuery } from "@/hooks/admin";
import {
  useAdminPayoutDetailQuery,
  useAdminPayoutsListQuery,
  useApproveAdminPayoutMutation,
  useCancelAdminPayoutMutation,
  usePrepareManualPayoutBatchMutation,
  useReconcileAdminPayoutMutation,
  useSettleManualPayoutMutation,
} from "@/hooks/admin/useAdminPayouts";
import { adminFinancialReasonSchema } from "@/lib/adminValidation";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type { AdminPayoutRead } from "@/types/admin";
import type { PayoutProvider } from "@/types/driver";

const PAGE_SIZE = 20;

type PayoutViewTab = "pending" | "all" | "settlements";

type PendingPayoutAction =
  | { type: "approve"; payout: AdminPayoutRead }
  | { type: "cancel"; payout: AdminPayoutRead }
  | { type: "reconcile"; payout: AdminPayoutRead }
  | { type: "settle_manual"; payout: AdminPayoutRead }
  | null;

function generateIdempotencyKey(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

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
  const [viewTab, setViewTab] = useState<PayoutViewTab>("pending");
  const [offset, setOffset] = useState(0);
  const [allOffset, setAllOffset] = useState(0);
  const [statusFilter, setStatusFilter] = useState("");
  const [providerFilter, setProviderFilter] = useState<"" | PayoutProvider>("");
  const [manualReviewOnly, setManualReviewOnly] = useState(false);

  const [selectedPayoutId, setSelectedPayoutId] = useState<string | null>(null);
  const [pendingAction, setPendingAction] = useState<PendingPayoutAction>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [settleOutcome, setSettleOutcome] = useState<
    "paid" | "failed" | "reversed"
  >("paid");
  const [bankReference, setBankReference] = useState("");
  const [settleReason, setSettleReason] = useState("");
  const [settleValidationError, setSettleValidationError] = useState<
    string | null
  >(null);

  const [confirmBatchOpen, setConfirmBatchOpen] = useState(false);
  const [batchResult, setBatchResult] = useState<ManualPayoutBatchRead | null>(
    null,
  );

  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const batchIdemRef = useRef<string | null>(null);
  const settleIdemRef = useRef<{ signature: string; key: string } | null>(null);

  const pendingQuery = useAdminPendingPayoutsQuery(
    PAGE_SIZE,
    offset,
    viewTab === "pending",
  );
  const allPayoutsQuery = useAdminPayoutsListQuery(
    {
      status: statusFilter || undefined,
      provider: providerFilter || undefined,
      manual_review_required: manualReviewOnly ? true : undefined,
      limit: PAGE_SIZE,
      offset: allOffset,
    },
    viewTab === "all",
  );

  const activeQuery = viewTab === "pending" ? pendingQuery : allPayoutsQuery;
  const activeOffset = viewTab === "pending" ? offset : allOffset;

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
  const prepareBatchMutation = usePrepareManualPayoutBatchMutation();
  const settleManualMutation = useSettleManualPayoutMutation(
    selectedPayoutId ?? undefined,
  );

  const isMutating =
    approveMutation.isPending ||
    cancelMutation.isPending ||
    reconcileMutation.isPending ||
    prepareBatchMutation.isPending ||
    settleManualMutation.isPending;

  const payouts = activeQuery.data?.items ?? [];
  const totalPayouts = activeQuery.data?.total ?? 0;
  const hasPrev = activeOffset > 0;
  const hasNext = activeOffset + payouts.length < totalPayouts;

  const pageTotalPaise = payouts.reduce((sum, p) => sum + p.amount_paise, 0);
  const detailPayout =
    detailQuery.data ?? payouts.find((p) => p.id === selectedPayoutId);

  const openAction = (action: PendingPayoutAction) => {
    setPendingAction(action);
    setCancelReason("");
    setSettleOutcome(
      action?.type === "settle_manual" && action.payout.status === "paid"
        ? "reversed"
        : "paid",
    );
    setBankReference("");
    setSettleReason("");
    setSettleValidationError(null);
    setActionError(null);
    setActionFeedback(null);
  };

  const handlePrepareBatch = async () => {
    if (prepareBatchMutation.isPending) {
      return;
    }
    setActionError(null);
    setActionFeedback(null);
    if (!batchIdemRef.current) {
      batchIdemRef.current = generateIdempotencyKey("manual-batch");
    }
    try {
      const batch = await prepareBatchMutation.mutateAsync({
        idempotencyKey: batchIdemRef.current,
        payload: { limit: 25 },
      });
      batchIdemRef.current = null;
      setConfirmBatchOpen(false);
      setBatchResult(batch);
      setActionFeedback(
        `Prepared manual bank batch ${batch.batch_reference} (${batch.payout_count} payout(s), ${formatInrFromPaise(batch.total_amount_paise)}).`,
      );
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to prepare manual payout batch."),
      );
    }
  };

  const handleConfirmAction = async () => {
    if (!pendingAction || isMutating) {
      return;
    }
    setActionError(null);
    setActionFeedback(null);
    setSettleValidationError(null);

    try {
      if (pendingAction.type === "approve") {
        const updated = await approveMutation.mutateAsync(
          pendingAction.payout.id,
        );
        setActionFeedback(
          `Payout ${formatInrFromPaise(updated.amount_paise)} approved (${updated.status}).`,
        );
      } else if (pendingAction.type === "cancel") {
        const updated = await cancelMutation.mutateAsync({
          id: pendingAction.payout.id,
          payload: cancelReason.trim()
            ? { reason: cancelReason.trim() }
            : undefined,
        });
        setActionFeedback(
          `Payout ${formatInrFromPaise(updated.amount_paise)} cancelled.`,
        );
      } else if (pendingAction.type === "reconcile") {
        const result = await reconcileMutation.mutateAsync(
          pendingAction.payout.id,
        );
        setActionFeedback(
          `Payout reconciliation outcome: ${result.outcome}${result.detail ? ` — ${result.detail}` : ""}`,
        );
      } else if (pendingAction.type === "settle_manual") {
        const parsedReason = adminFinancialReasonSchema.safeParse({
          reason: settleReason,
        });
        if (!parsedReason.success) {
          setSettleValidationError(
            parsedReason.error.issues[0]?.message ??
              "Reason must be at least 10 characters.",
          );
          return;
        }
        if (settleOutcome === "paid" && !bankReference.trim()) {
          setSettleValidationError(
            "Bank reference is required when marking a manual payout as paid.",
          );
          return;
        }
        const signature = `${pendingAction.payout.id}:${settleOutcome}:${bankReference.trim()}:${parsedReason.data.reason}`;
        if (
          !settleIdemRef.current ||
          settleIdemRef.current.signature !== signature
        ) {
          settleIdemRef.current = {
            signature,
            key: generateIdempotencyKey("settle-manual"),
          };
        }
        const settled = await settleManualMutation.mutateAsync({
          id: pendingAction.payout.id,
          idempotencyKey: settleIdemRef.current.key,
          payload: {
            outcome: settleOutcome,
            bank_reference: bankReference.trim() || undefined,
            reason: parsedReason.data.reason,
          },
        });
        settleIdemRef.current = null;
        setActionFeedback(
          `Manual payout ${settled.id.slice(0, 8)} recorded as ${settled.status}.`,
        );
      }
      setPendingAction(null);
      setCancelReason("");
      setBankReference("");
      setSettleReason("");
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
            Manage pending payout approvals, prepare manual bank-transfer
            batches, and record offline settlement outcomes.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="neutral" className="tabular-nums">
            Page Total: {formatInrFromPaise(pageTotalPaise)}
          </Badge>
          <Button
            type="button"
            size="sm"
            variant={viewTab === "pending" ? "default" : "secondary"}
            onClick={() => setViewTab("pending")}
          >
            Pending Queue
          </Button>
          <Button
            type="button"
            size="sm"
            variant={viewTab === "all" ? "default" : "secondary"}
            onClick={() => setViewTab("all")}
          >
            All Payouts
          </Button>
          <Button
            type="button"
            size="sm"
            variant={viewTab === "settlements" ? "default" : "secondary"}
            onClick={() => setViewTab("settlements")}
          >
            Settlement Batches
          </Button>
          <Button
            type="button"
            size="sm"
            disabled={isMutating}
            onClick={() => {
              setConfirmBatchOpen(true);
              setActionError(null);
              setActionFeedback(null);
            }}
          >
            Prepare Manual Batch
          </Button>
        </div>
      </div>

      {viewTab === "settlements" ? (
        <AdminSettlementBatchesPanel />
      ) : (
        <>
      <div
        role="note"
        className="flex items-start gap-2.5 rounded border border-border bg-surface-subtle px-4 py-3 text-body-sm text-foreground"
      >
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden={true} />
        <div>
          <p className="font-medium">Offline Bank-Batch Settlement</p>
          <p className="text-secondary-text">
            Preparing a manual batch or recording a manual settlement updates
            ledger and payout state for offline bank transfers; it does not
            execute automated bank transfers.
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

      {confirmBatchOpen ? (
        <Card className="border-primary/40">
          <CardHeader>
            <CardTitle>Confirm Manual Bank-Batch Preparation</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3 text-body-sm">
            <p className="text-secondary-text">
              This prepares eligible <code className="font-mono">PENDING</code>{" "}
              bank-transfer payouts into a processing batch with an
              idempotency key so they can be settled offline.
            </p>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={prepareBatchMutation.isPending}
                onClick={() => setConfirmBatchOpen(false)}
              >
                Cancel
              </Button>
              <Button
                type="button"
                disabled={prepareBatchMutation.isPending}
                onClick={() => void handlePrepareBatch()}
              >
                {prepareBatchMutation.isPending
                  ? "Preparing..."
                  : "Confirm Prepare Batch"}
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {batchResult ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle>
              Prepared Batch {batchResult.batch_reference}
            </CardTitle>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setBatchResult(null)}
            >
              Dismiss
            </Button>
          </CardHeader>
          <CardContent className="space-y-2 text-body-sm">
            <p>
              Provider: <strong>{batchResult.provider}</strong> · Count:{" "}
              <strong>{batchResult.payout_count}</strong> · Total:{" "}
              <strong className="tabular-nums">
                {formatInrFromPaise(batchResult.total_amount_paise)}
              </strong>
            </p>
          </CardContent>
        </Card>
      ) : null}

      {pendingAction ? (
        <Card className="border-primary/40">
          <CardHeader>
            <CardTitle className="capitalize">
              {pendingAction.type === "settle_manual"
                ? `Manual Settlement (${formatInrFromPaise(pendingAction.payout.amount_paise)})`
                : `Confirm ${pendingAction.type} Payout (${formatInrFromPaise(pendingAction.payout.amount_paise)})`}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <p className="text-body-sm text-secondary-text">
              Payout ID{" "}
              <span className="font-mono">{pendingAction.payout.id}</span> ·
              Provider{" "}
              <span className="font-medium text-foreground">
                {pendingAction.payout.provider}
              </span>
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

            {pendingAction.type === "settle_manual" ? (
              <div className="space-y-3">
                <div>
                  <label
                    htmlFor="manual-settle-outcome"
                    className="mb-1 block text-xs font-medium text-foreground"
                  >
                    Settlement Outcome
                  </label>
                  <select
                    id="manual-settle-outcome"
                    value={settleOutcome}
                    onChange={(e) =>
                      setSettleOutcome(
                        e.target.value as "paid" | "failed" | "reversed",
                      )
                    }
                    className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
                  >
                    <option value="paid">paid (offline transfer succeeded)</option>
                    <option value="failed">failed (release reserved balance)</option>
                    <option value="reversed">reversed (bank returned settled payout)</option>
                  </select>
                </div>
                {settleOutcome === "paid" ? (
                  <div>
                    <label
                      htmlFor="manual-settle-bank-ref"
                      className="mb-1 block text-xs font-medium text-foreground"
                    >
                      Bank Reference (required for paid)
                    </label>
                    <input
                      id="manual-settle-bank-ref"
                      type="text"
                      value={bankReference}
                      onChange={(e) => setBankReference(e.target.value)}
                      placeholder="UTR / NEFT / IMPS reference..."
                      className="flex h-10 w-full rounded border border-border bg-surface px-3 font-mono text-body-sm text-foreground"
                    />
                  </div>
                ) : null}
                <div>
                  <label
                    htmlFor="manual-settle-reason"
                    className="mb-1 block text-xs font-medium text-foreground"
                  >
                    Audit Reason (min 10 characters)
                  </label>
                  <input
                    id="manual-settle-reason"
                    type="text"
                    value={settleReason}
                    onChange={(e) => setSettleReason(e.target.value)}
                    placeholder="Enter administrative settlement reason..."
                    className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
                  />
                </div>
                {settleValidationError ? (
                  <p role="alert" className="text-xs text-danger">
                    {settleValidationError}
                  </p>
                ) : null}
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
                variant={
                  pendingAction.type === "cancel" ||
                  (pendingAction.type === "settle_manual" &&
                    settleOutcome !== "paid")
                    ? "danger"
                    : "default"
                }
                disabled={isMutating}
                onClick={() => void handleConfirmAction()}
              >
                {isMutating
                  ? "Processing..."
                  : pendingAction.type === "settle_manual"
                    ? "Confirm Manual Settlement"
                    : `Confirm ${pendingAction.type}`}
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : null}

      {viewTab === "all" ? (
        <Card>
          <CardContent className="pt-6">
            <div className="flex flex-wrap items-center gap-3">
              <select
                aria-label="Filter payouts by status"
                value={statusFilter}
                onChange={(e) => {
                  setStatusFilter(e.target.value);
                  setAllOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Statuses</option>
                <option value="pending">pending</option>
                <option value="approved">approved</option>
                <option value="processing">processing</option>
                <option value="paid">paid</option>
                <option value="failed">failed</option>
                <option value="reversed">reversed</option>
                <option value="cancelled">cancelled</option>
              </select>
              <select
                aria-label="Filter payouts by provider"
                value={providerFilter}
                onChange={(e) => {
                  setProviderFilter(e.target.value as "" | PayoutProvider);
                  setAllOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Providers</option>
                <option value="bank_transfer">bank_transfer</option>
                <option value="razorpayx">razorpayx</option>
                <option value="fake">fake</option>
              </select>
              <label className="flex items-center gap-1.5 text-xs text-foreground">
                <input
                  type="checkbox"
                  checked={manualReviewOnly}
                  onChange={(e) => {
                    setManualReviewOnly(e.target.checked);
                    setAllOffset(0);
                  }}
                />
                Manual Review Only
              </label>
            </div>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <CreditCard className="h-5 w-5 text-primary" aria-hidden={true} />
            {viewTab === "pending"
              ? "Pending Approval Queue"
              : "All Driver Payouts"}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {activeQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading payouts...
            </p>
          ) : activeQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  activeQuery.error,
                  "Unable to load payouts.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void activeQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : payouts.length === 0 && activeOffset === 0 ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              No payouts found.
            </p>
          ) : (
            <div className="space-y-4">
              {payouts.length === 0 ? (
                <p className="py-8 text-center text-body-sm text-secondary-text">
                  {viewTab === "pending"
                    ? "No more pending payouts on this page. Use Previous to return."
                    : "No more payouts on this page. Use Previous to return."}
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
                        <th className="py-3 pr-4 text-right font-semibold">
                          Amount
                        </th>
                        <th className="py-3 text-right font-semibold">
                          Actions
                        </th>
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
                              <Badge
                                variant={getPayoutStatusVariant(payout.status)}
                              >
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
                                {selectedPayoutId === payout.id
                                  ? "Hide"
                                  : "Details"}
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
                              {payout.provider === "bank_transfer" &&
                              (payout.status === "pending" ||
                                payout.status === "approved" ||
                                payout.status === "processing" ||
                                payout.status === "paid") ? (
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="secondary"
                                  disabled={isMutating}
                                  onClick={() =>
                                    openAction({
                                      type: "settle_manual",
                                      payout,
                                    })
                                  }
                                >
                                  Settle Manual
                                </Button>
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
                  disabled={!hasPrev || activeQuery.isFetching}
                  onClick={() => {
                    if (viewTab === "pending") {
                      setOffset((prev) => Math.max(0, prev - PAGE_SIZE));
                    } else {
                      setAllOffset((prev) => Math.max(0, prev - PAGE_SIZE));
                    }
                  }}
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                  Previous
                </Button>
                <span className="text-xs text-secondary-text">
                  Page {Math.floor(activeOffset / PAGE_SIZE) + 1}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasNext || activeQuery.isFetching}
                  onClick={() => {
                    if (viewTab === "pending") {
                      setOffset((prev) => prev + PAGE_SIZE);
                    } else {
                      setAllOffset((prev) => prev + PAGE_SIZE);
                    }
                  }}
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
              <span className="block text-xs text-secondary-text">
                Gateway Ref
              </span>
              <span className="font-mono text-xs">
                {detailPayout.gateway_payout_id ?? "—"}
              </span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">
                Payout Method ID
              </span>
              <span className="font-mono text-xs">
                {detailPayout.payout_method_id}
              </span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">
                Approved At
              </span>
              <span>{formatDateTime(detailPayout.approved_at)}</span>
            </div>
            <div>
              <span className="block text-xs text-secondary-text">Paid At</span>
              <span>{formatDateTime(detailPayout.paid_at)}</span>
            </div>
          </CardContent>
        </Card>
      ) : null}
        </>
      )}
    </div>
  );
}
