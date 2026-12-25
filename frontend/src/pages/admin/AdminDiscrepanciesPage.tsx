import { useRef, useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminDiscrepanciesListQuery,
  useAdminDiscrepancyDetailQuery,
  useResolveAdminDiscrepancyMutation,
} from "@/hooks/admin";
import { adminFinancialReasonSchema } from "@/lib/adminValidation";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type {
  DiscrepancyResolveAction,
  FinancialDiscrepancyRead,
} from "@/types/admin";

const PAGE_SIZE = 20;

function generateIdempotencyKey(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `disc-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function getSeverityVariant(
  severity: string,
): "danger" | "warning" | "neutral" {
  switch (severity) {
    case "critical":
    case "high":
      return "danger";
    case "medium":
      return "warning";
    default:
      return "neutral";
  }
}

function getStatusVariant(
  status: string,
): "danger" | "success" | "neutral" {
  switch (status) {
    case "open":
      return "danger";
    case "resolved":
      return "success";
    default:
      return "neutral";
  }
}

export function AdminDiscrepanciesPage() {
  const [offset, setOffset] = useState(0);
  const [discStatus, setDiscStatus] = useState("open");
  const [severity, setSeverity] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [resolveAction, setResolveAction] =
    useState<DiscrepancyResolveAction>("confirm_resolved");
  const [resolveReason, setResolveReason] = useState("");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [resolveFeedback, setResolveFeedback] = useState<string | null>(null);

  const idempotencyRef = useRef<{ signature: string; key: string } | null>(null);

  const discrepanciesQuery = useAdminDiscrepanciesListQuery(
    {
      disc_status: discStatus || undefined,
      severity: severity || undefined,
      limit: PAGE_SIZE,
      offset,
    },
    true,
  );
  const detailQuery = useAdminDiscrepancyDetailQuery(
    selectedId ?? undefined,
    Boolean(selectedId),
  );
  const resolveMutation = useResolveAdminDiscrepancyMutation(
    selectedId ?? undefined,
  );

  const discrepancies = discrepanciesQuery.data?.items ?? [];
  const totalDiscrepancies = discrepanciesQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + discrepancies.length < totalDiscrepancies;

  const activeItem: FinancialDiscrepancyRead | undefined =
    detailQuery.data ?? discrepancies.find((d) => d.id === selectedId);

  const deltaPaise =
    activeItem &&
    typeof activeItem.expected_amount_paise === "number" &&
    typeof activeItem.actual_amount_paise === "number"
      ? activeItem.expected_amount_paise - activeItem.actual_amount_paise
      : null;

  const handleResolveSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedId || resolveMutation.isPending) {
      return;
    }
    setValidationError(null);
    setResolveFeedback(null);

    const parsed = adminFinancialReasonSchema.safeParse({
      reason: resolveReason,
    });
    if (!parsed.success) {
      setValidationError(
        parsed.error.issues[0]?.message ??
          "Reason must be at least 10 characters.",
      );
      return;
    }

    const signature = `${selectedId}:${resolveAction}:${parsed.data.reason}`;
    if (
      !idempotencyRef.current ||
      idempotencyRef.current.signature !== signature
    ) {
      idempotencyRef.current = {
        signature,
        key: generateIdempotencyKey(),
      };
    }

    try {
      const updated = await resolveMutation.mutateAsync({
        id: selectedId,
        payload: {
          action: resolveAction,
          reason: parsed.data.reason,
        },
        idempotencyKey: idempotencyRef.current.key,
      });
      idempotencyRef.current = null;
      setResolveReason("");
      setResolveFeedback(
        `Discrepancy ${updated.id.slice(0, 8)} marked ${updated.status} (${updated.resolution_action ?? resolveAction}).`,
      );
    } catch {
      // Keep idempotencyRef.current intact for retry
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="font-heading text-2xl font-bold text-foreground">
          Reconciliation Discrepancies
        </h1>
        <p className="text-body-sm text-secondary-text">
          Investigate expected vs. recorded ledger mismatches and apply audited resolutions.
        </p>
      </div>

      {/* Filters */}
      <Card>
        <CardContent className="pt-6">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label
                htmlFor="disc-status-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Status
              </label>
              <select
                id="disc-status-filter"
                value={discStatus}
                onChange={(e) => {
                  setDiscStatus(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Statuses</option>
                <option value="open">Open</option>
                <option value="resolved">Resolved</option>
                <option value="dismissed">Dismissed</option>
              </select>
            </div>
            <div>
              <label
                htmlFor="disc-severity-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Severity
              </label>
              <select
                id="disc-severity-filter"
                value={severity}
                onChange={(e) => {
                  setSeverity(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Severities</option>
                <option value="critical">Critical</option>
                <option value="high">High</option>
                <option value="medium">Medium</option>
                <option value="low">Low</option>
              </select>
            </div>
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-12">
        {/* Left List */}
        <Card className="lg:col-span-7">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <AlertTriangle className="h-5 w-5 text-danger" aria-hidden={true} />
              Discrepancy Queue
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {discrepanciesQuery.isLoading ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                Loading discrepancies...
              </p>
            ) : discrepanciesQuery.isError ? (
              <div
                role="alert"
                className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
              >
                <span>
                  {extractApiErrorMessage(
                    discrepanciesQuery.error,
                    "Unable to load discrepancies.",
                  )}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void discrepanciesQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : discrepancies.length === 0 && offset === 0 ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                No discrepancies match the selected filters.
              </p>
            ) : (
              <div className="space-y-4">
                {discrepancies.length === 0 ? (
                  <p className="py-8 text-center text-body-sm text-secondary-text">
                    No more discrepancies on this page. Use Previous to return.
                  </p>
                ) : (
                  <div className="divide-y divide-border">
                    {discrepancies.map((item) => {
                      const isSelected = selectedId === item.id;
                      const itemDelta =
                        typeof item.expected_amount_paise === "number" &&
                        typeof item.actual_amount_paise === "number"
                          ? item.expected_amount_paise - item.actual_amount_paise
                          : null;
                      return (
                        <button
                          key={item.id}
                          type="button"
                          onClick={() => {
                            setSelectedId(item.id);
                            setValidationError(null);
                            setResolveFeedback(null);
                          }}
                          className={`flex w-full items-center justify-between gap-3 rounded p-3 text-left transition-colors ${
                            isSelected
                              ? "bg-primary-container/30"
                              : "hover:bg-surface-subtle"
                          }`}
                        >
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-xs font-semibold text-foreground">
                                {item.discrepancy_code}
                              </span>
                              <Badge variant={getSeverityVariant(item.severity)}>
                                {item.severity}
                              </Badge>
                              <Badge variant={getStatusVariant(item.status)}>
                                {item.status}
                              </Badge>
                            </div>
                            <p className="font-mono text-xs text-secondary-text">
                              {item.entity_type}: {item.entity_id}
                            </p>
                          </div>
                          <div className="text-right">
                            <span className="text-sm font-semibold tabular-nums text-foreground">
                              {itemDelta !== null
                                ? formatInrFromPaise(itemDelta)
                                : "—"}
                            </span>
                            <span className="block text-[11px] text-secondary-text">
                              Seen {item.occurrence_count}x
                            </span>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}

                <div className="flex items-center justify-between border-t border-border pt-4">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={!hasPrev || discrepanciesQuery.isFetching}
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
                    disabled={!hasNext || discrepanciesQuery.isFetching}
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

        {/* Right Investigation Panel */}
        <Card className="lg:col-span-5">
          <CardHeader>
            <CardTitle>
              {activeItem
                ? `Investigate ${activeItem.id.slice(0, 8)}`
                : "Select a Discrepancy"}
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-4">
            {!activeItem ? (
              <p className="py-8 text-center text-body-sm text-secondary-text">
                Select a discrepancy row from the left queue to inspect amounts and apply a resolution.
              </p>
            ) : (
              <>
                <div className="grid grid-cols-2 gap-3 text-body-sm">
                  <div className="rounded border border-border bg-surface-subtle/50 p-3">
                    <span className="block text-xs text-secondary-text">
                      Expected Amount
                    </span>
                    <span className="mt-0.5 block font-semibold tabular-nums text-foreground">
                      {typeof activeItem.expected_amount_paise === "number"
                        ? formatInrFromPaise(activeItem.expected_amount_paise)
                        : "—"}
                    </span>
                  </div>
                  <div className="rounded border border-border bg-surface-subtle/50 p-3">
                    <span className="block text-xs text-secondary-text">
                      Actual Amount
                    </span>
                    <span className="mt-0.5 block font-semibold tabular-nums text-foreground">
                      {typeof activeItem.actual_amount_paise === "number"
                        ? formatInrFromPaise(activeItem.actual_amount_paise)
                        : "—"}
                    </span>
                  </div>
                </div>

                {deltaPaise !== null ? (
                  <div className="rounded border border-border p-3 text-body-sm">
                    <span className="text-xs text-secondary-text">Delta (Expected − Actual): </span>
                    <span className="font-semibold tabular-nums text-foreground">
                      {formatInrFromPaise(deltaPaise)}
                    </span>
                  </div>
                ) : null}

                {resolveFeedback ? (
                  <div
                    role="status"
                    className="flex items-center gap-2 rounded border border-success/30 bg-success-container p-3 text-body-sm text-success-on-container"
                  >
                    <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden={true} />
                    <span>{resolveFeedback}</span>
                  </div>
                ) : null}

                {resolveMutation.isError ? (
                  <div
                    role="alert"
                    className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
                  >
                    <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
                    <span>
                      {extractApiErrorMessage(
                        resolveMutation.error,
                        "Unable to resolve discrepancy.",
                      )}
                    </span>
                  </div>
                ) : null}

                {activeItem.status === "open" ? (
                  <form onSubmit={handleResolveSubmit} className="space-y-3" noValidate>
                    <div>
                      <label
                        htmlFor="resolve-action-select"
                        className="mb-1 block text-xs font-medium text-foreground"
                      >
                        Resolution Action
                      </label>
                      <select
                        id="resolve-action-select"
                        value={resolveAction}
                        onChange={(e) =>
                          setResolveAction(
                            e.target.value as DiscrepancyResolveAction,
                          )
                        }
                        className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
                      >
                        <option value="confirm_resolved">Confirm Resolved</option>
                        <option value="repair_missing_earning">
                          Repair Missing Earning
                        </option>
                        <option value="repair_missing_reversal">
                          Repair Missing Reversal
                        </option>
                        <option value="dismiss">Dismiss</option>
                      </select>
                    </div>

                    <div>
                      <label
                        htmlFor="resolve-reason-input"
                        className="mb-1 block text-xs font-medium text-foreground"
                      >
                        Resolution Note (10–500 characters)
                      </label>
                      <textarea
                        id="resolve-reason-input"
                        rows={3}
                        value={resolveReason}
                        onChange={(e) => setResolveReason(e.target.value)}
                        placeholder="Document financial verification and resolution rationale..."
                        className="w-full rounded border border-border bg-surface p-3 text-body-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/20"
                      />
                      {validationError ? (
                        <p role="alert" className="mt-1 text-xs text-danger">
                          {validationError}
                        </p>
                      ) : null}
                    </div>

                    <Button
                      type="submit"
                      disabled={resolveMutation.isPending}
                      className="w-full"
                    >
                      {resolveMutation.isPending
                        ? "Resolving..."
                        : "Mark Discrepancy Resolved"}
                    </Button>
                  </form>
                ) : (
                  <div className="rounded border border-border bg-surface-subtle/50 p-3 text-body-sm">
                    <p className="font-medium text-foreground">
                      Status: <span className="capitalize">{activeItem.status}</span>
                    </p>
                    <p className="mt-1 text-xs text-secondary-text">
                      Action: {activeItem.resolution_action ?? "—"} · Reason:{" "}
                      {activeItem.resolution_reason ?? "—"}
                    </p>
                  </div>
                )}
              </>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
