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
import type { NotificationRead } from "@/types/passenger";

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

function makeOfferNotification(
  id: string,
  dispatchId: string,
  eventType = "dispatch.offer_created",
): NotificationRead {
  return {
    id,
    recipient_user_id: "usr-drv-1",
    recipient_role: "driver",
    event_type: eventType,
    category: "dispatch",
    priority: "high",
    is_mandatory: false,
    title: "New ride offer",
    body: "You have a new dispatch offer.",
    data: { dispatch_id: dispatchId, ride_id: "ride-84922" },
    source_entity_type: "ride_dispatch",
    source_entity_id: dispatchId,
    read_at: null,
    archived_at: null,
    expires_at: null,
    created_at: "2026-12-14T10:00:00Z",
    updated_at: "2026-12-14T10:00:00Z",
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

  it("discovers unique offers from notifications, shows unavailable route/fare notice, and accepts via two-step sequence", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let dispatchGetCalls = 0;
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
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 1 });
      }
      if (url.endsWith("/notifications")) {
        // Duplicate notification for same dsp-5019 + a cancelled dsp-9999
        return makeResponse(config, 200, {
          total: 3,
          unread_count: 1,
          limit: 20,
          offset: 0,
          items: [
            makeOfferNotification("n-1", "dsp-5019"),
            makeOfferNotification("n-2", "dsp-5019"),
            makeOfferNotification("n-3", "dsp-9999", "dispatch.offer_created"),
            makeOfferNotification("n-4", "dsp-9999", "dispatch.cancelled"),
          ],
        });
      }
      if (url.endsWith("/dispatch/dsp-5019") && method === "GET") {
        dispatchGetCalls += 1;
        return makeResponse(config, 200, makeDispatch());
      }
      if (url.endsWith("/trips/from-dispatch/dsp-5019") && method === "POST") {
        sequence.push("from-dispatch");
        return makeResponse(config, 200, makeTrip({ status: "created" }));
      }
      if (url.endsWith("/trips/trip-4410/accept") && method === "POST") {
        sequence.push("accept");
        return makeResponse(config, 200, makeTrip({ status: "accepted" }));
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const { router } = renderDriverDashboard();

    expect(await screen.findByText("Dispatch dsp-5019")).toBeInTheDocument();
    expect(screen.getByText("1.45 km")).toBeInTheDocument();
    expect(screen.getByText("Unavailable (not in dispatch API)")).toBeInTheDocument();
    expect(screen.queryByText("Dispatch dsp-9999")).not.toBeInTheDocument();
    expect(dispatchGetCalls).toBe(1);

    await user.click(screen.getByRole("button", { name: "Accept Offer" }));

    await waitFor(() => {
      expect(sequence).toEqual(["from-dispatch", "accept"]);
      expect(router.state.location.pathname).toBe("/driver/trips/trip-4410");
    });
  });

  it("disables accept for expired offers, handles 409 conflicts, recovers from partial accept failure, and dismisses locally", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let fromDispatchCalls = 0;
    let acceptCalls = 0;
    let acceptOutcome: "fail_500" | "conflict_409" | "ok" = "fail_500";
    let callsOtherThanGet: string[] = [];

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
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 2 });
      }
      if (url.endsWith("/notifications")) {
        return makeResponse(config, 200, {
          total: 2,
          unread_count: 2,
          limit: 20,
          offset: 0,
          items: [
            makeOfferNotification("n-exp", "dsp-expired"),
            makeOfferNotification("n-live", "dsp-5019"),
          ],
        });
      }
      if (url.endsWith("/dispatch/dsp-expired")) {
        return makeResponse(
          config,
          200,
          makeDispatch({ id: "dsp-expired", status: "expired" }),
        );
      }
      if (url.endsWith("/dispatch/dsp-5019")) {
        return makeResponse(config, 200, makeDispatch({ id: "dsp-5019" }));
      }
      if (url.endsWith("/trips/from-dispatch/dsp-5019") && method === "POST") {
        fromDispatchCalls += 1;
        callsOtherThanGet.push("from-dispatch");
        return makeResponse(config, 200, makeTrip({ status: "created" }));
      }
      if (url.endsWith("/trips/trip-4410/accept") && method === "POST") {
        acceptCalls += 1;
        callsOtherThanGet.push("accept");
        if (acceptOutcome === "fail_500") {
          throw makeHttpError(config, 500, { detail: "Temporary accept error" });
        }
        if (acceptOutcome === "conflict_409") {
          throw makeHttpError(config, 409, {
            detail: "Offer already claimed by another driver.",
          });
        }
        return makeResponse(config, 200, makeTrip({ status: "accepted" }));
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
    expect(acceptButtons[1]).toBeEnabled(); // matched

    // Local-only dismiss removes expired card without any backend decline call
    const dismissButtons = screen.getAllByRole("button", {
      name: "Dismiss (Local Only)",
    });
    await user.click(dismissButtons[0]);
    expect(screen.queryByText("Dispatch dsp-expired")).not.toBeInTheDocument();
    expect(callsOtherThanGet).toEqual([]);

    // Partial failure: from-dispatch succeeds, accept fails 500
    await user.click(screen.getByRole("button", { name: "Accept Offer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Temporary accept error",
    );
    expect(fromDispatchCalls).toBe(1);
    expect(acceptCalls).toBe(1);

    // Retry reuses createdTripId without re-calling from-dispatch; 409 conflict handled
    acceptOutcome = "conflict_409";
    await user.click(screen.getByRole("button", { name: "Accept Offer" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Offer already claimed by another driver.",
    );
    expect(fromDispatchCalls).toBe(1);
    expect(acceptCalls).toBe(2);
  });
});
