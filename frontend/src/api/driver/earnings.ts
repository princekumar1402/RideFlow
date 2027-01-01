import { apiClient } from "@/api/client";
import type { PaginatedResponse } from "@/api/passenger/payments";
import type {
  DriverEarningsSummaryRead,
  DriverLedgerEntryRead,
  DriverPayoutMethodRead,
  DriverPayoutRead,
  PayoutCancelRequest,
  PayoutCreateRequest,
  PayoutMethodCreateRequest,
} from "@/types/driver";

export async function getDriverEarningsSummary(): Promise<DriverEarningsSummaryRead> {
  const response = await apiClient.get<DriverEarningsSummaryRead>(
    "/drivers/me/earnings/summary",
  );
  return response.data;
}

export async function listDriverEarningsLedger(params?: {
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<DriverLedgerEntryRead>> {
  const response = await apiClient.get<
    PaginatedResponse<DriverLedgerEntryRead>
  >("/drivers/me/earnings/ledger", { params });
  return response.data;
}

export async function listDriverPayoutMethods(): Promise<DriverPayoutMethodRead[]> {
  const response = await apiClient.get<DriverPayoutMethodRead[]>(
    "/drivers/me/payout-methods",
  );
  return response.data;
}

export async function createDriverPayoutMethod(
  payload: PayoutMethodCreateRequest,
): Promise<DriverPayoutMethodRead> {
  const response = await apiClient.post<DriverPayoutMethodRead>(
    "/drivers/me/payout-methods",
    payload,
  );
  return response.data;
}

export async function setPrimaryDriverPayoutMethod(
  methodId: string,
): Promise<DriverPayoutMethodRead> {
  const response = await apiClient.post<DriverPayoutMethodRead>(
    `/drivers/me/payout-methods/${methodId}/primary`,
  );
  return response.data;
}

export async function deleteDriverPayoutMethod(
  methodId: string,
): Promise<DriverPayoutMethodRead> {
  const response = await apiClient.delete<DriverPayoutMethodRead>(
    `/drivers/me/payout-methods/${methodId}`,
  );
  return response.data;
}

export async function requestDriverPayout(
  payload: PayoutCreateRequest,
  idempotencyKey: string,
): Promise<DriverPayoutRead> {
  const response = await apiClient.post<DriverPayoutRead>(
    "/drivers/me/payouts",
    payload,
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}

export async function listDriverPayouts(params?: {
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<DriverPayoutRead>> {
  const response = await apiClient.get<PaginatedResponse<DriverPayoutRead>>(
    "/drivers/me/payouts",
    { params },
  );
  return response.data;
}

export async function getDriverPayout(
  payoutId: string,
): Promise<DriverPayoutRead> {
  const response = await apiClient.get<DriverPayoutRead>(
    `/drivers/me/payouts/${payoutId}`,
  );
  return response.data;
}

export async function cancelDriverPayout(
  payoutId: string,
  payload?: PayoutCancelRequest,
): Promise<DriverPayoutRead> {
  const response = await apiClient.post<DriverPayoutRead>(
    `/drivers/me/payouts/${payoutId}/cancel`,
    payload,
  );
  return response.data;
}


export async function getDriverEarningsAnalytics(params?: {
  granularity?: import("@/types/driver").EarningsAnalyticsGranularity;
  date_from?: string;
  date_to?: string;
}): Promise<import("@/types/driver").DriverEarningsAnalyticsRead> {
  const response = await apiClient.get<
    import("@/types/driver").DriverEarningsAnalyticsRead
  >("/drivers/me/earnings/analytics", { params });
  return response.data;
}

export async function listDriverRideEarnings(params?: {
  date_from?: string;
  date_to?: string;
  limit?: number;
  offset?: number;
}): Promise<PaginatedResponse<import("@/types/driver").DriverRideEarningRead>> {
  const response = await apiClient.get<
    PaginatedResponse<import("@/types/driver").DriverRideEarningRead>
  >("/drivers/me/earnings/trips", { params });
  return response.data;
}
