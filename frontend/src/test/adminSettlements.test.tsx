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
import type { SettlementBatchDetailRead } from "@/types/admin";

function makeResponse<T>(
  config: InternalAxiosRequestConfig,
  status: number,
  data: T,
): AxiosResponse<T> {
  return { data, status, statusText: String(status), headers: {}, config };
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

function makeAdminUser() {
  return {
    id: "usr-admin-21",
    email: "ops.lead@rideflow.in",
    role: "admin" as const,
    is_active: true,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function makeBatchDetail(
  overrides: Partial<SettlementBatchDetailRead> = {},
): SettlementBatchDetailRead {
  return {
    id: "batch-21-1",
    batch_reference: "rf_batch_20270101abc",
    idempotency_key: "settlement-batch-1",
    provider: "fake",
    status: "partially_failed",
    total_payouts_count: 2,
    succeeded_count: 1,
    failed_count: 1,
    total_amount_paise: 50000,
    currency: "INR",
    created_by_user_id: "usr-admin-21",
    started_at: "2027-01-01T10:00:00Z",
    completed_at: "2027-01-01T10:00:05Z",
    notes: "Evening sweep",
    created_at: "2027-01-01T10:00:00Z",
    updated_at: "2027-01-01T10:00:05Z",
    items: [
      {
        id: "item-1",
        batch_id: "batch-21-1",
        payout_id: "po-1",
        driver_profile_id: "drv-1",
        amount_paise: 30000,
        item_status: "paid",
        error_message: null,
        created_at: "2027-01-01T10:00:00Z",
        updated_at: "2027-01-01T10:00:04Z",
      },
      {
        id: "item-2",
        batch_id: "batch-21-1",
        payout_id: "po-2",
        driver_profile_id: "drv-2",
        amount_paise: 20000,
        item_status: "failed",
        error_message: "Gateway rejected [REDACTED]",
        created_at: "2027-01-01T10:00:00Z",
        updated_at: "2027-01-01T10:00:05Z",
      },
    ],
    ...overrides,
  };
}

function renderAdminPayouts() {
  const router = createMemoryRouter(appRoutes, {
    initialEntries: ["/admin/payouts"],
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <RouterProvider router={router} />
      </AuthProvider>
    </QueryClientProvider>,
  );
}

describe("M21.2 Admin Settlement Batch Management", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    queryClient.clear();
    clearTokens();
    resetAuthInterceptorState();
    setTokenPair("admin-access-token", "admin-refresh-token");
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    queryClient.clear();
  });

  it("creates settlement batches, inspects failed items, retries with fresh Idempotency-Key, and surfaces 409 conflicts", async () => {
    const user = userEvent.setup();
    let batchState = makeBatchDetail();
    let batchesList: SettlementBatchDetailRead[] = [];
    const createIdemKeys: string[] = [];
    const retryIdemKeys: string[] = [];
    const listParamsSeen: Array<Record<string, unknown>> = [];
    let failRetryConflict = true;
    let releaseRetryGate = () => {};
    const retryGate = new Promise<void>((resolve) => {
      releaseRetryGate = resolve;
    });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      const headers = config.headers as Record<string, string> | undefined;

      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeAdminUser());
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (method === "GET" && url.endsWith("/admin/payouts/pending")) {
        return makeResponse(config, 200, {
          items: [],
          total: 0,
          limit: 20,
          offset: 0,
        });
      }
      if (method === "GET" && url.endsWith("/admin/settlements/batches")) {
        const params = (config.params ?? {}) as Record<string, unknown>;
        listParamsSeen.push(params);
        return makeResponse(config, 200, {
          items: batchesList,
          total: batchesList.length,
          limit: 20,
          offset: 0,
        });
      }
      if (method === "POST" && url.endsWith("/admin/settlements/batches")) {
        createIdemKeys.push(String(headers?.["Idempotency-Key"] ?? ""));
        batchesList = [batchState];
        return makeResponse(config, 201, batchState);
      }
      if (method === "GET" && url.endsWith("/admin/settlements/batches/batch-21-1")) {
        return makeResponse(config, 200, batchState);
      }
      if (
        method === "POST" &&
        url.endsWith("/admin/settlements/batches/batch-21-1/retry-failed")
      ) {
        retryIdemKeys.push(String(headers?.["Idempotency-Key"] ?? ""));
        if (failRetryConflict) {
          failRetryConflict = false;
          await retryGate;
          throw makeHttpError(config, 409, {
            detail: "Settlement batch retry is already in progress.",
          });
        }
        batchState = makeBatchDetail({
          status: "completed",
          succeeded_count: 2,
          failed_count: 0,
          items: batchState.items.map((item) => ({
            ...item,
            item_status: "paid",
            error_message: null,
          })),
        });
        batchesList = [batchState];
        return makeResponse(config, 200, batchState);
      }
      throw new Error(`Unexpected call: ${method} ${url}`);
    };

    renderAdminPayouts();

    await user.click(
      await screen.findByRole("button", { name: "Settlement Batches" }),
    );
    expect(
      await screen.findByText("No settlement batches found."),
    ).toBeInTheDocument();

    // Create batch with confirmation dialog
    await user.type(screen.getByLabelText("Batch Notes (optional)"), "Evening sweep");
    await user.click(
      screen.getByRole("button", { name: "Create Settlement Batch" }),
    );
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Confirm Batch" }));

    expect(
      await screen.findByText(/rf_batch_20270101abc \(partially_failed\)/i),
    ).toBeInTheDocument();
    expect(createIdemKeys).toHaveLength(1);
    expect(createIdemKeys[0].length).toBeGreaterThan(10);

    // Detail view shows sanitized error message for failed item
    expect(screen.getByText("Gateway rejected [REDACTED]")).toBeInTheDocument();

    // Filter batches by status
    await user.selectOptions(
      screen.getByLabelText("Filter batches by status"),
      "partially_failed",
    );
    await waitFor(() => {
      expect(
        listParamsSeen.some((p) => p.status === "partially_failed"),
      ).toBe(true);
    });

    // Retry failed items: button disabled while pending, surfaces 409 conflict
    await user.click(screen.getByRole("button", { name: "Retry Failed Items" }));
    expect(screen.getByRole("alertdialog")).toBeInTheDocument();
    const confirmRetryBtn = screen.getByRole("button", { name: "Confirm Retry" });
    await user.click(confirmRetryBtn);

    expect(
      screen.getByRole("button", { name: "Retrying..." }),
    ).toBeDisabled();
    releaseRetryGate();

    expect(
      await screen.findByText("Settlement batch retry is already in progress."),
    ).toBeInTheDocument();

    // Retry again -> succeeds with a distinct fresh Idempotency-Key
    await user.click(screen.getByRole("button", { name: "Confirm Retry" }));
    expect(
      await screen.findByText(/2 succeeded, 0 failed/i),
    ).toBeInTheDocument();
    expect(retryIdemKeys).toHaveLength(2);
    expect(retryIdemKeys[0]).not.toBe(retryIdemKeys[1]);
    expect(retryIdemKeys[0]).not.toBe(createIdemKeys[0]);
  });
});
