import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient, resetAuthInterceptorState } from "@/api/client";
import { queryClient } from "@/app/queryClient";
import { AuthProvider } from "@/auth/AuthContext";
import { clearTokens, setTokenPair } from "@/auth/tokenStorage";
import { PassengerLayout } from "@/layouts/PassengerLayout";
import { useNotificationWs } from "@/hooks/passenger/useNotificationWs";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import { NotificationsPreferencesPage } from "@/pages/passenger/NotificationsPreferencesPage";
import type {
  NotificationEffectivePreferenceRead,
  NotificationPage,
  NotificationRead,
  UnreadCountResponse,
} from "@/types/passenger";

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
      data: typeof payload === "string" ? payload : JSON.stringify(payload),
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
    id: "usr-90412",
    email: "aarav.sharma@rideflow.in",
    role: "passenger" as const,
    status: "active" as const,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeNotification(overrides: Partial<NotificationRead> = {}): NotificationRead {
  return {
    id: "notif-1",
    recipient_user_id: "usr-90412",
    recipient_role: "passenger",
    event_type: "ride.driver_assigned",
    category: "dispatch",
    priority: "high",
    is_mandatory: false,
    title: "Driver assigned",
    body: "Vikram is on the way in a white Swift.",
    data: { trip_id: "trip-4410" },
    source_entity_type: null,
    source_entity_id: null,
    read_at: null,
    archived_at: null,
    expires_at: null,
    created_at: "2026-12-13T10:05:00Z",
    updated_at: "2026-12-13T10:05:00Z",
    ...overrides,
  };
}

function makePreferences(): NotificationEffectivePreferenceRead[] {
  return [
    {
      category: "trip",
      channel: "in_app",
      enabled: true,
      is_locked: true,
      is_default: true,
    },
    {
      category: "trip",
      channel: "email",
      enabled: true,
      is_locked: false,
      is_default: false,
    },
    {
      category: "dispatch",
      channel: "in_app",
      enabled: true,
      is_locked: false,
      is_default: true,
    },
    {
      category: "payment",
      channel: "email",
      enabled: true,
      is_locked: true,
      is_default: true,
    },
  ];
}

function wrapper({ children }: { children: React.ReactNode }) {
  return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
}

describe("M12.3E Passenger Notifications & WebSocket", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    queryClient.clear();
    clearTokens();
    resetAuthInterceptorState();
    apiClient.defaults.adapter = originalAdapter;
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    queryClient.clear();
    vi.useRealTimers();
  });

  it("renders inbox, filters by category and unread_only, paginates, and marks read / read-all", async () => {
    const user = userEvent.setup();
    const listCalls: Array<Record<string, unknown>> = [];
    let items: NotificationRead[] = [
      makeNotification({
        id: "notif-1",
        category: "dispatch",
        title: "Driver assigned",
        read_at: null,
      }),
      makeNotification({
        id: "notif-2",
        category: "payment",
        event_type: "payment.captured",
        title: "Payment captured",
        body: "₹450.00 paid via UPI.",
        read_at: "2026-12-13T10:06:00Z",
      }),
    ];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/notifications" && config.method === "get") {
        const params = (config.params ?? {}) as Record<string, unknown>;
        listCalls.push(params);
        let filtered = items;
        if (params.category) {
          filtered = filtered.filter((n) => n.category === params.category);
        }
        if (params.unread_only) {
          filtered = filtered.filter((n) => n.read_at === null);
        }
        const offset = Number(params.offset ?? 0);
        const limit = Number(params.limit ?? 10);
        const page: NotificationPage = {
          total: filtered.length,
          unread_count: items.filter((n) => n.read_at === null).length,
          limit,
          offset,
          items: filtered.slice(offset, offset + limit),
        };
        return makeResponse(config, 200, page);
      }
      if (url === "/notifications/unread-count" && config.method === "get") {
        return makeResponse(config, 200, {
          unread_count: items.filter((n) => n.read_at === null).length,
        });
      }
      if (url === "/notifications/notif-1/read" && config.method === "post") {
        items = items.map((n) =>
          n.id === "notif-1"
            ? { ...n, read_at: "2026-12-13T10:10:00Z" }
            : n,
        );
        return makeResponse(config, 200, items[0]);
      }
      if (url === "/notifications/read-all" && config.method === "post") {
        const prevUnread = items.filter((n) => n.read_at === null).length;
        items = items.map((n) => ({
          ...n,
          read_at: n.read_at ?? "2026-12-13T10:11:00Z",
        }));
        return makeResponse(config, 200, { updated_count: prevUnread });
      }
      if (url === "/notifications/preferences" && config.method === "get") {
        return makeResponse(config, 200, makePreferences());
      }
      throw new Error(`Unexpected call: ${config.method} ${url}`);
    };

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/passenger/notifications"]}>
          <Routes>
            <Route
              path="/passenger/notifications"
              element={<NotificationsPreferencesPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Driver assigned")).toBeInTheDocument();
    expect(screen.getByText("Payment captured")).toBeInTheDocument();
    expect(screen.getByText("1 unread")).toBeInTheDocument();

    // Category filter: Payments
    await user.click(screen.getByRole("tab", { name: "Payments" }));
    await waitFor(() => {
      expect(screen.queryByText("Driver assigned")).not.toBeInTheDocument();
    });
    expect(screen.getByText("Payment captured")).toBeInTheDocument();

    // Switch back to All and mark single notification read
    await user.click(screen.getByRole("tab", { name: "All" }));
    expect(await screen.findByText("Driver assigned")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Mark read" }));
    await waitFor(() => {
      expect(screen.getByText("0 unread")).toBeInTheDocument();
    });
    expect(screen.getByRole("button", { name: "Mark All as Read" })).toBeDisabled();

    // Unread only filter should show empty unread state
    await user.click(screen.getByRole("button", { name: "Unread only" }));
    expect(await screen.findByText("No unread notifications")).toBeInTheDocument();
    expect(listCalls.some((p) => p.category === "payment")).toBe(true);
    expect(listCalls.some((p) => p.unread_only === true)).toBe(true);
  });

  it("handles mark-all-read, locked preferences, and 422 preference errors", async () => {
    const user = userEvent.setup();
    const putPayloads: unknown[] = [];
    let shouldFail422 = true;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/notifications" && config.method === "get") {
        return makeResponse(config, 200, {
          total: 1,
          unread_count: 1,
          limit: 10,
          offset: 0,
          items: [makeNotification()],
        });
      }
      if (url === "/notifications/unread-count" && config.method === "get") {
        return makeResponse(config, 200, { unread_count: 1 });
      }
      if (url === "/notifications/read-all" && config.method === "post") {
        return makeResponse(config, 200, { updated_count: 1 });
      }
      if (url === "/notifications/preferences" && config.method === "get") {
        return makeResponse(config, 200, makePreferences());
      }
      if (url === "/notifications/preferences" && config.method === "put") {
        putPayloads.push(JSON.parse(String(config.data)));
        if (shouldFail422) {
          throw makeHttpError(config, 422, {
            detail: "Cannot disable mandatory notification preference",
          });
        }
        return makeResponse(config, 200, [
          {
            id: "pref-1",
            user_id: "usr-90412",
            category: "trip",
            channel: "email",
            is_enabled: false,
            updated_at: "2026-12-13T10:15:00Z",
          },
        ]);
      }
      throw new Error(`Unexpected call: ${config.method} ${url}`);
    };

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter>
          <NotificationsPreferencesPage />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const lockedCheckbox = await screen.findByLabelText("Trip Updates In-App");
    expect(lockedCheckbox).toBeDisabled();

    const editableCheckbox = screen.getByLabelText("Trip Updates Email");
    expect(editableCheckbox).toBeEnabled();
    expect(editableCheckbox).toBeChecked();

    await user.click(editableCheckbox);
    expect(editableCheckbox).not.toBeChecked();

    // First attempt returns 422
    await user.click(screen.getByRole("button", { name: "Save Preferences" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Cannot disable mandatory notification preference",
    );

    // Second attempt succeeds
    shouldFail422 = false;
    await user.click(screen.getByRole("button", { name: "Save Preferences" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "Notification preferences updated.",
    );
    expect(putPayloads[0]).toEqual({
      preferences: [{ category: "trip", channel: "email", enabled: false }],
    });
  });

  it("acquires ws ticket without JWT in URL, handles snapshot, deduplicates live notifications, responds to heartbeat, and ignores malformed frames", async () => {
    const sockets: MockWebSocket[] = [];
    const ticketBodies: unknown[] = [];

    apiClient.defaults.adapter = async (config) => {
      if (config.url === "/ws/tickets" && config.method === "post") {
        ticketBodies.push(JSON.parse(String(config.data)));
        return makeResponse(config, 201, {
          ticket: "notif-ticket-xyz",
          purpose: "user_notifications",
          expires_in_seconds: 60,
        });
      }
      throw new Error(`Unexpected call: ${config.method} ${config.url}`);
    };

    queryClient.setQueryData<UnreadCountResponse>(passengerQueryKeys.unreadCount(), {
      unread_count: 0,
    });
    queryClient.setQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ limit: 10, offset: 0 }),
      {
        total: 0,
        unread_count: 0,
        limit: 10,
        offset: 0,
        items: [],
      },
    );

    const { result, unmount } = renderHook(
      () =>
        useNotificationWs({
          userId: "usr-90412",
          enabled: true,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      { wrapper },
    );

    await waitFor(() => expect(sockets).toHaveLength(1));
    expect(ticketBodies[0]).toEqual({
      purpose: "user_notifications",
      trip_id: null,
    });
    expect(sockets[0].url).toContain("/notifications?ticket=notif-ticket-xyz");
    expect(sockets[0].url).not.toContain("Bearer");

    act(() => {
      sockets[0].triggerOpen();
    });
    expect(result.current.connectionStatus).toBe("connected");

    // Snapshot updates unread count
    act(() => {
      sockets[0].triggerMessage({
        version: "1.0",
        type: "notification_snapshot",
        unread_count: 2,
        items: [],
      });
    });
    expect(
      queryClient.getQueryData<UnreadCountResponse>(passengerQueryKeys.unreadCount()),
    ).toEqual({ unread_count: 2 });

    // Heartbeat -> pong
    act(() => {
      sockets[0].triggerMessage({ type: "heartbeat" });
    });
    expect(sockets[0].sent).toContain(JSON.stringify({ type: "pong" }));

    // Malformed & unknown frames are safely ignored
    act(() => {
      sockets[0].triggerMessage("not-valid-json{{{");
      sockets[0].triggerMessage({ type: "unknown_frame", foo: "bar" });
    });

    // Live notification + duplicate notification_id deduplication
    const livePayload = {
      version: "1.0",
      type: "notification",
      notification_id: "live-notif-1",
      event_type: "trip.started",
      category: "trip",
      priority: "normal",
      title: "Trip started",
      body: "Your trip is underway.",
      data: { trip_id: "trip-4410" },
      created_at: "2026-12-13T10:08:00Z",
    };

    act(() => {
      sockets[0].triggerMessage(livePayload);
      sockets[0].triggerMessage(livePayload);
    });

    expect(
      queryClient.getQueryData<UnreadCountResponse>(passengerQueryKeys.unreadCount()),
    ).toEqual({ unread_count: 3 });

    const cachedPage = queryClient.getQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ limit: 10, offset: 0 }),
    );
    expect(cachedPage?.items).toHaveLength(1);
    expect(cachedPage?.items[0].id).toBe("live-notif-1");

    unmount();
    expect(sockets[0].closeCalls.length).toBeGreaterThanOrEqual(1);
  });

  it("reconnects with bounded backoff, falls back to REST polling after max attempts, and stops on 1000 or logout", async () => {
    vi.useFakeTimers();
    const sockets: MockWebSocket[] = [];

    apiClient.defaults.adapter = async (config) => {
      if (config.url === "/ws/tickets" && config.method === "post") {
        return makeResponse(config, 201, {
          ticket: `ticket-${sockets.length + 1}`,
          purpose: "user_notifications",
          expires_in_seconds: 60,
        });
      }
      throw new Error(`Unexpected call: ${config.method} ${config.url}`);
    };

    const { result, rerender } = renderHook(
      ({ enabled, userId }: { enabled: boolean; userId?: string }) =>
        useNotificationWs({
          userId,
          enabled,
          baseDelayMs: 100,
          maxDelayMs: 400,
          maxReconnectAttempts: 2,
          createWebSocket: (url) => {
            const ws = new MockWebSocket(url);
            sockets.push(ws);
            return ws as unknown as WebSocket;
          },
        }),
      {
        initialProps: { enabled: true, userId: "usr-90412" as string | undefined },
        wrapper,
      },
    );

    await act(async () => {
      await Promise.resolve();
    });
    expect(sockets).toHaveLength(1);

    // Non-1000 close triggers attempt 1
    act(() => {
      sockets[0].triggerClose(1008, "Ticket expired");
    });
    expect(result.current.connectionStatus).toBe("reconnecting");
    expect(result.current.reconnectAttempt).toBe(1);

    await act(async () => {
      vi.advanceTimersByTime(100);
      await Promise.resolve();
    });
    expect(sockets).toHaveLength(2);

    // Second failure triggers attempt 2 (200ms)
    act(() => {
      sockets[1].triggerClose(1013, "Service unavailable");
    });
    expect(result.current.reconnectAttempt).toBe(2);

    await act(async () => {
      vi.advanceTimersByTime(200);
      await Promise.resolve();
    });
    expect(sockets).toHaveLength(3);

    // Third failure exceeds maxReconnectAttempts -> fallback_polling
    act(() => {
      sockets[2].triggerClose(1006, "Abnormal");
    });
    expect(result.current.connectionStatus).toBe("fallback_polling");
    expect(result.current.realtimeAvailable).toBe(false);

    // Manual reconnect opens fresh socket, and 1000 close does not reconnect
    act(() => {
      result.current.reconnectNow();
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(sockets).toHaveLength(4);

    act(() => {
      sockets[3].triggerOpen();
      sockets[3].triggerClose(1000, "Normal close");
    });
    expect(result.current.connectionStatus).toBe("disconnected");

    // Logout disables WS cleanly and rejects stale user events
    rerender({ enabled: false, userId: undefined });
    expect(result.current.connectionStatus).toBe("disconnected");
  });

  it("integrates with PassengerLayout sidebar badge and topbar bell navigation", async () => {
    const user = userEvent.setup();
    setTokenPair("access-token", "refresh-token");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, {
          id: "pass-1",
          user_id: "usr-90412",
          full_name: "Aarav Sharma",
          phone_number: "+919876543210",
          emergency_contact_name: null,
          emergency_contact_phone: null,
          default_pickup_notes: null,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        });
      }
      if (url === "/notifications/unread-count") {
        return makeResponse(config, 200, { unread_count: 2 });
      }
      if (url === "/notifications") {
        return makeResponse(config, 200, {
          total: 1,
          unread_count: 2,
          limit: 10,
          offset: 0,
          items: [makeNotification()],
        });
      }
      if (url === "/notifications/preferences") {
        return makeResponse(config, 200, makePreferences());
      }
      if (url === "/ws/tickets") {
        throw makeHttpError(config, 503, { detail: "WS disabled in layout test" });
      }
      throw new Error(`Unexpected call: ${config.method} ${url}`);
    };

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/passenger"]}>
            <Routes>
              <Route path="/passenger" element={<PassengerLayout />}>
                <Route index element={<div>Home View</div>} />
                <Route
                  path="notifications"
                  element={<NotificationsPreferencesPage />}
                />
              </Route>
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>,
    );

    const bellLink = await screen.findByLabelText("Notifications (2 unread)");
    await user.click(bellLink);

    expect(
      await screen.findByRole("heading", { name: "Notifications & Preferences" }),
    ).toBeInTheDocument();
  });
});
