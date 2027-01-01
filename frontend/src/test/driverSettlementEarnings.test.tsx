import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  DriverEarningsAnalyticsRead,
  DriverEarningsSummaryRead,
  DriverProfileRead,
  DriverRideEarningRead,
} from "@/types/driver";

function makeResponse<T>(
  config: InternalAxiosRequestConfig,
  status: number,
  data: T,
): AxiosResponse<T> {
  return { data, status, statusText: String(status), headers: {}, config };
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
    id: "usr-drv-21",
    email: "driver.m21@rideflow.in",
    role: "driver" as const,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeDriverProfile(): DriverProfileRead {
  return {
    id: "drv-prof-21",
    user_id: "usr-drv-21",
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

function makeSummary(): DriverEarningsSummaryRead {
  return {
    driver_profile_id: "drv-prof-21",
    currency: "INR",
    lifetime_earned_paise: 420000,
    pending_earnings_paise: 15000,
    available_balance_paise: 210000,
    reserved_payout_paise: 0,
    settled_payout_paise: 195000,
    deficit_paise: 0,
  };
}

function makeAnalytics(
  granularity: "daily" | "weekly" | "monthly" = "daily",
): DriverEarningsAnalyticsRead {
  return {
    timezone: "Asia/Kolkata",
    currency: "INR",
    granularity,
    date_from: "2026-12-25",
    date_to: "2026-12-31",
    total_earnings_paise: 185000,
    gross_credits_paise: 200000,
    deductions_and_reversals_paise: -15000,
    total_completed_trips: 9,
    total_online_seconds: 21600,
    total_online_hours: 6.0,
    earnings_per_online_hour_paise: 30833,
    currently_online: false,
    active_session_started_at: null,
    periods: [
      {
        period_start: "2026-12-31",
        period_end: "2026-12-31",
        total_earnings_paise: 95000,
        gross_credits_paise: 100000,
        deductions_and_reversals_paise: -5000,
        completed_trips: 5,
        online_seconds: 10800,
        online_hours: 3.0,
        earnings_per_online_hour_paise: 31667,
      },
    ],
  };
}

function makeRideEarning(
  idx: number,
  overrides: Partial<DriverRideEarningRead> = {},
): DriverRideEarningRead {
  return {
    trip_id: `trip-21-${idx}`,
    completed_at: "2026-12-31T10:00:00Z",
    currency: "INR",
    gross_fare_paise: 27000,
    platform_fee_paise: 2000,
    commission_bps: 2000,
    commission_paise: 5000,
    original_net_earning_paise: 20000,
    adjustments_paise: idx === 1 ? -3704 : 0,
    net_driver_earning_paise: idx === 1 ? 16296 : 20000,
    payment_method: "online_gateway",
    payment_status: idx === 1 ? "partially_refunded" : "captured",
    has_adjustments: idx === 1,
    ...overrides,
  };
}

function renderDriverEarnings() {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: ["/driver/earnings"],
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("M21.2 Driver Earnings Dashboard (Analytics & Ride-Wise)", () => {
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

  it("renders period analytics and ride-wise earnings with negative adjustments, date filters, pagination, and error retry", async () => {
    const user = userEvent.setup();
    let failRidesOnce = true;
    const analyticsParamsSeen: Array<Record<string, unknown>> = [];
    const ridesParamsSeen: Array<Record<string, unknown>> = [];
    const allRides = Array.from({ length: 21 }, (_, idx) =>
      makeRideEarning(idx + 1),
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
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, makeSummary());
      }
      if (url.endsWith("/drivers/me/earnings/ledger")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith("/drivers/me/earnings/analytics")) {
        const params = (config.params ?? {}) as Record<string, unknown>;
        analyticsParamsSeen.push(params);
        return makeResponse(
          config,
          200,
          makeAnalytics(
            (params.granularity as "daily" | "weekly" | "monthly") ?? "daily",
          ),
        );
      }
      if (url.endsWith("/drivers/me/earnings/trips")) {
        const params = (config.params ?? {}) as Record<string, unknown>;
        ridesParamsSeen.push(params);
        if (failRidesOnce) {
          failRidesOnce = false;
          throw makeHttpError(config, 500, {
            detail: "Temporary ride earnings error.",
          });
        }
        const offset = Number(params.offset ?? 0);
        const limit = Number(params.limit ?? 20);
        const filtered = params.date_from ? allRides.slice(0, 1) : allRides;
        return makeResponse(config, 200, {
          items: filtered.slice(offset, offset + limit),
          total: filtered.length,
          limit,
          offset,
        });
      }
      throw new Error(`Unexpected call: ${config.method} ${url}`);
    };

    renderDriverEarnings();

    // Summary rendered
    expect(await screen.findByText("₹2,100.00")).toBeInTheDocument();
    expect(screen.getByText("₹4,200.00")).toBeInTheDocument();
    expect(screen.getByText("No ledger transactions recorded yet.")).toBeInTheDocument();

    // Switch to Period Analytics tab
    await user.click(screen.getByRole("tab", { name: "Period Analytics" }));
    expect(await screen.findByText("₹1,850.00")).toBeInTheDocument();
    expect(screen.getByText("9 rides · 6.0h")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Weekly" }));
    await waitFor(() => {
      expect(
        analyticsParamsSeen.some((p) => p.granularity === "weekly"),
      ).toBe(true);
    });

    // Switch to Ride-Wise Earnings tab -> hits 500 error (after 1 retry) -> Retry recovers
    await user.click(screen.getByRole("tab", { name: "Ride-Wise Earnings" }));
    const grossFares = await screen.findAllByText("₹270.00", {}, { timeout: 4000 });
    expect(grossFares.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText("-₹37.04")).toBeInTheDocument();
    expect(screen.getByText("₹162.96")).toBeInTheDocument();
    expect(screen.getByText("partially_refunded")).toBeInTheDocument();

    // Pagination Next
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => {
      expect(ridesParamsSeen.some((p) => p.offset === 20)).toBe(true);
    });

    // Date filter + Clear Filters
    fireEvent.change(screen.getByLabelText("Ride earnings date from"), {
      target: { value: "2026-12-31" },
    });
    await waitFor(() => {
      expect(
        ridesParamsSeen.some((p) => p.date_from === "2026-12-31"),
      ).toBe(true);
    });
    await user.click(screen.getByRole("button", { name: "Clear Filters" }));
    await waitFor(() => {
      expect(screen.getByLabelText("Ride earnings date from")).toHaveValue("");
    });
  });
});
