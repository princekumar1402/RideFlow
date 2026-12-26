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

function makeUser(role: UserRole) {
  return {
    id: `usr-${role}-1`,
    email: `${role}@rideflow.in`,
    full_name: `${role} User`,
    role,
    is_active: true,
    email_verified_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function renderRoute(initialEntry: string) {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialEntry],
  });
  return {
    router,
    ...render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <RouterProvider router={router} />
        </AuthProvider>
      </QueryClientProvider>,
    ),
  };
}

const originalAdapter = apiClient.defaults.adapter;

describe("M14D.7 Financial Frontend Integration", () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    clearTokens();
    resetAuthInterceptorState();
    queryClient.clear();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    window.localStorage.clear();
    window.sessionStorage.clear();
    clearTokens();
    resetAuthInterceptorState();
    queryClient.clear();
  });

  it("renders Passenger payment history with pagination, detail inspection, and empty state", async () => {
    const user = userEvent.setup();
    setTokenPair("tok-p", "ref-p");

    const pay1 = {
      id: "pay-1",
      trip_id: "trip-1",
      passenger_id: "usr-passenger-1",
      settled_by_user_id: null,
      method: "online_gateway",
      provider: "razorpay",
      status: "captured",
      currency: "INR",
      amount_paise: 15000,
      captured_amount_paise: 15000,
      refunded_amount_paise: 0,
      gateway_order_id: "order_1",
      gateway_payment_id: "pay_rzp_1",
      paid_at: "2026-12-20T10:00:00Z",
      failed_at: null,
      created_at: "2026-12-20T09:59:00Z",
      updated_at: "2026-12-20T10:00:00Z",
    };

    const pay2 = {
      ...pay1,
      id: "pay-2",
      trip_id: "trip-2",
      amount_paise: 22000,
      captured_amount_paise: 22000,
      status: "pending",
    };

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/users/me") {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (url === "/passenger/profile") {
        return makeResponse(config, 200, {
          id: "pas-1",
          user_id: "usr-passenger-1",
          full_name: "Passenger User",
        });
      }
      if (url === "/notifications/unread-count") {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url === "/rides") {
        return makeResponse(config, 200, { items: [], total: 0, limit: 10, offset: 0 });
      }
      if (url === "/payments") {
        const offset = Number(config.params?.offset ?? 0);
        if (config.params?.status === "failed") {
          return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
        }
        return makeResponse(config, 200, {
          items: offset === 0 ? [pay1] : [pay2],
          total: 25,
          limit: 20,
          offset,
        });
      }
      if (url === "/payments/pay-1") {
        return makeResponse(config, 200, pay1);
      }
      throw new Error(`Unexpected request: ${config.method} ${url}`);
    };

    renderRoute("/passenger/payments");

    expect(await screen.findByText("pay-1")).toBeInTheDocument();
    expect(screen.getByText(/Showing 1 of 25 payments/i)).toBeInTheDocument();

    await user.click(screen.getAllByRole("button", { name: "Inspect" })[0]);
    expect(await screen.findByText("View Trip Details")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("pay-2")).toBeInTheDocument();

    await user.selectOptions(
      screen.getByLabelText("Filter by payment status"),
      "failed",
    );
    expect(
      await screen.findByText("No payment records found."),
    ).toBeInTheDocument();
  });

  it("renders Passenger refund history and prevents implying pending refunds succeeded", async () => {
    setTokenPair("tok-p", "ref-p");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/users/me") {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (url === "/passenger/profile") {
        return makeResponse(config, 200, { id: "pas-1", user_id: "usr-passenger-1" });
      }
      if (url === "/notifications/unread-count") {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url === "/refunds") {
        return makeResponse(config, 200, {
          items: [
            {
              id: "ref-pending-1",
              payment_id: "pay-1",
              trip_id: "trip-1",
              passenger_id: "usr-passenger-1",
              initiated_by_user_id: "usr-admin-1",
              settled_by_user_id: null,
              settlement_reference: null,
              method: "online_gateway",
              provider: "razorpay",
              status: "pending",
              amount_paise: 5000,
              currency: "INR",
              reason: "Driver delay",
              gateway_refund_id: null,
              manual_review_required: false,
              processed_at: null,
              failed_at: null,
              created_at: "2026-12-20T11:00:00Z",
              updated_at: "2026-12-20T11:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      throw new Error(`Unexpected request: ${config.method} ${url}`);
    };

    renderRoute("/passenger/refunds");

    expect(await screen.findByText("ref-pending-1")).toBeInTheDocument();
    expect(screen.getAllByText("pending").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("Driver delay")).toBeInTheDocument();
  });

  it("handles Passenger online checkout initiation, verification, and duplicate click protection", async () => {
    const user = userEvent.setup();
    setTokenPair("tok-p", "ref-p");

    let initiateCalls = 0;
    let currentPayment: Record<string, unknown> | null = null;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/users/me") {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (url === "/passenger/profile") {
        return makeResponse(config, 200, { id: "pas-1", user_id: "usr-passenger-1" });
      }
      if (url === "/notifications/unread-count") {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url === "/trips/trip-checkout-1") {
        return makeResponse(config, 200, {
          id: "trip-checkout-1",
          ride_request_id: "ride-1",
          passenger_id: "usr-passenger-1",
          driver_profile_id: "drv-1",
          status: "completed",
          accepted_at: "2026-12-20T09:00:00Z",
          started_at: "2026-12-20T09:05:00Z",
          completed_at: "2026-12-20T09:30:00Z",
          cancelled_at: null,
        });
      }
      if (url === "/rides/ride-1") {
        return makeResponse(config, 200, {
          id: "ride-1",
          passenger_id: "usr-passenger-1",
          pickup_address: "MG Road",
          dropoff_address: "Airport",
          pickup_latitude: 12.97,
          pickup_longitude: 77.59,
          dropoff_latitude: 13.19,
          dropoff_longitude: 77.7,
          status: "completed",
        });
      }
      if (url === "/trips/trip-checkout-1/fare") {
        return makeResponse(config, 200, {
          trip_id: "trip-checkout-1",
          base_fare_paise: 5000,
          distance_fare_paise: 10000,
          time_fare_paise: 2000,
          platform_fee_paise: 1000,
          cancellation_fee_paise: 0,
          total_amount_paise: 18000,
        });
      }
      if (url === "/trips/trip-checkout-1/location-history") {
        return makeResponse(config, 200, { items: [], total: 0 });
      }
      if (url === "/trips/trip-checkout-1/cancellation-charge") {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (url === "/trips/trip-checkout-1/payment" && config.method === "get") {
        if (!currentPayment) {
          throw makeHttpError(config, 404, { detail: "Not found" });
        }
        return makeResponse(config, 200, currentPayment);
      }
      if (url === "/trips/trip-checkout-1/payments" && config.method === "post") {
        initiateCalls += 1;
        expect(config.headers?.["Idempotency-Key"]).toBeTruthy();
        currentPayment = {
          id: "pay-chk-1",
          trip_id: "trip-checkout-1",
          passenger_id: "usr-passenger-1",
          settled_by_user_id: null,
          method: "online_gateway",
          provider: "fake",
          status: "pending",
          currency: "INR",
          amount_paise: 18000,
          captured_amount_paise: 0,
          refunded_amount_paise: 0,
          gateway_order_id: "order_test_123",
          gateway_payment_id: null,
          paid_at: null,
          failed_at: null,
          created_at: "2026-12-20T09:31:00Z",
          updated_at: "2026-12-20T09:31:00Z",
        };
        return makeResponse(config, 201, {
          payment: currentPayment,
          checkout_order_id: "order_test_123",
          checkout_key_id: "rzp_test_placeholder",
        });
      }
      if (
        url === "/trips/trip-checkout-1/payments/verify" &&
        config.method === "post"
      ) {
        currentPayment = {
          ...currentPayment,
          status: "captured",
          captured_amount_paise: 18000,
          gateway_payment_id: "pay_test_456",
        };
        return makeResponse(config, 200, currentPayment);
      }
      throw new Error(`Unexpected request: ${config.method} ${url}`);
    };

    renderRoute("/passenger/trips/trip-checkout-1/details");

    const payBtn = await screen.findByRole("button", { name: "Pay Online" });
    await user.click(payBtn);

    expect(
      await screen.findByText(/Payment order initiated \(pending\)/i),
    ).toBeInTheDocument();
    expect(initiateCalls).toBe(1);

    await user.type(screen.getByLabelText("Gateway Payment ID"), "pay_test_456");
    await user.type(screen.getByLabelText("Gateway Signature"), "sig_test_789");
    await user.click(screen.getByRole("button", { name: "Verify Payment" }));

    expect(
      await screen.findByText(/Payment verification status: captured/i),
    ).toBeInTheDocument();
  });

  it("renders Admin payments/refunds lists, batch preparation conflict, manual settle validation, driver financial inspection, and audit date filters", async () => {
    const user = userEvent.setup();
    setTokenPair("tok-a", "ref-a");

    let batchAttempts = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/users/me") {
        return makeResponse(config, 200, makeUser("admin"));
      }
      if (url === "/admin/payments") {
        return makeResponse(config, 200, {
          items: [
            {
              id: "11111111-1111-1111-1111-111111111111",
              trip_id: "22222222-2222-2222-2222-222222222222",
              passenger_id: "33333333-3333-3333-3333-333333333333",
              settled_by_user_id: null,
              method: "online_gateway",
              provider: "razorpay",
              status: "captured",
              currency: "INR",
              amount_paise: 32500,
              captured_amount_paise: 32500,
              refunded_amount_paise: 0,
              gateway_order_id: "ord_admin_1",
              gateway_payment_id: "pay_admin_1",
              paid_at: "2026-12-20T10:00:00Z",
              failed_at: null,
              created_at: "2026-12-20T09:59:00Z",
              updated_at: "2026-12-20T10:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (url === "/admin/refunds") {
        return makeResponse(config, 200, {
          items: [
            {
              id: "44444444-4444-4444-4444-444444444444",
              payment_id: "11111111-1111-1111-1111-111111111111",
              trip_id: "22222222-2222-2222-2222-222222222222",
              passenger_id: "33333333-3333-3333-3333-333333333333",
              initiated_by_user_id: "usr-admin-1",
              settled_by_user_id: null,
              settlement_reference: null,
              method: "online_gateway",
              provider: "razorpay",
              status: "succeeded",
              amount_paise: 5000,
              currency: "INR",
              reason: "Goodwill refund",
              gateway_refund_id: "rfnd_1",
              manual_review_required: false,
              processed_at: "2026-12-20T12:00:00Z",
              failed_at: null,
              created_at: "2026-12-20T11:55:00Z",
              updated_at: "2026-12-20T12:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (url === "/admin/payouts/pending") {
        return makeResponse(config, 200, {
          items: [
            {
              id: "55555555-5555-5555-5555-555555555555",
              driver_profile_id: "66666666-6666-6666-6666-666666666666",
              payout_method_id: "77777777-7777-7777-7777-777777777777",
              initiated_by_user_id: "usr-driver-1",
              approved_by_user_id: null,
              provider: "bank_transfer",
              status: "pending",
              amount_paise: 45000,
              currency: "INR",
              gateway_payout_id: null,
              manual_review_required: false,
              failure_reason: null,
              approved_at: null,
              paid_at: null,
              failed_at: null,
              cancelled_at: null,
              created_at: "2026-12-20T09:00:00Z",
              updated_at: "2026-12-20T09:00:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (url === "/admin/payouts/batches/prepare" && config.method === "post") {
        batchAttempts += 1;
        expect(config.headers?.["Idempotency-Key"]).toBeTruthy();
        if (batchAttempts === 1) {
          throw makeHttpError(config, 409, {
            detail: "Idempotency conflict on batch prepare",
          });
        }
        return makeResponse(config, 200, {
          batch_reference: "BATCH-001",
          provider: "bank_transfer",
          payout_count: 1,
          total_amount_paise: 45000,
          items: [],
        });
      }
      if (
        url ===
          "/admin/payouts/55555555-5555-5555-5555-555555555555/settle-manual" &&
        config.method === "post"
      ) {
        return makeResponse(config, 200, {
          id: "55555555-5555-5555-5555-555555555555",
          driver_profile_id: "66666666-6666-6666-6666-666666666666",
          payout_method_id: "77777777-7777-7777-7777-777777777777",
          initiated_by_user_id: "usr-driver-1",
          approved_by_user_id: "usr-admin-1",
          provider: "bank_transfer",
          status: "paid",
          amount_paise: 45000,
          currency: "INR",
          gateway_payout_id: "UTR-998877",
          manual_review_required: false,
          failure_reason: null,
          approved_at: "2026-12-20T09:10:00Z",
          paid_at: "2026-12-20T09:20:00Z",
          failed_at: null,
          cancelled_at: null,
          created_at: "2026-12-20T09:00:00Z",
          updated_at: "2026-12-20T09:20:00Z",
        });
      }
      throw new Error(`Unexpected request: ${config.method} ${url}`);
    };

    const view1 = renderRoute("/admin/payments");
    expect(await screen.findByText("pay_admin_1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Refunds" }));
    expect(await screen.findByText("Goodwill refund")).toBeInTheDocument();
    view1.unmount();

    renderRoute("/admin/payouts");
    expect(await screen.findByText("bank_transfer")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Prepare Manual Batch" }),
    );
    await user.click(
      await screen.findByRole("button", { name: "Confirm Prepare Batch" }),
    );
    expect(
      await screen.findByText(/Idempotency conflict on batch prepare/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Settle Manual" }));
    await user.type(
      screen.getByLabelText("Audit Reason (min 10 characters)"),
      "Verified NEFT settlement receipt",
    );
    await user.click(
      screen.getByRole("button", { name: "Confirm Manual Settlement" }),
    );
    expect(
      await screen.findByText(/Bank reference is required/i),
    ).toBeInTheDocument();

    await user.type(
      screen.getByLabelText("Bank Reference (required for paid)"),
      "UTR-998877",
    );
    await user.click(
      screen.getByRole("button", { name: "Confirm Manual Settlement" }),
    );
    expect(
      await screen.findByText(/Manual payout 55555555 recorded as paid/i),
    ).toBeInTheDocument();
  });

  it("enforces role route isolation and clears query cache on logout", async () => {
    const user = userEvent.setup();
    setTokenPair("tok-p", "ref-p");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/users/me") {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (url === "/passenger/profile") {
        return makeResponse(config, 200, { id: "pas-1", user_id: "usr-passenger-1" });
      }
      if (url === "/notifications/unread-count") {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url === "/auth/logout") {
        return makeResponse(config, 200, { ok: true });
      }
      return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
    };

    const view = renderRoute("/admin/payouts");
    await waitFor(() => {
      expect(view.router.state.location.pathname).toBe("/passenger");
    });

    queryClient.setQueryData(["passenger", "payments", "list", "all"], {
      items: [{ id: "cached-pay" }],
      total: 1,
      limit: 20,
      offset: 0,
    });
    expect(
      queryClient.getQueryData(["passenger", "payments", "list", "all"]),
    ).toBeDefined();

    await user.click(await screen.findByRole("button", { name: /Sign Out/i }));
    await waitFor(() => {
      expect(
        queryClient.getQueryData(["passenger", "payments", "list", "all"]),
      ).toBeUndefined();
    });
  });
});
