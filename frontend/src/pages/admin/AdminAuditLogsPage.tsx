import { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, ScrollText } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminAuditLogsListQuery,
  useAdminFinancialAuditLogsQuery,
} from "@/hooks/admin";
import { extractApiErrorMessage } from "@/lib/validation";
import type { AdminAuditLogRead, FinancialAuditLogRead } from "@/types/admin";

const PAGE_SIZE = 20;
const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type AuditTab = "admin" | "financial";

function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function AdminAuditLogsPage() {
  const [activeTab, setActiveTab] = useState<AuditTab>("admin");

  // AdminAuditLog filters & state
  const [adminOffset, setAdminOffset] = useState(0);
  const [adminAction, setAdminAction] = useState("");
  const [adminTargetType, setAdminTargetType] = useState("");
  const [adminTargetUserId, setAdminTargetUserId] = useState("");
  const [adminCreatedFrom, setAdminCreatedFrom] = useState("");
  const [adminCreatedTo, setAdminCreatedTo] = useState("");
  const [selectedAdminLog, setSelectedAdminLog] =
    useState<AdminAuditLogRead | null>(null);

  const adminDateRangeInvalid =
    Boolean(adminCreatedFrom) &&
    Boolean(adminCreatedTo) &&
    adminCreatedFrom > adminCreatedTo;

  const trimmedTargetUserId = adminTargetUserId.trim();
  const adminTargetUserIdInvalid =
    Boolean(trimmedTargetUserId) && !UUID_REGEX.test(trimmedTargetUserId);

  // FinancialAuditLog filters & state
  const [finOffset, setFinOffset] = useState(0);
  const [finAction, setFinAction] = useState("");
  const [finEntityType, setFinEntityType] = useState("");
  const [finCreatedFrom, setFinCreatedFrom] = useState("");
  const [finCreatedTo, setFinCreatedTo] = useState("");
  const [selectedFinLog, setSelectedFinLog] =
    useState<FinancialAuditLogRead | null>(null);

  const adminLogsQuery = useAdminAuditLogsListQuery(
    {
      action: adminAction || undefined,
      target_type: adminTargetType || undefined,
      target_user_id:
        !adminTargetUserIdInvalid && trimmedTargetUserId
          ? trimmedTargetUserId
          : undefined,
      created_from: adminCreatedFrom
        ? `${adminCreatedFrom}T00:00:00Z`
        : undefined,
      created_to: adminCreatedTo
        ? `${adminCreatedTo}T23:59:59.999Z`
        : undefined,
      limit: PAGE_SIZE,
      offset: adminOffset,
    },
    activeTab === "admin" &&
      !adminDateRangeInvalid &&
      !adminTargetUserIdInvalid,
  );

  const finLogsQuery = useAdminFinancialAuditLogsQuery(
    {
      action: finAction.trim() || undefined,
      entity_type: finEntityType.trim() || undefined,
      created_from: finCreatedFrom
        ? `${finCreatedFrom}T00:00:00Z`
        : undefined,
      created_to: finCreatedTo
        ? `${finCreatedTo}T23:59:59.999Z`
        : undefined,
      limit: PAGE_SIZE,
      offset: finOffset,
    },
    activeTab === "financial",
  );

  const adminLogs = adminLogsQuery.data?.items ?? [];
  const totalAdminLogs = adminLogsQuery.data?.total ?? 0;

  const finLogs = finLogsQuery.data?.items ?? [];
  const totalFinLogs = finLogsQuery.data?.total ?? 0;
  const hasPrevFin = finOffset > 0;
  const hasNextFin = finOffset + finLogs.length < totalFinLogs;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="font-heading text-2xl font-bold text-foreground">
          Audit Logs &amp; Admin Activity History
        </h1>
        <p className="text-body-sm text-secondary-text">
          Read-only immutable audit trails separated across Admin Operations and Financial/Notification actions.
        </p>
      </div>

      <Card>
        <CardHeader className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant={activeTab === "admin" ? "default" : "secondary"}
              onClick={() => {
                setActiveTab("admin");
                setSelectedFinLog(null);
              }}
            >
              Admin Operations Audit
            </Button>
            <Button
              type="button"
              size="sm"
              variant={activeTab === "financial" ? "default" : "secondary"}
              onClick={() => {
                setActiveTab("financial");
                setSelectedAdminLog(null);
              }}
            >
              Financial &amp; Notification Audit
            </Button>
          </div>

          {activeTab === "admin" ? (
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Admin Action Filter"
                value={adminAction}
                onChange={(e) => {
                  setAdminAction(e.target.value);
                  setAdminOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Actions</option>
                <option value="driver_approved">driver_approved</option>
                <option value="driver_rejected">driver_rejected</option>
                <option value="driver_suspended">driver_suspended</option>
                <option value="driver_reinstated">driver_reinstated</option>
                <option value="vehicle_verified">vehicle_verified</option>
                <option value="vehicle_rejected">vehicle_rejected</option>
                <option value="vehicle_suspended">vehicle_suspended</option>
                <option value="vehicle_reinstated">vehicle_reinstated</option>
                <option value="passenger_suspended">passenger_suspended</option>
                <option value="passenger_activated">passenger_activated</option>
              </select>
              <select
                aria-label="Target Type Filter"
                value={adminTargetType}
                onChange={(e) => {
                  setAdminTargetType(e.target.value);
                  setAdminOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Targets</option>
                <option value="driver_profile">driver_profile</option>
                <option value="vehicle">vehicle</option>
                <option value="passenger_user">passenger_user</option>
              </select>
              <input
                aria-label="Target User UUID Filter"
                type="text"
                value={adminTargetUserId}
                onChange={(e) => {
                  setAdminTargetUserId(e.target.value);
                  setAdminOffset(0);
                }}
                placeholder="Target User UUID..."
                className="h-9 w-48 rounded border border-border bg-surface px-2.5 font-mono text-xs text-foreground"
              />
              <input
                aria-label="Admin Audit From Date"
                type="date"
                value={adminCreatedFrom}
                onChange={(e) => {
                  setAdminCreatedFrom(e.target.value);
                  setAdminOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              />
              <input
                aria-label="Admin Audit To Date"
                type="date"
                value={adminCreatedTo}
                onChange={(e) => {
                  setAdminCreatedTo(e.target.value);
                  setAdminOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              />
            </div>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <input
                aria-label="Financial Action Filter"
                type="text"
                value={finAction}
                onChange={(e) => {
                  setFinAction(e.target.value);
                  setFinOffset(0);
                }}
                placeholder="Filter action..."
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              />
              <input
                aria-label="Entity Type Filter"
                type="text"
                value={finEntityType}
                onChange={(e) => {
                  setFinEntityType(e.target.value);
                  setFinOffset(0);
                }}
                placeholder="Entity type..."
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              />
              <input
                aria-label="Created From Date"
                type="date"
                value={finCreatedFrom}
                onChange={(e) => {
                  setFinCreatedFrom(e.target.value);
                  setFinOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              />
              <input
                aria-label="Created To Date"
                type="date"
                value={finCreatedTo}
                onChange={(e) => {
                  setFinCreatedTo(e.target.value);
                  setFinOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              />
            </div>
          )}
        </CardHeader>

        <CardContent>
          {activeTab === "admin" ? (
            adminDateRangeInvalid ? (
              <p role="alert" className="py-6 text-center text-body-sm text-danger">
                From date must be less than or equal to To date.
              </p>
            ) : adminTargetUserIdInvalid ? (
              <p role="alert" className="py-6 text-center text-body-sm text-danger">
                Enter a valid UUID for Target User ID.
              </p>
            ) : adminLogsQuery.isLoading ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                Loading admin audit logs...
              </p>
            ) : adminLogsQuery.isError ? (
              <div
                role="alert"
                className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
              >
                <div className="flex items-center gap-2">
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden={true} />
                  <span>
                    {extractApiErrorMessage(
                      adminLogsQuery.error,
                      "Unable to load admin audit logs.",
                    )}
                  </span>
                </div>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={() => void adminLogsQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : adminLogs.length === 0 ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                No admin audit logs match the selected filters.
              </p>
            ) : (
              <div className="space-y-4">
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-body-sm">
                    <thead>
                      <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                        <th className="py-3 pr-4 font-semibold">Action</th>
                        <th className="py-3 pr-4 font-semibold">Actor</th>
                        <th className="py-3 pr-4 font-semibold">Target</th>
                        <th className="py-3 pr-4 font-semibold">Transition</th>
                        <th className="py-3 pr-4 font-semibold">Timestamp</th>
                        <th className="py-3 text-right font-semibold">Detail</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {adminLogs.map((log) => (
                        <tr key={log.id}>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <Badge variant="neutral">{log.action}</Badge>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 font-mono text-xs text-secondary-text">
                            {log.admin_user_id ? log.admin_user_id.slice(0, 8) : "system"}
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
                          <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text">
                            {formatDateTime(log.created_at)}
                          </td>
                          <td className="whitespace-nowrap py-3 text-right">
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              onClick={() =>
                                setSelectedAdminLog((prev) =>
                                  prev?.id === log.id ? null : log,
                                )
                              }
                            >
                              {selectedAdminLog?.id === log.id ? "Hide" : "Inspect"}
                            </Button>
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
                    disabled={adminOffset === 0 || adminLogsQuery.isFetching}
                    onClick={() =>
                      setAdminOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                    }
                  >
                    <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                    Previous
                  </Button>
                  <span className="text-xs text-secondary-text tabular-nums">
                    Showing {adminOffset + 1}–{adminOffset + adminLogs.length} of{" "}
                    {totalAdminLogs}
                  </span>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={
                      adminOffset + adminLogs.length >= totalAdminLogs ||
                      adminLogsQuery.isFetching
                    }
                    onClick={() => setAdminOffset((prev) => prev + PAGE_SIZE)}
                  >
                    Next
                    <ArrowRight className="h-4 w-4" aria-hidden={true} />
                  </Button>
                </div>
              </div>
            )
          ) : finLogsQuery.isLoading ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              Loading financial audit logs...
            </p>
          ) : finLogsQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
            >
              <span>
                {extractApiErrorMessage(
                  finLogsQuery.error,
                  "Unable to load financial audit logs.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void finLogsQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : finLogs.length === 0 && finOffset === 0 ? (
            <p className="py-10 text-center text-body-sm text-secondary-text">
              No financial or notification audit entries recorded yet.
            </p>
          ) : (
            <div className="space-y-4">
              {finLogs.length === 0 ? (
                <p className="py-8 text-center text-body-sm text-secondary-text">
                  No more financial audit entries on this page. Use Previous to return.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-body-sm">
                    <thead>
                      <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                        <th className="py-3 pr-4 font-semibold">Action</th>
                        <th className="py-3 pr-4 font-semibold">Actor</th>
                        <th className="py-3 pr-4 font-semibold">Entity</th>
                        <th className="py-3 pr-4 font-semibold">Reason</th>
                        <th className="py-3 pr-4 font-semibold">Timestamp</th>
                        <th className="py-3 text-right font-semibold">Detail</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {finLogs.map((log) => (
                        <tr key={log.id}>
                          <td className="whitespace-nowrap py-3 pr-4">
                            <Badge variant="neutral">{log.action}</Badge>
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 font-mono text-xs text-secondary-text">
                            {log.admin_user_id.slice(0, 8)}
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 font-mono text-xs text-foreground">
                            {log.entity_type}: {log.entity_id.slice(0, 8)}
                          </td>
                          <td className="max-w-xs truncate py-3 pr-4 text-xs text-foreground">
                            {log.reason}
                          </td>
                          <td className="whitespace-nowrap py-3 pr-4 text-xs text-secondary-text">
                            {formatDateTime(log.created_at)}
                          </td>
                          <td className="whitespace-nowrap py-3 text-right">
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              onClick={() =>
                                setSelectedFinLog((prev) =>
                                  prev?.id === log.id ? null : log,
                                )
                              }
                            >
                              {selectedFinLog?.id === log.id ? "Hide" : "Inspect"}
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
                  disabled={!hasPrevFin || finLogsQuery.isFetching}
                  onClick={() =>
                    setFinOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                  }
                >
                  <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                  Previous
                </Button>
                <span className="text-xs text-secondary-text">
                  Page {Math.floor(finOffset / PAGE_SIZE) + 1}
                </span>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasNextFin || finLogsQuery.isFetching}
                  onClick={() => setFinOffset((prev) => prev + PAGE_SIZE)}
                >
                  Next
                  <ArrowRight className="h-4 w-4" aria-hidden={true} />
                </Button>
              </div>
            </div>
          )}
        </CardContent>
      </Card>

      {selectedAdminLog ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <ScrollText className="h-5 w-5 text-primary" aria-hidden={true} />
              Admin Audit Record ({selectedAdminLog.id.slice(0, 8)})
            </CardTitle>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setSelectedAdminLog(null)}
            >
              Close
            </Button>
          </CardHeader>
          <CardContent className="space-y-2 text-body-sm">
            <p>
              <strong>Reason:</strong> {selectedAdminLog.reason ?? "—"}
            </p>
            <p>
              <strong>Transition:</strong> {selectedAdminLog.previous_status} →{" "}
              {selectedAdminLog.new_status}
            </p>
            {selectedAdminLog.audit_metadata ? (
              <pre className="overflow-x-auto rounded border border-border bg-surface-subtle p-3 font-mono text-xs">
                {JSON.stringify(selectedAdminLog.audit_metadata, null, 2)}
              </pre>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      {selectedFinLog ? (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <CardTitle className="flex items-center gap-2">
              <ScrollText className="h-5 w-5 text-primary" aria-hidden={true} />
              Financial Audit Record ({selectedFinLog.id.slice(0, 8)})
            </CardTitle>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setSelectedFinLog(null)}
            >
              Close
            </Button>
          </CardHeader>
          <CardContent className="space-y-3 text-body-sm">
            <p>
              <strong>Reason:</strong> {selectedFinLog.reason}
            </p>
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <span className="mb-1 block text-xs text-secondary-text">
                  Before State
                </span>
                <pre className="overflow-x-auto rounded border border-border bg-surface-subtle p-3 font-mono text-xs">
                  {JSON.stringify(selectedFinLog.before_state ?? {}, null, 2)}
                </pre>
              </div>
              <div>
                <span className="mb-1 block text-xs text-secondary-text">
                  After State
                </span>
                <pre className="overflow-x-auto rounded border border-border bg-surface-subtle p-3 font-mono text-xs">
                  {JSON.stringify(selectedFinLog.after_state ?? {}, null, 2)}
                </pre>
              </div>
            </div>
          </CardContent>
        </Card>
      ) : null}
    </div>
  );
}
