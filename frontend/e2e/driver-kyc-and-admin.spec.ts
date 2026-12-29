import {
  expect,
  loginViaUi,
  registerDisposableUser,
  test,
} from "./fixtures/auth";
import { attachSyntheticKycFile } from "./helpers/kycUpload";

const ADMIN_EMAIL = "m174_admin@rideflow.example.com";
const ADMIN_PASS = "E2eAdminPass123!";

test.describe("M17.4 Driver KYC & Admin Governance E2E Workflows", () => {
  test("Driver onboarding/KYC upload/replace/download + Admin KYC review/governance/finance", async ({
    driverPage,
    adminPage,
  }) => {
    const errors: string[] = [];
    for (const p of [driverPage, adminPage]) {
      p.on("pageerror", (err) => errors.push(err.message));
      p.on("response", (res) => {
        if (res.status() >= 500) {
          errors.push(`${res.status()} ${res.url()}`);
        }
      });
    }

    // 1. Register & login disposable Driver
    const drv = await registerDisposableUser(driverPage, "driver", "E2eDrvPass123!");
    await loginViaUi(driverPage, drv.email, drv.password, "/login");
    await expect(driverPage).toHaveURL(/\/driver$/);

    // 2. Complete Driver Onboarding profile
    await driverPage.goto("/driver/onboarding");
    await driverPage.getByLabel(/full name/i).fill("M174 E2E Driver");
    await driverPage.getByLabel(/phone/i).fill(`+1555${String(Date.now()).slice(-7)}`);
    await driverPage.getByLabel(/license number/i).fill(`DL174${String(Date.now()).slice(-6)}`);
    await driverPage.getByLabel(/license state/i).fill("KA");
    await driverPage.getByLabel(/license country/i).fill("IN");
    await driverPage.getByLabel(/license expiry/i).fill("2030-12-31");
    await driverPage.getByLabel(/city/i).fill("Bengaluru");
    await driverPage.getByLabel(/service area/i).fill("Indiranagar");
    await driverPage.getByRole("button", { name: /create profile|save profile/i }).click();
    await expect(driverPage.getByText(/Driving Licence Document/i)).toBeVisible();

    // 3. Upload synthetic Driving Licence v1 (PNG), replace with v2 (PDF), verify history & download
    const dlFileInput = driverPage.locator('input[type="file"]').first();
    await attachSyntheticKycFile(dlFileInput, "png", "m174-dl-v1.png");
    await driverPage.getByRole("button", { name: /Upload Document/i }).click();
    await expect(driverPage.getByText(/Pending Review • v1/i)).toBeVisible();

    await attachSyntheticKycFile(dlFileInput, "pdf", "m174-dl-v2.pdf");
    await driverPage.getByRole("button", { name: /Replace Document/i }).click();
    await expect(driverPage.getByText(/Pending Review • v2/i)).toBeVisible();

    await driverPage.getByRole("button", { name: /History/i }).click();
    await expect(driverPage.getByText(/v1 • m174-dl-v1\.png/i)).toBeVisible();

    const dlDownloadPromise = driverPage.waitForResponse(
      (res) => res.url().includes("/drivers/me/documents/") && res.url().endsWith("/download"),
    );
    await driverPage.getByRole("button", { name: /Download/i }).first().click();
    const dlDownloadRes = await dlDownloadPromise;
    expect(dlDownloadRes.status()).toBe(200);
    expect(dlDownloadRes.headers()["cache-control"]).toContain("no-store");
    expect(dlDownloadRes.headers()["x-content-type-options"]).toBe("nosniff");

    // 4. Register Vehicle & upload synthetic RC (PDF)
    await driverPage.goto("/driver/vehicles");
    await driverPage.getByRole("button", { name: /add vehicle/i }).click();
    await driverPage.getByLabel(/make/i).fill("Toyota");
    await driverPage.getByLabel(/model/i).fill("Etios");
    await driverPage.getByLabel(/year/i).fill("2023");
    await driverPage.getByLabel(/color/i).fill("White");
    await driverPage.getByLabel(/registration/i).fill(`KA01M${String(Date.now()).slice(-4)}`);
    await driverPage.getByRole("button", { name: /register vehicle|save vehicle/i }).click();
    await expect(driverPage.getByText(/Registration Certificate \(RC\)/i)).toBeVisible();

    const rcFileInput = driverPage.locator('input[type="file"]').first();
    await attachSyntheticKycFile(rcFileInput, "pdf", "m174-rc-v1.pdf");
    await driverPage.getByRole("button", { name: /Upload Document/i }).click();
    await expect(driverPage.getByText(/Pending Review • v1/i)).toBeVisible();

    // 5. Driver trips, earnings, payouts & RBAC guard on /admin/documents
    for (const path of ["/driver/trips", "/driver/earnings", "/driver/payouts"]) {
      await driverPage.goto(path);
      await expect(driverPage).toHaveURL(new RegExp(path));
    }
    await driverPage.goto("/admin/documents");
    await expect(driverPage).not.toHaveURL(/\/admin\/documents/);

    // 6. Admin login & dashboard/KYC review workflow
    await loginViaUi(adminPage, ADMIN_EMAIL, ADMIN_PASS, "/admin/login");
    await expect(adminPage).toHaveURL(/\/admin$/);
    await expect(adminPage.getByText(/Operations Dashboard/i).first()).toBeVisible();

    await adminPage.goto("/admin/documents");
    await expect(adminPage.getByText(/KYC Document Review Queue/i)).toBeVisible();
    await expect(adminPage.getByText(/m174-dl-v2\.pdf/i).first()).toBeVisible();
    await expect(adminPage.getByText(/m174-rc-v1\.pdf/i).first()).toBeVisible();

    // Inspect DL v2 & verify history shows v1 Superseded
    const dlRow = adminPage.locator("tr", { hasText: "m174-dl-v2.pdf" }).first();
    await dlRow.getByRole("button", { name: /Inspect/i }).click();
    await expect(adminPage.getByText(/Version History \(2\)/i)).toBeVisible();
    await adminPage.getByRole("button", { name: /Close document detail/i }).click();

    // Reject DL v2 (validate short reason < 5 chars first, then valid reason)
    await dlRow.getByRole("button", { name: "Reject" }).click();
    await adminPage.getByLabel(/Rejection Reason/i).fill("bad");
    await adminPage.getByRole("button", { name: "Confirm Rejection" }).click();
    await expect(adminPage.getByText(/between 5 and 500 characters/i)).toBeVisible();
    await adminPage.getByLabel(/Rejection Reason/i).fill("Blurry synthetic E2E licence scan");
    await adminPage.getByRole("button", { name: "Confirm Rejection" }).click();
    await expect(adminPage.getByText(/rejected\./i)).toBeVisible();

    // Approve Vehicle RC v1
    const rcRow = adminPage.locator("tr", { hasText: "m174-rc-v1.pdf" }).first();
    await rcRow.getByRole("button", { name: "Approve" }).click();
    await adminPage.getByRole("button", { name: "Confirm Approval" }).click();
    await expect(adminPage.getByText(/approved\./i)).toBeVisible();

    // Verify superseded v1 has disabled Approve/Reject buttons when Current-only is unchecked
    await adminPage.getByLabel(/Current versions only/i).uncheck();
    const oldRow = adminPage.locator("tr", { hasText: "m174-dl-v1.png" }).first();
    await expect(oldRow.getByRole("button", { name: "Approve" })).toBeDisabled();
    await expect(oldRow.getByRole("button", { name: "Reject" })).toBeDisabled();

    // Check remaining Admin governance & financial routes render cleanly
    for (const path of [
      "/admin/drivers",
      "/admin/vehicles",
      "/admin/passengers",
      "/admin/rides",
      "/admin/dispatch",
      "/admin/payments",
      "/admin/payouts",
      "/admin/reconciliation",
      "/admin/reconciliation/discrepancies",
      "/admin/notifications",
      "/admin/audit-logs",
    ]) {
      await adminPage.goto(path);
      await expect(adminPage).toHaveURL(new RegExp(path.replace(/\//g, "\\/")));
    }

    expect(errors).toEqual([]);
  });
});
