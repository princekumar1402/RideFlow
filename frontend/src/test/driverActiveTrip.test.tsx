import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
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
import type { DriverProfileRead, DriverTripRead } from "@/types/driver";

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

function makeUser(role: "driver" | "passenger" = "driver") {
  return {
    id: "usr-drv-1",
    email: "arjun.nair@rideflow.in",
    role,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeDriverProfile(): DriverProfileRead {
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
    availability_status: "online",
    submitted_at: "2026-02-01T10:00:00Z",
    rejection_reason: null,
    suspension_reason: null,
    reviewed_at: "2026-02-02T10:00:00Z",
    created_at: "2026-01-15T10:00:00Z",
    updated_at: "2026-02-02T10:00:00Z",
  };
}

function makeTrip(overrides: Partial<DriverTripRead> = {}): DriverTripRead {
  return {
    id: "trip-4410",
    ride_request_id: "ride-84922",
    dispatch_id: "dsp-5019",
    passenger_id: "usr-pax-1",
    driver_profile_id: "drv-prof-1",
    status: "accepted",
    accepted_at: "2026-12-14T10:01:00Z",
    started_at: null,
    completed_at: null,
    cancelled_at: null,
    cancellation_reason: null,
    created_at: "2026-12-14T10:00:55Z",
    updated_at: "2026-12-14T10:01:00Z",
    ...overrides,
  };
}

function renderTripPage(entry = "/driver/trips/trip-4410") {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [entry],
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return { ...view, router };
}

describe("M12.4D Driver Active Trip Management & Cash Payment", () => {
  const originalAdapter = apiClient.defaults.adapter;
  const originalGeo = navigator.geolocation;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    clearTokens();
    resetAuthInterceptorState();
    queryClient.clear();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    Object.defineProperty(navigator, "geolocation", {
      configurable: true,
      value: originalGeo,
    });
    clearTokens();
    resetAuthInterceptorState();
    queryClient.clear();
  });

  it("loads trip, runs start -> complete lifecycle, cleans up GPS on terminal status, and settles cash with Idempotency-Key reuse", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    const clearWatch = vi.fn();
    const watchPosition = vi.fn(() => 77);
    Object.defineProperty(navigator, "geolocation", {
      configurable: true,
      value: {
        watchPosition,
        clearWatch,
        getCurrentPosition: vi.fn(),
      },
    });

    let currentTrip = makeTrip({ status: "accepted" });
    let cashAttempts = 0;
    const cashKeys: string[] = [];
    let paymentRecord: Record<string, unknown> | null = null;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/drivers/me/active-trip")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/trips/trip-4410") && method === "GET") {
        return makeResponse(config, 200, currentTrip);
      }
      if (url.endsWith("/trips/trip-4410/driver-location")) {
        return makeResponse(config, 200, {
          trip_id: "trip-4410",
          driver_profile_id: "drv-prof-1",
          latitude: 12.9784,
          longitude: 77.6408,
          accuracy_meters: 5,
          speed_mps: 6,
          heading_deg: 90,
          recorded_at: "2026-12-14T10:02:00Z",
          updated_at: "2026-12-14T10:02:00Z",
          freshness_status: "live",
          source: "redis",
          realtime_available: true,
        });
      }
      if (url.endsWith("/trips/trip-4410/start") && method === "POST") {
        currentTrip = makeTrip({
          status: "in_progress",
          started_at: "2026-12-14T10:03:00Z",
        });
        return makeResponse(config, 200, currentTrip);
      }
      if (url.endsWith("/trips/trip-4410/complete") && method === "POST") {
        currentTrip = makeTrip({
          status: "completed",
          started_at: "2026-12-14T10:03:00Z",
          completed_at: "2026-12-14T10:15:00Z",
        });
        return makeResponse(config, 200, currentTrip);
      }
      if (url.endsWith("/trips/trip-4410/fare")) {
        return makeResponse(config, 200, {
          id: "fare-1",
          trip_id: "trip-4410",
          ride_type: "standard",
          currency: "INR",
          actual_distance_meters: 4200,
          actual_duration_seconds: 720,
          base_fare_paise: 4000,
          distance_fare_paise: 5040,
          time_fare_paise: 1800,
          platform_fee_paise: 1500,
          total_amount_paise: 12340,
          surge_multiplier: "1.00",
          finalized_at: "2026-12-14T10:15:01Z",
        });
      }
      if (url.endsWith("/trips/trip-4410/payment") && method === "GET") {
        if (!paymentRecord) {
          throw makeHttpError(config, 404, { detail: "Payment not found" });
        }
        return makeResponse(config, 200, paymentRecord);
      }
      if (url.endsWith("/trips/trip-4410/payments/cash") && method === "POST") {
        cashAttempts += 1;
        const key = String(config.headers?.["Idempotency-Key"] ?? "");
        cashKeys.push(key);
        if (cashAttempts === 1) {
          throw makeHttpError(config, 500, {
            detail: "Temporary payment gateway timeout",
          });
        }
        paymentRecord = {
          id: "pay-1",
          trip_id: "trip-4410",
          ride_request_id: "ride-84922",
          passenger_id: "usr-pax-1",
          method: "cash",
          provider: "cash",
          status: "captured",
          amount_paise: 12340,
          captured_amount_paise: 12340,
          refunded_amount_paise: 0,
          currency: "INR",
          paid_at: "2026-12-14T10:16:00Z",
          created_at: "2026-12-14T10:16:00Z",
          updated_at: "2026-12-14T10:16:00Z",
        };
        return makeResponse(config, 201, paymentRecord);
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderTripPage();

    expect(await screen.findByText("ride-84922")).toBeInTheDocument();
    expect(watchPosition).toHaveBeenCalledTimes(1);

    // Start Trip
    await user.click(screen.getByRole("button", { name: "Start Trip" }));
    expect(await screen.findByText("Trip started.")).toBeInTheDocument();

    // Complete Trip -> GPS watcher cleaned up
    await user.click(screen.getByRole("button", { name: "Complete Trip" }));
    expect(await screen.findByText("Trip completed.")).toBeInTheDocument();
    expect(clearWatch).toHaveBeenCalledWith(77);

    // Final fare & cash payment (fail first, retry reuses same Idempotency-Key)
    expect(await screen.findByText(/₹123\.40/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Collect Cash Payment" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Temporary payment gateway timeout",
    );

    await user.click(screen.getByRole("button", { name: "Collect Cash Payment" }));
    expect(await screen.findByText(/Cash payment captured/i)).toBeInTheDocument();
    expect(cashKeys).toHaveLength(2);
    expect(cashKeys[0]).toBeTruthy();
    expect(cashKeys[0]).toBe(cashKeys[1]);
  });

  it("requires cancel confirmation, handles 409 conflict, and enforces role protection", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let currentTrip = makeTrip({ status: "in_progress" });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/drivers/me/active-trip")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/trips/trip-4410") && method === "GET") {
        return makeResponse(config, 200, currentTrip);
      }
      if (url.endsWith("/trips/trip-4410/driver-location")) {
        throw makeHttpError(config, 404, { detail: "No location" });
      }
      if (url.endsWith("/trips/trip-4410/complete") && method === "POST") {
        throw makeHttpError(config, 409, {
          detail: "Trip was already cancelled by passenger.",
        });
      }
      if (url.endsWith("/trips/trip-4410/cancel") && method === "POST") {
        currentTrip = makeTrip({
          status: "cancelled",
          cancellation_reason: "Driver unable to reach pickup",
        });
        return makeResponse(config, 200, currentTrip);
      }
      if (url.endsWith("/trips/trip-4410/cancellation-charge")) {
        throw makeHttpError(config, 404, { detail: "No charge" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const { unmount } = renderTripPage();

    expect(await screen.findByRole("button", { name: "Complete Trip" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Complete Trip" }));
    expect(
      await screen.findByText("Trip was already cancelled by passenger."),
    ).toBeInTheDocument();

    // Cancel confirmation flow
    await user.click(screen.getByRole("button", { name: "Cancel Trip" }));
    expect(
      screen.getByText("Confirm cancelling this active trip?"),
    ).toBeInTheDocument();
    await user.type(
      screen.getByLabelText("Cancellation reason (optional)"),
      "Driver unable to reach pickup",
    );
    await user.click(screen.getByRole("button", { name: "Confirm Cancel" }));
    expect(await screen.findByText("Trip cancelled.")).toBeInTheDocument();
    unmount();

    // Passenger cannot access /driver/trips/:tripId
    clearTokens();
    queryClient.clear();
    setTokenPair("pax-acc", "pax-ref");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/rides")) {
        return makeResponse(config, 200, { total: 0, limit: 10, offset: 0, items: [] });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router: paxRouter } = renderTripPage();
    await waitFor(() => {
      expect(paxRouter.state.location.pathname).toBe("/passenger");
    });
  });

  it("handles 403 unauthorized trip access", async () => {
    setTokenPair("drv-acc", "drv-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/trips/trip-4410")) {
        throw makeHttpError(config, 403, {
          detail: "Not authorized to view this trip.",
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderTripPage();

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Not authorized to view this trip.",
    );
  });

  it("resets cash Idempotency-Key when navigating to a different tripId while mounted", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    const capturedKeysByTrip: Record<string, string[]> = {
      "trip-A": [],
      "trip-B": [],
    };

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/trips/trip-A") && method === "GET") {
        return makeResponse(config, 200, makeTrip({ id: "trip-A", status: "completed" }));
      }
      if (url.endsWith("/trips/trip-B") && method === "GET") {
        return makeResponse(config, 200, makeTrip({ id: "trip-B", status: "completed" }));
      }
      if (url.endsWith("/fare")) {
        return makeResponse(config, 200, {
          id: "fare-1",
          trip_id: url.includes("trip-B") ? "trip-B" : "trip-A",
          ride_type: "standard",
          currency: "INR",
          actual_distance_meters: 4200,
          actual_duration_seconds: 720,
          base_fare_paise: 4000,
          distance_fare_paise: 10000,
          time_fare_paise: 2500,
          platform_fee_paise: 1500,
          total_amount_paise: 18000,
          surge_multiplier: "1.00",
          finalized_at: "2026-12-14T10:05:00Z",
        });
      }
      if (url.endsWith("/payment") && method === "GET") {
        throw makeHttpError(config, 404, { detail: "No payment yet" });
      }
      if (url.endsWith("/payments/cash") && method === "POST") {
        const headers = config.headers as Record<string, string>;
        const key = String(headers["Idempotency-Key"] ?? headers["idempotency-key"]);
        if (url.includes("trip-A")) {
          capturedKeysByTrip["trip-A"].push(key);
          throw makeHttpError(config, 503, { detail: "Temporary cash gateway failure" });
        }
        if (url.includes("trip-B")) {
          capturedKeysByTrip["trip-B"].push(key);
          return makeResponse(config, 201, {
            id: "pay-B",
            trip_id: "trip-B",
            ride_request_id: "ride-84922",
            passenger_id: "usr-pax-1",
            method: "cash",
            provider: "cash",
            status: "captured",
            amount_paise: 18000,
            captured_amount_paise: 18000,
            refunded_amount_paise: 0,
            currency: "INR",
            created_at: "2026-12-14T10:06:00Z",
          });
        }
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const { router } = renderTripPage("/driver/trips/trip-A");

    await user.click(
      await screen.findByRole("button", { name: "Collect Cash Payment" }),
    );
    expect(
      await screen.findByText("Temporary cash gateway failure"),
    ).toBeInTheDocument();
    expect(capturedKeysByTrip["trip-A"]).toHaveLength(1);

    // Retry on trip-A -> reuses the same key
    await user.click(screen.getByRole("button", { name: "Collect Cash Payment" }));
    await waitFor(() => {
      expect(capturedKeysByTrip["trip-A"]).toHaveLength(2);
    });
    expect(capturedKeysByTrip["trip-A"][1]).toBe(capturedKeysByTrip["trip-A"][0]);

    // Navigate to trip-B while DriverActiveTripPage remains mounted
    await act(async () => {
      await router.navigate("/driver/trips/trip-B");
    });
    expect(await screen.findByText("trip-B")).toBeInTheDocument();
    const tripBCashBtn = await screen.findByRole("button", {
      name: "Collect Cash Payment",
    });
    await waitFor(() => {
      expect(tripBCashBtn).toBeEnabled();
    });
    await user.click(tripBCashBtn);

    await waitFor(() => {
      expect(capturedKeysByTrip["trip-B"]).toHaveLength(1);
    });
    expect(capturedKeysByTrip["trip-B"][0]).not.toBe(capturedKeysByTrip["trip-A"][0]);
  });
});
