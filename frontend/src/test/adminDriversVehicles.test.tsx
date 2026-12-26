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
import type {
  AdminDriverDetail,
  AdminDriverSummary,
  AdminVehicleDetail,
  AdminVehicleSummary,
} from "@/types/admin";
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
    email: role === "admin" ? "ops.lead@rideflow.in" : "user@rideflow.in",
    role,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeDriverSummary(
  idx: number,
  overrides: Partial<AdminDriverSummary> = {},
): AdminDriverSummary {
  return {
    id: `drv-${idx}`,
    user_id: `usr-drv-${idx}`,
    email: `driver${idx}@rideflow.in`,
    user_is_active: true,
    full_name: `Driver ${idx}`,
    phone_number: `+91980000000${idx}`,
    city: "Bengaluru",
    service_area: "Central",
    license_country: "IN",
    license_expiry_date: "2030-12-31",
    onboarding_status: "submitted",
    approval_status: "pending",
    availability_status: "offline",
    submitted_at: "2026-12-10T10:00:00Z",
    reviewed_at: null,
    reviewed_by_admin_id: null,
    rejection_reason: null,
    suspension_reason: null,
    created_at: "2026-12-10T09:00:00Z",
    updated_at: "2026-12-10T10:00:00Z",
    ...overrides,
  };
}

function makeDriverDetail(
  overrides: Partial<AdminDriverDetail> = {},
): AdminDriverDetail {
  return {
    ...makeDriverSummary(1, { full_name: "Arjun Nair" }),
    license_number: "KA01-2020-0012345",
    license_state: "KA",
    vehicles: [
      {
        id: "veh-1",
        make: "Maruti",
        model: "Ertiga",
        year: 2023,
        color: "Silver",
        vehicle_type: "suv",
        registration_number: "KA03AB4412",
        vin: "MA3EWB22S00123456",
        seating_capacity: 6,
        is_primary: true,
        is_active: true,
        verification_status: "pending",
        rejection_reason: null,
        suspension_reason: null,
        reviewed_at: null,
        is_eligible_for_dispatch: false,
        created_at: "2026-12-10T09:30:00Z",
        updated_at: "2026-12-10T09:30:00Z",
      },
    ],
    ...overrides,
  };
}

function makeVehicleSummary(
  idx: number,
  overrides: Partial<AdminVehicleSummary> = {},
): AdminVehicleSummary {
  return {
    id: `veh-${idx}`,
    driver_profile_id: `drv-${idx}`,
    make: "Toyota",
    model: `Camry ${idx}`,
    year: 2024,
    color: "White",
    vehicle_type: "sedan",
    registration_number: `KA01AB100${idx}`,
    vin: null,
    seating_capacity: 4,
    is_primary: true,
    is_active: true,
    verification_status: "pending",
    rejection_reason: null,
    suspension_reason: null,
    reviewed_at: null,
    reviewed_by_admin_id: null,
    is_eligible_for_dispatch: false,
    created_at: "2026-12-10T09:30:00Z",
    updated_at: "2026-12-10T09:30:00Z",
    ...overrides,
  };
}

function makeVehicleDetail(
  overrides: Partial<AdminVehicleDetail> = {},
): AdminVehicleDetail {
  return {
    ...makeVehicleSummary(1, { make: "Maruti", model: "Ertiga" }),
    driver: {
      driver_profile_id: "drv-1",
      user_id: "usr-drv-1",
      email: "arjun@rideflow.in",
      user_is_active: true,
      full_name: "Arjun Nair",
      city: "Bengaluru",
      onboarding_status: "completed",
      approval_status: "approved",
      availability_status: "offline",
    },
    ...overrides,
  };
}

function renderAdminRoute(initialPath: string) {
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

describe("M13.2B Admin Driver & Vehicle Management", () => {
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

  it("renders driver list, supports search/filter/pagination, empty state, and error retry", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    let shouldFailDrivers = true;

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
        return makeResponse(config, 200, { status: "ok", user_id: "usr-admin-1", role: "admin" });
      }
      if (url.endsWith("/admin/analytics/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: { total_passengers: 0, active_passengers: 0, suspended_passengers: 0 },
          drivers: {
            total_drivers: 21,
            pending_drivers: 5,
            approved_drivers: 15,
            rejected_drivers: 1,
            suspended_drivers: 0,
            online_drivers: 8,
            on_trip_drivers: 3,
            offline_drivers: 10,
          },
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
        if (shouldFailDrivers) {
          throw makeHttpError(config, 500, { detail: "Driver queue error" });
        }
        const params = (config.params ?? {}) as {
          q?: string;
          approval_status?: string;
          offset?: number;
        };
        if (params.q === "notfound") {
          return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
        }
        if ((params.offset ?? 0) >= 20) {
          return makeResponse(config, 200, {
            items: [makeDriverSummary(21, { full_name: "Driver Page 2" })],
            total: 21,
            limit: 20,
            offset: 20,
          });
        }
        return makeResponse(config, 200, {
          items: Array.from({ length: 20 }, (_, i) => makeDriverSummary(i + 1)),
          total: 21,
          limit: 20,
          offset: 0,
        });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    renderAdminRoute("/admin/drivers");

    expect(
      await screen.findByText("Driver queue error", {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    shouldFailDrivers = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Driver 1")).toBeInTheDocument();
    expect(screen.getByText("Total matching: 21")).toBeInTheDocument();

    // Pagination
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(await screen.findByText("Driver Page 2")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /previous/i }));
    expect(await screen.findByText("Driver 1")).toBeInTheDocument();

    // Empty filter state + Clear Filters
    await user.type(screen.getByLabelText("Search (Name, Email, Phone)"), "notfound");
    expect(await screen.findByText("No drivers match your filters")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Clear Filters" }));
    expect(await screen.findByText("Driver 1")).toBeInTheDocument();
  });

  it("renders driver detail with unsupported document notice and executes reject validation and approve flow", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    let currentDriver = makeDriverDetail();

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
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
        return makeResponse(config, 200, { status: "ok", user_id: "usr-admin-1", role: "admin" });
      }
      if (url.endsWith("/admin/analytics/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: { total_passengers: 0, active_passengers: 0, suspended_passengers: 0 },
          drivers: {
            total_drivers: 21,
            pending_drivers: 5,
            approved_drivers: 15,
            rejected_drivers: 1,
            suspended_drivers: 0,
            online_drivers: 8,
            on_trip_drivers: 3,
            offline_drivers: 10,
          },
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
      if (url.endsWith("/admin/drivers/drv-1") && method === "GET") {
        return makeResponse(config, 200, currentDriver);
      }
      if (url.endsWith("/admin/drivers/drv-1/documents") && method === "GET") {
        return makeResponse(config, 200, { items: [], total: 0 });
      }
      if (url.endsWith("/admin/drivers/drv-1/approve") && method === "POST") {
        currentDriver = makeDriverDetail({
          approval_status: "approved",
          onboarding_status: "completed",
        });
        return makeResponse(config, 200, currentDriver);
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderAdminRoute("/admin/drivers/drv-1");

    expect(await screen.findByText("Arjun Nair")).toBeInTheDocument();
    expect(screen.getByText("KA01-2020-0012345")).toBeInTheDocument();
    expect(
      screen.getByText(/KYC Documents \(Independent Review\)/i),
    ).toBeInTheDocument();

    // Reject validation (< 5 chars)
    await user.click(screen.getByRole("button", { name: "Reject Driver" }));
    await user.type(screen.getByLabelText("Reason (required)"), "bad");
    await user.click(screen.getByRole("button", { name: "Confirm reject" }));
    expect(
      await screen.findByText("Reason must be at least 5 characters."),
    ).toBeInTheDocument();

    // Approve driver
    await user.click(screen.getByRole("button", { name: "Approve Driver" }));
    await user.click(screen.getByRole("button", { name: "Confirm approve" }));
    expect(
      await screen.findByText(/Driver profile approved and logged to AdminAuditLog/i),
    ).toBeInTheDocument();
  });

  it("renders vehicle list, filters, and vehicle verification detail with reason validation", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    let currentVehicle = makeVehicleDetail();

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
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
        return makeResponse(config, 200, { status: "ok", user_id: "usr-admin-1", role: "admin" });
      }
      if (url.endsWith("/admin/analytics/summary")) {
        return makeResponse(config, 200, {
          lookback_hours: 24,
          generated_at: "2026-12-25T18:00:00Z",
          passengers: { total_passengers: 0, active_passengers: 0, suspended_passengers: 0 },
          drivers: {
            total_drivers: 21,
            pending_drivers: 5,
            approved_drivers: 15,
            rejected_drivers: 1,
            suspended_drivers: 0,
            online_drivers: 8,
            on_trip_drivers: 3,
            offline_drivers: 10,
          },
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
      if (url.endsWith("/admin/vehicles") && method === "GET") {
        const params = (config.params ?? {}) as { verification_status?: string };
        if (params.verification_status === "rejected") {
          return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
        }
        return makeResponse(config, 200, {
          items: [makeVehicleSummary(1)],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith("/admin/vehicles/veh-1") && method === "GET") {
        return makeResponse(config, 200, currentVehicle);
      }
      if (url.endsWith("/admin/vehicles/veh-1/documents") && method === "GET") {
        return makeResponse(config, 200, { items: [], total: 0 });
      }
      if (url.endsWith("/admin/vehicles/veh-1/verify") && method === "POST") {
        currentVehicle = makeVehicleDetail({
          verification_status: "verified",
          is_eligible_for_dispatch: true,
        });
        return makeResponse(config, 200, currentVehicle);
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    const listView = renderAdminRoute("/admin/vehicles");
    expect(await screen.findByText("KA01AB1001")).toBeInTheDocument();

    await user.selectOptions(
      screen.getByLabelText("Verification Status"),
      "rejected",
    );
    expect(await screen.findByText("No vehicles match your filters")).toBeInTheDocument();
    listView.unmount();
    queryClient.clear();

    renderAdminRoute("/admin/vehicles/veh-1");
    expect(await screen.findByText("Maruti Ertiga (2024)")).toBeInTheDocument();
    expect(
      screen.getByText(/KYC Documents \(Independent Review\)/i),
    ).toBeInTheDocument();

    // Reject validation
    await user.click(screen.getByRole("button", { name: "Reject Vehicle" }));
    await user.click(screen.getByRole("button", { name: "Confirm reject" }));
    expect(
      await screen.findByText("Reason must be at least 5 characters."),
    ).toBeInTheDocument();

    // Verify vehicle
    await user.click(screen.getByRole("button", { name: "Verify Vehicle" }));
    await user.click(screen.getByRole("button", { name: "Confirm verify" }));
    expect(
      await screen.findByText(/Vehicle verified and logged to AdminAuditLog/i),
    ).toBeInTheDocument();
  });

  it("enforces admin role isolation on driver and vehicle admin routes", async () => {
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

    for (const path of ["/admin/drivers", "/admin/vehicles"]) {
      const view = renderAdminRoute(path);
      await waitFor(() => {
        expect(view.router.state.location.pathname).toBe("/passenger");
      });
      view.unmount();
      queryClient.clear();
    }
  });
});
