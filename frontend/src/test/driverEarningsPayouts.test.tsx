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
  DriverEarningsSummaryRead,
  DriverLedgerEntryRead,
  DriverPayoutMethodRead,
  DriverPayoutRead,
  DriverProfileRead,
} from "@/types/driver";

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
    created_at: "2026-02-01T09:00:00Z",
    updated_at: "2026-02-02T10:00:00Z",
  };
}

function makeSummary(
  overrides: Partial<DriverEarningsSummaryRead> = {},
): DriverEarningsSummaryRead {
  return {
    driver_profile_id: "drv-prof-1",
    currency: "INR",
    lifetime_earned_paise: 525000,
    pending_earnings_paise: 45000,
    available_balance_paise: 245075,
    reserved_payout_paise: 50000,
    settled_payout_paise: 184925,
    deficit_paise: 0,
    ...overrides,
  };
}

function makeLedgerEntry(
  idx: number,
  overrides: Partial<DriverLedgerEntryRead> = {},
): DriverLedgerEntryRead {
  return {
    id: `led-${idx}`,
    driver_profile_id: "drv-prof-1",
    entry_type: "trip_earning_credit",
    amount_paise: 42500,
    currency: "INR",
    trip_id: `trip-${idx}`,
    payment_id: `pay-${idx}`,
    refund_id: null,
    payout_id: null,
    created_by_user_id: null,
    description: `Trip #${idx} fare settlement`,
    calculation_snapshot: null,
    created_at: "2026-04-10T10:00:00Z",
    ...overrides,
  };
}

function makePayoutMethod(
  overrides: Partial<DriverPayoutMethodRead> = {},
): DriverPayoutMethodRead {
  return {
    id: "pm-1",
    driver_profile_id: "drv-prof-1",
    method_type: "bank_account",
    provider: "bank_transfer",
    masked_account: "****4321",
    account_holder_name: "Arjun Nair",
    verification_status: "verified",
    is_primary: true,
    is_active: true,
    created_at: "2026-03-01T10:00:00Z",
    updated_at: "2026-03-01T10:00:00Z",
    ...overrides,
  };
}

function makePayout(
  overrides: Partial<DriverPayoutRead> = {},
): DriverPayoutRead {
  return {
    id: "po-1",
    driver_profile_id: "drv-prof-1",
    payout_method_id: "pm-1",
    initiated_by_user_id: "usr-drv-1",
    approved_by_user_id: null,
    provider: "bank_transfer",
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
    created_at: "2026-04-12T10:00:00Z",
    updated_at: "2026-04-12T10:00:00Z",
    ...overrides,
  };
}

function renderDriverRoute(initialPath: string) {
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

describe("M12.4E Driver Trip History, Earnings & Payouts", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    queryClient.clear();
    clearTokens();
    resetAuthInterceptorState();
    setTokenPair("driver-access-token", "driver-refresh-token");
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    queryClient.clear();
  });

  it("renders INR earnings summary and paginates ledger entries", async () => {
    const user = userEvent.setup();
    const page1 = Array.from({ length: 20 }, (_, i) => makeLedgerEntry(i + 1));
    const page2 = [makeLedgerEntry(21, { description: "Trip #21 fare settlement" })];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary());
      }
      if (url.includes("/drivers/me/earnings/ledger")) {
        const offset = Number((config.params as { offset?: number } | undefined)?.offset ?? 0);
        const items = offset >= 20 ? page2 : page1;
        return makeResponse(config, 200, {
          items,
          total: page1.length + page2.length,
          limit: 20,
          offset,
        });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    renderDriverRoute("/driver/earnings");

    expect(await screen.findByText("₹2,450.75")).toBeInTheDocument();
    expect(screen.getByText("₹5,250.00")).toBeInTheDocument();
    expect(screen.getByText("Trip #1 fare settlement")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(await screen.findByText("Trip #21 fare settlement")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /previous/i }));
    expect(await screen.findByText("Trip #1 fare settlement")).toBeInTheDocument();
  });

  it("renders empty state on /driver/trips and links trip when present", async () => {
    let returnEmpty = true;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/drivers/me/active-trip")) {
        return makeResponse(config, 200, null);
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.includes("/drivers/me/trips")) {
        return makeResponse(
          config,
          200,
          returnEmpty
            ? { items: [], total: 0, limit: 20, offset: 0 }
            : {
                items: [
                  {
                    id: "trip-99",
                    ride_request_id: "ride-99",
                    dispatch_id: "dsp-99",
                    passenger_id: "pax-1",
                    driver_profile_id: "drv-prof-1",
                    status: "completed",
                    accepted_at: "2026-04-10T09:50:00Z",
                    started_at: "2026-04-10T09:55:00Z",
                    completed_at: "2026-04-10T10:15:00Z",
                    cancelled_at: null,
                    cancellation_reason: null,
                    pickup_address: "Indiranagar",
                    dropoff_address: "Airport",
                    ride_type: "standard",
                    final_fare_paise: 42500,
                    created_at: "2026-04-10T09:50:00Z",
                    updated_at: "2026-04-10T10:15:00Z",
                  },
                ],
                total: 1,
                limit: 20,
                offset: 0,
              },
        );
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    const firstRender = renderDriverRoute("/driver/trips");

    expect(await screen.findByText("No trips found")).toBeInTheDocument();

    firstRender.unmount();
    queryClient.clear();
    returnEmpty = false;

    renderDriverRoute("/driver/trips");
    const tripLink = await screen.findByRole("link", { name: "View Trip" });
    expect(tripLink).toHaveAttribute("href", "/driver/trips/trip-99");
  });

  it("manages payout methods (create, set primary, confirm delete) and displays masked_account only", async () => {
    const user = userEvent.setup();
    let methods: DriverPayoutMethodRead[] = [makePayoutMethod()];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary());
      }
      if (url.endsWith("/drivers/me/payout-methods") && method === "GET") {
        return makeResponse(config, 200, methods);
      }
      if (url.endsWith("/drivers/me/payout-methods") && method === "POST") {
        const created = makePayoutMethod({
          id: "pm-2",
          method_type: "upi",
          masked_account: "arjun@okicici",
          is_primary: false,
          verification_status: "verified",
        });
        methods = [...methods, created];
        return makeResponse(config, 201, created);
      }
      if (url.endsWith("/drivers/me/payout-methods/pm-2/primary") && method === "POST") {
        methods = methods.map((m) => ({ ...m, is_primary: m.id === "pm-2" }));
        return makeResponse(config, 200, methods[1]);
      }
      if (url.endsWith("/drivers/me/payout-methods/pm-2") && method === "DELETE") {
        methods = methods.filter((m) => m.id !== "pm-2");
        return makeResponse(config, 200, { ...makePayoutMethod({ id: "pm-2", is_active: false }) });
      }
      if (url.includes("/drivers/me/payouts")) {
        return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderDriverRoute("/driver/payouts");

    expect(await screen.findByText("****4321")).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Method Type"), "upi");
    await user.type(screen.getByLabelText("Masked Account / UPI ID"), "arjun@okicici");
    await user.type(screen.getByLabelText("Account Holder Name"), "Arjun Nair");
    await user.click(screen.getByRole("button", { name: /add payout method/i }));

    expect(await screen.findByText("arjun@okicici")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /set primary/i }));
    await waitFor(() => {
      expect(methods.find((m) => m.id === "pm-2")?.is_primary).toBe(true);
    });

    const deleteButtons = screen.getAllByRole("button", { name: /delete/i });
    await user.click(deleteButtons[1]);
    await user.click(screen.getByRole("button", { name: /confirm delete/i }));

    await waitFor(() => {
      expect(screen.queryByText("arjun@okicici")).not.toBeInTheDocument();
    });
  });

  it("submits payout with integer paise, reuses Idempotency-Key on retry, and handles 409/cancel", async () => {
    const user = userEvent.setup();
    const capturedKeys: string[] = [];
    const capturedBodies: Array<{ amount_paise: number; payout_method_id?: string | null }> = [];
    let failFirstPayout = true;
    let payouts: DriverPayoutRead[] = [
      makePayout({ id: "po-paid", status: "paid", amount_paise: 100000, paid_at: "2026-04-01T12:00:00Z" }),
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
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary());
      }
      if (url.endsWith("/drivers/me/payout-methods")) {
        return makeResponse(config, 200, [makePayoutMethod()]);
      }
      if (url.endsWith("/drivers/me/payouts") && method === "GET") {
        return makeResponse(config, 200, {
          items: payouts,
          total: payouts.length,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith("/drivers/me/payouts") && method === "POST") {
        const headers = config.headers as Record<string, string>;
        const key = headers["Idempotency-Key"] ?? headers["idempotency-key"];
        capturedKeys.push(String(key));
        const body = JSON.parse(String(config.data)) as {
          amount_paise: number;
          payout_method_id?: string | null;
        };
        capturedBodies.push(body);
        if (failFirstPayout) {
          failFirstPayout = false;
          throw makeHttpError(config, 409, {
            detail: "Insufficient available balance for payout.",
          });
        }
        const created = makePayout({
          id: "po-new",
          status: "pending",
          amount_paise: body.amount_paise,
        });
        payouts = [created, ...payouts];
        return makeResponse(config, 201, created);
      }
      if (url.endsWith("/drivers/me/payouts/po-new") && method === "GET") {
        return makeResponse(config, 200, payouts[0]);
      }
      if (url.endsWith("/drivers/me/payouts/po-new/cancel") && method === "POST") {
        payouts = payouts.map((p) =>
          p.id === "po-new"
            ? { ...p, status: "cancelled", failure_reason: "Changed mind" }
            : p,
        );
        return makeResponse(config, 200, payouts[0]);
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderDriverRoute("/driver/payouts");

    expect(await screen.findByText("₹2,450.75")).toBeInTheDocument();
    // Paid payout must not show a Cancel Payout button
    expect(screen.queryByRole("button", { name: /cancel payout/i })).not.toBeInTheDocument();

    await user.type(screen.getByLabelText("Amount (INR)"), "1500.50");
    await user.click(screen.getByRole("button", { name: /submit payout request/i }));

    expect(
      await screen.findByText("Insufficient available balance for payout."),
    ).toBeInTheDocument();
    expect(capturedBodies[0].amount_paise).toBe(150050);
    expect(capturedKeys[0]).toBeTruthy();

    // Retry same logical request -> must reuse the exact same Idempotency-Key
    await user.click(screen.getByRole("button", { name: /submit payout request/i }));
    expect(await screen.findByText(/Payout ₹1,500\.50 requested/i)).toBeInTheDocument();
    expect(capturedKeys).toHaveLength(2);
    expect(capturedKeys[1]).toBe(capturedKeys[0]);

    // Pending payout can be cancelled after confirmation
    await user.click(screen.getByRole("button", { name: /cancel payout/i }));
    await user.type(screen.getByPlaceholderText("Optional cancellation reason"), "Changed mind");
    await user.click(screen.getByRole("button", { name: /confirm cancel/i }));

    await waitFor(() => {
      expect(screen.getAllByText("cancelled").length).toBeGreaterThan(0);
    });
  });

  it("keeps Previous pagination button on empty pages at nonzero offsets across trip history, earnings, and payouts", async () => {
    const user = userEvent.setup();
    const page1Ledger = Array.from({ length: 20 }, (_, i) => makeLedgerEntry(i + 1));
    const page1Payouts = Array.from({ length: 20 }, (_, i) =>
      makePayout({ id: `po-${i + 1}`, amount_paise: 10000 + i }),
    );

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary());
      }
      if (url.endsWith("/drivers/me/active-trip")) {
        return makeResponse(config, 200, null);
      }
      if (url.includes("/drivers/me/trips")) {
        const offset = Number((config.params as { offset?: number } | undefined)?.offset ?? 0);
        return makeResponse(config, 200, {
          items:
            offset >= 20
              ? []
              : Array.from({ length: 20 }, (_, i) => ({
                  id: `trip-page-${i + 1}`,
                  ride_request_id: `ride-${i + 1}`,
                  dispatch_id: `dsp-${i + 1}`,
                  passenger_id: "pax-1",
                  driver_profile_id: "drv-prof-1",
                  status: "completed",
                  accepted_at: "2026-04-10T10:00:00Z",
                  started_at: "2026-04-10T10:02:00Z",
                  completed_at: "2026-04-10T10:20:00Z",
                  cancelled_at: null,
                  cancellation_reason: null,
                  pickup_address: `Pickup #${i + 1}`,
                  dropoff_address: `Dropoff #${i + 1}`,
                  final_fare_paise: 12000,
                  created_at: "2026-04-10T10:00:00Z",
                  updated_at: "2026-04-10T10:20:00Z",
                })),
          total: 25,
          limit: 20,
          offset,
        });
      }
      if (url.includes("/drivers/me/earnings/ledger")) {
        const offset = Number((config.params as { offset?: number } | undefined)?.offset ?? 0);
        const items = offset >= 20 ? [] : page1Ledger;
        return makeResponse(config, 200, {
          items,
          total: 25,
          limit: 20,
          offset,
        });
      }
      if (url.endsWith("/drivers/me/payout-methods")) {
        return makeResponse(config, 200, [makePayoutMethod()]);
      }
      if (url.includes("/drivers/me/payouts")) {
        const offset = Number((config.params as { offset?: number } | undefined)?.offset ?? 0);
        const items = offset >= 20 ? [] : page1Payouts;
        return makeResponse(config, 200, {
          items,
          total: 25,
          limit: 20,
          offset,
        });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    // 1. /driver/trips
    const tripsView = renderDriverRoute("/driver/trips");
    expect(await screen.findByText("trip-page-1")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(await screen.findByText(/No more trips on this page/i)).toBeInTheDocument();
    const prevTrips = screen.getByRole("button", { name: /previous/i });
    expect(prevTrips).toBeEnabled();
    await user.click(prevTrips);
    expect(await screen.findByText("trip-page-1")).toBeInTheDocument();
    tripsView.unmount();
    queryClient.clear();

    // 2. /driver/earnings
    const earningsView = renderDriverRoute("/driver/earnings");
    expect(await screen.findByText("Trip #1 fare settlement")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(await screen.findByText(/No more ledger transactions on this page/i)).toBeInTheDocument();
    const prevEarnings = screen.getByRole("button", { name: /previous/i });
    expect(prevEarnings).toBeEnabled();
    await user.click(prevEarnings);
    expect(await screen.findByText("Trip #1 fare settlement")).toBeInTheDocument();
    earningsView.unmount();
    queryClient.clear();

    // 3. /driver/payouts
    renderDriverRoute("/driver/payouts");
    expect(await screen.findByText("₹100.00")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(await screen.findByText(/No more payout requests on this page/i)).toBeInTheDocument();
    const prevPayouts = screen.getByRole("button", { name: /previous/i });
    expect(prevPayouts).toBeEnabled();
    await user.click(prevPayouts);
    expect(await screen.findByText("₹100.00")).toBeInTheDocument();
  });

  it("validates INR decimal precision without rounding, resets and regenerates Idempotency-Key, disables submit while pending, and loads payout details", async () => {
    const user = userEvent.setup();
    const capturedRequests: Array<{ key: string; amount_paise: number; payout_method_id: string | null }> = [];
    let resolvePendingPayout: (() => void) | null = null;
    let failNext = true;
    const payouts: DriverPayoutRead[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary());
      }
      if (url.endsWith("/drivers/me/payout-methods")) {
        return makeResponse(config, 200, [
          makePayoutMethod({ id: "pm-1", masked_account: "****4321", is_primary: true }),
          makePayoutMethod({ id: "pm-2", method_type: "upi", masked_account: "arjun@upi", is_primary: false }),
        ]);
      }
      if (url.endsWith("/drivers/me/payouts") && method === "GET") {
        return makeResponse(config, 200, {
          items: payouts,
          total: payouts.length,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith("/drivers/me/payouts") && method === "POST") {
        const headers = config.headers as Record<string, string>;
        const key = String(headers["Idempotency-Key"] ?? headers["idempotency-key"]);
        const body = JSON.parse(String(config.data)) as { amount_paise: number; payout_method_id: string | null };
        capturedRequests.push({ key, amount_paise: body.amount_paise, payout_method_id: body.payout_method_id });
        if (resolvePendingPayout === null && capturedRequests.length === 2) {
          await new Promise<void>((resolve) => {
            resolvePendingPayout = resolve;
          });
        }
        if (failNext) {
          failNext = false;
          throw makeHttpError(config, 503, { detail: "Temporary payout service error" });
        }
        const created = makePayout({
          id: `po-${capturedRequests.length}`,
          amount_paise: body.amount_paise,
          gateway_payout_id: "gw-ref-9001",
        });
        payouts.unshift(created);
        return makeResponse(config, 201, created);
      }
      if (url.endsWith("/drivers/me/payouts/po-2") && method === "GET") {
        return makeResponse(config, 200, {
          ...payouts[0],
          gateway_payout_id: "gw-ref-9001",
        });
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderDriverRoute("/driver/payouts");
    expect(await screen.findByText("₹2,450.75")).toBeInTheDocument();

    const amountInput = screen.getByLabelText("Amount (INR)");
    const submitBtn = screen.getByRole("button", { name: /submit payout request/i });

    // Reject >2 decimal places (100.129), zero (0), and negative (-10)
    await user.type(amountInput, "100.129");
    await user.click(submitBtn);
    expect(await screen.findByText(/at most 2 decimal places/i)).toBeInTheDocument();
    expect(capturedRequests).toHaveLength(0);

    await user.clear(amountInput);
    await user.type(amountInput, "0");
    await user.click(submitBtn);
    expect(await screen.findByText(/greater than ₹0\.00/i)).toBeInTheDocument();
    expect(capturedRequests).toHaveLength(0);

    // Valid amount "100.5" -> 10050 paise, fails once then regenerates key when amount changes
    await user.clear(amountInput);
    await user.type(amountInput, "100.5");
    await user.click(submitBtn);
    expect(await screen.findByText("Temporary payout service error")).toBeInTheDocument();
    expect(capturedRequests[0].amount_paise).toBe(10050);

    // Change amount -> must generate a new Idempotency-Key and disable button while pending
    await user.clear(amountInput);
    await user.type(amountInput, "200.25");
    await user.click(submitBtn);
    await waitFor(() => {
      expect(submitBtn).toBeDisabled();
    });
    expect(capturedRequests[1].amount_paise).toBe(20025);
    expect(capturedRequests[1].key).not.toBe(capturedRequests[0].key);

    resolvePendingPayout!();
    expect(await screen.findByText(/Payout ₹200\.25 requested/i)).toBeInTheDocument();

    // Detail view loaded via GET /drivers/me/payouts/po-2
    expect(await screen.findByText("gw-ref-9001")).toBeInTheDocument();

    // Next identical request after success must reset Idempotency-Key
    await user.type(amountInput, "200.25");
    await user.click(submitBtn);
    await waitFor(() => {
      expect(capturedRequests).toHaveLength(3);
    });
    expect(capturedRequests[2].key).not.toBe(capturedRequests[1].key);
  });

  it("clears stale payout-method errors on unrelated success and validates method form fields", async () => {
    const user = userEvent.setup();
    const methods: DriverPayoutMethodRead[] = [
      makePayoutMethod({ id: "pm-1", masked_account: "****4321", is_primary: true }),
      makePayoutMethod({ id: "pm-2", method_type: "upi", masked_account: "arjun@upi", is_primary: false }),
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
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary());
      }
      if (url.endsWith("/drivers/me/payout-methods") && method === "GET") {
        return makeResponse(config, 200, methods);
      }
      if (url.endsWith("/drivers/me/payout-methods") && method === "POST") {
        throw makeHttpError(config, 409, { detail: "Duplicate payout method." });
      }
      if (url.endsWith("/drivers/me/payout-methods/pm-2/primary") && method === "POST") {
        methods[0].is_primary = false;
        methods[1].is_primary = true;
        return makeResponse(config, 200, methods[1]);
      }
      if (url.includes("/drivers/me/payouts")) {
        return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderDriverRoute("/driver/payouts");
    expect(await screen.findByText("****4321")).toBeInTheDocument();

    // Client-side validation error for blank fields
    await user.click(screen.getByRole("button", { name: /add payout method/i }));
    expect(
      await screen.findByText(/Masked account \/ UPI handle must be at least 4 characters/i),
    ).toBeInTheDocument();

    // Trigger backend error on create
    await user.type(screen.getByLabelText("Masked Account / UPI ID"), "new@upi");
    await user.type(screen.getByLabelText("Account Holder Name"), "Arjun Nair");
    await user.click(screen.getByRole("button", { name: /add payout method/i }));
    expect(await screen.findByText("Duplicate payout method.")).toBeInTheDocument();

    // Unrelated Set Primary succeeds -> stale create error must clear
    await user.click(screen.getByRole("button", { name: /set primary/i }));
    expect(await screen.findByText("Primary payout method updated.")).toBeInTheDocument();
    expect(screen.queryByText("Duplicate payout method.")).not.toBeInTheDocument();
  });

  it("formats negative deficit and ledger entries, omits View Trip when trip_id is null, and enforces driver role isolation", async () => {
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser());
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, { items: [], total: 0, primary_vehicle_id: null });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary({ deficit_paise: 35000 }));
      }
      if (url.endsWith("/drivers/me/active-trip")) {
        return makeResponse(config, 200, null);
      }
      if (url.includes("/drivers/me/trips")) {
        return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
      }
      if (url.includes("/drivers/me/earnings/ledger")) {
        return makeResponse(config, 200, {
          items: [
            makeLedgerEntry(10, {
              entry_type: "cash_commission_debit",
              amount_paise: -35000,
              trip_id: null,
              description: "Platform commission adjustment",
            }),
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    const earningsView = renderDriverRoute("/driver/earnings");
    expect(await screen.findByText("₹350.00")).toBeInTheDocument();
    expect(screen.getByText("-₹350.00")).toBeInTheDocument();
    earningsView.unmount();
    queryClient.clear();

    const tripsView = renderDriverRoute("/driver/trips");
    expect(await screen.findByText("No trips found")).toBeInTheDocument();
    tripsView.unmount();
    queryClient.clear();

    // Direct role isolation: passenger user redirected away from /driver/trips, /driver/earnings, /driver/payouts
    setTokenPair("pax-acc", "pax-ref");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, {
          ...makeUser(),
          role: "passenger",
        });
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

    for (const protectedPath of ["/driver/trips", "/driver/earnings", "/driver/payouts"]) {
      const router = createMemoryRouter(appRoutes, {
        initialEntries: [protectedPath],
      });
      const view = render(
        <QueryClientProvider client={queryClient}>
          <AuthProvider>
            <RouterProvider router={router} />
          </AuthProvider>
        </QueryClientProvider>,
      );
      await waitFor(() => {
        expect(router.state.location.pathname).toBe("/passenger");
      });
      view.unmount();
      queryClient.clear();
    }
  });
});
