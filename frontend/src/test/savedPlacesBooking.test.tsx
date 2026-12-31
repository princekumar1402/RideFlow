import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
import type { SavedPlaceRead } from "@/types/passenger";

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

function makeProfile() {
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
  };
}

function makeSavedPlace(overrides: Partial<SavedPlaceRead> = {}): SavedPlaceRead {
  return {
    id: "sp-home",
    user_id: "usr-90412",
    place_type: "home",
    label: "Home",
    address: "12th Main, HAL 2nd Stage, Bengaluru",
    landmark: "Near Park",
    latitude: 12.9712,
    longitude: 77.6389,
    created_at: "2026-12-31T10:00:00Z",
    updated_at: "2026-12-31T10:00:00Z",
    ...overrides,
  };
}

function makeFareQuote() {
  return {
    id: "quote-m20-3",
    passenger_id: "usr-90412",
    ride_request_id: null,
    ride_type: "standard",
    currency: "INR",
    distance_source: "haversine",
    estimated_distance_meters: 9400,
    estimated_duration_seconds: 1680,
    base_fare_paise: 5000,
    distance_fare_paise: 18800,
    time_fare_paise: 4200,
    platform_fee_paise: 3000,
    total_amount_paise: 31000,
    surge_multiplier: "1.00",
    expires_at: "2099-12-31T10:10:00Z",
    created_at: "2026-12-31T10:00:00Z",
  };
}

function renderBookRoute() {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: ["/passenger/book"],
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>
  );
}

describe("M20.3 Passenger Saved Places Booking Integration", () => {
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

  it("populates pickup/dropoff from saved places, syncs map, allows switching to manual/presets, and submits ride", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    let savedPlaces: SavedPlaceRead[] = [
      makeSavedPlace(),
      makeSavedPlace({
        id: "sp-work",
        place_type: "work",
        label: "Office",
        address: "ITPL Main Rd, Whitefield, Bengaluru",
        latitude: 12.985,
        longitude: 77.7366,
      }),
      makeSavedPlace({
        id: "sp-gym",
        place_type: "custom",
        label: "Gym",
        address: "Koramangala 4th Block, Bengaluru",
        latitude: 12.9352,
        longitude: 77.6245,
      }),
    ];
    let createdRidePayload: Record<string, unknown> | null = null;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "GET" && url === "/users/me/saved-places") {
        return makeResponse(config, 200, {
          items: savedPlaces,
          total: savedPlaces.length,
          limit: 50,
          offset: 0,
        });
      }
      if (method === "POST" && url.endsWith("/fares/estimate")) {
        return makeResponse(config, 201, makeFareQuote());
      }
      if (method === "POST" && url.endsWith("/rides")) {
        createdRidePayload = JSON.parse(String(config.data)) as Record<
          string,
          unknown
        >;
        return makeResponse(config, 201, {
          id: "ride-m20-3",
          passenger_id: "usr-90412",
          ...createdRidePayload,
          status: "requested",
          requested_at: "2026-12-31T10:00:00Z",
          expires_at: "2026-12-31T10:15:00Z",
          cancelled_at: null,
          cancellation_reason: null,
          expired_at: null,
          created_at: "2026-12-31T10:00:00Z",
          updated_at: "2026-12-31T10:00:00Z",
        });
      }
      if (method === "GET" && url.endsWith("/rides/ride-m20-3")) {
        return makeResponse(config, 200, {
          id: "ride-m20-3",
          passenger_id: "usr-90412",
          pickup_address: "12th Main, HAL 2nd Stage, Bengaluru",
          pickup_latitude: 12.9712,
          pickup_longitude: 77.6389,
          dropoff_address: "Koramangala 4th Block, Bengaluru",
          dropoff_latitude: 12.9352,
          dropoff_longitude: 77.6245,
          ride_type: "standard",
          passenger_count: 1,
          status: "requested",
          requested_at: "2026-12-31T10:00:00Z",
          expires_at: "2026-12-31T10:15:00Z",
          cancelled_at: null,
          cancellation_reason: null,
          expired_at: null,
          created_at: "2026-12-31T10:00:00Z",
          updated_at: "2026-12-31T10:00:00Z",
        });
      }
      if (method === "GET" && url.endsWith("/rides/ride-m20-3/dispatch")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (method === "POST" && url.endsWith("/rides/ride-m20-3/dispatch")) {
        return makeResponse(config, 200, {
          id: "disp-m20-3",
          ride_request_id: "ride-m20-3",
          driver_profile_id: null,
          status: "searching",
          candidate_distance: null,
          assigned_at: null,
          cancelled_at: null,
          cancellation_reason: null,
          notes: null,
          created_at: "2026-12-31T10:00:01Z",
          updated_at: "2026-12-31T10:00:01Z",
        });
      }
      if (method === "GET" && url.endsWith("/trips/rides/ride-m20-3")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderBookRoute();

    const pickupSelect = (await screen.findByLabelText(
      "Saved pickup place"
    )) as HTMLSelectElement;
    const dropoffSelect = screen.getByLabelText(
      "Saved destination place"
    ) as HTMLSelectElement;

    await waitFor(() => {
      expect(pickupSelect.disabled).toBe(false);
    });

    // Select Home as pickup
    await user.selectOptions(pickupSelect, "sp-home");
    expect(screen.getByLabelText("Pickup address")).toHaveValue(
      "12th Main, HAL 2nd Stage, Bengaluru"
    );
    expect(screen.getByLabelText("Pickup latitude")).toHaveValue(12.9712);
    expect(screen.getByLabelText("Pickup longitude")).toHaveValue(77.6389);
    // Map legend reflects pickup coordinates
    expect(screen.getByText("12.9712, 77.6389")).toBeInTheDocument();

    // Select Office as drop-off, then switch to Gym
    await user.selectOptions(dropoffSelect, "sp-work");
    expect(screen.getByLabelText("Destination address")).toHaveValue(
      "ITPL Main Rd, Whitefield, Bengaluru"
    );
    expect(screen.getByText("12.9850, 77.7366")).toBeInTheDocument();

    await user.selectOptions(dropoffSelect, "sp-gym");
    expect(screen.getByLabelText("Destination address")).toHaveValue(
      "Koramangala 4th Block, Bengaluru"
    );
    expect(screen.getByLabelText("Destination latitude")).toHaveValue(12.9352);
    expect(screen.getByLabelText("Destination longitude")).toHaveValue(77.6245);
    expect(screen.getByText("12.9352, 77.6245")).toBeInTheDocument();

    // Background refetch deleting selected place clears selection ID without overwriting form fields
    savedPlaces = savedPlaces.filter((p) => p.id !== "sp-gym");
    await queryClient.invalidateQueries({
      queryKey: ["passenger", "saved-places"],
    });
    await waitFor(() => {
      expect(dropoffSelect.value).toBe("");
    });
    expect(screen.getByLabelText("Destination address")).toHaveValue(
      "Koramangala 4th Block, Bengaluru"
    );

    // Map click updates destination coordinates and keeps manual mode
    const fallbackMap = screen.getByLabelText("Interactive coordinate picker map");
    fallbackMap.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 400,
        height: 256,
        right: 400,
        bottom: 256,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      }) as DOMRect;
    fireEvent.click(fallbackMap, { clientX: 120, clientY: 80 });
    expect(
      (screen.getByLabelText("Destination latitude") as HTMLInputElement).value
    ).not.toBe("12.9352");

    // Bengaluru preset still works as fallback
    await user.click(
      screen.getByRole("button", { name: "Kempegowda Intl Airport" })
    );
    expect(screen.getByLabelText("Destination address")).toHaveValue(
      "Kempegowda International Airport, Bengaluru"
    );

    // Submit with current pickup (Home) + Airport preset
    await user.click(
      screen.getByRole("button", { name: "Confirm & Request Ride" })
    );
    await waitFor(() => {
      expect(createdRidePayload).not.toBeNull();
    });
    expect(createdRidePayload).toMatchObject({
      pickup_address: "12th Main, HAL 2nd Stage, Bengaluru",
      pickup_latitude: 12.9712,
      pickup_longitude: 77.6389,
      dropoff_address: "Kempegowda International Airport, Bengaluru",
    });
  });

  it("handles loading, empty saved places, and saved places API error without breaking booking", async () => {
    setTokenPair("pax-acc", "pax-ref");
    let mode: "empty" | "error" = "empty";
    let releaseGate = () => {};
    const loadingGate = new Promise<void>((resolve) => {
      releaseGate = resolve;
    });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "GET" && url === "/users/me/saved-places") {
        await loadingGate;
        if (mode === "error") {
          throw makeHttpError(config, 500, { detail: "Service unavailable" });
        }
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 50,
          offset: 0,
        });
      }
      if (method === "POST" && url.endsWith("/fares/estimate")) {
        return makeResponse(config, 201, makeFareQuote());
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderBookRoute();

    const loadingOptions = await screen.findAllByText(
      "Loading saved places..."
    );
    expect(loadingOptions.length).toBeGreaterThanOrEqual(1);

    releaseGate();

    expect(await screen.findByText(/No saved places yet\./i)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Manage saved places" })
    ).toHaveAttribute("href", "/passenger/saved-places");

    // Simulate API error on refetch — booking form & presets remain functional
    mode = "error";
    await queryClient.invalidateQueries({
      queryKey: ["passenger", "saved-places"],
    });
    expect(
      await screen.findByText(
        /Saved places could not be loaded\. You can still enter addresses manually or use presets\./i,
        {},
        { timeout: 4000 }
      )
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Confirm & Request Ride" })
    ).toBeEnabled();
  });
});
