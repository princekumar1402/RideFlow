import { useState } from "react";
import {
  AlertCircle,
  AlertTriangle,
  Bell,
  Car,
  CreditCard,
  RefreshCw,
  Scale,
  ScrollText,
  Users,
} from "lucide-react";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminAnalyticsSummaryQuery,
  useAdminAuditLogsQuery,
  useAdminNotificationSummaryQuery,
  useAdminOpenDiscrepanciesQuery,
  useAdminPendingDriversQuery,
  useAdminPendingPayoutsQuery,
  useAdminPendingVehiclesQuery,
  useAdminReconciliationRunsQuery,
} from "@/hooks/admin";
import { formatInrFromPaise } from "@/lib/currency";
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

function getAuditActionVariant(
  action: string,
): "success" | "primary" | "warning" | "danger" | "neutral" {
  if (action.endsWith("approved") || action.endsWith("verified") || action.endsWith("reinstated")) {
    return "success";
  }
  if (action.endsWith("rejected") || action.endsWith("suspended")) {
    return "danger";
  }
  return "neutral";
}

function getReconStatusVariant(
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

export function AdminDashboardPage() {
  const { user } = useAuth();
  const enabled = Boolean(user);
  const [lookbackHours, setLookbackHours] = useState<number>(24);

  const analyticsSummaryQuery = useAdminAnalyticsSummaryQuery(
    lookbackHours,
    enabled,
  );
  const pendingDriversQuery = useAdminPendingDriversQuery(enabled);
  const pendingVehiclesQuery = useAdminPendingVehiclesQuery(enabled);
  const pendingPayoutsQuery = useAdminPendingPayoutsQuery(50, 0, enabled);
  const openDiscrepanciesQuery = useAdminOpenDiscrepanciesQuery(50, 0, enabled);
  const reconRunsQuery = useAdminReconciliationRunsQuery(5, 0, enabled);
  const notificationSummaryQuery = useAdminNotificationSummaryQuery(24, enabled);
  const auditLogsQuery = useAdminAuditLogsQuery(10, 0, enabled);

  const isAnyRefreshing =
    analyticsSummaryQuery.isFetching ||
    pendingDriversQuery.isFetching ||
    pendingVehiclesQuery.isFetching ||
    pendingPayoutsQuery.isFetching ||
    openDiscrepanciesQuery.isFetching ||
    reconRunsQuery.isFetching ||
    notificationSummaryQuery.isFetching ||
    auditLogsQuery.isFetching;

  const handleRefreshAll = () => {
    void Promise.all([
      analyticsSummaryQuery.refetch(),
      pendingDriversQuery.refetch(),
      pendingVehiclesQuery.refetch(),
      pendingPayoutsQuery.refetch(),
      openDiscrepanciesQuery.refetch(),
      reconRunsQuery.refetch(),
      notificationSummaryQuery.refetch(),
      auditLogsQuery.refetch(),
    ]);
  };

  const analytics = analyticsSummaryQuery.data;

  const pendingPayouts = pendingPayoutsQuery.data?.items ?? [];
  const pendingPayoutTotalCount = pendingPayoutsQuery.data?.total ?? 0;
  const pendingPayoutTotalPaise = pendingPayouts.reduce(
    (sum, p) => sum + p.amount_paise,
    0,
  );
  const openDiscrepancyTotalCount = openDiscrepanciesQuery.data?.total ?? 0;
  const latestRun = (reconRunsQuery.data?.items ?? [])[0];
  const notifSummary = notificationSummaryQuery.data;
  const auditLogs = auditLogsQuery.data?.items ?? [];

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-foreground">
            Operations Overview
          </h1>
          <p className="text-body-sm text-secondary-text">
            Real-time administrative queues, financial reconciliation, notification health, and audit activity.
          </p>
        </div>
        <Button
          type="button"
          variant="secondary"
          disabled={isAnyRefreshing}
          onClick={handleRefreshAll}
        >
          <RefreshCw
            className={`h-4 w-4 ${isAnyRefreshing ? "animate-spin" : ""}`}
            aria-hidden={true}
          />
          {isAnyRefreshing ? "Refreshing..." : "Refresh Metrics"}
        </Button>
      </div>

      {/* Platform Volume & Financial Summary (API-044) */}
      <Card>
        <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <CardTitle>Platform Volume &amp; Financial Summary</CardTitle>
            <p className="mt-1 text-body-sm text-secondary-text">
              Authoritative platform totals and {lookbackHours === 24 ? "24h" : lookbackHours === 168 ? "7d" : "30d"} activity window.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <label
              htmlFor="analytics-lookback"
              className="text-xs font-medium text-secondary-text"
            >
              Window
            </label>
            <select
              id="analytics-lookback"
              aria-label="Analytics lookback window"
              value={lookbackHours}
              onChange={(e) => setLookbackHours(Number(e.target.value))}
              className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
            >
              <option value={24}>24h</option>
              <option value={168}>7d</option>
              <option value={720}>30d</option>
            </select>
          </div>
        </CardHeader>
        <CardContent>
          {analyticsSummaryQuery.isLoading ? (
            <p className="py-6 text-center text-body-sm text-secondary-text">
              Loading platform analytics...
            </p>
          ) : analyticsSummaryQuery.isError ? (
            <div className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container">
              <p role="alert">
                {extractApiErrorMessage(
                  analyticsSummaryQuery.error,
                  "Failed to load platform analytics summary.",
                )}
              </p>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => void analyticsSummaryQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : analytics ? (
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded border border-border bg-surface-subtle p-3">
                <p className="text-xs font-medium text-secondary-text">
                  Passengers
                </p>
                <p className="mt-1 text-xl font-bold tabular-nums text-foreground">
                  {analytics.passengers.total_passengers}
                </p>
                <p className="mt-1 text-xs text-secondary-text">
                  {analytics.passengers.active_passengers} active ·{" "}
                  {analytics.passengers.suspended_passengers} suspended
                </p>
              </div>
              <div className="rounded border border-border bg-surface-subtle p-3">
                <p className="text-xs font-medium text-secondary-text">
                  Drivers &amp; Fleet
                </p>
                <p className="mt-1 text-xl font-bold tabular-nums text-foreground">
                  {analytics.drivers.total_drivers}
                </p>
                <p className="mt-1 text-xs text-secondary-text">
                  {analytics.drivers.online_drivers} online ·{" "}
                  {analytics.drivers.on_trip_drivers} on trip ·{" "}
                  {analytics.vehicles.verified_vehicles} verified vehicles
                </p>
              </div>
              <div className="rounded border border-border bg-surface-subtle p-3">
                <p className="text-xs font-medium text-secondary-text">
                  Rides &amp; Trips
                </p>
                <p className="mt-1 text-xl font-bold tabular-nums text-foreground">
                  {analytics.rides.total_rides} rides / {analytics.trips.total_trips} trips
                </p>
                <p className="mt-1 text-xs text-secondary-text">
                  Window: {analytics.rides.window_rides} rides ·{" "}
                  {analytics.trips.window_completed_trips} completed trips
                </p>
              </div>
              <div className="rounded border border-border bg-surface-subtle p-3">
                <p className="text-xs font-medium text-secondary-text">
                  Captured Revenue
                </p>
                <p className="mt-1 text-xl font-bold tabular-nums text-foreground">
                  {formatInrFromPaise(analytics.payments.total_captured_paise)}
                </p>
                <p className="mt-1 text-xs text-secondary-text">
                  Window: {formatInrFromPaise(analytics.payments.window_captured_paise)} ·{" "}
                  Refunded: {formatInrFromPaise(analytics.refunds.total_refunded_paise)}
                </p>
              </div>
            </div>
          ) : null}
        </CardContent>
      </Card>

      {/* Top 4 Operational KPI Cards */}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between text-body-sm text-secondary-text">
              <span>Pending Driver Approvals</span>
              <Users className="h-4 w-4 text-warning" aria-hidden={true} />
            </div>
            <CardTitle className="text-2xl font-bold tabular-nums">
              {pendingDriversQuery.isLoading
                ? "—"
                : pendingDriversQuery.isError
                  ? "Error"
                  : pendingDriversQuery.data?.total ?? 0}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-body-sm text-secondary-text">
            {pendingDriversQuery.isError ? (
              <span role="alert" className="text-danger">
                {extractApiErrorMessage(pendingDriversQuery.error, "Failed to load")}
              </span>
            ) : (
              "Drivers awaiting onboarding review"
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between text-body-sm text-secondary-text">
              <span>Pending Vehicle Verifications</span>
              <Car className="h-4 w-4 text-warning" aria-hidden={true} />
            </div>
            <CardTitle className="text-2xl font-bold tabular-nums">
              {pendingVehiclesQuery.isLoading
                ? "—"
                : pendingVehiclesQuery.isError
                  ? "Error"
                  : pendingVehiclesQuery.data?.total ?? 0}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-body-sm text-secondary-text">
            {pendingVehiclesQuery.isError ? (
              <span role="alert" className="text-danger">
                {extractApiErrorMessage(pendingVehiclesQuery.error, "Failed to load")}
              </span>
            ) : (
              "Vehicles awaiting inspection"
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between text-body-sm text-secondary-text">
              <span>Pending Payouts</span>
              <CreditCard className="h-4 w-4 text-primary" aria-hidden={true} />
            </div>
            <CardTitle className="text-2xl font-bold tabular-nums">
              {pendingPayoutsQuery.isLoading
                ? "—"
                : pendingPayoutsQuery.isError
                  ? "Error"
                  : `${pendingPayoutTotalCount}`}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-body-sm text-secondary-text tabular-nums">
            {pendingPayoutsQuery.isError ? (
              <span role="alert" className="text-danger">
                {extractApiErrorMessage(pendingPayoutsQuery.error, "Failed to load")}
              </span>
            ) : (
              `Queued total: ${formatInrFromPaise(pendingPayoutTotalPaise)}`
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between text-body-sm text-secondary-text">
              <span>Open Discrepancies</span>
              <AlertTriangle className="h-4 w-4 text-danger" aria-hidden={true} />
            </div>
            <CardTitle className="text-2xl font-bold tabular-nums">
              {openDiscrepanciesQuery.isLoading
                ? "—"
                : openDiscrepanciesQuery.isError
                  ? "Error"
                  : `${openDiscrepancyTotalCount}`}
            </CardTitle>
          </CardHeader>
          <CardContent className="text-body-sm text-secondary-text">
            {openDiscrepanciesQuery.isError ? (
              <span role="alert" className="text-danger">
                {extractApiErrorMessage(openDiscrepanciesQuery.error, "Failed to load")}
              </span>
            ) : (
              "Unresolved reconciliation mismatches"
            )}
          </CardContent>
        </Card>
      </div>

      {/* 2-Column Monitoring Cards */}
      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <Scale className="h-5 w-5 text-primary" aria-hidden={true} />
              Financial Reconciliation Status
            </CardTitle>
            {latestRun ? (
              <Badge variant={getReconStatusVariant(latestRun.status)}>
                {latestRun.status}
              </Badge>
            ) : null}
          </CardHeader>
          <CardContent>
            {reconRunsQuery.isLoading ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                Loading reconciliation runs...
              </p>
            ) : reconRunsQuery.isError ? (
              <div
                role="alert"
                className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
              >
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
                <span>
                  {extractApiErrorMessage(
                    reconRunsQuery.error,
                    "Unable to load reconciliation runs.",
                  )}
                </span>
              </div>
            ) : !latestRun ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                No financial reconciliation runs recorded yet.
              </p>
            ) : (
              <div className="space-y-3 text-body-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono text-xs text-secondary-text">
                    Run {latestRun.id}
                  </span>
                  <span className="text-xs text-secondary-text">
                    Type: <strong className="capitalize text-foreground">{latestRun.run_type}</strong>
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div className="rounded border border-border bg-surface-subtle/50 p-3">
                    <span className="block text-xs text-secondary-text">Started</span>
                    <span className="mt-0.5 block font-medium text-foreground">
                      {formatDateTime(latestRun.started_at)}
                    </span>
                  </div>
                  <div className="rounded border border-border bg-surface-subtle/50 p-3">
                    <span className="block text-xs text-secondary-text">Completed</span>
                    <span className="mt-0.5 block font-medium text-foreground">
                      {formatDateTime(latestRun.completed_at)}
                    </span>
                  </div>
                </div>
                {latestRun.summary_counts &&
                Object.keys(latestRun.summary_counts).length > 0 ? (
                  <div className="flex flex-wrap gap-2">
                    {Object.entries(latestRun.summary_counts).map(([key, value]) => (
                      <Badge key={key} variant="neutral" className="tabular-nums">
                        {key}: {value}
                      </Badge>
                    ))}
                  </div>
                ) : null}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <Bell className="h-5 w-5 text-primary" aria-hidden={true} />
              Notification Delivery Monitoring
            </CardTitle>
            {notifSummary ? (
              <Badge variant="neutral">Last {notifSummary.lookback_hours}h</Badge>
            ) : null}
          </CardHeader>
          <CardContent>
            {notificationSummaryQuery.isLoading ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                Loading notification delivery summary...
              </p>
            ) : notificationSummaryQuery.isError ? (
              <div
                role="alert"
                className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
              >
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
                <span>
                  {extractApiErrorMessage(
                    notificationSummaryQuery.error,
                    "Unable to load notification summary.",
                  )}
                </span>
              </div>
            ) : !notifSummary || notifSummary.total === 0 ? (
              <p className="py-6 text-center text-body-sm text-secondary-text">
                No notification deliveries recorded in the last {notifSummary?.lookback_hours ?? 24} hours.
              </p>
            ) : (
              <div className="space-y-3">
                <div className="flex items-baseline justify-between">
                  <span className="text-body-sm text-secondary-text">
                    Total deliveries ({notifSummary.lookback_hours}h)
                  </span>
                  <span className="text-2xl font-bold tabular-nums text-foreground">
                    {notifSummary.total}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
                  {Object.entries(notifSummary.by_status).map(([statusKey, count]) => (
                    <div
                      key={statusKey}
                      className="rounded border border-border bg-surface-subtle/50 p-2.5 text-body-sm"
                    >
                      <span className="block text-xs capitalize text-secondary-text">
                        {statusKey.replace(/_/g, " ")}
                      </span>
                      <span className="mt-0.5 block text-base font-semibold tabular-nums text-foreground">
                        {count}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      </div>

      {/* Recent Admin Audit Activities */}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ScrollText className="h-5 w-5 text-primary" aria-hidden={true} />
            Recent Admin Audit Activities
          </CardTitle>
        </CardHeader>
        <CardContent>
          {auditLogsQuery.isLoading ? (
            <p className="py-8 text-center text-body-sm text-secondary-text">
              Loading recent audit logs...
            </p>
          ) : auditLogsQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  auditLogsQuery.error,
                  "Unable to load admin audit logs.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void auditLogsQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : auditLogs.length === 0 ? (
            <p className="py-8 text-center text-body-sm text-secondary-text">
              No administrative audit activities recorded yet.
            </p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-body-sm">
                <thead>
                  <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                    <th className="py-3 pr-4 font-semibold">Action</th>
                    <th className="py-3 pr-4 font-semibold">Target</th>
                    <th className="py-3 pr-4 font-semibold">Transition</th>
                    <th className="py-3 pr-4 font-semibold">Reason</th>
                    <th className="py-3 text-right font-semibold">Timestamp</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {auditLogs.map((log) => (
                    <tr key={log.id}>
                      <td className="whitespace-nowrap py-3 pr-4">
                        <Badge variant={getAuditActionVariant(log.action)}>
                          {log.action}
                        </Badge>
                      </td>
                      <td className="whitespace-nowrap py-3 pr-4 font-mono text-xs text-foreground">
                        {log.target_type}:{" "}
                        {(
                          log.target_driver_profile_id ??
                          log.target_vehicle_id ??
                          log.target_user_id ??
                          log.id
                        ).slice(0, 8)}
                      </td>
                      <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text">
                        {log.previous_status} → {log.new_status}
                      </td>
                      <td className="py-3 pr-4 text-foreground">
                        {log.reason ?? "—"}
                      </td>
                      <td className="whitespace-nowrap py-3 text-right text-xs text-secondary-text">
                        {formatDateTime(log.created_at)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
