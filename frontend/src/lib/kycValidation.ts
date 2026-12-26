import type { KycDocumentStatus } from "@/types/documents";

export const KYC_MAX_FILE_SIZE_BYTES = 5 * 1024 * 1024; // 5 MB

export const KYC_ALLOWED_MIME_TYPES = [
  "image/jpeg",
  "image/png",
  "application/pdf",
] as const;

export const KYC_ALLOWED_EXTENSIONS = [".jpg", ".jpeg", ".png", ".pdf"] as const;

export function validateKycFile(file: File | null | undefined): string | null {
  if (!file) {
    return "Please select a JPEG, PNG, or PDF file to upload.";
  }
  if (file.size <= 0) {
    return "Selected file is empty.";
  }
  if (file.size > KYC_MAX_FILE_SIZE_BYTES) {
    return "File exceeds the 5 MB maximum upload size.";
  }

  const normalizedMime = file.type.trim().toLowerCase();
  const normalizedName = file.name.trim().toLowerCase();
  const hasAllowedExt = KYC_ALLOWED_EXTENSIONS.some((ext) =>
    normalizedName.endsWith(ext),
  );
  const hasAllowedMime = (KYC_ALLOWED_MIME_TYPES as readonly string[]).includes(
    normalizedMime,
  );

  if (!hasAllowedMime && !(normalizedMime === "" && hasAllowedExt)) {
    return "Unsupported file format. Upload a JPEG, PNG, or PDF file.";
  }
  return null;
}

export function formatKycFileSize(bytes: number): string {
  if (bytes < 1024) {
    return `${bytes} B`;
  }
  if (bytes < 1024 * 1024) {
    return `${(bytes / 1024).toFixed(1)} KB`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function formatKycCategoryLabel(category: string): string {
  switch (category) {
    case "driving_license":
      return "Driving Licence";
    case "registration_certificate":
      return "Registration Certificate (RC)";
    default:
      return category;
  }
}

export function kycStatusBadgeVariant(
  status: KycDocumentStatus,
): "success" | "danger" | "warning" | "neutral" {
  switch (status) {
    case "approved":
      return "success";
    case "rejected":
      return "danger";
    case "pending_review":
      return "warning";
    case "superseded":
      return "neutral";
  }
}

export function formatKycStatusLabel(status: KycDocumentStatus): string {
  switch (status) {
    case "pending_review":
      return "Pending Review";
    case "approved":
      return "Approved";
    case "rejected":
      return "Rejected";
    case "superseded":
      return "Superseded";
  }
}

export function triggerBlobDownload(
  blob: Blob,
  filename: string,
  openInNewTab = false,
): void {
  const objectUrl = URL.createObjectURL(blob);
  if (openInNewTab) {
    const popup = window.open(objectUrl, "_blank", "noopener,noreferrer");
    if (!popup) {
      const link = document.createElement("a");
      link.href = objectUrl;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
    }
  } else {
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  }
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000);
}
