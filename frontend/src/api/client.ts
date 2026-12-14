import axios, {
  AxiosHeaders,
  type AxiosError,
  type AxiosRequestConfig,
  type InternalAxiosRequestConfig,
} from "axios";
import {
  clearTokens,
  getAccessToken,
  getRefreshToken,
  setTokenPair,
} from "@/auth/tokenStorage";
import { env } from "@/lib/env";
import type { TokenPairResponse } from "@/types/auth";
import type { ApiErrorDetail } from "@/types/common";

declare module "axios" {
  export interface AxiosRequestConfig {
    _retry?: boolean;
    _skipAuthRefresh?: boolean;
  }
}

const AUTH_REFRESH_EXCLUDED_PATHS = [
  "/auth/login",
  "/auth/refresh",
  "/auth/logout",
] as const;

export function isAuthRefreshExcluded(url?: string): boolean {
  if (!url) {
    return false;
  }
  const normalizedPath = url.split("?")[0].toLowerCase();
  return AUTH_REFRESH_EXCLUDED_PATHS.some(
    (path) => normalizedPath === path || normalizedPath.endsWith(path)
  );
}

function setAuthorizationHeader(
  config: Pick<InternalAxiosRequestConfig, "headers">,
  token: string
): void {
  const bearer = `Bearer ${token}`;
  if (config.headers instanceof AxiosHeaders) {
    config.headers.set("Authorization", bearer);
    return;
  }
  if (config.headers && typeof (config.headers as AxiosHeaders).set === "function") {
    (config.headers as AxiosHeaders).set("Authorization", bearer);
    return;
  }
  config.headers = new AxiosHeaders({
    ...(config.headers as Record<string, string> | undefined),
    Authorization: bearer,
  });
}

function isInactiveAccountError(error: AxiosError<ApiErrorDetail>): boolean {
  if (error.response?.status !== 403) {
    return false;
  }
  const detail = error.response.data?.detail;
  return (
    typeof detail === "string" && detail.toLowerCase().includes("inactive")
  );
}

export interface AuthInterceptorCallbacks {
  onTokensRefreshed?: (accessToken: string) => void;
  onSessionInvalidated?: () => void;
}

let callbacks: AuthInterceptorCallbacks = {};
let inFlightRefreshPromise: Promise<string | null> | null = null;

export function registerAuthCallbacks(
  nextCallbacks: AuthInterceptorCallbacks
): () => void {
  callbacks = nextCallbacks;
  return () => {
    if (callbacks === nextCallbacks) {
      callbacks = {};
    }
  };
}

export function resetAuthInterceptorState(): void {
  inFlightRefreshPromise = null;
}

function invalidateSession(): void {
  clearTokens();
  callbacks.onSessionInvalidated?.();
}

export const apiClient = axios.create({
  baseURL: env.apiBaseUrl,
  headers: {
    "Content-Type": "application/json",
    Accept: "application/json",
  },
  timeout: 15_000,
});

/**
 * Single-flight refresh coordinator shared across 401 retries and explicit
 * session restoration. Stores the rotated refresh token before resolving so
 * subsequent retries always use the latest token pair.
 */
export function performSingleFlightRefresh(): Promise<string | null> {
  if (inFlightRefreshPromise) {
    return inFlightRefreshPromise;
  }

  const currentRefreshToken = getRefreshToken();
  if (!currentRefreshToken) {
    invalidateSession();
    return Promise.resolve(null);
  }

  inFlightRefreshPromise = (async () => {
    try {
      const response = await apiClient.post<TokenPairResponse>(
        "/auth/refresh",
        { refresh_token: currentRefreshToken },
        { _skipAuthRefresh: true }
      );
      const { access_token, refresh_token } = response.data;
      setTokenPair(access_token, refresh_token);
      callbacks.onTokensRefreshed?.(access_token);
      return access_token;
    } catch {
      invalidateSession();
      return null;
    } finally {
      inFlightRefreshPromise = null;
    }
  })();

  return inFlightRefreshPromise;
}

apiClient.interceptors.request.use((config) => {
  if (config._skipAuthRefresh || isAuthRefreshExcluded(config.url)) {
    return config;
  }

  const token = getAccessToken();
  if (token) {
    setAuthorizationHeader(config, token);
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  async (error: AxiosError<ApiErrorDetail>) => {
    const originalRequest = error.config as AxiosRequestConfig | undefined;
    const status = error.response?.status;

    if (!originalRequest) {
      return Promise.reject(error);
    }

    const excluded =
      originalRequest._skipAuthRefresh ||
      isAuthRefreshExcluded(originalRequest.url);

    if (isInactiveAccountError(error) && !excluded) {
      invalidateSession();
      return Promise.reject(error);
    }

    if (status === 401 && !excluded) {
      if (originalRequest._retry) {
        invalidateSession();
        return Promise.reject(error);
      }

      originalRequest._retry = true;
      const newAccessToken = await performSingleFlightRefresh();
      if (!newAccessToken) {
        return Promise.reject(error);
      }

      const retryConfig: AxiosRequestConfig & {
        headers: AxiosHeaders;
      } = {
        ...originalRequest,
        headers:
          originalRequest.headers instanceof AxiosHeaders
            ? originalRequest.headers
            : new AxiosHeaders(
                originalRequest.headers as Record<string, string> | undefined
              ),
      };
      setAuthorizationHeader(retryConfig, newAccessToken);
      return apiClient(retryConfig);
    }

    return Promise.reject(error);
  }
);

