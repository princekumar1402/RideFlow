import { apiClient } from "@/api/client";
import type {
  VehicleCreate,
  VehicleListResponse,
  VehicleRead,
  VehicleUpdate,
} from "@/types/driver";

export async function listDriverVehicles(
  includeInactive = false,
): Promise<VehicleListResponse> {
  const response = await apiClient.get<VehicleListResponse>("/drivers/me/vehicles", {
    params: includeInactive ? { include_inactive: true } : undefined,
  });
  return response.data;
}

export async function getDriverVehicle(vehicleId: string): Promise<VehicleRead> {
  const response = await apiClient.get<VehicleRead>(
    `/drivers/me/vehicles/${vehicleId}`,
  );
  return response.data;
}

export async function createDriverVehicle(
  payload: VehicleCreate,
): Promise<VehicleRead> {
  const response = await apiClient.post<VehicleRead>(
    "/drivers/me/vehicles",
    payload,
  );
  return response.data;
}

export async function patchDriverVehicle(
  vehicleId: string,
  payload: VehicleUpdate,
): Promise<VehicleRead> {
  const response = await apiClient.patch<VehicleRead>(
    `/drivers/me/vehicles/${vehicleId}`,
    payload,
  );
  return response.data;
}

export async function setPrimaryDriverVehicle(
  vehicleId: string,
): Promise<VehicleRead> {
  const response = await apiClient.patch<VehicleRead>(
    `/drivers/me/vehicles/${vehicleId}/primary`,
  );
  return response.data;
}

export async function deactivateDriverVehicle(
  vehicleId: string,
): Promise<VehicleRead> {
  const response = await apiClient.post<VehicleRead>(
    `/drivers/me/vehicles/${vehicleId}/deactivate`,
  );
  return response.data;
}
