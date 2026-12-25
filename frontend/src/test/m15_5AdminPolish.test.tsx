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

const VALID_USER_UUID = "99999999-9999-4999-8999-999999999999";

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

describe("M15.5 Admin Frontend Polish & Governance UX", () => {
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

  it("validates Target User UUID client-side without calling backend on invalid UUID while preserving date filters and Financial tab (F-M15-01)", async () => {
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
              target_user_id: VALID_USER_UUID,
              target_driver_profile_id: null,
              target_vehicle_id: null,
              action: "passenger_suspended",
              previous_status: "active",
              new_status: "suspended",
              reason: "Policy violation",
              audit_metadata: null,
              created_at: "2026-12-25T10:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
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
              reason: "Approved",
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
    const initialCallsCount = requestedCalls.filter(
      (c) => c.url === "/admin/audit-logs",
    ).length;

    // Invalid UUID shows inline alert and does NOT issue API call
    const targetInput = screen.getByLabelText("Target User UUID Filter");
    await user.type(targetInput, "not-a-uuid");
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Enter a valid UUID for Target User ID.",
    );
    expect(
      requestedCalls.filter((c) => c.url === "/admin/audit-logs").length,
    ).toBe(initialCallsCount);

    // Clearing filter restores list without error
    await user.clear(targetInput);
    await waitFor(() => {
      expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    // Valid UUID + date filters work together
    await user.type(targetInput, VALID_USER_UUID);
    await user.type(screen.getByLabelText("Admin Audit From Date"), "2026-12-01");
    await user.type(screen.getByLabelText("Admin Audit To Date"), "2026-12-25");

    await waitFor(() => {
      expect(
        requestedCalls.some(
          (c) =>
            c.url === "/admin/audit-logs" &&
            c.params.target_user_id === VALID_USER_UUID &&
            c.params.created_from === "2026-12-01T00:00:00Z" &&
            c.params.created_to === "2026-12-25T23:59:59.999Z",
        ),
      ).toBe(true);
    });

    // Financial & Notification Audit tab remains functional
    await user.click(
      screen.getByRole("button", { name: "Financial & Notification Audit" }),
    );
    expect(await screen.findByText("approve_payout")).toBeInTheDocument();
  });

  it("renders four driver summary KPI cards and keeps driver directory functional when analytics fails and retries (F-M15-02)", async () => {
    let failAnalytics = true;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";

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
          throw makeHttpError(config, 404, { detail: "Analytics KPI error" });
        }
        return makeResponse(config, 200, {
          lookback_hours: 24,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: { total_passengers: 10, active_passengers: 10, suspended_passengers: 0 },
          drivers: {
            total_drivers: 45,
            pending_drivers: 7,
            approved_drivers: 35,
            rejected_drivers: 1,
            suspended_drivers: 2,
            online_drivers: 19,
            on_trip_drivers: 6,
            offline_drivers: 20,
          },
          vehicles: { total_vehicles: 40, pending_vehicles: 2, verified_vehicles: 38, rejected_vehicles: 0, suspended_vehicles: 0, active_vehicles: 40 },
          rides: { total_rides: 0, requested_rides: 0, completed_rides: 0, cancelled_rides: 0, expired_rides: 0, window_rides: 0 },
          trips: { total_trips: 0, created_trips: 0, accepted_trips: 0, in_progress_trips: 0, completed_trips: 0, cancelled_trips: 0, window_trips: 0, window_completed_trips: 0 },
          dispatches: { total_dispatches: 0, searching_dispatches: 0, matched_dispatches: 0, completed_dispatches: 0, no_drivers_found_dispatches: 0, cancelled_dispatches: 0, expired_dispatches: 0 },
          payments: { total_payments: 0, captured_payments: 0, failed_payments: 0, total_captured_paise: 0, window_captured_paise: 0 },
          refunds: { total_refunds: 0, succeeded_refunds: 0, pending_refunds: 0, failed_refunds: 0, total_refunded_paise: 0 },
          payouts: { total_payouts: 0, pending_payouts: 0, paid_payouts: 0, failed_payouts: 0, pending_payout_paise: 0, paid_payout_paise: 0 },
          reconciliation: { open_discrepancies: 0 },
        });
      }
      if (url === "/admin/drivers") {
        return makeResponse(config, 200, {
          items: [
            {
              driver_profile_id: "drv-1",
              user_id: "usr-d-1",
              email: "vikram@rideflow.in",
              user_is_active: true,
              full_name: "Vikram Driver",
              phone_number: "+919999999999",
              city: "Bengaluru",
              onboarding_status: "completed",
              approval_status: "approved",
              availability_status: "online",
              submitted_at: "2026-12-01T10:00:00Z",
              reviewed_at: "2026-12-02T10:00:00Z",
              created_at: "2026-12-01T09:00:00Z",
              updated_at: "2026-12-02T10:00:00Z",
              vehicle_count: 1,
              verified_vehicle_count: 1,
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
    renderAdminRoute("/admin/drivers");

    // Driver directory loads even though analytics KPIs failed
    expect(await screen.findByText("Vikram Driver")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Analytics KPI error",
    );

    // Retry KPIs -> renders all 4 summary cards
    failAnalytics = false;
    await user.click(screen.getByRole("button", { name: "Retry KPIs" }));

    expect(await screen.findByText("Total Drivers")).toBeInTheDocument();
    expect(screen.getByText("45")).toBeInTheDocument();
    expect(screen.getByText("Pending Drivers")).toBeInTheDocument();
    expect(screen.getByText("7")).toBeInTheDocument();
    expect(screen.getByText("Online Drivers")).toBeInTheDocument();
    expect(screen.getByText("19")).toBeInTheDocument();
    expect(screen.getByText("On Trip Drivers")).toBeInTheDocument();
    expect(screen.getByText("6")).toBeInTheDocument();
  });
});
