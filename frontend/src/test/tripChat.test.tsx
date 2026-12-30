import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { TripChatPanel } from "@/components/trips/TripChatPanel";
import { ActiveTripTrackingPage } from "@/pages/passenger/ActiveTripTrackingPage";
import { DriverActiveTripPage } from "@/pages/driver/DriverActiveTripPage";
import type { TripMessageRead } from "@/types/passenger";

const apiMocks = vi.hoisted(() => ({
  listTripMessages: vi.fn(),
  sendTripMessage: vi.fn(),
  issueWsTicket: vi.fn(),
}));

vi.mock("@/api/trips/chat", () => ({
  listTripMessages: apiMocks.listTripMessages,
  sendTripMessage: apiMocks.sendTripMessage,
}));

vi.mock("@/api/passenger/tracking", () => ({
  issueWsTicket: apiMocks.issueWsTicket,
}));

const pageMocks = vi.hoisted(() => ({
  useTripQuery: vi.fn(),
  useRideRequestQuery: vi.fn(),
  useTripDriverLocationQuery: vi.fn(),
  useTripTrackingWs: vi.fn(),
  useCancelTripMutation: vi.fn(),
  useDriverProfileQuery: vi.fn(),
  useDriverTripQuery: vi.fn(),
  useDriverGeolocation: vi.fn(),
  useDriverLocationWs: vi.fn(),
  useDriverTripLocationQuery: vi.fn(),
  useDriverTripFareQuery: vi.fn(),
  useDriverTripPaymentQuery: vi.fn(),
  useDriverTripCancellationChargeQuery: vi.fn(),
  useStartDriverTripMutation: vi.fn(),
  useCompleteDriverTripMutation: vi.fn(),
  useCancelDriverTripMutation: vi.fn(),
  useSettleCashPaymentMutation: vi.fn(),
}));

vi.mock("@/hooks/passenger", async () => {
  const actual = await vi.importActual<typeof import("@/hooks/passenger")>(
    "@/hooks/passenger"
  );
  return {
    ...actual,
    useTripQuery: pageMocks.useTripQuery,
    useRideRequestQuery: pageMocks.useRideRequestQuery,
    useTripDriverLocationQuery: pageMocks.useTripDriverLocationQuery,
    useTripTrackingWs: pageMocks.useTripTrackingWs,
    useCancelTripMutation: pageMocks.useCancelTripMutation,
  };
});

vi.mock("@/hooks/driver", () => ({
  useDriverProfileQuery: pageMocks.useDriverProfileQuery,
  useDriverTripQuery: pageMocks.useDriverTripQuery,
  useDriverGeolocation: pageMocks.useDriverGeolocation,
  useDriverLocationWs: pageMocks.useDriverLocationWs,
  useDriverTripLocationQuery: pageMocks.useDriverTripLocationQuery,
  useDriverTripFareQuery: pageMocks.useDriverTripFareQuery,
  useDriverTripPaymentQuery: pageMocks.useDriverTripPaymentQuery,
  useDriverTripCancellationChargeQuery:
    pageMocks.useDriverTripCancellationChargeQuery,
  useStartDriverTripMutation: pageMocks.useStartDriverTripMutation,
  useCompleteDriverTripMutation: pageMocks.useCompleteDriverTripMutation,
  useCancelDriverTripMutation: pageMocks.useCancelDriverTripMutation,
  useSettleCashPaymentMutation: pageMocks.useSettleCashPaymentMutation,
}));

class FakeWebSocket {
  static instances: FakeWebSocket[] = [];
  url: string;
  readyState: number = WebSocket.CONNECTING;
  sent: string[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    FakeWebSocket.instances.push(this);
  }

  send(data: string) {
    this.sent.push(data);
  }

  close(code = 1000, reason = "") {
    this.readyState = WebSocket.CLOSED;
    this.onclose?.({ code, reason } as CloseEvent);
  }

  emitOpen() {
    this.readyState = WebSocket.OPEN;
    this.onopen?.(new Event("open"));
  }

  emitJson(payload: unknown) {
    this.onmessage?.({ data: JSON.stringify(payload) } as MessageEvent);
  }
}

function makeQueryClient() {
  return new QueryClient({ defaultOptions: { queries: { retry: false } } });
}

function makeMsg(
  overrides: Partial<TripMessageRead> & { seq: number; body: string }
): TripMessageRead {
  return {
    id: `msg-${overrides.seq}`,
    trip_id: "trip-1",
    sender_user_id:
      overrides.sender_role === "driver" ? "user-drv" : "user-pax",
    sender_role: overrides.sender_role ?? "passenger",
    sender_display_name:
      overrides.sender_role === "driver" ? "Ravi" : "Asha",
    client_message_id: null,
    created_at: "2026-12-30T10:00:00Z",
    ...overrides,
  };
}

describe("M18B.2 — In-Trip Chat Frontend", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    FakeWebSocket.instances = [];
    apiMocks.issueWsTicket.mockResolvedValue({
      ticket: "chat-tkt-1",
      expires_in: 30,
      purpose: "trip_chat",
      trip_id: "trip-1",
    });
    apiMocks.listTripMessages.mockResolvedValue({
      trip_id: "trip-1",
      items: [],
      limit: 100,
      after_seq: null,
      latest_seq: 0,
      has_more: false,
    });
  });

  it("loads REST history ordered by seq, acquires trip_chat WS ticket, deduplicates live frames, and backfills on chat_ready", async () => {
    // Return out-of-order seq=2 then seq=1 to verify client sorts by seq ASC
    apiMocks.listTripMessages
      .mockResolvedValueOnce({
        trip_id: "trip-1",
        items: [
          makeMsg({ seq: 2, body: "On my way", sender_role: "driver" }),
          makeMsg({ seq: 1, body: "Near Gate 2", sender_role: "passenger" }),
        ],
        limit: 100,
        after_seq: null,
        latest_seq: 2,
        has_more: false,
      })
      .mockResolvedValueOnce({
        trip_id: "trip-1",
        items: [makeMsg({ seq: 3, body: "Missed while reconnecting", sender_role: "driver" })],
        limit: 100,
        after_seq: 2,
        latest_seq: 3,
        has_more: false,
      });

    const qc = makeQueryClient();
    render(
      <QueryClientProvider client={qc}>
        <TripChatPanel
          tripId="trip-1"
          tripStatus="in_progress"
          currentRole="passenger"
          counterpartName="Ravi"
          createWebSocket={(url) =>
            new FakeWebSocket(url) as unknown as WebSocket
          }
        />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Near Gate 2")).toBeInTheDocument();
    expect(screen.getByText("On my way")).toBeInTheDocument();

    // Verify deterministic seq order in DOM
    const log = screen.getByRole("log");
    const text = log.textContent ?? "";
    expect(text.indexOf("Near Gate 2")).toBeLessThan(text.indexOf("On my way"));

    await waitFor(() => {
      expect(apiMocks.issueWsTicket).toHaveBeenCalledWith({
        purpose: "trip_chat",
        trip_id: "trip-1",
      });
      expect(FakeWebSocket.instances).toHaveLength(1);
    });

    const ws = FakeWebSocket.instances[0];
    expect(ws.url).toContain("/trips/trip-1/chat?ticket=chat-tkt-1");

    await act(async () => {
      ws.emitOpen();
      // Server reports latest_seq=3 -> triggers after_seq=2 backfill
      ws.emitJson({ type: "chat_ready", trip_id: "trip-1", latest_seq: 3 });
    });

    await waitFor(() => {
      expect(apiMocks.listTripMessages).toHaveBeenCalledWith("trip-1", {
        after_seq: 2,
        limit: 100,
      });
    });
    expect(await screen.findByText("Missed while reconnecting")).toBeInTheDocument();

    // Duplicate WS frame for seq=3 + new frame seq=4 + heartbeat ping
    await act(async () => {
      ws.emitJson({
        type: "chat_message",
        trip_id: "trip-1",
        message: makeMsg({ seq: 3, body: "Missed while reconnecting", sender_role: "driver" }),
      });
      ws.emitJson({
        type: "chat_message",
        trip_id: "trip-1",
        message: makeMsg({ seq: 4, body: "Outside now", sender_role: "driver" }),
      });
      ws.emitJson({ type: "heartbeat" });
    });

    expect(screen.getAllByText("Missed while reconnecting")).toHaveLength(1);
    expect(screen.getByText("Outside now")).toBeInTheDocument();
    expect(ws.sent).toContain(JSON.stringify({ type: "ping" }));
  });

  it("validates 500-char limit and retries failed messages with the same client_message_id", async () => {
    apiMocks.sendTripMessage
      .mockRejectedValueOnce(new Error("Network error"))
      .mockResolvedValueOnce(
        makeMsg({
          seq: 1,
          body: "Wait 1 min",
          sender_role: "passenger",
          client_message_id: "preserved-id",
        })
      );

    const qc = makeQueryClient();
    render(
      <QueryClientProvider client={qc}>
        <TripChatPanel
          tripId="trip-1"
          tripStatus="accepted"
          currentRole="passenger"
          createWebSocket={(url) =>
            new FakeWebSocket(url) as unknown as WebSocket
          }
        />
      </QueryClientProvider>
    );

    const input = await screen.findByLabelText("Message");

    // 501 chars blocked
    fireEvent.change(input, { target: { value: "a".repeat(501) } });
    expect(
      screen.getByText("Message cannot exceed 500 characters.")
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Send" })).toBeDisabled();

    // Valid message -> fails first -> Retry preserves exact client_message_id
    fireEvent.change(input, { target: { value: "Wait 1 min" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));

    expect(await screen.findByText("Wait 1 min")).toBeInTheDocument();
    const retryBtn = await screen.findByRole("button", { name: "Retry" });

    expect(apiMocks.sendTripMessage).toHaveBeenCalledTimes(1);
    const firstClientId =
      apiMocks.sendTripMessage.mock.calls[0][1].client_message_id;
    expect(firstClientId).toBeTruthy();

    fireEvent.click(retryBtn);

    await waitFor(() => {
      expect(apiMocks.sendTripMessage).toHaveBeenCalledTimes(2);
    });
    expect(apiMocks.sendTripMessage.mock.calls[1][1]).toEqual({
      body: "Wait 1 min",
      client_message_id: firstClientId,
    });
    expect(await screen.findByText("Sent")).toBeInTheDocument();
  });

  it("renders read-only state without composer when trip is completed or cancelled", async () => {
    apiMocks.listTripMessages.mockResolvedValue({
      trip_id: "trip-1",
      items: [makeMsg({ seq: 1, body: "Thanks!", sender_role: "passenger" })],
      limit: 100,
      after_seq: null,
      latest_seq: 1,
      has_more: false,
    });

    const qc = makeQueryClient();
    render(
      <QueryClientProvider client={qc}>
        <TripChatPanel
          tripId="trip-1"
          tripStatus="completed"
          currentRole="driver"
        />
      </QueryClientProvider>
    );

    expect(await screen.findByText("Thanks!")).toBeInTheDocument();
    expect(
      screen.getByText("Chat is read-only because this trip has ended.")
    ).toBeInTheDocument();
    expect(screen.queryByLabelText("Message")).not.toBeInTheDocument();
    expect(apiMocks.issueWsTicket).not.toHaveBeenCalled();
  });

  it("integrates TripChatPanel in ActiveTripTrackingPage and DriverActiveTripPage", async () => {
    const idleMutation = { mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false };
    pageMocks.useCancelTripMutation.mockReturnValue(idleMutation);
    pageMocks.useStartDriverTripMutation.mockReturnValue(idleMutation);
    pageMocks.useCompleteDriverTripMutation.mockReturnValue(idleMutation);
    pageMocks.useCancelDriverTripMutation.mockReturnValue(idleMutation);
    pageMocks.useSettleCashPaymentMutation.mockReturnValue(idleMutation);
    pageMocks.useRideRequestQuery.mockReturnValue({ data: null });
    pageMocks.useTripDriverLocationQuery.mockReturnValue({
      data: null,
      isFetching: false,
      refetch: vi.fn(),
    });
    pageMocks.useTripTrackingWs.mockReturnValue({
      connectionStatus: "connected",
      reconnectAttempt: 0,
      lastError: null,
      reconnectNow: vi.fn(),
      liveLocation: null,
    });
    pageMocks.useTripQuery.mockReturnValue({
      data: {
        id: "trip-1",
        ride_request_id: "ride-1",
        driver_profile_id: "drv-1",
        driver_name: "Ravi Kumar",
        status: "in_progress",
        pickup_latitude: 12.97,
        pickup_longitude: 77.64,
        dropoff_latitude: 12.98,
        dropoff_longitude: 77.61,
        created_at: "2026-12-30T10:00:00Z",
      },
      isLoading: false,
      isError: false,
    });

    const qc1 = makeQueryClient();
    const { unmount } = render(
      <QueryClientProvider client={qc1}>
        <MemoryRouter initialEntries={["/passenger/trips/trip-1/track"]}>
          <Routes>
            <Route
              path="/passenger/trips/:tripId/track"
              element={<ActiveTripTrackingPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText("Trip Chat")).toBeInTheDocument();
    expect(screen.getByText("with Ravi Kumar")).toBeInTheDocument();
    unmount();

    pageMocks.useDriverProfileQuery.mockReturnValue({ data: { id: "drv-1" } });
    pageMocks.useDriverTripQuery.mockReturnValue({
      data: {
        id: "trip-1",
        ride_request_id: "ride-1",
        dispatch_id: "disp-1",
        passenger_name: "Asha",
        status: "in_progress",
        pickup_latitude: 12.97,
        pickup_longitude: 77.64,
        dropoff_latitude: 12.98,
        dropoff_longitude: 77.61,
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
    pageMocks.useDriverGeolocation.mockReturnValue({
      permissionStatus: "prompt",
      acquisitionStatus: "watching",
      error: null,
      reading: null,
    });
    pageMocks.useDriverLocationWs.mockReturnValue({
      connectionStatus: "connected",
      restFallbackActive: false,
    });
    pageMocks.useDriverTripLocationQuery.mockReturnValue({ data: null });
    pageMocks.useDriverTripFareQuery.mockReturnValue({
      data: null,
      isLoading: false,
      isError: false,
      error: null,
    });
    pageMocks.useDriverTripPaymentQuery.mockReturnValue({
      data: null,
      isLoading: false,
    });
    pageMocks.useDriverTripCancellationChargeQuery.mockReturnValue({
      data: null,
      isLoading: false,
    });

    const qc2 = makeQueryClient();
    render(
      <QueryClientProvider client={qc2}>
        <MemoryRouter initialEntries={["/driver/trips/trip-1"]}>
          <Routes>
            <Route
              path="/driver/trips/:tripId"
              element={<DriverActiveTripPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>
    );

    expect(await screen.findByText("Trip Chat")).toBeInTheDocument();
    expect(screen.getByText("with Asha")).toBeInTheDocument();
  });
});
