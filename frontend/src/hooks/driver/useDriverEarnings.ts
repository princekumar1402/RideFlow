import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  cancelDriverPayout,
  createDriverPayoutMethod,
  deleteDriverPayoutMethod,
  getDriverEarningsSummary,
  getDriverPayout,
  listDriverEarningsLedger,
  listDriverPayoutMethods,
  listDriverPayouts,
  listDriverRideEarnings,
  getDriverEarningsAnalytics,
  requestDriverPayout,
  setPrimaryDriverPayoutMethod,
} from "@/api/driver/earnings";
import type {
  EarningsAnalyticsGranularity,
  PayoutCancelRequest,
  PayoutCreateRequest,
  PayoutMethodCreateRequest,
} from "@/types/driver";

export const driverEarningsQueryKeys = {
  all: ["driver", "earnings"] as const,
  summary: () => ["driver", "earnings", "summary"] as const,
  analytics: (params?: {
    granularity?: EarningsAnalyticsGranularity;
    date_from?: string;
    date_to?: string;
  }) => ["driver", "earnings", "analytics", params ?? "default"] as const,
  rideEarnings: (params?: {
    date_from?: string;
    date_to?: string;
    limit?: number;
    offset?: number;
  }) => ["driver", "earnings", "trips", params ?? "default"] as const,
  ledger: (params?: { limit?: number; offset?: number }) =>
    ["driver", "earnings", "ledger", params ?? "default"] as const,
  payoutMethods: () => ["driver", "payout-methods"] as const,
  payouts: (params?: { limit?: number; offset?: number }) =>
    ["driver", "payouts", params ?? "default"] as const,
  payoutDetail: (payoutId: string) =>
    ["driver", "payouts", "detail", payoutId] as const,
};

function shouldRetryFinancialQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useDriverEarningsSummaryQuery(enabled = true) {
  return useQuery({
    queryKey: driverEarningsQueryKeys.summary(),
    queryFn: getDriverEarningsSummary,
    enabled,
    retry: shouldRetryFinancialQuery,
  });
}

export function useDriverEarningsLedgerQuery(
  params?: { limit?: number; offset?: number },
  enabled = true,
) {
  return useQuery({
    queryKey: driverEarningsQueryKeys.ledger(params),
    queryFn: () => listDriverEarningsLedger(params),
    enabled,
    retry: shouldRetryFinancialQuery,
  });
}

export function useDriverEarningsAnalyticsQuery(
  params?: {
    granularity?: EarningsAnalyticsGranularity;
    date_from?: string;
    date_to?: string;
  },
  enabled = true,
) {
  return useQuery({
    queryKey: driverEarningsQueryKeys.analytics(params),
    queryFn: () => getDriverEarningsAnalytics(params),
    enabled,
    retry: shouldRetryFinancialQuery,
  });
}

export function useDriverRideEarningsQuery(
  params?: {
    date_from?: string;
    date_to?: string;
    limit?: number;
    offset?: number;
  },
  enabled = true,
) {
  return useQuery({
    queryKey: driverEarningsQueryKeys.rideEarnings(params),
    queryFn: () => listDriverRideEarnings(params),
    enabled,
    retry: shouldRetryFinancialQuery,
  });
}

export function useDriverPayoutMethodsQuery(enabled = true) {
  return useQuery({
    queryKey: driverEarningsQueryKeys.payoutMethods(),
    queryFn: listDriverPayoutMethods,
    enabled,
    retry: shouldRetryFinancialQuery,
  });
}

export function useDriverPayoutsQuery(
  params?: { limit?: number; offset?: number },
  enabled = true,
) {
  return useQuery({
    queryKey: driverEarningsQueryKeys.payouts(params),
    queryFn: () => listDriverPayouts(params),
    enabled,
    retry: shouldRetryFinancialQuery,
  });
}

export function useDriverPayoutDetailQuery(
  payoutId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: driverEarningsQueryKeys.payoutDetail(payoutId ?? ""),
    queryFn: () => getDriverPayout(payoutId!),
    enabled: enabled && Boolean(payoutId),
    retry: shouldRetryFinancialQuery,
  });
}

export function useCreatePayoutMethodMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: PayoutMethodCreateRequest) =>
      createDriverPayoutMethod(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: driverEarningsQueryKeys.payoutMethods(),
      });
    },
  });
}

export function useSetPrimaryPayoutMethodMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (methodId: string) => setPrimaryDriverPayoutMethod(methodId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: driverEarningsQueryKeys.payoutMethods(),
      });
    },
  });
}

export function useDeletePayoutMethodMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (methodId: string) => deleteDriverPayoutMethod(methodId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: driverEarningsQueryKeys.payoutMethods(),
      });
    },
  });
}

export function useRequestPayoutMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      payload,
      idempotencyKey,
    }: {
      payload: PayoutCreateRequest;
      idempotencyKey: string;
    }) => requestDriverPayout(payload, idempotencyKey),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: driverEarningsQueryKeys.summary(),
      });
      void queryClient.invalidateQueries({
        queryKey: ["driver", "earnings", "ledger"],
      });
      void queryClient.invalidateQueries({
        queryKey: ["driver", "payouts"],
      });
    },
  });
}

export function useCancelPayoutMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      payoutId,
      payload,
    }: {
      payoutId: string;
      payload?: PayoutCancelRequest;
    }) => cancelDriverPayout(payoutId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: driverEarningsQueryKeys.summary(),
      });
      void queryClient.invalidateQueries({
        queryKey: ["driver", "earnings", "ledger"],
      });
      void queryClient.invalidateQueries({
        queryKey: ["driver", "payouts"],
      });
    },
  });
}
