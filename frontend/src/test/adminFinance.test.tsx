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
import type {
  AdminPayoutRead,
  FinancialDiscrepancyRead,
  FinancialReconciliationRunRead,
} from "@/types/admin";
import type { UserRole } from "@/types/common";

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

function makeUser(role: UserRole = "admin") {
  return {
    id: `usr-${role}-1`,
    email: role === "admin" ? "ops.lead@rideflow.in" : "user@rideflow.in",
    role,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makePayout(
  idx: number,
  overrides: Partial<AdminPayoutRead> = {},
): AdminPayoutRead {
  return {
    id: `po-${idx}`,
    driver_profile_id: `drv-${idx}`,
    payout_method_id: `pm-${idx}`,
    initiated_by_user_id: `usr-drv-${idx}`,
    approved_by_user_id: null,
    provider: "bank_transfer",
    status: "pending",
    amount_paise: 150000,
    currency: "INR",
    gateway_payout_id: null,
    manual_review_required: false,
    approved_at: null,
    paid_at: null,
    failed_at: null,
    reversed_at: null,
    failure_reason: null,
    created_at: "2026-12-15T10:00:00Z",
    updated_at: "2026-12-15T10:00:00Z",
    ...overrides,
  };
}

function makeRun(
  idx: number,
  overrides: Partial<FinancialReconciliationRunRead> = {},
): FinancialReconciliationRunRead {
  return {
    id: `run-${idx}`,
    run_type: "manual",
    status: "completed",
    triggered_by_user_id: "usr-admin-1",
    lookback_hours: 24,
    batch_size: 100,
    started_at: "2026-12-15T09:00:00Z",
    completed_at: "2026-12-15T09:01:00Z",
    summary_counts: { matched: 40, discrepancies: 1 },
    error_description: null,
    created_at: "2026-12-15T09:00:00Z",
    ...overrides,
  };
}

function makeDiscrepancy(
  idx: number,
  overrides: Partial<FinancialDiscrepancyRead> = {},
): FinancialDiscrepancyRead {
  return {
    id: `disc-${idx}`,
    discrepancy_code: "missing_earning",
    severity: "high",
    status: "open",
    entity_type: "payment",
    entity_id: `pay-${idx}`,
    dedupe_key: `dk-${idx}`,
    occurrence_count: 1,
    first_detected_run_id: "run-1",
    last_detected_run_id: "run-1",
    expected_amount_paise: 184000,
    actual_amount_paise: 116000,
    currency: "INR",
    details_sanitized: {},
    resolved_by_user_id: null,
    resolution_action: null,
    resolution_reason: null,
    resolved_at: null,
    created_at: "2026-12-15T09:00:00Z",
    updated_at: "2026-12-15T09:00:00Z",
    ...overrides,
  };
}

function renderAdminRoute(initialPath: string) {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: [initialPath],
  });
  const view = render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
  return { ...view, router };
}

describe("M13.2C Admin Payout & Financial Reconciliation", () => {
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
  });

  it("renders pending payouts with INR formatting, pagination, duplicate protection, and approve confirmation", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    let resolveApprove: (() => void) | null = null;
    let payouts = Array.from({ length: 20 }, (_, i) =>
      makePayout(i + 1, { amount_paise: 150000 }),
    );

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, { status: "ok", user_id: "usr-admin-1", role: "admin" });
      }
      if (url.endsWith("/admin/payouts/pending") && method === "GET") {
        const offset = Number((config.params as { offset?: number } | undefined)?.offset ?? 0);
        const page = offset >= 20 ? [] : payouts;
        return makeResponse(config, 200, {
          items: page,
          total: 25,
          limit: 20,
          offset,
        });
      }
      if (url.endsWith("/admin/payouts/po-1") && method === "GET") {
        return makeResponse(config, 200, payouts[0]);
      }
      if (url.endsWith("/admin/payouts/po-1/approve") && method === "POST") {
        if (resolveApprove === null) {
          await new Promise<void>((resolve) => {
            resolveApprove = resolve;
          });
        }
        payouts = payouts.filter((p) => p.id !== "po-1");
        return makeResponse(
          config,
          200,
          makePayout(1, { status: "paid", approved_by_user_id: "usr-admin-1" }),
        );
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderAdminRoute("/admin/payouts");

    expect(await screen.findByText("Page Total: ₹30,000.00")).toBeInTheDocument();
    expect(screen.getByText("Offline Bank-Batch Settlement")).toBeInTheDocument();

    // Pagination to empty page 2 retains Previous
    await user.click(screen.getByRole("button", { name: /next/i }));
    expect(
      await screen.findByText(/No more pending payouts on this page/i),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /previous/i }));
    expect(await screen.findByText("Page Total: ₹30,000.00")).toBeInTheDocument();

    // Approve with confirmation + duplicate submission protection
    const approveButtons = screen.getAllByRole("button", { name: "Approve" });
    await user.click(approveButtons[0]);
    const confirmBtn = screen.getByRole("button", { name: "Confirm approve" });
    await user.click(confirmBtn);
    await waitFor(() => {
      expect(confirmBtn).toBeDisabled();
    });
    resolveApprove!();
    expect(
      await screen.findByText(/Payout ₹1,500\.00 approved \(paid\)/i),
    ).toBeInTheDocument();
  });

  it("renders reconciliation runs, filters, empty/error states, and triggers dry-run reconciliation", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    let shouldFail = true;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, { status: "ok", user_id: "usr-admin-1", role: "admin" });
      }
      if (url.endsWith("/admin/reconciliation/runs") && method === "GET") {
        if (shouldFail) {
          throw makeHttpError(config, 500, { detail: "Recon store unavailable" });
        }
        const params = (config.params ?? {}) as { run_status?: string };
        if (params.run_status === "failed") {
          return makeResponse(config, 200, { items: [], total: 0, limit: 20, offset: 0 });
        }
        return makeResponse(config, 200, { items: [makeRun(1)], total: 1, limit: 20, offset: 0 });
      }
      if (url.endsWith("/admin/reconciliation/runs") && method === "POST") {
        return makeResponse(config, 200, {
          run_id: null,
          run_type: "manual",
          dry_run: true,
          status: "completed",
          lookback_hours: 24,
          batch_size: 100,
          summary_counts: { checked: 10 },
          findings: [],
        });
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderAdminRoute("/admin/reconciliation");

    expect(
      await screen.findByText("Recon store unavailable", {}, { timeout: 3000 }),
    ).toBeInTheDocument();
    shouldFail = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("matched: 40")).toBeInTheDocument();

    // Trigger dry-run reconciliation
    await user.click(screen.getByLabelText("Dry Run"));
    await user.click(
      screen.getByRole("button", { name: /trigger reconciliation run/i }),
    );
    expect(
      await screen.findByText(/Reconciliation \(dry run\) finished/i),
    ).toBeInTheDocument();

    // Empty filtered state
    await user.selectOptions(screen.getByLabelText("Run Status"), "failed");
    expect(
      await screen.findByText("No financial reconciliation runs found."),
    ).toBeInTheDocument();
  });

  it("renders discrepancies with INR delta, validates reason, reuses Idempotency-Key on retry, and resolves", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    const capturedKeys: string[] = [];
    let failResolveOnce = true;

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("admin"));
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      if (url.endsWith("/admin/status")) {
        return makeResponse(config, 200, { status: "ok", user_id: "usr-admin-1", role: "admin" });
      }
      if (url.endsWith("/admin/reconciliation/discrepancies") && method === "GET") {
        return makeResponse(config, 200, {
          items: [makeDiscrepancy(1)],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      if (
        url.endsWith("/admin/reconciliation/discrepancies/disc-1") &&
        method === "GET"
      ) {
        return makeResponse(config, 200, {
          ...makeDiscrepancy(1),
          observations: [],
        });
      }
      if (
        url.endsWith("/admin/reconciliation/discrepancies/disc-1/resolve") &&
        method === "POST"
      ) {
        const headers = config.headers as Record<string, string>;
        capturedKeys.push(
          String(headers["Idempotency-Key"] ?? headers["idempotency-key"]),
        );
        if (failResolveOnce) {
          failResolveOnce = false;
          throw makeHttpError(config, 403, {
            detail: "Separation of duties violation.",
          });
        }
        return makeResponse(
          config,
          200,
          makeDiscrepancy(1, {
            status: "resolved",
            resolution_action: "confirm_resolved",
            resolution_reason: "Verified against gateway settlement report",
          }),
        );
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderAdminRoute("/admin/reconciliation/discrepancies");

    expect(await screen.findByText("missing_earning")).toBeInTheDocument();
    expect(screen.getByText("₹680.00")).toBeInTheDocument();

    await user.click(screen.getByText("missing_earning"));
    expect(await screen.findByText("₹1,840.00")).toBeInTheDocument();
    expect(screen.getByText("₹1,160.00")).toBeInTheDocument();

    // Validation < 10 chars
    await user.type(screen.getByLabelText("Resolution Note (10–500 characters)"), "short");
    await user.click(
      screen.getByRole("button", { name: "Mark Discrepancy Resolved" }),
    );
    expect(
      await screen.findByText("Reason must be at least 10 characters."),
    ).toBeInTheDocument();

    // Retry after 403 -> reuses exact same Idempotency-Key
    await user.clear(screen.getByLabelText("Resolution Note (10–500 characters)"));
    await user.type(
      screen.getByLabelText("Resolution Note (10–500 characters)"),
      "Verified against gateway settlement report",
    );
    await user.click(
      screen.getByRole("button", { name: "Mark Discrepancy Resolved" }),
    );
    expect(
      await screen.findByText("Separation of duties violation."),
    ).toBeInTheDocument();

    await user.click(
      screen.getByRole("button", { name: "Mark Discrepancy Resolved" }),
    );
    expect(
      await screen.findByText(/marked resolved \(confirm_resolved\)/i),
    ).toBeInTheDocument();
    expect(capturedKeys).toHaveLength(2);
    expect(capturedKeys[1]).toBe(capturedKeys[0]);
  });

  it("enforces admin role isolation on financial routes", async () => {
    setTokenPair("drv-acc", "drv-ref");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("driver"));
      }
      if (url.endsWith("/drivers/me/profile")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    for (const path of [
      "/admin/payouts",
      "/admin/reconciliation",
      "/admin/reconciliation/discrepancies",
    ]) {
      const view = renderAdminRoute(path);
      await waitFor(() => {
        expect(view.router.state.location.pathname).toBe("/driver");
      });
      view.unmount();
      queryClient.clear();
    }
  });
});
