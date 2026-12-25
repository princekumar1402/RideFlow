import { apiClient } from "@/api/client";
import type { AdminPaginatedResponse } from "@/api/admin/operations";
import type { FinancialAuditLogRead } from "@/types/admin";

export interface AdminFinancialAuditParams {
  action?: string;
  entity_type?: string;
  entity_id?: string;
  admin_user_id?: string;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}

export async function listAdminFinancialAuditLogs(
  params?: AdminFinancialAuditParams,
): Promise<AdminPaginatedResponse<FinancialAuditLogRead>> {
  const response = await apiClient.get<
    AdminPaginatedResponse<FinancialAuditLogRead>
  >("/admin/reconciliation/audit-logs", { params });
  return response.data;
}
