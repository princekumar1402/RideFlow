import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import { issueWsTicket } from "@/api/passenger/tracking";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import {
  WS_BASE_RECONNECT_DELAY_MS,
  WS_MAX_RECONNECT_ATTEMPTS,
  WS_MAX_RECONNECT_DELAY_MS,
  computeBackoffDelayMs,
} from "@/hooks/passenger/useTripTrackingWs";
import { env } from "@/lib/env";
import type {
  NotificationCategory,
  NotificationPage,
  NotificationPriority,
  NotificationRead,
  NotificationWsFrame,
  UnreadCountResponse,
  WsConnectionStatus,
} from "@/types/passenger";

type NotificationRecipientRole = NotificationRead["recipient_role"];

export interface UseNotificationWsOptions {
  userId?: string;
  recipientRole?: NotificationRecipientRole;
  enabled?: boolean;
  baseDelayMs?: number;
  maxDelayMs?: number;
  maxReconnectAttempts?: number;
  createWebSocket?: (url: string) => WebSocket;
}

export interface UseNotificationWsResult {
  connectionStatus: WsConnectionStatus;
  realtimeAvailable: boolean;
  reconnectAttempt: number;
  lastError: string | null;
  reconnectNow: () => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function toNotificationReadFromFrame(
  frame: Extract<NotificationWsFrame, { type: "notification" }>,
  userId: string,
  recipientRole: NotificationRecipientRole,
): NotificationRead {
  return {
    id: frame.notification_id,
    recipient_user_id: userId,
    recipient_role: recipientRole,
    event_type: frame.event_type,
    category: frame.category as NotificationCategory,
    priority: frame.priority as NotificationPriority,
    is_mandatory: false,
    title: frame.title,
    body: frame.body,
    data: frame.data ?? {},
    source_entity_type: null,
    source_entity_id: null,
    read_at: null,
    archived_at: null,
    expires_at: null,
    created_at: frame.created_at,
    updated_at: frame.created_at,
  };
}

export function useNotificationWs({
  userId,
  recipientRole = "passenger",
  enabled = true,
  baseDelayMs = WS_BASE_RECONNECT_DELAY_MS,
  maxDelayMs = WS_MAX_RECONNECT_DELAY_MS,
  maxReconnectAttempts = WS_MAX_RECONNECT_ATTEMPTS,
  createWebSocket,
}: UseNotificationWsOptions): UseNotificationWsResult {
  const queryClient = useQueryClient();
  const [connectionStatus, setConnectionStatus] = useState<WsConnectionStatus>(
    enabled && userId ? "connecting" : "disconnected",
  );
  const [realtimeAvailable, setRealtimeAvailable] = useState(true);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);
  const [lastError, setLastError] = useState<string | null>(null);
  const [manualTrigger, setManualTrigger] = useState(0);

  const socketRef = useRef<WebSocket | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const generationRef = useRef(0);
  const reconnectAttemptsRef = useRef(0);
  const wasDisconnectedRef = useRef(false);
  const lastSessionRef = useRef<{ userId?: string; enabled: boolean }>({
    userId,
    enabled,
  });
  const seenIdsRef = useRef<Set<string>>(new Set());
  const mountedRef = useRef(true);
  const activeUserIdRef = useRef<string | undefined>(userId);
  const activeRoleRef = useRef<NotificationRecipientRole>(recipientRole);
  activeRoleRef.current = recipientRole;
  const createWebSocketRef = useRef(createWebSocket);
  createWebSocketRef.current = createWebSocket;

  const clearReconnectTimer = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const closeActiveSocket = useCallback((code = 1000, reason = "Client cleanup") => {
    const ws = socketRef.current;
    socketRef.current = null;
    if (ws) {
      ws.onopen = null;
      ws.onmessage = null;
      ws.onerror = null;
      ws.onclose = null;
      try {
        if (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING) {
          ws.close(code, reason);
        }
      } catch {
        // Ignore close errors during teardown
      }
    }
  }, []);

  const reconnectNow = useCallback(() => {
    if (reconnectAttemptsRef.current > 0 || socketRef.current === null) {
      wasDisconnectedRef.current = true;
    }
    reconnectAttemptsRef.current = 0;
    setReconnectAttempt(0);
    setLastError(null);
    setRealtimeAvailable(true);
    setManualTrigger((prev) => prev + 1);
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearReconnectTimer();
      closeActiveSocket(1000, "Component unmounted");
    };
  }, [clearReconnectTimer, closeActiveSocket]);

  useEffect(() => {
    generationRef.current += 1;
    const currentGen = generationRef.current;
    activeUserIdRef.current = userId;
    clearReconnectTimer();
    closeActiveSocket(1000, "Session changed");
    seenIdsRef.current.clear();
    reconnectAttemptsRef.current = 0;
    if (
      lastSessionRef.current.userId !== userId ||
      lastSessionRef.current.enabled !== enabled
    ) {
      wasDisconnectedRef.current = false;
      lastSessionRef.current = { userId, enabled };
    }
    setReconnectAttempt(0);
    setLastError(null);
    setRealtimeAvailable(true);

    if (!enabled || !userId) {
      setConnectionStatus("disconnected");
      return;
    }

    if (typeof WebSocket === "undefined" && !createWebSocketRef.current) {
      setRealtimeAvailable(false);
      setConnectionStatus("fallback_polling");
      return;
    }

    const scheduleReconnect = (errorMessage: string | null) => {
      if (!mountedRef.current || generationRef.current !== currentGen) {
        return;
      }
      wasDisconnectedRef.current = true;
      const nextAttempt = reconnectAttemptsRef.current + 1;
      if (nextAttempt > maxReconnectAttempts) {
        setRealtimeAvailable(false);
        setConnectionStatus("fallback_polling");
        setLastError(errorMessage ?? "Real-time notifications unavailable. Using REST polling.");
        return;
      }
      reconnectAttemptsRef.current = nextAttempt;
      setReconnectAttempt(nextAttempt);
      setConnectionStatus("reconnecting");
      if (errorMessage) {
        setLastError(errorMessage);
      }

      const delay = computeBackoffDelayMs(nextAttempt - 1, baseDelayMs, maxDelayMs);
      clearReconnectTimer();
      timerRef.current = setTimeout(() => {
        if (!mountedRef.current || generationRef.current !== currentGen) {
          return;
        }
        void connect();
      }, delay);
    };

    const connect = async () => {
      if (!mountedRef.current || generationRef.current !== currentGen) {
        return;
      }

      closeActiveSocket(1000, "Replacing socket");
      setConnectionStatus(reconnectAttemptsRef.current > 0 ? "reconnecting" : "connecting");

      try {
        const ticketRes = await issueWsTicket({
          purpose: "user_notifications",
          trip_id: null,
        });

        if (
          !mountedRef.current ||
          generationRef.current !== currentGen ||
          activeUserIdRef.current !== userId
        ) {
          return;
        }

        const wsUrl = `${env.wsBaseUrl}/notifications?ticket=${encodeURIComponent(ticketRes.ticket)}`;
        const ws = createWebSocketRef.current
          ? createWebSocketRef.current(wsUrl)
          : new WebSocket(wsUrl);
        socketRef.current = ws;

        ws.onopen = () => {
          if (
            !mountedRef.current ||
            generationRef.current !== currentGen ||
            socketRef.current !== ws
          ) {
            return;
          }
          const recoveringFromDisconnect = wasDisconnectedRef.current;
          wasDisconnectedRef.current = false;
          reconnectAttemptsRef.current = 0;
          setReconnectAttempt(0);
          setLastError(null);
          setRealtimeAvailable(true);
          setConnectionStatus("connected");
          if (recoveringFromDisconnect) {
            void queryClient.invalidateQueries({
              queryKey: [...passengerQueryKeys.all, "notifications", "list"],
            });
            void queryClient.invalidateQueries({
              queryKey: passengerQueryKeys.unreadCount(),
            });
          }
        };

        ws.onmessage = (event: MessageEvent) => {
          if (
            !mountedRef.current ||
            generationRef.current !== currentGen ||
            socketRef.current !== ws ||
            activeUserIdRef.current !== userId
          ) {
            return;
          }

          let parsed: unknown;
          try {
            parsed = JSON.parse(String(event.data));
          } catch {
            return;
          }

          if (!isRecord(parsed) || typeof parsed.type !== "string") {
            return;
          }

          const frame = parsed as NotificationWsFrame;

          if (frame.type === "heartbeat") {
            try {
              ws.send(JSON.stringify({ type: "pong" }));
            } catch {
              // Ignore send errors on closing sockets
            }
            return;
          }

          if (frame.type === "status") {
            if (frame.realtime_available === false) {
              setRealtimeAvailable(false);
              setConnectionStatus("fallback_polling");
            }
            return;
          }

          if (frame.type === "notification_snapshot") {
            for (const item of frame.items) {
              seenIdsRef.current.add(item.id);
            }
            queryClient.setQueryData<UnreadCountResponse>(passengerQueryKeys.unreadCount(), {
              unread_count: frame.unread_count,
            });
            void queryClient.invalidateQueries({
              queryKey: [...passengerQueryKeys.all, "notifications", "list"],
            });
            return;
          }

          if (frame.type === "notification") {
            if (seenIdsRef.current.has(frame.notification_id)) {
              return;
            }
            seenIdsRef.current.add(frame.notification_id);

            const incoming = toNotificationReadFromFrame(
              frame,
              userId,
              activeRoleRef.current,
            );
            let addedToUnreadCache = false;

            const listEntries = queryClient.getQueriesData<NotificationPage>({
              queryKey: [...passengerQueryKeys.all, "notifications", "list"],
            });

            for (const [queryKey, old] of listEntries) {
              if (!old || !Array.isArray(old.items)) {
                continue;
              }
              const rawParams = Array.isArray(queryKey) ? queryKey[3] : undefined;
              const filterParams = isRecord(rawParams) ? rawParams : undefined;
              const categoryFilter =
                typeof filterParams?.category === "string"
                  ? filterParams.category
                  : undefined;
              const unreadOnlyFilter = filterParams?.unread_only === true;

              if (categoryFilter && categoryFilter !== incoming.category) {
                queryClient.setQueryData<NotificationPage>(queryKey, {
                  ...old,
                  unread_count: old.unread_count + 1,
                });
                continue;
              }

              if (unreadOnlyFilter && incoming.read_at !== null) {
                continue;
              }

              const alreadyInPage = old.items.some((item) => item.id === incoming.id);
              if (alreadyInPage) {
                continue;
              }
              addedToUnreadCache = true;
              if (old.offset > 0) {
                queryClient.setQueryData<NotificationPage>(queryKey, {
                  ...old,
                  total: old.total + 1,
                  unread_count: old.unread_count + 1,
                });
                continue;
              }
              queryClient.setQueryData<NotificationPage>(queryKey, {
                ...old,
                total: old.total + 1,
                unread_count: old.unread_count + 1,
                items: [incoming, ...old.items].slice(0, old.limit || 20),
              });
            }

            queryClient.setQueryData<UnreadCountResponse>(
              passengerQueryKeys.unreadCount(),
              (old) => {
                if (!old) {
                  return { unread_count: 1 };
                }
                return { unread_count: old.unread_count + 1 };
              },
            );

            if (!addedToUnreadCache) {
              void queryClient.invalidateQueries({
                queryKey: [...passengerQueryKeys.all, "notifications", "list"],
              });
            }
          }
        };

        ws.onerror = () => {
          if (
            !mountedRef.current ||
            generationRef.current !== currentGen ||
            socketRef.current !== ws
          ) {
            return;
          }
          setLastError("Notification WebSocket connection error.");
        };

        ws.onclose = (closeEvent: CloseEvent) => {
          if (
            !mountedRef.current ||
            generationRef.current !== currentGen ||
            socketRef.current !== ws
          ) {
            return;
          }
          socketRef.current = null;

          if (closeEvent.code === 1000) {
            setConnectionStatus("disconnected");
            return;
          }

          if (closeEvent.code === 1013) {
            setRealtimeAvailable(false);
            scheduleReconnect("Notification service temporarily unavailable.");
            return;
          }

          if (closeEvent.code === 1008) {
            scheduleReconnect("Notification ticket expired or rejected.");
            return;
          }

          scheduleReconnect("Notification connection closed unexpectedly.");
        };
      } catch (err) {
        if (!mountedRef.current || generationRef.current !== currentGen) {
          return;
        }
        if (axios.isAxiosError(err)) {
          const status = err.response?.status;
          if (status === 401 || status === 403) {
            setRealtimeAvailable(false);
            setConnectionStatus("fallback_polling");
            setLastError("Unable to authenticate live notifications.");
            return;
          }
        }
        scheduleReconnect("Failed to establish live notification connection.");
      }
    };

    const handleOnline = () => {
      if (!mountedRef.current || generationRef.current !== currentGen) {
        return;
      }
      if (socketRef.current === null) {
        reconnectNow();
      }
    };
    if (typeof window !== "undefined") {
      window.addEventListener("online", handleOnline);
    }

    void connect();

    return () => {
      generationRef.current += 1;
      if (typeof window !== "undefined") {
        window.removeEventListener("online", handleOnline);
      }
      clearReconnectTimer();
      closeActiveSocket(1000, "Effect cleanup");
    };
  }, [
    baseDelayMs,
    clearReconnectTimer,
    closeActiveSocket,
    enabled,
    manualTrigger,
    maxDelayMs,
    maxReconnectAttempts,
    queryClient,
    reconnectNow,
    recipientRole,
    userId,
  ]);

  return {
    connectionStatus,
    realtimeAvailable,
    reconnectAttempt,
    lastError,
    reconnectNow,
  };
}
