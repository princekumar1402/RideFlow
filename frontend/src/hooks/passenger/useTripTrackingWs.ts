import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import { issueWsTicket } from "@/api/passenger/tracking";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import { isTerminalTripStatus } from "@/hooks/passenger/usePassengerTrips";
import { env } from "@/lib/env";
import type {
  TripDriverLocationRead,
  TripRead,
  TripStatus,
  TripTrackingWsFrame,
  WsConnectionStatus,
} from "@/types/passenger";

export const WS_BASE_RECONNECT_DELAY_MS = 1_000;
export const WS_MAX_RECONNECT_DELAY_MS = 30_000;
export const WS_MAX_RECONNECT_ATTEMPTS = 6;

export function computeBackoffDelayMs(
  attempt: number,
  baseDelayMs = WS_BASE_RECONNECT_DELAY_MS,
  maxDelayMs = WS_MAX_RECONNECT_DELAY_MS
): number {
  const safeAttempt = Math.max(0, attempt);
  return Math.min(maxDelayMs, baseDelayMs * Math.pow(2, safeAttempt));
}

export function parseLocationTimestampMs(
  recordedAt?: string | null,
  updatedAt?: string | null
): number | null {
  const raw = recordedAt ?? updatedAt;
  if (!raw) {
    return null;
  }
  const ms = Date.parse(raw);
  return Number.isNaN(ms) ? null : ms;
}

export interface UseTripTrackingWsOptions {
  tripId: string | undefined;
  tripStatus?: TripStatus;
  enabled?: boolean;
  baseDelayMs?: number;
  maxDelayMs?: number;
  maxReconnectAttempts?: number;
  createWebSocket?: (url: string) => WebSocket;
}

export interface UseTripTrackingWsResult {
  connectionStatus: WsConnectionStatus;
  liveLocation: TripDriverLocationRead | null;
  realtimeAvailable: boolean;
  reconnectAttempt: number;
  lastError: string | null;
  reconnectNow: () => void;
}

export function useTripTrackingWs({
  tripId,
  tripStatus,
  enabled = true,
  baseDelayMs = WS_BASE_RECONNECT_DELAY_MS,
  maxDelayMs = WS_MAX_RECONNECT_DELAY_MS,
  maxReconnectAttempts = WS_MAX_RECONNECT_ATTEMPTS,
  createWebSocket,
}: UseTripTrackingWsOptions): UseTripTrackingWsResult {
  const queryClient = useQueryClient();

  const [connectionStatus, setConnectionStatus] =
    useState<WsConnectionStatus>("idle");
  const [liveLocation, setLiveLocation] =
    useState<TripDriverLocationRead | null>(null);
  const [realtimeAvailable, setRealtimeAvailable] = useState(true);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);
  const [lastError, setLastError] = useState<string | null>(null);
  const [connectNonce, setConnectNonce] = useState(0);

  const wsRef = useRef<WebSocket | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const createWebSocketRef = useRef(createWebSocket);
  createWebSocketRef.current = createWebSocket;
  const activeTripIdRef = useRef<string | undefined>(tripId);
  const reconnectAttemptsRef = useRef(0);
  const latestLocationTsRef = useRef<number | null>(null);
  const terminalLockRef = useRef(false);
  const unmountedRef = useRef(false);
  const intentionalCloseRef = useRef(false);
  const hadPriorDisconnectRef = useRef(false);

  const isTrackable =
    tripStatus === "accepted" || tripStatus === "in_progress";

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

  const reconnectNow = useCallback(() => {
    if (terminalLockRef.current || !isTrackable) {
      return;
    }
    clearScheduledReconnect();
    reconnectAttemptsRef.current = 0;
    setReconnectAttempt(0);
    setLastError(null);
    setConnectNonce((n) => n + 1);
  }, [clearScheduledReconnect, isTrackable]);

  useEffect(() => {
    activeTripIdRef.current = tripId;
    latestLocationTsRef.current = null;
    reconnectAttemptsRef.current = 0;
    terminalLockRef.current = false;
    hadPriorDisconnectRef.current = false;
    setLiveLocation(null);
    setReconnectAttempt(0);
    setLastError(null);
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
      clearScheduledReconnect();
      closeActiveSocket();
      setConnectionStatus("idle");
      return;
    }

    if (isTerminalTripStatus(tripStatus)) {
      terminalLockRef.current = true;
      clearScheduledReconnect();
      closeActiveSocket();
      setConnectionStatus("terminal");
      return;
    }

    if (!isTrackable) {
      clearScheduledReconnect();
      closeActiveSocket();
      setConnectionStatus("idle");
      return;
    }

    terminalLockRef.current = false;
    let effectCancelled = false;

    const scheduleReconnect = (fallbackReason?: string) => {
      if (
        effectCancelled ||
        unmountedRef.current ||
        terminalLockRef.current ||
        activeTripIdRef.current !== tripId
      ) {
        return;
      }
      hadPriorDisconnectRef.current = true;

      if (reconnectAttemptsRef.current >= maxReconnectAttempts) {
        setConnectionStatus("fallback_polling");
        if (fallbackReason) {
          setLastError(fallbackReason);
        }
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
      if (fallbackReason) {
        setLastError(fallbackReason);
      }

      clearScheduledReconnect();
      timerRef.current = setTimeout(() => {
        if (!effectCancelled && !unmountedRef.current && !terminalLockRef.current) {
          setConnectNonce((n) => n + 1);
        }
      }, delay);
    };

    const connect = async () => {
      clearScheduledReconnect();
      closeActiveSocket();
      setConnectionStatus(
        reconnectAttemptsRef.current > 0 ? "reconnecting" : "connecting"
      );

      let ticket: string;
      try {
        const resp = await issueWsTicket({
          purpose: "trip_tracking",
          trip_id: tripId,
        });
        ticket = resp.ticket;
      } catch (err) {
        if (effectCancelled || unmountedRef.current) {
          return;
        }
        if (axios.isAxiosError(err)) {
          const status = err.response?.status;
          if (status === 409 || status === 404 || status === 403) {
            void queryClient.invalidateQueries({
              queryKey: passengerQueryKeys.trip(tripId),
            });
            setConnectionStatus("fallback_polling");
            return;
          }
          if (status === 503) {
            setRealtimeAvailable(false);
            scheduleReconnect("Real-time tracking unavailable; using REST fallback.");
            return;
          }
        }
        scheduleReconnect("Unable to acquire WebSocket ticket; retrying...");
        return;
      }

      if (
        effectCancelled ||
        unmountedRef.current ||
        terminalLockRef.current ||
        activeTripIdRef.current !== tripId
      ) {
        return;
      }

      const wsUrl = `${env.wsBaseUrl}/trips/${tripId}/tracking?ticket=${encodeURIComponent(ticket)}`;
      const socket = createWebSocketRef.current
        ? createWebSocketRef.current(wsUrl)
        : new WebSocket(wsUrl);

      intentionalCloseRef.current = false;
      wsRef.current = socket;

      socket.onopen = () => {
        if (effectCancelled || unmountedRef.current || wsRef.current !== socket) {
          return;
        }
        setConnectionStatus("connected");
        setRealtimeAvailable(true);
        setLastError(null);

        if (hadPriorDisconnectRef.current) {
          hadPriorDisconnectRef.current = false;
          void queryClient.invalidateQueries({
            queryKey: passengerQueryKeys.trip(tripId),
          });
          void queryClient.invalidateQueries({
            queryKey: passengerQueryKeys.tripDriverLocation(tripId),
          });
        }
        reconnectAttemptsRef.current = 0;
        setReconnectAttempt(0);
      };

      socket.onmessage = (event: MessageEvent<string>) => {
        if (effectCancelled || unmountedRef.current || wsRef.current !== socket) {
          return;
        }
        let frame: TripTrackingWsFrame;
        try {
          frame = JSON.parse(String(event.data)) as TripTrackingWsFrame;
        } catch {
          return;
        }

        if (!frame || typeof frame !== "object") {
          return;
        }

        if (frame.type === "heartbeat") {
          if (socket.readyState === WebSocket.OPEN) {
            socket.send(JSON.stringify({ type: "pong" }));
          }
          return;
        }

        if (frame.type === "pong") {
          return;
        }

        if (frame.type === "snapshot") {
          const incomingTs = parseLocationTimestampMs(
            frame.recorded_at,
            frame.updated_at
          );
          if (
            latestLocationTsRef.current === null ||
            incomingTs === null ||
            incomingTs >= latestLocationTsRef.current
          ) {
            if (incomingTs !== null) {
              latestLocationTsRef.current = incomingTs;
            }
            const locSnapshot: TripDriverLocationRead = {
              trip_id: frame.trip_id,
              driver_profile_id: frame.driver_profile_id,
              latitude: frame.latitude,
              longitude: frame.longitude,
              accuracy_meters: frame.accuracy_meters,
              speed_mps: frame.speed_mps,
              heading_deg: frame.heading_deg,
              recorded_at: frame.recorded_at,
              updated_at: frame.updated_at,
              freshness_status: frame.freshness_status,
              source: frame.source,
              realtime_available: frame.realtime_available,
            };
            setLiveLocation(locSnapshot);
            setRealtimeAvailable(frame.realtime_available);
            queryClient.setQueryData(
              passengerQueryKeys.tripDriverLocation(tripId),
              locSnapshot
            );
          }
          return;
        }

        if (frame.type === "location_update") {
          const incomingTs = parseLocationTimestampMs(
            frame.recorded_at,
            frame.updated_at
          );
          if (
            latestLocationTsRef.current !== null &&
            incomingTs !== null &&
            incomingTs < latestLocationTsRef.current
          ) {
            // Reject stale/out-of-order location frames
            return;
          }
          if (incomingTs !== null) {
            latestLocationTsRef.current = incomingTs;
          }
          const nextLocBase: TripDriverLocationRead = {
            trip_id: frame.trip_id,
            driver_profile_id: frame.driver_profile_id,
            latitude: frame.latitude,
            longitude: frame.longitude,
            accuracy_meters: frame.accuracy_meters,
            speed_mps: frame.speed_mps,
            heading_deg: frame.heading_deg,
            recorded_at: frame.recorded_at,
            updated_at: frame.updated_at,
            freshness_status: frame.freshness_status,
            source: "redis",
            realtime_available: true,
          };
          setLiveLocation((prev) => ({
            ...nextLocBase,
            eta_seconds: frame.eta_seconds ?? prev?.eta_seconds ?? null,
            remaining_distance_meters:
              frame.remaining_distance_meters ??
              prev?.remaining_distance_meters ??
              null,
          }));
          queryClient.setQueryData<TripDriverLocationRead | undefined>(
            passengerQueryKeys.tripDriverLocation(tripId),
            (prev) => ({
              ...nextLocBase,
              eta_seconds: frame.eta_seconds ?? prev?.eta_seconds ?? null,
              remaining_distance_meters:
                frame.remaining_distance_meters ??
                prev?.remaining_distance_meters ??
                null,
            })
          );
          return;
        }

        if (frame.type === "trip_status") {
          queryClient.setQueryData<TripRead | undefined>(
            passengerQueryKeys.trip(tripId),
            (prev) =>
              prev
                ? {
                    ...prev,
                    status: frame.status,
                    cancellation_reason:
                      frame.reason ?? prev.cancellation_reason,
                  }
                : prev
          );
          void queryClient.invalidateQueries({
            queryKey: passengerQueryKeys.trip(tripId),
          });
          void queryClient.invalidateQueries({
            queryKey: ["passenger", "rides"],
          });

          if (isTerminalTripStatus(frame.status)) {
            terminalLockRef.current = true;
            clearScheduledReconnect();
            setConnectionStatus("terminal");
            intentionalCloseRef.current = true;
            if (
              socket.readyState === WebSocket.OPEN ||
              socket.readyState === WebSocket.CONNECTING
            ) {
              socket.close(1000, "Terminal trip status");
            }
          }
          return;
        }

        if (frame.type === "status") {
          if (frame.realtime_available === false) {
            setRealtimeAvailable(false);
          }
          if (frame.freshness) {
            setLiveLocation((prev) =>
              prev ? { ...prev, freshness_status: frame.freshness! } : prev
            );
          }
        }
      };

      socket.onerror = () => {
        if (effectCancelled || unmountedRef.current || wsRef.current !== socket) {
          return;
        }
        setLastError("WebSocket connection error.");
      };

      socket.onclose = (event: CloseEvent) => {
        if (wsRef.current === socket) {
          wsRef.current = null;
        }
        if (
          effectCancelled ||
          unmountedRef.current ||
          intentionalCloseRef.current ||
          terminalLockRef.current
        ) {
          return;
        }

        if (event.code === 1000) {
          terminalLockRef.current = true;
          clearScheduledReconnect();
          setConnectionStatus("terminal");
          void queryClient.invalidateQueries({
            queryKey: passengerQueryKeys.trip(tripId),
          });
          return;
        }

        if (event.code === 1013) {
          setRealtimeAvailable(false);
        }

        scheduleReconnect(
          event.code === 1008
            ? "WebSocket ticket rejected or expired; refreshing connection..."
            : "Live tracking disconnected; reconnecting..."
        );
      };
    };

    void connect();

    return () => {
      effectCancelled = true;
      clearScheduledReconnect();
      closeActiveSocket();
    };
  }, [
    tripId,
    tripStatus,
    isTrackable,
    enabled,
    connectNonce,
    baseDelayMs,
    maxDelayMs,
    maxReconnectAttempts,
    queryClient,
    clearScheduledReconnect,
    closeActiveSocket,
  ]);

  return {
    connectionStatus,
    liveLocation,
    realtimeAvailable,
    reconnectAttempt,
    lastError,
    reconnectNow,
  };
}
