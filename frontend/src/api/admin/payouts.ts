import { apiClient } from "@/api/client";
import type { AdminPaginatedResponse } from "@/api/admin/operations";
import type {
  AdminPayoutRead,
  PayoutReconcileResultRead,
} from "@/types/admin";
import type {
  DriverEarningsSummaryRead,
  DriverLedgerEntryRead,
  DriverPayoutMethodRead,
  PayoutCancelRequest,
  PayoutProvider,
} from "@/types/driver";

export interface ManualPayoutBatchRead {
  batch_reference: string;
  provider: PayoutProvider;
  payout_count: number;
  total_amount_paise: number;
  items: AdminPayoutRead[];
}

export async function adminListPayouts(params?: {
  status?: string;
  driver_profile_id?: string;
  provider?: PayoutProvider;
  manual_review_required?: boolean;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminPaginatedResponse<AdminPayoutRead>> {
  const response = await apiClient.get<AdminPaginatedResponse<AdminPayoutRead>>(
    "/admin/payouts",
    { params },
  );
  return response.data;
}

export async function prepareManualPayoutBatch(
  idempotencyKey: string,
  payload?: { payout_ids?: string[]; limit?: number },
): Promise<ManualPayoutBatchRead> {
  const response = await apiClient.post<ManualPayoutBatchRead>(
    "/admin/payouts/batches/prepare",
    payload ?? {},
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}

export async function settleManualPayout(
  payoutId: string,
  idempotencyKey: string,
  payload: {
    outcome: "paid" | "failed" | "reversed";
    bank_reference?: string;
    reason: string;
  },
): Promise<AdminPayoutRead> {
  const response = await apiClient.post<AdminPayoutRead>(
    `/admin/payouts/${payoutId}/settle-manual`,
    payload,
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}

export async function getAdminDriverPayoutMethods(
  driverProfileId: string,
): Promise<DriverPayoutMethodRead[]> {
  const response = await apiClient.get<DriverPayoutMethodRead[]>(
    `/admin/drivers/${driverProfileId}/payout-methods`,
  );
  return response.data;
}

export async function getAdminDriverEarnings(
  driverProfileId: string,
): Promise<DriverEarningsSummaryRead> {
  const response = await apiClient.get<DriverEarningsSummaryRead>(
    `/admin/drivers/${driverProfileId}/earnings`,
  );
  return response.data;
}

export async function listAdminDriverLedger(
  driverProfileId: string,
  params?: { limit?: number; offset?: number },
): Promise<AdminPaginatedResponse<DriverLedgerEntryRead>> {
  const response = await apiClient.get<
    AdminPaginatedResponse<DriverLedgerEntryRead>
  >(`/admin/drivers/${driverProfileId}/ledger`, { params });
  return response.data;
}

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
