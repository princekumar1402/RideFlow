import { apiClient } from "@/api/client";
import type { UnreadCountResponse } from "@/types/passenger";

export async function getUnreadNotificationsCount(): Promise<UnreadCountResponse> {
  const response = await apiClient.get<UnreadCountResponse>(
    "/notifications/unread-count"
  );
  return response.data;
}
