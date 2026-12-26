import { apiClient } from "@/api/client";
import type { KycDocumentListResponse, KycDocumentRead } from "@/types/documents";

export interface UploadKycDocumentInput {
  category: string;
  file: File;
  expiresAt?: string;
  onProgress?: (percent: number) => void;
}

export interface ReplaceKycDocumentInput {
  documentId: string;
  file: File;
  expiresAt?: string;
  onProgress?: (percent: number) => void;
}

function buildUploadFormData(
  file: File,
  extra: { category?: string; expiresAt?: string },
): FormData {
  const formData = new FormData();
  if (extra.category) {
    formData.append("category", extra.category);
  }
  if (extra.expiresAt && extra.expiresAt.trim()) {
    formData.append("expires_at", extra.expiresAt.trim());
  }
  formData.append("file", file);
  return formData;
}

function buildProgressConfig(onProgress?: (percent: number) => void) {
  return {
    headers: { "Content-Type": undefined as unknown as string },
    onUploadProgress: (event: { loaded: number; total?: number }) => {
      if (!onProgress || !event.total) {
        return;
      }
      const percent = Math.min(100, Math.round((event.loaded / event.total) * 100));
      onProgress(percent);
    },
  };
}

export async function listDriverDocuments(
  includeHistory = false,
): Promise<KycDocumentListResponse> {
  const response = await apiClient.get<KycDocumentListResponse>(
    "/drivers/me/documents",
    { params: includeHistory ? { include_history: true } : undefined },
  );
  return response.data;
}

export async function uploadDriverDocument(
  input: UploadKycDocumentInput,
): Promise<KycDocumentRead> {
  const formData = buildUploadFormData(input.file, {
    category: input.category,
    expiresAt: input.expiresAt,
  });
  const response = await apiClient.post<KycDocumentRead>(
    "/drivers/me/documents",
    formData,
    buildProgressConfig(input.onProgress),
  );
  return response.data;
}

export async function replaceDriverDocument(
  input: ReplaceKycDocumentInput,
): Promise<KycDocumentRead> {
  const formData = buildUploadFormData(input.file, {
    expiresAt: input.expiresAt,
  });
  const response = await apiClient.post<KycDocumentRead>(
    `/drivers/me/documents/${input.documentId}/replace`,
    formData,
    buildProgressConfig(input.onProgress),
  );
  return response.data;
}

export async function listVehicleDocuments(
  vehicleId: string,
  includeHistory = false,
): Promise<KycDocumentListResponse> {
  const response = await apiClient.get<KycDocumentListResponse>(
    `/drivers/me/vehicles/${vehicleId}/documents`,
    { params: includeHistory ? { include_history: true } : undefined },
  );
  return response.data;
}

export async function uploadVehicleDocument(
  vehicleId: string,
  input: UploadKycDocumentInput,
): Promise<KycDocumentRead> {
  const formData = buildUploadFormData(input.file, {
    category: input.category,
    expiresAt: input.expiresAt,
  });
  const response = await apiClient.post<KycDocumentRead>(
    `/drivers/me/vehicles/${vehicleId}/documents`,
    formData,
    buildProgressConfig(input.onProgress),
  );
  return response.data;
}

export async function replaceVehicleDocument(
  vehicleId: string,
  input: ReplaceKycDocumentInput,
): Promise<KycDocumentRead> {
  const formData = buildUploadFormData(input.file, {
    expiresAt: input.expiresAt,
  });
  const response = await apiClient.post<KycDocumentRead>(
    `/drivers/me/vehicles/${vehicleId}/documents/${input.documentId}/replace`,
    formData,
    buildProgressConfig(input.onProgress),
  );
  return response.data;
}

export async function downloadDriverDocumentBlob(
  documentId: string,
): Promise<Blob> {
  const response = await apiClient.get<Blob>(
    `/drivers/me/documents/${documentId}/download`,
    { responseType: "blob" },
  );
  return response.data;
}
