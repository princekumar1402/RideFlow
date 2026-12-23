import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  type AdminAttemptListParams,
  type AdminDeliveryListParams,
  getAdminNotificationDeliveryDetail,
  listAdminNotificationAttempts,
  listAdminNotificationDeliveries,
  resolveUncertainAdminNotificationDelivery,
  retryAdminNotificationDelivery,
} from "@/api/admin/notifications";
import { shouldRetryAdminQuery } from "@/hooks/admin/useAdminDashboard";
import type {
  AdminDeliveryRetryRequest,
  AdminUncertainResolveRequest,
} from "@/types/admin";

export const adminNotificationQueryKeys = {
  deliveries: (params?: AdminDeliveryListParams) =>
    ["admin", "notifications", "deliveries", params ?? "default"] as const,
  deliveryDetail: (deliveryId: string) =>
    ["admin", "notifications", "deliveries", "detail", deliveryId] as const,
  attempts: (params?: AdminAttemptListParams) =>
    ["admin", "notifications", "attempts", params ?? "default"] as const,
};

export function useAdminNotificationDeliveriesQuery(
  params: AdminDeliveryListParams,
  enabled = true,
) {
  return useQuery({
    queryKey: adminNotificationQueryKeys.deliveries(params),
    queryFn: () => listAdminNotificationDeliveries(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminNotificationDeliveryDetailQuery(
  deliveryId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminNotificationQueryKeys.deliveryDetail(deliveryId ?? ""),
    queryFn: () => getAdminNotificationDeliveryDetail(deliveryId!),
    enabled: enabled && Boolean(deliveryId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminNotificationAttemptsQuery(
  params: AdminAttemptListParams,
  enabled = true,
) {
  return useQuery({
    queryKey: adminNotificationQueryKeys.attempts(params),
    queryFn: () => listAdminNotificationAttempts(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useRetryAdminNotificationMutation(deliveryId?: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      payload,
      idempotencyKey,
    }: {
      id: string;
      payload: AdminDeliveryRetryRequest;
      idempotencyKey: string;
    }) => retryAdminNotificationDelivery(id, payload, idempotencyKey),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "notifications"],
      });
      if (deliveryId) {
        void queryClient.invalidateQueries({
          queryKey: adminNotificationQueryKeys.deliveryDetail(deliveryId),
        });
      }
    },
  });
}

export function useResolveUncertainAdminNotificationMutation(
  deliveryId?: string,
) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      id,
      payload,
      idempotencyKey,
    }: {
      id: string;
      payload: AdminUncertainResolveRequest;
      idempotencyKey: string;
    }) => resolveUncertainAdminNotificationDelivery(id, payload, idempotencyKey),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["admin", "notifications"],
      });
      if (deliveryId) {
        void queryClient.invalidateQueries({
          queryKey: adminNotificationQueryKeys.deliveryDetail(deliveryId),
        });
      }
    },
  });
}
