import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  getNotificationPreferences,
  getUnreadNotificationsCount,
  listNotifications,
  markAllNotificationsRead,
  markNotificationRead,
  updateNotificationPreferences,
} from "@/api/passenger/notifications";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import type {
  NotificationCategory,
  NotificationPage,
  NotificationPreferencesUpdateRequest,
  UnreadCountResponse,
} from "@/types/passenger";

function shouldRetryNotificationQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useUnreadNotificationCountQuery(
  enabled = true,
  refetchInterval: number | false = false,
) {
  return useQuery({
    queryKey: passengerQueryKeys.unreadCount(),
    queryFn: getUnreadNotificationsCount,
    enabled,
    refetchInterval,
    retry: shouldRetryNotificationQuery,
  });
}

export function useNotificationsQuery(
  params?: {
    unread_only?: boolean;
    category?: NotificationCategory;
    limit?: number;
    offset?: number;
  },
  enabled = true,
  refetchInterval: number | false = false,
) {
  return useQuery({
    queryKey: passengerQueryKeys.notifications(params),
    queryFn: () => listNotifications(params),
    enabled,
    refetchInterval,
    retry: shouldRetryNotificationQuery,
  });
}

export function useMarkNotificationReadMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (notificationId: string) => markNotificationRead(notificationId),
    onSuccess: (updated) => {
      let wasPreviouslyUnread = false;

      queryClient.setQueriesData<NotificationPage>(
        { queryKey: [...passengerQueryKeys.all, "notifications", "list"] },
        (old) => {
          if (!old || !Array.isArray(old.items)) {
            return old;
          }
          const existing = old.items.find((item) => item.id === updated.id);
          const markedReadNow = Boolean(
            existing && existing.read_at === null && updated.read_at !== null,
          );
          if (markedReadNow) {
            wasPreviouslyUnread = true;
          }
          return {
            ...old,
            unread_count: markedReadNow
              ? Math.max(0, old.unread_count - 1)
              : old.unread_count,
            items: old.items.map((item) => (item.id === updated.id ? updated : item)),
          };
        },
      );

      if (wasPreviouslyUnread) {
        queryClient.setQueryData<UnreadCountResponse>(passengerQueryKeys.unreadCount(), (old) =>
          old ? { unread_count: Math.max(0, old.unread_count - 1) } : old,
        );
      }

      void queryClient.invalidateQueries({
        queryKey: [...passengerQueryKeys.all, "notifications", "list"],
      });
      void queryClient.invalidateQueries({ queryKey: passengerQueryKeys.unreadCount() });
    },
  });
}

export function useMarkAllNotificationsReadMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (category?: NotificationCategory) => markAllNotificationsRead(category),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: [...passengerQueryKeys.all, "notifications", "list"],
      });
      void queryClient.invalidateQueries({ queryKey: passengerQueryKeys.unreadCount() });
    },
  });
}

export function useNotificationPreferencesQuery(enabled = true) {
  return useQuery({
    queryKey: passengerQueryKeys.notificationPreferences(),
    queryFn: getNotificationPreferences,
    enabled,
    retry: shouldRetryNotificationQuery,
  });
}

export function useUpdateNotificationPreferencesMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: NotificationPreferencesUpdateRequest) =>
      updateNotificationPreferences(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.notificationPreferences(),
      });
    },
  });
}
