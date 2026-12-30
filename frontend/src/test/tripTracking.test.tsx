import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { apiClient, resetAuthInterceptorState } from "@/api/client";
import { queryClient } from "@/app/queryClient";
import { AuthProvider } from "@/auth/AuthContext";
import { clearTokens, setTokenPair } from "@/auth/tokenStorage";
import {
  computeBackoffDelayMs,
  useTripTrackingWs,
} from "@/hooks/passenger/useTripTrackingWs";
import {
  useTripDriverLocationQuery,
  useTripQuery,
} from "@/hooks/passenger/usePassengerTrips";
import { ActiveTripTrackingPage } from "@/pages/passenger/ActiveTripTrackingPage";

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readonly url: string;
  readyState: number = MockWebSocket.CONNECTING;
  sent: string[] = [];
  closeCalls: Array<{ code?: number; reason?: string }> = [];

  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent<string>) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code?: number, reason?: string): void {
    this.closeCalls.push({ code, reason });
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({ code: code ?? 1000, reason: reason ?? "" } as CloseEvent);
  }

  triggerOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event("open"));
  }

  triggerMessage(payload: unknown): void {
    this.onmessage?.({
      data: JSON.stringify(payload),
    } as MessageEvent<string>);
  }

  triggerClose(code: number, reason = ""): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({ code, reason } as CloseEvent);
  }
}

function makeResponse<T>(
  config: InternalAxiosRequestConfig,
  status: number,
  data: T
): AxiosResponse<T> {
  return {
    data,
    status,
    statusText: String(status),
    headers: {},
    config,
  };
}

function makeHttpError<T>(
  config: InternalAxiosRequestConfig,
  status: number,
  data: T
): AxiosError<T> {
  return new AxiosError(
    `Request failed with status ${status}`,
    "ERR_BAD_REQUEST",
    config,
    null,
    makeResponse(config, status, data)
  );
}

function makeTrip(overrides: Record<string, unknown> = {}) {
  return {
    id: "trip-4410",
    ride_request_id: "ride-84922",
    dispatch_id: "disp-1",
    passenger_id: "usr-90412",
    driver_profile_id: "drv-prof-77",
    status: "in_progress",
    accepted_at: "2026-12-13T10:01:00Z",
    started_at: "2026-12-13T10:03:00Z",
    completed_at: null,
    cancelled_at: null,
    cancellation_reason: null,
    created_at: "2026-12-13T10:00:30Z",
    updated_at: "2026-12-13T10:03:00Z",
    ...overrides,
  };
}

function makeRide() {
  return {
    id: "ride-84922",
    passenger_id: "usr-90412",
    pickup_address: "Indiranagar 100ft Rd, Bengaluru",
    pickup_latitude: 12.9784,
    pickup_longitude: 77.6408,
    dropoff_address: "MG Road Metro Station, Bengaluru",
    dropoff_latitude: 12.9756,
    dropoff_longitude: 77.6066,
    ride_type: "standard",
    passenger_count: 1,
    status: "requested",
    requested_at: "2026-12-13T10:00:00Z",
    expires_at: "2026-12-13T10:15:00Z",
    cancelled_at: null,
    cancellation_reason: null,
    expired_at: null,
    created_at: "2026-12-13T10:00:00Z",
    updated_at: "2026-12-13T10:00:00Z",
  };
}

function makeLocation(overrides: Record<string, unknown> = {}) {
  return {
    trip_id: "trip-4410",
    driver_profile_id: "drv-prof-77",
    latitude: 12.977,
    longitude: 77.63,
    accuracy_meters: 8.5,
    speed_mps: 9.2,
    heading_deg: 270,
    recorded_at: "2026-12-13T10:04:00Z",
    updated_at: "2026-12-13T10:04:00Z",
    freshness_status: "live",
    source: "redis",
    realtime_available: true,
    ...overrides,
  };
}

function makeUser() {
  return {
    id: "usr-90412",
    email: "ananya.sharma@rideflow.in",
    role: "passenger" as const,
    is_active: true,
    created_at: "2026-12-13T00:00:00Z",
    updated_at: "2026-12-13T00:00:00Z",
  };
}

describe("M12.3C Active Trip Tracking & WebSocket Integration", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    clearTokens();
    resetAuthInterceptorState();
    queryClient.clear();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    resetAuthInterceptorState();
    queryClient.clear();
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it("computes bounded exponential backoff delays", () => {
    expect(computeBackoffDelayMs(0, 1000, 10_000)).toBe(1000);
    expect(computeBackoffDelayMs(1, 1000, 10_000)).toBe(2000);
    expect(computeBackoffDelayMs(2, 1000, 10_000)).toBe(4000);
    expect(computeBackoffDelayMs(3, 1000, 10_000)).toBe(8000);
    expect(computeBackoffDelayMs(4, 1000, 10_000)).toBe(10_000);
    expect(computeBackoffDelayMs(10, 1000, 10_000)).toBe(10_000);
  });

  it("acquires ticket without JWT in URL, handles snapshot, heartbeat/pong, live updates, stale rejection & terminal status", async () => {
    setTokenPair("secret-jwt-access", "secret-refresh");
    const sockets: MockWebSocket[] = [];
    const ticketPayloads: Array<Record<string, unknown>> = [];
    let currentTripStatus: string = "in_progress";

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (method === "GET" && url.endsWith("/trips/trip-4410")) {
        return makeResponse(
          config,
          200,
          makeTrip({
            status: currentTripStatus,
            completed_at:
              currentTripStatus === "completed"
                ? "2026-12-13T10:08:00Z"
                : null,
          })
        );
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922")) {
        return makeResponse(config, 200, makeRide());
      }
      if (method === "GET" && url.endsWith("/trips/trip-4410/driver-location")) {
        return makeResponse(config, 200, makeLocation());
      }
      if (method === "POST" && url.endsWith("/ws/tickets")) {
        ticketPayloads.push(JSON.parse(String(config.data)));
        return makeResponse(config, 201, {
          ticket: "ws-ticket-123",
          expires_in: 30,
          purpose: "trip_tracking",
          trip_id: "trip-4410",
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/passenger/trips/trip-4410"]}>
            <Routes>
              <Route
                path="/passenger/trips/:tripId"
                element={
                  <ActiveTripTrackingPage
                    createWebSocket={(url) => {
                      const ws = new MockWebSocket(url);
                      sockets.push(ws);
                      return ws as unknown as WebSocket;
                    }}
                  />
                }
              />
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    );

    await waitFor(() => {
      expect(sockets).toHaveLength(1);
    });

    // Ticket used in query param; JWT access token NEVER appears in WS URL
    expect(ticketPayloads).toContainEqual({
      purpose: "trip_tracking",
      trip_id: "trip-4410",
    });
    expect(ticketPayloads).toContainEqual({
      purpose: "trip_chat",
      trip_id: "trip-4410",
    });
    expect(sockets[0].url).toContain("ticket=ws-ticket-123");
    expect(sockets[0].url).not.toContain("secret-jwt-access");

    await act(async () => {
      sockets[0].triggerOpen();
      sockets[0].triggerMessage({
        type: "snapshot",
        ...makeLocation({
          latitude: 12.977,
          longitude: 77.63,
          recorded_at: "2026-12-13T10:04:00Z",
        }),
      });
    });

    expect(await screen.findByText("Live WS Connected")).toBeInTheDocument();
    expect(
      screen.getByText("12.97700, 77.63000")
    ).toBeInTheDocument();

    // Heartbeat -> client replies with pong
    await act(async () => {
      sockets[0].triggerMessage({ type: "heartbeat" });
    });
    expect(sockets[0].sent).toContain(JSON.stringify({ type: "pong" }));

    // Newer location_update accepted
    await act(async () => {
      sockets[0].triggerMessage({
        type: "location_update",
        trip_id: "trip-4410",
        driver_profile_id: "drv-prof-77",
        latitude: 12.9761,
        longitude: 77.6211,
        accuracy_meters: 5,
        speed_mps: 11.4,
        heading_deg: 265,
        recorded_at: "2026-12-13T10:05:00Z",
        updated_at: "2026-12-13T10:05:00Z",
        freshness_status: "live",
      });
    });
    expect(
      await screen.findByText("12.97610, 77.62110")
    ).toBeInTheDocument();

    // Stale location_update rejected (older recorded_at does not overwrite)
    await act(async () => {
      sockets[0].triggerMessage({
        type: "location_update",
        trip_id: "trip-4410",
        driver_profile_id: "drv-prof-77",
        latitude: 12.9999,
        longitude: 77.9999,
        accuracy_meters: 5,
        speed_mps: 4.0,
        heading_deg: 90,
        recorded_at: "2026-12-13T10:03:30Z",
        updated_at: "2026-12-13T10:03:30Z",
        freshness_status: "live",
      });
    });
    expect(screen.queryByText("12.99990, 77.99990")).not.toBeInTheDocument();
    expect(screen.getByText("12.97610, 77.62110")).toBeInTheDocument();

    // Terminal trip_status closes socket with 1000 and does not reconnect
    currentTripStatus = "completed";
    await act(async () => {
      sockets[0].triggerMessage({
        type: "trip_status",
        trip_id: "trip-4410",
        status: "completed",
      });
    });
    expect(await screen.findByText("Trip Ended")).toBeInTheDocument();
    expect(sockets).toHaveLength(1);
  });

  it("reconnects with backoff, syncs REST snapshot on reconnect, and cleans up on unmount", async () => {
    setTokenPair("pax-acc", "pax-ref");
    const sockets: MockWebSocket[] = [];
    let ticketCount = 0;
    let tripFetches = 0;
    let locationFetches = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/trips/trip-4410")) {
        tripFetches += 1;
        return makeResponse(config, 200, makeTrip());
      }
      if (url.endsWith("/trips/trip-4410/driver-location")) {
        locationFetches += 1;
        return makeResponse(config, 200, makeLocation());
      }
      if (url.endsWith("/ws/tickets")) {
        ticketCount += 1;
        return makeResponse(config, 201, {
          ticket: `ticket-${ticketCount}`,
          expires_in: 30,
          purpose: "trip_tracking",
          trip_id: "trip-4410",
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result, unmount } = renderHook(
      () => {
        const trip = useTripQuery("trip-4410");
        const loc = useTripDriverLocationQuery("trip-4410");
        const ws = useTripTrackingWs({
          tripId: "trip-4410",
          tripStatus: "in_progress",
          baseDelayMs: 25,
          maxDelayMs: 100,
          maxReconnectAttempts: 3,
          createWebSocket: (url) => {
            const wsInst = new MockWebSocket(url);
            sockets.push(wsInst);
            return wsInst as unknown as WebSocket;
          },
        });
        return { trip, loc, ws };
      },
      { wrapper }
    );

    await waitFor(() => expect(sockets).toHaveLength(1));
    await waitFor(() => {
      expect(tripFetches).toBeGreaterThanOrEqual(1);
      expect(locationFetches).toBeGreaterThanOrEqual(1);
    });
    const beforeTripFetches = tripFetches;
    const beforeLocationFetches = locationFetches;

    await act(async () => {
      sockets[0].triggerOpen();
    });
    expect(result.current.ws.connectionStatus).toBe("connected");

    // Simulate transient disconnect (1006)
    await act(async () => {
      sockets[0].triggerClose(1006);
    });
    expect(result.current.ws.connectionStatus).toBe("reconnecting");

    await waitFor(() => expect(sockets).toHaveLength(2));
    expect(sockets[1].url).toContain("ticket=ticket-2");

    await act(async () => {
      sockets[1].triggerOpen();
    });
    expect(result.current.ws.connectionStatus).toBe("connected");
    expect(result.current.ws.reconnectAttempt).toBe(0);

    await waitFor(() => {
      expect(tripFetches).toBeGreaterThan(beforeTripFetches);
      expect(locationFetches).toBeGreaterThan(beforeLocationFetches);
    });

    // Unmount closes active WebSocket cleanly
    unmount();
    expect(sockets[1].closeCalls.length).toBeGreaterThanOrEqual(1);
    expect(sockets[1].readyState).toBe(MockWebSocket.CLOSED);
  });

  it("falls back to REST driver-location polling when WebSocket tickets return 503 and allows trip cancellation", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let locationPolls = 0;
    let cancelCalls = 0;
    let currentTrip = makeTrip();

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (method === "GET" && url.endsWith("/trips/trip-4410")) {
        return makeResponse(config, 200, currentTrip);
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922")) {
        return makeResponse(config, 200, makeRide());
      }
      if (method === "POST" && url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, {
          detail: "Real-time ticket service unavailable.",
        });
      }
      if (method === "GET" && url.endsWith("/trips/trip-4410/driver-location")) {
        locationPolls += 1;
        return makeResponse(
          config,
          200,
          makeLocation({
            source: "postgres_fallback",
            realtime_available: false,
            latitude: 12.9765,
            longitude: 77.619,
          })
        );
      }
      if (method === "POST" && url.endsWith("/trips/trip-4410/cancel")) {
        cancelCalls += 1;
        currentTrip = makeTrip({
          status: "cancelled",
          cancelled_at: "2026-12-13T10:06:00Z",
          cancellation_reason: "Cancelled by passenger",
        });
        return makeResponse(config, 200, currentTrip);
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/passenger/trips/trip-4410"]}>
            <Routes>
              <Route
                path="/passenger/trips/:tripId"
                element={<ActiveTripTrackingPage restPollIntervalMs={40} />}
              />
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    );

    expect(
      await screen.findByText("12.97650, 77.61900")
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(locationPolls).toBeGreaterThanOrEqual(2);
    });

    await user.click(screen.getByRole("button", { name: "Cancel Trip" }));
    expect(await screen.findByText(/Trip cancelled/i)).toBeInTheDocument();
    expect(cancelCalls).toBe(1);
  });

  it("handles close code 1000 without reconnecting", async () => {
    setTokenPair("pax-acc", "pax-ref");
    const sockets: MockWebSocket[] = [];

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/ws/tickets")) {
        return makeResponse(config, 201, {
          ticket: "ticket-1000",
          expires_in: 30,
          purpose: "trip_tracking",
          trip_id: "trip-4410",
        });
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };

    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(
      () =>
        useTripTrackingWs({
          tripId: "trip-4410",
          tripStatus: "in_progress",
          baseDelayMs: 20,
          maxDelayMs: 50,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      { wrapper }
    );

    await waitFor(() => expect(sockets).toHaveLength(1));
    await act(async () => {
      sockets[0].triggerOpen();
      sockets[0].triggerClose(1000, "Trip completed");
    });

    expect(result.current.connectionStatus).toBe("terminal");
    await new Promise((r) => setTimeout(r, 80));
    expect(sockets).toHaveLength(1);
  });

  it("handles close code 1008 with fresh ticket and stops after maxReconnectAttempts", async () => {
    setTokenPair("pax-acc", "pax-ref");
    const sockets: MockWebSocket[] = [];
    let ticketCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/ws/tickets")) {
        ticketCalls += 1;
        return makeResponse(config, 201, {
          ticket: `ticket-${ticketCalls}`,
          expires_in: 30,
          purpose: "trip_tracking",
          trip_id: "trip-4410",
        });
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };

    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(
      () =>
        useTripTrackingWs({
          tripId: "trip-4410",
          tripStatus: "in_progress",
          baseDelayMs: 15,
          maxDelayMs: 30,
          maxReconnectAttempts: 2,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      { wrapper }
    );

    // Initial socket -> close 1008 -> retry 1 (fresh ticket-2) -> close 1008 -> retry 2 (fresh ticket-3) -> close 1008 -> fallback_polling
    await waitFor(() => expect(sockets).toHaveLength(1));
    await act(async () => {
      sockets[0].triggerClose(1008, "Ticket expired");
    });

    await waitFor(() => expect(sockets).toHaveLength(2));
    expect(sockets[1].url).toContain("ticket=ticket-2");
    await act(async () => {
      sockets[1].triggerClose(1008, "Ticket expired");
    });

    await waitFor(() => expect(sockets).toHaveLength(3));
    expect(sockets[2].url).toContain("ticket=ticket-3");
    await act(async () => {
      sockets[2].triggerClose(1008, "Ticket expired");
    });

    await waitFor(() => {
      expect(result.current.connectionStatus).toBe("fallback_polling");
    });
    await new Promise((r) => setTimeout(r, 80));
    expect(sockets).toHaveLength(3);
    expect(ticketCalls).toBe(3);
  });

  it("handles close code 1013 by marking realtimeAvailable false and activating REST fallback", async () => {
    setTokenPair("pax-acc", "pax-ref");
    const sockets: MockWebSocket[] = [];

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/ws/tickets")) {
        return makeResponse(config, 201, {
          ticket: "ticket-1013",
          expires_in: 30,
          purpose: "trip_tracking",
          trip_id: "trip-4410",
        });
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };

    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result } = renderHook(
      () =>
        useTripTrackingWs({
          tripId: "trip-4410",
          tripStatus: "in_progress",
          baseDelayMs: 15,
          maxDelayMs: 30,
          maxReconnectAttempts: 0,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      { wrapper }
    );

    await waitFor(() => expect(sockets).toHaveLength(1));
    await act(async () => {
      sockets[0].triggerOpen();
      sockets[0].triggerClose(1013, "Redis unavailable");
    });

    expect(result.current.realtimeAvailable).toBe(false);
    expect(result.current.connectionStatus).toBe("fallback_polling");
  });

  it("resets per-trip state, acquires fresh ticket, and isolates old socket events when tripId changes", async () => {
    setTokenPair("pax-acc", "pax-ref");
    const sockets: MockWebSocket[] = [];
    const requestedTrips: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/ws/tickets")) {
        const body = JSON.parse(String(config.data)) as { trip_id: string };
        requestedTrips.push(body.trip_id);
        return makeResponse(config, 201, {
          ticket: `ticket-${body.trip_id}`,
          expires_in: 30,
          purpose: "trip_tracking",
          trip_id: body.trip_id,
        });
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };

    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { result, rerender } = renderHook(
      ({ tripId }: { tripId: string }) =>
        useTripTrackingWs({
          tripId,
          tripStatus: "in_progress",
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      { wrapper, initialProps: { tripId: "trip-A" } }
    );

    await waitFor(() => expect(sockets).toHaveLength(1));
    await act(async () => {
      sockets[0].triggerOpen();
      sockets[0].triggerMessage({
        type: "snapshot",
        ...makeLocation({
          trip_id: "trip-A",
          latitude: 12.9111,
          longitude: 77.6111,
          recorded_at: "2026-12-13T12:00:00Z",
        }),
      });
    });
    expect(result.current.liveLocation?.latitude).toBe(12.9111);

    // Switch tripId -> trip-B
    rerender({ tripId: "trip-B" });

    // Previous liveLocation must be cleared immediately
    expect(result.current.liveLocation).toBeNull();
    expect(result.current.reconnectAttempt).toBe(0);

    await waitFor(() => expect(sockets).toHaveLength(2));
    expect(requestedTrips).toEqual(["trip-A", "trip-B"]);
    expect(sockets[1].url).toContain("/trips/trip-B/tracking?ticket=ticket-trip-B");

    // Old socket event from trip-A must NOT affect trip-B
    await act(async () => {
      sockets[0].triggerMessage({
        type: "location_update",
        trip_id: "trip-A",
        driver_profile_id: "drv-old",
        latitude: 12.9999,
        longitude: 77.9999,
        accuracy_meters: 5,
        speed_mps: 10,
        heading_deg: 0,
        recorded_at: "2026-12-13T12:05:00Z",
        updated_at: "2026-12-13T12:05:00Z",
        freshness_status: "live",
      });
    });
    expect(result.current.liveLocation).toBeNull();

    // Trip-B snapshot with an earlier timestamp than Trip-A's 12:00:00Z must be accepted
    await act(async () => {
      sockets[1].triggerOpen();
      sockets[1].triggerMessage({
        type: "snapshot",
        ...makeLocation({
          trip_id: "trip-B",
          latitude: 12.9222,
          longitude: 77.6222,
          recorded_at: "2026-12-13T11:30:00Z",
        }),
      });
    });
    expect(result.current.liveLocation?.latitude).toBe(12.9222);
    expect(result.current.liveLocation?.trip_id).toBe("trip-B");
  });

  it("cancels pending reconnect timer on unmount so no extra socket is created", async () => {
    setTokenPair("pax-acc", "pax-ref");
    const sockets: MockWebSocket[] = [];
    let ticketCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/ws/tickets")) {
        ticketCalls += 1;
        return makeResponse(config, 201, {
          ticket: `ticket-${ticketCalls}`,
          expires_in: 30,
          purpose: "trip_tracking",
          trip_id: "trip-4410",
        });
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };

    const wrapper = ({ children }: { children: React.ReactNode }) => (
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    );

    const { unmount } = renderHook(
      () =>
        useTripTrackingWs({
          tripId: "trip-4410",
          tripStatus: "in_progress",
          baseDelayMs: 40,
          maxDelayMs: 100,
          maxReconnectAttempts: 3,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      { wrapper }
    );

    await waitFor(() => expect(sockets).toHaveLength(1));
    await act(async () => {
      sockets[0].triggerClose(1006);
    });

    // Unmount immediately while reconnect timer is pending
    unmount();

    await new Promise((r) => setTimeout(r, 100));
    expect(sockets).toHaveLength(1);
    expect(ticketCalls).toBe(1);
  });
});
