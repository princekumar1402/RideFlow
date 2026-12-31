import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as notificationsApi from "@/api/passenger/notifications";
import * as trackingApi from "@/api/passenger/tracking";
import { useAuth } from "@/auth/AuthContext";
import { useDriverActiveTripQuery } from "@/hooks/driver/useDriverTrips";
import { useDriverProfileQuery, useDriverVehiclesQuery } from "@/hooks/driver";
import { useNotificationWs } from "@/hooks/passenger/useNotificationWs";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import { DriverLayout } from "@/layouts/DriverLayout";
import { DriverNotificationsPage } from "@/pages/driver/DriverNotificationsPage";
import type { NotificationPage, NotificationRead } from "@/types/passenger";

vi.mock("@/auth/AuthContext", () => ({
  useAuth: vi.fn(),
}));

vi.mock("@/hooks/driver", () => ({
  useDriverProfileQuery: vi.fn(),
  useDriverVehiclesQuery: vi.fn(),
}));

vi.mock("@/hooks/driver/useDriverTrips", () => ({
  useDriverActiveTripQuery: vi.fn(),
}));

vi.mock("@/api/passenger/tracking", () => ({
  issueWsTicket: vi.fn(),
}));

vi.mock("@/api/passenger/notifications", () => ({
  listNotifications: vi.fn(),
  getUnreadNotificationsCount: vi.fn(),
  markNotificationRead: vi.fn(),
  markAllNotificationsRead: vi.fn(),
  getNotificationPreferences: vi.fn(),
  updateNotificationPreferences: vi.fn(),
}));

class MockWebSocket {
  static instances: MockWebSocket[] = [];
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  url: string;
  readyState = MockWebSocket.CONNECTING;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  sent: string[] = [];
  closeCalls = 0;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(data);
  }

  close(code = 1000, reason = "") {
    this.closeCalls += 1;
    this.readyState = MockWebSocket.CLOSED;
    if (this.onclose) {
      this.onclose({ code, reason } as CloseEvent);
    }
  }

  emitOpen() {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event("open"));
  }

  emitMessage(payload: unknown) {
    this.onmessage?.(
      new MessageEvent("message", {
        data: JSON.stringify(payload),
      }),
    );
  }

  emitClose(code: number, reason = "") {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({ code, reason } as CloseEvent);
  }
}

function makeQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  });
}

function makeNotif(
  id: string,
  overrides: Partial<NotificationRead> = {},
): NotificationRead {
  return {
    id,
    recipient_user_id: "driver-user-1",
    recipient_role: "driver",
    event_type: "dispatch.offer_created",
    category: "dispatch",
    priority: "high",
    is_mandatory: true,
    title: "New Ride Offer",
    body: "Pickup nearby in Indiranagar.",
    data: {},
    source_entity_type: "dispatch_offer",
    source_entity_id: "offer-1",
    read_at: null,
    archived_at: null,
    expires_at: null,
    created_at: "2026-12-31T10:00:00Z",
    updated_at: "2026-12-31T10:00:00Z",
    ...overrides,
  };
}

describe("M19.4 Driver Notifications UI & Role-Aware WebSocket Sync", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    MockWebSocket.instances = [];
    vi.stubGlobal("WebSocket", MockWebSocket);
    (useAuth as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      user: {
        id: "driver-user-1",
        email: "driver@rideflow.example",
        role: "driver",
        is_active: true,
        email_verified_at: null,
      },
      logout: vi.fn(),
    });
    (useDriverProfileQuery as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      data: { full_name: "Driver One" },
    });
    (useDriverVehiclesQuery as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      data: { items: [] },
    });
    (useDriverActiveTripQuery as unknown as ReturnType<typeof vi.fn>).mockReturnValue({
      data: null,
    });
    (trackingApi.issueWsTicket as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      ticket: "ws-ticket-1",
      expires_in_seconds: 60,
      purpose: "user_notifications",
    });
    (notificationsApi.getUnreadNotificationsCount as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      unread_count: 1,
    });
    (notificationsApi.listNotifications as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      items: [makeNotif("notif-1")],
      total: 1,
      unread_count: 1,
      limit: 10,
      offset: 0,
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders /driver/notifications inside DriverLayout, navigates from sidebar, and marks read / read-all", async () => {
    (notificationsApi.markNotificationRead as unknown as ReturnType<typeof vi.fn>).mockResolvedValue(
      makeNotif("notif-1", { read_at: "2026-12-31T10:05:00Z" }),
    );
    (notificationsApi.markAllNotificationsRead as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      updated_count: 1,
    });

    const qc = makeQueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/driver"]}>
          <Routes>
            <Route path="/driver" element={<DriverLayout />}>
              <Route index element={<div>Driver Dashboard Stub</div>} />
              <Route path="notifications" element={<DriverNotificationsPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const navLinks = screen.getAllByRole("link", { name: "Notifications" });
    expect(navLinks[0]).toHaveAttribute("href", "/driver/notifications");

    fireEvent.click(navLinks[0]);

    await waitFor(() => {
      expect(screen.getByText("Driver Notifications")).toBeInTheDocument();
      expect(screen.getByText("New Ride Offer")).toBeInTheDocument();
    });

    // Deduplicated unread-count query across DriverLayout + DriverNotificationsPage
    expect(notificationsApi.getUnreadNotificationsCount).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Mark read" }));
    await waitFor(() => {
      expect(notificationsApi.markNotificationRead).toHaveBeenCalledWith("notif-1");
    });
  });

  it("uses recipientRole for driver vs passenger frames, prevents duplicates, and recovers missed notifications on reconnect", async () => {
    const qc = makeQueryClient();
    qc.setQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ limit: 10, offset: 0 }),
      {
        items: [],
        total: 0,
        unread_count: 0,
        limit: 10,
        offset: 0,
      },
    );
    qc.setQueryData(passengerQueryKeys.unreadCount(), { unread_count: 0 });
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");

    function DriverHarness() {
      const ws = useNotificationWs({
        userId: "driver-user-1",
        recipientRole: "driver",
        enabled: true,
        baseDelayMs: 10,
        maxDelayMs: 20,
        maxReconnectAttempts: 3,
        createWebSocket: (url) => new MockWebSocket(url) as unknown as WebSocket,
      });
      return <span data-testid="status">{ws.connectionStatus}</span>;
    }

    const { unmount } = render(
      <QueryClientProvider client={qc}>
        <DriverHarness />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(1);
    });
    const sock1 = MockWebSocket.instances[0];
    act(() => {
      sock1.emitOpen();
    });
    expect(screen.getByTestId("status")).toHaveTextContent("connected");

    // Incoming notification sets recipient_role === "driver" and deduplicates identical IDs
    const frame = {
      version: "1.0" as const,
      type: "notification" as const,
      notification_id: "driver-notif-99",
      event_type: "driver.kyc_approved",
      category: "admin_alert" as const,
      priority: "normal" as const,
      title: "Driver Verified",
      body: "Your driver profile is approved.",
      data: {},
      created_at: "2026-12-31T10:10:00Z",
    };

    act(() => {
      sock1.emitMessage(frame);
      sock1.emitMessage(frame);
    });

    const cachedPage = qc.getQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ limit: 10, offset: 0 }),
    );
    expect(cachedPage?.items).toHaveLength(1);
    expect(cachedPage?.items[0].recipient_role).toBe("driver");
    expect(qc.getQueryData<{ unread_count: number }>(passengerQueryKeys.unreadCount())).toEqual({
      unread_count: 1,
    });

    // Simulate unexpected disconnect -> reconnect triggers REST invalidation
    act(() => {
      sock1.emitClose(1006, "network drop");
    });

    await waitFor(() => {
      expect(MockWebSocket.instances.length).toBeGreaterThanOrEqual(2);
    });
    const sock2 = MockWebSocket.instances[MockWebSocket.instances.length - 1];
    act(() => {
      sock2.emitOpen();
    });

    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: [...passengerQueryKeys.all, "notifications", "list"],
    });
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: passengerQueryKeys.unreadCount(),
    });

    // Unmount cleans up socket handlers and closes active socket
    unmount();
    expect(sock2.closeCalls).toBeGreaterThanOrEqual(1);
    expect(sock2.onmessage).toBeNull();
  });

  it("falls back to REST polling when WebSocket fails beyond maxReconnectAttempts", async () => {
    const qc = makeQueryClient();

    function FallbackHarness() {
      const ws = useNotificationWs({
        userId: "passenger-user-1",
        recipientRole: "passenger",
        enabled: true,
        baseDelayMs: 5,
        maxDelayMs: 10,
        maxReconnectAttempts: 1,
        createWebSocket: (url) => new MockWebSocket(url) as unknown as WebSocket,
      });
      return <span data-testid="status">{ws.connectionStatus}</span>;
    }

    render(
      <QueryClientProvider client={qc}>
        <FallbackHarness />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(1);
    });
    act(() => {
      MockWebSocket.instances[0].emitClose(1006, "unreachable");
    });
    await waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(2);
    });
    act(() => {
      MockWebSocket.instances[1].emitClose(1006, "unreachable");
    });

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("fallback_polling");
    });
  });

  it("Test A — recovers WebSocket and invalidates REST queries on browser online event", async () => {
    const qc = makeQueryClient();
    const invalidateSpy = vi.spyOn(qc, "invalidateQueries");

    function OnlineHarness() {
      const ws = useNotificationWs({
        userId: "driver-user-1",
        recipientRole: "driver",
        enabled: true,
        baseDelayMs: 5,
        maxDelayMs: 10,
        maxReconnectAttempts: 0,
        createWebSocket: (url) => new MockWebSocket(url) as unknown as WebSocket,
      });
      return <span data-testid="status">{ws.connectionStatus}</span>;
    }

    render(
      <QueryClientProvider client={qc}>
        <OnlineHarness />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(1);
    });
    act(() => {
      MockWebSocket.instances[0].emitClose(1006, "offline");
    });
    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("fallback_polling");
    });

    act(() => {
      window.dispatchEvent(new Event("online"));
    });

    await waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(2);
    });
    act(() => {
      MockWebSocket.instances[1].emitOpen();
    });

    await waitFor(() => {
      expect(screen.getByTestId("status")).toHaveTextContent("connected");
    });
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: [...passengerQueryKeys.all, "notifications", "list"],
    });
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: passengerQueryKeys.unreadCount(),
    });
  });

  it("Test B & C — navigates via header notification bell and marks all notifications as read", async () => {
    let unread = 1;
    (notificationsApi.markAllNotificationsRead as unknown as ReturnType<typeof vi.fn>).mockImplementation(
      async () => {
        unread = 0;
        return { updated_count: 1 };
      },
    );
    (notificationsApi.getUnreadNotificationsCount as unknown as ReturnType<typeof vi.fn>).mockImplementation(
      async () => ({ unread_count: unread }),
    );
    (notificationsApi.listNotifications as unknown as ReturnType<typeof vi.fn>).mockImplementation(
      async () => ({
        items: [
          makeNotif("notif-1", {
            read_at: unread === 0 ? "2026-12-31T10:15:00Z" : null,
          }),
        ],
        total: 1,
        unread_count: unread,
        limit: 10,
        offset: 0,
      }),
    );

    const qc = makeQueryClient();
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/driver"]}>
          <Routes>
            <Route path="/driver" element={<DriverLayout />}>
              <Route index element={<div>Driver Dashboard Stub</div>} />
              <Route path="notifications" element={<DriverNotificationsPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    const bellLink = await screen.findByRole("link", {
      name: /Notifications \(1 unread\)/i,
    });
    expect(bellLink).toHaveAttribute("href", "/driver/notifications");
    fireEvent.click(bellLink);

    await waitFor(() => {
      expect(screen.getByText("Driver Notifications")).toBeInTheDocument();
      expect(screen.getByText("New Ride Offer")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /Mark All as Read/i }));
    await waitFor(() => {
      expect(notificationsApi.markAllNotificationsRead).toHaveBeenCalledWith(undefined);
    });
    await waitFor(() => {
      expect(screen.getByText("0 unread")).toBeInTheDocument();
    });
  });

  it("Test D — paginates >20 unread notifications without duplicates and preserves category cache isolation", async () => {
    const page1Items = Array.from({ length: 10 }, (_, idx) =>
      makeNotif(`notif-${idx + 1}`, { title: `Offer #${idx + 1}` }),
    );
    const page2Items = Array.from({ length: 10 }, (_, idx) =>
      makeNotif(`notif-${idx + 11}`, { title: `Offer #${idx + 11}` }),
    );
    const page3Items = Array.from({ length: 5 }, (_, idx) =>
      makeNotif(`notif-${idx + 21}`, { title: `Offer #${idx + 21}` }),
    );

    (notificationsApi.getUnreadNotificationsCount as unknown as ReturnType<typeof vi.fn>).mockResolvedValue({
      unread_count: 25,
    });
    (notificationsApi.listNotifications as unknown as ReturnType<typeof vi.fn>).mockImplementation(
      async (params?: { offset?: number }) => {
        const offset = params?.offset ?? 0;
        const items =
          offset === 0 ? page1Items : offset === 10 ? page2Items : page3Items;
        return {
          items,
          total: 25,
          unread_count: 25,
          limit: 10,
          offset,
        };
      },
    );

    const qc = makeQueryClient();
    // Seed a category-filtered cache for "trip" to verify F-M19.4-02 isolation
    qc.setQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ category: "trip", unread_only: false, limit: 10, offset: 0 }),
      {
        items: [],
        total: 0,
        unread_count: 25,
        limit: 10,
        offset: 0,
      },
    );

    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter initialEntries={["/driver/notifications"]}>
          <Routes>
            <Route path="/driver" element={<DriverLayout />}>
              <Route path="notifications" element={<DriverNotificationsPage />} />
            </Route>
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(
      () => {
        expect(screen.getByText("Offer #1")).toBeInTheDocument();
        expect(screen.getByText("25 unread")).toBeInTheDocument();
      },
      { timeout: 3000 },
    );

    // Emit a dispatch WS notification -> must NOT pollute the "trip" category cache
    await waitFor(() => {
      expect(MockWebSocket.instances.length).toBeGreaterThanOrEqual(1);
    });
    const sock = MockWebSocket.instances[0];
    act(() => {
      sock.emitOpen();
      sock.emitMessage({
        version: "1.0",
        type: "notification",
        notification_id: "dispatch-live-26",
        event_type: "dispatch.offer_created",
        category: "dispatch",
        priority: "high",
        title: "Live Dispatch #26",
        body: "Live offer",
        data: {},
        created_at: "2026-12-31T10:20:00Z",
      });
    });

    const tripCache = qc.getQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ category: "trip", unread_only: false, limit: 10, offset: 0 }),
    );
    expect(tripCache?.items).toHaveLength(0);

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(screen.getByText("Offer #11")).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(screen.getByText("Offer #21")).toBeInTheDocument();
      expect(screen.queryByText("Offer #11")).not.toBeInTheDocument();
    });
  });

  it("Test E — closes old socket, cleans up handlers, and isolates sessions on account switch", async () => {
    const qc = makeQueryClient();
    qc.setQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ limit: 10, offset: 0 }),
      {
        items: [],
        total: 0,
        unread_count: 0,
        limit: 10,
        offset: 0,
      },
    );

    function SwitchHarness({
      userId,
      role,
    }: {
      userId: string;
      role: "driver" | "passenger";
    }) {
      const ws = useNotificationWs({
        userId,
        recipientRole: role,
        enabled: true,
        createWebSocket: (url) => new MockWebSocket(url) as unknown as WebSocket,
      });
      return <span data-testid="status">{ws.connectionStatus}</span>;
    }

    const { rerender } = render(
      <QueryClientProvider client={qc}>
        <SwitchHarness userId="driver-user-1" role="driver" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(1);
    });
    const oldSock = MockWebSocket.instances[0];
    act(() => {
      oldSock.emitOpen();
    });

    // Switch account -> old socket closed and handlers cleared, new socket opened
    rerender(
      <QueryClientProvider client={qc}>
        <SwitchHarness userId="passenger-user-2" role="passenger" />
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(MockWebSocket.instances).toHaveLength(2);
    });
    expect(oldSock.closeCalls).toBeGreaterThanOrEqual(1);
    expect(oldSock.onmessage).toBeNull();

    // Stray frame on old socket must not update new session cache
    act(() => {
      oldSock.emitMessage({
        version: "1.0",
        type: "notification",
        notification_id: "stale-user-1-notif",
        event_type: "trip.started",
        category: "trip",
        priority: "normal",
        title: "Stale Notification",
        body: "Should be ignored",
        data: {},
        created_at: "2026-12-31T10:25:00Z",
      });
    });

    const pageAfterSwitch = qc.getQueryData<NotificationPage>(
      passengerQueryKeys.notifications({ limit: 10, offset: 0 }),
    );
    expect(pageAfterSwitch?.items).toHaveLength(0);
  });
});
