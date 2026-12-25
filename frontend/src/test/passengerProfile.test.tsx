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
import {
  getPassengerProfile,
  patchPassengerProfile,
  upsertPassengerProfile,
} from "@/api/passenger/profile";
import { getUnreadNotificationsCount } from "@/api/passenger/notifications";
import { queryClient } from "@/app/queryClient";
import { appRoutes } from "@/app/router";
import { AuthProvider } from "@/auth/AuthContext";
import { clearTokens, setTokenPair } from "@/auth/tokenStorage";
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

function makeUser(role: UserRole = "passenger") {
  return {
    id: "usr-90412",
    email: "ananya.sharma@rideflow.in",
    role,
    is_active: true,
    created_at: "2026-03-14T10:00:00Z",
    updated_at: "2026-03-14T10:00:00Z",
  };
}

function makeProfile(overrides: Record<string, unknown> = {}) {
  return {
    id: "pax-1001",
    user_id: "usr-90412",
    full_name: "Ananya Sharma",
    phone_number: "+919845012345",
    emergency_contact_name: "Rohan Sharma",
    emergency_contact_phone: "+919845054321",
    default_pickup_notes: "Near Gate 2",
    created_at: "2026-03-14T10:00:00Z",
    updated_at: "2026-03-15T10:00:00Z",
    ...overrides,
  };
}

function renderPassengerRoute(initialEntry = "/passenger/profile") {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialEntry],
  });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>
  );
  return { ...result, router };
}

describe("M12.3A Passenger API Clients, Layout & Profile Page", () => {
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

  it("calls passenger profile and unread notification API endpoints with exact paths", async () => {
    setTokenPair("acc-1", "ref-1");
    const calls: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      calls.push(`${method} ${url}`);

      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (method === "PUT" && url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 201, makeProfile());
      }
      if (method === "PATCH" && url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(
          config,
          200,
          makeProfile({ full_name: "Ananya S." })
        );
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 3 });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const profile = await getPassengerProfile();
    expect(profile.full_name).toBe("Ananya Sharma");

    const upserted = await upsertPassengerProfile({
      full_name: "Ananya Sharma",
      phone_number: "+919845012345",
    });
    expect(upserted.id).toBe("pax-1001");

    const patched = await patchPassengerProfile({ full_name: "Ananya S." });
    expect(patched.full_name).toBe("Ananya S.");

    const unread = await getUnreadNotificationsCount();
    expect(unread.unread_count).toBe(3);

    expect(calls).toEqual([
      "GET /users/me/passenger-profile",
      "PUT /users/me/passenger-profile",
      "PATCH /users/me/passenger-profile",
      "GET /notifications/unread-count",
    ]);
  });

  it("loads passenger profile, renders unread badge, validates edits, and updates via PATCH", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let patchCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 2 });
      }
      if (method === "PATCH" && url.endsWith("/users/me/passenger-profile")) {
        patchCalls += 1;
        const body = JSON.parse(String(config.data)) as {
          full_name?: string;
          phone_number?: string | null;
        };
        if (body.phone_number === "+919999999999") {
          throw makeHttpError(config, 409, {
            detail: "Phone number already registered to another profile.",
          });
        }
        return makeResponse(
          config,
          200,
          makeProfile({ full_name: body.full_name ?? "Ananya Sharma" })
        );
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderPassengerRoute("/passenger/profile");

    expect(await screen.findByText("Passenger Profile")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Ananya Sharma")).toBeInTheDocument();
    expect(screen.getByDisplayValue("+919845012345")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Near Gate 2")).toBeInTheDocument();
    expect(screen.getByLabelText("Notifications (2 unread)")).toBeInTheDocument();
    expect(
      screen.getByText("Account Security & Verification")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Passenger Wallet Unavailable")
    ).toBeInTheDocument();

    // Client-side validation: invalid E.164 phone
    const phoneInput = screen.getByLabelText("Phone number");
    await user.clear(phoneInput);
    await user.type(phoneInput, "9845012345");
    await user.click(screen.getByRole("button", { name: "Save Profile" }));

    expect(
      await screen.findByText(
        "Phone number must be in E.164 format (e.g. +919845012345)."
      )
    ).toBeInTheDocument();
    expect(patchCalls).toBe(0);

    // Server-side 409 conflict error surfaced clearly
    await user.clear(phoneInput);
    await user.type(phoneInput, "+919999999999");
    await user.click(screen.getByRole("button", { name: "Save Profile" }));

    expect(
      await screen.findByText(
        "Phone number already registered to another profile."
      )
    ).toBeInTheDocument();

    // Valid update via PATCH
    await user.clear(phoneInput);
    await user.type(phoneInput, "+919845012345");
    const nameInput = screen.getByLabelText("Full name");
    await user.clear(nameInput);
    await user.type(nameInput, "Ananya S.");
    await user.click(screen.getByRole("button", { name: "Save Profile" }));

    expect(
      await screen.findByText("Passenger profile updated successfully.")
    ).toBeInTheDocument();
    expect(patchCalls).toBe(2);
  });

  it("handles 404 missing passenger profile with recoverable PUT creation flow", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let putCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        throw makeHttpError(config, 404, {
          detail: "Passenger profile not found.",
        });
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "PUT" && url.endsWith("/users/me/passenger-profile")) {
        putCalls += 1;
        const body = JSON.parse(String(config.data)) as {
          full_name: string;
          phone_number: string | null;
        };
        return makeResponse(
          config,
          201,
          makeProfile({
            full_name: body.full_name,
            phone_number: body.phone_number,
          })
        );
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderPassengerRoute("/passenger/profile");

    expect(
      await screen.findByText("Complete your passenger profile")
    ).toBeInTheDocument();

    await user.type(screen.getByLabelText("Full name"), "Priya Nair");
    await user.type(screen.getByLabelText("Phone number"), "+919845077777");
    await user.click(screen.getByRole("button", { name: "Create Profile" }));

    expect(
      await screen.findByText("Passenger profile created successfully.")
    ).toBeInTheDocument();
    expect(putCalls).toBe(1);
  });

  it("opens and cancels account deactivation confirmation without calling deactivate endpoint", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let deactivateCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "POST" && url.endsWith("/users/me/deactivate")) {
        deactivateCalls += 1;
        return makeResponse(config, 200, {
          message: "Account deactivated successfully.",
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderPassengerRoute("/passenger/profile");

    await screen.findByText("Passenger Profile");
    await user.click(
      screen.getByRole("button", { name: "Deactivate Account" })
    );

    expect(
      await screen.findByText(
        "Confirm account deactivation? Active trips must be completed first."
      )
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Cancel" }));

    await waitFor(() => {
      expect(
        screen.queryByText(
          "Confirm account deactivation? Active trips must be completed first."
        )
      ).not.toBeInTheDocument();
    });
    expect(deactivateCalls).toBe(0);
  });

  it("opens and closes responsive mobile navigation drawer", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        return makeResponse(config, 200, makeProfile());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 1 });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    renderPassengerRoute("/passenger/profile");
    await screen.findByText("Passenger Profile");

    await user.click(
      screen.getByRole("button", { name: "Open navigation menu" })
    );
    expect(
      await screen.findByRole("dialog", { name: "Passenger navigation drawer" })
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Close navigation menu" })
    );
    await waitFor(() => {
      expect(
        screen.queryByRole("dialog", { name: "Passenger navigation drawer" })
      ).not.toBeInTheDocument();
    });
  });

  it("protects /passenger/profile from unauthenticated, driver, and admin users", async () => {
    // 1. Unauthenticated -> /login
    const { router: unauthRouter, unmount: unmount1 } = renderPassengerRoute(
      "/passenger/profile"
    );
    await waitFor(() => {
      expect(unauthRouter.state.location.pathname).toBe("/login");
    });
    unmount1();

    // 2. Driver -> /driver
    setTokenPair("drv-acc", "drv-ref");
    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };
    const { router: drvRouter, unmount: unmount2 } = renderPassengerRoute(
      "/passenger/profile"
    );
    await waitFor(() => {
      expect(drvRouter.state.location.pathname).toBe("/driver");
    });
    unmount2();

    // 3. Admin -> /admin
    clearTokens();
    resetAuthInterceptorState();
    setTokenPair("adm-acc", "adm-ref");
    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
      }
      throw new Error(`Unexpected call: ${config.url}`);
    };
    const { router: admRouter } = renderPassengerRoute("/passenger/profile");
    await waitFor(() => {
      expect(admRouter.state.location.pathname).toBe("/admin");
    });
  });
});
