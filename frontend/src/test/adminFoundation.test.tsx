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
import type { UserRole } from "@/types/common";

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

function makeUser(role: UserRole = "admin") {
  return {
    id: `usr-${role}-1`,
    email:
      role === "admin"
        ? "ops.lead@rideflow.in"
        : role === "driver"
          ? "driver@rideflow.in"
          : "passenger@rideflow.in",
    role,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function renderAdminRoute(initialPath = "/admin") {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialPath],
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

describe("M13.2A Admin Foundation, Dashboard & Profile", () => {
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

  it("enforces admin route protection for unauthenticated, passenger, and driver users", async () => {
    // 1. Unauthenticated -> /admin/login
    const unauth = renderAdminRoute("/admin");
    await waitFor(() => {
      expect(unauth.router.state.location.pathname).toBe("/admin/login");
    });
    unauth.unmount();

    // 2. Passenger -> /passenger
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
      throw new Error(`Unhandled URL: ${url}`);
    };
    const pax = renderAdminRoute("/admin/profile");
    await waitFor(() => {
      expect(pax.router.state.location.pathname).toBe("/passenger");
    });
    pax.unmount();
    clearTokens();
    queryClient.clear();

    // 3. Driver -> /driver
    setTokenPair("drv-acc", "drv-ref");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };
    const drv = renderAdminRoute("/admin");
    await waitFor(() => {
      expect(drv.router.state.location.pathname).toBe("/driver");
    });
  });

  it("renders AdminLayout, dashboard KPIs/monitoring cards, mobile drawer, and sign-out", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    let logoutCalled = false;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 2 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "usr-admin-1",
          role: "admin",
        });
      }
      if (url.endsWith("/admin/analytics/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: { total_passengers: 0, active_passengers: 0, suspended_passengers: 0 },
          drivers: { total_drivers: 0, pending_drivers: 0, approved_drivers: 0, rejected_drivers: 0, suspended_drivers: 0, online_drivers: 0, on_trip_drivers: 0, offline_drivers: 0 },
          vehicles: { total_vehicles: 0, pending_vehicles: 0, verified_vehicles: 0, rejected_vehicles: 0, suspended_vehicles: 0, active_vehicles: 0 },
          rides: { total_rides: 0, requested_rides: 0, completed_rides: 0, cancelled_rides: 0, expired_rides: 0, window_rides: 0 },
          trips: { total_trips: 0, created_trips: 0, accepted_trips: 0, in_progress_trips: 0, completed_trips: 0, cancelled_trips: 0, window_trips: 0, window_completed_trips: 0 },
          dispatches: { total_dispatches: 0, searching_dispatches: 0, matched_dispatches: 0, completed_dispatches: 0, no_drivers_found_dispatches: 0, cancelled_dispatches: 0, expired_dispatches: 0 },
          payments: { total_payments: 0, captured_payments: 0, failed_payments: 0, total_captured_paise: 0, window_captured_paise: 0 },
          refunds: { total_refunds: 0, succeeded_refunds: 0, pending_refunds: 0, failed_refunds: 0, total_refunded_paise: 0 },
          payouts: { total_payouts: 0, pending_payouts: 0, paid_payouts: 0, failed_payouts: 0, pending_payout_paise: 0, paid_payout_paise: 0 },
          reconciliation: { open_discrepancies: 0 },
        });
      }
      if (url.endsWith("/admin/drivers")) {
        return makeResponse(config, 200, {
          items: [],
          total: 14,
          limit: 1,
          offset: 0,
        });
      }
      if (url.endsWith("/admin/vehicles")) {
        return makeResponse(config, 200, {
          items: [],
          total: 9,
          limit: 1,
          offset: 0,
        });
      }
      if (url.endsWith("/admin/payouts/pending")) {
        return makeResponse(config, 200, {
          items: [
            {
              id: "po-1",
              driver_profile_id: "drv-1",
              payout_method_id: "pm-1",
              initiated_by_user_id: "usr-drv-1",
              approved_by_user_id: null,
              provider: "bank_transfer",
              status: "pending",
              amount_paise: 100000,
              currency: "INR",
              gateway_payout_id: null,
              manual_review_required: false,
              approved_at: null,
              paid_at: null,
              failed_at: null,
              reversed_at: null,
              failure_reason: null,
              created_at: "2026-12-15T10:00:00Z",
              updated_at: "2026-12-15T10:00:00Z",
            },
            {
              id: "po-2",
              driver_profile_id: "drv-2",
              payout_method_id: "pm-2",
              initiated_by_user_id: "usr-drv-2",
              approved_by_user_id: null,
              provider: "fake",
              status: "pending",
              amount_paise: 50000,
              currency: "INR",
              gateway_payout_id: null,
              manual_review_required: false,
              approved_at: null,
              paid_at: null,
              failed_at: null,
              reversed_at: null,
              failure_reason: null,
              created_at: "2026-12-15T10:05:00Z",
              updated_at: "2026-12-15T10:05:00Z",
            },
          ],
          total: 2,
          limit: 50,
          offset: 0,
        });
      }
      if (url.endsWith("/admin/reconciliation/discrepancies")) {
        return makeResponse(config, 200, {
          items: [
            {
              id: "disc-1",
              discrepancy_code: "missing_earning",
              severity: "high",
              status: "open",
              entity_type: "payment",
              entity_id: "pay-1",
              dedupe_key: "k1",
              occurrence_count: 1,
              first_detected_run_id: "run-1",
              last_detected_run_id: "run-1",
              expected_amount_paise: 10000,
              actual_amount_paise: 0,
              currency: "INR",
              details_sanitized: {},
              resolved_by_user_id: null,
              resolution_action: null,
              resolution_reason: null,
              resolved_at: null,
              created_at: "2026-12-15T09:00:00Z",
              updated_at: "2026-12-15T09:00:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (url.endsWith("/admin/reconciliation/runs")) {
        return makeResponse(config, 200, {
          items: [
            {
              id: "run-12345678",
              run_type: "manual",
              status: "completed",
              triggered_by_user_id: "usr-admin-1",
              lookback_hours: 24,
              batch_size: 100,
              started_at: "2026-12-15T09:00:00Z",
              completed_at: "2026-12-15T09:01:00Z",
              summary_counts: { matched: 42, discrepancies: 1 },
              error_description: null,
              created_at: "2026-12-15T09:00:00Z",
            },
          ],
          total: 1,
          limit: 5,
          offset: 0,
        });
      }
      if (url.endsWith("/admin/notifications/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          total: 42,
          by_status: { delivered: 40, failed: 2 },
          by_channel: { in_app: 30, email: 12 },
          by_category: { trip: 35, payout: 7 },
        });
      }
      if (url.endsWith("/admin/audit-logs")) {
        return makeResponse(config, 200, {
          items: [
            {
              id: "aud-1",
              admin_user_id: "usr-admin-1",
              target_type: "driver_profile",
              target_user_id: "usr-drv-1",
              target_driver_profile_id: "drv-prof-1234",
              target_vehicle_id: null,
              action: "driver_approved",
              previous_status: "pending",
              new_status: "approved",
              reason: "All license checks passed",
              audit_metadata: null,
              created_at: "2026-12-15T09:30:00Z",
            },
          ],
          total: 1,
          limit: 10,
          offset: 0,
        });
      }
      if (url.endsWith("/auth/logout") && method === "POST") {
        logoutCalled = true;
        return makeResponse(config, 200, { message: "Logged out" });
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    const { router } = renderAdminRoute("/admin");

    expect(await screen.findByText("Operations Overview")).toBeInTheDocument();
    expect(await screen.findByText("14")).toBeInTheDocument();
    expect(await screen.findByText("9")).toBeInTheDocument();
    expect(await screen.findByText("Queued total: ₹1,500.00")).toBeInTheDocument();
    expect(await screen.findByText("Connected")).toBeInTheDocument();
    expect(
      await screen.findByLabelText("Notifications (2 unread)"),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Platform Volume & Financial Summary/i),
    ).toBeInTheDocument();
    expect(await screen.findByText("driver_approved")).toBeInTheDocument();
    expect(screen.getByText("All license checks passed")).toBeInTheDocument();

    // Mobile drawer open and close
    await user.click(screen.getByRole("button", { name: "Open navigation menu" }));
    expect(
      screen.getByRole("navigation", { name: "Mobile admin navigation" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close navigation menu" }));

    // Sign out
    await user.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => {
      expect(logoutCalled).toBe(true);
      expect(router.state.location.pathname).toBe("/admin/login");
    });
  });

  it("renders dashboard empty and error states with retry", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    let shouldFailAudit = true;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "usr-admin-1",
          role: "admin",
        });
      }
      if (url.endsWith("/admin/analytics/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: { total_passengers: 0, active_passengers: 0, suspended_passengers: 0 },
          drivers: { total_drivers: 0, pending_drivers: 0, approved_drivers: 0, rejected_drivers: 0, suspended_drivers: 0, online_drivers: 0, on_trip_drivers: 0, offline_drivers: 0 },
          vehicles: { total_vehicles: 0, pending_vehicles: 0, verified_vehicles: 0, rejected_vehicles: 0, suspended_vehicles: 0, active_vehicles: 0 },
          rides: { total_rides: 0, requested_rides: 0, completed_rides: 0, cancelled_rides: 0, expired_rides: 0, window_rides: 0 },
          trips: { total_trips: 0, created_trips: 0, accepted_trips: 0, in_progress_trips: 0, completed_trips: 0, cancelled_trips: 0, window_trips: 0, window_completed_trips: 0 },
          dispatches: { total_dispatches: 0, searching_dispatches: 0, matched_dispatches: 0, completed_dispatches: 0, no_drivers_found_dispatches: 0, cancelled_dispatches: 0, expired_dispatches: 0 },
          payments: { total_payments: 0, captured_payments: 0, failed_payments: 0, total_captured_paise: 0, window_captured_paise: 0 },
          refunds: { total_refunds: 0, succeeded_refunds: 0, pending_refunds: 0, failed_refunds: 0, total_refunded_paise: 0 },
          payouts: { total_payouts: 0, pending_payouts: 0, paid_payouts: 0, failed_payouts: 0, pending_payout_paise: 0, paid_payout_paise: 0 },
          reconciliation: { open_discrepancies: 0 },
        });
      }
      if (url.endsWith("/admin/drivers") || url.endsWith("/admin/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, limit: 1, offset: 0 });
      }
      if (
        url.endsWith("/admin/payouts/pending") ||
        url.endsWith("/admin/reconciliation/discrepancies") ||
        url.endsWith("/admin/reconciliation/runs")
      ) {
        return makeResponse(config, 200, { items: [], total: 0, limit: 50, offset: 0 });
      }
      if (url.endsWith("/admin/notifications/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          total: 0,
          by_status: {},
          by_channel: {},
          by_category: {},
        });
      }
      if (url.endsWith("/admin/audit-logs")) {
        if (shouldFailAudit) {
          throw makeHttpError(config, 500, { detail: "Audit store unavailable" });
        }
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 10,
          offset: 0,
        });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    renderAdminRoute("/admin");

    expect(
      await screen.findByText("No financial reconciliation runs recorded yet."),
    ).toBeInTheDocument();
    expect(
      screen.getByText(/No notification deliveries recorded in the last 24 hours/i),
    ).toBeInTheDocument();

    expect(
      await screen.findByText("Audit store unavailable", {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    shouldFailAudit = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(
      await screen.findByText("No administrative audit activities recorded yet."),
    ).toBeInTheDocument();
  });

  it("renders AdminProfilePage with read-only identity, unsupported-edit notice, and sign-out", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "usr-admin-1",
          role: "admin",
        });
      }
      if (url.endsWith("/admin/analytics/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: { total_passengers: 0, active_passengers: 0, suspended_passengers: 0 },
          drivers: { total_drivers: 0, pending_drivers: 0, approved_drivers: 0, rejected_drivers: 0, suspended_drivers: 0, online_drivers: 0, on_trip_drivers: 0, offline_drivers: 0 },
          vehicles: { total_vehicles: 0, pending_vehicles: 0, verified_vehicles: 0, rejected_vehicles: 0, suspended_vehicles: 0, active_vehicles: 0 },
          rides: { total_rides: 0, requested_rides: 0, completed_rides: 0, cancelled_rides: 0, expired_rides: 0, window_rides: 0 },
          trips: { total_trips: 0, created_trips: 0, accepted_trips: 0, in_progress_trips: 0, completed_trips: 0, cancelled_trips: 0, window_trips: 0, window_completed_trips: 0 },
          dispatches: { total_dispatches: 0, searching_dispatches: 0, matched_dispatches: 0, completed_dispatches: 0, no_drivers_found_dispatches: 0, cancelled_dispatches: 0, expired_dispatches: 0 },
          payments: { total_payments: 0, captured_payments: 0, failed_payments: 0, total_captured_paise: 0, window_captured_paise: 0 },
          refunds: { total_refunds: 0, succeeded_refunds: 0, pending_refunds: 0, failed_refunds: 0, total_refunded_paise: 0 },
          payouts: { total_payouts: 0, pending_payouts: 0, paid_payouts: 0, failed_payouts: 0, pending_payout_paise: 0, paid_payout_paise: 0 },
          reconciliation: { open_discrepancies: 0 },
        });
      }
      if (url.endsWith("/auth/logout")) {
        return makeResponse(config, 200, { message: "Logged out" });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    const { router } = renderAdminRoute("/admin/profile");

    expect(await screen.findByText("Administrator Identity")).toBeInTheDocument();
    expect(screen.getAllByText("ops.lead@rideflow.in").length).toBeGreaterThan(0);
    expect(screen.getAllByText("role=admin").length).toBeGreaterThan(0);
    expect(await screen.findByText("Verified (ok)")).toBeInTheDocument();
    expect(
      screen.getByText(/PATCH \/api\/v1\/users\/me/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Sign Out of Console" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/admin/login");
    });
  });
});
