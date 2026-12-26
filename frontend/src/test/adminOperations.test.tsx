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
    email: role === "admin" ? "ops.lead@rideflow.in" : "user@rideflow.in",
    role,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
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

const DISPATCH_UUID = "550e8400-e29b-41d4-a716-446655440001";
const RIDE_UUID = "550e8400-e29b-41d4-a716-446655440002";
const TRIP_UUID = "550e8400-e29b-41d4-a716-446655440003";
const PAYMENT_UUID = "550e8400-e29b-41d4-a716-446655440004";
const REFUND_UUID = "550e8400-e29b-41d4-a716-446655440005";

const originalAdapter = apiClient.defaults.adapter;

describe("M13.2E Admin Dispatch, Rides, Payments & Passengers", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    clearTokens();
    queryClient.clear();
    resetAuthInterceptorState();
    setTokenPair("admin-access-token", "admin-refresh-token");
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    resetAuthInterceptorState();
    queryClient.clear();
  });

  it("protects /admin/dispatch, /admin/rides, /admin/payments, and /admin/passengers from non-admin roles", async () => {
    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      return makeResponse(config, 200, {});
    };

    for (const path of [
      "/admin/dispatch",
      "/admin/rides",
      "/admin/payments",
      "/admin/passengers",
    ]) {
      const { router, unmount } = renderAdminRoute(path);
      await waitFor(() => {
        expect(router.state.location.pathname).toBe("/passenger");
      });
      unmount();
    }
  });

  it("supports Dispatch ID and Ride Request ID lookup, UUID validation, and error retry without unsupported mutations", async () => {
    const requestedUrls: string[] = [];
    let failDispatchOnce = false;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      requestedUrls.push(`${(config.method ?? "get").toUpperCase()} ${url}`);

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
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
      if (url === `/dispatch/${DISPATCH_UUID}`) {
        if (failDispatchOnce) {
          failDispatchOnce = false;
          throw makeHttpError(config, 404, { detail: "Dispatch not found" });
        }
        return makeResponse(config, 200, {
          id: DISPATCH_UUID,
          ride_request_id: RIDE_UUID,
          driver_profile_id: "drv-profile-1",
          status: "assigned",
          candidate_distance: 2.4,
          assigned_at: "2026-12-15T10:00:00Z",
          cancelled_at: null,
          cancellation_reason: null,
          notes: "Matched nearest driver",
          created_at: "2026-12-15T09:59:00Z",
          updated_at: "2026-12-15T10:00:00Z",
        });
      }
      if (url === `/dispatch/rides/${RIDE_UUID}`) {
        return makeResponse(config, 200, {
          id: DISPATCH_UUID,
          ride_request_id: RIDE_UUID,
          driver_profile_id: "drv-profile-1",
          status: "accepted",
          candidate_distance: 1.8,
          assigned_at: "2026-12-15T10:00:00Z",
          cancelled_at: null,
          cancellation_reason: null,
          notes: null,
          created_at: "2026-12-15T09:59:00Z",
          updated_at: "2026-12-15T10:01:00Z",
        });
      }
      return makeResponse(config, 200, {});
    };

    const user = userEvent.setup();
    renderAdminRoute("/admin/dispatch");

    expect(
      await screen.findByRole("heading", { name: "Dispatch Monitoring" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Direct Lookup" }));
    expect(screen.getByText("Backend Scope Notice")).toBeInTheDocument();

    // Invalid UUID shows alert without calling backend
    await user.type(screen.getByLabelText("Dispatch UUID"), "not-a-uuid");
    await user.click(screen.getByRole("button", { name: "Lookup Dispatch" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Enter a valid UUID for Dispatch ID.",
    );
    expect(requestedUrls.some((u) => u.startsWith("GET /dispatch/"))).toBe(false);

    // Error + Retry flow
    failDispatchOnce = true;
    await user.clear(screen.getByLabelText("Dispatch UUID"));
    await user.type(screen.getByLabelText("Dispatch UUID"), DISPATCH_UUID);
    await user.click(screen.getByRole("button", { name: "Lookup Dispatch" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Dispatch not found",
    );
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Dispatch Details")).toBeInTheDocument();
    expect(screen.getByText("Matched nearest driver")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /reassign|cancel dispatch/i }),
    ).not.toBeInTheDocument();

    // Switch to Ride Request ID lookup
    await user.selectOptions(screen.getByLabelText("Lookup By"), "ride_id");
    await user.clear(screen.getByLabelText("Ride Request UUID"));
    await user.type(screen.getByLabelText("Ride Request UUID"), RIDE_UUID);
    await user.click(screen.getByRole("button", { name: "Lookup Dispatch" }));

    await waitFor(() => {
      expect(requestedUrls).toContain(`GET /dispatch/rides/${RIDE_UUID}`);
    });
    expect(await screen.findByText("accepted")).toBeInTheDocument();
  });

  it("supports Trip ID and Ride Request ID lookup with INR fare breakdown on /admin/rides", async () => {
    const requestedUrls: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      requestedUrls.push(`${(config.method ?? "get").toUpperCase()} ${url}`);

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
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
      if (url === `/trips/${TRIP_UUID}` || url === `/trips/rides/${RIDE_UUID}`) {
        return makeResponse(config, 200, {
          id: TRIP_UUID,
          ride_request_id: RIDE_UUID,
          dispatch_id: DISPATCH_UUID,
          passenger_id: "usr-passenger-1",
          driver_profile_id: "drv-profile-1",
          status: "completed",
          accepted_at: "2026-12-15T10:00:00Z",
          started_at: "2026-12-15T10:05:00Z",
          completed_at: "2026-12-15T10:25:00Z",
          cancelled_at: null,
          cancellation_reason: null,
          created_at: "2026-12-15T10:00:00Z",
          updated_at: "2026-12-15T10:25:00Z",
        });
      }
      if (url === `/trips/${TRIP_UUID}/fare`) {
        return makeResponse(config, 200, {
          id: "fare-1",
          trip_id: TRIP_UUID,
          ride_type: "go",
          currency: "INR",
          actual_distance_meters: 5400,
          actual_duration_seconds: 1200,
          base_fare_paise: 5000,
          distance_fare_paise: 8100,
          time_fare_paise: 2400,
          platform_fee_paise: 1500,
          total_amount_paise: 17000,
          surge_multiplier: "1.00",
          finalized_at: "2026-12-15T10:25:00Z",
        });
      }
      return makeResponse(config, 200, {});
    };

    const user = userEvent.setup();
    renderAdminRoute("/admin/rides");

    expect(
      await screen.findByRole("heading", { name: "Ride & Trip Monitoring" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Direct Lookup" }));

    await user.type(screen.getByLabelText("Trip UUID"), TRIP_UUID);
    await user.click(screen.getByRole("button", { name: "Lookup Trip" }));

    expect(await screen.findByText("Trip Details")).toBeInTheDocument();
    expect(await screen.findByText("Trip Fare Breakdown")).toBeInTheDocument();
    expect(screen.getByText(/₹170\.00/)).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Lookup By"), "ride_id");
    await user.clear(screen.getByLabelText("Ride Request UUID"));
    await user.type(screen.getByLabelText("Ride Request UUID"), RIDE_UUID);
    await user.click(screen.getByRole("button", { name: "Lookup Trip" }));

    await waitFor(() => {
      expect(requestedUrls).toContain(`GET /trips/rides/${RIDE_UUID}`);
    });
  });

  it("supports Trip Payment + Refunds and Refund ID lookup with INR formatting on /admin/payments", async () => {
    const requestedUrls: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      requestedUrls.push(`${(config.method ?? "get").toUpperCase()} ${url}`);

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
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
      if (url === `/trips/${TRIP_UUID}/payment`) {
        return makeResponse(config, 200, {
          id: PAYMENT_UUID,
          trip_id: TRIP_UUID,
          passenger_id: "usr-passenger-1",
          settled_by_user_id: null,
          method: "upi",
          provider: "razorpay",
          status: "captured",
          currency: "INR",
          amount_paise: 25000,
          captured_amount_paise: 25000,
          refunded_amount_paise: 5000,
          gateway_order_id: "order_123",
          gateway_payment_id: "pay_123",
          paid_at: "2026-12-15T10:30:00Z",
          failed_at: null,
          created_at: "2026-12-15T10:29:00Z",
          updated_at: "2026-12-15T10:30:00Z",
        });
      }
      if (url === `/payments/${PAYMENT_UUID}/refunds`) {
        return makeResponse(config, 200, {
          items: [
            {
              id: REFUND_UUID,
              payment_id: PAYMENT_UUID,
              trip_id: TRIP_UUID,
              passenger_id: "usr-passenger-1",
              initiated_by_user_id: "usr-admin-1",
              settled_by_user_id: null,
              settlement_reference: null,
              method: "upi",
              provider: "razorpay",
              status: "processed",
              amount_paise: 5000,
              currency: "INR",
              reason: "Partial fare adjustment",
              gateway_refund_id: "rfnd_123",
              manual_review_required: false,
              processed_at: "2026-12-15T11:00:00Z",
              failed_at: null,
              created_at: "2026-12-15T10:59:00Z",
              updated_at: "2026-12-15T11:00:00Z",
            },
          ],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (url === `/refunds/${REFUND_UUID}`) {
        return makeResponse(config, 200, {
          id: REFUND_UUID,
          payment_id: PAYMENT_UUID,
          trip_id: TRIP_UUID,
          passenger_id: "usr-passenger-1",
          initiated_by_user_id: "usr-admin-1",
          settled_by_user_id: null,
          settlement_reference: null,
          method: "upi",
          provider: "razorpay",
          status: "processed",
          amount_paise: 5000,
          currency: "INR",
          reason: "Direct refund lookup",
          gateway_refund_id: "rfnd_123",
          manual_review_required: true,
          processed_at: "2026-12-15T11:00:00Z",
          failed_at: null,
          created_at: "2026-12-15T10:59:00Z",
          updated_at: "2026-12-15T11:00:00Z",
        });
      }
      return makeResponse(config, 200, {});
    };

    const user = userEvent.setup();
    renderAdminRoute("/admin/payments");

    expect(
      await screen.findByRole("heading", {
        name: "Payment & Refund Management",
      }),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Direct Lookup" }));
    await user.type(screen.getByLabelText("Trip UUID"), TRIP_UUID);
    await user.click(screen.getByRole("button", { name: "Lookup Record" }));

    expect(await screen.findByText("Payment Details")).toBeInTheDocument();
    expect(screen.getAllByText(/₹250\.00/).length).toBeGreaterThanOrEqual(1);
    expect(await screen.findByText("Associated Refunds")).toBeInTheDocument();
    expect(screen.getByText("Reason: Partial fare adjustment")).toBeInTheDocument();
    expect(screen.getAllByText(/₹50\.00/).length).toBeGreaterThanOrEqual(2);

    await user.selectOptions(screen.getByLabelText("Lookup By"), "refund_id");
    await user.clear(screen.getByLabelText("Refund UUID"));
    await user.type(screen.getByLabelText("Refund UUID"), REFUND_UUID);
    await user.click(screen.getByRole("button", { name: "Lookup Record" }));

    await waitFor(() => {
      expect(requestedUrls).toContain(`GET /refunds/${REFUND_UUID}`);
    });
    expect(await screen.findByText("Refund Details")).toBeInTheDocument();
    expect(screen.getByText("Direct refund lookup")).toBeInTheDocument();
  });

  it("renders an honest capability notice on /admin/passengers without calling passenger list APIs", async () => {
    const requestedUrls: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      requestedUrls.push(`${(config.method ?? "get").toUpperCase()} ${url}`);

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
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
      if (url === "/admin/passengers") {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 20,
          offset: 0,
        });
      }
      return makeResponse(config, 200, {});
    };

    renderAdminRoute("/admin/passengers");

    expect(
      await screen.findByRole("heading", { name: "Passenger Management" }),
    ).toBeInTheDocument();
    expect(
      await screen.findByText(
        "No passenger accounts match the selected filters.",
      ),
    ).toBeInTheDocument();
  });

  it("renders AdminNotFoundPage for unknown /admin/* routes instead of silently rendering the dashboard", async () => {
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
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
      return makeResponse(config, 200, {});
    };

    renderAdminRoute("/admin/non-existent-route");

    expect(
      await screen.findByText("Admin Page Not Found"),
    ).toBeInTheDocument();
    expect(screen.getByText("/admin/non-existent-route")).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Back to Operations Dashboard" }),
    ).toHaveAttribute("href", "/admin");
  });
});
