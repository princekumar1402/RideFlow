import {
  E2E_API_BASE_URL,
  expect,
  loginViaUi,
  registerDisposableUser,
  test,
} from "./fixtures/auth";

const ADMIN_EMAIL = "m174_admin@rideflow.example.com";
const ADMIN_PASS = "E2eAdminPass123!";

test.describe("M17.4 Multi-Role Dispatch, Trip & WebSocket E2E", () => {
  test("Approved driver goes online, accepts passenger ride offer, completes trip, and streams live WS updates", async ({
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

    // 1. Register disposable Passenger + Profile
    const pax = await registerDisposableUser(passengerPage, "passenger", "E2eWsPax123!");
    await loginViaUi(passengerPage, pax.email, pax.password, "/login");
    await passengerPage.goto("/passenger/profile");
    await passengerPage.getByLabel(/full name/i).fill("M174 WS Passenger");
    await passengerPage.getByRole("textbox", { name: /^phone number/i }).fill(`+1555${String(Date.now()).slice(-7)}`);
    await passengerPage.getByRole("button", { name: /save|create profile|update profile/i }).first().click();
    await expect(passengerPage.getByText(/saved|updated|created/i).first()).toBeVisible();

    // 2. Register disposable Driver + Profile + Vehicle + Submit
    const drv = await registerDisposableUser(driverPage, "driver", "E2eWsDrv123!");
    await loginViaUi(driverPage, drv.email, drv.password, "/login");
    await driverPage.goto("/driver/onboarding");
    await driverPage.getByLabel(/full name/i).fill("M174 WS Driver");
    await driverPage.getByLabel(/phone/i).fill(`+1556${String(Date.now()).slice(-7)}`);
    await driverPage.getByLabel(/license number/i).fill(`DLWS${String(Date.now()).slice(-6)}`);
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
    await driverPage.getByLabel(/make/i).fill("Maruti");
    await driverPage.getByLabel(/model/i).fill("Dzire");
    await driverPage.getByLabel(/year/i).fill("2024");
    await driverPage.getByLabel(/color/i).fill("Silver");
    const regNum = `KA05W${String(Date.now()).slice(-4)}`;
    await driverPage.getByLabel(/registration/i).fill(regNum);
    await driverPage.getByRole("button", { name: /register vehicle|save vehicle/i }).click();
    await expect(driverPage.getByRole("main").getByText(regNum)).toBeVisible();

    // 3. Admin approves Driver & verifies Vehicle via API/UI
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
    const appRes = await adminPage.request.post(`${E2E_API_BASE_URL}/admin/drivers/${drvId}/approve`, {
      headers: adminHeaders,
      data: { reason: "M17.4 E2E approval" },
    });
    expect(appRes.status()).toBe(200);

    const vehList = await adminPage.request.get(`${E2E_API_BASE_URL}/admin/vehicles`, {
      headers: adminHeaders,
      params: { q: regNum },
    });
    const vehId = (await vehList.json()).items[0].id as string;
    const verRes = await adminPage.request.post(`${E2E_API_BASE_URL}/admin/vehicles/${vehId}/verify`, {
      headers: adminHeaders,
      data: { reason: "M17.4 E2E vehicle verify" },
    });
    expect(verRes.status()).toBe(200);

    // 4. Driver goes ONLINE & updates location to Bengaluru pickup preset
    await driverPage.goto("/driver");
    await driverPage.getByRole("button", { name: /go online/i }).click();
    await expect(driverPage.getByText(/online/i).first()).toBeVisible();

    const drvLoginRes = await driverPage.request.post(`${E2E_API_BASE_URL}/auth/login`, {
      data: { email: drv.email, password: drv.password },
    });
    const drvToken = (await drvLoginRes.json()).access_token as string;
    const locRes = await driverPage.request.put(`${E2E_API_BASE_URL}/drivers/me/location`, {
      headers: { Authorization: `Bearer ${drvToken}` },
      data: { latitude: 12.9784, longitude: 77.6408 },
    });
    expect(locRes.status()).toBe(200);

    // 5. Passenger requests ride -> wait for dispatch -> Driver accepts offer -> Active Trip WS + Completion
    await passengerPage.goto("/passenger/book");
    await expect(passengerPage.getByText(/₹/).first()).toBeVisible();
    const dispatchPromise = passengerPage.waitForResponse(
      (res) => res.url().includes("/dispatch") && res.request().method() === "POST",
    );
    await passengerPage.getByRole("button", { name: /request ride|book ride/i }).click();
    await expect(passengerPage).toHaveURL(/\/passenger\/rides\/.+\/finding/);
    const dispatchRes = await dispatchPromise;
    expect([200, 201]).toContain(dispatchRes.status());

    await driverPage.getByRole("button", { name: /refresh offers/i }).click();
    const acceptBtn = driverPage.getByRole("button", { name: /accept/i });
    await expect(acceptBtn).toBeVisible({ timeout: 15_000 });
    await acceptBtn.click();

    await expect(driverPage).toHaveURL(/\/driver\/trips\/.+/, { timeout: 15_000 });
    const trackTripLink = passengerPage.getByRole("link", { name: /track.*trip/i });
    await expect(trackTripLink).toBeVisible({ timeout: 15_000 });
    await trackTripLink.click();
    await expect(passengerPage).toHaveURL(/\/passenger\/trips\/.+/, { timeout: 15_000 });

    // Start & complete trip as Driver; verify Passenger active trip reflects completion
    await driverPage.getByRole("button", { name: /start trip/i }).click();
    await expect(driverPage.getByRole("button", { name: /complete trip/i })).toBeVisible({
      timeout: 15_000,
    });
    await driverPage.getByRole("button", { name: /complete trip/i }).click();
    await expect(driverPage.getByText(/completed/i).first()).toBeVisible({ timeout: 15_000 });

    await expect(passengerPage.getByText(/completed/i).first()).toBeVisible({ timeout: 15_000 });
    expect(errors).toEqual([]);
  });
});
