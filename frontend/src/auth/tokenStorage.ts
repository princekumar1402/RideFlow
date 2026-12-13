const REFRESH_TOKEN_STORAGE_KEY = "rideflow.refresh_token";

/**
 * Access tokens live strictly in memory (never localStorage or sessionStorage).
 * Refresh tokens live in sessionStorage so tabs retain sessions across reloads
 * without persisting indefinitely across browser restarts.
 */
let inMemoryAccessToken: string | null = null;

function getSessionStorageSafe(): Storage | null {
  try {
    if (typeof window !== "undefined" && window.sessionStorage) {
      return window.sessionStorage;
    }
  } catch {
    return null;
  }
  return null;
}

export function getAccessToken(): string | null {
  return inMemoryAccessToken;
}

export function setAccessToken(token: string | null): void {
  inMemoryAccessToken = token && token.length > 0 ? token : null;
}

export function getRefreshToken(): string | null {
  const storage = getSessionStorageSafe();
  if (!storage) {
    return null;
  }
  try {
    const value = storage.getItem(REFRESH_TOKEN_STORAGE_KEY);
    return value && value.length > 0 ? value : null;
  } catch {
    return null;
  }
}

export function setRefreshToken(token: string | null): void {
  const storage = getSessionStorageSafe();
  if (!storage) {
    return;
  }
  try {
    if (token && token.length > 0) {
      storage.setItem(REFRESH_TOKEN_STORAGE_KEY, token);
    } else {
      storage.removeItem(REFRESH_TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota/security errors in restricted environments.
  }
}

export function setTokenPair(accessToken: string, refreshToken: string): void {
  setAccessToken(accessToken);
  setRefreshToken(refreshToken);
}

export function clearTokens(): void {
  setAccessToken(null);
  setRefreshToken(null);
}
