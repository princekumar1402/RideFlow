import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import { issueWsTicket } from "@/api/passenger/tracking";
import { listTripMessages, sendTripMessage } from "@/api/trips/chat";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import { isTerminalTripStatus } from "@/hooks/passenger/usePassengerTrips";
import {
  computeBackoffDelayMs,
  WS_BASE_RECONNECT_DELAY_MS,
  WS_MAX_RECONNECT_ATTEMPTS,
  WS_MAX_RECONNECT_DELAY_MS,
} from "@/hooks/passenger/useTripTrackingWs";
import { env } from "@/lib/env";
import { extractApiErrorMessage } from "@/lib/validation";
import type {
  ChatParticipantRole,
  TripChatWsFrame,
  TripMessageRead,
  TripStatus,
  WsConnectionStatus,
} from "@/types/passenger";

export const TRIP_CHAT_MAX_LENGTH = 500;

export type ChatDeliveryState = "sending" | "sent" | "failed";

export interface ChatMessageItem {
  localId: string;
  id?: string;
  trip_id: string;
  sender_role: ChatParticipantRole;
  sender_display_name?: string | null;
  body: string;
  client_message_id?: string | null;
  seq?: number;
  created_at: string;
  deliveryState: ChatDeliveryState;
  errorMessage?: string;
}

export interface UseTripChatOptions {
  tripId: string | undefined;
  tripStatus?: TripStatus;
  currentRole: ChatParticipantRole;
  enabled?: boolean;
  baseDelayMs?: number;
  maxDelayMs?: number;
  maxReconnectAttempts?: number;
  createWebSocket?: (url: string) => WebSocket;
}

export interface UseTripChatResult {
  messages: ChatMessageItem[];
  isLoadingHistory: boolean;
  historyError: string | null;
  connectionStatus: WsConnectionStatus;
  realtimeAvailable: boolean;
  reconnectAttempt: number;
  lastWsError: string | null;
  canSend: boolean;
  isTerminal: boolean;
  sendMessage: (body: string) => Promise<boolean>;
  retryMessage: (clientMessageId: string) => Promise<boolean>;
  refreshHistory: () => Promise<void>;
  reconnectNow: () => void;
}

function generateClientMessageId(): string {
  if (
    typeof crypto !== "undefined" &&
    typeof crypto.randomUUID === "function"
  ) {
    return crypto.randomUUID();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function toConfirmedItem(msg: TripMessageRead): ChatMessageItem {
  return {
    localId: msg.id,
    id: msg.id,
    trip_id: msg.trip_id,
    sender_role: msg.sender_role,
    sender_display_name: msg.sender_display_name ?? null,
    body: msg.body,
    client_message_id: msg.client_message_id ?? null,
    seq: msg.seq,
    created_at: msg.created_at,
    deliveryState: "sent",
  };
}

export function mergeConfirmedMessages(
  prevConfirmed: ChatMessageItem[],
  incoming: readonly TripMessageRead[]
): ChatMessageItem[] {
  if (incoming.length === 0) {
    return prevConfirmed;
  }
  const byId = new Map<string, ChatMessageItem>();
  for (const item of prevConfirmed) {
    if (item.id) {
      byId.set(item.id, item);
    }
  }
  for (const msg of incoming) {
    byId.set(msg.id, toConfirmedItem(msg));
  }
  return Array.from(byId.values()).sort((a, b) => {
    const seqA = a.seq ?? Number.MAX_SAFE_INTEGER;
    const seqB = b.seq ?? Number.MAX_SAFE_INTEGER;
    if (seqA !== seqB) {
      return seqA - seqB;
    }
    return a.created_at.localeCompare(b.created_at);
  });
}

export function useTripChat({
  tripId,
  tripStatus,
  currentRole,
  enabled = true,
  baseDelayMs = WS_BASE_RECONNECT_DELAY_MS,
  maxDelayMs = WS_MAX_RECONNECT_DELAY_MS,
  maxReconnectAttempts = WS_MAX_RECONNECT_ATTEMPTS,
  createWebSocket,
}: UseTripChatOptions): UseTripChatResult {
  const queryClient = useQueryClient();

  const [confirmedMessages, setConfirmedMessages] = useState<ChatMessageItem[]>(
    []
  );
  const [pendingMessages, setPendingMessages] = useState<ChatMessageItem[]>([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [connectionStatus, setConnectionStatus] =
    useState<WsConnectionStatus>("idle");
  const [realtimeAvailable, setRealtimeAvailable] = useState(true);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);
  const [lastWsError, setLastWsError] = useState<string | null>(null);
  const [connectNonce, setConnectNonce] = useState(0);

  const wsRef = useRef<WebSocket | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const createWebSocketRef = useRef(createWebSocket);
  createWebSocketRef.current = createWebSocket;
  const activeTripIdRef = useRef<string | undefined>(tripId);
  const latestSeqRef = useRef(0);
  const reconnectAttemptsRef = useRef(0);
  const terminalLockRef = useRef(false);
  const unmountedRef = useRef(false);
  const intentionalCloseRef = useRef(false);

  const isTerminal = isTerminalTripStatus(tripStatus);
  const isChatActive =
    tripStatus === "accepted" || tripStatus === "in_progress";
  const canSend = Boolean(tripId && enabled && isChatActive && !isTerminal);

  const clearScheduledReconnect = useCallback(() => {
    if (timerRef.current !== null) {
      clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const closeActiveSocket = useCallback(() => {
    const current = wsRef.current;
    if (current) {
      intentionalCloseRef.current = true;
      wsRef.current = null;
      current.onopen = null;
      current.onmessage = null;
      current.onerror = null;
      current.onclose = null;
      if (
        current.readyState === WebSocket.CONNECTING ||
        current.readyState === WebSocket.OPEN
      ) {
        current.close(1000, "Client cleanup");
      }
    }
  }, []);

  const ingestMessages = useCallback((incoming: readonly TripMessageRead[]) => {
    if (incoming.length === 0) {
      return;
    }
    let maxSeq = latestSeqRef.current;
    const confirmedClientIds = new Set<string>();
    for (const msg of incoming) {
      if (msg.seq > maxSeq) {
        maxSeq = msg.seq;
      }
      if (msg.client_message_id) {
        confirmedClientIds.add(msg.client_message_id);
      }
    }
    latestSeqRef.current = maxSeq;

    setConfirmedMessages((prev) => mergeConfirmedMessages(prev, incoming));
    if (confirmedClientIds.size > 0) {
      setPendingMessages((prev) =>
        prev.filter(
          (item) =>
            !item.client_message_id ||
            !confirmedClientIds.has(item.client_message_id)
        )
      );
    }
  }, []);

  const fetchHistory = useCallback(
    async (afterSeq?: number) => {
      if (!tripId || !enabled) {
        return;
      }
      if (afterSeq === undefined) {
        setIsLoadingHistory(true);
      }
      setHistoryError(null);
      try {
        let cursor = afterSeq;
        let hasMore = true;
        let guard = 0;
        while (hasMore && guard < 20) {
          guard += 1;
          const page = await listTripMessages(tripId, {
            ...(cursor !== undefined ? { after_seq: cursor } : {}),
            limit: 100,
          });
          if (activeTripIdRef.current !== tripId || unmountedRef.current) {
            return;
          }
          ingestMessages(page.items);
          hasMore = page.has_more && page.items.length > 0;
          if (page.items.length > 0) {
            cursor = page.items[page.items.length - 1].seq;
          } else {
            hasMore = false;
          }
        }
      } catch (err) {
        if (!unmountedRef.current && activeTripIdRef.current === tripId) {
          setHistoryError(
            extractApiErrorMessage(err, "Unable to load trip messages.")
          );
        }
      } finally {
        if (!unmountedRef.current && activeTripIdRef.current === tripId) {
          setIsLoadingHistory(false);
        }
      }
    },
    [enabled, ingestMessages, tripId]
  );

  const refreshHistory = useCallback(async () => {
    await fetchHistory(
      latestSeqRef.current > 0 ? latestSeqRef.current : undefined
    );
  }, [fetchHistory]);

  const reconnectNow = useCallback(() => {
    if (terminalLockRef.current || !isChatActive) {
      return;
    }
    clearScheduledReconnect();
    reconnectAttemptsRef.current = 0;
    setReconnectAttempt(0);
    setLastWsError(null);
    setConnectNonce((n) => n + 1);
  }, [clearScheduledReconnect, isChatActive]);

  useEffect(() => {
    activeTripIdRef.current = tripId;
    latestSeqRef.current = 0;
    reconnectAttemptsRef.current = 0;
    terminalLockRef.current = false;
    setConfirmedMessages([]);
    setPendingMessages([]);
    setHistoryError(null);
    setReconnectAttempt(0);
    setLastWsError(null);
    setRealtimeAvailable(true);
  }, [tripId]);

  useEffect(() => {
    unmountedRef.current = false;
    return () => {
      unmountedRef.current = true;
      clearScheduledReconnect();
      closeActiveSocket();
    };
  }, [clearScheduledReconnect, closeActiveSocket]);

  useEffect(() => {
    if (!tripId || !enabled) {
      return;
    }
    void fetchHistory();
  }, [enabled, fetchHistory, tripId]);

  useEffect(() => {
    if (!tripId || !enabled) {
      clearScheduledReconnect();
      closeActiveSocket();
      setConnectionStatus("idle");
      return;
    }

    if (isTerminal) {
      terminalLockRef.current = true;
      clearScheduledReconnect();
      closeActiveSocket();
      setConnectionStatus("terminal");
      return;
    }

    if (!isChatActive) {
      clearScheduledReconnect();
      closeActiveSocket();
      setConnectionStatus("idle");
      return;
    }

    let cancelled = false;

    const connect = async () => {
      if (cancelled || unmountedRef.current || terminalLockRef.current) {
        return;
      }
      setConnectionStatus(
        reconnectAttemptsRef.current > 0 ? "reconnecting" : "connecting"
      );

      let ticket: string;
      try {
        const res = await issueWsTicket({
          purpose: "trip_chat",
          trip_id: tripId,
        });
        ticket = res.ticket;
      } catch (err) {
        if (cancelled || unmountedRef.current) {
          return;
        }
        if (axios.isAxiosError(err) && err.response?.status === 409) {
          terminalLockRef.current = true;
          setConnectionStatus("terminal");
          void queryClient.invalidateQueries({
            queryKey: passengerQueryKeys.trip(tripId),
          });
          return;
        }
        if (axios.isAxiosError(err) && err.response?.status === 503) {
          setRealtimeAvailable(false);
          setLastWsError("Real-time chat temporarily unavailable.");
        } else {
          setLastWsError(
            extractApiErrorMessage(err, "Unable to authorize chat WebSocket.")
          );
        }
        scheduleNextReconnect();
        return;
      }

      if (cancelled || unmountedRef.current) {
        return;
      }

      const wsUrl = `${env.wsBaseUrl}/trips/${tripId}/chat?ticket=${encodeURIComponent(ticket)}`;
      let socket: WebSocket;
      try {
        socket = createWebSocketRef.current
          ? createWebSocketRef.current(wsUrl)
          : new WebSocket(wsUrl);
      } catch {
        setLastWsError("Unable to open chat WebSocket connection.");
        scheduleNextReconnect();
        return;
      }

      intentionalCloseRef.current = false;
      wsRef.current = socket;

      socket.onopen = () => {
        if (cancelled || unmountedRef.current || wsRef.current !== socket) {
          return;
        }
        reconnectAttemptsRef.current = 0;
        setReconnectAttempt(0);
        setLastWsError(null);
        setRealtimeAvailable(true);
        setConnectionStatus("connected");
      };

      socket.onmessage = (event) => {
        if (cancelled || unmountedRef.current || wsRef.current !== socket) {
          return;
        }
        let frame: TripChatWsFrame;
        try {
          frame = JSON.parse(String(event.data)) as TripChatWsFrame;
        } catch {
          return;
        }

        if (frame.type === "heartbeat") {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: "ping" }));
          }
          return;
        }

        if (frame.type === "chat_ready") {
          if (frame.latest_seq > latestSeqRef.current) {
            void fetchHistory(
              latestSeqRef.current > 0 ? latestSeqRef.current : undefined
            );
          }
          return;
        }

        if (frame.type === "chat_message") {
          ingestMessages([frame.message]);
          return;
        }

        if (frame.type === "status") {
          if (frame.realtime_available === false) {
            setRealtimeAvailable(false);
          }
          return;
        }

        if (frame.type === "trip_status") {
          terminalLockRef.current = true;
          clearScheduledReconnect();
          setConnectionStatus("terminal");
          void queryClient.invalidateQueries({
            queryKey: passengerQueryKeys.trip(tripId),
          });
          void queryClient.invalidateQueries({
            queryKey: passengerQueryKeys.activeTrip(),
          });
        }
      };

      socket.onerror = () => {
        if (cancelled || unmountedRef.current || wsRef.current !== socket) {
          return;
        }
        setLastWsError("Chat WebSocket connection error.");
      };

      socket.onclose = (event) => {
        if (wsRef.current === socket) {
          wsRef.current = null;
        }
        if (cancelled || unmountedRef.current || intentionalCloseRef.current) {
          return;
        }
        if (terminalLockRef.current || event.code === 1000) {
          setConnectionStatus("terminal");
          return;
        }
        scheduleNextReconnect();
      };
    };

    const scheduleNextReconnect = () => {
      if (cancelled || unmountedRef.current || terminalLockRef.current) {
        return;
      }
      if (reconnectAttemptsRef.current >= maxReconnectAttempts) {
        setConnectionStatus("disconnected");
        return;
      }
      const delay = computeBackoffDelayMs(
        reconnectAttemptsRef.current,
        baseDelayMs,
        maxDelayMs
      );
      reconnectAttemptsRef.current += 1;
      setReconnectAttempt(reconnectAttemptsRef.current);
      setConnectionStatus("reconnecting");
      clearScheduledReconnect();
      timerRef.current = setTimeout(() => {
        void connect();
      }, delay);
    };

    void connect();

    return () => {
      cancelled = true;
      clearScheduledReconnect();
      closeActiveSocket();
    };
  }, [
    baseDelayMs,
    clearScheduledReconnect,
    closeActiveSocket,
    connectNonce,
    enabled,
    fetchHistory,
    ingestMessages,
    isChatActive,
    isTerminal,
    maxDelayMs,
    maxReconnectAttempts,
    queryClient,
    tripId,
  ]);

  const sendMessage = useCallback(
    async (rawBody: string): Promise<boolean> => {
      if (!tripId || !canSend) {
        return false;
      }
      if (!rawBody.trim() || rawBody.length > TRIP_CHAT_MAX_LENGTH) {
        return false;
      }
      const clientMessageId = generateClientMessageId();
      const pending: ChatMessageItem = {
        localId: clientMessageId,
        trip_id: tripId,
        sender_role: currentRole,
        body: rawBody,
        client_message_id: clientMessageId,
        created_at: new Date().toISOString(),
        deliveryState: "sending",
      };
      setPendingMessages((prev) => [...prev, pending]);

      try {
        const ack = await sendTripMessage(tripId, {
          body: rawBody,
          client_message_id: clientMessageId,
        });
        ingestMessages([ack]);
        return true;
      } catch (err) {
        const errorMessage = extractApiErrorMessage(
          err,
          "Failed to send message."
        );
        setPendingMessages((prev) =>
          prev.map((item) =>
            item.client_message_id === clientMessageId
              ? { ...item, deliveryState: "failed", errorMessage }
              : item
          )
        );
        return false;
      }
    },
    [canSend, currentRole, ingestMessages, tripId]
  );

  const retryMessage = useCallback(
    async (clientMessageId: string): Promise<boolean> => {
      if (!tripId || !canSend) {
        return false;
      }
      const target = pendingMessages.find(
        (m) =>
          m.client_message_id === clientMessageId && m.deliveryState === "failed"
      );
      if (!target) {
        return false;
      }
      setPendingMessages((prev) =>
        prev.map((item) =>
          item.client_message_id === clientMessageId
            ? { ...item, deliveryState: "sending", errorMessage: undefined }
            : item
        )
      );
      try {
        const ack = await sendTripMessage(tripId, {
          body: target.body,
          client_message_id: clientMessageId,
        });
        ingestMessages([ack]);
        return true;
      } catch (err) {
        const errorMessage = extractApiErrorMessage(
          err,
          "Failed to send message."
        );
        setPendingMessages((prev) =>
          prev.map((item) =>
            item.client_message_id === clientMessageId
              ? { ...item, deliveryState: "failed", errorMessage }
              : item
          )
        );
        return false;
      }
    },
    [canSend, ingestMessages, pendingMessages, tripId]
  );

  const messages = useMemo<ChatMessageItem[]>(() => {
    const confirmedClientIds = new Set(
      confirmedMessages
        .map((m) => m.client_message_id)
        .filter((v): v is string => Boolean(v))
    );
    const remainingPending = pendingMessages.filter(
      (p) => !p.client_message_id || !confirmedClientIds.has(p.client_message_id)
    );
    return [...confirmedMessages, ...remainingPending];
  }, [confirmedMessages, pendingMessages]);

  return {
    messages,
    isLoadingHistory,
    historyError,
    connectionStatus,
    realtimeAvailable,
    reconnectAttempt,
    lastWsError,
    canSend,
    isTerminal,
    sendMessage,
    retryMessage,
    refreshHistory,
    reconnectNow,
  };
}
