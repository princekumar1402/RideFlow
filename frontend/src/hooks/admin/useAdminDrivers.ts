import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listAdminDrivers } from "@/api/admin/dashboard";
import {
  approveAdminDriver,
  getAdminDriverDetail,
  reinstateAdminDriver,
  rejectAdminDriver,
  suspendAdminDriver,
} from "@/api/admin/drivers";
import {
  adminQueryKeys,
  shouldRetryAdminQuery,
} from "@/hooks/admin/useAdminDashboard";
import type {
  AdminOptionalReasonRequest,
  AdminReasonRequest,
} from "@/types/admin";

export interface AdminDriverListParams {
  approval_status?: string;
  onboarding_status?: string;
  availability_status?: string;
  city?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export const adminDriverQueryKeys = {
  detail: (driverId: string) => ["admin", "drivers", "detail", driverId] as const,
};

export function useAdminDriversListQuery(
  params: AdminDriverListParams,
  enabled = true,
) {
  return useQuery({
    queryKey: adminQueryKeys.drivers(params as Record<string, unknown>),
    queryFn: () => listAdminDrivers(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminDriverDetailQuery(
  driverId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminDriverQueryKeys.detail(driverId ?? ""),
    queryFn: () => getAdminDriverDetail(driverId!),
    enabled: enabled && Boolean(driverId),
    retry: shouldRetryAdminQuery,
  });
}

function useInvalidateAdminDriver(driverId: string | undefined) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["admin", "drivers"] });
    if (driverId) {
      void queryClient.invalidateQueries({
        queryKey: adminDriverQueryKeys.detail(driverId),
      });
    }
    void queryClient.invalidateQueries({ queryKey: ["admin", "audit-logs"] });
  };
}

export function useApproveAdminDriverMutation(driverId?: string) {
  const invalidate = useInvalidateAdminDriver(driverId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload?: AdminOptionalReasonRequest;
    }) => approveAdminDriver(id, payload),
    onSuccess: invalidate,
  });
}

export function useRejectAdminDriverMutation(driverId?: string) {
  const invalidate = useInvalidateAdminDriver(driverId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => rejectAdminDriver(id, payload),
    onSuccess: invalidate,
  });
}

export function useSuspendAdminDriverMutation(driverId?: string) {
  const invalidate = useInvalidateAdminDriver(driverId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => suspendAdminDriver(id, payload),
    onSuccess: invalidate,
  });
}

export function useReinstateAdminDriverMutation(driverId?: string) {
  const invalidate = useInvalidateAdminDriver(driverId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => reinstateAdminDriver(id, payload),
    onSuccess: invalidate,
  });
}
