import { apiClient } from "@/api/client";
import type { AdminOptionalReasonRequest, AdminReasonRequest } from "@/types/admin";
import type {
  AdminKycDocumentDetail,
  AdminKycDocumentListParams,
  AdminKycDocumentListResponse,
  KycDocumentListResponse,
  KycDocumentRead,
} from "@/types/documents";

export async function listAdminKycDocuments(
  params?: AdminKycDocumentListParams,
): Promise<AdminKycDocumentListResponse> {
  const response = await apiClient.get<AdminKycDocumentListResponse>(
    "/admin/documents",
    { params },
  );
  return response.data;
}

export async function listAdminDriverKycDocuments(
  driverId: string,
  includeHistory = false,
): Promise<KycDocumentListResponse> {
  const response = await apiClient.get<KycDocumentListResponse>(
    `/admin/drivers/${driverId}/documents`,
    { params: includeHistory ? { include_history: true } : undefined },
  );
  return response.data;
}

export async function listAdminVehicleKycDocuments(
  vehicleId: string,
  includeHistory = false,
): Promise<KycDocumentListResponse> {
  const response = await apiClient.get<KycDocumentListResponse>(
    `/admin/vehicles/${vehicleId}/documents`,
    { params: includeHistory ? { include_history: true } : undefined },
  );
  return response.data;
}

export async function getAdminKycDocumentDetail(
  documentId: string,
): Promise<AdminKycDocumentDetail> {
  const response = await apiClient.get<AdminKycDocumentDetail>(
    `/admin/documents/${documentId}`,
  );
  return response.data;
}

export async function downloadAdminKycDocumentBlob(
  documentId: string,
): Promise<Blob> {
  const response = await apiClient.get<Blob>(
    `/admin/documents/${documentId}/download`,
    { responseType: "blob" },
  );
  return response.data;
}

export async function approveAdminKycDocument(
  documentId: string,
  payload?: AdminOptionalReasonRequest,
): Promise<KycDocumentRead> {
  const response = await apiClient.post<KycDocumentRead>(
    `/admin/documents/${documentId}/approve`,
    payload ?? {},
  );
  return response.data;
}

export async function rejectAdminKycDocument(
  documentId: string,
  payload: AdminReasonRequest,
): Promise<KycDocumentRead> {
  const response = await apiClient.post<KycDocumentRead>(
    `/admin/documents/${documentId}/reject`,
    payload,
  );
  return response.data;
}
