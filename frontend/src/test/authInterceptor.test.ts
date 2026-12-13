import {
  AxiosError,
  AxiosHeaders,
  type AxiosAdapter,
  type AxiosResponse,
  type InternalAxiosRequestConfig,
} from "axios";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  apiClient,
  registerAuthCallbacks,
  resetAuthInterceptorState,
} from "@/api/client";
import {
  clearTokens,
  getAccessToken,
  getRefreshToken,
  setTokenPair,
} from "@/auth/tokenStorage";

function makeResponse<T>(
  config: InternalAxiosRequestConfig,
  status: number,
  data: T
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
  data: T
): AxiosError<T> {
  return new AxiosError(
    `Request failed with status ${status}`,
    "ERR_BAD_RESPONSE",
    config,
    null,
    makeResponse(config, status, data)
  );
}

describe("Token storage and Axios single-flight refresh interceptors", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    window.localStorage.clear();
    window.sessionStorage.clear();
    clearTokens();
    resetAuthInterceptorState();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
    clearTokens();
    resetAuthInterceptorState();
    window.sessionStorage.clear();
    window.localStorage.clear();
  });

  it("keeps access token in memory only and stores refresh token only in sessionStorage", () => {
    setTokenPair("access-abc", "refresh-xyz");

    expect(getAccessToken()).toBe("access-abc");
    expect(getRefreshToken()).toBe("refresh-xyz");
    expect(window.sessionStorage.getItem("rideflow.refresh_token")).toBe(
      "refresh-xyz"
    );
    expect(window.localStorage.length).toBe(0);

    // Ensure access token is never written to sessionStorage either
    const sessionValues = Array.from({ length: window.sessionStorage.length }).map(
      (_, i) => window.sessionStorage.getItem(window.sessionStorage.key(i) ?? "")
    );
    expect(sessionValues).not.toContain("access-abc");
  });

  it("rotates refresh token and deduplicates concurrent 401s into one refresh call", async () => {
    setTokenPair("expired-access", "refresh-1");

    let refreshCalls = 0;
    const seenAuthHeaders: Record<string, string[]> = {};
    const observedRefreshPayloads: string[] = [];

    const mockAdapter: AxiosAdapter = async (config) => {
      const url = config.url ?? "";
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        const body = JSON.parse(String(config.data ?? "{}")) as {
          refresh_token: string;
        };
        observedRefreshPayloads.push(body.refresh_token);
        await new Promise((resolve) => setTimeout(resolve, 20));
        return makeResponse(config, 200, {
          access_token: "fresh-access-2",
          refresh_token: "refresh-2",
          token_type: "bearer",
          expires_in: 1800,
        });
      }

      const authHeader =
        config.headers instanceof AxiosHeaders
          ? String(config.headers.get("Authorization") ?? "")
          : String((config.headers as Record<string, unknown>)?.Authorization ?? "");

      seenAuthHeaders[url] = seenAuthHeaders[url] ?? [];
      seenAuthHeaders[url].push(authHeader);

      if (authHeader === "Bearer expired-access") {
        throw makeHttpError(config, 401, { detail: "Token expired" });
      }

      expect(getRefreshToken()).toBe("refresh-2");
      return makeResponse(config, 200, { ok: true, path: url });
    };

    apiClient.defaults.adapter = mockAdapter;

    const [r1, r2, r3] = await Promise.all([
      apiClient.get("/users/me"),
      apiClient.get("/trips/active"),
      apiClient.get("/notifications"),
    ]);

    expect(r1.status).toBe(200);
    expect(r2.status).toBe(200);
    expect(r3.status).toBe(200);
    expect(refreshCalls).toBe(1);
    expect(observedRefreshPayloads).toEqual(["refresh-1"]);
    expect(getAccessToken()).toBe("fresh-access-2");
    expect(getRefreshToken()).toBe("refresh-2");
    expect(seenAuthHeaders["/users/me"]).toEqual([
      "Bearer expired-access",
      "Bearer fresh-access-2",
    ]);
  });

  it("clears session when refresh fails and does not retry infinitely", async () => {
    setTokenPair("expired-access", "bad-refresh");
    const onSessionInvalidated = vi.fn();
    const unregister = registerAuthCallbacks({ onSessionInvalidated });

    let refreshCalls = 0;
    let resourceCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/auth/refresh")) {
        refreshCalls += 1;
        throw makeHttpError(config, 401, {
          detail: "Invalid or expired refresh token.",
        });
      }
      resourceCalls += 1;
      throw makeHttpError(config, 401, { detail: "Unauthorized" });
    };

    await expect(apiClient.get("/users/me")).rejects.toBeDefined();

    expect(refreshCalls).toBe(1);
    expect(resourceCalls).toBe(1);
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
    expect(onSessionInvalidated).toHaveBeenCalledTimes(1);

    unregister();
  });

  it("excludes login, refresh, and logout from automatic 401 refresh", async () => {
    setTokenPair("valid-access", "refresh-1");
    let refreshCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/auth/refresh")) {
        refreshCalls += 1;
      }
      throw makeHttpError(config, 401, { detail: "Invalid email or password." });
    };

    await expect(
      apiClient.post("/auth/login", { email: "a@b.com", password: "wrong" })
    ).rejects.toBeDefined();
    await expect(
      apiClient.post("/auth/logout", { refresh_token: "refresh-1" })
    ).rejects.toBeDefined();

    expect(refreshCalls).toBe(0);
  });

  it("retries failed requests at most once if refreshed token also returns 401", async () => {
    setTokenPair("access-1", "refresh-1");
    let resourceCalls = 0;
    let refreshCalls = 0;

    apiClient.defaults.adapter = async (config) => {
      if ((config.url ?? "").endsWith("/auth/refresh")) {
        refreshCalls += 1;
        return makeResponse(config, 200, {
          access_token: "access-2",
          refresh_token: "refresh-2",
          token_type: "bearer",
          expires_in: 1800,
        });
      }
      resourceCalls += 1;
      throw makeHttpError(config, 401, { detail: "Still unauthorized" });
    };

    await expect(apiClient.get("/users/me")).rejects.toBeDefined();

    expect(refreshCalls).toBe(1);
    expect(resourceCalls).toBe(2);
    expect(getAccessToken()).toBeNull();
    expect(getRefreshToken()).toBeNull();
  });
});
