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
import {
  createSavedPlace,
  deleteSavedPlace,
  getSavedPlace,
  listSavedPlaces,
  updateSavedPlace,
} from "@/api/passenger/savedPlaces";
import { queryClient } from "@/app/queryClient";
import { appRoutes } from "@/app/router";
import { AuthProvider } from "@/auth/AuthContext";
import { clearTokens, setTokenPair } from "@/auth/tokenStorage";
import type { SavedPlaceRead } from "@/types/passenger";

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

function makePassengerUser() {
  return {
    id: "usr-90412",
    email: "ananya.sharma@rideflow.in",
    role: "passenger" as const,
    is_active: true,
    created_at: "2026-03-14T10:00:00Z",
    updated_at: "2026-03-14T10:00:00Z",
  };
}

function makeSavedPlace(overrides: Partial<SavedPlaceRead> = {}): SavedPlaceRead {
  return {
    id: "sp-101",
    user_id: "usr-90412",
    place_type: "home",
    label: "Home",
    address: "100ft Rd, Indiranagar, Bengaluru",
    landmark: "Near Metro",
    latitude: 12.9784,
    longitude: 77.6408,
    created_at: "2026-12-31T10:00:00Z",
    updated_at: "2026-12-31T10:00:00Z",
    ...overrides,
  };
}

function renderSavedPlacesRoute(initialEntry = "/passenger/saved-places") {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialEntry],
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>
  );
}

describe("M20.2 Passenger Saved Places Frontend", () => {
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

  it("calls all saved places API endpoints with expected paths and payloads", async () => {
    setTokenPair("acc-1", "ref-1");
    const calls: string[] = [];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      calls.push(`${method} ${url}`);

      if (method === "GET" && url === "/users/me/saved-places") {
        return makeResponse(config, 200, {
          items: [makeSavedPlace()],
          total: 1,
          limit: 50,
          offset: 0,
        });
      }
      if (method === "GET" && url === "/users/me/saved-places/sp-101") {
        return makeResponse(config, 200, makeSavedPlace());
      }
      if (method === "POST" && url === "/users/me/saved-places") {
        return makeResponse(config, 201, makeSavedPlace({ id: "sp-102" }));
      }
      if (method === "PATCH" && url === "/users/me/saved-places/sp-101") {
        return makeResponse(
          config,
          200,
          makeSavedPlace({ label: "My Home", landmark: null })
        );
      }
      if (method === "DELETE" && url === "/users/me/saved-places/sp-101") {
        return makeResponse(config, 204, undefined);
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    const page = await listSavedPlaces({ limit: 50, offset: 0 });
    expect(page.total).toBe(1);
    const one = await getSavedPlace("sp-101");
    expect(one.label).toBe("Home");
    const created = await createSavedPlace({
      place_type: "custom",
      label: "Gym",
      address: "Koramangala 4th Block",
      latitude: 12.9352,
      longitude: 77.6245,
    });
    expect(created.id).toBe("sp-102");
    const updated = await updateSavedPlace("sp-101", {
      label: "My Home",
      landmark: null,
    });
    expect(updated.landmark).toBeNull();
    await deleteSavedPlace("sp-101");

    expect(calls).toEqual([
      "GET /users/me/saved-places",
      "GET /users/me/saved-places/sp-101",
      "POST /users/me/saved-places",
      "PATCH /users/me/saved-places/sp-101",
      "DELETE /users/me/saved-places/sp-101",
    ]);
  });

  it("renders loading state, empty state, and error retry flow", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");
    let failSavedPlaces = true;
    let releaseSavedPlacesFetch = () => {};
    const firstFetchGate = new Promise<void>((resolve) => {
      releaseSavedPlacesFetch = resolve;
    });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makePassengerUser());
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        throw makeHttpError(config, 404, { detail: "Profile not found." });
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "GET" && url === "/users/me/saved-places") {
        if (failSavedPlaces) {
          await firstFetchGate;
          throw makeHttpError(config, 500, {
            detail: "Temporary saved places outage.",
          });
        }
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 50,
          offset: 0,
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderSavedPlacesRoute();

    expect(
      await screen.findByLabelText("Loading saved places")
    ).toBeInTheDocument();

    releaseSavedPlacesFetch?.();

    expect(
      await screen.findByText("Failed to load saved places", {}, { timeout: 4000 })
    ).toBeInTheDocument();
    expect(
      screen.getByText("Temporary saved places outage.")
    ).toBeInTheDocument();

    failSavedPlaces = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));

    expect(
      await screen.findByText("No saved places yet")
    ).toBeInTheDocument();
    expect(screen.getByText("0 / 20 saved")).toBeInTheDocument();
  });

  it("supports create with map selection, validation, edit (clearing landmark), filter, and delete confirmation", async () => {
    const user = userEvent.setup();
    setTokenPair("pax-acc", "pax-ref");

    let places: SavedPlaceRead[] = [
      makeSavedPlace({
        id: "sp-home",
        place_type: "home",
        label: "Home",
        address: "100ft Rd, Indiranagar",
        landmark: "Near Metro",
      }),
    ];
    let lastPatchBody: Record<string, unknown> | null = null;
    let lastPostBody: Record<string, unknown> | null = null;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makePassengerUser());
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "GET" && url === "/users/me/saved-places") {
        return makeResponse(config, 200, {
          items: places,
          total: places.length,
          limit: 50,
          offset: 0,
        });
      }
      if (method === "POST" && url === "/users/me/saved-places") {
        const body = JSON.parse(String(config.data)) as Record<string, unknown>;
        lastPostBody = body;
        if (String(body.label).toLowerCase() === "home") {
          throw makeHttpError(config, 409, {
            detail: "A saved place with this label already exists.",
          });
        }
        const created = makeSavedPlace({
          id: "sp-work",
          place_type: body.place_type as SavedPlaceRead["place_type"],
          label: String(body.label),
          address: String(body.address),
          landmark: (body.landmark as string | null) ?? null,
          latitude: Number(body.latitude),
          longitude: Number(body.longitude),
        });
        places = [created, ...places];
        return makeResponse(config, 201, created);
      }
      if (method === "PATCH" && url === "/users/me/saved-places/sp-home") {
        const body = JSON.parse(String(config.data)) as Record<string, unknown>;
        lastPatchBody = body;
        places = places.map((item) =>
          item.id === "sp-home"
            ? {
                ...item,
                label:
                  typeof body.label === "string" ? body.label : item.label,
                landmark:
                  "landmark" in body
                    ? (body.landmark as string | null)
                    : item.landmark,
              }
            : item
        );
        return makeResponse(
          config,
          200,
          places.find((p) => p.id === "sp-home")!
        );
      }
      if (method === "DELETE" && url === "/users/me/saved-places/sp-work") {
        places = places.filter((item) => item.id !== "sp-work");
        return makeResponse(config, 204, undefined);
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderSavedPlacesRoute();

    expect(await screen.findByText("1 / 20 saved")).toBeInTheDocument();
    expect(screen.getByText("Landmark: Near Metro")).toBeInTheDocument();

    // Open Add form & test client-side validation
    await user.click(screen.getByRole("button", { name: "Add Saved Place" }));
    await user.click(screen.getByRole("button", { name: "Save Place" }));
    expect(
      await screen.findByText("Label is required.")
    ).toBeInTheDocument();
    expect(
      screen.getByText("Address must be at least 3 characters.")
    ).toBeInTheDocument();

    // Test 409 API conflict surfaced cleanly
    await user.type(screen.getByLabelText("Label"), "Home");
    await user.type(
      screen.getByLabelText("Address"),
      "MG Road, Bengaluru"
    );
    await user.click(screen.getByRole("button", { name: "Save Place" }));
    expect(
      await screen.findByText("A saved place with this label already exists.")
    ).toBeInTheDocument();

    // Update map coordinate via CoordinatePickerMap SVG fallback click
    const fallbackMap = screen.getByLabelText("Interactive coordinate picker map");
    fallbackMap.getBoundingClientRect = () =>
      ({
        left: 0,
        top: 0,
        width: 400,
        height: 256,
        right: 400,
        bottom: 256,
        x: 0,
        y: 0,
        toJSON: () => ({}),
      }) as DOMRect;
    const prevLat = Number(
      (screen.getByLabelText("Latitude") as HTMLInputElement).value
    );
    fireEvent.click(fallbackMap, { clientX: 100, clientY: 64 });
    const nextLat = Number(
      (screen.getByLabelText("Latitude") as HTMLInputElement).value
    );
    expect(nextLat).not.toBe(prevLat);

    // Create valid Work place
    await user.selectOptions(screen.getByLabelText("Place type"), "work");
    await user.clear(screen.getByLabelText("Label"));
    await user.type(screen.getByLabelText("Label"), "Office");
    await user.clear(screen.getByLabelText("Address"));
    await user.type(
      screen.getByLabelText("Address"),
      "ITPL Main Rd, Whitefield"
    );
    await user.click(screen.getByRole("button", { name: "Save Place" }));

    expect(
      await screen.findByText("Saved place added successfully.")
    ).toBeInTheDocument();
    expect(screen.getByText("2 / 20 saved")).toBeInTheDocument();
    expect(lastPostBody).not.toBeNull();

    // Filter by Work
    await user.click(screen.getByRole("button", { name: "Work" }));
    expect(screen.getByText("Office")).toBeInTheDocument();
    expect(screen.queryByText("Landmark: Near Metro")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "All" }));

    // Edit Home and clear optional landmark
    await user.click(screen.getByRole("button", { name: "Edit Home" }));
    await user.clear(screen.getByLabelText("Label"));
    await user.type(screen.getByLabelText("Label"), "My Home");
    await user.clear(screen.getByLabelText("Landmark (optional)"));
    await user.click(screen.getByRole("button", { name: "Save Changes" }));

    expect(
      await screen.findByText("Saved place updated successfully.")
    ).toBeInTheDocument();
    expect(lastPatchBody).toEqual({ label: "My Home", landmark: null });
    await waitFor(() => {
      expect(screen.queryByText("Landmark: Near Metro")).not.toBeInTheDocument();
    });

    // Delete Office with confirmation dialog
    await user.click(screen.getByRole("button", { name: "Delete Office" }));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm Delete" }));

    expect(
      await screen.findByText('Deleted "Office".')
    ).toBeInTheDocument();
    expect(screen.getByText("1 / 20 saved")).toBeInTheDocument();
  });

  it("disables adding new saved places when 20/20 limit is reached", async () => {
    setTokenPair("pax-acc", "pax-ref");
    const twentyPlaces: SavedPlaceRead[] = Array.from(
      { length: 20 },
      (_, idx) =>
        makeSavedPlace({
          id: `sp-${idx}`,
          place_type: "custom",
          label: `Spot ${idx + 1}`,
          address: `Street ${idx + 1}, Bengaluru`,
          landmark: null,
        })
    );

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();

      if (method === "GET" && url.endsWith("/users/me")) {
        return makeResponse(config, 200, makePassengerUser());
      }
      if (method === "GET" && url.endsWith("/users/me/passenger-profile")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (method === "GET" && url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "GET" && url === "/users/me/saved-places") {
        return makeResponse(config, 200, {
          items: twentyPlaces,
          total: 20,
          limit: 50,
          offset: 0,
        });
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderSavedPlacesRoute();

    expect(await screen.findByText("20 / 20 saved")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Add Saved Place" })
    ).toBeDisabled();
    expect(
      screen.getByText(
        "You have reached the maximum of 20 saved places. Edit or delete an existing place to add a new one."
      )
    ).toBeInTheDocument();
  });
});
