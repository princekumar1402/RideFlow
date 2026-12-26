import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AxiosHeaders, type AxiosResponse, type InternalAxiosRequestConfig } from "axios";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { apiClient } from "@/api/client";
import { DriverKycDocumentSection } from "@/components/driver/DriverKycDocumentSection";
import { validateKycFile } from "@/lib/kycValidation";
import { AdminKycDocumentsPage } from "@/pages/admin/AdminKycDocumentsPage";
import type { KycDocumentRead } from "@/types/documents";

function makeResponse<T>(
  config: InternalAxiosRequestConfig,
  status: number,
  data: T,
): AxiosResponse<T> {
  return {
    data,
    status,
    statusText: "OK",
    headers: {},
    config,
  };
}

function makeDoc(overrides: Partial<KycDocumentRead> = {}): KycDocumentRead {
  return {
    id: "doc-1",
    owner_type: "driver",
    driver_profile_id: "drv-1",
    vehicle_id: null,
    document_category: "driving_license",
    version: 1,
    is_current: true,
    replaces_document_id: null,
    original_filename: "license.pdf",
    content_type: "application/pdf",
    file_size_bytes: 2048,
    sha256_checksum: "a".repeat(64),
    status: "pending_review",
    expires_at: "2030-12-31",
    rejection_reason: null,
    reviewed_by_admin_id: null,
    reviewed_at: null,
    created_at: "2026-12-26T10:00:00Z",
    updated_at: "2026-12-26T10:00:00Z",
    ...overrides,
  };
}

function renderWithProviders(ui: React.ReactNode) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <Routes>
          <Route path="*" element={ui} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("M16.4 KYC Document UI & Validation", () => {
  const originalAdapter = apiClient.defaults.adapter;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    apiClient.defaults.adapter = originalAdapter;
  });

  it("validates file type, empty files, and 5 MB max size client-side", () => {
    expect(validateKycFile(null)).toMatch(/select a JPEG, PNG, or PDF/i);

    const emptyFile = new File([], "empty.pdf", { type: "application/pdf" });
    expect(validateKycFile(emptyFile)).toMatch(/empty/i);

    const exeFile = new File(["MZ"], "evil.exe", { type: "application/x-msdownload" });
    expect(validateKycFile(exeFile)).toMatch(/Unsupported file format/i);

    const bigFile = new File([new Uint8Array(5 * 1024 * 1024 + 1)], "huge.jpg", {
      type: "image/jpeg",
    });
    expect(validateKycFile(bigFile)).toMatch(/5 MB/i);

    const okPdf = new File(["%PDF-1.4"], "ok.pdf", { type: "application/pdf" });
    expect(validateKycFile(okPdf)).toBeNull();
  });

  it("supports driver upload, rejection display, replacement, history, and download", async () => {
    const user = userEvent.setup();
    let docs: KycDocumentRead[] = [
      makeDoc({
        id: "doc-v1",
        version: 1,
        status: "rejected",
        rejection_reason: "Blurry photo of licence",
      }),
    ];
    let downloadedId: string | null = null;

    const createObjectUrlSpy = vi.fn().mockReturnValue("blob:mock-url");
    Object.defineProperty(URL, "createObjectURL", {
      writable: true,
      configurable: true,
      value: createObjectUrlSpy,
    });
    Object.defineProperty(URL, "revokeObjectURL", {
      writable: true,
      configurable: true,
      value: vi.fn(),
    });

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/drivers/me/documents") && method === "GET") {
        const includeHistory = Boolean(
          (config.params as { include_history?: boolean } | undefined)?.include_history,
        );
        const items = includeHistory ? docs : docs.filter((d) => d.is_current);
        return makeResponse(config, 200, { items, total: items.length });
      }
      if (url.endsWith("/drivers/me/documents/doc-v1/replace") && method === "POST") {
        const v1 = { ...docs[0], is_current: false, status: "superseded" as const };
        const v2 = makeDoc({
          id: "doc-v2",
          version: 2,
          is_current: true,
          replaces_document_id: "doc-v1",
          original_filename: "dl_v2.png",
          content_type: "image/png",
          status: "pending_review",
        });
        docs = [v2, v1];
        return makeResponse(config, 201, v2);
      }
      if (url.endsWith("/drivers/me/documents/doc-v1/download") && method === "GET") {
        downloadedId = "doc-v1";
        return makeResponse(
          { ...config, headers: new AxiosHeaders() },
          200,
          new Blob(["%PDF-1.4"], { type: "application/pdf" }),
        );
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderWithProviders(
      <DriverKycDocumentSection
        ownerType="driver"
        category="driving_license"
        title="Driving Licence Document"
        description="Upload your licence."
      />,
    );

    expect(
      await screen.findByText(/Rejection reason: Blurry photo of licence/i),
    ).toBeInTheDocument();

    // Authorized download
    await user.click(screen.getByRole("button", { name: /Download/i }));
    await waitFor(() => expect(downloadedId).toBe("doc-v1"));
    expect(createObjectUrlSpy).toHaveBeenCalled();

    // Reject oversized upload client-side without calling API
    const input = screen.getByLabelText(/Replace with new file/i) as HTMLInputElement;
    const bigFile = new File([new Uint8Array(5 * 1024 * 1024 + 10)], "big.png", {
      type: "image/png",
    });
    await user.upload(input, bigFile);
    expect(await screen.findByText(/5 MB maximum upload size/i)).toBeInTheDocument();

    // Replace with valid PNG
    const validPng = new File(["pngbytes"], "dl_v2.png", { type: "image/png" });
    await user.upload(input, validPng);
    await user.click(screen.getByRole("button", { name: /Replace Document/i }));

    expect(
      await screen.findByText(/Driving Licence Document replaced \(v2\)/i),
    ).toBeInTheDocument();

    // Toggle history to verify superseded v1 is preserved
    await user.click(screen.getByRole("button", { name: /History/i }));
    expect(await screen.findByText(/v1 • license\.pdf/i)).toBeInTheDocument();
  });

  it("renders Admin KYC queue, validates rejection reason, blocks superseded actions, and shows history", async () => {
    const user = userEvent.setup();
    let queueDocs: KycDocumentRead[] = [
      makeDoc({ id: "doc-pending", version: 2, status: "pending_review", is_current: true }),
      makeDoc({
        id: "doc-sup",
        owner_type: "vehicle",
        vehicle_id: "veh-1",
        document_category: "registration_certificate",
        version: 1,
        status: "superseded",
        is_current: false,
        original_filename: "rc_old.pdf",
      }),
    ];

    apiClient.defaults.adapter = async (config) => {
      const url = config.url ?? "";
      const method = (config.method ?? "get").toUpperCase();
      if (url.endsWith("/admin/documents") && method === "GET") {
        return makeResponse(config, 200, {
          items: queueDocs,
          total: queueDocs.length,
          limit: 20,
          offset: 0,
        });
      }
      if (url.endsWith("/admin/documents/doc-pending") && method === "GET") {
        return makeResponse(config, 200, {
          ...queueDocs[0],
          history: [queueDocs[0]],
        });
      }
      if (url.endsWith("/admin/documents/doc-pending/reject") && method === "POST") {
        const body = JSON.parse(String(config.data ?? "{}")) as { reason: string };
        const updated = {
          ...queueDocs[0],
          status: "rejected" as const,
          rejection_reason: body.reason,
        };
        queueDocs = [updated, queueDocs[1]];
        return makeResponse(config, 200, updated);
      }
      throw new Error(`Unhandled URL: ${method} ${url}`);
    };

    renderWithProviders(<AdminKycDocumentsPage />);

    expect(await screen.findByText("license.pdf (2.0 KB)")).toBeInTheDocument();
    expect(screen.getByText("rc_old.pdf (2.0 KB)")).toBeInTheDocument();

    // Superseded row has disabled Approve/Reject buttons
    const approveButtons = screen.getAllByRole("button", { name: "Approve" });
    const rejectButtons = screen.getAllByRole("button", { name: "Reject" });
    expect(approveButtons[0]).toBeEnabled();
    expect(approveButtons[1]).toBeDisabled();
    expect(rejectButtons[1]).toBeDisabled();

    // Inspect modal shows history
    await user.click(screen.getAllByRole("button", { name: /Inspect/i })[0]);
    expect(
      await screen.findByText(/Version History \(1\)/i),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Close document detail/i }));

    // Reject validation (< 5 chars) then valid reject
    await user.click(rejectButtons[0]);
    const reasonBox = screen.getByLabelText(/Rejection Reason/i);
    await user.type(reasonBox, "bad");
    await user.click(screen.getByRole("button", { name: "Confirm Rejection" }));
    expect(
      await screen.findByText(/between 5 and 500 characters/i),
    ).toBeInTheDocument();

    await user.clear(reasonBox);
    await user.type(reasonBox, "Image is too blurry to verify.");
    await user.click(screen.getByRole("button", { name: "Confirm Rejection" }));
    expect(
      await screen.findByText(/Driving Licence \(v2\) rejected\./i),
    ).toBeInTheDocument();
  });
});
