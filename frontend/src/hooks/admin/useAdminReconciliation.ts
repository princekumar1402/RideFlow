import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listAdminDiscrepancies, listAdminReconciliationRuns } from "@/api/admin/dashboard";
import {
  getAdminDiscrepancyDetail,
  getAdminReconciliationRunDetail,
  resolveAdminDiscrepancy,
  triggerAdminReconciliationRun,
} from "@/api/admin/reconciliation";
import {
  adminQueryKeys,
  shouldRetryAdminQuery,
} from "@/hooks/admin/useAdminDashboard";
import type {
  DiscrepancyResolveRequest,
  ReconciliationRunCreateRequest,
} from "@/types/admin";

export const adminReconciliationQueryKeys = {
  runDetail: (runId: string) =>
    ["admin", "reconciliation", "runs", "detail", runId] as const,
  discrepancyDetail: (discrepancyId: string) =>
    ["admin", "reconciliation", "discrepancies", "detail", discrepancyId] as const,
};

export function useAdminReconciliationRunsListQuery(
  params: { run_status?: string; run_type?: string; limit?: number; offset?: number },
  enabled = true,
) {
  return useQuery({
    queryKey: adminQueryKeys.reconciliationRuns(params as Record<string, unknown>),
    queryFn: () => listAdminReconciliationRuns(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminReconciliationRunDetailQuery(
  runId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminReconciliationQueryKeys.runDetail(runId ?? ""),
    queryFn: () => getAdminReconciliationRunDetail(runId!),
    enabled: enabled && Boolean(runId),
    retry: shouldRetryAdminQuery,
  });
}

export function useTriggerAdminReconciliationRunMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload?: ReconciliationRunCreateRequest) =>
      triggerAdminReconciliationRun(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "reconciliation"],
      });
    },
  });
}

export function useAdminDiscrepanciesListQuery(
  params: { disc_status?: string; severity?: string; limit?: number; offset?: number },
  enabled = true,
) {
  return useQuery({
    queryKey: adminQueryKeys.discrepancies(params as Record<string, unknown>),
    queryFn: () => listAdminDiscrepancies(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminDiscrepancyDetailQuery(
  discrepancyId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminReconciliationQueryKeys.discrepancyDetail(discrepancyId ?? ""),
    queryFn: () => getAdminDiscrepancyDetail(discrepancyId!),
    enabled: enabled && Boolean(discrepancyId),
    retry: shouldRetryAdminQuery,
  });
}

export function useResolveAdminDiscrepancyMutation(discrepancyId?: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      payload,
      idempotencyKey,
    }: {
      id: string;
      payload: DiscrepancyResolveRequest;
      idempotencyKey: string;
    }) => resolveAdminDiscrepancy(id, payload, idempotencyKey),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "reconciliation", "discrepancies"],
      });
      if (discrepancyId) {
        void queryClient.invalidateQueries({
          queryKey: adminReconciliationQueryKeys.discrepancyDetail(discrepancyId),
        });
      }
    },
  });
}
