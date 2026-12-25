import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  activateAdminPassenger,
  getAdminPassengerDetail,
  listAdminPassengers,
  suspendAdminPassenger,
  type AdminPassengerListParams,
} from "@/api/admin/passengers";
import { shouldRetryAdminQuery } from "@/hooks/admin/useAdminDashboard";
import type { AdminReasonRequest } from "@/types/admin";

export const adminPassengerQueryKeys = {
  all: ["admin", "passengers"] as const,
  list: (params?: AdminPassengerListParams) =>
    ["admin", "passengers", "list", params ?? "default"] as const,
  detail: (userId: string) =>
    ["admin", "passengers", "detail", userId] as const,
};

export function useAdminPassengersListQuery(
  params: AdminPassengerListParams = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminPassengerQueryKeys.list(params),
    queryFn: () => listAdminPassengers(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminPassengerDetailQuery(
  userId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminPassengerQueryKeys.detail(userId ?? ""),
    queryFn: () => getAdminPassengerDetail(userId!),
    enabled: enabled && Boolean(userId),
    retry: shouldRetryAdminQuery,
  });
}

function useInvalidateAdminPassengers(userId?: string) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["admin", "passengers"] });
    void queryClient.invalidateQueries({ queryKey: ["admin", "audit-logs"] });
    if (userId) {
      void queryClient.invalidateQueries({
        queryKey: adminPassengerQueryKeys.detail(userId),
      });
    }
  };
}

export function useSuspendAdminPassengerMutation(userId?: string) {
  const invalidate = useInvalidateAdminPassengers(userId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => suspendAdminPassenger(id, payload),
    onSuccess: invalidate,
  });
}

export function useActivateAdminPassengerMutation(userId?: string) {
  const invalidate = useInvalidateAdminPassengers(userId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => activateAdminPassenger(id, payload),
    onSuccess: invalidate,
  });
}
