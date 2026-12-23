import { apiClient } from "@/api/client";
import type { FinancialAuditLogRead } from "@/types/admin";

export interface AdminFinancialAuditParams {
  action?: string;
  entity_type?: string;
  entity_id?: string;
  admin_user_id?: string;
  limit?: number;
  offset?: number;
}

export async function listAdminFinancialAuditLogs(
  params?: AdminFinancialAuditParams,
): Promise<FinancialAuditLogRead[]> {
  const response = await apiClient.get<FinancialAuditLogRead[]>(
    "/admin/reconciliation/audit-logs",
    { params },
  );
  return response.data;
}
