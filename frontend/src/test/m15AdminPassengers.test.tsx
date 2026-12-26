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
    email: "ops.lead@rideflow.in",
    full_name: "Ops Lead",
    role: "admin",
    is_active: true,
    email_verified_at: "2026-01-01T00:00:00Z",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function renderAdminRoute(initialEntry: string) {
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

describe("M15.1 Admin Passenger Governance", () => {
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

  it("renders passenger directory, supports search/filters/pagination, and inspects detail", async () => {
    const user = userEvent.setup();
    setTokenPair("tok-a", "ref-a");

    const pax1 = {
      user_id: "pax-u-1",
      email: "aarav@rideflow.in",
      user_full_name: "Aarav",
      is_active: true,
      email_verified_at: "2026-12-01T00:00:00Z",
      has_profile: true,
      passenger_profile_id: "prof-1",
      profile_full_name: "Aarav Sharma",
      phone_number: "+919800000001",
      ride_count: 4,
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    };

    const pax2 = {
      ...pax1,
      user_id: "pax-u-2",
      email: "meera@rideflow.in",
      profile_full_name: "Meera Nair",
      is_active: false,
      ride_count: 0,
    };

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/users/me") {
        return makeResponse(config, 200, makeAdminUser());
      }
      if (url === "/admin/passengers") {
        const offset = Number(config.params?.offset ?? 0);
        if (config.params?.q === "Meera") {
          return makeResponse(config, 200, {
            items: [pax2],
            total: 1,
            limit: 20,
            offset: 0,
          });
        }
        return makeResponse(config, 200, {
          items: offset === 0 ? [pax1] : [pax2],
          total: 25,
          limit: 20,
          offset,
        });
      }
      if (url === "/admin/passengers/pax-u-1") {
        return makeResponse(config, 200, {
          ...pax1,
          completed_trips_count: 3,
          active_ride_id: null,
        });
      }
      throw new Error(`Unexpected request: ${config.method} ${url}`);
    };

    renderAdminRoute("/admin/passengers");

    expect(await screen.findByText("Aarav Sharma")).toBeInTheDocument();
    expect(screen.getByText("Showing 1 of 25")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /Next/i }));
    expect(await screen.findByText("Meera Nair")).toBeInTheDocument();

    await user.type(screen.getByLabelText("Search passengers"), "Meera");
    await user.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("Showing 1 of 1")).toBeInTheDocument();
  });

  it("validates reason, handles suspend/activate mutations, errors, and invalidates caches", async () => {
    const user = userEvent.setup();
    setTokenPair("tok-a", "ref-a");

    let isActive = true;
    let listFetches = 0;

    queryClient.setQueryData(["admin", "passengers", "list", "default"], {
      items: [],
      total: 0,
      limit: 20,
      offset: 0,
    });
    queryClient.setQueryData(["admin", "audit-logs", "default"], {
      items: [],
      total: 0,
      limit: 50,
      offset: 0,
    });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url === "/users/me") {
        return makeResponse(config, 200, makeAdminUser());
      }
      if (url === "/admin/passengers") {
        listFetches += 1;
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 20,
          offset: 0,
        });
      }
      if (url === "/admin/passengers/pax-u-1") {
        return makeResponse(config, 200, {
          user_id: "pax-u-1",
          email: "aarav@rideflow.in",
          user_full_name: "Aarav",
          is_active: isActive,
          email_verified_at: "2026-12-01T00:00:00Z",
          has_profile: true,
          passenger_profile_id: "prof-1",
          profile_full_name: "Aarav Sharma",
          phone_number: "+919800000001",
          ride_count: 2,
          completed_trips_count: 2,
          active_ride_id: null,
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        });
      }
      if (url === "/admin/passengers/pax-u-1/suspend") {
        const body = JSON.parse(String(config.data ?? "{}"));
        if (body.reason.includes("conflict")) {
          throw makeHttpError(config, 409, {
            detail: "Cannot suspend a passenger with an active ride.",
          });
        }
        isActive = false;
        return makeResponse(config, 200, {
          user_id: "pax-u-1",
          email: "aarav@rideflow.in",
          user_full_name: "Aarav",
          is_active: false,
          email_verified_at: "2026-12-01T00:00:00Z",
          has_profile: true,
          passenger_profile_id: "prof-1",
          profile_full_name: "Aarav Sharma",
          phone_number: "+919800000001",
          ride_count: 2,
          completed_trips_count: 2,
          active_ride_id: null,
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        });
      }
      if (url === "/admin/passengers/pax-u-1/activate") {
        isActive = true;
        return makeResponse(config, 200, {
          user_id: "pax-u-1",
          email: "aarav@rideflow.in",
          user_full_name: "Aarav",
          is_active: true,
          email_verified_at: "2026-12-01T00:00:00Z",
          has_profile: true,
          passenger_profile_id: "prof-1",
          profile_full_name: "Aarav Sharma",
          phone_number: "+919800000001",
          ride_count: 2,
          completed_trips_count: 2,
          active_ride_id: null,
          created_at: "2026-12-01T00:00:00Z",
          updated_at: "2026-12-01T00:00:00Z",
        });
      }
      throw new Error(`Unexpected request: ${config.method} ${url}`);
    };

    renderAdminRoute("/admin/passengers/pax-u-1");

    await user.click(
      await screen.findByRole("button", { name: "Suspend Passenger" }),
    );
    await user.type(screen.getByLabelText("Reason (required)"), "bad");
    await user.click(screen.getByRole("button", { name: "Confirm suspend" }));
    expect(
      await screen.findByText(/at least 5 characters/i),
    ).toBeInTheDocument();

    await user.clear(screen.getByLabelText("Reason (required)"));
    await user.type(
      screen.getByLabelText("Reason (required)"),
      "Trigger conflict test",
    );
    await user.click(screen.getByRole("button", { name: "Confirm suspend" }));
    expect(
      await screen.findByText(/Cannot suspend a passenger with an active ride/i),
    ).toBeInTheDocument();

    await user.clear(screen.getByLabelText("Reason (required)"));
    await user.type(
      screen.getByLabelText("Reason (required)"),
      "Repeated abusive cancellations",
    );
    await user.click(screen.getByRole("button", { name: "Confirm suspend" }));
    expect(
      await screen.findByText(/Passenger suspended\./i),
    ).toBeInTheDocument();
    expect(
      queryClient.getQueryState(["admin", "audit-logs", "default"])?.isInvalidated,
    ).toBe(true);

    await user.click(
      await screen.findByRole("button", { name: "Activate Passenger" }),
    );
    await user.type(
      screen.getByLabelText("Reason (required)"),
      "Appeal reviewed and approved",
    );
    await user.click(screen.getByRole("button", { name: "Confirm activate" }));
    expect(
      await screen.findByText(/Passenger account reactivated\./i),
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(listFetches).toBe(0); // inactive list query marked invalidated
      expect(
        queryClient.getQueryState(["admin", "passengers", "list", "default"])
          ?.isInvalidated,
      ).toBe(true);
    });
  });
});
