import { apiClient } from "@/api/client";
import type {
  MarkAllReadResponse,
  NotificationCategory,
  NotificationEffectivePreferenceRead,
  NotificationPage,
  NotificationPreferenceRead,
  NotificationPreferencesUpdateRequest,
  NotificationRead,
  UnreadCountResponse,
} from "@/types/passenger";

export interface ListNotificationsParams {
  unread_only?: boolean;
  category?: NotificationCategory;
  limit?: number;
  offset?: number;
}

export async function listNotifications(
  params: ListNotificationsParams = {}
): Promise<NotificationPage> {
  const response = await apiClient.get<NotificationPage>("/notifications", {
    params,
  });
  return response.data;
}

export async function getUnreadNotificationsCount(): Promise<UnreadCountResponse> {
  const response = await apiClient.get<UnreadCountResponse>(
    "/notifications/unread-count"
  );
  return response.data;
}

export async function markNotificationRead(
  notificationId: string
): Promise<NotificationRead> {
  const response = await apiClient.post<NotificationRead>(
    `/notifications/${notificationId}/read`
  );
  return response.data;
}

export async function markAllNotificationsRead(
  category?: NotificationCategory
): Promise<MarkAllReadResponse> {
  const response = await apiClient.post<MarkAllReadResponse>(
    "/notifications/read-all",
    null,
    {
      params: category ? { category } : undefined,
    }
  );
  return response.data;
}

export async function getNotificationPreferences(): Promise<
  NotificationEffectivePreferenceRead[]
> {
  const response = await apiClient.get<NotificationEffectivePreferenceRead[]>(
    "/notifications/preferences"
  );
  return response.data;
}

export async function updateNotificationPreferences(
  payload: NotificationPreferencesUpdateRequest
): Promise<NotificationPreferenceRead[]> {
  const response = await apiClient.put<NotificationPreferenceRead[]>(
    "/notifications/preferences",
    payload
  );
  return response.data;
}
