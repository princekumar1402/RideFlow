import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  approveAdminPayout,
  cancelAdminPayout,
  getAdminPayoutDetail,
  reconcileAdminPayout,
} from "@/api/admin/payouts";
import { shouldRetryAdminQuery } from "@/hooks/admin/useAdminDashboard";
import type { PayoutCancelRequest } from "@/types/driver";

export const adminPayoutQueryKeys = {
  detail: (payoutId: string) =>
    ["admin", "payouts", "detail", payoutId] as const,
};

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
    if (payoutId) {
      void queryClient.invalidateQueries({
        queryKey: adminPayoutQueryKeys.detail(payoutId),
      });
    }
  };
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
