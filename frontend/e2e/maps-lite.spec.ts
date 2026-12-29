import type { Page } from "@playwright/test";
import {
  E2E_API_BASE_URL,
  expect,
  loginViaUi,
  registerDisposableUser,
  test,
} from "./fixtures/auth";

const ADMIN_EMAIL = "m174_admin@rideflow.example.com";
const ADMIN_PASS = "E2eAdminPass123!";

const OFFLINE_MAP_STYLE = {
  version: 8,
  name: "RideFlow E2E Offline Style",
  sources: {},
  layers: [
    {
      id: "background",
      type: "background",
      paint: { "background-color": "#EEF2F6" },
    },
  ],
};

async function interceptExternalMapStyles(page: Page) {
  const fulfillOffline = async (route: import("@playwright/test").Route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(OFFLINE_MAP_STYLE),
    });
  };
  await page.route("https://tiles.openfreemap.org/**", fulfillOffline);
  await page.route("https://demotiles.maplibre.org/**", fulfillOffline);
}

test.describe("M18.3 Passenger & Driver Map Verification (Offline Style)", () => {
  test("Passenger booking map: presets, click pickup/dropoff, drag marker, fare quote, invalid coord, and mobile layout", async ({
    passengerPage,
  }) => {
    test.setTimeout(60_000);
    const errors: string[] = [];
    passengerPage.on("pageerror", (err) => errors.push(err.message));
    passengerPage.on("response", (res) => {
      if (res.status() >= 500) {
        errors.push(`${res.status()} ${res.url()}`);
      }
    });

    await interceptExternalMapStyles(passengerPage);

    const pax = await registerDisposableUser(
      passengerPage,
      "passenger",
      "E2eMapPax123!"
    );
    await loginViaUi(passengerPage, pax.email, pax.password, "/login");

    await passengerPage.setViewportSize({ width: 1280, height: 720 });
    await passengerPage.goto("/passenger/book");

    const mapModeWrapper = passengerPage.locator("[data-map-mode]").first();
    await expect(mapModeWrapper).toBeVisible();
    const mapMode = await mapModeWrapper.getAttribute("data-map-mode");
    expect(["maplibre", "fallback"]).toContain(mapMode);
    console.log(`[M18.3] Passenger BookRidePage mapMode=${mapMode}`);

    const pickupLatInput = passengerPage.locator("#book-pickup-lat");
    const pickupLngInput = passengerPage.locator("#book-pickup-lng");
    const dropoffLatInput = passengerPage.locator("#book-dropoff-lat");
    const dropoffLngInput = passengerPage.locator("#book-dropoff-lng");

    // 1. Wait for initial Haversine fare quote
    await expect(
      passengerPage.getByText(/Fare Estimate|Estimated Fare/i).first()
    ).toBeVisible();
    await expect(passengerPage.getByText(/₹/).first()).toBeVisible();

    // 2. Click Bengaluru preset -> verify form coordinates update
    await passengerPage
      .getByRole("button", { name: "Koramangala 4th Block" })
      .click();
    await expect(dropoffLatInput).toHaveValue("12.9352");
    await expect(dropoffLngInput).toHaveValue("77.6245");

    // 3. Switch to Pick Pickup and click the map surface
    await passengerPage.getByRole("button", { name: "Pick Pickup" }).click();
    await expect(
      passengerPage.getByRole("button", { name: "Pick Pickup" })
    ).toHaveAttribute("aria-pressed", "true");

    const beforePickupLat = await pickupLatInput.inputValue();
    const beforePickupLng = await pickupLngInput.inputValue();

    const mapBox = await mapModeWrapper.boundingBox();
    expect(mapBox).not.toBeNull();
    if (mapBox) {
      // Wait briefly for MapLibre initial fitBounds animation to finish if active
      await passengerPage.waitForTimeout(450);
      await passengerPage.mouse.click(
        mapBox.x + mapBox.width * 0.35,
        mapBox.y + mapBox.height * 0.4
      );
    }
    await expect
      .poll(async () => `${await pickupLatInput.inputValue()},${await pickupLngInput.inputValue()}`)
      .not.toBe(`${beforePickupLat},${beforePickupLng}`);

    // 4. Switch to Pick Destination and click the map surface
    await passengerPage
      .getByRole("button", { name: "Pick Destination" })
      .click();
    const beforeDropLat = await dropoffLatInput.inputValue();
    const beforeDropLng = await dropoffLngInput.inputValue();
    if (mapBox) {
      await passengerPage.mouse.click(
        mapBox.x + mapBox.width * 0.72,
        mapBox.y + mapBox.height * 0.65
      );
    }
    await expect
      .poll(async () => `${await dropoffLatInput.inputValue()},${await dropoffLngInput.inputValue()}`)
      .not.toBe(`${beforeDropLat},${beforeDropLng}`);

    // 5. If real MapLibre WebGL mode is active, verify marker drag updates coordinates
    if (mapMode === "maplibre") {
      const dropoffPin = passengerPage
        .locator('[data-marker-kind="dropoff"]')
        .first();
      await expect(dropoffPin).toBeVisible();
      const pinBox = await dropoffPin.boundingBox();
      if (pinBox) {
        const prevLat = await dropoffLatInput.inputValue();
        const prevLng = await dropoffLngInput.inputValue();
        await passengerPage.mouse.move(
          pinBox.x + pinBox.width / 2,
          pinBox.y + pinBox.height / 2
        );
        await passengerPage.mouse.down();
        await passengerPage.mouse.move(
          pinBox.x + pinBox.width / 2 + 45,
          pinBox.y + pinBox.height / 2 + 30,
          { steps: 6 }
        );
        await passengerPage.mouse.up();
        await expect
          .poll(async () => `${await dropoffLatInput.inputValue()},${await dropoffLngInput.inputValue()}`)
          .not.toBe(`${prevLat},${prevLng}`);
        console.log("[M18.3] MapLibre marker drag updated coordinates OK");
      }
    }

    // 6. Verify invalid coordinate shows validation message and does not crash
    await pickupLatInput.fill("999");
    await passengerPage
      .getByRole("button", { name: /Confirm & Request Ride/i })
      .click();
    await expect(mapModeWrapper).toBeVisible();
    await expect(
      passengerPage.getByText(/latitude|-90|90|valid/i).first()
    ).toBeVisible();

    // Restore valid coordinate & verify mobile viewport responsiveness
    await pickupLatInput.fill("12.9784");
    await passengerPage.setViewportSize({ width: 390, height: 844 });
    await expect(mapModeWrapper).toBeVisible();
    const mobileOverflow = await passengerPage.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(mobileOverflow.scrollWidth).toBeLessThanOrEqual(
      mobileOverflow.clientWidth + 2
    );

    expect(errors).toEqual([]);
  });

  test("Driver active trip map: pickup/dropoff pins, live geolocation + fallback, desktop & mobile", async ({
    passengerPage,
    driverPage,
    adminPage,
  }) => {
    test.setTimeout(60_000);
    const errors: string[] = [];
    for (const p of [passengerPage, driverPage, adminPage]) {
      p.on("pageerror", (err) => errors.push(err.message));
      p.on("response", (res) => {
        if (res.status() >= 500) {
          errors.push(`${res.status()} ${res.url()}`);
        }
      });
    }

    await interceptExternalMapStyles(driverPage);
    await interceptExternalMapStyles(passengerPage);

    // 1. Register & profile Passenger
    const pax = await registerDisposableUser(
      passengerPage,
      "passenger",
      "E2eMapDrvPax123!"
    );
    await loginViaUi(passengerPage, pax.email, pax.password, "/login");
    await passengerPage.goto("/passenger/profile");
    await passengerPage.getByLabel(/full name/i).fill("M183 Map Passenger");
    await passengerPage
      .getByRole("textbox", { name: /^phone number/i })
      .fill(`+1557${String(Date.now()).slice(-7)}`);
    await passengerPage
      .getByRole("button", { name: /save|create profile|update profile/i })
      .first()
      .click();
    await expect(
      passengerPage.getByText(/saved|updated|created/i).first()
    ).toBeVisible();

    // 2. Register Driver, submit profile, add vehicle
    const drv = await registerDisposableUser(
      driverPage,
      "driver",
      "E2eMapDrv123!"
    );
    await loginViaUi(driverPage, drv.email, drv.password, "/login");
    await driverPage.goto("/driver/onboarding");
    await driverPage.getByLabel(/full name/i).fill("M183 Map Driver");
    await driverPage
      .getByLabel(/phone/i)
      .fill(`+1558${String(Date.now()).slice(-7)}`);
    await driverPage
      .getByLabel(/license number/i)
      .fill(`DLM18${String(Date.now()).slice(-5)}`);
    await driverPage.getByLabel(/license state/i).fill("KA");
    await driverPage.getByLabel(/license country/i).fill("IN");
    await driverPage.getByLabel(/license expiry/i).fill("2030-12-31");
    await driverPage.getByLabel(/city/i).fill("Bengaluru");
    await driverPage.getByLabel(/service area/i).fill("Indiranagar");
    await driverPage
      .getByRole("button", { name: /create profile|save profile/i })
      .click();
    await expect(
      driverPage.getByText(/Driving Licence Document/i)
    ).toBeVisible();
    await driverPage.getByRole("button", { name: /submit for review/i }).click();
    await expect(
      driverPage.getByText(/pending|submitted/i).first()
    ).toBeVisible();

    await driverPage.goto("/driver/vehicles");
    await driverPage.getByRole("button", { name: /add vehicle/i }).click();
    await driverPage.getByLabel(/make/i).fill("Honda");
    await driverPage.getByLabel(/model/i).fill("City");
    await driverPage.getByLabel(/year/i).fill("2024");
    await driverPage.getByLabel(/color/i).fill("White");
    const regNum = `KA01M${String(Date.now()).slice(-4)}`;
    await driverPage.getByLabel(/registration/i).fill(regNum);
    await driverPage
      .getByRole("button", { name: /register vehicle|save vehicle/i })
      .click();
    await expect(driverPage.getByRole("main").getByText(regNum)).toBeVisible();

    // 3. Admin approves driver & verifies vehicle via API
    const adminLoginRes = await adminPage.request.post(
      `${E2E_API_BASE_URL}/auth/login`,
      { data: { email: ADMIN_EMAIL, password: ADMIN_PASS } }
    );
    expect(adminLoginRes.status()).toBe(200);
    const adminToken = (await adminLoginRes.json()).access_token as string;
    const adminHeaders = { Authorization: `Bearer ${adminToken}` };

    const drvId = (
      await (
        await adminPage.request.get(`${E2E_API_BASE_URL}/admin/drivers`, {
          headers: adminHeaders,
          params: { q: drv.email },
        })
      ).json()
    ).items[0].id as string;
    expect(
      (
        await adminPage.request.post(
          `${E2E_API_BASE_URL}/admin/drivers/${drvId}/approve`,
          { headers: adminHeaders, data: { reason: "M18.3 E2E" } }
        )
      ).status()
    ).toBe(200);

    const vehId = (
      await (
        await adminPage.request.get(`${E2E_API_BASE_URL}/admin/vehicles`, {
          headers: adminHeaders,
          params: { q: regNum },
        })
      ).json()
    ).items[0].id as string;
    expect(
      (
        await adminPage.request.post(
          `${E2E_API_BASE_URL}/admin/vehicles/${vehId}/verify`,
          { headers: adminHeaders, data: { reason: "M18.3 E2E" } }
        )
      ).status()
    ).toBe(200);

    // 4. Driver goes online with initial GPS via API; Passenger books & dispatches
    const drvLoginRes = await driverPage.request.post(
      `${E2E_API_BASE_URL}/auth/login`,
      { data: { email: drv.email, password: drv.password } }
    );
    const drvHeaders = {
      Authorization: `Bearer ${(await drvLoginRes.json()).access_token}`,
    };
    expect(
      (
        await driverPage.request.patch(
          `${E2E_API_BASE_URL}/drivers/me/availability`,
          { headers: drvHeaders, data: { availability_status: "online" } }
        )
      ).status()
    ).toBe(200);
    expect(
      (
        await driverPage.request.put(`${E2E_API_BASE_URL}/drivers/me/location`, {
          headers: drvHeaders,
          data: {
            latitude: 12.9784,
            longitude: 77.6408,
            heading_deg: 120,
          },
        })
      ).status()
    ).toBe(200);

    await passengerPage.goto("/passenger/book");
    await expect(passengerPage.getByText(/₹/).first()).toBeVisible();
    await passengerPage
      .getByRole("button", { name: /Confirm & Request Ride/i })
      .click();
    await passengerPage.waitForURL(/\/passenger\/rides\/[^/]+\/finding/, {
      timeout: 20_000,
    });

    // 5. Driver accepts offer via API and navigates to DriverActiveTripPage
    await expect
      .poll(async () => {
        const res = await driverPage.request.get(
          `${E2E_API_BASE_URL}/drivers/me/offers`,
          { headers: drvHeaders }
        );
        const body = await res.json();
        return body.items?.length ?? 0;
      })
      .toBeGreaterThan(0);

    const offersBody = await (
      await driverPage.request.get(`${E2E_API_BASE_URL}/drivers/me/offers`, {
        headers: drvHeaders,
      })
    ).json();
    const dispatchId = offersBody.items[0].dispatch_id ?? offersBody.items[0].id;
    const acceptRes = await driverPage.request.post(
      `${E2E_API_BASE_URL}/dispatch/${dispatchId}/accept`,
      { headers: drvHeaders }
    );
    expect(acceptRes.status()).toBe(200);
    const acceptBody = await acceptRes.json();
    const tripId = (acceptBody.id ?? acceptBody.trip_id) as string;
    expect(tripId).toBeTruthy();

    // 6. Verify DriverActiveTripPage map with server fallback first, then live geolocation
    await driverPage.setViewportSize({ width: 1280, height: 720 });
    await driverPage.goto(`/driver/trips/${tripId}`);

    const drvMapWrapper = driverPage.locator("[data-map-mode]").first();
    await expect(drvMapWrapper).toBeVisible();
    const drvMapMode = await drvMapWrapper.getAttribute("data-map-mode");
    console.log(`[M18.3] DriverActiveTripPage mapMode=${drvMapMode}`);

    await expect(driverPage.getByText("Trip Route & Live GPS")).toBeVisible();
    await expect(
      driverPage.getByText(/12\.9784, 77\.6408/).first()
    ).toBeVisible();
    await expect(
      driverPage.getByText(/12\.9756, 77\.6066/).first()
    ).toBeVisible();
    await expect(
      driverPage.getByRole("button", { name: "Start Trip" })
    ).toBeVisible();

    if (drvMapMode === "maplibre") {
      await expect(
        driverPage.locator('[data-marker-kind="pickup"]').first()
      ).toBeVisible();
      await expect(
        driverPage.locator('[data-marker-kind="dropoff"]').first()
      ).toBeVisible();
      await expect(
        driverPage.locator('[data-marker-kind="driver"]').first()
      ).toBeVisible();
    }

    // Grant geolocation, reload so watchPosition starts fresh, and confirm local GPS pin updates cleanly
    await driverPage.context().grantPermissions(["geolocation"]);
    await driverPage
      .context()
      .setGeolocation({ latitude: 12.9765, longitude: 77.625 });
    await driverPage.reload();
    await expect(driverPage.getByText(/12\.9765, 77\.6250/)).toBeVisible();

    // Check mobile viewport (390x844) layout on DriverActiveTripPage
    await driverPage.setViewportSize({ width: 390, height: 844 });
    await expect(drvMapWrapper).toBeVisible();
    await expect(
      driverPage.getByRole("button", { name: "Start Trip" })
    ).toBeVisible();
    const mobileOverflow = await driverPage.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(mobileOverflow.scrollWidth).toBeLessThanOrEqual(
      mobileOverflow.clientWidth + 2
    );

    expect(errors).toEqual([]);
  });
});
