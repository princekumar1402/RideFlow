import { apiClient } from "@/api/client";
import type {
  DiscrepancyResolveRequest,
  FinancialDiscrepancyDetailRead,
  FinancialDiscrepancyRead,
  FinancialReconciliationRunDetailRead,
  ReconciliationRunCreateRequest,
  ReconciliationRunExecuteResponse,
} from "@/types/admin";

export async function triggerAdminReconciliationRun(
  payload?: ReconciliationRunCreateRequest,
): Promise<ReconciliationRunExecuteResponse> {
  const response = await apiClient.post<ReconciliationRunExecuteResponse>(
    "/admin/reconciliation/runs",
    payload ?? undefined,
  );
  return response.data;
}

export async function getAdminReconciliationRunDetail(
  runId: string,
): Promise<FinancialReconciliationRunDetailRead> {
  const response = await apiClient.get<FinancialReconciliationRunDetailRead>(
    `/admin/reconciliation/runs/${runId}`,
  );
  return response.data;
}

export async function getAdminDiscrepancyDetail(
  discrepancyId: string,
): Promise<FinancialDiscrepancyDetailRead> {
  const response = await apiClient.get<FinancialDiscrepancyDetailRead>(
    `/admin/reconciliation/discrepancies/${discrepancyId}`,
  );
  return response.data;
}

export async function resolveAdminDiscrepancy(
  discrepancyId: string,
  payload: DiscrepancyResolveRequest,
  idempotencyKey: string,
): Promise<FinancialDiscrepancyRead> {
  const response = await apiClient.post<FinancialDiscrepancyRead>(
    `/admin/reconciliation/discrepancies/${discrepancyId}/resolve`,
    payload,
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}
