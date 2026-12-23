import { apiClient } from "@/api/client";
import type {
  AdminOptionalReasonRequest,
  AdminReasonRequest,
  AdminVehicleDetail,
} from "@/types/admin";

export async function getAdminVehicleDetail(
  vehicleId: string,
): Promise<AdminVehicleDetail> {
  const response = await apiClient.get<AdminVehicleDetail>(
    `/admin/vehicles/${vehicleId}`,
  );
  return response.data;
}

export async function verifyAdminVehicle(
  vehicleId: string,
  payload?: AdminOptionalReasonRequest,
): Promise<AdminVehicleDetail> {
  const response = await apiClient.post<AdminVehicleDetail>(
    `/admin/vehicles/${vehicleId}/verify`,
    payload ?? {},
  );
  return response.data;
}

export async function rejectAdminVehicle(
  vehicleId: string,
  payload: AdminReasonRequest,
): Promise<AdminVehicleDetail> {
  const response = await apiClient.post<AdminVehicleDetail>(
    `/admin/vehicles/${vehicleId}/reject`,
    payload,
  );
  return response.data;
}

export async function suspendAdminVehicle(
  vehicleId: string,
  payload: AdminReasonRequest,
): Promise<AdminVehicleDetail> {
  const response = await apiClient.post<AdminVehicleDetail>(
    `/admin/vehicles/${vehicleId}/suspend`,
    payload,
  );
  return response.data;
}

export async function reinstateAdminVehicle(
  vehicleId: string,
  payload: AdminReasonRequest,
): Promise<AdminVehicleDetail> {
  const response = await apiClient.post<AdminVehicleDetail>(
    `/admin/vehicles/${vehicleId}/reinstate`,
    payload,
  );
  return response.data;
}
