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
import type { DispatchRead, DriverProfileRead, DriverTripRead } from "@/types/driver";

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
    id: "usr-drv-1",
    email: "arjun.nair@rideflow.in",
    role: "driver" as const,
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
    availability_status: "offline",
    submitted_at: "2026-02-01T10:00:00Z",
    rejection_reason: null,
    suspension_reason: null,
    reviewed_at: "2026-02-02T10:00:00Z",
    created_at: "2026-01-15T10:00:00Z",
    updated_at: "2026-02-02T10:00:00Z",
  };
}

function makeDispatch(overrides: Partial<DispatchRead> = {}): DispatchRead {
  return {
    id: "dsp-5019",
    ride_request_id: "ride-84922",
    driver_profile_id: "drv-prof-1",
    status: "matched",
    candidate_distance: 1450,
    assigned_at: "2026-12-14T10:00:00Z",
    cancelled_at: null,
    cancellation_reason: null,
    notes: null,
    created_at: "2026-12-14T10:00:00Z",
    updated_at: "2026-12-14T10:00:00Z",
    ...overrides,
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

function renderDriverDashboard() {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: ["/driver"],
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

describe("M12.4C Incoming Driver Ride Offers", () => {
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
  });

  it("discovers offers from /drivers/me/offers, renders route/fare/countdown, and accepts atomically", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let offersGetCalls = 0;
    const sequence: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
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
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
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
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 1 });
      }
      if (url.endsWith("/drivers/me/offers") && method === "GET") {
        offersGetCalls += 1;
        return makeResponse(config, 200, {
          total: 1,
          items: [
            makeDispatch({
              pickup_address: "Indiranagar 100ft Rd",
              dropoff_address: "MG Road Metro",
              passenger_name: "Ananya S.",
              ride_type: "standard",
              estimated_fare_paise: 24500,
              estimated_distance_meters: 1450,
              offer_expires_at: new Date(Date.now() + 25_000).toISOString(),
            }),
          ],
        });
      }
      if (url.endsWith("/dispatch/dsp-5019/accept") && method === "POST") {
        sequence.push("atomic-accept");
        return makeResponse(config, 200, makeTrip({ status: "accepted" }));
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const { router } = renderDriverDashboard();

    expect(await screen.findByText("Dispatch dsp-5019")).toBeInTheDocument();
    expect(screen.getByText(/Indiranagar 100ft Rd/i)).toBeInTheDocument();
    expect(screen.getByText("₹245.00")).toBeInTheDocument();
    expect(offersGetCalls).toBe(1);

    await user.click(screen.getByRole("button", { name: "Accept Offer" }));

    await waitFor(() => {
      expect(sequence).toEqual(["atomic-accept"]);
      expect(router.state.location.pathname).toBe("/driver/trips/trip-4410");
    });
  });

  it("disables accept for expired offers, handles 409 conflicts, and declines via POST /dispatch/{id}/decline", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let acceptCalls = 0;
    let declineCalls = 0;
    let offersList = [
      makeDispatch({
        id: "dsp-expired",
        offer_expires_at: new Date(Date.now() - 5_000).toISOString(),
      }),
      makeDispatch({
        id: "dsp-5019",
        offer_expires_at: new Date(Date.now() + 25_000).toISOString(),
      }),
    ];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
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
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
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
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 2 });
      }
      if (url.endsWith("/drivers/me/offers") && method === "GET") {
        return makeResponse(config, 200, {
          total: offersList.length,
          items: offersList,
        });
      }
      if (url.endsWith("/dispatch/dsp-expired/decline") && method === "POST") {
        declineCalls += 1;
        offersList = offersList.filter((o) => o.id !== "dsp-expired");
        return makeResponse(config, 200, {
          dispatch_id: "dsp-expired",
          ride_request_id: "ride-84922",
          outcome: "declined",
          reassignment_status: "expired",
        });
      }
      if (url.endsWith("/dispatch/dsp-5019/accept") && method === "POST") {
        acceptCalls += 1;
        throw makeHttpError(config, 409, {
          detail: "Offer already claimed by another driver.",
        });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderDriverDashboard();

    expect(await screen.findByText("Dispatch dsp-expired")).toBeInTheDocument();
    expect(await screen.findByText("Dispatch dsp-5019")).toBeInTheDocument();

    const acceptButtons = screen.getAllByRole("button", { name: "Accept Offer" });
    expect(acceptButtons[0]).toBeDisabled(); // expired
    expect(acceptButtons[1]).toBeEnabled(); // active

    const declineButtons = screen.getAllByRole("button", {
      name: "Decline Offer",
    });
    await user.click(declineButtons[0]);
    await waitFor(() => {
      expect(declineCalls).toBe(1);
      expect(screen.queryByText("Dispatch dsp-expired")).not.toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "Accept Offer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Offer already claimed by another driver.",
    );
    expect(acceptCalls).toBe(1);
  });
});
