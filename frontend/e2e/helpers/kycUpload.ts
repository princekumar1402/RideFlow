import type { Locator } from "@playwright/test";

export type SyntheticKycFormat = "png" | "jpeg" | "pdf";

const SYNTHETIC_PNG = Buffer.from(
  "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de",
  "hex",
);

const SYNTHETIC_JPEG = Buffer.from(
  "ffd8ffe000104a46494600010100000100010000ffd9",
  "hex",
);

const SYNTHETIC_PDF = Buffer.from(
  "%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n",
  "utf-8",
);

export function createSyntheticKycFile(
  format: SyntheticKycFormat,
  filename?: string,
): { name: string; mimeType: string; buffer: Buffer } {
  switch (format) {
    case "png":
      return {
        name: filename ?? "synthetic-kyc.png",
        mimeType: "image/png",
        buffer: SYNTHETIC_PNG,
      };
    case "jpeg":
      return {
        name: filename ?? "synthetic-kyc.jpg",
        mimeType: "image/jpeg",
        buffer: SYNTHETIC_JPEG,
      };
    case "pdf":
      return {
        name: filename ?? "synthetic-kyc.pdf",
        mimeType: "application/pdf",
        buffer: SYNTHETIC_PDF,
      };
  }
}

/**
 * Attach a synthetic magic-byte-valid KYC file to a Playwright file input
 * without needing real identity documents or external filesystem fixtures.
 */
export async function attachSyntheticKycFile(
  fileInput: Locator,
  format: SyntheticKycFormat,
  filename?: string,
): Promise<void> {
  await fileInput.setInputFiles(createSyntheticKycFile(format, filename));
}
