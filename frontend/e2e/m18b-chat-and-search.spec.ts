import {
  E2E_API_BASE_URL,
  expect,
  loginViaUi,
  registerDisposableUser,
  test,
} from "./fixtures/auth";

const ADMIN_EMAIL = "m174_admin@rideflow.example.com";
const ADMIN_PASS = "E2eAdminPass123!";

test.describe("M18B.6 In-Trip Chat & Ride Search Browser E2E", () => {
  test("Passenger and Driver exchange real-time chat, persist across refresh, become read-only on completion, and search rides", async ({
    passengerPage,
    driverPage,
    adminPage,
  }) => {
    test.setTimeout(90_000);
    const errors: string[] = [];
    for (const p of [passengerPage, driverPage, adminPage]) {
      p.on("pageerror", (err) => errors.push(err.message));
      p.on("response", (res) => {
        if (res.status() >= 500) {
          errors.push(`${res.status()} ${res.url()}`);
        }
      });
    }

    // 1. Register & create Passenger Profile
    const pax = await registerDisposableUser(passengerPage, "passenger", "E2eM18bPax123!");
    await loginViaUi(passengerPage, pax.email, pax.password, "/login");
    await passengerPage.goto("/passenger/profile");
    await passengerPage.getByLabel(/full name/i).fill("M18B E2E Passenger");
    await passengerPage
      .getByRole("textbox", { name: /^phone number/i })
      .fill(`+1666${String(Date.now()).slice(-7)}`);
    await passengerPage.getByRole("button", { name: /save|create profile|update profile/i }).first().click();
    await expect(passengerPage.getByText(/saved|updated|created/i).first()).toBeVisible();

    // 2. Register & onboard Driver + Vehicle
    const drv = await registerDisposableUser(driverPage, "driver", "E2eM18bDrv123!");
    await loginViaUi(driverPage, drv.email, drv.password, "/login");
    await driverPage.goto("/driver/onboarding");
    await driverPage.getByLabel(/full name/i).fill("M18B E2E Driver");
    await driverPage.getByLabel(/phone/i).fill(`+1667${String(Date.now()).slice(-7)}`);
    await driverPage.getByLabel(/license number/i).fill(`DLM18B${String(Date.now()).slice(-5)}`);
    await driverPage.getByLabel(/license state/i).fill("KA");
    await driverPage.getByLabel(/license country/i).fill("IN");
    await driverPage.getByLabel(/license expiry/i).fill("2030-12-31");
    await driverPage.getByLabel(/city/i).fill("Bengaluru");
    await driverPage.getByLabel(/service area/i).fill("Indiranagar");
    await driverPage.getByRole("button", { name: /create profile|save profile/i }).click();
    await expect(driverPage.getByText(/Driving Licence Document/i)).toBeVisible();

    await driverPage.getByRole("button", { name: /submit for review/i }).click();
    await expect(driverPage.getByText(/pending|submitted/i).first()).toBeVisible();

    await driverPage.goto("/driver/vehicles");
    await driverPage.getByRole("button", { name: /add vehicle/i }).click();
    await driverPage.getByLabel(/make/i).fill("Hyundai");
    await driverPage.getByLabel(/model/i).fill("i20");
    await driverPage.getByLabel(/year/i).fill("2024");
    await driverPage.getByLabel(/color/i).fill("White");
    const regNum = `KA01M${String(Date.now()).slice(-4)}`;
    await driverPage.getByLabel(/registration/i).fill(regNum);
    await driverPage.getByRole("button", { name: /register vehicle|save vehicle/i }).click();
    await expect(driverPage.getByRole("main").getByText(regNum)).toBeVisible();

    // 3. Admin approves Driver & verifies Vehicle via API
    const adminLoginRes = await adminPage.request.post(`${E2E_API_BASE_URL}/auth/login`, {
      data: { email: ADMIN_EMAIL, password: ADMIN_PASS },
    });
    expect(adminLoginRes.status()).toBe(200);
    const adminToken = (await adminLoginRes.json()).access_token as string;
    const adminHeaders = { Authorization: `Bearer ${adminToken}` };

    const driversList = await adminPage.request.get(`${E2E_API_BASE_URL}/admin/drivers`, {
      headers: adminHeaders,
      params: { q: drv.email },
    });
    const drvId = (await driversList.json()).items[0].id as string;
    expect(
      (await adminPage.request.post(`${E2E_API_BASE_URL}/admin/drivers/${drvId}/approve`, {
        headers: adminHeaders,
      })).status()
    ).toBe(200);

    const vehList = await adminPage.request.get(`${E2E_API_BASE_URL}/admin/vehicles`, {
      headers: adminHeaders,
      params: { q: regNum },
    });
    const vehId = (await vehList.json()).items[0].id as string;
    expect(
      (await adminPage.request.post(`${E2E_API_BASE_URL}/admin/vehicles/${vehId}/verify`, {
        headers: adminHeaders,
      })).status()
    ).toBe(200);

    // 4. Driver goes ONLINE + updates GPS location (unique Chennai coords to match this driver)
    const drvLoginRes = await driverPage.request.post(`${E2E_API_BASE_URL}/auth/login`, {
      data: { email: drv.email, password: drv.password },
    });
    const drvToken = (await drvLoginRes.json()).access_token as string;
    const drvHeaders = { Authorization: `Bearer ${drvToken}` };

    expect(
      (await driverPage.request.patch(`${E2E_API_BASE_URL}/drivers/me/availability`, {
        headers: drvHeaders,
        data: { availability_status: "online" },
      })).status()
    ).toBe(200);

    expect(
      (await driverPage.request.put(`${E2E_API_BASE_URL}/drivers/me/location`, {
        headers: drvHeaders,
        data: {
          latitude: 13.0604,
          longitude: 80.2496,
          accuracy_meters: 5.0,
          recorded_at: new Date().toISOString(),
        },
      })).status()
    ).toBe(200);

    // 5. Passenger creates ride + dispatches -> Driver accepts + starts trip
    const paxLoginRes = await passengerPage.request.post(`${E2E_API_BASE_URL}/auth/login`, {
      data: { email: pax.email, password: pax.password },
    });
    const paxToken = (await paxLoginRes.json()).access_token as string;
    const paxHeaders = { Authorization: `Bearer ${paxToken}` };

    const uniquePickup = `Nungambakkam M18B-${Date.now()}`;
    const rideRes = await passengerPage.request.post(`${E2E_API_BASE_URL}/rides`, {
      headers: paxHeaders,
      data: {
        pickup_address: uniquePickup,
        pickup_latitude: 13.0604,
        pickup_longitude: 80.2496,
        dropoff_address: "Adyar Signal, Chennai",
        dropoff_latitude: 13.0012,
        dropoff_longitude: 80.2565,
        ride_type: "standard",
        passenger_count: 1,
      },
    });
    expect(rideRes.status()).toBe(201);
    const rideId = (await rideRes.json()).id as string;

    const dispRes = await passengerPage.request.post(
      `${E2E_API_BASE_URL}/dispatch/rides/${rideId}`,
      { headers: paxHeaders },
    );
    expect(dispRes.status()).toBe(200);
    const dispatchId = (await dispRes.json()).id as string;

    const accRes = await driverPage.request.post(
      `${E2E_API_BASE_URL}/dispatch/${dispatchId}/accept`,
      { headers: drvHeaders },
    );
    expect(accRes.status()).toBe(200);
    const tripId = (await accRes.json()).id as string;

    const startRes = await driverPage.request.post(
      `${E2E_API_BASE_URL}/trips/${tripId}/start`,
      { headers: drvHeaders },
    );
    expect(startRes.status()).toBe(200);

    // 6. Both Passenger and Driver open their active trip pages & exchange WebSocket chat
    await passengerPage.goto(`/passenger/trips/${tripId}`);
    await driverPage.goto(`/driver/trips/${tripId}`);

    await expect(passengerPage.getByRole("textbox", { name: "Message" })).toBeVisible();
    await expect(driverPage.getByRole("textbox", { name: "Message" })).toBeVisible();

    const paxMsg = `Waiting at Gate 1 (${Date.now()})`;
    await passengerPage.getByRole("textbox", { name: "Message" }).fill(paxMsg);
    await passengerPage.getByRole("button", { name: /^Send$/i }).click();

    await expect(passengerPage.getByText(paxMsg)).toBeVisible();
    await expect(driverPage.getByText(paxMsg)).toBeVisible();

    const drvReply = `On my way now (${Date.now()})`;
    await driverPage.getByRole("textbox", { name: "Message" }).fill(drvReply);
    await driverPage.getByRole("button", { name: /^Send$/i }).click();

    await expect(driverPage.getByText(drvReply)).toBeVisible();
    await expect(passengerPage.getByText(drvReply)).toBeVisible();

    // 7. Refresh Passenger page -> messages persist
    await passengerPage.reload();
    await expect(passengerPage.getByText(paxMsg)).toBeVisible();
    await expect(passengerPage.getByText(drvReply)).toBeVisible();

    // 8. Driver completes trip -> chat becomes read-only
    await driverPage.getByRole("button", { name: /complete trip/i }).click();
    await expect(
      driverPage.getByText(/Chat is read-only because this trip has ended\./i),
    ).toBeVisible();
    await expect(
      passengerPage.getByText(/Chat is read-only because this trip has ended\./i),
    ).toBeVisible();

    // 9. Passenger searches ride history on /passenger/rides
    await passengerPage.goto("/passenger/rides");
    const searchInput = passengerPage.getByLabel(/Search rides by pickup or drop-off address/i);
    await searchInput.fill(uniquePickup);
    await expect(passengerPage.getByText(uniquePickup)).toBeVisible();

    await passengerPage.getByLabel(/Filter by ride type/i).selectOption("premium");
    await expect(passengerPage.getByText(uniquePickup)).not.toBeVisible();

    await passengerPage.getByLabel(/Filter by ride type/i).selectOption("all");
    await expect(passengerPage.getByText(uniquePickup)).toBeVisible();

    expect(errors).toEqual([]);
  });
});
