import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { App } from "@/app/App";
import { apiClient } from "@/api/client";
import { env } from "@/lib/env";

describe("RideFlow M12.1B Frontend Foundation", () => {
  it("renders the foundation health page inside RootLayout", () => {
    window.history.pushState({}, "", "/health");
    render(<App />);
    expect(screen.getByText("RideFlow")).toBeInTheDocument();
    expect(screen.getByText("Frontend Foundation Ready")).toBeInTheDocument();
    expect(screen.getByText("Foundation Healthy")).toBeInTheDocument();
  });

  it("configures Axios client with expected default API base URL and headers", () => {
    expect(apiClient.defaults.baseURL).toBe(env.apiBaseUrl);
    expect(apiClient.defaults.headers["Content-Type"]).toBe("application/json");
  });
});
