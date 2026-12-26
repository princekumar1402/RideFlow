import { apiClient } from "@/api/client";
import type { AdminPaginatedResponse } from "@/api/admin/operations";
import type {
  AdminAnalyticsSummaryResponse,
  AdminAuditLogListResponse,
  AdminDeliverySummaryStats,
  AdminDriverListResponse,
  AdminPayoutRead,
  AdminStatusResponse,
  AdminVehicleListResponse,
  FinancialDiscrepancyRead,
  FinancialReconciliationRunRead,
} from "@/types/admin";

export async function getAdminStatus(): Promise<AdminStatusResponse> {
  const response = await apiClient.get<AdminStatusResponse>("/admin/status");
  return response.data;
}

export async function listAdminDrivers(params?: {
  approval_status?: string;
  onboarding_status?: string;
  availability_status?: string;
  city?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminDriverListResponse> {
  const response = await apiClient.get<AdminDriverListResponse>("/admin/drivers", {
    params,
  });
  return response.data;
}

export async function listAdminVehicles(params?: {
  verification_status?: string;
  vehicle_type?: string;
  is_active?: boolean;
  driver_profile_id?: string;
  q?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminVehicleListResponse> {
  const response = await apiClient.get<AdminVehicleListResponse>(
    "/admin/vehicles",
    { params },
  );
  return response.data;
}

export async function listAdminPendingPayouts(params?: {
  limit?: number;
  offset?: number;
}): Promise<AdminPaginatedResponse<AdminPayoutRead>> {
  const response = await apiClient.get<
    AdminPaginatedResponse<AdminPayoutRead>
  >("/admin/payouts/pending", { params });
  return response.data;
}

export async function listAdminReconciliationRuns(params?: {
  run_status?: string;
  run_type?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminPaginatedResponse<FinancialReconciliationRunRead>> {
  const response = await apiClient.get<
    AdminPaginatedResponse<FinancialReconciliationRunRead>
  >("/admin/reconciliation/runs", { params });
  return response.data;
}

export async function listAdminDiscrepancies(params?: {
  disc_status?: string;
  severity?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminPaginatedResponse<FinancialDiscrepancyRead>> {
  const response = await apiClient.get<
    AdminPaginatedResponse<FinancialDiscrepancyRead>
  >("/admin/reconciliation/discrepancies", { params });
  return response.data;
}

export async function getAdminNotificationSummary(
  lookbackHours = 24,
): Promise<AdminDeliverySummaryStats> {
  const response = await apiClient.get<AdminDeliverySummaryStats>(
    "/admin/notifications/summary",
    { params: { lookback_hours: lookbackHours } },
  );
  return response.data;
}

export async function getAdminAnalyticsSummary(
  lookbackHours = 24,
): Promise<AdminAnalyticsSummaryResponse> {
  const response = await apiClient.get<AdminAnalyticsSummaryResponse>(
    "/admin/analytics/summary",
    { params: { lookback_hours: lookbackHours } },
  );
  return response.data;
}

export async function listAdminAuditLogs(params?: {
  action?: string;
  target_type?: string;
  admin_user_id?: string;
  target_user_id?: string;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminAuditLogListResponse> {
  const response = await apiClient.get<AdminAuditLogListResponse>(
    "/admin/audit-logs",
    { params },
  );
  return response.data;
}
