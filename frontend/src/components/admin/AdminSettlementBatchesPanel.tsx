import { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Layers,
  RefreshCw,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminSettlementBatchDetailQuery,
  useAdminSettlementBatchesQuery,
  useCreateAdminSettlementBatchMutation,
  useRetryAdminSettlementBatchMutation,
} from "@/hooks/admin";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type {
  SettlementBatchCreateRequest,
  SettlementBatchItemStatus,
  SettlementBatchStatus,
} from "@/types/admin";
import type { PayoutProvider } from "@/types/driver";

const PAGE_SIZE = 20;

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

function getBatchStatusVariant(
  status: SettlementBatchStatus,
): "success" | "warning" | "danger" | "primary" | "neutral" {
  switch (status) {
    case "completed":
      return "success";
    case "partially_failed":
      return "warning";
    case "failed":
      return "danger";
    case "processing":
      return "primary";
    default:
      return "neutral";
  }
}

function getItemStatusVariant(
  status: SettlementBatchItemStatus,
): "success" | "warning" | "danger" | "primary" | "neutral" {
  switch (status) {
    case "paid":
      return "success";
    case "failed":
      return "danger";
    case "processing":
      return "primary";
    case "skipped":
      return "warning";
    default:
      return "neutral";
  }
}

export function AdminSettlementBatchesPanel() {
  const [offset, setOffset] = useState(0);
  const [statusFilter, setStatusFilter] = useState<"" | SettlementBatchStatus>("");
  const [providerFilter, setProviderFilter] = useState<"" | PayoutProvider>("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [selectedBatchId, setSelectedBatchId] = useState<string | null>(null);

  const [payoutIdsInput, setPayoutIdsInput] = useState("");
  const [notesInput, setNotesInput] = useState("");
  const [confirmCreateOpen, setConfirmCreateOpen] = useState(false);
  const [confirmRetryBatchId, setConfirmRetryBatchId] = useState<string | null>(null);

  const [feedback, setFeedback] = useState<string | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  const batchesQuery = useAdminSettlementBatchesQuery({
    status: statusFilter || undefined,
    provider: providerFilter || undefined,
    created_from: dateFrom ? `${dateFrom}T00:00:00Z` : undefined,
    created_to: dateTo ? `${dateTo}T23:59:59Z` : undefined,
    limit: PAGE_SIZE,
    offset,
  });

  const detailQuery = useAdminSettlementBatchDetailQuery(
    selectedBatchId ?? undefined,
    Boolean(selectedBatchId),
  );

  const createBatchMutation = useCreateAdminSettlementBatchMutation();
  const retryBatchMutation = useRetryAdminSettlementBatchMutation();

  const batches = batchesQuery.data?.items ?? [];
  const totalBatches = batchesQuery.data?.total ?? 0;
  const isMutating = createBatchMutation.isPending || retryBatchMutation.isPending;

  const parsedPayoutIds = payoutIdsInput
    .split(/[\s,]+/)
    .map((v) => v.trim())
    .filter(Boolean);

  const handleConfirmCreateBatch = async () => {
    setFeedback(null);
    setErrorMessage(null);
    const payload: SettlementBatchCreateRequest = {
      ...(parsedPayoutIds.length > 0 ? { payout_ids: parsedPayoutIds } : {}),
      ...(notesInput.trim() ? { notes: notesInput.trim() } : {}),
    };
    try {
      const created = await createBatchMutation.mutateAsync({
        idempotencyKey: generateIdempotencyKey("settlement-batch"),
        payload,
      });
      setSelectedBatchId(created.id);
      setConfirmCreateOpen(false);
      setPayoutIdsInput("");
      setNotesInput("");
      setFeedback(
        `Settlement batch ${created.batch_reference} (${created.status}) processed ${created.total_payouts_count} item(s).`,
      );
    } catch (err) {
      setErrorMessage(
        extractApiErrorMessage(err, "Unable to create settlement batch."),
      );
    }
  };

  const handleConfirmRetryBatch = async () => {
    if (!confirmRetryBatchId) {
      return;
    }
    setFeedback(null);
    setErrorMessage(null);
    try {
      const retried = await retryBatchMutation.mutateAsync({
        batchId: confirmRetryBatchId,
        idempotencyKey: generateIdempotencyKey("settlement-retry"),
      });
      setSelectedBatchId(retried.id);
      setConfirmRetryBatchId(null);
      setFeedback(
        `Retried failed items in batch ${retried.batch_reference}: ${retried.succeeded_count} succeeded, ${retried.failed_count} failed.`,
      );
    } catch (err) {
      setErrorMessage(
        extractApiErrorMessage(err, "Unable to retry failed settlement items."),
      );
    }
  };

  return (
    <div className="space-y-6">
      {feedback ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-gutter-md py-3 text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedback}</span>
        </div>
      ) : null}

      {errorMessage ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-gutter-md py-3 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{errorMessage}</span>
        </div>
      ) : null}

      {/* Create Settlement Batch Card */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Layers className="h-5 w-5 text-primary" aria-hidden="true" />
            <span>Create Settlement Batch</span>
          </CardTitle>
          <p className="text-body-sm text-secondary-text">
            Sweep eligible driver balances (above minimum payout threshold with
            verified payout method) or target explicit pending payout IDs.
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="settlement-payout-ids"
                className="text-label-sm text-foreground"
              >
                Explicit Payout IDs (optional, comma or newline separated)
              </label>
              <input
                id="settlement-payout-ids"
                type="text"
                value={payoutIdsInput}
                onChange={(e) => setPayoutIdsInput(e.target.value)}
                placeholder="Leave blank for eligible-driver sweep"
                className="h-10 rounded border border-border bg-surface px-3 text-body-sm text-foreground focus:border-primary focus:outline-none"
              />
            </div>
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="settlement-notes"
                className="text-label-sm text-foreground"
              >
                Batch Notes (optional)
              </label>
              <input
                id="settlement-notes"
                type="text"
                maxLength={500}
                value={notesInput}
                onChange={(e) => setNotesInput(e.target.value)}
                placeholder="e.g. Daily evening settlement sweep"
                className="h-10 rounded border border-border bg-surface px-3 text-body-sm text-foreground focus:border-primary focus:outline-none"
              />
            </div>
          </div>

          <div className="flex items-center justify-end">
            <Button
              type="button"
              disabled={isMutating}
              onClick={() => {
                setFeedback(null);
                setErrorMessage(null);
                setConfirmCreateOpen(true);
              }}
            >
              Create Settlement Batch
            </Button>
          </div>

          {confirmCreateOpen ? (
            <div
              role="alertdialog"
              aria-labelledby="confirm-create-batch-title"
              className="flex flex-col justify-between gap-3 rounded border border-warning/30 bg-warning-container p-4 sm:flex-row sm:items-center"
            >
              <div>
                <p
                  id="confirm-create-batch-title"
                  className="text-label-lg text-warning-on-container"
                >
                  Confirm settlement batch execution?
                </p>
                <p className="text-body-sm text-warning-on-container">
                  {parsedPayoutIds.length > 0
                    ? `This will process ${parsedPayoutIds.length} explicit payout ID(s) with a fresh Idempotency-Key.`
                    : "This will sweep eligible driver balances and submit payouts via the configured provider."}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  disabled={isMutating}
                  onClick={() => setConfirmCreateOpen(false)}
                >
                  Cancel
                </Button>
                <Button
                  type="button"
                  size="sm"
                  disabled={isMutating}
                  onClick={() => void handleConfirmCreateBatch()}
                >
                  {createBatchMutation.isPending
                    ? "Processing Batch..."
                    : "Confirm Batch"}
                </Button>
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Settlement Batch List Card */}
      <Card>
        <CardHeader>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <CardTitle>Settlement Batches</CardTitle>
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter batches by status"
                value={statusFilter}
                onChange={(e) => {
                  setOffset(0);
                  setStatusFilter(e.target.value as "" | SettlementBatchStatus);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground"
              >
                <option value="">All Statuses</option>
                <option value="created">Created</option>
                <option value="processing">Processing</option>
                <option value="completed">Completed</option>
                <option value="partially_failed">Partially Failed</option>
                <option value="failed">Failed</option>
              </select>

              <select
                aria-label="Filter batches by provider"
                value={providerFilter}
                onChange={(e) => {
                  setOffset(0);
                  setProviderFilter(e.target.value as "" | PayoutProvider);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground"
              >
                <option value="">All Providers</option>
                <option value="fake">Simulated (Fake)</option>
                <option value="bank_transfer">Bank Transfer</option>
              </select>

              <input
                aria-label="Batch date from"
                type="date"
                value={dateFrom}
                onChange={(e) => {
                  setOffset(0);
                  setDateFrom(e.target.value);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground"
              />
              <input
                aria-label="Batch date to"
                type="date"
                value={dateTo}
                onChange={(e) => {
                  setOffset(0);
                  setDateTo(e.target.value);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground"
              />
              {(statusFilter || providerFilter || dateFrom || dateTo) ? (
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setOffset(0);
                    setStatusFilter("");
                    setProviderFilter("");
                    setDateFrom("");
                    setDateTo("");
                  }}
                >
                  Clear Filters
                </Button>
              ) : null}
            </div>
          </div>
        </CardHeader>
        <CardContent>
          {batchesQuery.isLoading ? (
            <div
              aria-busy="true"
              aria-label="Loading settlement batches"
              className="space-y-3 py-4"
            >
              <div className="h-10 w-full animate-pulse rounded bg-surface-subtle" />
              <div className="h-10 w-full animate-pulse rounded bg-surface-subtle" />
            </div>
          ) : batchesQuery.isError ? (
            <div
              role="alert"
              className="flex flex-col justify-between gap-3 rounded border border-danger/30 bg-danger-container p-4 sm:flex-row sm:items-center"
            >
              <span className="text-body-sm text-danger-on-container">
                {extractApiErrorMessage(
                  batchesQuery.error,
                  "Unable to load settlement batches.",
                )}
              </span>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => void batchesQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : batches.length === 0 ? (
            <p className="py-8 text-center text-body-sm text-secondary-text">
              No settlement batches found.
            </p>
          ) : (
            <div className="space-y-4">
              <div className="overflow-x-auto">
                <table className="w-full min-w-[780px] border-collapse text-left text-body-sm">
                  <thead>
                    <tr className="border-b border-border text-label-sm text-secondary-text">
                      <th className="py-2 pr-3">Batch Reference</th>
                      <th className="py-2 pr-3">Created</th>
                      <th className="py-2 pr-3">Provider</th>
                      <th className="py-2 pr-3">Payouts</th>
                      <th className="py-2 pr-3">Succeeded / Failed</th>
                      <th className="py-2 pr-3">Total Amount</th>
                      <th className="py-2 pr-3">Status</th>
                      <th className="py-2 text-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {batches.map((batch) => (
                      <tr
                        key={batch.id}
                        className="border-b border-border/60 last:border-0"
                      >
                        <td className="py-3 pr-3 font-mono text-mono-sm text-foreground">
                          {batch.batch_reference}
                        </td>
                        <td className="py-3 pr-3 text-secondary-text">
                          {formatDateTime(batch.created_at)}
                        </td>
                        <td className="py-3 pr-3 capitalize">{batch.provider}</td>
                        <td className="py-3 pr-3 tabular-nums">
                          {batch.total_payouts_count}
                        </td>
                        <td className="py-3 pr-3 tabular-nums">
                          <span className="text-success">{batch.succeeded_count}</span>
                          {" / "}
                          <span
                            className={
                              batch.failed_count > 0
                                ? "font-semibold text-danger"
                                : "text-secondary-text"
                            }
                          >
                            {batch.failed_count}
                          </span>
                        </td>
                        <td className="py-3 pr-3 font-semibold tabular-nums">
                          {formatInrFromPaise(batch.total_amount_paise)}
                        </td>
                        <td className="py-3 pr-3">
                          <Badge variant={getBatchStatusVariant(batch.status)}>
                            {batch.status}
                          </Badge>
                        </td>
                        <td className="py-3 text-right">
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            onClick={() => setSelectedBatchId(batch.id)}
                          >
                            View Details
                          </Button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex items-center justify-between border-t border-border pt-3 text-body-sm text-secondary-text">
                <span>
                  Showing {offset + 1}–{offset + batches.length} of{" "}
                  {totalBatches}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                  >
                    <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Previous</span>
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={offset + batches.length >= totalBatches}
                    onClick={() => setOffset(offset + PAGE_SIZE)}
                  >
                    <span>Next</span>
                    <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                  </Button>
                </div>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Selected Batch Detail Card */}
      {selectedBatchId ? (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle>
                  Batch Detail:{" "}
                  <span className="font-mono text-mono-sm">
                    {detailQuery.data?.batch_reference ?? selectedBatchId.slice(0, 8)}
                  </span>
                </CardTitle>
                {detailQuery.data?.notes ? (
                  <p className="mt-1 text-body-sm text-secondary-text">
                    Notes: {detailQuery.data.notes}
                  </p>
                ) : null}
              </div>
              <div className="flex items-center gap-2">
                {detailQuery.data && detailQuery.data.failed_count > 0 ? (
                  <Button
                    type="button"
                    size="sm"
                    disabled={isMutating}
                    onClick={() => {
                      setFeedback(null);
                      setErrorMessage(null);
                      setConfirmRetryBatchId(detailQuery.data!.id);
                    }}
                  >
                    <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>Retry Failed Items</span>
                  </Button>
                ) : null}
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setSelectedBatchId(null);
                    setConfirmRetryBatchId(null);
                  }}
                >
                  Close
                </Button>
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            {confirmRetryBatchId === selectedBatchId ? (
              <div
                role="alertdialog"
                aria-labelledby="confirm-retry-batch-title"
                className="flex flex-col justify-between gap-3 rounded border border-warning/30 bg-warning-container p-4 sm:flex-row sm:items-center"
              >
                <div>
                  <p
                    id="confirm-retry-batch-title"
                    className="text-label-lg text-warning-on-container"
                  >
                    Retry failed items in this batch?
                  </p>
                  <p className="text-body-sm text-warning-on-container">
                    Only failed items will be retried using a fresh Idempotency-Key.
                    Already paid items are never retried.
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    disabled={retryBatchMutation.isPending}
                    onClick={() => setConfirmRetryBatchId(null)}
                  >
                    Cancel
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    disabled={retryBatchMutation.isPending}
                    onClick={() => void handleConfirmRetryBatch()}
                  >
                    {retryBatchMutation.isPending
                      ? "Retrying..."
                      : "Confirm Retry"}
                  </Button>
                </div>
              </div>
            ) : null}

            {detailQuery.isLoading ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                Loading batch details...
              </p>
            ) : detailQuery.isError ? (
              <div
                role="alert"
                className="rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
              >
                {extractApiErrorMessage(
                  detailQuery.error,
                  "Unable to load settlement batch details.",
                )}
              </div>
            ) : detailQuery.data ? (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[720px] border-collapse text-left text-body-sm">
                  <thead>
                    <tr className="border-b border-border text-label-sm text-secondary-text">
                      <th className="py-2 pr-3">Driver Profile ID</th>
                      <th className="py-2 pr-3">Payout ID</th>
                      <th className="py-2 pr-3">Amount</th>
                      <th className="py-2 pr-3">Item Status</th>
                      <th className="py-2">Error Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {detailQuery.data.items.map((item) => (
                      <tr
                        key={item.id}
                        className="border-b border-border/60 last:border-0"
                      >
                        <td className="py-2.5 pr-3 font-mono text-mono-sm">
                          {item.driver_profile_id}
                        </td>
                        <td className="py-2.5 pr-3 font-mono text-mono-sm">
                          {item.payout_id}
                        </td>
                        <td className="py-2.5 pr-3 font-semibold tabular-nums">
                          {formatInrFromPaise(item.amount_paise)}
                        </td>
                        <td className="py-2.5 pr-3">
                          <Badge variant={getItemStatusVariant(item.item_status)}>
                            {item.item_status}
                          </Badge>
                        </td>
                        <td className="py-2.5 text-danger">
                          {item.error_message ?? "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
