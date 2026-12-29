import { test as base, type Page } from "@playwright/test";

export const E2E_API_BASE_URL =
  process.env.PLAYWRIGHT_API_BASE_URL || "http://127.0.0.1:8001/api/v1";

export interface DisposableCredentials {
  email: string;
  password: string;
  role: "passenger" | "driver";
}

export function makeDisposableEmail(prefix: string): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${prefix}_${Date.now()}_${rand}@rideflow.example.com`;
}

export async function registerDisposableUser(
  page: Page,
  role: "passenger" | "driver",
  password = "E2eTestPassword123!",
): Promise<DisposableCredentials> {
  const email = makeDisposableEmail(`e2e_${role}`);
  const resp = await page.request.post(`${E2E_API_BASE_URL}/auth/register`, {
    data: { email, password, role },
  });
  if (!resp.ok()) {
    throw new Error(
      `Failed to register disposable ${role}: ${resp.status()} ${await resp.text()}`,
    );
  }
  return { email, password, role };
}

export async function loginViaUi(
  page: Page,
  email: string,
  password: string,
  loginPath: "/login" | "/admin/login" = "/login",
): Promise<void> {
  await page.goto(loginPath);
  await page.getByRole("textbox", { name: /email/i }).fill(email);
  await page.getByRole("textbox", { name: /password/i }).fill(password);
  await page.getByRole("button", { name: /sign in|log in/i }).click();
  await page.waitForURL((url) => !url.pathname.endsWith(loginPath));
}

export interface RideFlowRoleFixtures {
  passengerPage: Page;
  driverPage: Page;
  adminPage: Page;
}

/**
 * Reusable isolated browser-context fixtures for Passenger, Driver, and Admin
 * multi-role workflows (used in M17.4 E2E suites).
 */
export const test = base.extend<RideFlowRoleFixtures>({
  passengerPage: async ({ browser }, use) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await use(page);
    await context.close();
  },
  driverPage: async ({ browser }, use) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await use(page);
    await context.close();
  },
  adminPage: async ({ browser }, use) => {
    const context = await browser.newContext();
    const page = await context.newPage();
    await use(page);
    await context.close();
  },
});

export { expect } from "@playwright/test";
