import { useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  Bell,
  Lock,
  Mail,
  ShieldCheck,
} from "lucide-react";
import { useOutletContext } from "react-router-dom";
import {
  NotificationConnectionBadge,
  NotificationInboxCard,
} from "@/components/notifications/NotificationInboxCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useNotificationPreferencesQuery,
  useUnreadNotificationCountQuery,
  useUpdateNotificationPreferencesMutation,
} from "@/hooks/passenger";
import type { UseNotificationWsResult } from "@/hooks/passenger/useNotificationWs";
import { extractApiErrorMessage, notificationPreferencesUpdateSchema } from "@/lib/validation";
import type {
  NotificationCategory,
  NotificationChannel,
  NotificationEffectivePreferenceRead,
  NotificationPreferenceUpdateItem,
} from "@/types/passenger";

const FALLBACK_POLL_INTERVAL_MS = 30_000;

const CATEGORY_LABELS: Record<NotificationCategory, string> = {
  trip: "Trip Updates",
  dispatch: "Driver Dispatch",
  payment: "Payments & Refunds",
  payout: "Payouts",
  admin_alert: "System Alerts",
};

const CHANNEL_LABELS: Record<NotificationChannel, string> = {
  in_app: "In-App",
  email: "Email",
};

function prefKey(category: NotificationCategory, channel: NotificationChannel): string {
  return `${category}:${channel}`;
}

export interface PassengerOutletContext {
  notificationWs?: UseNotificationWsResult;
}

export function NotificationsPreferencesPage() {
  const outletContext = useOutletContext<PassengerOutletContext | null>();
  const wsState = outletContext?.notificationWs;
  const isWsConnected = wsState?.connectionStatus === "connected";
  const pollInterval: number | false = isWsConnected ? false : FALLBACK_POLL_INTERVAL_MS;

  const [draftPrefs, setDraftPrefs] = useState<Record<string, boolean>>({});
  const [prefSaveSuccess, setPrefSaveSuccess] = useState<string | null>(null);
  const [prefSaveError, setPrefSaveError] = useState<string | null>(null);

  const { data: unreadData } = useUnreadNotificationCountQuery(true, pollInterval);
  const unreadCount = unreadData?.unread_count ?? 0;

  const {
    data: preferences,
    isLoading: isPrefsLoading,
    isError: isPrefsError,
    error: prefsError,
    refetch: refetchPrefs,
  } = useNotificationPreferencesQuery(true);
  const updatePrefsMutation = useUpdateNotificationPreferencesMutation();

  useEffect(() => {
    if (!preferences) {
      return;
    }
    const next: Record<string, boolean> = {};
    for (const pref of preferences) {
      next[prefKey(pref.category, pref.channel)] = pref.enabled;
    }
    setDraftPrefs(next);
  }, [preferences]);

  const dirtyPreferences = useMemo<NotificationPreferenceUpdateItem[]>(() => {
    if (!preferences) {
      return [];
    }
    const changed: NotificationPreferenceUpdateItem[] = [];
    for (const pref of preferences) {
      if (pref.is_locked) {
        continue;
      }
      const key = prefKey(pref.category, pref.channel);
      const draftValue = draftPrefs[key];
      if (typeof draftValue === "boolean" && draftValue !== pref.enabled) {
        changed.push({
          category: pref.category,
          channel: pref.channel,
          enabled: draftValue,
        });
      }
    }
    return changed;
  }, [draftPrefs, preferences]);

  const handleTogglePref = (pref: NotificationEffectivePreferenceRead) => {
    if (pref.is_locked) {
      return;
    }
    setPrefSaveSuccess(null);
    setPrefSaveError(null);
    const key = prefKey(pref.category, pref.channel);
    setDraftPrefs((prev) => ({
      ...prev,
      [key]: !(prev[key] ?? pref.enabled),
    }));
  };

  const handleResetPrefs = () => {
    if (!preferences) {
      return;
    }
    const reset: Record<string, boolean> = {};
    for (const pref of preferences) {
      reset[prefKey(pref.category, pref.channel)] = pref.enabled;
    }
    setDraftPrefs(reset);
    setPrefSaveSuccess(null);
    setPrefSaveError(null);
  };

  const handleSavePrefs = async () => {
    setPrefSaveSuccess(null);
    setPrefSaveError(null);

    const parsed = notificationPreferencesUpdateSchema.safeParse({
      preferences: dirtyPreferences,
    });
    if (!parsed.success) {
      setPrefSaveError(
        parsed.error.issues[0]?.message ?? "Select at least one preference change to save.",
      );
      return;
    }

    try {
      await updatePrefsMutation.mutateAsync(parsed.data);
      setPrefSaveSuccess("Notification preferences updated.");
    } catch (err) {
      setPrefSaveError(
        extractApiErrorMessage(err, "Failed to update notification preferences."),
      );
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-headline-md text-foreground">Notifications & Preferences</h1>
          <p className="text-body-md text-secondary-text">
            Track real-time ride alerts and choose how RideFlow reaches you.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <NotificationConnectionBadge wsState={wsState} />
          <Badge variant={unreadCount > 0 ? "primary" : "neutral"}>
            {unreadCount} unread
          </Badge>
        </div>
      </div>

      <NotificationInboxCard wsState={wsState} />

      {/* Preferences Card */}
      <Card>
        <CardHeader className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-5 w-5 text-primary" aria-hidden="true" />
            <CardTitle>Notification Preferences</CardTitle>
          </div>
          <span className="text-body-sm text-secondary-text">
            Mandatory safety and financial notifications cannot be turned off.
          </span>
        </CardHeader>

        <CardContent className="flex flex-col gap-gutter-md">
          {prefSaveError ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded border border-destructive/30 bg-destructive/10 px-3 py-2 text-body-sm text-destructive"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{prefSaveError}</span>
            </div>
          ) : null}

          {prefSaveSuccess ? (
            <div
              role="status"
              className="flex items-center gap-2 rounded border border-success/30 bg-success/10 px-3 py-2 text-body-sm text-foreground"
            >
              <ShieldCheck className="h-4 w-4 shrink-0 text-success" aria-hidden="true" />
              <span>{prefSaveSuccess}</span>
            </div>
          ) : null}

          {isPrefsLoading ? (
            <div className="flex flex-col gap-3 py-2" aria-busy="true">
              <div className="h-12 animate-pulse rounded bg-surface-subtle" />
              <div className="h-12 animate-pulse rounded bg-surface-subtle" />
            </div>
          ) : isPrefsError ? (
            <div
              role="alert"
              className="flex flex-col items-start gap-3 rounded border border-destructive/30 bg-destructive/10 p-4 text-body-sm text-destructive"
            >
              <span>
                {extractApiErrorMessage(prefsError, "Unable to load notification preferences.")}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => {
                  void refetchPrefs();
                }}
              >
                Retry
              </Button>
            </div>
          ) : !preferences || preferences.length === 0 ? (
            <p className="text-body-sm text-secondary-text">
              No configurable notification preferences are available.
            </p>
          ) : (
            <>
              <div className="flex flex-col divide-y divide-border rounded border border-border">
                {preferences.map((pref) => {
                  const key = prefKey(pref.category, pref.channel);
                  const checked = draftPrefs[key] ?? pref.enabled;
                  const categoryLabel = CATEGORY_LABELS[pref.category] ?? pref.category;
                  const channelLabel = CHANNEL_LABELS[pref.channel] ?? pref.channel;

                  return (
                    <label
                      key={key}
                      className="flex items-center justify-between gap-4 p-4"
                    >
                      <div className="flex flex-col gap-1">
                        <div className="flex flex-wrap items-center gap-2">
                          {pref.channel === "email" ? (
                            <Mail className="h-4 w-4 text-secondary-text" aria-hidden="true" />
                          ) : (
                            <Bell className="h-4 w-4 text-secondary-text" aria-hidden="true" />
                          )}
                          <span className="text-label-lg text-foreground">
                            {categoryLabel} — {channelLabel}
                          </span>
                          {pref.is_locked ? (
                            <Badge variant="neutral" className="gap-1">
                              <Lock className="h-3 w-3" aria-hidden="true" />
                              Mandatory
                            </Badge>
                          ) : null}
                        </div>
                        <span className="text-body-sm text-secondary-text">
                          {pref.is_locked
                            ? "Required for account, trip, or financial integrity."
                            : `Receive ${categoryLabel.toLowerCase()} via ${channelLabel.toLowerCase()}.`}
                        </span>
                      </div>

                      <input
                        type="checkbox"
                        aria-label={`${categoryLabel} ${channelLabel}`}
                        checked={checked}
                        disabled={pref.is_locked || updatePrefsMutation.isPending}
                        onChange={() => handleTogglePref(pref)}
                        className="h-4 w-4 accent-primary disabled:cursor-not-allowed disabled:opacity-60"
                      />
                    </label>
                  );
                })}
              </div>

              <div className="flex flex-wrap items-center justify-end gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={dirtyPreferences.length === 0 || updatePrefsMutation.isPending}
                  onClick={handleResetPrefs}
                >
                  Reset
                </Button>
                <Button
                  type="button"
                  disabled={dirtyPreferences.length === 0 || updatePrefsMutation.isPending}
                  onClick={() => {
                    void handleSavePrefs();
                  }}
                >
                  {updatePrefsMutation.isPending ? "Saving..." : "Save Preferences"}
                </Button>
              </div>
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
