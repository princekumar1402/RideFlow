import { useOutletContext } from "react-router-dom";
import {
  NotificationConnectionBadge,
  NotificationInboxCard,
} from "@/components/notifications/NotificationInboxCard";
import { Badge } from "@/components/ui/badge";
import { useUnreadNotificationCountQuery } from "@/hooks/passenger";
import type { UseNotificationWsResult } from "@/hooks/passenger/useNotificationWs";
import type { NotificationCategory } from "@/types/passenger";

const DRIVER_CATEGORY_TABS: ReadonlyArray<{
  label: string;
  value: NotificationCategory | "all";
}> = [
  { label: "All", value: "all" },
  { label: "Trips", value: "trip" },
  { label: "Dispatch", value: "dispatch" },
  { label: "Payouts", value: "payout" },
  { label: "Alerts", value: "admin_alert" },
];

export interface DriverOutletContext {
  notificationWs?: UseNotificationWsResult;
}

export function DriverNotificationsPage() {
  const outletContext = useOutletContext<DriverOutletContext | null>();
  const wsState = outletContext?.notificationWs;
  const isWsConnected = wsState?.connectionStatus === "connected";
  const pollInterval: number | false = isWsConnected ? false : 30_000;

  const { data: unreadData } = useUnreadNotificationCountQuery(true, pollInterval);
  const unreadCount = unreadData?.unread_count ?? 0;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-headline-md text-foreground">Driver Notifications</h1>
          <p className="text-body-md text-secondary-text">
            Track dispatch offers, trip updates, KYC reviews, and payout alerts.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <NotificationConnectionBadge wsState={wsState} />
          <Badge variant={unreadCount > 0 ? "primary" : "neutral"}>
            {unreadCount} unread
          </Badge>
        </div>
      </div>

      <NotificationInboxCard
        wsState={wsState}
        categoryTabs={DRIVER_CATEGORY_TABS}
        emptyDescription="Updates about ride dispatches, trips, KYC verification, and payouts will appear here."
      />
    </div>
  );
}
