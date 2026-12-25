import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  AxiosError,
  AxiosHeaders,
  type AxiosAdapter,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import { RouterProvider, createMemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { apiClient, resetAuthInterceptorState } from "@/api/client";
import { queryClient } from "@/app/queryClient";
import { appRoutes } from "@/app/router";
import { AuthProvider } from "@/auth/AuthContext";
import {
  clearTokens,
  getAccessToken,
  getRefreshToken,
} from "@/auth/tokenStorage";
import type { UserRole } from "@/types/common";

function makeResponse<T>(
  config: InternalAxiosRequestConfig,
  status: number,
  data: T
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
  data: T
): AxiosError<T> {
  return new AxiosError(
    `Request failed with status ${status}`,
    "ERR_BAD_REQUEST",
    config,
    null,
    makeResponse(config, status, data)
  );
}

function makeUser(role: UserRole, email: string) {
  return {
    id: `user-${role}-1`,
    email,
    role,
    is_active: true,
    created_at: "2026-12-13T00:00:00Z",
    updated_at: "2026-12-13T00:00:00Z",
  };
}

function renderWithRouter(initialEntries: string[]) {
  const router = createMemoryRouter(appRoutes, { initialEntries });
  const utils = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>
  );
  return { ...utils, router };
}

describe("RideFlow Frontend Authentication Flows", () => {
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
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it("handles login success, password visibility toggle, and login failure", async () => {
    const user = userEvent.setup();
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/login")) {
        const body = JSON.parse(String(config.data)) as {
          email: string;
          password: string;
        };
        if (body.password === "wrongpass") {
          throw makeHttpError(config, 401, {
            detail: "Invalid email or password.",
          });
        }
        return makeResponse(config, 200, {
          access_token: "acc-login-1",
          refresh_token: "ref-login-1",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(
          config,
          200,
          makeUser("passenger", "ananya@rideflow.in")
        );
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router } = renderWithRouter(["/login"]);

    const passwordInput = screen.getByLabelText("Password");
    expect(passwordInput).toHaveAttribute("type", "password");
    await user.click(screen.getByLabelText("Toggle password visibility"));
    expect(passwordInput).toHaveAttribute("type", "text");

    await user.type(screen.getByLabelText("Email address"), "ananya@rideflow.in");
    await user.type(passwordInput, "wrongpass");
    await user.click(screen.getByRole("button", { name: "Sign In" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Invalid email or password."
    );
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();

    await user.clear(passwordInput);
    await user.type(passwordInput, "validpass123");
    await user.click(screen.getByRole("button", { name: "Sign In" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/passenger");
    });
    expect(
      await screen.findByText("Passenger Workspace")
    ).toBeInTheDocument();
    expect(getAccessToken()).toBe("acc-login-1");
    expect(getRefreshToken()).toBe("ref-login-1");
    expect(window.localStorage.length).toBe(0);
  });

  it("chains register -> login -> passenger profile upsert and driver profile creation", async () => {
    const user = userEvent.setup();
    const callOrder: string[] = [];

    const adapter: AxiosAdapter = async (config) => {
      const url = config.url ?? "";
      callOrder.push(`${config.method?.toUpperCase()} ${url}`);

      if (url.endsWith("/auth/register")) {
        const body = JSON.parse(String(config.data)) as {
          email: string;
          role: UserRole;
        };
        expect(body).not.toHaveProperty("full_name");
        expect(body).not.toHaveProperty("phone_number");
        return makeResponse(config, 201, makeUser(body.role, body.email));
      }
      if (url.endsWith("/auth/login")) {
        return makeResponse(config, 200, {
          access_token: "acc-reg-1",
          refresh_token: "ref-reg-1",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(
          config,
          200,
          makeUser("driver", "vikram@rideflow.in")
        );
      }
      if (url.endsWith("/drivers/me/profile") && config.method === "post") {
        const body = JSON.parse(String(config.data)) as {
          full_name: string;
          phone_number: string;
        };
        expect(body.full_name).toBe("Vikram Rao");
        expect(body.phone_number).toBe("+919845012345");
        return makeResponse(config, 201, {
          id: "drv-1",
          user_id: "user-driver-1",
          full_name: body.full_name,
          phone_number: body.phone_number,
          onboarding_status: "incomplete",
          approval_status: "pending",
          availability_status: "offline",
        });
      }
      if (url.endsWith("/drivers/me/profile") && config.method === "get") {
        return makeResponse(config, 200, {
          id: "drv-1",
          user_id: "user-driver-1",
          full_name: "Vikram Rao",
          phone_number: "+919845012345",
          onboarding_status: "incomplete",
          approval_status: "pending",
          availability_status: "offline",
        });
      }
      if (url.endsWith("/drivers/me/availability")) {
        return makeResponse(config, 200, {
          availability_status: "offline",
          approval_status: "pending",
          onboarding_status: "incomplete",
          can_go_online: false,
          blockers: ["Complete onboarding"],
        });
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "driver-1",
          currency: "INR",
          lifetime_earned_paise: 0,
          pending_earnings_paise: 0,
          available_balance_paise: 0,
          reserved_payout_paise: 0,
          settled_payout_paise: 0,
          deficit_paise: 0,
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/notifications")) {
        return makeResponse(config, 200, {
          total: 0,
          unread_count: 0,
          limit: 20,
          offset: 0,
          items: [],
        });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    apiClient.defaults.adapter = adapter;

    const { router } = renderWithRouter(["/register"]);

    await user.click(screen.getByRole("button", { name: "Driver" }));
    await user.type(screen.getByLabelText("Full name"), "Vikram Rao");
    await user.type(screen.getByLabelText("Email address"), "vikram@rideflow.in");
    await user.type(screen.getByLabelText("Phone number"), "+919845012345");
    await user.type(screen.getByLabelText("Password"), "securepass8");
    await user.click(screen.getByRole("button", { name: "Create Account" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/driver");
    });
    expect(await screen.findByText(/Welcome back, Vikram Rao/i)).toBeInTheDocument();
    expect(callOrder.slice(0, 4)).toEqual([
      "POST /auth/register",
      "POST /auth/login",
      "GET /users/me",
      "POST /drivers/me/profile",
    ]);
  });

  it("keeps user authenticated on profile bootstrap partial failure and retries profile without re-registering", async () => {
    const user = userEvent.setup();
    let registerCalls = 0;
    let profileAttempts = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/register")) {
        registerCalls += 1;
        return makeResponse(
          config,
          201,
          makeUser("passenger", "ananya@rideflow.in")
        );
      }
      if (url.endsWith("/auth/login")) {
        return makeResponse(config, 200, {
          access_token: "acc-partial-1",
          refresh_token: "ref-partial-1",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(
          config,
          200,
          makeUser("passenger", "ananya@rideflow.in")
        );
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        profileAttempts += 1;
        if (profileAttempts === 1) {
          throw makeHttpError(config, 409, {
            detail: "Phone number already registered to another profile.",
          });
        }
        return makeResponse(config, 201, {
          id: "pax-1",
          user_id: "user-passenger-1",
          full_name: "Ananya Sharma",
          phone_number: "+919845099999",
          emergency_contact_name: null,
          emergency_contact_phone: null,
          default_pickup_notes: null,
          created_at: "2026-12-13T00:00:00Z",
          updated_at: "2026-12-13T00:00:00Z",
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router } = renderWithRouter(["/register"]);

    await user.type(screen.getByLabelText("Full name"), "Ananya Sharma");
    await user.type(screen.getByLabelText("Email address"), "ananya@rideflow.in");
    await user.type(screen.getByLabelText("Phone number"), "+919845011111");
    await user.type(screen.getByLabelText("Password"), "securepass8");
    await user.click(screen.getByRole("button", { name: "Create Account" }));

    expect(await screen.findByText("Complete your profile")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Phone number already registered to another profile."
    );
    expect(getAccessToken()).toBe("acc-partial-1");
    expect(registerCalls).toBe(1);

    const retryPhone = screen.getByLabelText("Phone number");
    await user.clear(retryPhone);
    await user.type(retryPhone, "+919845099999");
    await user.click(
      screen.getByRole("button", { name: "Retry Profile Setup" })
    );

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/passenger");
    });
    expect(registerCalls).toBe(1);
    expect(profileAttempts).toBe(2);
  });

  it("restores session after reload using sessionStorage refresh token", async () => {
    window.sessionStorage.setItem("rideflow.refresh_token", "saved-refresh-1");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/refresh")) {
        const body = JSON.parse(String(config.data)) as {
          refresh_token: string;
        };
        expect(body.refresh_token).toBe("saved-refresh-1");
        return makeResponse(config, 200, {
          access_token: "restored-acc-2",
          refresh_token: "rotated-ref-2",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        expect(config.headers instanceof AxiosHeaders ? config.headers.get("Authorization") : "").toBe(
          "Bearer restored-acc-2"
        );
        return makeResponse(
          config,
          200,
          makeUser("passenger", "ananya@rideflow.in")
        );
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderWithRouter(["/passenger"]);

    expect(
      await screen.findByText("Passenger Workspace")
    ).toBeInTheDocument();
    expect(getAccessToken()).toBe("restored-acc-2");
    expect(getRefreshToken()).toBe("rotated-ref-2");
  });

  it("rejects non-admin login on admin portal, revokes issued refresh token, and allows admin login", async () => {
    const user = userEvent.setup();
    const logoutTokens: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/login")) {
        const body = JSON.parse(String(config.data)) as { email: string };
        const isAdmin = body.email.startsWith("admin");
        return makeResponse(config, 200, {
          access_token: isAdmin ? "admin-acc" : "nonadmin-acc",
          refresh_token: isAdmin ? "admin-ref" : "nonadmin-ref",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        const auth = String(
          config.headers instanceof AxiosHeaders
            ? config.headers.get("Authorization")
            : ""
        );
        return makeResponse(
          config,
          200,
          auth === "Bearer admin-acc"
            ? makeUser("admin", "admin@rideflow.in")
            : makeUser("passenger", "user@rideflow.in")
        );
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "admin_access_granted",
          user_id: "user-admin-1",
          role: "admin",
        });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "user-admin-1",
          role: "admin",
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
        return makeResponse(config, 200, { items: [], total: 0, limit: 10, offset: 0 });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/auth/logout")) {
        const body = JSON.parse(String(config.data)) as {
          refresh_token: string;
        };
        logoutTokens.push(body.refresh_token);
        return makeResponse(config, 200, {
          message: "Logged out successfully.",
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router } = renderWithRouter(["/admin/login"]);

    await user.type(
      screen.getByLabelText("Admin email address"),
      "user@rideflow.in"
    );
    await user.type(screen.getByLabelText("Password"), "secret123");
    await user.click(screen.getByRole("button", { name: "Sign In to Console" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Administrator access required"
    );
    expect(logoutTokens).toEqual(["nonadmin-ref"]);
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
    expect(router.state.location.pathname).toBe("/admin/login");

    await user.clear(screen.getByLabelText("Admin email address"));
    await user.type(
      screen.getByLabelText("Admin email address"),
      "admin@rideflow.in"
    );
    await user.click(screen.getByRole("button", { name: "Sign In to Console" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/admin");
    });
    expect(
      await screen.findByText("Operations Overview")
    ).toBeInTheDocument();
  });

  it("revokes refresh token, clears tokens & TanStack Query cache on logout", async () => {
    const user = userEvent.setup();
    window.sessionStorage.setItem("rideflow.refresh_token", "active-ref-1");
    queryClient.setQueryData(["sample-rides"], [{ id: "trip-1" }]);

    let logoutPayload: string | null = null;
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/refresh")) {
        return makeResponse(config, 200, {
          access_token: "active-acc-2",
          refresh_token: "active-ref-2",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(
          config,
          200,
          makeUser("passenger", "ananya@rideflow.in")
        );
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "user-admin-1",
          role: "admin",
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
        return makeResponse(config, 200, { items: [], total: 0, limit: 10, offset: 0 });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/auth/logout")) {
        logoutPayload = (JSON.parse(String(config.data)) as { refresh_token: string })
          .refresh_token;
        return makeResponse(config, 200, {
          message: "Logged out successfully.",
        });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router } = renderWithRouter(["/passenger"]);

    await screen.findByText("Passenger Workspace");
    expect(queryClient.getQueryData(["sample-rides"])).toBeDefined();

    await user.click(screen.getByRole("button", { name: "Sign Out" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(logoutPayload).toBe("active-ref-2");
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
    expect(queryClient.getQueryData(["sample-rides"])).toBeUndefined();
  });

  it("enforces role route guards and preserves authorized intended destinations", async () => {
    const user = userEvent.setup();

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/login")) {
        return makeResponse(config, 200, {
          access_token: "pax-acc",
          refresh_token: "pax-ref",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(
          config,
          200,
          makeUser("passenger", "ananya@rideflow.in")
        );
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    // Unauthenticated passenger route redirects to /login and preserves /passenger/trips
    const { router } = renderWithRouter(["/passenger/trips"]);

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });

    await user.type(screen.getByLabelText("Email address"), "ananya@rideflow.in");
    await user.type(screen.getByLabelText("Password"), "secret123");
    await user.click(screen.getByRole("button", { name: "Sign In" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/passenger/trips");
    });

    // Authenticated passenger attempting /admin or /driver gets redirected to /passenger
    await act(async () => {
      await router.navigate("/admin");
    });
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/passenger");
    });

    await act(async () => {
      await router.navigate("/driver");
    });
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/passenger");
    });
  });

  it("enforces driver and admin role route redirects", async () => {
    window.sessionStorage.setItem("rideflow.refresh_token", "drv-ref-1");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/refresh")) {
        return makeResponse(config, 200, {
          access_token: "drv-acc-2",
          refresh_token: "drv-ref-2",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver", "vikram@rideflow.in"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        throw makeHttpError(config, 404, { detail: "Driver profile not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/notifications")) {
        return makeResponse(config, 200, {
          total: 0,
          unread_count: 0,
          limit: 20,
          offset: 0,
          items: [],
        });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router: driverRouter, unmount } = renderWithRouter(["/passenger"]);
    await waitFor(() => {
      expect(driverRouter.state.location.pathname).toBe("/driver");
    });
    await act(async () => {
      await driverRouter.navigate("/admin");
    });
    await waitFor(() => {
      expect(driverRouter.state.location.pathname).toBe("/driver");
    });
    unmount();

    clearTokens();
    resetAuthInterceptorState();
    window.sessionStorage.setItem("rideflow.refresh_token", "adm-ref-1");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/refresh")) {
        return makeResponse(config, 200, {
          access_token: "adm-acc-2",
          refresh_token: "adm-ref-2",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin", "admin@rideflow.in"));
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router: adminRouter } = renderWithRouter(["/driver"]);
    await waitFor(() => {
      expect(adminRouter.state.location.pathname).toBe("/admin");
    });
    await act(async () => {
      await adminRouter.navigate("/passenger");
    });
    await waitFor(() => {
      expect(adminRouter.state.location.pathname).toBe("/admin");
    });
  });

  it("redirects unauthenticated admin route visits to /admin/login", async () => {
    const { router } = renderWithRouter(["/admin/payouts"]);
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/admin/login");
    });
    expect(
      await screen.findByText("Operations Console Sign In")
    ).toBeInTheDocument();
  });
});
