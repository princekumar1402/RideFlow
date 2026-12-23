import { apiClient } from "@/api/client";
import type {
  AdminDeliveryActionResponse,
  AdminDeliveryAttemptPage,
  AdminDeliveryDetailRead,
  AdminDeliveryPage,
  AdminDeliveryRetryRequest,
  AdminUncertainResolveRequest,
} from "@/types/admin";

export interface AdminDeliveryListParams {
  notification_id?: string;
  recipient_user_id?: string;
  category?: string;
  channel?: string;
  status?: string;
  provider_name?: string;
  limit?: number;
  offset?: number;
}

export interface AdminAttemptListParams {
  delivery_id?: string;
  notification_id?: string;
  category?: string;
  event_type?: string;
  provider_name?: string;
  limit?: number;
  offset?: number;
}

export async function listAdminNotificationDeliveries(
  params?: AdminDeliveryListParams,
): Promise<AdminDeliveryPage> {
  const response = await apiClient.get<AdminDeliveryPage>(
    "/admin/notifications/deliveries",
    { params },
  );
  return response.data;
}

export async function getAdminNotificationDeliveryDetail(
  deliveryId: string,
): Promise<AdminDeliveryDetailRead> {
  const response = await apiClient.get<AdminDeliveryDetailRead>(
    `/admin/notifications/deliveries/${deliveryId}`,
  );
  return response.data;
}

export async function listAdminNotificationAttempts(
  params?: AdminAttemptListParams,
): Promise<AdminDeliveryAttemptPage> {
  const response = await apiClient.get<AdminDeliveryAttemptPage>(
    "/admin/notifications/attempts",
    { params },
  );
  return response.data;
}

export async function retryAdminNotificationDelivery(
  deliveryId: string,
  payload: AdminDeliveryRetryRequest,
  idempotencyKey: string,
): Promise<AdminDeliveryActionResponse> {
  const response = await apiClient.post<AdminDeliveryActionResponse>(
    `/admin/notifications/deliveries/${deliveryId}/retry`,
    payload,
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}

export async function resolveUncertainAdminNotificationDelivery(
  deliveryId: string,
  payload: AdminUncertainResolveRequest,
  idempotencyKey: string,
): Promise<AdminDeliveryActionResponse> {
  const response = await apiClient.post<AdminDeliveryActionResponse>(
    `/admin/notifications/deliveries/${deliveryId}/resolve-uncertain`,
    payload,
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}
