import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import {
  getAdminAnalyticsSummary,
  getAdminNotificationSummary,
  getAdminStatus,
  listAdminAuditLogs,
  listAdminDiscrepancies,
  listAdminDrivers,
  listAdminPendingPayouts,
  listAdminReconciliationRuns,
  listAdminVehicles,
} from "@/api/admin/dashboard";

export const adminQueryKeys = {
  all: ["admin"] as const,
  status: () => ["admin", "status"] as const,
  drivers: (params?: Record<string, unknown>) =>
    ["admin", "drivers", params ?? "default"] as const,
  vehicles: (params?: Record<string, unknown>) =>
    ["admin", "vehicles", params ?? "default"] as const,
  pendingPayouts: (params?: Record<string, unknown>) =>
    ["admin", "payouts", "pending", params ?? "default"] as const,
  reconciliationRuns: (params?: Record<string, unknown>) =>
    ["admin", "reconciliation", "runs", params ?? "default"] as const,
  discrepancies: (params?: Record<string, unknown>) =>
    ["admin", "reconciliation", "discrepancies", params ?? "default"] as const,
  notificationSummary: (lookbackHours = 24) =>
    ["admin", "notifications", "summary", lookbackHours] as const,
  auditLogs: (params?: Record<string, unknown>) =>
    ["admin", "audit-logs", params ?? "default"] as const,
  analyticsSummary: (lookbackHours = 24) =>
    ["admin", "analytics", "summary", lookbackHours] as const,
};

export function shouldRetryAdminQuery(
  failureCount: number,
  error: unknown,
): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useAdminStatusQuery(enabled = true) {
  return useQuery({
    queryKey: adminQueryKeys.status(),
    queryFn: getAdminStatus,
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminAnalyticsSummaryQuery(
  lookbackHours = 24,
  enabled = true,
) {
  return useQuery({
    queryKey: adminQueryKeys.analyticsSummary(lookbackHours),
    queryFn: () => getAdminAnalyticsSummary(lookbackHours),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminPendingDriversQuery(enabled = true) {
  const params = { approval_status: "pending", limit: 1, offset: 0 };
  return useQuery({
    queryKey: adminQueryKeys.drivers(params),
    queryFn: () => listAdminDrivers(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminPendingVehiclesQuery(enabled = true) {
  const params = { verification_status: "pending", limit: 1, offset: 0 };
  return useQuery({
    queryKey: adminQueryKeys.vehicles(params),
    queryFn: () => listAdminVehicles(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminPendingPayoutsQuery(limit = 50, offset = 0, enabled = true) {
  const params = { limit, offset };
  return useQuery({
    queryKey: adminQueryKeys.pendingPayouts(params),
    queryFn: () => listAdminPendingPayouts(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminReconciliationRunsQuery(limit = 5, offset = 0, enabled = true) {
  const params = { limit, offset };
  return useQuery({
    queryKey: adminQueryKeys.reconciliationRuns(params),
    queryFn: () => listAdminReconciliationRuns(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminOpenDiscrepanciesQuery(limit = 50, offset = 0, enabled = true) {
  const params = { disc_status: "open", limit, offset };
  return useQuery({
    queryKey: adminQueryKeys.discrepancies(params),
    queryFn: () => listAdminDiscrepancies(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminNotificationSummaryQuery(lookbackHours = 24, enabled = true) {
  return useQuery({
    queryKey: adminQueryKeys.notificationSummary(lookbackHours),
    queryFn: () => getAdminNotificationSummary(lookbackHours),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminAuditLogsQuery(limit = 10, offset = 0, enabled = true) {
  const params = { limit, offset };
  return useQuery({
    queryKey: adminQueryKeys.auditLogs(params),
    queryFn: () => listAdminAuditLogs(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}
