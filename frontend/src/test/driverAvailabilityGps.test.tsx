import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient, resetAuthInterceptorState } from "@/api/client";
import { queryClient } from "@/app/queryClient";
import { appRoutes } from "@/app/router";
import { AuthProvider } from "@/auth/AuthContext";
import { clearTokens, setTokenPair } from "@/auth/tokenStorage";
import { useDriverGeolocation } from "@/hooks/driver/useDriverGeolocation";
import { useDriverLocationWs } from "@/hooks/driver/useDriverLocationWs";
import type { DriverProfileRead, GeolocationReading } from "@/types/driver";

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
  data: T,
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
  data: T,
): AxiosError<T> {
  return new AxiosError(
    `Request failed with status ${status}`,
    "ERR_BAD_REQUEST",
    config,
    null,
    makeResponse(config, status, data),
  );
}

function makeUser() {
  return {
    id: "usr-drv-1",
    email: "arjun.nair@rideflow.in",
    role: "driver" as const,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeDriverProfile(
  overrides: Partial<DriverProfileRead> = {},
): DriverProfileRead {
  return {
    id: "drv-prof-1",
    user_id: "usr-drv-1",
    full_name: "Arjun Nair",
    phone_number: "+919845012345",
    license_number: "KA01-2020-0012345",
    license_state: "KA",
    license_country: "IN",
    license_expiry_date: "2029-12-31",
    city: "Bengaluru",
    service_area: "East Bengaluru",
    onboarding_status: "completed",
    approval_status: "approved",
    availability_status: "offline",
    submitted_at: "2026-02-01T10:00:00Z",
    rejection_reason: null,
    suspension_reason: null,
    reviewed_at: "2026-02-02T10:00:00Z",
    created_at: "2026-01-15T10:00:00Z",
    updated_at: "2026-02-02T10:00:00Z",
    ...overrides,
  };
}

function renderDashboard() {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: ["/driver"],
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

function wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}

describe("M12.4B Driver Availability & Live GPS Telemetry", () => {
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
    vi.useRealTimers();
  });

  it("allows eligible driver to go online/offline, prevents duplicate requests, and handles backend failures", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let currentStatus: "offline" | "online" = "offline";
    let patchCalls = 0;
    let shouldFailPatch = false;
    let resolvePendingPatch: (() => void) | null = null;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(
          config,
          200,
          makeDriverProfile({ availability_status: currentStatus }),
        );
      }
      if (url.endsWith("/drivers/me/availability") && method === "GET") {
        return makeResponse(config, 200, {
          availability_status: currentStatus,
          approval_status: "approved",
          onboarding_status: "completed",
          can_go_online: true,
          blockers: [],
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
          currency: "INR",
          lifetime_earned_paise: 125000,
          pending_earnings_paise: 0,
          available_balance_paise: 85000,
          reserved_payout_paise: 0,
          settled_payout_paise: 40000,
          deficit_paise: 0,
        });
      }
      if (url.endsWith("/drivers/me/availability") && method === "PATCH") {
        patchCalls += 1;
        if (resolvePendingPatch === null && patchCalls === 1) {
          await new Promise<void>((resolve) => {
            resolvePendingPatch = resolve;
          });
        }
        if (shouldFailPatch) {
          throw makeHttpError(config, 409, {
            detail: "Driver is not eligible to go online.",
          });
        }
        const body = JSON.parse(String(config.data)) as {
          availability_status: "online" | "offline";
        };
        currentStatus = body.availability_status;
        return makeResponse(
          config,
          200,
          makeDriverProfile({ availability_status: currentStatus }),
        );
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
          currency: "INR",
          lifetime_earned_paise: 0,
          pending_earnings_paise: 0,
          available_balance_paise: 0,
          reserved_payout_paise: 0,
          settled_payout_paise: 0,
          deficit_paise: 0,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/notifications")) {
        return makeResponse(config, 200, {
          total: 0,
          unread_count: 0,
          limit: 20,
          offset: 0,
          items: [],
        });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS unavailable in test" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderDashboard();

    const goOnlineBtn = await screen.findByRole("button", { name: "Go Online" });
    expect(goOnlineBtn).toBeEnabled();

    // Start first mutation and verify duplicate clicks are blocked while pending
    await user.click(goOnlineBtn);
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Updating..." })).toBeDisabled();
    });
    expect(patchCalls).toBe(1);

    resolvePendingPatch!();
    expect(
      await screen.findByText("You are now online and streaming GPS location."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go Offline" })).toBeEnabled();

    // Go offline
    await user.click(screen.getByRole("button", { name: "Go Offline" }));
    expect(await screen.findByText("You are now offline.")).toBeInTheDocument();

    // Failure on Go Online keeps driver offline and displays alert
    shouldFailPatch = true;
    await user.click(screen.getByRole("button", { name: "Go Online" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Driver is not eligible to go online.",
    );
    expect(screen.getByRole("button", { name: "Go Online" })).toBeEnabled();
  });

  it("blocks Go Online when backend returns eligibility blockers", async () => {
    setTokenPair("drv-acc", "drv-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(
          config,
          200,
          makeDriverProfile({ approval_status: "pending" }),
        );
      }
      if (url.endsWith("/drivers/me/availability")) {
        return makeResponse(config, 200, {
          availability_status: "offline",
          approval_status: "pending",
          onboarding_status: "submitted",
          can_go_online: false,
          blockers: ["Primary vehicle is not verified."],
        });
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
          currency: "INR",
          lifetime_earned_paise: 0,
          pending_earnings_paise: 0,
          available_balance_paise: 0,
          reserved_payout_paise: 0,
          settled_payout_paise: 0,
          deficit_paise: 0,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderDashboard();

    expect(
      await screen.findByText("Primary vehicle is not verified."),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Go Online" })).toBeDisabled();
  });

  it("validates geolocation coordinates, timestamps, errors, and cleans up watchPosition", () => {
    let successCb: PositionCallback | null = null;
    let errorCb: PositionErrorCallback | null = null;
    const clearWatch = vi.fn();
    const watchPosition = vi.fn(
      (onSuccess: PositionCallback, onError?: PositionErrorCallback | null) => {
        successCb = onSuccess;
        errorCb = onError ?? null;
        return 42;
      },
    );

    const fakeGeo = {
      watchPosition,
      clearWatch,
      getCurrentPosition: vi.fn(),
    } as unknown as Geolocation;

    const { result, rerender, unmount } = renderHook(
      ({ enabled }: { enabled: boolean }) =>
        useDriverGeolocation({ enabled, maxAgeMs: 60_000, geolocation: fakeGeo }),
      { initialProps: { enabled: true } },
    );

    expect(watchPosition).toHaveBeenCalledTimes(1);
    expect(result.current.acquisitionStatus).toBe("watching");

    // Invalid coordinates rejected
    act(() => {
      successCb?.({
        coords: {
          latitude: 190,
          longitude: 77.6,
          accuracy: 5,
          speed: 4,
          heading: 90,
          altitude: null,
          altitudeAccuracy: null,
          toJSON: () => ({}),
        },
        timestamp: Date.now(),
        toJSON: () => ({}),
      });
    });
    expect(result.current.acquisitionStatus).toBe("error");
    expect(result.current.reading).toBeNull();

    // Stale timestamp rejected
    act(() => {
      successCb?.({
        coords: {
          latitude: 12.97,
          longitude: 77.64,
          accuracy: 5,
          speed: 4,
          heading: 90,
          altitude: null,
          altitudeAccuracy: null,
          toJSON: () => ({}),
        },
        timestamp: Date.now() - 120_000,
        toJSON: () => ({}),
      });
    });
    expect(result.current.error).toMatch(/stale GPS reading/i);
    expect(result.current.reading).toBeNull();

    // Valid GPS reading accepted
    const nowTs = Date.now();
    act(() => {
      successCb?.({
        coords: {
          latitude: 12.9784,
          longitude: 77.6408,
          accuracy: 8,
          speed: 5.5,
          heading: 180,
          altitude: null,
          altitudeAccuracy: null,
          toJSON: () => ({}),
        },
        timestamp: nowTs,
        toJSON: () => ({}),
      });
    });
    expect(result.current.permissionStatus).toBe("granted");
    expect(result.current.acquisitionStatus).toBe("active");
    expect(result.current.reading?.latitude).toBe(12.9784);

    // Position unavailable & timeout & permission denied
    act(() => {
      errorCb?.({ code: 2, message: "Unavailable", PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
    });
    expect(result.current.error).toMatch(/unavailable/i);

    act(() => {
      errorCb?.({ code: 3, message: "Timeout", PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
    });
    expect(result.current.error).toMatch(/timed out/i);

    act(() => {
      errorCb?.({ code: 1, message: "Denied", PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3 });
    });
    expect(result.current.permissionStatus).toBe("denied");

    // Going offline clears watch
    rerender({ enabled: false });
    expect(clearWatch).toHaveBeenCalledWith(42);

    unmount();
  });

  it("acquires driver_location ticket, transmits GPS over WS, answers heartbeat, falls back to REST, and cleans up", async () => {
    vi.useFakeTimers();
    const sockets: MockWebSocket[] = [];
    const ticketBodies: unknown[] = [];
    const restLocationPayloads: unknown[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/ws/tickets") && config.method === "post") {
        ticketBodies.push(JSON.parse(String(config.data)));
        return makeResponse(config, 201, {
          ticket: `drv-tkt-${sockets.length + 1}`,
          purpose: "driver_location",
          expires_in: 30,
          trip_id: null,
        });
      }
      if (url.endsWith("/drivers/me/location") && config.method === "put") {
        const body = JSON.parse(String(config.data)) as Record<string, unknown>;
        restLocationPayloads.push(body);
        return makeResponse(config, 200, {
          driver_profile_id: "drv-prof-1",
          latitude: body.latitude,
          longitude: body.longitude,
          recorded_at: body.recorded_at,
          updated_at: "2026-12-14T10:00:00Z",
          redis_synced: true,
          live_broadcast_sent: false,
        });
      }
      throw new Error(`Unexpected call: ${config.method} ${url}`);
    };

    const reading1: GeolocationReading = {
      latitude: 12.9784,
      longitude: 77.6408,
      accuracy_meters: 6,
      speed_mps: 4.5,
      heading_deg: 90,
      recorded_at: "2026-12-14T10:00:01.000Z",
      timestamp_ms: 1_797_242_401_000,
    };

    const { result, rerender, unmount } = renderHook(
      ({ enabled, reading }: { enabled: boolean; reading: GeolocationReading | null }) =>
        useDriverLocationWs({
          driverProfileId: "drv-prof-1",
          enabled,
          reading,
          baseDelayMs: 100,
          maxDelayMs: 400,
          maxReconnectAttempts: 1,
          restFallbackMinIntervalMs: 0,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      {
        initialProps: { enabled: true, reading: null as GeolocationReading | null },
        wrapper,
      },
    );

    await act(async () => {
      await Promise.resolve();
    });

    expect(sockets).toHaveLength(1);
    expect(ticketBodies[0]).toEqual({ purpose: "driver_location", trip_id: null });
    expect(sockets[0].url).toContain("/drivers/location?ticket=drv-tkt-1");
    expect(sockets[0].url).not.toContain("Bearer");

    act(() => {
      sockets[0].triggerOpen();
      sockets[0].triggerMessage({
        type: "connected",
        driver_profile_id: "drv-prof-1",
      });
    });
    expect(result.current.connectionStatus).toBe("connected");

    // Heartbeat -> pong
    act(() => {
      sockets[0].triggerMessage({ type: "heartbeat" });
    });
    expect(sockets[0].sent).toContain(JSON.stringify({ type: "pong" }));

    // Send GPS reading over connected WS
    rerender({ enabled: true, reading: reading1 });
    expect(sockets[0].sent).toContain(
      JSON.stringify({
        type: "location",
        latitude: reading1.latitude,
        longitude: reading1.longitude,
        accuracy_meters: reading1.accuracy_meters,
        speed_mps: reading1.speed_mps,
        heading_deg: reading1.heading_deg,
        recorded_at: reading1.recorded_at,
      }),
    );

    // Server ack updates lastAckAt
    act(() => {
      sockets[0].triggerMessage({ type: "ack", recorded_at: reading1.recorded_at });
    });
    expect(result.current.lastAckAt).toBe(reading1.recorded_at);

    // Unexpected disconnect -> backoff reconnect -> exhaustion -> REST fallback
    act(() => {
      sockets[0].triggerClose(1006, "Dropped");
    });
    expect(result.current.connectionStatus).toBe("reconnecting");

    await act(async () => {
      vi.advanceTimersByTime(100);
      await Promise.resolve();
    });
    expect(sockets).toHaveLength(2);

    act(() => {
      sockets[1].triggerClose(1006, "Still down");
    });
    expect(result.current.connectionStatus).toBe("fallback_polling");
    expect(result.current.restFallbackActive).toBe(true);

    // New reading uses REST fallback without `type`
    const reading2: GeolocationReading = {
      ...reading1,
      latitude: 12.979,
      recorded_at: "2026-12-14T10:00:08.000Z",
      timestamp_ms: 1_797_242_408_000,
    };
    rerender({ enabled: true, reading: reading2 });
    await act(async () => {
      await Promise.resolve();
    });
    expect(restLocationPayloads).toHaveLength(1);
    expect(restLocationPayloads[0]).not.toHaveProperty("type");

    // Offline transition disconnects cleanly
    rerender({ enabled: false, reading: reading2 });
    expect(result.current.connectionStatus).toBe("disconnected");
    unmount();
  });

  it("stops reconnecting on 1008/403 authorization failure", async () => {
    const sockets: MockWebSocket[] = [];

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/ws/tickets")) {
        throw makeHttpError(config, 403, { detail: "Driver not eligible" });
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };

    const { result } = renderHook(
      () =>
        useDriverLocationWs({
          driverProfileId: "drv-prof-1",
          enabled: true,
          reading: null,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      { wrapper },
    );

    await waitFor(() => {
      expect(result.current.connectionStatus).toBe("error");
    });
    expect(sockets).toHaveLength(0);
    expect(result.current.lastError).toMatch(/not authorized or eligible/i);
  });
});
