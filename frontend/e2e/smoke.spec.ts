import { expect, test } from "./fixtures/auth";
import { createSyntheticKycFile } from "./helpers/kycUpload";

test.describe("M17.2 Playwright Foundation Smoke", () => {
  test("renders public auth routes without runtime console errors", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.goto("/login");
    await expect(page.getByRole("heading", { name: /sign in/i })).toBeVisible();

    await page.goto("/register");
    await expect(
      page.getByRole("heading", { name: /create.*account|register/i }),
    ).toBeVisible();

    await page.goto("/admin/login");
    await expect(
      page.getByRole("heading", { name: /operations console sign in/i }),
    ).toBeVisible();

    expect(pageErrors).toEqual([]);
  });

  test("provides isolated role fixtures and synthetic KYC file helpers", async ({
    passengerPage,
    driverPage,
    adminPage,
  }) => {
    expect(passengerPage).not.toBe(driverPage);
    expect(driverPage).not.toBe(adminPage);

    const png = createSyntheticKycFile("png");
    const pdf = createSyntheticKycFile("pdf");
    expect(png.buffer.subarray(0, 4).toString("hex")).toBe("89504e47");
    expect(pdf.buffer.subarray(0, 5).toString("utf-8")).toBe("%PDF-");
  });
});
