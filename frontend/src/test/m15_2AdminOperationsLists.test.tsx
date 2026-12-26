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

const originalAdapter = apiClient.defaults.adapter;

const RIDE_1_UUID = "11111111-1111-4111-8111-111111111111";
const RIDE_2_UUID = "22222222-2222-4222-8222-222222222222";
const TRIP_1_UUID = "33333333-3333-4333-8333-333333333333";
const DISPATCH_1_UUID = "44444444-4444-4444-8444-444444444444";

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

function makeAdminUser() {
  return {
    id: "usr-admin-1",
    email: "admin@rideflow.example",
    full_name: "Admin User",
    role: "admin",
    is_active: true,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    email_verified_at: "2026-12-01T00:00:00Z",
  };
}

function renderAdminRoute(initialPath: string) {
  setTokenPair("admin-access-token", "admin-refresh-token");
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialPath],
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("M15.2 Global Admin Operations Lists", () => {
  beforeEach(() => {
    queryClient.clear();
    resetAuthInterceptorState();
    clearTokens();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    queryClient.clear();
    resetAuthInterceptorState();
    clearTokens();
  });

  it("renders global Rides List and Trips List with filters, pagination, and Direct Lookup handoff on /admin/rides", async () => {
    const requestedCalls: Array<{ url: string; params: Record<string, unknown> }> = [];
    let failRides = false;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      requestedCalls.push({
        url,
        params: (config.params ?? {}) as Record<string, unknown>,
      });

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeAdminUser());
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "usr-admin-1",
          role: "admin",
        });
      }
      if (url === "/admin/rides") {
        if (failRides) {
          throw makeHttpError(config, 422, { detail: "Temporary rides error" });
        }
        const params = (config.params ?? {}) as Record<string, unknown>;
        if (params.status === "cancelled") {
          return makeResponse(config, 200, {
            items: [],
            total: 0,
            limit: 20,
            offset: 0,
          });
        }
        return makeResponse(config, 200, {
          items: [
            {
              id: RIDE_1_UUID,
              passenger_id: "usr-p-1",
              passenger_display_name: "Aarav Rao",
              pickup_address: "MG Road Gate",
              dropoff_address: "Indiranagar 100ft",
              ride_type: "standard",
              passenger_count: 1,
              status: "completed",
              requested_at: "2026-12-25T10:00:00Z",
              expires_at: "2026-12-25T10:15:00Z",
              created_at: "2026-12-25T10:00:00Z",
              trip_id: TRIP_1_UUID,
              dispatch_id: DISPATCH_1_UUID,
            },
          ],
          total: 25,
          limit: 20,
          offset: Number(params.offset ?? 0),
        });
      }
      if (url === "/admin/trips") {
        return makeResponse(config, 200, {
          items: [
            {
              id: TRIP_1_UUID,
              ride_request_id: RIDE_1_UUID,
              dispatch_id: DISPATCH_1_UUID,
              passenger_id: "usr-p-1",
              driver_profile_id: "drv-p-1",
              passenger_display_name: "Aarav Rao",
              driver_display_name: "Vikram Singh",
              pickup_address: "MG Road Gate",
              dropoff_address: "Indiranagar 100ft",
              status: "completed",
              total_amount_paise: 17200,
              accepted_at: "2026-12-25T10:01:00Z",
              started_at: "2026-12-25T10:04:00Z",
              completed_at: "2026-12-25T10:25:00Z",
              cancelled_at: null,
              created_at: "2026-12-25T10:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (url === `/trips/${TRIP_1_UUID}`) {
        return makeResponse(config, 200, {
          id: TRIP_1_UUID,
          ride_request_id: RIDE_1_UUID,
          dispatch_id: DISPATCH_1_UUID,
          passenger_id: "usr-p-1",
          driver_profile_id: "drv-p-1",
          status: "completed",
          accepted_at: "2026-12-25T10:01:00Z",
          started_at: "2026-12-25T10:04:00Z",
          completed_at: "2026-12-25T10:25:00Z",
          cancelled_at: null,
          cancellation_reason: null,
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:25:00Z",
        });
      }
      if (url === `/trips/${TRIP_1_UUID}/fare`) {
        return makeResponse(config, 200, {
          id: "fare-1",
          trip_id: TRIP_1_UUID,
          ride_type: "standard",
          currency: "INR",
          actual_distance_meters: 4500,
          actual_duration_seconds: 1260,
          base_fare_paise: 5000,
          distance_fare_paise: 9000,
          time_fare_paise: 2200,
          platform_fee_paise: 1000,
          total_amount_paise: 17200,
          surge_multiplier: "1.00",
          finalized_at: "2026-12-25T10:25:00Z",
        });
      }
      return makeResponse(config, 200, {});
    };

    const user = userEvent.setup();
    renderAdminRoute("/admin/rides");

    // Default tab is Rides List
    expect(await screen.findByText("All Ride Requests")).toBeInTheDocument();
    expect(await screen.findByText("Aarav Rao")).toBeInTheDocument();
    expect(screen.getByText("MG Road Gate")).toBeInTheDocument();
    expect(screen.getByText("Showing 1–1 of 25")).toBeInTheDocument();

    // Pagination Next -> offset=20
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(
        requestedCalls.some(
          (c) => c.url === "/admin/rides" && c.params.offset === 20,
        ),
      ).toBe(true);
    });

    // Empty state via status filter
    await user.selectOptions(
      screen.getByLabelText("Filter rides by status"),
      "cancelled",
    );
    expect(
      await screen.findByText("No ride requests found for the selected filters."),
    ).toBeInTheDocument();

    // Error + Retry state
    failRides = true;
    await user.selectOptions(
      screen.getByLabelText("Filter rides by status"),
      "completed",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Temporary rides error",
    );
    failRides = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Aarav Rao")).toBeInTheDocument();

    // Switch to Trips List tab
    await user.click(screen.getByRole("button", { name: "Trips List" }));
    expect(await screen.findByText("All Trips")).toBeInTheDocument();
    expect(await screen.findByText("Vikram Singh")).toBeInTheDocument();
    expect(screen.getByText(/₹172\.00/)).toBeInTheDocument();

    // Click Inspect -> hands off to Direct Lookup tab
    await user.click(screen.getByRole("button", { name: "Inspect" }));
    expect(await screen.findByText("Trip Details")).toBeInTheDocument();
    expect(await screen.findByText("Trip Fare Breakdown")).toBeInTheDocument();
  });

  it("renders read-only Dispatch Queue with UUID filter validation and Direct Lookup handoff on /admin/dispatch", async () => {
    const requestedCalls: Array<{ url: string; params: Record<string, unknown> }> = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      requestedCalls.push({
        url,
        params: (config.params ?? {}) as Record<string, unknown>,
      });

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeAdminUser());
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "usr-admin-1",
          role: "admin",
        });
      }
      if (url === "/admin/dispatches") {
        const params = (config.params ?? {}) as Record<string, unknown>;
        if (params.status === "expired") {
          return makeResponse(config, 200, {
            items: [],
            total: 0,
            limit: 20,
            offset: 0,
          });
        }
        return makeResponse(config, 200, {
          items: [
            {
              id: DISPATCH_1_UUID,
              ride_request_id: RIDE_2_UUID,
              driver_profile_id: "drv-p-1",
              driver_display_name: "Vikram Singh",
              status: "searching",
              candidate_distance: 1.4,
              attempt_count: 2,
              latest_attempt_number: 2,
              assigned_at: "2026-12-25T10:00:10Z",
              offer_expires_at: "2026-12-25T10:00:40Z",
              cancelled_at: null,
              created_at: "2026-12-25T10:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (url === `/dispatch/${DISPATCH_1_UUID}`) {
        return makeResponse(config, 200, {
          id: DISPATCH_1_UUID,
          ride_request_id: RIDE_2_UUID,
          driver_profile_id: "drv-p-1",
          status: "searching",
          candidate_distance: 1.4,
          assigned_at: "2026-12-25T10:00:10Z",
          cancelled_at: null,
          cancellation_reason: null,
          notes: null,
          created_at: "2026-12-25T10:00:00Z",
          updated_at: "2026-12-25T10:00:10Z",
        });
      }
      return makeResponse(config, 200, {});
    };

    const user = userEvent.setup();
    renderAdminRoute("/admin/dispatch");

    expect(
      await screen.findByText("Read-Only Dispatch Queue"),
    ).toBeInTheDocument();
    expect(await screen.findByText("Vikram Singh")).toBeInTheDocument();
    expect(screen.getByText("2 (#2)")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /reassign|cancel|retry/i }),
    ).not.toBeInTheDocument();

    // Invalid Ride Request UUID filter shows alert
    await user.type(
      screen.getByLabelText("Filter dispatches by Ride Request UUID"),
      "bad-uuid",
    );
    await user.click(screen.getByRole("button", { name: "Filter" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Enter a valid Ride Request UUID.",
    );

    // Valid Ride Request UUID filter triggers backend query
    await user.clear(
      screen.getByLabelText("Filter dispatches by Ride Request UUID"),
    );
    await user.type(
      screen.getByLabelText("Filter dispatches by Ride Request UUID"),
      RIDE_2_UUID,
    );
    await user.click(screen.getByRole("button", { name: "Filter" }));
    await waitFor(() => {
      expect(
        requestedCalls.some(
          (c) =>
            c.url === "/admin/dispatches" &&
            c.params.ride_request_id === RIDE_2_UUID,
        ),
      ).toBe(true);
    });

    // Empty state via status filter
    await user.selectOptions(
      screen.getByLabelText("Filter dispatches by status"),
      "expired",
    );
    expect(
      await screen.findByText("No dispatch records found for the selected filters."),
    ).toBeInTheDocument();

    // Reset status filter and Inspect -> Direct Lookup
    await user.selectOptions(
      screen.getByLabelText("Filter dispatches by status"),
      "",
    );
    await user.click(await screen.findByRole("button", { name: "Inspect" }));
    expect(await screen.findByText("Dispatch Details")).toBeInTheDocument();
  });
});
