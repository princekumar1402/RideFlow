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

const TARGET_USER_UUID = "99999999-9999-4999-8999-999999999999";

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

describe("M15.3 Admin Platform Analytics & General Audit Enhancements", () => {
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

  it("renders Platform Volume & Financial Summary with lookback selector, INR formatting, and error retry on /admin", async () => {
    const requestedCalls: Array<{ url: string; params: Record<string, unknown> }> = [];
    let failAnalytics = false;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const params = (config.params ?? {}) as Record<string, unknown>;
      requestedCalls.push({ url, params });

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
      if (url === "/admin/analytics/summary") {
        if (failAnalytics) {
          throw makeHttpError(config, 404, { detail: "Analytics unavailable" });
        }
        const hours = Number(params.lookback_hours ?? 24);
        return makeResponse(config, 200, {
          lookback_hours: hours,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: {
            total_passengers: 120,
            active_passengers: 115,
            suspended_passengers: 5,
          },
          drivers: {
            total_drivers: 45,
            pending_drivers: 3,
            approved_drivers: 40,
            rejected_drivers: 1,
            suspended_drivers: 1,
            online_drivers: 18,
            on_trip_drivers: 6,
            offline_drivers: 21,
          },
          vehicles: {
            total_vehicles: 42,
            pending_vehicles: 2,
            verified_vehicles: 38,
            rejected_vehicles: 1,
            suspended_vehicles: 1,
            active_vehicles: 40,
          },
          rides: {
            total_rides: 310,
            requested_rides: 4,
            completed_rides: 280,
            cancelled_rides: 20,
            expired_rides: 6,
            window_rides: hours === 168 ? 95 : 14,
          },
          trips: {
            total_trips: 285,
            created_trips: 1,
            accepted_trips: 2,
            in_progress_trips: 2,
            completed_trips: 270,
            cancelled_trips: 10,
            window_trips: hours === 168 ? 90 : 12,
            window_completed_trips: hours === 168 ? 88 : 11,
          },
          dispatches: {
            total_dispatches: 300,
            searching_dispatches: 3,
            matched_dispatches: 4,
            completed_dispatches: 275,
            no_drivers_found_dispatches: 10,
            cancelled_dispatches: 5,
            expired_dispatches: 3,
          },
          payments: {
            total_payments: 270,
            captured_payments: 265,
            failed_payments: 5,
            total_captured_paise: 1250000,
            window_captured_paise: hours === 168 ? 350000 : 45000,
          },
          refunds: {
            total_refunds: 8,
            succeeded_refunds: 7,
            pending_refunds: 1,
            failed_refunds: 0,
            total_refunded_paise: 25000,
          },
          payouts: {
            total_payouts: 20,
            pending_payouts: 2,
            paid_payouts: 18,
            failed_payouts: 0,
            pending_payout_paise: 80000,
            paid_payout_paise: 900000,
          },
          reconciliation: { open_discrepancies: 1 },
        });
      }
      if (url === "/admin/drivers" || url === "/admin/vehicles") {
        return makeResponse(config, 200, { items: [], total: 2, limit: 1, offset: 0 });
      }
      if (url === "/admin/payouts/pending" || url === "/admin/reconciliation/runs" || url === "/admin/reconciliation/discrepancies") {
        return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
      }
      if (url === "/admin/notifications/summary") {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          total_deliveries: 10,
          by_status: { sent: 10, failed: 0, pending: 0, uncertain: 0 },
          by_channel: { email: 10 },
        });
      }
      if (url === "/admin/audit-logs") {
        return makeResponse(config, 200, { items: [], total: 0, limit: 10, offset: 0 });
      }
      return makeResponse(config, 200, {});
    };

    const user = userEvent.setup();
    renderAdminRoute("/admin");

    expect(
      await screen.findByText("Platform Volume & Financial Summary"),
    ).toBeInTheDocument();
    expect(await screen.findByText("120")).toBeInTheDocument();
    expect(screen.getByText(/115 active · 5 suspended/)).toBeInTheDocument();
    expect(screen.getByText(/₹12,500\.00/)).toBeInTheDocument();
    expect(screen.getByText(/Window: 14 rides · 11 completed trips/)).toBeInTheDocument();
    expect(
      screen.queryByText("Live Ride, Trip & Passenger Volume Metrics Unavailable"),
    ).not.toBeInTheDocument();

    // Switch lookback to 7d (168h)
    await user.selectOptions(
      screen.getByLabelText("Analytics lookback window"),
      "168",
    );
    expect(
      await screen.findByText(/Window: 95 rides · 88 completed trips/),
    ).toBeInTheDocument();

    // Error + Retry state on 30d (720h)
    failAnalytics = true;
    await user.selectOptions(
      screen.getByLabelText("Analytics lookback window"),
      "720",
    );
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Analytics unavailable",
    );
    failAnalytics = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("120")).toBeInTheDocument();
  });

  it("supports date-range, target_user_id, and passenger_user filters on General Audit tab without breaking Financial tab", async () => {
    const requestedCalls: Array<{ url: string; params: Record<string, unknown> }> = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const params = (config.params ?? {}) as Record<string, unknown>;
      requestedCalls.push({ url, params });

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
      if (url === "/admin/audit-logs") {
        return makeResponse(config, 200, {
          items: [
            {
              id: "aud-1",
              admin_user_id: "usr-admin-1",
              target_type: "passenger_user",
              target_user_id: TARGET_USER_UUID,
              target_driver_profile_id: null,
              target_vehicle_id: null,
              action: "passenger_suspended",
              previous_status: "active",
              new_status: "suspended",
              reason: "Abuse report",
              audit_metadata: null,
              created_at: "2026-12-25T10:00:00Z",
            },
          ],
          total: 25,
          limit: 20,
          offset: Number(params.offset ?? 0),
        });
      }
      if (url === "/admin/reconciliation/audit-logs") {
        return makeResponse(config, 200, {
          items: [
            {
              id: "fin-aud-1",
              admin_user_id: "usr-admin-1",
              action: "approve_payout",
              entity_type: "driver_payout",
              entity_id: "po-1",
              idempotency_key: "idem-1",
              reason: "Batch approved",
              before_state: null,
              after_state: null,
              created_at: "2026-12-25T11:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      return makeResponse(config, 200, {});
    };

    const user = userEvent.setup();
    renderAdminRoute("/admin/audit-logs");

    expect(await screen.findByText("passenger_suspended")).toBeInTheDocument();

    // Filter by target_type=passenger_user, target_user_id, and valid date range
    await user.selectOptions(
      screen.getByLabelText("Target Type Filter"),
      "passenger_user",
    );
    await user.type(
      screen.getByLabelText("Target User UUID Filter"),
      TARGET_USER_UUID,
    );
    await user.type(screen.getByLabelText("Admin Audit From Date"), "2026-12-01");
    await user.type(screen.getByLabelText("Admin Audit To Date"), "2026-12-25");

    await waitFor(() => {
      expect(
        requestedCalls.some(
          (c) =>
            c.url === "/admin/audit-logs" &&
            c.params.target_type === "passenger_user" &&
            c.params.target_user_id === TARGET_USER_UUID &&
            c.params.created_from === "2026-12-01T00:00:00Z" &&
            c.params.created_to === "2026-12-25T23:59:59.999Z",
        ),
      ).toBe(true);
    });

    // Pagination Next -> offset=20
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(
        requestedCalls.some(
          (c) => c.url === "/admin/audit-logs" && c.params.offset === 20,
        ),
      ).toBe(true);
    });

    // Inverted date range shows client-side alert
    await user.clear(screen.getByLabelText("Admin Audit From Date"));
    await user.type(screen.getByLabelText("Admin Audit From Date"), "2026-12-30");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "From date must be less than or equal to To date.",
    );

    // Switch to Financial & Notification Audit tab -> remains functional
    await user.click(
      screen.getByRole("button", { name: "Financial & Notification Audit" }),
    );
    expect(await screen.findByText("approve_payout")).toBeInTheDocument();
  });
});
