import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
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
  return { data, status, statusText: String(status), headers: {}, config };
}

function renderAt(initialPath: string) {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialPath],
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

describe("RideFlow Public Landing Page", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    queryClient.clear();
    clearTokens();
    resetAuthInterceptorState();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    queryClient.clear();
  });

  it("renders redesigned landing page sections, RideFlow services, and mobile menu toggle", async () => {
    const user = userEvent.setup();
    renderAt("/");

    expect(
      await screen.findByRole("heading", { name: /your ride,.*your way\./i }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Fast, reliable and affordable rides at your doorstep."),
    ).toBeInTheDocument();

    // Actual supported RideFlow ride categories
    expect(screen.getByRole("heading", { name: "Standard" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Premium" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "XL" })).toBeInTheDocument();

    // Passenger & Driver CTAs
    expect(screen.getByRole("heading", { name: "Book your next ride" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Drive with RideFlow" })).toBeInTheDocument();

    // Mobile hamburger toggle
    const menuToggle = screen.getByRole("button", { name: "Open navigation menu" });
    expect(menuToggle).toHaveAttribute("aria-expanded", "false");
    await user.click(menuToggle);
    expect(
      screen.getByRole("button", { name: "Close navigation menu" }),
    ).toHaveAttribute("aria-expanded", "true");
  });

  it("validates hero booking inputs and routes unauthenticated users through /login preserving destination", async () => {
    const user = userEvent.setup();
    const { router } = renderAt("/");

    await screen.findByRole("button", { name: "Book Ride" });

    // Empty submission shows alert
    await user.click(screen.getByRole("button", { name: "Book Ride" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Please enter both a pickup location and a drop location.",
    );

    // Same pickup & dropoff shows alert
    await user.type(screen.getByLabelText("Pickup location"), "Indiranagar 100ft Rd, Bengaluru");
    await user.type(screen.getByLabelText("Drop location"), "Indiranagar 100ft Rd, Bengaluru");
    await user.click(screen.getByRole("button", { name: "Book Ride" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Pickup and drop locations must be different.",
    );

    // Valid submission redirects through /login preserving /passenger/book query params
    await user.clear(screen.getByLabelText("Drop location"));
    await user.type(screen.getByLabelText("Drop location"), "MG Road Metro Station, Bengaluru");
    await user.click(screen.getByRole("button", { name: "Book Ride" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
    const state = router.state.location.state as {
      from?: { pathname?: string; search?: string };
    };
    expect(state?.from?.pathname).toBe("/passenger/book");
    expect(state?.from?.search).toContain("pickupId=indiranagar");
    expect(state?.from?.search).toContain("dropoffId=mg-road");
  });

  it("navigates Become a Driver to /register?role=driver with Driver role pre-selected", async () => {
    const user = userEvent.setup();
    const { router } = renderAt("/");

    const driverLinks = await screen.findAllByRole("link", {
      name: "Become a Driver",
    });
    expect(driverLinks.length).toBeGreaterThanOrEqual(1);
    await user.click(driverLinks[0]);

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/register");
      expect(router.state.location.search).toBe("?role=driver");
    });

    expect(screen.getByRole("button", { name: "Driver" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
  });

  it("redirects authenticated passengers from / directly to /passenger", async () => {
    setTokenPair("pax-access-token", "pax-refresh-token");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, {
          id: "usr-pax-1",
          email: "ananya@rideflow.in",
          role: "passenger",
          is_active: true,
          created_at: "2026-01-01T00:00:00Z",
          updated_at: "2026-01-01T00:00:00Z",
        });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
    };

    const { router } = renderAt("/");

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/passenger");
    });
  });
});
