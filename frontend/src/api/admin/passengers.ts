import { apiClient } from "@/api/client";
import type {
  AdminPassengerDetail,
  AdminPassengerListResponse,
  AdminReasonRequest,
} from "@/types/admin";

export interface AdminPassengerListParams {
  is_active?: boolean;
  has_profile?: boolean;
  q?: string;
  limit?: number;
  offset?: number;
}

export async function listAdminPassengers(
  params?: AdminPassengerListParams,
): Promise<AdminPassengerListResponse> {
  const response = await apiClient.get<AdminPassengerListResponse>(
    "/admin/passengers",
    { params },
  );
  return response.data;
}

export async function getAdminPassengerDetail(
  userId: string,
): Promise<AdminPassengerDetail> {
  const response = await apiClient.get<AdminPassengerDetail>(
    `/admin/passengers/${userId}`,
  );
  return response.data;
}

export async function suspendAdminPassenger(
  userId: string,
  payload: AdminReasonRequest,
): Promise<AdminPassengerDetail> {
  const response = await apiClient.post<AdminPassengerDetail>(
    `/admin/passengers/${userId}/suspend`,
    payload,
  );
  return response.data;
}

export async function activateAdminPassenger(
  userId: string,
  payload: AdminReasonRequest,
): Promise<AdminPassengerDetail> {
  const response = await apiClient.post<AdminPassengerDetail>(
    `/admin/passengers/${userId}/activate`,
    payload,
  );
  return response.data;
}
