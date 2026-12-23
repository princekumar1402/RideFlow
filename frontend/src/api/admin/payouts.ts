import { apiClient } from "@/api/client";
import type {
  AdminPayoutRead,
  PayoutReconcileResultRead,
} from "@/types/admin";
import type { PayoutCancelRequest } from "@/types/driver";

export async function getAdminPayoutDetail(
  payoutId: string,
): Promise<AdminPayoutRead> {
  const response = await apiClient.get<AdminPayoutRead>(
    `/admin/payouts/${payoutId}`,
  );
  return response.data;
}

export async function approveAdminPayout(
  payoutId: string,
): Promise<AdminPayoutRead> {
  const response = await apiClient.post<AdminPayoutRead>(
    `/admin/payouts/${payoutId}/approve`,
  );
  return response.data;
}

export async function cancelAdminPayout(
  payoutId: string,
  payload?: PayoutCancelRequest,
): Promise<AdminPayoutRead> {
  const response = await apiClient.post<AdminPayoutRead>(
    `/admin/payouts/${payoutId}/cancel`,
    payload ?? undefined,
  );
  return response.data;
}

export async function reconcileAdminPayout(
  payoutId: string,
): Promise<PayoutReconcileResultRead> {
  const response = await apiClient.post<PayoutReconcileResultRead>(
    `/admin/payouts/${payoutId}/reconcile`,
  );
  return response.data;
}
