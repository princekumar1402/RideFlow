import {
  E2E_API_BASE_URL,
  expect,
  loginViaUi,
  registerDisposableUser,
  test,
} from "./fixtures/auth";

test.describe("M17.4 Passenger E2E Workflows", () => {
  test("Passenger auth, profile lifecycle, ride booking, cancellation, and payment/refund views", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    const server5xx: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("response", (res) => {
      if (res.status() >= 500) {
        server5xx.push(`${res.status()} ${res.url()}`);
      }
    });

    // 1. Register & login disposable Passenger
    const pax = await registerDisposableUser(page, "passenger", "E2ePaxPass123!");
    await loginViaUi(page, pax.email, pax.password, "/login");
    await expect(page).toHaveURL(/\/passenger$/);
    await expect(page.getByRole("heading", { name: /welcome|dashboard/i })).toBeVisible();

    // 2. Create & update Passenger Profile
    await page.goto("/passenger/profile");
    await page.getByLabel(/full name/i).fill("M174 E2E Passenger");
    const phoneInput = page.getByRole("textbox", { name: /^phone number/i });
    await phoneInput.fill(`+1555${String(Date.now()).slice(-7)}`);
    await page.getByRole("button", { name: /save|create profile|update profile/i }).first().click();
    await expect(page.getByText(/saved|updated|created/i).first()).toBeVisible();

    // 3. Logout & verify protected route redirects to /login
    await page.getByRole("button", { name: /sign out|log out/i }).click();
    await expect(page).toHaveURL(/\/login/);
    await page.goto("/passenger/book");
    await expect(page).toHaveURL(/\/login/);

    // 4. Re-login, estimate fare, and book a ride (ProtectedRoute returns to /passenger/book)
    await loginViaUi(page, pax.email, pax.password, "/login");
    await expect(page).toHaveURL(/\/passenger\/book/);
    await expect(page.getByText(/₹/).first()).toBeVisible();

    await page.getByRole("button", { name: /request ride|book ride/i }).click();
    await expect(page).toHaveURL(/\/passenger\/rides\/.+\/finding/);

    // Cancel ride on finding page so disposable passenger has clean state
    const cancelBtn = page.getByRole("button", { name: /cancel ride/i });
    if (await cancelBtn.isVisible()) {
      await cancelBtn.click();
      const confirmCancel = page.getByRole("button", { name: /confirm cancel/i });
      if (await confirmCancel.isVisible()) {
        await confirmCancel.click();
      }
    }

    // 5. Ride history, payments & refunds pages render cleanly
    await page.goto("/passenger/rides");
    await expect(page.getByRole("heading", { name: /ride history|rides/i })).toBeVisible();

    await page.goto("/passenger/payments");
    await expect(page.getByRole("heading", { name: /payments/i })).toBeVisible();

    await page.goto("/passenger/refunds");
    await expect(page.getByRole("heading", { name: /refunds/i })).toBeVisible();

    // Verify API base URL is reachable and zero 5xx / page errors occurred
    const healthRes = await page.request.get(`${E2E_API_BASE_URL}/health`);
    expect(healthRes.status()).toBe(200);
    expect(server5xx).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
});
