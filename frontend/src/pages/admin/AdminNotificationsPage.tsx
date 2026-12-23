import { useRef, useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  Bell,
  CheckCircle2,
  RefreshCw,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminNotificationAttemptsQuery,
  useAdminNotificationDeliveriesQuery,
  useAdminNotificationDeliveryDetailQuery,
  useAdminNotificationSummaryQuery,
  useResolveUncertainAdminNotificationMutation,
  useRetryAdminNotificationMutation,
} from "@/hooks/admin";
import { adminFinancialReasonSchema } from "@/lib/adminValidation";
import { extractApiErrorMessage } from "@/lib/validation";
import type {
  AdminDeliverySummaryRead,
  AdminUncertainResolution,
} from "@/types/admin";

const PAGE_SIZE = 20;

type ActiveTab = "deliveries" | "attempts";
type PendingNotifAction =
  | { type: "retry"; delivery: AdminDeliverySummaryRead }
  | { type: "resolve_uncertain"; delivery: AdminDeliverySummaryRead }
  | null;

function generateIdempotencyKey(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return `notif-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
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

function getDeliveryStatusVariant(
  status: string,
): "success" | "warning" | "danger" | "primary" | "neutral" {
  switch (status) {
    case "sent":
    case "delivered":
      return "success";
    case "retryable":
    case "pending":
    case "uncertain_manual_review":
      return "warning";
    case "failed":
    case "dead_letter":
      return "danger";
    default:
      return "neutral";
  }
}

export function AdminNotificationsPage() {
  const [lookbackHours, setLookbackHours] = useState(24);
  const [activeTab, setActiveTab] = useState<ActiveTab>("deliveries");
  const [deliveryOffset, setDeliveryOffset] = useState(0);
  const [attemptOffset, setAttemptOffset] = useState(0);
  const [statusFilter, setStatusFilter] = useState("");
  const [channelFilter, setChannelFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [selectedDeliveryId, setSelectedDeliveryId] = useState<string | null>(
    null,
  );
  const [pendingAction, setPendingAction] =
    useState<PendingNotifAction>(null);
  const [reasonInput, setReasonInput] = useState("");
  const [allowDeadLetterOverride, setAllowDeadLetterOverride] = useState(false);
  const [uncertainResolution, setUncertainResolution] =
    useState<AdminUncertainResolution>("confirmed_delivered");
  const [validationError, setValidationError] = useState<string | null>(null);
  const [actionFeedback, setActionFeedback] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const idempotencyRef = useRef<{ signature: string; key: string } | null>(null);

  const summaryQuery = useAdminNotificationSummaryQuery(lookbackHours, true);
  const deliveriesQuery = useAdminNotificationDeliveriesQuery(
    {
      status: statusFilter || undefined,
      channel: channelFilter || undefined,
      category: categoryFilter || undefined,
      limit: PAGE_SIZE,
      offset: deliveryOffset,
    },
    activeTab === "deliveries",
  );
  const attemptsQuery = useAdminNotificationAttemptsQuery(
    {
      category: categoryFilter || undefined,
      limit: PAGE_SIZE,
      offset: attemptOffset,
    },
    activeTab === "attempts",
  );
  const detailQuery = useAdminNotificationDeliveryDetailQuery(
    selectedDeliveryId ?? undefined,
    Boolean(selectedDeliveryId),
  );

  const retryMutation = useRetryAdminNotificationMutation(
    selectedDeliveryId ?? undefined,
  );
  const resolveUncertainMutation = useResolveUncertainAdminNotificationMutation(
    selectedDeliveryId ?? undefined,
  );

  const isMutating =
    retryMutation.isPending || resolveUncertainMutation.isPending;

  const summary = summaryQuery.data;
  const deliveries = deliveriesQuery.data?.items ?? [];
  const totalDeliveries = deliveriesQuery.data?.total ?? 0;
  const attempts = attemptsQuery.data?.items ?? [];
  const totalAttempts = attemptsQuery.data?.total ?? 0;

  const openAction = (action: PendingNotifAction) => {
    setPendingAction(action);
    setReasonInput("");
    setAllowDeadLetterOverride(false);
    setUncertainResolution("confirmed_delivered");
    setValidationError(null);
    setActionError(null);
    setActionFeedback(null);
  };

  const handleConfirmAction = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingAction || isMutating) {
      return;
    }
    setValidationError(null);
    setActionError(null);
    setActionFeedback(null);

    const parsed = adminFinancialReasonSchema.safeParse({ reason: reasonInput });
    if (!parsed.success) {
      setValidationError(
        parsed.error.issues[0]?.message ??
          "Reason must be at least 10 characters.",
      );
      return;
    }

    const signature =
      pendingAction.type === "retry"
        ? `retry:${pendingAction.delivery.id}:${allowDeadLetterOverride}:${parsed.data.reason}`
        : `resolve:${pendingAction.delivery.id}:${uncertainResolution}:${parsed.data.reason}`;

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
      if (pendingAction.type === "retry") {
        const res = await retryMutation.mutateAsync({
          id: pendingAction.delivery.id,
          payload: {
            reason: parsed.data.reason,
            allow_dead_letter_override: allowDeadLetterOverride,
          },
          idempotencyKey: idempotencyRef.current.key,
        });
        setActionFeedback(
          `Delivery ${res.delivery_id.slice(0, 8)} queued (${res.previous_status} → ${res.new_status}).`,
        );
      } else {
        const res = await resolveUncertainMutation.mutateAsync({
          id: pendingAction.delivery.id,
          payload: {
            resolution: uncertainResolution,
            reason: parsed.data.reason,
          },
          idempotencyKey: idempotencyRef.current.key,
        });
        setActionFeedback(
          `Uncertain delivery ${res.delivery_id.slice(0, 8)} resolved (${res.new_status}).`,
        );
      }
      idempotencyRef.current = null;
      setPendingAction(null);
      setReasonInput("");
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to complete delivery action."),
      );
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-foreground">
            Notification Delivery Monitoring
          </h1>
          <p className="text-body-sm text-secondary-text">
            Monitor administrative notification delivery health, inspect attempt logs, and retry failed deliveries.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <label
            htmlFor="notif-lookback-select"
            className="text-xs font-medium text-secondary-text"
          >
            Window:
          </label>
          <select
            id="notif-lookback-select"
            value={lookbackHours}
            onChange={(e) => setLookbackHours(Number(e.target.value))}
            className="h-9 rounded border border-border bg-surface px-3 text-body-sm text-foreground"
          >
            <option value={1}>Last 1 hour</option>
            <option value={6}>Last 6 hours</option>
            <option value={24}>Last 24 hours</option>
            <option value={72}>Last 72 hours</option>
            <option value={168}>Last 7 days</option>
          </select>
        </div>
      </div>

      {/* Summary Stats */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="flex items-center gap-2">
            <Bell className="h-5 w-5 text-primary" aria-hidden={true} />
            Delivery Summary ({lookbackHours}h)
          </CardTitle>
          {summary ? (
            <Badge variant="neutral" className="tabular-nums">
              Total: {summary.total}
            </Badge>
          ) : null}
        </CardHeader>
        <CardContent>
          {summaryQuery.isLoading ? (
            <p className="py-6 text-center text-body-sm text-secondary-text">
              Loading notification summary...
            </p>
          ) : summaryQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  summaryQuery.error,
                  "Unable to load notification summary.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void summaryQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : !summary || summary.total === 0 ? (
            <p className="py-6 text-center text-body-sm text-secondary-text">
              No notification deliveries recorded in the last {summary?.lookback_hours ?? lookbackHours} hours.
            </p>
          ) : (
            <div className="space-y-4">
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                {Object.entries(summary.by_status).map(([statusKey, count]) => (
                  <div
                    key={statusKey}
                    className="rounded border border-border bg-surface-subtle/50 p-3"
                  >
                    <span className="block text-xs capitalize text-secondary-text">
                      {statusKey.replace(/_/g, " ")}
                    </span>
                    <span className="mt-1 block text-xl font-bold tabular-nums text-foreground">
                      {count}
                    </span>
                  </div>
                ))}
              </div>
              {Object.keys(summary.by_channel).length > 0 ? (
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="text-secondary-text">By Channel:</span>
                  {Object.entries(summary.by_channel).map(([ch, count]) => (
                    <Badge key={ch} variant="neutral" className="tabular-nums">
                      {ch}: {count}
                    </Badge>
                  ))}
                </div>
              ) : null}
            </div>
          )}
        </CardContent>
      </Card>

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
            <CardTitle>
              {pendingAction.type === "retry"
                ? `Retry Delivery ${pendingAction.delivery.id.slice(0, 8)}`
                : `Resolve Uncertain Delivery ${pendingAction.delivery.id.slice(0, 8)}`}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleConfirmAction} className="space-y-3" noValidate>
              {pendingAction.type === "resolve_uncertain" ? (
                <div>
                  <label
                    htmlFor="uncertain-resolution-select"
                    className="mb-1 block text-xs font-medium text-foreground"
                  >
                    Resolution Outcome
                  </label>
                  <select
                    id="uncertain-resolution-select"
                    value={uncertainResolution}
                    onChange={(e) =>
                      setUncertainResolution(
                        e.target.value as AdminUncertainResolution,
                      )
                    }
                    className="flex h-10 w-full rounded border border-border bg-surface px-3 text-body-sm text-foreground"
                  >
                    <option value="confirmed_delivered">Confirmed Delivered</option>
                    <option value="confirmed_not_delivered">
                      Confirmed Not Delivered
                    </option>
                    <option value="unable_to_determine">Unable to Determine</option>
                  </select>
                </div>
              ) : (
                <label className="flex items-center gap-2 text-body-sm text-foreground">
                  <input
                    type="checkbox"
                    checked={allowDeadLetterOverride}
                    onChange={(e) => setAllowDeadLetterOverride(e.target.checked)}
                    className="h-4 w-4 rounded border-border"
                  />
                  Allow dead-letter override
                </label>
              )}

              <div>
                <label
                  htmlFor="notif-action-reason"
                  className="mb-1 block text-xs font-medium text-foreground"
                >
                  Audit Reason (10–500 characters)
                </label>
                <textarea
                  id="notif-action-reason"
                  rows={3}
                  value={reasonInput}
                  onChange={(e) => setReasonInput(e.target.value)}
                  placeholder="Provide reason recorded in FinancialAuditLog..."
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
                  onClick={() => setPendingAction(null)}
                >
                  Cancel
                </Button>
                <Button type="submit" disabled={isMutating}>
                  {isMutating ? "Submitting..." : "Confirm Action"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {/* Tabs + Filters */}
      <Card>
        <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant={activeTab === "deliveries" ? "default" : "secondary"}
              onClick={() => setActiveTab("deliveries")}
            >
              Deliveries
            </Button>
            <Button
              type="button"
              size="sm"
              variant={activeTab === "attempts" ? "default" : "secondary"}
              onClick={() => setActiveTab("attempts")}
            >
              Attempt History
            </Button>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {activeTab === "deliveries" ? (
              <>
                <select
                  aria-label="Delivery Status Filter"
                  value={statusFilter}
                  onChange={(e) => {
                    setStatusFilter(e.target.value);
                    setDeliveryOffset(0);
                  }}
                  className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
                >
                  <option value="">All Statuses</option>
                  <option value="pending">Pending</option>
                  <option value="sent">Sent</option>
                  <option value="retryable">Retryable</option>
                  <option value="failed">Failed</option>
                  <option value="dead_letter">Dead Letter</option>
                  <option value="uncertain_manual_review">
                    Uncertain Manual Review
                  </option>
                </select>
                <select
                  aria-label="Channel Filter"
                  value={channelFilter}
                  onChange={(e) => {
                    setChannelFilter(e.target.value);
                    setDeliveryOffset(0);
                  }}
                  className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
                >
                  <option value="">All Channels</option>
                  <option value="in_app">In-App</option>
                  <option value="websocket">WebSocket</option>
                  <option value="email">Email</option>
                </select>
              </>
            ) : null}
            <select
              aria-label="Category Filter"
              value={categoryFilter}
              onChange={(e) => {
                setCategoryFilter(e.target.value);
                setDeliveryOffset(0);
                setAttemptOffset(0);
              }}
              className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
            >
              <option value="">All Categories</option>
              <option value="trip">Trip</option>
              <option value="dispatch">Dispatch</option>
              <option value="payment">Payment</option>
              <option value="payout">Payout</option>
              <option value="admin_alert">Admin Alert</option>
            </select>
          </div>
        </CardHeader>

        <CardContent>
          {activeTab === "deliveries" ? (
            deliveriesQuery.isLoading ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                Loading notification deliveries...
              </p>
            ) : deliveriesQuery.isError ? (
              <div
                role="alert"
                className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
              >
                <span>
                  {extractApiErrorMessage(
                    deliveriesQuery.error,
                    "Unable to load notification deliveries.",
                  )}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void deliveriesQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : deliveries.length === 0 ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                No notification deliveries match the current filters.
              </p>
            ) : (
              <div className="space-y-4">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-body-sm">
                    <thead>
                      <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                        <th className="py-3 pr-4 font-semibold">Delivery</th>
                        <th className="py-3 pr-4 font-semibold">Channel &amp; Category</th>
                        <th className="py-3 pr-4 font-semibold">Attempts</th>
                        <th className="py-3 pr-4 font-semibold">Status</th>
                        <th className="py-3 pr-4 font-semibold">Last Error</th>
                        <th className="py-3 text-right font-semibold">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {deliveries.map((d) => {
                        const canRetry =
                          d.status === "failed" ||
                          d.status === "retryable" ||
                          d.status === "dead_letter";
                        const canResolveUncertain =
                          d.status === "uncertain_manual_review";
                        return (
                          <tr key={d.id}>
                            <td className="whitespace-nowrap py-3 pr-4">
                              <div className="font-mono text-xs text-foreground">
                                {d.id.slice(0, 8)}
                              </div>
                              <div className="text-[11px] text-secondary-text">
                                {formatDateTime(d.created_at)}
                              </div>
                            </td>
                            <td className="whitespace-nowrap py-3 pr-4">
                              <Badge variant="neutral">{d.channel}</Badge>{" "}
                              <Badge variant="neutral">{d.category}</Badge>
                            </td>
                            <td className="whitespace-nowrap py-3 pr-4 text-xs tabular-nums text-secondary-text">
                              {d.attempt_count}/{d.max_attempts}
                            </td>
                            <td className="whitespace-nowrap py-3 pr-4">
                              <Badge variant={getDeliveryStatusVariant(d.status)}>
                                {d.status}
                              </Badge>
                            </td>
                            <td className="max-w-xs truncate py-3 pr-4 text-xs text-secondary-text">
                              {d.last_error ?? "—"}
                            </td>
                            <td className="whitespace-nowrap py-3 text-right">
                              <div className="inline-flex items-center gap-1.5">
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="secondary"
                                  onClick={() =>
                                    setSelectedDeliveryId((prev) =>
                                      prev === d.id ? null : d.id,
                                    )
                                  }
                                >
                                  {selectedDeliveryId === d.id ? "Hide" : "Details"}
                                </Button>
                                {canRetry ? (
                                  <Button
                                    type="button"
                                    size="sm"
                                    disabled={isMutating}
                                    onClick={() =>
                                      openAction({ type: "retry", delivery: d })
                                    }
                                  >
                                    <RefreshCw className="h-3.5 w-3.5" aria-hidden={true} />
                                    Retry
                                  </Button>
                                ) : null}
                                {canResolveUncertain ? (
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant="secondary"
                                    disabled={isMutating}
                                    onClick={() =>
                                      openAction({
                                        type: "resolve_uncertain",
                                        delivery: d,
                                      })
                                    }
                                  >
                                    Resolve
                                  </Button>
                                ) : null}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                <div className="flex items-center justify-between border-t border-border pt-4">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={deliveryOffset === 0 || deliveriesQuery.isFetching}
                    onClick={() =>
                      setDeliveryOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                    }
                  >
                    <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                    Previous
                  </Button>
                  <span className="text-xs text-secondary-text tabular-nums">
                    Showing {deliveryOffset + 1}–{deliveryOffset + deliveries.length} of{" "}
                    {totalDeliveries}
                  </span>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={
                      deliveryOffset + deliveries.length >= totalDeliveries ||
                      deliveriesQuery.isFetching
                    }
                    onClick={() => setDeliveryOffset((prev) => prev + PAGE_SIZE)}
                  >
                    Next
                    <ArrowRight className="h-4 w-4" aria-hidden={true} />
                  </Button>
                </div>
              </div>
            )
          ) : attemptsQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading attempt history...
            </p>
          ) : attemptsQuery.isError ? (
            <div
              role="alert"
              className="rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              {extractApiErrorMessage(
                attemptsQuery.error,
                "Unable to load attempt history.",
              )}
            </div>
          ) : attempts.length === 0 ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              No delivery attempts recorded yet.
            </p>
          ) : (
            <div className="space-y-4">
              <div className="overflow-x-auto">
                <table className="w-full text-left text-body-sm">
                  <thead>
                    <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                      <th className="py-3 pr-4 font-semibold">Attempt</th>
                      <th className="py-3 pr-4 font-semibold">Event</th>
                      <th className="py-3 pr-4 font-semibold">Provider</th>
                      <th className="py-3 pr-4 font-semibold">Error</th>
                      <th className="py-3 text-right font-semibold">Timestamp</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {attempts.map((a) => (
                      <tr key={a.id}>
                        <td className="whitespace-nowrap py-3 pr-4 font-mono text-xs">
                          #{a.attempt_number} · {a.delivery_id.slice(0, 8)}
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4">
                          <Badge variant="neutral">{a.event_type}</Badge>
                        </td>
                        <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text">
                          {a.provider_name}
                        </td>
                        <td className="max-w-xs truncate py-3 pr-4 text-xs text-secondary-text">
                          {a.error_message ?? a.error_code ?? "—"}
                        </td>
                        <td className="whitespace-nowrap py-3 text-right text-xs text-secondary-text">
                          {formatDateTime(a.created_at)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="flex items-center justify-between border-t border-border pt-4">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={attemptOffset === 0 || attemptsQuery.isFetching}
                  onClick={() =>
                    setAttemptOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                  }
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                  Previous
                </Button>
                <span className="text-xs text-secondary-text tabular-nums">
                  Showing {attemptOffset + 1}–{attemptOffset + attempts.length} of{" "}
                  {totalAttempts}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={
                    attemptOffset + attempts.length >= totalAttempts ||
                    attemptsQuery.isFetching
                  }
                  onClick={() => setAttemptOffset((prev) => prev + PAGE_SIZE)}
                >
                  Next
                  <ArrowRight className="h-4 w-4" aria-hidden={true} />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {selectedDeliveryId && detailQuery.data ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Delivery Detail</CardTitle>
              <p className="font-mono text-xs text-secondary-text">
                {detailQuery.data.id}
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setSelectedDeliveryId(null)}
            >
              Close
            </Button>
          </CardHeader>
          <CardContent className="space-y-3 text-body-sm">
            <p className="text-secondary-text">
              Attempt history ({detailQuery.data.attempts.length}):
            </p>
            {detailQuery.data.attempts.length === 0 ? (
              <p className="text-xs text-secondary-text">No attempts recorded.</p>
            ) : (
              <ul className="divide-y divide-border rounded border border-border">
                {detailQuery.data.attempts.map((attempt) => (
                  <li
                    key={attempt.id}
                    className="flex flex-wrap items-center justify-between gap-2 p-3 text-xs"
                  >
                    <span>
                      <strong>#{attempt.attempt_number}</strong> {attempt.event_type} (
                      {attempt.provider_name})
                    </span>
                    <span className="text-secondary-text">
                      {attempt.error_message ?? "OK"} ·{" "}
                      {formatDateTime(attempt.created_at)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
