import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { RideHistoryPage } from "@/pages/passenger/RideHistoryPage";
import type { RideRequestRead } from "@/types/passenger";

const apiMocks = vi.hoisted(() => ({
  listRideRequests: vi.fn(),
  cancelRideRequest: vi.fn(),
}));

vi.mock("@/api/passenger/rides", () => ({
  listRideRequests: apiMocks.listRideRequests,
  cancelRideRequest: apiMocks.cancelRideRequest,
}));

function makeRide(overrides: Partial<RideRequestRead> = {}): RideRequestRead {
  return {
    id: "ride-1",
    passenger_id: "pax-1",
    pickup_address: "Indiranagar 100ft Rd",
    pickup_latitude: 12.9784,
    pickup_longitude: 77.6408,
    dropoff_address: "MG Road Metro",
    dropoff_latitude: 12.9756,
    dropoff_longitude: 77.6066,
    ride_type: "standard",
    passenger_count: 1,
    status: "completed",
    requested_at: "2026-12-28T10:00:00Z",
    expires_at: "2026-12-28T10:15:00Z",
    cancelled_at: null,
    cancellation_reason: null,
    expired_at: null,
    created_at: "2026-12-28T10:00:00Z",
    updated_at: "2026-12-28T10:20:00Z",
    fare_quote_id: "quote-1",
    ...overrides,
  };
}

function renderPage() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <RideHistoryPage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("M18B.3 — Server-Side Ride Search (RideHistoryPage)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMocks.listRideRequests.mockResolvedValue({
      items: [makeRide()],
      total: 1,
      limit: 10,
      offset: 0,
    });
  });

  it("sends debounced q, ride_type, date filters, resets pagination, and clears filters", async () => {
    // Seed 12 total items initially so Next pagination is active
    apiMocks.listRideRequests.mockResolvedValueOnce({
      items: [makeRide({ id: "ride-p1" })],
      total: 12,
      limit: 10,
      offset: 0,
    });

    renderPage();

    expect(await screen.findByText(/Indiranagar 100ft Rd/)).toBeInTheDocument();
    expect(apiMocks.listRideRequests).toHaveBeenLastCalledWith({
      status: undefined,
      q: undefined,
      ride_type: undefined,
      created_from: undefined,
      created_to: undefined,
      limit: 10,
      offset: 0,
    });

    // Advance to page 2 (offset=10)
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(apiMocks.listRideRequests).toHaveBeenLastCalledWith(
        expect.objectContaining({ offset: 10 })
      );
    });

    // Type debounced search -> should pass q="airport" and reset offset to 0
    const searchInput = screen.getByLabelText(
      "Search rides by pickup or drop-off address"
    );
    fireEvent.change(searchInput, { target: { value: "  airport  " } });

    await waitFor(
      () => {
        expect(apiMocks.listRideRequests).toHaveBeenLastCalledWith(
          expect.objectContaining({ q: "airport", offset: 0 })
        );
      },
      { timeout: 1500 }
    );

    // Select ride_type=xl & date range
    fireEvent.change(screen.getByLabelText("Filter by ride type"), {
      target: { value: "xl" },
    });
    fireEvent.change(screen.getByLabelText("Filter from date"), {
      target: { value: "2026-12-01" },
    });
    fireEvent.change(screen.getByLabelText("Filter to date"), {
      target: { value: "2026-12-30" },
    });

    await waitFor(() => {
      expect(apiMocks.listRideRequests).toHaveBeenLastCalledWith({
        status: undefined,
        q: "airport",
        ride_type: "xl",
        created_from: "2026-12-01T00:00:00Z",
        created_to: "2026-12-30T23:59:59.999Z",
        limit: 10,
        offset: 0,
      });
    });

    // Clear Filters resets all controls
    fireEvent.click(screen.getByRole("button", { name: "Clear Filters" }));
    await waitFor(() => {
      expect(apiMocks.listRideRequests).toHaveBeenLastCalledWith({
        status: undefined,
        q: undefined,
        ride_type: undefined,
        created_from: undefined,
        created_to: undefined,
        limit: 10,
        offset: 0,
      });
    });
  });

  it("blocks inverted date range client-side and handles empty filtered results", async () => {
    apiMocks.listRideRequests.mockResolvedValue({
      items: [],
      total: 0,
      limit: 10,
      offset: 0,
    });

    renderPage();

    await waitFor(() => {
      expect(apiMocks.listRideRequests).toHaveBeenCalledTimes(1);
    });

    // Inverted dates -> inline validation error, no new API call
    fireEvent.change(screen.getByLabelText("Filter from date"), {
      target: { value: "2026-12-30" },
    });
    fireEvent.change(screen.getByLabelText("Filter to date"), {
      target: { value: "2026-12-01" },
    });

    expect(
      await screen.findByText("From Date cannot be after To Date.")
    ).toBeInTheDocument();
    expect(apiMocks.listRideRequests).toHaveBeenCalledTimes(2); // only after from-date before to-date inverted it

    // Clear filters -> shows empty filtered state when other filter active
    fireEvent.click(screen.getAllByRole("button", { name: "Clear Filters" })[0]);
    expect(screen.queryByText("From Date cannot be after To Date.")).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText("Filter by ride type"), {
      target: { value: "premium" },
    });
    expect(
      await screen.findByText("No ride requests match your search or filters.")
    ).toBeInTheDocument();
  });
});
