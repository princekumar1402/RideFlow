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
import type { DispatchRead as DriverDispatchRead, DriverProfileRead, DriverTripRead } from "@/types/driver";
import type {
  DispatchRead,
  FareQuoteRead,
  PassengerProfileRead,
  RideRequestRead,
  TripRead,
} from "@/types/passenger";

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

function makePassengerUser() {
  return {
    id: "usr-pax-1",
    email: "ananya@rideflow.in",
    role: "passenger" as const,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeDriverUser() {
  return {
    id: "usr-drv-1",
    email: "arjun@rideflow.in",
    role: "driver" as const,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makePassengerProfile(): PassengerProfileRead {
  return {
    id: "pax-prof-1",
    user_id: "usr-pax-1",
    full_name: "Ananya Sharma",
    phone_number: "+919876543210",
    emergency_contact_name: null,
    emergency_contact_phone: null,
    default_pickup_notes: "Near Metro Gate",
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

function makeFareQuote(): FareQuoteRead {
  return {
    id: "quote-14c5",
    passenger_id: "usr-pax-1",
    ride_request_id: null,
    ride_type: "standard",
    currency: "INR",
    distance_source: "haversine",
    estimated_distance_meters: 5200,
    estimated_duration_seconds: 900,
    base_fare_paise: 4000,
    distance_fare_paise: 15000,
    time_fare_paise: 3000,
    platform_fee_paise: 2500,
    total_amount_paise: 24500,
    surge_multiplier: "1.00",
    expires_at: new Date(Date.now() + 600_000).toISOString(),
    created_at: new Date().toISOString(),
  };
}

function makeRide(overrides: Partial<RideRequestRead> = {}): RideRequestRead {
  return {
    id: "ride-14c5",
    passenger_id: "usr-pax-1",
    pickup_address: "Indiranagar 100ft Rd",
    pickup_latitude: 12.9784,
    pickup_longitude: 77.6408,
    dropoff_address: "MG Road Metro",
    dropoff_latitude: 12.9756,
    dropoff_longitude: 77.6066,
    ride_type: "standard",
    passenger_count: 1,
    fare_quote_id: "quote-14c5",
    status: "requested",
    requested_at: "2026-12-24T10:00:00Z",
    expires_at: "2026-12-24T10:15:00Z",
    cancelled_at: null,
    cancellation_reason: null,
    expired_at: null,
    created_at: "2026-12-24T10:00:00Z",
    updated_at: "2026-12-24T10:00:00Z",
    ...overrides,
  };
}

function makeHydratedTrip(overrides: Partial<TripRead> = {}): TripRead {
  return {
    id: "trip-14c5",
    ride_request_id: "ride-14c5",
    dispatch_id: "dsp-14c5",
    passenger_id: "usr-pax-1",
    driver_profile_id: "drv-prof-1",
    status: "accepted",
    accepted_at: "2026-12-24T10:01:00Z",
    started_at: null,
    completed_at: null,
    cancelled_at: null,
    cancellation_reason: null,
    pickup_address: "Indiranagar 100ft Rd",
    dropoff_address: "MG Road Metro",
    ride_type: "standard",
    passenger_count: 1,
    driver_name: "Arjun Nair",
    vehicle_make: "Toyota",
    vehicle_model: "Etios",
    vehicle_color: "Silver",
    vehicle_license_plate: "KA-01-AB-1234",
    vehicle_type: "sedan",
    passenger_name: "Ananya Sharma",
    estimated_fare_paise: 24500,
    final_fare_paise: null,
    created_at: "2026-12-24T10:00:55Z",
    updated_at: "2026-12-24T10:01:00Z",
    ...overrides,
  };
}

function renderAppRoute(initialEntry: string) {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialEntry],
  });
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return { ...utils, router };
}

describe("M14C.5 Dispatch Lifecycle Frontend Integration", () => {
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

  it("links fare_quote_id on POST /rides and renders hydrated FindingDriver + ActiveTripTracking ETA", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let capturedCreatePayload: Record<string, unknown> | null = null;

    const dispatchRead: DispatchRead = {
      id: "dsp-14c5",
      ride_request_id: "ride-14c5",
      driver_profile_id: "drv-prof-1",
      status: "searching",
      candidate_distance: 900,
      assigned_at: "2026-12-24T10:00:10Z",
      cancelled_at: null,
      cancellation_reason: null,
      notes: null,
      attempt_count: 2,
      offer_expires_at: new Date(Date.now() + 25_000).toISOString(),
      estimated_fare_paise: 24500,
      created_at: "2026-12-24T10:00:05Z",
      updated_at: "2026-12-24T10:00:10Z",
    };

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makePassengerUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makePassengerProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/rides/active")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/trips/active")) {
        return makeResponse(config, 200, makeHydratedTrip());
      }
      if (method === "POST" && url.endsWith("/fares/estimate")) {
        return makeResponse(config, 201, makeFareQuote());
      }
      if (method === "POST" && url.endsWith("/rides")) {
        capturedCreatePayload = JSON.parse(String(config.data)) as Record<
          string,
          unknown
        >;
        return makeResponse(config, 201, makeRide());
      }
      if (method === "GET" && url.endsWith("/rides/ride-14c5")) {
        return makeResponse(config, 200, makeRide());
      }
      if (method === "GET" && url.endsWith("/rides/ride-14c5/dispatch")) {
        return makeResponse(config, 200, dispatchRead);
      }
      if (method === "GET" && url.endsWith("/trips/trip-14c5")) {
        return makeResponse(config, 200, makeHydratedTrip());
      }
      if (method === "GET" && url.endsWith("/trips/trip-14c5/driver-location")) {
        return makeResponse(config, 200, {
          trip_id: "trip-14c5",
          driver_profile_id: "drv-prof-1",
          latitude: 12.977,
          longitude: 77.63,
          accuracy_meters: 5,
          speed_mps: 8,
          heading_deg: 90,
          recorded_at: "2026-12-24T10:02:00Z",
          updated_at: "2026-12-24T10:02:00Z",
          freshness_status: "live",
          source: "redis",
          realtime_available: true,
          eta_seconds: 240,
          remaining_distance_meters: 1800,
        });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const bookView = renderAppRoute("/passenger/book");
    expect(await screen.findByText("₹245.00")).toBeInTheDocument();

    // Active Trip nav link should be dynamically enabled from /trips/active
    const activeTripNav = screen.getByRole("link", { name: "Active Trip" });
    expect(activeTripNav).toHaveAttribute("href", "/passenger/trips/trip-14c5");

    await user.click(screen.getByRole("button", { name: "Confirm & Request Ride" }));

    await waitFor(() => {
      expect(capturedCreatePayload?.fare_quote_id).toBe("quote-14c5");
      expect(bookView.router.state.location.pathname).toBe(
        "/passenger/rides/ride-14c5/finding",
      );
    });
    expect(await screen.findByText(/Dispatch attempt: 2/i)).toBeInTheDocument();
    expect(screen.getByText(/Estimated fare: ₹245\.00/i)).toBeInTheDocument();

    bookView.unmount();
    queryClient.clear();

    renderAppRoute("/passenger/trips/trip-14c5");
    expect(await screen.findByText("Arjun Nair")).toBeInTheDocument();
    expect(screen.getByText(/Silver Toyota Etios \(KA-01-AB-1234\)/i)).toBeInTheDocument();
    expect(screen.getByText("4 min")).toBeInTheDocument();
    expect(screen.getByText("1.8 km")).toBeInTheDocument();
  });

  it("supports driver active-trip banner, hydrated trip details, and paginated /drivers/me/trips status filtering", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");
    const requestedStatuses: Array<string | undefined> = [];

    const activeDriverTrip: DriverTripRead = {
      ...makeHydratedTrip(),
      status: "in_progress",
      started_at: "2026-12-24T10:03:00Z",
    };

    const offer: DriverDispatchRead = {
      id: "dsp-live-1",
      ride_request_id: "ride-14c5",
      driver_profile_id: "drv-prof-1",
      status: "matched",
      candidate_distance: 650,
      assigned_at: "2026-12-24T10:00:00Z",
      cancelled_at: null,
      cancellation_reason: null,
      notes: null,
      offer_expires_at: new Date(Date.now() + 28_000).toISOString(),
      pickup_address: "Koramangala 4th Block",
      dropoff_address: "HSR Layout",
      passenger_name: "Rohan K.",
      ride_type: "standard",
      estimated_fare_paise: 18500,
      estimated_distance_meters: 4100,
      created_at: "2026-12-24T10:00:00Z",
      updated_at: "2026-12-24T10:00:00Z",
    };

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeDriverUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/availability")) {
        return makeResponse(config, 200, {
          availability_status: "online",
          approval_status: "approved",
          onboarding_status: "completed",
          can_go_online: true,
          blockers: [],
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
          driver_profile_id: "drv-prof-1",
          currency: "INR",
          lifetime_earned_paise: 0,
          pending_earnings_paise: 0,
          available_balance_paise: 0,
          reserved_payout_paise: 0,
          settled_payout_paise: 0,
          deficit_paise: 0,
        });
      }
      if (url.endsWith("/drivers/me/active-trip")) {
        return makeResponse(config, 200, activeDriverTrip);
      }
      if (url.endsWith("/drivers/me/offers")) {
        return makeResponse(config, 200, { items: [offer], total: 1 });
      }
      if (url.includes("/drivers/me/trips")) {
        const status = (config.params as { status?: string } | undefined)?.status;
        requestedStatuses.push(status);
        return makeResponse(config, 200, {
          items: [activeDriverTrip],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const dashView = renderAppRoute("/driver");
    expect(await screen.findByText("Active Trip in Progress")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open Active Trip" })).toHaveAttribute(
      "href",
      "/driver/trips/trip-14c5",
    );
    expect(await screen.findByText(/Koramangala 4th Block/i)).toBeInTheDocument();
    expect(screen.getByText(/Expires in \d+s/i)).toBeInTheDocument();
    dashView.unmount();
    queryClient.clear();

    renderAppRoute("/driver/trips");
    expect(
      await screen.findByText(/Indiranagar 100ft Rd → MG Road Metro/i),
    ).toBeInTheDocument();
    await user.selectOptions(
      screen.getByLabelText("Filter trips by status"),
      "completed",
    );
    await waitFor(() => {
      expect(requestedStatuses).toContain("completed");
    });
  });

  it("clears TanStack Query cache on login to prevent cross-account data leaks", async () => {
    const user = userEvent.setup();
    queryClient.setQueryData(["passenger", "profile"], { full_name: "Stale User" });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/login")) {
        return makeResponse(config, 200, {
          access_token: "drv-acc",
          refresh_token: "drv-ref",
          token_type: "bearer",
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeDriverUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/availability")) {
        return makeResponse(config, 200, {
          availability_status: "offline",
          approval_status: "approved",
          onboarding_status: "completed",
          can_go_online: true,
          blockers: [],
        });
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-prof-1",
          currency: "INR",
          lifetime_earned_paise: 0,
          pending_earnings_paise: 0,
          available_balance_paise: 0,
          reserved_payout_paise: 0,
          settled_payout_paise: 0,
          deficit_paise: 0,
        });
      }
      if (url.endsWith("/drivers/me/active-trip")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/drivers/me/offers")) {
        return makeResponse(config, 200, { items: [], total: 0 });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderAppRoute("/login");
    await user.type(screen.getByLabelText(/email/i), "arjun@rideflow.in");
    await user.type(screen.getByPlaceholderText("Enter your password"), "StrongPass123!");
    await user.click(screen.getByRole("button", { name: /sign in/i }));

    await waitFor(() => {
      expect(queryClient.getQueryData(["passenger", "profile"])).toBeUndefined();
    });
  });

  it("preserves ETA and remaining distance across WebSocket location_update frames", async () => {
    setTokenPair("pax-acc", "pax-ref");

    class MockWebSocket {
      static instances: MockWebSocket[] = [];
      onopen: (() => void) | null = null;
      onmessage: ((ev: { data: string }) => void) | null = null;
      onclose: ((ev: { code: number }) => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(public url: string) {
        MockWebSocket.instances.push(this);
        queueMicrotask(() => {
          this.onopen?.();
        });
      }
      send(_data: string) {}
      close() {}
    }

    const originalWs = globalThis.WebSocket;
    (globalThis as unknown as { WebSocket: typeof WebSocket }).WebSocket =
      MockWebSocket as unknown as typeof WebSocket;

    try {
      apiClient.defaults.adapter = async (config) => {
        const url = config.url ?? "";
        if (url.endsWith("/users/me")) {
          return makeResponse(config, 200, makePassengerUser());
        }
        if (url.endsWith("/users/me/passenger-profile")) {
          return makeResponse(config, 200, makePassengerProfile());
        }
        if (url.endsWith("/notifications/unread-count")) {
          return makeResponse(config, 200, { unread_count: 0 });
        }
        if (url.endsWith("/rides/active")) {
          return makeResponse(config, 200, null);
        }
        if (url.endsWith("/trips/active")) {
          return makeResponse(config, 200, makeHydratedTrip());
        }
        if (url.endsWith("/trips/trip-14c5")) {
          return makeResponse(config, 200, makeHydratedTrip());
        }
        if (url.endsWith("/trips/trip-14c5/driver-location")) {
          return makeResponse(config, 200, {
            trip_id: "trip-14c5",
            driver_profile_id: "drv-prof-1",
            latitude: 12.977,
            longitude: 77.63,
            accuracy_meters: 5,
            speed_mps: 8,
            heading_deg: 90,
            recorded_at: "2026-12-24T10:02:00Z",
            updated_at: "2026-12-24T10:02:00Z",
            freshness_status: "live",
            source: "redis",
            realtime_available: true,
            eta_seconds: 300,
            remaining_distance_meters: 2500,
          });
        }
        if (url.endsWith("/ws/tickets")) {
          return makeResponse(config, 200, {
            ticket: "ws-ticket-1",
            expires_in: 60,
            purpose: "trip_tracking",
            trip_id: "trip-14c5",
          });
        }
        throw new Error(`Unexpected call: ${url}`);
      };

      renderAppRoute("/passenger/trips/trip-14c5");
      expect(await screen.findByText("5 min")).toBeInTheDocument();
      expect(screen.getByText("2.5 km")).toBeInTheDocument();

      await waitFor(() => {
        expect(MockWebSocket.instances.length).toBeGreaterThan(0);
      });
      const ws = MockWebSocket.instances[MockWebSocket.instances.length - 1];

      // 1) location_update carrying updated eta_seconds and remaining_distance_meters
      ws.onmessage?.({
        data: JSON.stringify({
          type: "location_update",
          trip_id: "trip-14c5",
          driver_profile_id: "drv-prof-1",
          latitude: 12.9765,
          longitude: 77.625,
          accuracy_meters: 5,
          speed_mps: 9,
          heading_deg: 90,
          recorded_at: "2026-12-24T10:03:00Z",
          updated_at: "2026-12-24T10:03:00Z",
          freshness_status: "live",
          eta_seconds: 180,
          remaining_distance_meters: 1400,
        }),
      });

      expect(await screen.findByText("3 min")).toBeInTheDocument();
      expect(screen.getByText("1.4 km")).toBeInTheDocument();

      // 2) location_update omitting ETA fields preserves previous valid ETA & distance
      ws.onmessage?.({
        data: JSON.stringify({
          type: "location_update",
          trip_id: "trip-14c5",
          driver_profile_id: "drv-prof-1",
          latitude: 12.976,
          longitude: 77.62,
          accuracy_meters: 5,
          speed_mps: 9,
          heading_deg: 90,
          recorded_at: "2026-12-24T10:04:00Z",
          updated_at: "2026-12-24T10:04:00Z",
          freshness_status: "live",
        }),
      });

      expect(await screen.findByText("3 min")).toBeInTheDocument();
      expect(screen.getByText("1.4 km")).toBeInTheDocument();
    } finally {
      (globalThis as unknown as { WebSocket: typeof WebSocket }).WebSocket =
        originalWs;
    }
  });
});
