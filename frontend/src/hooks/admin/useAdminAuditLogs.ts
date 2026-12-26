import { useQuery } from "@tanstack/react-query";
import {
  type AdminFinancialAuditParams,
  listAdminFinancialAuditLogs,
} from "@/api/admin/audit";
import { listAdminAuditLogs } from "@/api/admin/dashboard";
import {
  adminQueryKeys,
  shouldRetryAdminQuery,
} from "@/hooks/admin/useAdminDashboard";

export interface AdminAuditLogQueryParams {
  action?: string;
  target_type?: string;
  admin_user_id?: string;
  target_user_id?: string;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}

export const adminAuditQueryKeys = {
  financial: (params?: AdminFinancialAuditParams) =>
    ["admin", "reconciliation", "audit-logs", params ?? "default"] as const,
};

export function useAdminAuditLogsListQuery(
  params: AdminAuditLogQueryParams,
  enabled = true,
) {
  return useQuery({
    queryKey: adminQueryKeys.auditLogs(params as Record<string, unknown>),
    queryFn: () => listAdminAuditLogs(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminFinancialAuditLogsQuery(
  params: AdminFinancialAuditParams,
  enabled = true,
) {
  return useQuery({
    queryKey: adminAuditQueryKeys.financial(params),
    queryFn: () => listAdminFinancialAuditLogs(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}
