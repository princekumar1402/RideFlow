import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ActiveTripTrackingPage } from "@/pages/passenger/ActiveTripTrackingPage";
import { DriverActiveTripPage } from "@/pages/driver/DriverActiveTripPage";

const mocks = vi.hoisted(() => ({
  // Passenger hooks
  useTripQuery: vi.fn(),
  useRideRequestQuery: vi.fn(),
  useTripDriverLocationQuery: vi.fn(),
  useTripTrackingWs: vi.fn(),
  useCancelTripMutation: vi.fn(),
  // Driver hooks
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
    useTripQuery: mocks.useTripQuery,
    useRideRequestQuery: mocks.useRideRequestQuery,
    useTripDriverLocationQuery: mocks.useTripDriverLocationQuery,
    useTripTrackingWs: mocks.useTripTrackingWs,
    useCancelTripMutation: mocks.useCancelTripMutation,
  };
});

vi.mock("@/hooks/driver", () => ({
  useDriverProfileQuery: mocks.useDriverProfileQuery,
  useDriverTripQuery: mocks.useDriverTripQuery,
  useDriverGeolocation: mocks.useDriverGeolocation,
  useDriverLocationWs: mocks.useDriverLocationWs,
  useDriverTripLocationQuery: mocks.useDriverTripLocationQuery,
  useDriverTripFareQuery: mocks.useDriverTripFareQuery,
  useDriverTripPaymentQuery: mocks.useDriverTripPaymentQuery,
  useDriverTripCancellationChargeQuery: mocks.useDriverTripCancellationChargeQuery,
  useStartDriverTripMutation: mocks.useStartDriverTripMutation,
  useCompleteDriverTripMutation: mocks.useCompleteDriverTripMutation,
  useCancelDriverTripMutation: mocks.useCancelDriverTripMutation,
  useSettleCashPaymentMutation: mocks.useSettleCashPaymentMutation,
}));

function renderWithRoute(ui: React.ReactElement, path: string, pattern: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={pattern} element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("M18.2 Phase 4 — Passenger Tracking Metadata & Driver Active Trip Map", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    const idleMutation = { mutate: vi.fn(), mutateAsync: vi.fn(), isPending: false };
    mocks.useCancelTripMutation.mockReturnValue(idleMutation);
    mocks.useStartDriverTripMutation.mockReturnValue(idleMutation);
    mocks.useCompleteDriverTripMutation.mockReturnValue(idleMutation);
    mocks.useCancelDriverTripMutation.mockReturnValue(idleMutation);
    mocks.useSettleCashPaymentMutation.mockReturnValue(idleMutation);
    mocks.useDriverProfileQuery.mockReturnValue({ data: { id: "drv-1" } });
    mocks.useDriverTripFareQuery.mockReturnValue({
      data: null,
      isLoading: false,
      isError: false,
      error: null,
    });
    mocks.useDriverTripPaymentQuery.mockReturnValue({ data: null, isLoading: false });
    mocks.useDriverTripCancellationChargeQuery.mockReturnValue({
      data: null,
      isLoading: false,
    });
    mocks.useDriverLocationWs.mockReturnValue({
      connectionStatus: "connected",
      restFallbackActive: false,
    });
  });

  it("passes heading_deg and stale freshness_status to ActiveTripTrackingPage map", () => {
    mocks.useTripQuery.mockReturnValue({
      data: {
        id: "trip-1",
        ride_request_id: "ride-1",
        driver_profile_id: "drv-1",
        status: "in_progress",
        pickup_latitude: 10.0,
        pickup_longitude: 76.2,
        dropoff_latitude: 10.1,
        dropoff_longitude: 76.3,
        created_at: "2026-12-29T10:00:00Z",
      },
      isLoading: false,
      isError: false,
    });
    mocks.useRideRequestQuery.mockReturnValue({ data: null });
    mocks.useTripDriverLocationQuery.mockReturnValue({
      data: null,
      isFetching: false,
      refetch: vi.fn(),
    });
    mocks.useTripTrackingWs.mockReturnValue({
      connectionStatus: "connected",
      reconnectAttempt: 0,
      lastError: null,
      reconnectNow: vi.fn(),
      liveLocation: {
        trip_id: "trip-1",
        driver_profile_id: "drv-1",
        latitude: 10.05,
        longitude: 76.25,
        heading_deg: 135,
        freshness_status: "stale",
        source: "redis",
        realtime_available: true,
      },
    });

    renderWithRoute(
      <ActiveTripTrackingPage />,
      "/passenger/trips/trip-1/track",
      "/passenger/trips/:tripId/track"
    );

    const driverMarker = screen.getByLabelText("Driver location marker (stale)");
    expect(driverMarker).toHaveAttribute("data-freshness", "stale");
    expect(driverMarker.querySelector("polygon")).toHaveAttribute(
      "transform",
      "rotate(135)"
    );
    expect(screen.getByText("10.0500, 76.2500")).toBeInTheDocument();
  });

  it("shows waiting state instead of hardcoded Bengaluru coords when trip coords are missing", () => {
    mocks.useTripQuery.mockReturnValue({
      data: {
        id: "trip-2",
        ride_request_id: "ride-2",
        driver_profile_id: "drv-1",
        status: "created",
        created_at: "2026-12-29T10:00:00Z",
      },
      isLoading: false,
      isError: false,
    });
    mocks.useRideRequestQuery.mockReturnValue({ data: null });
    mocks.useTripDriverLocationQuery.mockReturnValue({
      data: null,
      isFetching: false,
      refetch: vi.fn(),
    });
    mocks.useTripTrackingWs.mockReturnValue({
      connectionStatus: "idle",
      reconnectAttempt: 0,
      lastError: null,
      reconnectNow: vi.fn(),
      liveLocation: null,
    });

    renderWithRoute(
      <ActiveTripTrackingPage />,
      "/passenger/trips/trip-2/track",
      "/passenger/trips/:tripId/track"
    );

    expect(
      screen.getByText("Waiting for trip route coordinates...")
    ).toBeInTheDocument();
    expect(screen.queryByText(/12\.9784/)).not.toBeInTheDocument();
  });

  it("DriverActiveTripPage prefers local GPS over serverLocation and falls back cleanly", () => {
    mocks.useDriverTripQuery.mockReturnValue({
      data: {
        id: "trip-d1",
        ride_request_id: "ride-d1",
        dispatch_id: "disp-d1",
        status: "in_progress",
        pickup_latitude: 12.9784,
        pickup_longitude: 77.6408,
        dropoff_latitude: 12.9756,
        dropoff_longitude: 77.6066,
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
    mocks.useDriverGeolocation.mockReturnValue({
      permissionStatus: "granted",
      acquisitionStatus: "active",
      error: null,
      reading: {
        latitude: 12.977,
        longitude: 77.62,
        heading_deg: 45,
        recorded_at: "2026-12-29T10:00:00Z",
        timestamp_ms: 1000,
      },
    });
    mocks.useDriverTripLocationQuery.mockReturnValue({
      data: {
        latitude: 12.91,
        longitude: 77.55,
        heading_deg: 180,
        freshness_status: "stale",
        source: "postgres_fallback",
      },
    });

    const { unmount } = renderWithRoute(
      <DriverActiveTripPage />,
      "/driver/trips/trip-d1",
      "/driver/trips/:tripId"
    );

    expect(screen.getByText("Trip Route & Live GPS")).toBeInTheDocument();
    expect(screen.getByText("12.9770, 77.6200")).toBeInTheDocument();
    const liveMarker = screen.getByLabelText("Driver location marker");
    expect(liveMarker).toHaveAttribute("data-freshness", "live");
    expect(liveMarker.querySelector("polygon")).toHaveAttribute(
      "transform",
      "rotate(45)"
    );
    unmount();

    // Now test fallback to serverLocation when local GPS is unavailable
    mocks.useDriverGeolocation.mockReturnValue({
      permissionStatus: "denied",
      acquisitionStatus: "error",
      error: "Permission denied",
      reading: null,
    });
    renderWithRoute(
      <DriverActiveTripPage />,
      "/driver/trips/trip-d1",
      "/driver/trips/:tripId"
    );

    expect(screen.getByText("12.9100, 77.5500")).toBeInTheDocument();
    expect(
      screen.getByLabelText("Driver location marker (stale)")
    ).toHaveAttribute("data-freshness", "stale");
  });

  it("DriverActiveTripPage handles missing trip coordinates gracefully", () => {
    mocks.useDriverTripQuery.mockReturnValue({
      data: {
        id: "trip-d2",
        ride_request_id: "ride-d2",
        dispatch_id: "disp-d2",
        status: "accepted",
        pickup_latitude: null,
        pickup_longitude: null,
        dropoff_latitude: null,
        dropoff_longitude: null,
      },
      isLoading: false,
      isError: false,
      error: null,
      refetch: vi.fn(),
    });
    mocks.useDriverGeolocation.mockReturnValue({
      permissionStatus: "prompt",
      acquisitionStatus: "watching",
      error: null,
      reading: null,
    });
    mocks.useDriverTripLocationQuery.mockReturnValue({ data: null });

    renderWithRoute(
      <DriverActiveTripPage />,
      "/driver/trips/trip-d2",
      "/driver/trips/:tripId"
    );

    expect(
      screen.getByText("Route coordinates are unavailable for this trip.")
    ).toBeInTheDocument();
  });
});
