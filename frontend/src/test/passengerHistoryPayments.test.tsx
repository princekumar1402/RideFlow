import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { apiClient, resetAuthInterceptorState } from "@/api/client";
import { queryClient } from "@/app/queryClient";
import { appRoutes } from "@/app/router";
import { AuthProvider } from "@/auth/AuthContext";
import { clearTokens, setTokenPair } from "@/auth/tokenStorage";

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

function makeUser() {
  return {
    id: "usr-90412",
    email: "ananya.sharma@rideflow.in",
    role: "passenger" as const,
    is_active: true,
    created_at: "2026-03-14T10:00:00Z",
    updated_at: "2026-03-14T10:00:00Z",
  };
}

function makeRide(overrides: Record<string, unknown> = {}) {
  return {
    id: "ride-84710",
    passenger_id: "usr-90412",
    pickup_address: "Indiranagar 100ft Rd, Bengaluru",
    pickup_latitude: 12.9784,
    pickup_longitude: 77.6408,
    dropoff_address: "MG Road Metro Station, Bengaluru",
    dropoff_latitude: 12.9756,
    dropoff_longitude: 77.6066,
    ride_type: "standard",
    passenger_count: 1,
    status: "completed",
    requested_at: "2026-12-13T09:00:00Z",
    expires_at: "2026-12-13T09:15:00Z",
    cancelled_at: null,
    cancellation_reason: null,
    expired_at: null,
    created_at: "2026-12-13T09:00:00Z",
    updated_at: "2026-12-13T09:30:00Z",
    ...overrides,
  };
}

function makeTrip(overrides: Record<string, unknown> = {}) {
  return {
    id: "trip-4382",
    ride_request_id: "ride-84710",
    dispatch_id: "disp-1",
    passenger_id: "usr-90412",
    driver_profile_id: "drv-prof-77",
    status: "completed",
    accepted_at: "2026-12-13T09:01:00Z",
    started_at: "2026-12-13T09:03:00Z",
    completed_at: "2026-12-13T09:30:00Z",
    cancelled_at: null,
    cancellation_reason: null,
    created_at: "2026-12-13T09:00:30Z",
    updated_at: "2026-12-13T09:30:00Z",
    ...overrides,
  };
}

function makeTripFare() {
  return {
    id: "tf-1",
    trip_id: "trip-4382",
    fare_quote_id: "quote-1",
    ride_type: "standard",
    currency: "INR",
    distance_source: "haversine",
    waypoint_count: 14,
    actual_distance_meters: 9400,
    actual_duration_seconds: 1620,
    base_fare_paise: 5000,
    distance_fare_paise: 29800,
    time_fare_paise: 5100,
    platform_fee_paise: 2100,
    cancellation_fee_paise: 0,
    total_amount_paise: 42000,
    surge_multiplier: "1.00",
    pricing_snapshot: {},
    finalized_at: "2026-12-13T09:30:00Z",
    created_at: "2026-12-13T09:30:00Z",
  };
}

function makePayment(overrides: Record<string, unknown> = {}) {
  return {
    id: "pay-77210",
    trip_id: "trip-4382",
    passenger_id: "usr-90412",
    settled_by_user_id: "usr-90412",
    method: "online_gateway",
    provider: "razorpay",
    status: "captured",
    currency: "INR",
    amount_paise: 42000,
    captured_amount_paise: 42000,
    refunded_amount_paise: 0,
    gateway_order_id: "order_123",
    gateway_payment_id: "pay_456",
    paid_at: "2026-12-13T09:31:00Z",
    failed_at: null,
    created_at: "2026-12-13T09:30:30Z",
    updated_at: "2026-12-13T09:31:00Z",
    ...overrides,
  };
}

function makeRefund(overrides: Record<string, unknown> = {}) {
  return {
    id: "ref-1092",
    payment_id: "pay-77210",
    trip_id: "trip-4382",
    passenger_id: "usr-90412",
    initiated_by_user_id: "adm-1",
    settled_by_user_id: null,
    settlement_reference: null,
    method: "online_gateway",
    provider: "razorpay",
    status: "succeeded",
    amount_paise: 15000,
    currency: "INR",
    reason: "Partial fare adjustment",
    gateway_refund_id: "rfnd_123",
    manual_review_required: false,
    processed_at: "2026-12-13T10:00:00Z",
    failed_at: null,
    created_at: "2026-12-13T09:55:00Z",
    updated_at: "2026-12-13T10:00:00Z",
    ...overrides,
  };
}

function renderPassengerRoute(initialEntry: string) {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialEntry],
  });
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>
  );
  return { ...utils, router };
}

describe("M12.3D Ride History, Trip Details, Payments & Refund Status", () => {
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

  it("handles ride history error retry, empty filter state, and navigation to trip details", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let attempts = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/rides")) {
        const status = (config.params as { status?: string } | undefined)?.status;
        if (status === "expired") {
          return makeResponse(config, 200, {
            items: [],
            total: 0,
            limit: 10,
            offset: 0,
          });
        }
        attempts += 1;
        if (attempts <= 2) {
          throw makeHttpError(config, 500, {
            detail: "Rides service unavailable.",
          });
        }
        return makeResponse(config, 200, {
          items: [makeRide()],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      if (url.endsWith("/trips/rides/ride-84710")) {
        return makeResponse(config, 200, makeTrip());
      }
      if (url.endsWith("/rides/ride-84710")) {
        return makeResponse(config, 200, makeRide());
      }
      if (url.endsWith("/trips/trip-4382/fare")) {
        return makeResponse(config, 200, makeTripFare());
      }
      if (url.endsWith("/trips/trip-4382/location-history")) {
        return makeResponse(config, 200, {
          trip_id: "trip-4382",
          total: 14,
          limit: 100,
          offset: 0,
          items: [],
        });
      }
      if (url.endsWith("/trips/trip-4382/payment")) {
        return makeResponse(config, 200, makePayment());
      }
      if (url.endsWith("/trips/trip-4382/cancellation-charge")) {
        throw makeHttpError(config, 404, { detail: "No cancellation charge" });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router } = renderPassengerRoute("/passenger/rides");

    expect(
      await screen.findByText(
        "Rides service unavailable.",
        {},
        { timeout: 3000 }
      )
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("ride-84710")).toBeInTheDocument();

    // Empty state for Expired tab
    await user.click(screen.getByRole("button", { name: "Expired" }));
    expect(
      await screen.findByText("No ride requests found for this status.")
    ).toBeInTheDocument();

    // Back to All and navigate to Trip Details
    await user.click(screen.getByRole("button", { name: "All" }));
    await user.click(await screen.findByText("View Details"));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        "/passenger/rides/ride-84710/details"
      );
    });
    expect(
      await screen.findByRole("heading", { name: "Trip Details" })
    ).toBeInTheDocument();
    expect(await screen.findAllByText("₹420.00")).toHaveLength(2);
    expect(screen.getByText("14")).toBeInTheDocument();
    expect(screen.getByText("drv-prof-77")).toBeInTheDocument();
  });

  it("renders no-trip state cleanly and handles trip cancellation conflict on active trip details", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/trips/trip-active-1")) {
        return makeResponse(
          config,
          200,
          makeTrip({
            id: "trip-active-1",
            status: "accepted",
            completed_at: null,
          })
        );
      }
      if (url.endsWith("/rides/ride-84710")) {
        return makeResponse(config, 200, makeRide({ status: "requested" }));
      }
      if (url.endsWith("/trips/trip-active-1/fare")) {
        throw makeHttpError(config, 409, { detail: "Fare not finalized" });
      }
      if (url.endsWith("/trips/trip-active-1/location-history")) {
        return makeResponse(config, 200, {
          trip_id: "trip-active-1",
          total: 0,
          limit: 100,
          offset: 0,
          items: [],
        });
      }
      if (url.endsWith("/trips/trip-active-1/payment")) {
        throw makeHttpError(config, 404, { detail: "Payment not found" });
      }
      if (url.endsWith("/trips/trip-active-1/cancellation-charge")) {
        throw makeHttpError(config, 404, { detail: "None" });
      }
      if (method === "POST" && url.endsWith("/trips/trip-active-1/cancel")) {
        throw makeHttpError(config, 409, {
          detail: "Trip already completed or cancelled.",
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderPassengerRoute("/passenger/trips/trip-active-1/details");

    expect(
      await screen.findByRole("heading", { name: "Trip Details" })
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Final fare is not available yet for this trip.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("No payment record has been created for this trip yet.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Cancel Trip" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Trip already completed or cancelled."
    );
  });

  it("renders payment lookup via completed ride selector and handles 403 authorization error", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/rides")) {
        return makeResponse(config, 200, {
          items: [makeRide()],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      if (url.endsWith("/trips/rides/ride-84710")) {
        return makeResponse(config, 200, makeTrip());
      }
      if (url.endsWith("/trips/trip-4382/payment")) {
        return makeResponse(config, 200, makePayment());
      }
      if (url.endsWith("/trips/forbidden-trip/payment")) {
        throw makeHttpError(config, 403, {
          detail: "Not authorized to access this trip's payment.",
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderPassengerRoute("/passenger/payments");

    expect(await screen.findByText("No Passenger Wallet")).toBeInTheDocument();

    await user.click(await screen.findByRole("button", { name: /ride-84710/i }));
    expect(await screen.findByText("pay-77210")).toBeInTheDocument();
    expect(screen.getAllByText("₹420.00").length).toBeGreaterThanOrEqual(2);

    const tripInput = screen.getByLabelText("Trip ID");
    await user.clear(tripInput);
    await user.type(tripInput, "forbidden-trip");
    await user.click(screen.getByRole("button", { name: "Inspect" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Not authorized to access this trip's payment."
    );
  });

  it("renders read-only refund status without any refund initiation controls", async () => {
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/payments/pay-77210/refunds")) {
        return makeResponse(config, 200, {
          items: [makeRefund()],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderPassengerRoute("/passenger/refunds?paymentId=pay-77210");

    expect(await screen.findByText("ref-1092")).toBeInTheDocument();
    expect(screen.getByText("₹150.00")).toBeInTheDocument();
    expect(screen.getByText("Partial fare adjustment")).toBeInTheDocument();
    expect(screen.getByText("succeeded")).toBeInTheDocument();

    // Ensure no passenger refund-initiation button or form exists
    expect(
      screen.queryByRole("button", { name: /request refund|submit refund/i })
    ).not.toBeInTheDocument();
  });
});
