function getDefaultWsBaseUrl(): string {
  if (typeof window !== "undefined" && window.location?.host) {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${protocol}//${window.location.host}/api/v1/ws`;
  }
  return "/api/v1/ws";
}

export const env = {
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL?.trim() || "/api/v1",
  wsBaseUrl:
    import.meta.env.VITE_WS_BASE_URL?.trim() || getDefaultWsBaseUrl(),
} as const;
