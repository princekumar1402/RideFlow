import { useCallback, useEffect, useRef, useState } from "react";
import axios from "axios";
import { updateDriverLocation } from "@/api/driver/profile";
import { issueWsTicket } from "@/api/passenger/tracking";
import {
  WS_BASE_RECONNECT_DELAY_MS,
  WS_MAX_RECONNECT_ATTEMPTS,
  WS_MAX_RECONNECT_DELAY_MS,
  computeBackoffDelayMs,
} from "@/hooks/passenger/useTripTrackingWs";
import { env } from "@/lib/env";
import type {
  DriverLocationWsFrame,
  DriverLocationWsStatus,
  GeolocationReading,
} from "@/types/driver";

export const REST_FALLBACK_MIN_INTERVAL_MS = 5_000;

export interface UseDriverLocationWsOptions {
  driverProfileId?: string;
  enabled: boolean;
  reading: GeolocationReading | null;
  baseDelayMs?: number;
  maxDelayMs?: number;
  maxReconnectAttempts?: number;
  restFallbackMinIntervalMs?: number;
  createWebSocket?: (url: string) => WebSocket;
}

export interface UseDriverLocationWsResult {
  connectionStatus: DriverLocationWsStatus;
  lastAckAt: string | null;
  lastError: string | null;
  reconnectAttempt: number;
  restFallbackActive: boolean;
  reconnectNow: () => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

export function useDriverLocationWs({
  driverProfileId,
  enabled,
  reading,
  baseDelayMs = WS_BASE_RECONNECT_DELAY_MS,
  maxDelayMs = WS_MAX_RECONNECT_DELAY_MS,
  maxReconnectAttempts = WS_MAX_RECONNECT_ATTEMPTS,
  restFallbackMinIntervalMs = REST_FALLBACK_MIN_INTERVAL_MS,
  createWebSocket,
}: UseDriverLocationWsOptions): UseDriverLocationWsResult {
  const [connectionStatus, setConnectionStatus] =
    useState<DriverLocationWsStatus>("disconnected");
  const [lastAckAt, setLastAckAt] = useState<string | null>(null);
  const [lastError, setLastError] = useState<string | null>(null);
  const [reconnectAttempt, setReconnectAttempt] = useState(0);
  const [manualTrigger, setManualTrigger] = useState(0);

  const socketRef = useRef<WebSocket | null>(null);
  const socketReadyRef = useRef(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const generationRef = useRef(0);
  const reconnectAttemptsRef = useRef(0);
  const mountedRef = useRef(true);
  const lastSentTsRef = useRef<number>(0);
  const lastRestFallbackAtRef = useRef<number>(0);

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
    socketReadyRef.current = false;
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
    reconnectAttemptsRef.current = 0;
    setReconnectAttempt(0);
    setLastError(null);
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
    clearReconnectTimer();
    closeActiveSocket(1000, "Driver availability changed");
    reconnectAttemptsRef.current = 0;
    setReconnectAttempt(0);
    setLastError(null);

    if (!enabled || !driverProfileId) {
      setConnectionStatus("disconnected");
      return;
    }

    if (typeof WebSocket === "undefined" && !createWebSocketRef.current) {
      setConnectionStatus("fallback_polling");
      return;
    }

    const scheduleReconnect = (errorMessage: string | null) => {
      if (!mountedRef.current || generationRef.current !== currentGen) {
        return;
      }
      const nextAttempt = reconnectAttemptsRef.current + 1;
      if (nextAttempt > maxReconnectAttempts) {
        setConnectionStatus("fallback_polling");
        setLastError(
          errorMessage ?? "GPS WebSocket unavailable. Using REST fallback.",
        );
        return;
      }
      reconnectAttemptsRef.current = nextAttempt;
      setReconnectAttempt(nextAttempt);
      setConnectionStatus("reconnecting");
      if (errorMessage) {
        setLastError(errorMessage);
      }

      const delay = computeBackoffDelayMs(
        nextAttempt - 1,
        baseDelayMs,
        maxDelayMs,
      );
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
      setConnectionStatus(
        reconnectAttemptsRef.current > 0 ? "reconnecting" : "connecting",
      );

      try {
        const ticketRes = await issueWsTicket({
          purpose: "driver_location",
          trip_id: null,
        });

        if (!mountedRef.current || generationRef.current !== currentGen) {
          return;
        }

        const wsUrl = `${env.wsBaseUrl}/drivers/location?ticket=${encodeURIComponent(ticketRes.ticket)}`;
        const ws = createWebSocketRef.current
          ? createWebSocketRef.current(wsUrl)
          : new WebSocket(wsUrl);
        socketRef.current = ws;
        socketReadyRef.current = false;

        ws.onopen = () => {
          if (
            !mountedRef.current ||
            generationRef.current !== currentGen ||
            socketRef.current !== ws
          ) {
            return;
          }
          socketReadyRef.current = true;
          reconnectAttemptsRef.current = 0;
          setReconnectAttempt(0);
          setLastError(null);
          setConnectionStatus("connected");
        };

        ws.onmessage = (event: MessageEvent) => {
          if (
            !mountedRef.current ||
            generationRef.current !== currentGen ||
            socketRef.current !== ws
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

          const frame = parsed as DriverLocationWsFrame;

          if (frame.type === "connected") {
            socketReadyRef.current = true;
            setConnectionStatus("connected");
            return;
          }

          if (frame.type === "heartbeat") {
            try {
              ws.send(JSON.stringify({ type: "pong" }));
            } catch {
              // Ignore send errors on closing sockets
            }
            return;
          }

          if (frame.type === "ack") {
            setLastAckAt(frame.recorded_at ?? new Date().toISOString());
            return;
          }

          if (frame.type === "error") {
            const detail =
              typeof frame.detail === "string"
                ? frame.detail
                : `GPS WebSocket error (${frame.code}).`;
            setLastError(detail);
            if (frame.code === "driver_ineligible") {
              socketReadyRef.current = false;
              setConnectionStatus("error");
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
          setLastError("GPS WebSocket connection error.");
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
          socketReadyRef.current = false;

          if (closeEvent.code === 1000) {
            setConnectionStatus("disconnected");
            return;
          }

          if (closeEvent.code === 1008) {
            setConnectionStatus("error");
            setLastError(
              "GPS WebSocket rejected (ineligible or unauthorized).",
            );
            return;
          }

          scheduleReconnect("GPS WebSocket closed unexpectedly.");
        };
      } catch (err) {
        if (!mountedRef.current || generationRef.current !== currentGen) {
          return;
        }
        if (axios.isAxiosError(err)) {
          const status = err.response?.status;
          if (status === 401 || status === 403 || status === 409) {
            setConnectionStatus("error");
            setLastError("Driver is not authorized or eligible for GPS streaming.");
            return;
          }
        }
        scheduleReconnect("Failed to acquire GPS WebSocket ticket.");
      }
    };

    void connect();

    return () => {
      generationRef.current += 1;
      clearReconnectTimer();
      closeActiveSocket(1000, "Effect cleanup");
    };
  }, [
    baseDelayMs,
    clearReconnectTimer,
    closeActiveSocket,
    driverProfileId,
    enabled,
    manualTrigger,
    maxDelayMs,
    maxReconnectAttempts,
  ]);

  const restFallbackActive =
    enabled &&
    Boolean(driverProfileId) &&
    (connectionStatus === "fallback_polling" ||
      connectionStatus === "reconnecting");

  // Transmit GPS reading over active WebSocket or throttled REST fallback
  useEffect(() => {
    if (!enabled || !driverProfileId || !reading) {
      return;
    }

    if (reading.timestamp_ms <= lastSentTsRef.current) {
      return;
    }

    const ws = socketRef.current;
    if (
      connectionStatus === "connected" &&
      socketReadyRef.current &&
      ws &&
      ws.readyState === WebSocket.OPEN
    ) {
      lastSentTsRef.current = reading.timestamp_ms;
      ws.send(
        JSON.stringify({
          type: "location",
          latitude: reading.latitude,
          longitude: reading.longitude,
          accuracy_meters: reading.accuracy_meters,
          speed_mps: reading.speed_mps,
          heading_deg: reading.heading_deg,
          recorded_at: reading.recorded_at,
        }),
      );
      return;
    }

    if (restFallbackActive) {
      const now = Date.now();
      if (now - lastRestFallbackAtRef.current < restFallbackMinIntervalMs) {
        return;
      }
      lastRestFallbackAtRef.current = now;
      lastSentTsRef.current = reading.timestamp_ms;

      void updateDriverLocation({
        latitude: reading.latitude,
        longitude: reading.longitude,
        accuracy_meters: reading.accuracy_meters,
        speed_mps: reading.speed_mps,
        heading_deg: reading.heading_deg,
        recorded_at: reading.recorded_at,
      })
        .then((res) => {
          if (mountedRef.current) {
            setLastAckAt(res.recorded_at ?? res.updated_at);
            setLastError(null);
          }
        })
        .catch(() => {
          if (mountedRef.current) {
            setLastError("REST location fallback update failed.");
          }
        });
    }
  }, [
    connectionStatus,
    driverProfileId,
    enabled,
    reading,
    restFallbackActive,
    restFallbackMinIntervalMs,
  ]);

  return {
    connectionStatus,
    lastAckAt,
    lastError,
    reconnectAttempt,
    restFallbackActive,
    reconnectNow,
  };
}
