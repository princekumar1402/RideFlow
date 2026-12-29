function getDefaultWsBaseUrl(): string {
  if (typeof window !== "undefined" && window.location?.host) {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    return `${protocol}//${window.location.host}/api/v1/ws`;
  }
  return "/api/v1/ws";
}

function parseOptionalNumber(raw: string | undefined): number | undefined {
  const trimmed = raw?.trim();
  if (!trimmed) {
    return undefined;
  }
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : undefined;
}

export const env = {
  apiBaseUrl: import.meta.env.VITE_API_BASE_URL?.trim() || "/api/v1",
  wsBaseUrl:
    import.meta.env.VITE_WS_BASE_URL?.trim() || getDefaultWsBaseUrl(),
  mapStyleUrl: import.meta.env.VITE_MAP_STYLE_URL?.trim() || undefined,
  mapDefaultLat: parseOptionalNumber(import.meta.env.VITE_MAP_DEFAULT_LAT),
  mapDefaultLng: parseOptionalNumber(import.meta.env.VITE_MAP_DEFAULT_LNG),
  mapDefaultZoom: parseOptionalNumber(import.meta.env.VITE_MAP_DEFAULT_ZOOM),
} as const;
