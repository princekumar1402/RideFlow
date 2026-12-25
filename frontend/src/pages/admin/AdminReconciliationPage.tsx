import { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  RefreshCw,
  Scale,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminReconciliationRunDetailQuery,
  useAdminReconciliationRunsListQuery,
  useTriggerAdminReconciliationRunMutation,
} from "@/hooks/admin";
import { extractApiErrorMessage } from "@/lib/validation";
import type { ReconciliationRunExecuteResponse } from "@/types/admin";

const PAGE_SIZE = 20;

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

function getRunStatusVariant(
  status: string,
): "success" | "warning" | "danger" | "primary" | "neutral" {
  switch (status) {
    case "completed":
      return "success";
    case "completed_with_errors":
      return "warning";
    case "failed":
      return "danger";
    case "running":
      return "primary";
    default:
      return "neutral";
  }
}

export function AdminReconciliationPage() {
  const [offset, setOffset] = useState(0);
  const [runStatus, setRunStatus] = useState("");
  const [runType, setRunType] = useState("");
  const [dryRun, setDryRun] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [lastTriggerResult, setLastTriggerResult] =
    useState<ReconciliationRunExecuteResponse | null>(null);

  const runsQuery = useAdminReconciliationRunsListQuery(
    {
      run_status: runStatus || undefined,
      run_type: runType || undefined,
      limit: PAGE_SIZE,
      offset,
    },
    true,
  );
  const runDetailQuery = useAdminReconciliationRunDetailQuery(
    selectedRunId ?? undefined,
    Boolean(selectedRunId),
  );
  const triggerMutation = useTriggerAdminReconciliationRunMutation();

  const runs = runsQuery.data?.items ?? [];
  const totalRuns = runsQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + runs.length < totalRuns;

  const handleTriggerRun = async () => {
    if (triggerMutation.isPending) {
      return;
    }
    setLastTriggerResult(null);
    try {
      const result = await triggerMutation.mutateAsync({ dry_run: dryRun });
      setLastTriggerResult(result);
    } catch {
      // Surfaced via triggerMutation.error
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-foreground">
            Financial Reconciliation
          </h1>
          <p className="text-body-sm text-secondary-text">
            Monitor reconciliation runs, inspect detected findings, or execute a manual run.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Link
            to="/admin/reconciliation/discrepancies"
            className="inline-flex h-10 items-center justify-center rounded border border-border bg-surface px-4 text-label-lg text-foreground hover:bg-surface-subtle"
          >
            View Discrepancies
          </Link>
          <label className="flex items-center gap-2 text-body-sm text-foreground">
            <input
              type="checkbox"
              checked={dryRun}
              onChange={(e) => setDryRun(e.target.checked)}
              className="h-4 w-4 rounded border-border"
            />
            Dry Run
          </label>
          <Button
            type="button"
            disabled={triggerMutation.isPending}
            onClick={() => void handleTriggerRun()}
          >
            <RefreshCw
              className={`h-4 w-4 ${triggerMutation.isPending ? "animate-spin" : ""}`}
              aria-hidden={true}
            />
            {triggerMutation.isPending
              ? "Running..."
              : "Trigger Reconciliation Run"}
          </Button>
        </div>
      </div>

      {triggerMutation.isError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-4 py-3 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
          <span>
            {extractApiErrorMessage(
              triggerMutation.error,
              "Unable to execute reconciliation run.",
            )}
          </span>
        </div>
      ) : null}

      {lastTriggerResult ? (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded border border-success/30 bg-success-container px-4 py-3 text-body-sm text-success-on-container"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden={true} />
            <span>
              Reconciliation {lastTriggerResult.dry_run ? "(dry run) " : ""}
              finished with status <strong>{lastTriggerResult.status}</strong> ·{" "}
              {lastTriggerResult.findings.length} finding(s) detected.
            </span>
          </div>
          {lastTriggerResult.run_id ? (
            <span className="font-mono text-xs">{lastTriggerResult.run_id}</span>
          ) : null}
        </div>
      ) : null}

      {/* Filters */}
      <Card>
        <CardContent className="pt-6">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label
                htmlFor="recon-status-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Run Status
              </label>
              <select
                id="recon-status-filter"
                value={runStatus}
                onChange={(e) => {
                  setRunStatus(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Statuses</option>
                <option value="completed">Completed</option>
                <option value="completed_with_errors">Completed with Errors</option>
                <option value="running">Running</option>
                <option value="failed">Failed</option>
              </select>
            </div>
            <div>
              <label
                htmlFor="recon-type-filter"
                className="mb-1 block text-xs font-medium text-secondary-text"
              >
                Run Type
              </label>
              <select
                id="recon-type-filter"
                value={runType}
                onChange={(e) => {
                  setRunType(e.target.value);
                  setOffset(0);
                }}
                className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
              >
                <option value="">All Types</option>
                <option value="manual">Manual</option>
                <option value="scheduled">Scheduled</option>
              </select>
            </div>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Scale className="h-5 w-5 text-primary" aria-hidden={true} />
            Reconciliation Runs
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          {runsQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading reconciliation runs...
            </p>
          ) : runsQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  runsQuery.error,
                  "Unable to load reconciliation runs.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void runsQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : runs.length === 0 && offset === 0 ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              No financial reconciliation runs found.
            </p>
          ) : (
            <div className="space-y-4">
              {runs.length === 0 ? (
                <p className="py-8 text-center text-body-sm text-secondary-text">
                  No more reconciliation runs on this page. Use Previous to return.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-body-sm">
                    <thead>
                      <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                        <th className="py-3 pr-4 font-semibold">Run ID</th>
                        <th className="py-3 pr-4 font-semibold">Type</th>
                        <th className="py-3 pr-4 font-semibold">Window</th>
                        <th className="py-3 pr-4 font-semibold">Summary Counts</th>
                        <th className="py-3 pr-4 font-semibold">Status</th>
                        <th className="py-3 text-right font-semibold">Action</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {runs.map((run) => (
                        <tr key={run.id}>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <div className="font-mono text-xs text-foreground">
                              {run.id.slice(0, 8)}
                            </div>
                            <div className="text-[11px] text-secondary-text">
                              {formatDateTime(run.started_at)}
                            </div>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 capitalize text-foreground">
                            {run.run_type}
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text tabular-nums">
                            {run.lookback_hours}h · batch {run.batch_size}
                          </td>
                          <td className="py-3 pr-4">
                            {run.summary_counts &&
                            Object.keys(run.summary_counts).length > 0 ? (
                              <div className="flex flex-wrap gap-1.5">
                                {Object.entries(run.summary_counts).map(([k, v]) => (
                                  <Badge key={k} variant="neutral" className="tabular-nums">
                                    {k}: {v}
                                  </Badge>
                                ))}
                              </div>
                            ) : (
                              <span className="text-secondary-text">—</span>
                            )}
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <Badge variant={getRunStatusVariant(run.status)}>
                              {run.status}
                            </Badge>
                          </td>
                          <td className="whitespace-nowrap py-3 text-right">
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              onClick={() =>
                                setSelectedRunId((prev) =>
                                  prev === run.id ? null : run.id,
                                )
                              }
                            >
                              {selectedRunId === run.id ? "Hide" : "Inspect"}
                            </Button>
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
                  disabled={!hasPrev || runsQuery.isFetching}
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
                  disabled={!hasNext || runsQuery.isFetching}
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

      {selectedRunId && runDetailQuery.data ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Run Detail</CardTitle>
              <p className="font-mono text-xs text-secondary-text">
                {runDetailQuery.data.id}
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setSelectedRunId(null)}
            >
              Close
            </Button>
          </CardHeader>
          <CardContent className="space-y-3 text-body-sm">
            {runDetailQuery.data.error_description ? (
              <div
                role="alert"
                className="rounded border border-danger/30 bg-danger-container p-3 text-danger-on-container"
              >
                {runDetailQuery.data.error_description}
              </div>
            ) : null}
            <p className="text-secondary-text">
              Observed findings linked to this run:{" "}
              <strong className="text-foreground">
                {runDetailQuery.data.findings.length}
              </strong>
            </p>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
