import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import { getUnreadNotificationsCount } from "@/api/passenger/notifications";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";

export function useUnreadNotificationCountQuery(enabled = true) {
  return useQuery({
    queryKey: passengerQueryKeys.unreadCount(),
    queryFn: getUnreadNotificationsCount,
    enabled,
    retry: (failureCount, error) => {
      if (axios.isAxiosError(error)) {
        const status = error.response?.status;
        if (status === 401 || status === 403 || status === 404) {
          return false;
        }
      }
      return failureCount < 1;
    },
  });
}
