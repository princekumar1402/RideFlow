import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  createAdminSettlementBatch,
  getAdminSettlementBatchDetail,
  listAdminSettlementBatches,
  retryAdminSettlementBatch,
} from "@/api/admin/settlements";
import { shouldRetryAdminQuery } from "@/hooks/admin/useAdminDashboard";
import type {
  SettlementBatchCreateRequest,
  SettlementBatchStatus,
} from "@/types/admin";
import type { PayoutProvider } from "@/types/driver";

export const adminSettlementQueryKeys = {
  all: ["admin", "settlements"] as const,
  list: (params?: Record<string, unknown>) =>
    ["admin", "settlements", "list", params ?? "default"] as const,
  detail: (batchId: string) =>
    ["admin", "settlements", "detail", batchId] as const,
};

export function useAdminSettlementBatchesQuery(
  params: {
    status?: SettlementBatchStatus;
    provider?: PayoutProvider;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminSettlementQueryKeys.list(params as Record<string, unknown>),
    queryFn: () => listAdminSettlementBatches(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminSettlementBatchDetailQuery(
  batchId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminSettlementQueryKeys.detail(batchId ?? ""),
    queryFn: () => getAdminSettlementBatchDetail(batchId!),
    enabled: enabled && Boolean(batchId),
    retry: shouldRetryAdminQuery,
  });
}

export function useCreateAdminSettlementBatchMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      idempotencyKey,
      payload,
    }: {
      idempotencyKey: string;
      payload?: SettlementBatchCreateRequest;
    }) => createAdminSettlementBatch(idempotencyKey, payload),
    onSuccess: (detail) => {
      queryClient.setQueryData(
        adminSettlementQueryKeys.detail(detail.id),
        detail,
      );
      void queryClient.invalidateQueries({
        queryKey: adminSettlementQueryKeys.all,
      });
      void queryClient.invalidateQueries({ queryKey: ["admin", "payouts"] });
      void queryClient.invalidateQueries({ queryKey: ["driver", "earnings"] });
      void queryClient.invalidateQueries({ queryKey: ["driver", "payouts"] });
    },
  });
}

export function useRetryAdminSettlementBatchMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      batchId,
      idempotencyKey,
    }: {
      batchId: string;
      idempotencyKey: string;
    }) => retryAdminSettlementBatch(batchId, idempotencyKey),
    onSuccess: (detail) => {
      queryClient.setQueryData(
        adminSettlementQueryKeys.detail(detail.id),
        detail,
      );
      void queryClient.invalidateQueries({
        queryKey: adminSettlementQueryKeys.all,
      });
      void queryClient.invalidateQueries({ queryKey: ["admin", "payouts"] });
      void queryClient.invalidateQueries({ queryKey: ["driver", "earnings"] });
      void queryClient.invalidateQueries({ queryKey: ["driver", "payouts"] });
    },
  });
}
