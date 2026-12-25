import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  AxiosError,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import {
  MemoryRouter,
  Route,
  RouterProvider,
  Routes,
  createMemoryRouter,
} from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient, resetAuthInterceptorState } from "@/api/client";
import { queryClient } from "@/app/queryClient";
import { appRoutes } from "@/app/router";
import { AuthProvider } from "@/auth/AuthContext";
import { clearTokens, setTokenPair } from "@/auth/tokenStorage";
import { CoordinatePickerMap } from "@/components/passenger/CoordinatePickerMap";
import { rideBookingFormSchema } from "@/lib/validation";
import { FindingDriverPage } from "@/pages/passenger/FindingDriverPage";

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

function makeProfile(overrides: Record<string, unknown> = {}) {
  return {
    id: "pax-1001",
    user_id: "usr-90412",
    full_name: "Ananya Sharma",
    phone_number: "+919845012345",
    emergency_contact_name: null,
    emergency_contact_phone: null,
    default_pickup_notes: null,
    created_at: "2026-03-14T10:00:00Z",
    updated_at: "2026-03-15T10:00:00Z",
    ...overrides,
  };
}

function makeRide(overrides: Record<string, unknown> = {}) {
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
    ...overrides,
  };
}

function makeFareQuote(overrides: Record<string, unknown> = {}) {
  return {
    id: "quote-1",
    passenger_id: "usr-90412",
    ride_request_id: null,
    ride_type: "standard",
    currency: "INR",
    distance_source: "haversine",
    estimated_distance_meters: 6800,
    estimated_duration_seconds: 1320,
    base_fare_paise: 5000,
    distance_fare_paise: 13600,
    time_fare_paise: 3300,
    platform_fee_paise: 2600,
    total_amount_paise: 24500,
    surge_multiplier: "1.00",
    expires_at: "2026-12-13T10:10:00Z",
    created_at: "2026-12-13T10:00:00Z",
    ...overrides,
  };
}

function makeDispatch(overrides: Record<string, unknown> = {}) {
  return {
    id: "disp-1",
    ride_request_id: "ride-84922",
    driver_profile_id: null,
    status: "searching",
    candidate_distance: null,
    assigned_at: null,
    cancelled_at: null,
    cancellation_reason: null,
    notes: null,
    created_at: "2026-12-13T10:00:01Z",
    updated_at: "2026-12-13T10:00:01Z",
    ...overrides,
  };
}

function renderRoute(initialEntry: string) {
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

describe("M12.3B Passenger Dashboard, Booking, Fare & Dispatch", () => {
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

  it("validates passenger count capacity per ride type and distinct coordinates", () => {
    const base = {
      pickup_address: "Indiranagar 100ft Rd",
      pickup_latitude: 12.9784,
      pickup_longitude: 77.6408,
      dropoff_address: "MG Road Metro",
      dropoff_latitude: 12.9756,
      dropoff_longitude: 77.6066,
      ride_type: "standard" as const,
      passenger_count: 5,
    };

    expect(rideBookingFormSchema.safeParse(base).success).toBe(false);
    expect(
      rideBookingFormSchema.safeParse({ ...base, ride_type: "xl" }).success
    ).toBe(true);
    expect(
      rideBookingFormSchema.safeParse({
        ...base,
        passenger_count: 7,
        ride_type: "xl",
      }).success
    ).toBe(false);
    expect(
      rideBookingFormSchema.safeParse({
        ...base,
        passenger_count: 1,
        dropoff_latitude: base.pickup_latitude,
        dropoff_longitude: base.pickup_longitude,
      }).success
    ).toBe(false);
  });

  it("renders Passenger Dashboard with active ride, shortcuts, and recent rides", async () => {
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 1 });
      }
      if (url.endsWith("/rides/active")) {
        return makeResponse(config, 200, makeRide());
      }
      if (url.endsWith("/trips/active")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/rides")) {
        const statusParam = (config.params as { status?: string } | undefined)
          ?.status;
        if (statusParam === "requested") {
          return makeResponse(config, 200, {
            items: [makeRide()],
            total: 1,
            limit: 1,
            offset: 0,
          });
        }
        return makeResponse(config, 200, {
          items: [
            makeRide(),
            makeRide({ id: "ride-84710", status: "completed" }),
          ],
          total: 2,
          limit: 5,
          offset: 0,
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderRoute("/passenger");

    expect(
      await screen.findByText("Welcome, Ananya Sharma")
    ).toBeInTheDocument();
    expect(await screen.findByText("Current Ride Status")).toBeInTheDocument();
    expect(screen.getByText("RIDE ride-84922")).toBeInTheDocument();
    expect(screen.getByText("View Dispatch Status")).toBeInTheDocument();
    expect(screen.getByText("Showing 2 of 2")).toBeInTheDocument();
  });

  it("estimates fare in INR, prevents duplicate ride submissions, and navigates to finding page", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let fareCalls = 0;
    let createCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "POST" && url.endsWith("/fares/estimate")) {
        fareCalls += 1;
        const body = JSON.parse(String(config.data)) as { ride_type: string };
        return makeResponse(
          config,
          201,
          makeFareQuote({
            ride_type: body.ride_type,
            total_amount_paise: body.ride_type === "xl" ? 36000 : 24500,
          })
        );
      }
      if (method === "POST" && url.endsWith("/rides")) {
        createCalls += 1;
        await new Promise((r) => setTimeout(r, 30));
        return makeResponse(config, 201, makeRide());
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922")) {
        return makeResponse(config, 200, makeRide());
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922/dispatch")) {
        return makeResponse(config, 200, makeDispatch());
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const { router } = renderRoute("/passenger/book");

    expect(await screen.findByText("₹245.00")).toBeInTheDocument();
    expect(fareCalls).toBe(1);

    // Switch ride type to XL -> triggers new backend fare estimate
    await user.click(screen.getByRole("button", { name: /XL/i }));
    expect(await screen.findByText("₹360.00")).toBeInTheDocument();

    // Rapid double-click on submit should only create 1 ride request
    const submitBtn = screen.getByRole("button", {
      name: "Confirm & Request Ride",
    });
    await Promise.all([user.click(submitBtn), user.click(submitBtn)]);

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        "/passenger/rides/ride-84922/finding"
      );
    });
    expect(createCalls).toBe(1);
  });

  it("handles 409 profile/phone prerequisite error cleanly during booking", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile({ phone_number: null }));
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "POST" && url.endsWith("/fares/estimate")) {
        return makeResponse(config, 201, makeFareQuote());
      }
      if (method === "POST" && url.endsWith("/rides")) {
        throw makeHttpError(config, 409, {
          detail:
            "Passenger profile with a verified phone number is required before booking.",
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderRoute("/passenger/book");

    expect(await screen.findByText("₹245.00")).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "Confirm & Request Ride" })
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Passenger profile with a verified phone number is required before booking."
    );
    expect(screen.getByText(/Go to Passenger Profile/i)).toBeInTheDocument();
  });

  it("initiates dispatch once, handles matched terminal state, and supports ride cancellation", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let initiateCalls = 0;
    let cancelCalls = 0;
    let currentDispatch: ReturnType<typeof makeDispatch> | null = null;
    let currentRide = makeRide();

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922")) {
        return makeResponse(config, 200, currentRide);
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922/dispatch")) {
        if (!currentDispatch) {
          throw makeHttpError(config, 404, { detail: "Dispatch not found." });
        }
        return makeResponse(config, 200, currentDispatch);
      }
      if (method === "GET" && url.endsWith("/trips/rides/ride-84922")) {
        throw makeHttpError(config, 404, { detail: "Trip not found." });
      }
      if (method === "POST" && url.endsWith("/rides/ride-84922/dispatch")) {
        initiateCalls += 1;
        currentDispatch = makeDispatch({
          status: "matched",
          driver_profile_id: "drv-prof-77",
          candidate_distance: 850,
        });
        return makeResponse(config, 200, currentDispatch);
      }
      if (method === "POST" && url.endsWith("/rides/ride-84922/cancel")) {
        cancelCalls += 1;
        currentRide = makeRide({
          status: "cancelled",
          cancellation_reason: "Cancelled by passenger while waiting",
        });
        return makeResponse(config, 200, currentRide);
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderRoute("/passenger/rides/ride-84922/finding");

    expect(
      await screen.findByText("Driver provisionally matched")
    ).toBeInTheDocument();
    expect(screen.getByText(/drv-prof-77/)).toBeInTheDocument();
    expect(initiateCalls).toBe(1);

    await user.click(
      screen.getByRole("button", { name: "Cancel Ride Request" })
    );

    expect(await screen.findByText(/Book Another Ride/i)).toBeInTheDocument();
    expect(cancelCalls).toBe(1);
  });

  it("displays HTTP 409 active-ride conflict error on BookRidePage", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "POST" && url.endsWith("/fares/estimate")) {
        return makeResponse(config, 201, makeFareQuote());
      }
      if (method === "POST" && url.endsWith("/rides")) {
        throw makeHttpError(config, 409, {
          detail: "You already have an active ride request.",
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderRoute("/passenger/book");

    expect(await screen.findByText("₹245.00")).toBeInTheDocument();
    await user.click(
      screen.getByRole("button", { name: "Confirm & Request Ride" })
    );

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "You already have an active ride request."
    );
    expect(
      screen.getByText(/View Active Ride on Dashboard/i)
    ).toBeInTheDocument();
  });

  it("polls dispatch while searching, transitions to no_drivers_found, and stops polling", async () => {
    setTokenPair("pax-acc", "pax-ref");
    let dispatchGetCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922")) {
        return makeResponse(config, 200, makeRide());
      }
      if (method === "GET" && url.endsWith("/rides/ride-84922/dispatch")) {
        dispatchGetCalls += 1;
        if (dispatchGetCalls === 1) {
          return makeResponse(config, 200, makeDispatch({ status: "searching" }));
        }
        return makeResponse(
          config,
          200,
          makeDispatch({
            status: "no_drivers_found",
            notes: "No nearby drivers available.",
          })
        );
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/passenger/rides/ride-84922/finding"]}>
            <Routes>
              <Route
                path="/passenger/rides/:rideId/finding"
                element={<FindingDriverPage pollIntervalMs={30} />}
              />
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    );

    expect(
      await screen.findByText("Searching for nearby eligible drivers...")
    ).toBeInTheDocument();

    expect(await screen.findByText("No drivers found")).toBeInTheDocument();
    const callsAtTerminal = dispatchGetCalls;
    expect(callsAtTerminal).toBeGreaterThanOrEqual(2);

    await new Promise((r) => setTimeout(r, 120));
    expect(dispatchGetCalls).toBe(callsAtTerminal);
  });

  it("stops dispatch polling when ride expires while dispatch was still searching", async () => {
    setTokenPair("pax-acc", "pax-ref");
    let rideCalls = 0;
    let dispatchCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/rides/ride-84922")) {
        rideCalls += 1;
        return makeResponse(
          config,
          200,
          makeRide({ status: rideCalls >= 2 ? "expired" : "requested" })
        );
      }
      if (url.endsWith("/rides/ride-84922/dispatch")) {
        dispatchCalls += 1;
        return makeResponse(config, 200, makeDispatch({ status: "searching" }));
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <MemoryRouter initialEntries={["/passenger/rides/ride-84922/finding"]}>
            <Routes>
              <Route
                path="/passenger/rides/:rideId/finding"
                element={<FindingDriverPage pollIntervalMs={30} />}
              />
            </Routes>
          </MemoryRouter>
        </AuthProvider>
      </QueryClientProvider>
    );

    expect(await screen.findByText(/Book Another Ride/i)).toBeInTheDocument();
    const callsAfterExpired = dispatchCalls;

    await new Promise((r) => setTimeout(r, 120));
    expect(dispatchCalls).toBe(callsAfterExpired);
  });

  it("invokes pickup and dropoff callbacks when CoordinatePickerMap is clicked", async () => {
    const user = userEvent.setup();
    const onSelectPickup = vi.fn();
    const onSelectDropoff = vi.fn();

    render(
      <CoordinatePickerMap
        pickupLat={12.9784}
        pickupLng={77.6408}
        dropoffLat={12.9756}
        dropoffLng={77.6066}
        onSelectPickup={onSelectPickup}
        onSelectDropoff={onSelectDropoff}
      />
    );

    const svg = screen.getByRole("img", {
      name: "Interactive coordinate picker map",
    });
    vi.spyOn(svg, "getBoundingClientRect").mockReturnValue({
      x: 0,
      y: 0,
      left: 0,
      top: 0,
      right: 200,
      bottom: 100,
      width: 200,
      height: 100,
      toJSON: () => ({}),
    });

    fireEvent.click(svg, { clientX: 100, clientY: 50 });
    expect(onSelectDropoff).toHaveBeenCalledTimes(1);
    expect(onSelectDropoff).toHaveBeenCalledWith(12.9716, 77.5946);

    await user.click(screen.getByRole("button", { name: "Pick Pickup" }));
    fireEvent.click(svg, { clientX: 150, clientY: 25 });
    expect(onSelectPickup).toHaveBeenCalledTimes(1);
    expect(onSelectPickup.mock.calls[0][0]).toBeGreaterThan(12.9716);
    expect(onSelectPickup.mock.calls[0][1]).toBeGreaterThan(77.5946);
  });

  it("displays dashboard empty state, supports retry after API error, and shows cancel error alert", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let recentAttempts = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/rides/active")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/trips/active")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/rides")) {
        recentAttempts += 1;
        if (recentAttempts <= 2) {
          throw makeHttpError(config, 500, { detail: "Temporary rides outage." });
        }
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 5,
          offset: 0,
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderRoute("/passenger");

    expect(
      await screen.findByText("You have no active ride requests right now.")
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Temporary rides outage.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText(
        "No ride requests yet. Book your first ride to see it here."
      )
    ).toBeInTheDocument();
  });

  it("displays accessible alert when dashboard ride cancellation fails", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/rides/active")) {
        return makeResponse(config, 200, makeRide());
      }
      if (url.endsWith("/trips/active")) {
        return makeResponse(config, 200, null);
      }
      if (method === "GET" && url.endsWith("/rides")) {
        return makeResponse(config, 200, {
          items: [makeRide()],
          total: 1,
          limit: 5,
          offset: 0,
        });
      }
      if (method === "POST" && url.endsWith("/rides/ride-84922/cancel")) {
        throw makeHttpError(config, 409, {
          detail: "Ride request has expired and cannot be cancelled.",
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderRoute("/passenger");

    await screen.findByText("RIDE ride-84922");
    await user.click(screen.getByRole("button", { name: "Cancel Request" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Ride request has expired and cannot be cancelled."
    );
  });
});
