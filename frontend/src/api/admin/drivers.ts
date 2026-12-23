import { apiClient } from "@/api/client";
import type {
  AdminDriverDetail,
  AdminOptionalReasonRequest,
  AdminReasonRequest,
} from "@/types/admin";

export async function getAdminDriverDetail(
  driverId: string,
): Promise<AdminDriverDetail> {
  const response = await apiClient.get<AdminDriverDetail>(
    `/admin/drivers/${driverId}`,
  );
  return response.data;
}

export async function approveAdminDriver(
  driverId: string,
  payload?: AdminOptionalReasonRequest,
): Promise<AdminDriverDetail> {
  const response = await apiClient.post<AdminDriverDetail>(
    `/admin/drivers/${driverId}/approve`,
    payload ?? {},
  );
  return response.data;
}

export async function rejectAdminDriver(
  driverId: string,
  payload: AdminReasonRequest,
): Promise<AdminDriverDetail> {
  const response = await apiClient.post<AdminDriverDetail>(
    `/admin/drivers/${driverId}/reject`,
    payload,
  );
  return response.data;
}

export async function suspendAdminDriver(
  driverId: string,
  payload: AdminReasonRequest,
): Promise<AdminDriverDetail> {
  const response = await apiClient.post<AdminDriverDetail>(
    `/admin/drivers/${driverId}/suspend`,
    payload,
  );
  return response.data;
}

export async function reinstateAdminDriver(
  driverId: string,
  payload: AdminReasonRequest,
): Promise<AdminDriverDetail> {
  const response = await apiClient.post<AdminDriverDetail>(
    `/admin/drivers/${driverId}/reinstate`,
    payload,
  );
  return response.data;
}
