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

describe("M13.2D Admin Notifications & Audit Logs", () => {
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

  it("renders notification summary with lookback window, deliveries, detail attempts, and manual retry", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");
    const retryKeys: string[] = [];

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
      if (url.endsWith("/admin/notifications/summary")) {
        const hours = Number((config.params as { lookback_hours?: number })?.lookback_hours ?? 24);
        return makeResponse(config, 200, {
          lookback_hours: hours,
          total: hours === 72 ? 120 : 42,
          by_status: { sent: hours === 72 ? 115 : 40, failed: hours === 72 ? 5 : 2 },
          by_channel: { email: hours === 72 ? 60 : 12 },
          by_category: { payout: hours === 72 ? 20 : 7 },
        });
      }
      if (url.endsWith("/admin/notifications/deliveries") && method === "GET") {
        return makeResponse(config, 200, {
          total: 1,
          limit: 20,
          offset: 0,
          items: [
            {
              id: "del-1",
              notification_id: "not-1",
              recipient_user_id: "usr-drv-1",
              category: "payout",
              channel: "email",
              status: "failed",
              attempt_count: 3,
              max_attempts: 3,
              next_retry_at: null,
              provider_name: "fake_email",
              provider_message_id: null,
              last_error: "SMTP timeout",
              sent_at: null,
              is_leased: false,
              lease_expires_at: null,
              created_at: "2026-12-15T10:00:00Z",
              updated_at: "2026-12-15T10:01:00Z",
            },
          ],
        });
      }
      if (url.endsWith("/admin/notifications/deliveries/del-1") && method === "GET") {
        return makeResponse(config, 200, {
          id: "del-1",
          notification_id: "not-1",
          recipient_user_id: "usr-drv-1",
          category: "payout",
          channel: "email",
          status: "failed",
          attempt_count: 3,
          max_attempts: 3,
          next_retry_at: null,
          provider_name: "fake_email",
          provider_message_id: null,
          last_error: "SMTP timeout",
          sent_at: null,
          is_leased: false,
          lease_expires_at: null,
          created_at: "2026-12-15T10:00:00Z",
          updated_at: "2026-12-15T10:01:00Z",
          attempts: [
            {
              id: "att-1",
              delivery_id: "del-1",
              notification_id: "not-1",
              notification_category: "payout",
              attempt_number: 1,
              event_type: "failed",
              provider_name: "fake_email",
              provider_message_id: null,
              error_code: "TIMEOUT",
              error_message: "SMTP timeout",
              created_at: "2026-12-15T10:00:30Z",
            },
          ],
        });
      }
      if (url.endsWith("/admin/notifications/deliveries/del-1/retry") && method === "POST") {
        const headers = config.headers as Record<string, string>;
        retryKeys.push(String(headers["Idempotency-Key"] ?? headers["idempotency-key"]));
        return makeResponse(config, 200, {
          delivery_id: "del-1",
          previous_status: "failed",
          new_status: "retryable",
          attempt_count: 3,
          max_attempts: 4,
          next_retry_at: "2026-12-15T10:05:00Z",
          idempotent_replay: false,
          audit_log_id: "faud-1",
        });
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderAdminRoute("/admin/notifications");

    expect(await screen.findByText("Total: 42")).toBeInTheDocument();
    expect(await screen.findAllByText("SMTP timeout")).not.toHaveLength(0);

    // Change lookback window to 72h
    await user.selectOptions(screen.getByLabelText("Window:"), "72");
    expect(await screen.findByText("Total: 120")).toBeInTheDocument();

    // Open detail
    await user.click(screen.getByRole("button", { name: "Details" }));
    expect(await screen.findByText("Delivery Detail")).toBeInTheDocument();

    // Retry validation + submission
    await user.click(screen.getByRole("button", { name: "Retry" }));
    await user.type(screen.getByLabelText("Audit Reason (10–500 characters)"), "short");
    await user.click(screen.getByRole("button", { name: "Confirm Action" }));
    expect(
      await screen.findByText("Reason must be at least 10 characters."),
    ).toBeInTheDocument();

    await user.clear(screen.getByLabelText("Audit Reason (10–500 characters)"));
    await user.type(
      screen.getByLabelText("Audit Reason (10–500 characters)"),
      "Provider recovered, retrying payout email",
    );
    await user.click(screen.getByRole("button", { name: "Confirm Action" }));
    expect(
      await screen.findByText(/Delivery del-1 queued \(failed → retryable\)/i),
    ).toBeInTheDocument();
    expect(retryKeys).toHaveLength(1);
  });

  it("renders Admin Operations and Financial Audit Log tabs with filters, pagination, and detail inspection", async () => {
    const user = userEvent.setup();
    setTokenPair("adm-acc", "adm-ref");

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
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
      if (url.endsWith("/admin/audit-logs")) {
        return makeResponse(config, 200, {
          total: 1,
          limit: 20,
          offset: 0,
          items: [
            {
              id: "aud-1",
              admin_user_id: "usr-admin-1",
              target_type: "driver_profile",
              target_user_id: "usr-drv-1",
              target_driver_profile_id: "drv-1",
              target_vehicle_id: null,
              action: "driver_approved",
              previous_status: "pending",
              new_status: "approved",
              reason: "All license details verified",
              audit_metadata: { city: "Bengaluru" },
              created_at: "2026-12-15T09:00:00Z",
            },
          ],
        });
      }
      if (url.endsWith("/admin/reconciliation/audit-logs")) {
        return makeResponse(config, 200, {
          items: [
            {
              id: "faud-1",
              admin_user_id: "usr-admin-1",
              action: "manual_retry_delivery",
              entity_type: "notification_delivery",
              entity_id: "del-1",
              discrepancy_id: null,
              reason: "Provider recovered, retrying payout email",
              before_state: { status: "failed" },
              after_state: { status: "retryable" },
              created_at: "2026-12-15T10:05:00Z",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    renderAdminRoute("/admin/audit-logs");

    await user.click(await screen.findByRole("button", { name: "Inspect" }));
    expect(await screen.findByText(/All license details verified/i)).toBeInTheDocument();

    // Switch to Financial & Notification Audit tab
    await user.click(
      screen.getByRole("button", { name: /financial & notification audit/i }),
    );
    expect(await screen.findByText("manual_retry_delivery")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Inspect" }));
    expect(await screen.findByText("Before State")).toBeInTheDocument();
    expect(screen.getByText("After State")).toBeInTheDocument();
  });

  it("enforces admin role isolation on notifications and audit-logs routes", async () => {
    setTokenPair("pax-acc", "pax-ref");
    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/users/me")) {
        return makeResponse(config, 200, makeUser("passenger"));
      }
      if (url.endsWith("/users/me/passenger-profile")) {
        throw makeHttpError(config, 404, { detail: "Not found" });
      }
      if (url.endsWith("/notifications/unread-count")) {
        return makeResponse(config, 200, { unread_count: 0 });
      }
      if (url.endsWith("/rides")) {
        return makeResponse(config, 200, { total: 0, limit: 10, offset: 0, items: [] });
      }
      if (url.endsWith("/ws/tickets")) {
        throw makeHttpError(config, 503, { detail: "WS disabled" });
      }
      throw new Error(`Unhandled URL: ${url}`);
    };

    for (const path of ["/admin/notifications", "/admin/audit-logs"]) {
      const view = renderAdminRoute(path);
      await waitFor(() => {
        expect(view.router.state.location.pathname).toBe("/passenger");
      });
      view.unmount();
      queryClient.clear();
    }
  });
});
