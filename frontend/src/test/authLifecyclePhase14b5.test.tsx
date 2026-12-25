import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  AxiosError,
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
  setTokenPair,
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

function makeUser(
  role: UserRole,
  email: string,
  overrides: Partial<{
    full_name: string | null;
    email_verified_at: string | null;
  }> = {}
) {
  return {
    id: `user-${role}-1`,
    email,
    full_name: overrides.full_name ?? null,
    role,
    is_active: true,
    email_verified_at: overrides.email_verified_at ?? null,
    created_at: "2026-12-24T00:00:00Z",
    updated_at: "2026-12-24T00:00:00Z",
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

describe("RideFlow M14B.5 Auth Lifecycle & User Identity UI", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    clearTokens();
    queryClient.clear();
    resetAuthInterceptorState();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    queryClient.clear();
    resetAuthInterceptorState();
  });

  it("handles forgot-password validation, 202 acknowledgement, and 429 error", async () => {
    let callCount = 0;
    const adapter: AxiosAdapter = async (config) => {
      if (config.url === "/auth/forgot-password") {
        callCount += 1;
        if (callCount === 1) {
          return makeResponse(config, 202, {
            message:
              "If an active account exists for that email, password reset instructions have been sent.",
          });
        }
        throw makeHttpError(config, 429, {
          detail: "Rate limit exceeded. Please try again later.",
        });
      }
      throw makeHttpError(config, 404, { detail: "Unexpected route" });
    };
    apiClient.defaults.adapter = adapter;

    const user = userEvent.setup();
    renderWithRouter(["/forgot-password"]);

    await user.type(screen.getByLabelText("Email address"), "Alice@Example.com");
    await user.click(screen.getByRole("button", { name: "Send Reset Link" }));

    expect(
      await screen.findByText(/password reset instructions have been sent/i)
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Send Reset Link" }));
    expect(
      await screen.findByText(/Rate limit exceeded/i)
    ).toBeInTheDocument();
  });

  it("handles reset-password query token, validation, 400 error, and success", async () => {
    let failOnce = true;
    const capturedBodies: Array<Record<string, unknown>> = [];
    const adapter: AxiosAdapter = async (config) => {
      if (config.url === "/auth/reset-password") {
        capturedBodies.push(JSON.parse(String(config.data)));
        if (failOnce) {
          failOnce = false;
          throw makeHttpError(config, 400, {
            detail: "Invalid or expired password reset token.",
          });
        }
        return makeResponse(config, 200, {
          message: "Password has been reset successfully. Please sign in again.",
        });
      }
      throw makeHttpError(config, 404, { detail: "Unexpected route" });
    };
    apiClient.defaults.adapter = adapter;

    const user = userEvent.setup();
    renderWithRouter(["/reset-password?token=tok-abc-123"]);

    expect(screen.getByLabelText("Reset token")).toHaveValue("tok-abc-123");

    await user.type(screen.getByLabelText("New password"), "new-secure-88");
    await user.type(screen.getByLabelText("Confirm new password"), "new-secure-88");
    await user.click(screen.getByRole("button", { name: "Reset Password" }));

    expect(
      await screen.findByText("Invalid or expired password reset token.")
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Reset Password" }));
    expect(
      await screen.findByText(/Password has been reset successfully/i)
    ).toBeInTheDocument();
    expect(capturedBodies[1]).toEqual({
      token: "tok-abc-123",
      new_password: "new-secure-88",
    });
  });

  it("auto-verifies email token on /verify-email and supports resend on error", async () => {
    let verifyCalls = 0;
    const adapter: AxiosAdapter = async (config) => {
      if (config.url === "/auth/verify-email") {
        verifyCalls += 1;
        const body = JSON.parse(String(config.data));
        if (body.token === "good-token") {
          return makeResponse(config, 200, {
            message: "Email verified successfully.",
            email_verified_at: "2026-12-24T12:00:00Z",
          });
        }
        throw makeHttpError(config, 400, {
          detail: "Invalid or expired email verification token.",
        });
      }
      if (config.url === "/auth/resend-verification") {
        return makeResponse(config, 202, {
          message:
            "If an active unverified account exists for that email, a verification email has been sent.",
        });
      }
      throw makeHttpError(config, 404, { detail: "Unexpected route" });
    };
    apiClient.defaults.adapter = adapter;

    const { unmount } = renderWithRouter(["/verify-email?token=good-token"]);
    expect(
      await screen.findByText("Email verified successfully.")
    ).toBeInTheDocument();
    expect(verifyCalls).toBe(1);
    unmount();

    const user = userEvent.setup();
    renderWithRouter(["/verify-email?token=bad-token"]);
    expect(
      await screen.findByText("Invalid or expired email verification token.")
    ).toBeInTheDocument();

    await user.type(
      screen.getByLabelText("Email address"),
      "user@rideflow.example.com"
    );
    await user.click(
      screen.getByRole("button", { name: "Resend Verification Email" })
    );
    expect(
      await screen.findByText(/verification email has been sent/i)
    ).toBeInTheDocument();
  });

  it("shows unverified status, resends verification, and changes password on PassengerProfilePage", async () => {
    const paxUser = makeUser("passenger", "pax@rideflow.example.com", {
      email_verified_at: null,
    });
    setTokenPair("pax-access", "pax-refresh");

    let failWrongPw = true;
    const adapter: AxiosAdapter = async (config) => {
      if (config.url === "/users/me" && config.method === "get") {
        return makeResponse(config, 200, paxUser);
      }
      if (config.url === "/users/me/passenger-profile" && config.method === "get") {
        return makeResponse(config, 200, {
          id: "pp-1",
          user_id: paxUser.id,
          full_name: "Asha Rao",
          phone_number: "+919845012345",
          emergency_contact_name: null,
          emergency_contact_phone: null,
          default_pickup_notes: null,
          created_at: "2026-12-24T00:00:00Z",
          updated_at: "2026-12-24T00:00:00Z",
        });
      }
      if (config.url === "/auth/resend-verification") {
        return makeResponse(config, 202, {
          message:
            "If an active unverified account exists for that email, a verification email has been sent.",
        });
      }
      if (config.url === "/auth/refresh") {
        return makeResponse(config, 200, {
          access_token: "pax-access-2",
          refresh_token: "pax-refresh-2",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      if (config.url === "/auth/change-password") {
        if (failWrongPw) {
          failWrongPw = false;
          throw makeHttpError(config, 401, {
            detail: "Current password is incorrect.",
          });
        }
        return makeResponse(config, 200, {
          message: "Password updated successfully. Please sign in again.",
          sessions_revoked: 1,
        });
      }
      throw makeHttpError(config, 404, { detail: `Unexpected ${config.url}` });
    };
    apiClient.defaults.adapter = adapter;

    const user = userEvent.setup();
    const { router } = renderWithRouter(["/passenger/profile"]);

    expect(await screen.findByText("Unverified")).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Resend Verification Email" })
    );
    expect(
      await screen.findByText(/verification email has been sent/i)
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Current Password"), "old-pass-88");
    await user.type(screen.getByLabelText("New Password"), "new-pass-88");
    await user.type(screen.getByLabelText("Confirm New Password"), "new-pass-88");
    await user.click(screen.getByRole("button", { name: "Update Password" }));

    expect(
      await screen.findByText("Current password is incorrect.")
    ).toBeInTheDocument();
    expect(getAccessToken()).toBe("pax-access");

    await user.click(screen.getByRole("button", { name: "Update Password" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
    expect(
      await screen.findByText(/Password updated successfully/i)
    ).toBeInTheDocument();
  });

  it("shows Verified badge on DriverProfilePage and updates Admin full_name via PATCH /users/me", async () => {
    const drvUser = makeUser("driver", "drv@rideflow.example.com", {
      email_verified_at: "2026-12-24T10:00:00Z",
    });
    setTokenPair("drv-access", "drv-refresh");

    const drvAdapter: AxiosAdapter = async (config) => {
      if (config.url === "/users/me" && config.method === "get") {
        return makeResponse(config, 200, drvUser);
      }
      if (config.url === "/drivers/me/profile") {
        return makeResponse(config, 200, {
          id: "dp-1",
          user_id: drvUser.id,
          full_name: "Vikram Singh",
          phone_number: "+919845099999",
          approval_status: "approved",
          onboarding_status: "completed",
          city: "Bengaluru",
          license_number: "KA0120200012345",
          license_expiry_date: "2030-01-01",
        });
      }
      if (config.url === "/drivers/me/vehicles") {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          primary_vehicle_id: null,
        });
      }
      if (config.url === "/drivers/me/availability") {
        return makeResponse(config, 200, {
          availability_status: "offline",
          can_go_online: true,
          blockers: [],
        });
      }
      if (config.url === "/notifications/unread-count") {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      throw makeHttpError(config, 404, { detail: `Unexpected ${config.url}` });
    };
    apiClient.defaults.adapter = drvAdapter;

    const { unmount } = renderWithRouter(["/driver/profile"]);
    expect(await screen.findByText("Verified")).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Resend Verification Email" })
    ).not.toBeInTheDocument();
    unmount();

    // Admin profile PATCH /users/me + change-password redirect to /admin/login
    queryClient.clear();
    let adminUser = makeUser("admin", "admin@rideflow.example.com", {
      full_name: null,
      email_verified_at: "2026-12-24T11:00:00Z",
    });
    setTokenPair("adm-access", "adm-refresh");

    const admAdapter: AxiosAdapter = async (config) => {
      if (config.url === "/users/me" && config.method === "get") {
        return makeResponse(config, 200, adminUser);
      }
      if (config.url === "/users/me" && config.method === "patch") {
        const body = JSON.parse(String(config.data));
        adminUser = { ...adminUser, full_name: body.full_name };
        return makeResponse(config, 200, adminUser);
      }
      if (config.url === "/admin/status") {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: adminUser.id,
          role: "admin",
        });
      }
      throw makeHttpError(config, 404, { detail: `Unexpected ${config.url}` });
    };
    apiClient.defaults.adapter = admAdapter;

    const user = userEvent.setup();
    renderWithRouter(["/admin/profile"]);

    const nameInput = await screen.findByLabelText("Full Name");
    await user.type(nameInput, "Prince Kumar");
    await user.click(screen.getByRole("button", { name: "Save Display Name" }));

    expect(await screen.findByText("Display name updated.")).toBeInTheDocument();
    expect(await screen.findByText("Prince Kumar")).toBeInTheDocument();
  });
});
