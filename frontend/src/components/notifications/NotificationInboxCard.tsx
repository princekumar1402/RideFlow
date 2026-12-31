import { useState } from "react";
import {
  AlertCircle,
  Bell,
  CheckCheck,
  RefreshCw,
  Wifi,
  WifiOff,
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useMarkAllNotificationsReadMutation,
  useMarkNotificationReadMutation,
  useNotificationsQuery,
  useUnreadNotificationCountQuery,
} from "@/hooks/passenger";
import type { UseNotificationWsResult } from "@/hooks/passenger/useNotificationWs";
import { extractApiErrorMessage } from "@/lib/validation";
import type { NotificationCategory } from "@/types/passenger";

const PAGE_LIMIT = 10;
const FALLBACK_POLL_INTERVAL_MS = 30_000;

const DEFAULT_CATEGORY_TABS: ReadonlyArray<{
  label: string;
  value: NotificationCategory | "all";
}> = [
  { label: "All", value: "all" },
  { label: "Trips", value: "trip" },
  { label: "Dispatch", value: "dispatch" },
  { label: "Payments", value: "payment" },
];

const CATEGORY_LABELS: Record<NotificationCategory, string> = {
  trip: "Trip Updates",
  dispatch: "Driver Dispatch",
  payment: "Payments & Refunds",
  payout: "Payouts",
  admin_alert: "System Alerts",
};

function formatNotificationTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function NotificationConnectionBadge({
  wsState,
}: {
  wsState?: UseNotificationWsResult;
}) {
  const status = wsState?.connectionStatus ?? "fallback_polling";
  if (status === "connected") {
    return (
      <Badge variant="success" className="gap-1.5">
        <Wifi className="h-3.5 w-3.5" aria-hidden="true" />
        Live updates active
      </Badge>
    );
  }
  if (status === "connecting" || status === "reconnecting") {
    return (
      <Badge variant="neutral" className="gap-1.5">
        <RefreshCw className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        Connecting live updates
      </Badge>
    );
  }
  return (
    <div className="flex items-center gap-2">
      <Badge variant="warning" className="gap-1.5">
        <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />
        REST fallback polling
      </Badge>
      {wsState ? (
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={wsState.reconnectNow}
        >
          Reconnect
        </Button>
      ) : null}
    </div>
  );
}

export interface NotificationInboxCardProps {
  wsState?: UseNotificationWsResult;
  categoryTabs?: ReadonlyArray<{ label: string; value: NotificationCategory | "all" }>;
  emptyDescription?: string;
}

export function NotificationInboxCard({
  wsState,
  categoryTabs = DEFAULT_CATEGORY_TABS,
  emptyDescription = "Updates about your rides, drivers, and payments will appear here.",
}: NotificationInboxCardProps) {
  const isWsConnected = wsState?.connectionStatus === "connected";
  const pollInterval: number | false = isWsConnected ? false : FALLBACK_POLL_INTERVAL_MS;

  const [selectedCategory, setSelectedCategory] = useState<NotificationCategory | "all">("all");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [inboxActionError, setInboxActionError] = useState<string | null>(null);

  const categoryParam = selectedCategory === "all" ? undefined : selectedCategory;

  const {
    data: pageData,
    isLoading: isInboxLoading,
    isError: isInboxError,
    error: inboxError,
    refetch: refetchInbox,
  } = useNotificationsQuery(
    {
      category: categoryParam,
      unread_only: unreadOnly,
      limit: PAGE_LIMIT,
      offset,
    },
    true,
    pollInterval,
  );

  const { data: unreadData } = useUnreadNotificationCountQuery(true, pollInterval);
  const markReadMutation = useMarkNotificationReadMutation();
  const markAllReadMutation = useMarkAllNotificationsReadMutation();

  const total = pageData?.total ?? 0;
  const items = pageData?.items ?? [];
  const unreadCount = unreadData?.unread_count ?? pageData?.unread_count ?? 0;
  const hasNextPage = offset + items.length < total;
  const hasPrevPage = offset > 0;

  const handleCategoryChange = (value: NotificationCategory | "all") => {
    setSelectedCategory(value);
    setOffset(0);
    setInboxActionError(null);
  };

  const handleUnreadOnlyToggle = () => {
    setUnreadOnly((prev) => !prev);
    setOffset(0);
    setInboxActionError(null);
  };

  const handleMarkRead = async (notificationId: string) => {
    setInboxActionError(null);
    try {
      await markReadMutation.mutateAsync(notificationId);
    } catch (err) {
      setInboxActionError(
        extractApiErrorMessage(err, "Unable to mark notification as read."),
      );
    }
  };

  const handleMarkAllRead = async () => {
    setInboxActionError(null);
    try {
      await markAllReadMutation.mutateAsync(categoryParam);
    } catch (err) {
      setInboxActionError(
        extractApiErrorMessage(err, "Unable to mark notifications as read."),
      );
    }
  };

  return (
    <Card>
      <CardHeader className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-2">
          <Bell className="h-5 w-5 text-primary" aria-hidden="true" />
          <CardTitle>Notification Inbox</CardTitle>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            variant={unreadOnly ? "default" : "secondary"}
            size="sm"
            aria-pressed={unreadOnly}
            onClick={handleUnreadOnlyToggle}
          >
            Unread only
          </Button>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            disabled={unreadCount === 0 || markAllReadMutation.isPending}
            onClick={() => {
              void handleMarkAllRead();
            }}
          >
            <CheckCheck className="mr-1.5 h-4 w-4" aria-hidden="true" />
            {markAllReadMutation.isPending ? "Marking..." : "Mark All as Read"}
          </Button>
        </div>
      </CardHeader>

      <CardContent className="flex flex-col gap-gutter-md">
        {/* Category Filter Tabs */}
        <div className="flex flex-wrap gap-2" role="tablist" aria-label="Notification categories">
          {categoryTabs.map((tab) => {
            const active = selectedCategory === tab.value;
            return (
              <button
                key={tab.value}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => handleCategoryChange(tab.value)}
                className={
                  active
                    ? "rounded bg-primary-container px-3 py-1.5 text-label-md text-primary-on-container"
                    : "rounded border border-border bg-surface px-3 py-1.5 text-label-md text-secondary-text hover:bg-surface-subtle hover:text-foreground"
                }
              >
                {tab.label}
              </button>
            );
          })}
        </div>

        {inboxActionError ? (
          <div
            role="alert"
            className="flex items-center gap-2 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-body-sm text-destructive"
          >
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>{inboxActionError}</span>
          </div>
        ) : null}

        {isInboxLoading ? (
          <div className="flex flex-col gap-3 py-4" aria-busy="true">
            <div className="h-16 animate-pulse rounded bg-surface-subtle" />
            <div className="h-16 animate-pulse rounded bg-surface-subtle" />
            <div className="h-16 animate-pulse rounded bg-surface-subtle" />
          </div>
        ) : isInboxError ? (
          <div
            role="alert"
            className="flex flex-col items-start gap-3 rounded border border-destructive/30 bg-destructive/10 p-4 text-body-sm text-destructive"
          >
            <div className="flex items-center gap-2">
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>
                {extractApiErrorMessage(inboxError, "Unable to load notifications.")}
              </span>
            </div>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => {
                void refetchInbox();
              }}
            >
              Retry
            </Button>
          </div>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center justify-center gap-2 rounded border border-dashed border-border bg-surface-subtle/40 py-10 text-center">
            <Bell className="h-8 w-8 text-secondary-text" aria-hidden="true" />
            <p className="text-label-lg text-foreground">
              {unreadOnly ? "No unread notifications" : "No notifications yet"}
            </p>
            <p className="text-body-sm text-secondary-text">{emptyDescription}</p>
          </div>
        ) : (
          <ul className="flex flex-col divide-y divide-border rounded border border-border">
            {items.map((item) => {
              const isRead = item.read_at !== null;
              return (
                <li
                  key={item.id}
                  className={
                    isRead
                      ? "flex flex-col justify-between gap-3 bg-surface p-4 sm:flex-row sm:items-start"
                      : "flex flex-col justify-between gap-3 bg-primary-container/20 p-4 sm:flex-row sm:items-start"
                  }
                >
                  <div className="flex min-w-0 flex-1 flex-col gap-1">
                    <div className="flex flex-wrap items-center gap-2">
                      {!isRead ? (
                        <span
                          className="inline-block h-2 w-2 rounded-full bg-primary"
                          aria-label="Unread"
                        />
                      ) : null}
                      <span className="text-label-lg text-foreground">{item.title}</span>
                      <Badge variant="neutral">
                        {CATEGORY_LABELS[item.category] ?? item.category}
                      </Badge>
                      {item.priority === "high" || item.priority === "critical" ? (
                        <Badge variant={item.priority === "critical" ? "danger" : "warning"}>
                          {item.priority}
                        </Badge>
                      ) : null}
                    </div>
                    <p className="text-body-md text-secondary-text">{item.body}</p>
                    <span className="text-label-sm text-secondary-text">
                      {formatNotificationTime(item.created_at)}
                    </span>
                  </div>

                  {!isRead ? (
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      disabled={markReadMutation.isPending}
                      onClick={() => {
                        void handleMarkRead(item.id);
                      }}
                    >
                      Mark read
                    </Button>
                  ) : (
                    <span className="text-label-sm text-secondary-text">Read</span>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {/* Pagination */}
        {total > 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-2">
            <span className="text-body-sm text-secondary-text">
              Showing {offset + 1}–{offset + items.length} of {total}
            </span>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={!hasPrevPage}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))}
              >
                Previous
              </Button>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={!hasNextPage}
                onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
              >
                Next
              </Button>
            </div>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
