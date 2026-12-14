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
import type { DriverProfileRead, VehicleRead } from "@/types/driver";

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

function makeUser(role: "passenger" | "driver" | "admin" = "driver") {
  return {
    id: "usr-drv-1",
    email: "arjun.nair@rideflow.in",
    role,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeDriverProfile(
  overrides: Partial<DriverProfileRead> = {},
): DriverProfileRead {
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
    created_at: "2026-01-15T10:00:00Z",
    updated_at: "2026-02-02T10:00:00Z",
    ...overrides,
  };
}

function makeVehicle(overrides: Partial<VehicleRead> = {}): VehicleRead {
  return {
    id: "veh-1",
    driver_profile_id: "drv-prof-1",
    make: "Hyundai",
    model: "Aura SX",
    year: 2022,
    color: "White",
    vehicle_type: "sedan",
    registration_number: "KA-01-MN-4821",
    vin: null,
    seating_capacity: 4,
    is_primary: true,
    is_active: true,
    verification_status: "verified",
    rejection_reason: null,
    suspension_reason: null,
    reviewed_at: "2026-02-02T10:00:00Z",
    is_eligible_for_dispatch: true,
    created_at: "2026-01-15T10:00:00Z",
    updated_at: "2026-02-02T10:00:00Z",
    ...overrides,
  };
}

function renderDriverRoute(initialEntry = "/driver") {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialEntry],
  });
  const result = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return { ...result, router };
}

describe("M12.4A Driver Shell, Onboarding, Vehicles & Profile", () => {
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

  it("enforces driver route protection for unauthenticated and passenger users", async () => {
    const { router: unauthRouter, unmount } = renderDriverRoute("/driver/vehicles");
    await waitFor(() => {
      expect(unauthRouter.state.location.pathname).toBe("/login");
    });
    unmount();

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
      if (url.endsWith("/rides")) {
        return makeResponse(config, 200, { total: 0, limit: 10, offset: 0, items: [] });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router: paxRouter } = renderDriverRoute("/driver/onboarding");
    await waitFor(() => {
      expect(paxRouter.state.location.pathname).toBe("/passenger");
    });
  });

  it("renders DriverLayout, dashboard blockers, primary vehicle, mobile drawer, and sign out", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(
          config,
          200,
          makeDriverProfile({
            approval_status: "pending",
            onboarding_status: "submitted",
          }),
        );
      }
      if (url.endsWith("/drivers/me/availability")) {
        return makeResponse(config, 200, {
          availability_status: "offline",
          approval_status: "pending",
          onboarding_status: "submitted",
          can_go_online: false,
          blockers: ["Driver approval is pending admin review."],
        });
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [makeVehicle()],
          total: 1,
          primary_vehicle_id: "veh-1",
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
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
        return makeResponse(config, 200, { unread_count: 3 });
      }
      if (url.endsWith("/auth/logout")) {
        return makeResponse(config, 204, null);
      }
      throw new Error(`Unexpected call: ${url}`);
    };

    const { router } = renderDriverRoute("/driver");

    expect(
      await screen.findByRole("heading", { name: /Welcome back, Arjun Nair/i }),
    ).toBeInTheDocument();
    expect(
      await screen.findByText("Driver approval is pending admin review."),
    ).toBeInTheDocument();
    expect(await screen.findByText("Hyundai Aura SX")).toBeInTheDocument();
    expect(screen.getByLabelText("Notifications (3 unread)")).toBeInTheDocument();

    // Mobile drawer open & close
    await user.click(screen.getByRole("button", { name: "Open navigation menu" }));
    expect(
      screen.getByRole("dialog", { name: "Driver navigation drawer" }),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close navigation menu" }));
    expect(
      screen.queryByRole("dialog", { name: "Driver navigation drawer" }),
    ).not.toBeInTheDocument();

    // Sign out
    await user.click(screen.getByRole("button", { name: "Sign Out" }));
    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/login");
    });
  });

  it("handles missing driver profile creation, submission, and approved-driver license warning", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let currentProfile: DriverProfileRead | null = null;
    let patchCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/access")) {
        return makeResponse(config, 200, {
          status: "ok",
          user_id: "usr-drv-1",
          role: "driver",
        });
      }
      if (url.endsWith("/drivers/me/profile") && method === "GET") {
        if (!currentProfile) {
          throw makeHttpError(config, 404, { detail: "Profile not found" });
        }
        return makeResponse(config, 200, currentProfile);
      }
      if (url.endsWith("/drivers/me/profile") && method === "POST") {
        const body = JSON.parse(String(config.data)) as Record<string, string>;
        currentProfile = makeDriverProfile({
          ...body,
          onboarding_status: "incomplete",
          approval_status: "pending",
        });
        return makeResponse(config, 201, currentProfile);
      }
      if (url.endsWith("/drivers/me/profile") && method === "PATCH") {
        patchCalls += 1;
        const body = JSON.parse(String(config.data)) as Record<string, string>;
        currentProfile = makeDriverProfile({
          ...body,
          onboarding_status: "submitted",
          approval_status: "pending",
          availability_status: "offline",
        });
        return makeResponse(config, 200, currentProfile);
      }
      if (url.endsWith("/drivers/me/submit") && method === "POST") {
        currentProfile = makeDriverProfile({
          onboarding_status: "submitted",
          approval_status: "pending",
        });
        return makeResponse(config, 200, currentProfile);
      }
      if (url.endsWith("/drivers/me/availability")) {
        return makeResponse(config, 200, {
          availability_status: "offline",
          approval_status: currentProfile?.approval_status ?? "pending",
          onboarding_status: currentProfile?.onboarding_status ?? "incomplete",
          can_go_online: false,
          blockers: ["Vehicle required"],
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
          driver_profile_id: "drv-1",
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
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderDriverRoute("/driver/onboarding");

    expect(
      await screen.findByRole("heading", { name: "Driver Onboarding & Verification" }),
    ).toBeInTheDocument();

    // Fill onboarding form & create profile
    await user.type(await screen.findByLabelText("Full Name"), "Arjun Nair");
    await user.type(screen.getByLabelText("Phone Number (E.164)"), "+919845012345");
    await user.type(screen.getByLabelText("Driver License Number"), "KA01-2020-0012345");
    await user.type(screen.getByLabelText("License Expiry Date"), "2029-12-31");
    await user.type(screen.getByLabelText("Operating City"), "Bengaluru");
    await user.click(screen.getByRole("button", { name: "Create Profile" }));

    expect(
      await screen.findByText("Driver onboarding profile created."),
    ).toBeInTheDocument();

    // Submit for review (incomplete -> submitted)
    const submitBtn = screen.getByRole("button", { name: "Submit for Review" });
    expect(submitBtn).toBeEnabled();
    await user.click(submitBtn);
    expect(
      await screen.findByText("Onboarding submitted for admin review."),
    ).toBeInTheDocument();
    // Submitted + pending driver cannot submit again
    expect(screen.getByRole("button", { name: "Submit for Review" })).toBeDisabled();

    // Simulate approved profile in cache and test license-change warning gate
    currentProfile = makeDriverProfile({ approval_status: "approved" });
    queryClient.setQueryData(["driver", "profile"], currentProfile);

    const licenseInput = screen.getByLabelText("Driver License Number");
    await user.clear(licenseInput);
    await user.type(licenseInput, "KA01-2025-9999999");

    expect(
      await screen.findByText(/resets approval status to PENDING/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save Profile" }));
    expect(patchCalls).toBe(0);
    expect(
      await screen.findByText(/Please confirm that changing license details/i),
    ).toBeInTheDocument();

    await user.click(
      screen.getByLabelText(/I understand my approval and online availability will reset/i),
    );
    await user.click(screen.getByRole("button", { name: "Save Profile" }));
    await waitFor(() => {
      expect(patchCalls).toBe(1);
    });
  });

  it("supports vehicle listing, empty state, creation, edit re-review warning, primary selection, and deactivation", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let vehicles: VehicleRead[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles") && method === "GET") {
        const includeInactive = Boolean(
          (config.params as Record<string, unknown> | undefined)?.include_inactive,
        );
        const filtered = includeInactive
          ? vehicles
          : vehicles.filter((v) => v.is_active);
        return makeResponse(config, 200, {
          items: filtered,
          total: filtered.length,
          primary_vehicle_id: filtered.find((v) => v.is_primary)?.id ?? null,
        });
      }
      if (url.endsWith("/drivers/me/vehicles") && method === "POST") {
        const body = JSON.parse(String(config.data)) as Record<string, unknown>;
        const created = makeVehicle({
          id: `veh-${vehicles.length + 1}`,
          make: String(body.make),
          model: String(body.model),
          year: Number(body.year),
          color: String(body.color),
          registration_number: String(body.registration_number),
          seating_capacity: Number(body.seating_capacity),
          is_primary: vehicles.length === 0,
          verification_status: "verified",
        });
        vehicles = [...vehicles, created];
        return makeResponse(config, 201, created);
      }
      if (url.endsWith("/drivers/me/vehicles/veh-1") && method === "PATCH") {
        const body = JSON.parse(String(config.data)) as Record<string, unknown>;
        vehicles = vehicles.map((v) =>
          v.id === "veh-1"
            ? {
                ...v,
                color: String(body.color ?? v.color),
                verification_status: "pending",
              }
            : v,
        );
        return makeResponse(config, 200, vehicles[0]);
      }
      if (url.endsWith("/drivers/me/vehicles/veh-2/primary") && method === "PATCH") {
        vehicles = vehicles.map((v) => ({ ...v, is_primary: v.id === "veh-2" }));
        return makeResponse(config, 200, vehicles[1]);
      }
      if (url.endsWith("/drivers/me/vehicles/veh-1/deactivate") && method === "POST") {
        vehicles = vehicles.map((v) =>
          v.id === "veh-1" ? { ...v, is_active: false, is_primary: false } : v,
        );
        return makeResponse(config, 200, vehicles[0]);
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
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderDriverRoute("/driver/vehicles");

    // Empty state
    expect(await screen.findByText("No vehicles registered")).toBeInTheDocument();

    // Add first vehicle
    await user.click(screen.getByRole("button", { name: "Add Vehicle" }));
    await user.type(screen.getByLabelText("Make"), "Hyundai");
    await user.type(screen.getByLabelText("Model"), "Aura SX");
    await user.type(screen.getByLabelText("Color"), "White");
    await user.type(screen.getByLabelText("Registration Number"), "KA-01-MN-4821");
    await user.click(screen.getByRole("button", { name: "Save Vehicle" }));

    expect(await screen.findByText("Vehicle registered.")).toBeInTheDocument();
    expect(screen.getByText("Hyundai Aura SX")).toBeInTheDocument();

    // Add second vehicle and set primary
    await user.click(screen.getByRole("button", { name: "Add Vehicle" }));
    await user.type(screen.getByLabelText("Make"), "Maruti");
    await user.type(screen.getByLabelText("Model"), "Ertiga");
    await user.type(screen.getByLabelText("Color"), "Silver");
    await user.type(screen.getByLabelText("Registration Number"), "KA-02-AB-1122");
    await user.click(screen.getByRole("button", { name: "Save Vehicle" }));

    expect(await screen.findByText("Maruti Ertiga")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Set as Primary" }));
    expect(await screen.findByText("Primary vehicle updated.")).toBeInTheDocument();

    // Edit first vehicle requires re-verification confirmation
    const editButtons = screen.getAllByRole("button", { name: "Edit Details" });
    await user.click(editButtons[0]);
    expect(
      await screen.findByText(/resets its verification status to PENDING/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save Changes" }));
    expect(
      await screen.findByText(/Please confirm that editing vehicle details/i),
    ).toBeInTheDocument();

    await user.click(
      screen.getByLabelText(/I understand this vehicle will require re-verification/i),
    );
    await user.click(screen.getByRole("button", { name: "Save Changes" }));
    expect(
      await screen.findByText("Vehicle updated and queued for re-verification."),
    ).toBeInTheDocument();

    // Deactivate first vehicle with confirmation
    const deactivateButtons = screen.getAllByRole("button", { name: "Deactivate" });
    await user.click(deactivateButtons[0]);
    expect(screen.getByText("Deactivate KA-01-MN-4821?")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm Deactivate" }));
    expect(await screen.findByText("Vehicle deactivated.")).toBeInTheDocument();
    expect(screen.queryByText("Hyundai Aura SX")).not.toBeInTheDocument();
  });

  it("enforces onboarding submit eligibility for rejected, suspended, and completed drivers", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let submitCalls = 0;
    let currentProfile = makeDriverProfile({
      onboarding_status: "submitted",
      approval_status: "rejected",
      rejection_reason: "Blurry license photo",
    });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/access")) {
        return makeResponse(config, 200, {
          status: "driver_access_granted",
          user_id: "usr-drv-1",
          role: "driver",
        });
      }
      if (url.endsWith("/drivers/me/profile") && method === "GET") {
        return makeResponse(config, 200, currentProfile);
      }
      if (url.endsWith("/drivers/me/submit") && method === "POST") {
        submitCalls += 1;
        currentProfile = makeDriverProfile({
          onboarding_status: "submitted",
          approval_status: "pending",
          rejection_reason: null,
        });
        return makeResponse(config, 200, currentProfile);
      }
      if (url.endsWith("/drivers/me/availability")) {
        return makeResponse(config, 200, {
          availability_status: "offline",
          approval_status: currentProfile.approval_status,
          onboarding_status: currentProfile.onboarding_status,
          can_go_online: false,
          blockers: [],
        });
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [makeVehicle()],
          total: 1,
          primary_vehicle_id: "veh-1",
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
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
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const { unmount } = renderDriverRoute("/driver/onboarding");

    // Rejected driver can resubmit
    expect(await screen.findByText("Blurry license photo")).toBeInTheDocument();
    const resubmitBtn = screen.getByRole("button", { name: "Submit for Review" });
    expect(resubmitBtn).toBeEnabled();
    await user.click(resubmitBtn);
    expect(
      await screen.findByText("Onboarding submitted for admin review."),
    ).toBeInTheDocument();
    expect(submitCalls).toBe(1);
    expect(screen.getByRole("button", { name: "Submit for Review" })).toBeDisabled();
    unmount();
    queryClient.clear();

    // Suspended driver cannot submit
    currentProfile = makeDriverProfile({
      onboarding_status: "incomplete",
      approval_status: "suspended",
      suspension_reason: "Policy violation",
    });
    const { unmount: unmountSuspended } = renderDriverRoute("/driver/onboarding");
    expect(await screen.findByText("Policy violation")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit for Review" })).toBeDisabled();
    unmountSuspended();
    queryClient.clear();

    // Completed/approved driver cannot submit
    currentProfile = makeDriverProfile({
      onboarding_status: "completed",
      approval_status: "approved",
    });
    renderDriverRoute("/driver/onboarding");
    expect(await screen.findByDisplayValue("Arjun Nair")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Submit for Review" })).toBeDisabled();
  });

  it("renders driver profile, unsupported password notice, and account deactivation confirmation", async () => {
    const user = userEvent.setup();
    setTokenPair("drv-acc", "drv-ref");

    let deactivated = false;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        return makeResponse(config, 200, makeDriverProfile());
      }
      if (url.endsWith("/drivers/me/vehicles")) {
        return makeResponse(config, 200, {
          items: [makeVehicle()],
          total: 1,
          primary_vehicle_id: "veh-1",
        });
      }
      if (url.endsWith("/drivers/me/earnings/summary")) {
        return makeResponse(config, 200, {
          driver_profile_id: "drv-1",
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
      if (url.endsWith("/users/me/deactivate") && method === "POST") {
        deactivated = true;
        return makeResponse(config, 200, { ...makeUser("driver"), is_active: false });
      }
      if (url.endsWith("/auth/logout")) {
        return makeResponse(config, 204, null);
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const { router } = renderDriverRoute("/driver/profile");

    expect(await screen.findByText("KA01-2020-0012345")).toBeInTheDocument();
    expect(
      screen.getByText(/Password change and password reset endpoints are not implemented/i),
    ).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Deactivate Account" }));
    expect(
      screen.getByText("Confirm permanent account deactivation?"),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm Deactivation" }));

    await waitFor(() => {
      expect(deactivated).toBe(true);
      expect(router.state.location.pathname).toBe("/login");
    });
  });
});
