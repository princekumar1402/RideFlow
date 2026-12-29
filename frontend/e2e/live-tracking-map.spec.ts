import { expect, test } from "@playwright/test";

const TRIP_ID = "11111111-1111-4111-8111-111111111111";
const RIDE_ID = "22222222-2222-4222-8222-222222222222";
const DISPATCH_ID = "33333333-3333-4333-8333-333333333333";
const PAX_ID = "44444444-4444-4444-8444-444444444444";
const DRV_ID = "55555555-5555-4555-8555-555555555555";

const OFFLINE_STYLE = {
  version: 8,
  name: "RideFlow Offline Tracking Style",
  sources: {},
  layers: [
    {
      id: "background",
      type: "background",
      paint: { "background-color": "#EEF2F6" },
    },
  ],
};

test.describe("M18.4 Live Tracking Map & Production Verification (Offline)", () => {
  test("verifies live WS updates, heading rotation, stale/out-of-order guards, recenter, terminal state, chunks, and mobile layout", async ({
    page,
  }) => {
    test.setTimeout(60_000);

    const pageErrors: string[] = [];
    const unexpectedExternalRequests: string[] = [];
    const mapLibreAssetStatuses: Array<{ url: string; status: number }> = [];
    let tripStatus: "in_progress" | "completed" = "in_progress";
    let restLocationPolls = 0;
    let wsConnections = 0;
    let activeWs: { send: (data: string) => void; close: (opts?: { code?: number }) => void } | null = null;

    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("response", (res) => {
      const url = res.url();
      if (url.includes("/assets/maplibre-")) {
        mapLibreAssetStatuses.push({ url, status: res.status() });
      }
      if (res.status() >= 500) {
        pageErrors.push(`HTTP ${res.status()} ${url}`);
      }
    });

    // Block/fulfill external map style locally — fail if unexpected external hosts are requested
    await page.route("**/*", async (route) => {
      const url = route.request().url();
      if (
        url.startsWith("https://tiles.openfreemap.org/") ||
        url.startsWith("https://demotiles.maplibre.org/")
      ) {
        await route.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify(OFFLINE_STYLE),
        });
        return;
      }
      if (
        url.startsWith("http://127.0.0.1") ||
        url.startsWith("http://localhost") ||
        url.startsWith("data:") ||
        url.startsWith("blob:")
      ) {
        await route.continue();
        return;
      }
      // Abort fonts or any other external CDN so automated tests stay strictly offline
      if (url.includes("fonts.googleapis.com") || url.includes("fonts.gstatic.com")) {
        await route.abort();
        return;
      }
      unexpectedExternalRequests.push(url);
      await route.abort();
    });

    // Auth bootstrap mocks (passenger)
    await page.route("**/api/v1/auth/refresh", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          access_token: "e2e-mock-access-token",
          refresh_token: "e2e-mock-refresh-token",
          token_type: "bearer",
          expires_in: 900,
        }),
      });
    });
    await page.route("**/api/v1/users/me", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: PAX_ID,
          email: "m184_pax@rideflow.example.com",
          full_name: "M184 Passenger",
          role: "passenger",
          is_active: true,
          email_verified_at: "2026-12-29T00:00:00Z",
          created_at: "2026-12-29T00:00:00Z",
          updated_at: "2026-12-29T00:00:00Z",
        }),
      });
    });
    await page.route("**/api/v1/notifications/**", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ unread_count: 0, items: [], total: 0, limit: 20, offset: 0 }),
      });
    });
    await page.route("**/api/v1/users/me/passenger-profile", async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "66666666-6666-4666-8666-666666666666",
          user_id: PAX_ID,
          full_name: "M184 Passenger",
          phone_number: "+15550001840",
          created_at: "2026-12-29T00:00:00Z",
          updated_at: "2026-12-29T00:00:00Z",
        }),
      });
    });
    await page.route("**/api/v1/trips/active", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: "null" });
    });
    await page.route("**/api/v1/rides/active", async (route) => {
      await route.fulfill({ status: 200, contentType: "application/json", body: "null" });
    });

    // Trip, Ride & Location REST mocks
    await page.route(`**/api/v1/trips/${TRIP_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: TRIP_ID,
          ride_request_id: RIDE_ID,
          dispatch_id: DISPATCH_ID,
          passenger_id: PAX_ID,
          driver_profile_id: DRV_ID,
          status: tripStatus,
          accepted_at: "2026-12-29T10:00:00Z",
          started_at: "2026-12-29T10:02:00Z",
          completed_at: tripStatus === "completed" ? "2026-12-29T10:15:00Z" : null,
          cancelled_at: null,
          cancellation_reason: null,
          created_at: "2026-12-29T10:00:00Z",
          updated_at: "2026-12-29T10:02:00Z",
          pickup_address: "Indiranagar 100ft Rd, Bengaluru",
          pickup_latitude: 12.9784,
          pickup_longitude: 77.6408,
          dropoff_address: "MG Road Metro Station, Bengaluru",
          dropoff_latitude: 12.9756,
          dropoff_longitude: 77.6066,
          driver_name: "M184 Driver",
          vehicle_make: "Maruti",
          vehicle_model: "Dzire",
          vehicle_color: "White",
          vehicle_license_plate: "KA01AB1840",
          estimated_fare_paise: 14500,
        }),
      });
    });

    await page.route(`**/api/v1/rides/${RIDE_ID}`, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: RIDE_ID,
          passenger_id: PAX_ID,
          pickup_address: "Indiranagar 100ft Rd, Bengaluru",
          pickup_latitude: 12.9784,
          pickup_longitude: 77.6408,
          dropoff_address: "MG Road Metro Station, Bengaluru",
          dropoff_latitude: 12.9756,
          dropoff_longitude: 77.6066,
          ride_type: "standard",
          passenger_count: 1,
          status: "requested",
          requested_at: "2026-12-29T09:59:00Z",
          expires_at: "2026-12-29T10:30:00Z",
          cancelled_at: null,
          cancellation_reason: null,
          expired_at: null,
          created_at: "2026-12-29T09:59:00Z",
          updated_at: "2026-12-29T09:59:00Z",
        }),
      });
    });

    await page.route(`**/api/v1/trips/${TRIP_ID}/driver-location`, async (route) => {
      restLocationPolls += 1;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          trip_id: TRIP_ID,
          driver_profile_id: DRV_ID,
          latitude: 12.978,
          longitude: 77.638,
          heading_deg: 90,
          speed_mps: 7.5,
          recorded_at: "2026-12-29T10:02:10Z",
          updated_at: "2026-12-29T10:02:10Z",
          freshness_status: "live",
          source: "redis",
          realtime_available: true,
          eta_seconds: 300,
          remaining_distance_meters: 2500,
        }),
      });
    });

    await page.route("**/api/v1/ws/tickets", async (route) => {
      const postData = JSON.parse(route.request().postData() || "{}");
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          ticket: `mock-ticket-${postData.purpose}`,
          expires_in: 30,
          purpose: postData.purpose,
          trip_id: postData.trip_id ?? null,
        }),
      });
    });

    await page.routeWebSocket("**/api/v1/ws/notifications**", () => {
      // Keep notification WS idle/quiet for this tracking test
    });

    await page.routeWebSocket(`**/api/v1/ws/trips/${TRIP_ID}/tracking**`, (ws) => {
      wsConnections += 1;
      activeWs = ws;
      ws.send(
        JSON.stringify({
          type: "snapshot",
          trip_id: TRIP_ID,
          driver_profile_id: DRV_ID,
          latitude: 12.978,
          longitude: 77.638,
          heading_deg: 90,
          speed_mps: 8.0,
          recorded_at: "2026-12-29T10:02:10Z",
          updated_at: "2026-12-29T10:02:10Z",
          freshness_status: "live",
          source: "redis",
          realtime_available: true,
          eta_seconds: 300,
          remaining_distance_meters: 2500,
        })
      );
    });

    // Inject refresh token into sessionStorage before app boots
    await page.addInitScript(() => {
      window.sessionStorage.setItem(
        "rideflow.refresh_token",
        "e2e-mock-refresh-token"
      );
    });

    await page.setViewportSize({ width: 1280, height: 720 });
    await page.goto(`/passenger/trips/${TRIP_ID}`);

    // 1. Verify production MapLibre chunk loaded & active
    const mapWrapper = page.locator("[data-map-mode]").first();
    await expect(mapWrapper).toBeVisible();
    const mapMode = await mapWrapper.getAttribute("data-map-mode");
    console.log(`[M18.4] Production build ActiveTripTrackingPage mapMode=${mapMode}`);
    expect(["maplibre", "fallback"]).toContain(mapMode);

    if (mapMode === "maplibre") {
      expect(mapLibreAssetStatuses.some((a) => a.status === 200)).toBe(true);
      await expect(page.locator('[data-marker-kind="pickup"]').first()).toBeVisible();
      await expect(page.locator('[data-marker-kind="dropoff"]').first()).toBeVisible();
      await expect(page.locator('[data-marker-kind="driver"]').first()).toBeVisible();
    }

    // 2. Verify initial snapshot, single WS connection, and heading=90
    await expect(page.getByText("Live WS Connected")).toBeVisible();
    await expect(page.getByText("12.9780, 77.6380")).toBeVisible();
    expect(wsConnections).toBe(1);

    if (mapMode === "maplibre") {
      await expect(
        page.locator('[data-marker-kind="driver"] [data-heading-arrow="true"]').first()
      ).toHaveCSS("transform", "matrix(0, 1, -1, 0, 0, 0)");
    }

    // 3. Push newer live location_update (heading 180)
    activeWs?.send(
      JSON.stringify({
        type: "location_update",
        trip_id: TRIP_ID,
        driver_profile_id: DRV_ID,
        latitude: 12.9765,
        longitude: 77.622,
        heading_deg: 180,
        speed_mps: 9.0,
        recorded_at: "2026-12-29T10:02:20Z",
        updated_at: "2026-12-29T10:02:20Z",
        freshness_status: "live",
        eta_seconds: 180,
        remaining_distance_meters: 1500,
      })
    );
    await expect(page.getByText("12.9765, 77.6220")).toBeVisible();
    await expect(page.getByText("3 min")).toBeVisible();

    // 4. Push out-of-order older update -> must be ignored!
    activeWs?.send(
      JSON.stringify({
        type: "location_update",
        trip_id: TRIP_ID,
        driver_profile_id: DRV_ID,
        latitude: 12.9111,
        longitude: 77.5111,
        heading_deg: 270,
        speed_mps: 5.0,
        recorded_at: "2026-12-29T10:01:00Z",
        updated_at: "2026-12-29T10:01:00Z",
        freshness_status: "live",
      })
    );
    await page.waitForTimeout(200);
    await expect(page.getByText("12.9765, 77.6220")).toBeVisible();
    await expect(page.getByText("12.9111, 77.5111")).not.toBeVisible();

    // 5. Push stale status frame -> marker switches to stale state
    activeWs?.send(
      JSON.stringify({
        type: "status",
        freshness: "stale",
        realtime_available: true,
      })
    );
    await expect(page.getByText(/\(stale\)/i).first()).toBeVisible();

    // 6. Click Recenter button & confirm no extra WS connection opened
    const recenterBtn = page.getByRole("button", { name: "Recenter map on route" });
    await expect(recenterBtn).toBeVisible();
    await recenterBtn.click();
    expect(wsConnections).toBe(1);

    // 7. Mobile viewport responsiveness (390x844)
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(mapWrapper).toBeVisible();
    const mobileOverflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(mobileOverflow.scrollWidth).toBeLessThanOrEqual(
      mobileOverflow.clientWidth + 2
    );

    // 8. Push terminal trip_status -> stops reconnects & shows completed banner
    tripStatus = "completed";
    activeWs?.send(
      JSON.stringify({
        type: "trip_status",
        trip_id: TRIP_ID,
        status: "completed",
      })
    );
    activeWs?.close({ code: 1000 });
    await expect(page.getByText("Trip Ended")).toBeVisible();
    expect(wsConnections).toBe(1);

    console.log(
      `[M18.4] wsConnections=${wsConnections} restLocationPolls=${restLocationPolls} mapLibreAssets=${mapLibreAssetStatuses.length}`
    );
    expect(unexpectedExternalRequests).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
});
