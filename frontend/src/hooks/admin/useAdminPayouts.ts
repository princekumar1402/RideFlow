import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  adminListPayouts,
  approveAdminPayout,
  cancelAdminPayout,
  getAdminDriverEarnings,
  getAdminDriverPayoutMethods,
  getAdminPayoutDetail,
  listAdminDriverLedger,
  prepareManualPayoutBatch,
  reconcileAdminPayout,
  settleManualPayout,
} from "@/api/admin/payouts";
import { shouldRetryAdminQuery } from "@/hooks/admin/useAdminDashboard";
import type { PayoutCancelRequest, PayoutProvider } from "@/types/driver";

export const adminPayoutQueryKeys = {
  list: (params?: Record<string, unknown>) =>
    ["admin", "payouts", "list", params ?? "default"] as const,
  detail: (payoutId: string) =>
    ["admin", "payouts", "detail", payoutId] as const,
  driverPayoutMethods: (driverProfileId: string) =>
    ["admin", "drivers", driverProfileId, "payout-methods"] as const,
  driverEarnings: (driverProfileId: string) =>
    ["admin", "drivers", driverProfileId, "earnings"] as const,
  driverLedger: (driverProfileId: string, params?: Record<string, unknown>) =>
    ["admin", "drivers", driverProfileId, "ledger", params ?? "default"] as const,
};

export function useAdminPayoutsListQuery(
  params: {
    status?: string;
    driver_profile_id?: string;
    provider?: PayoutProvider;
    manual_review_required?: boolean;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminPayoutQueryKeys.list(params as Record<string, unknown>),
    queryFn: () => adminListPayouts(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminDriverPayoutMethodsQuery(
  driverProfileId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminPayoutQueryKeys.driverPayoutMethods(driverProfileId ?? ""),
    queryFn: () => getAdminDriverPayoutMethods(driverProfileId!),
    enabled: enabled && Boolean(driverProfileId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminDriverEarningsQuery(
  driverProfileId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminPayoutQueryKeys.driverEarnings(driverProfileId ?? ""),
    queryFn: () => getAdminDriverEarnings(driverProfileId!),
    enabled: enabled && Boolean(driverProfileId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminDriverLedgerQuery(
  driverProfileId: string | undefined,
  params: { limit?: number; offset?: number } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminPayoutQueryKeys.driverLedger(
      driverProfileId ?? "",
      params as Record<string, unknown>,
    ),
    queryFn: () => listAdminDriverLedger(driverProfileId!, params),
    enabled: enabled && Boolean(driverProfileId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminPayoutDetailQuery(
  payoutId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminPayoutQueryKeys.detail(payoutId ?? ""),
    queryFn: () => getAdminPayoutDetail(payoutId!),
    enabled: enabled && Boolean(payoutId),
    retry: shouldRetryAdminQuery,
  });
}

function useInvalidateAdminPayouts(payoutId?: string) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["admin", "payouts"] });
    void queryClient.invalidateQueries({ queryKey: ["admin", "drivers"] });
    void queryClient.invalidateQueries({ queryKey: ["driver", "earnings"] });
    void queryClient.invalidateQueries({ queryKey: ["driver", "payouts"] });
    if (payoutId) {
      void queryClient.invalidateQueries({
        queryKey: adminPayoutQueryKeys.detail(payoutId),
      });
    }
  };
}

export function usePrepareManualPayoutBatchMutation() {
  const invalidate = useInvalidateAdminPayouts();
  return useMutation({
    mutationFn: ({
      idempotencyKey,
      payload,
    }: {
      idempotencyKey: string;
      payload?: { payout_ids?: string[]; limit?: number };
    }) => prepareManualPayoutBatch(idempotencyKey, payload),
    onSuccess: invalidate,
  });
}

export function useSettleManualPayoutMutation(payoutId?: string) {
  const invalidate = useInvalidateAdminPayouts(payoutId);
  return useMutation({
    mutationFn: ({
      id,
      idempotencyKey,
      payload,
    }: {
      id: string;
      idempotencyKey: string;
      payload: {
        outcome: "paid" | "failed" | "reversed";
        bank_reference?: string;
        reason: string;
      };
    }) => settleManualPayout(id, idempotencyKey, payload),
    onSuccess: invalidate,
  });
}

export function useApproveAdminPayoutMutation(payoutId?: string) {
  const invalidate = useInvalidateAdminPayouts(payoutId);
  return useMutation({
    mutationFn: (id: string) => approveAdminPayout(id),
    onSuccess: invalidate,
  });
}

export function useCancelAdminPayoutMutation(payoutId?: string) {
  const invalidate = useInvalidateAdminPayouts(payoutId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload?: PayoutCancelRequest;
    }) => cancelAdminPayout(id, payload),
    onSuccess: invalidate,
  });
}

export function useReconcileAdminPayoutMutation(payoutId?: string) {
  const invalidate = useInvalidateAdminPayouts(payoutId);
  return useMutation({
    mutationFn: (id: string) => reconcileAdminPayout(id),
    onSuccess: invalidate,
  });
}
