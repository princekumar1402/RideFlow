import { apiClient } from "@/api/client";
import type {
  DriverAccessResponse,
  DriverAvailabilityRead,
  DriverAvailabilityUpdate,
  DriverLocationRead,
  DriverLocationUpdate,
  DriverProfileCreate,
  DriverProfileRead,
  DriverProfileUpdate,
} from "@/types/driver";
import type { UserRead } from "@/types/auth";

export async function getDriverAccess(): Promise<DriverAccessResponse> {
  const response = await apiClient.get<DriverAccessResponse>("/drivers/access");
  return response.data;
}

export async function getDriverProfile(): Promise<DriverProfileRead> {
  const response = await apiClient.get<DriverProfileRead>("/drivers/me/profile");
  return response.data;
}

export async function createDriverProfile(
  payload: DriverProfileCreate,
): Promise<DriverProfileRead> {
  const response = await apiClient.post<DriverProfileRead>(
    "/drivers/me/profile",
    payload,
  );
  return response.data;
}

export async function patchDriverProfile(
  payload: DriverProfileUpdate,
): Promise<DriverProfileRead> {
  const response = await apiClient.patch<DriverProfileRead>(
    "/drivers/me/profile",
    payload,
  );
  return response.data;
}

export async function submitDriverOnboarding(): Promise<DriverProfileRead> {
  const response = await apiClient.post<DriverProfileRead>("/drivers/me/submit");
  return response.data;
}

export async function getDriverAvailability(): Promise<DriverAvailabilityRead> {
  const response = await apiClient.get<DriverAvailabilityRead>(
    "/drivers/me/availability",
  );
  return response.data;
}

export async function updateDriverAvailability(
  payload: DriverAvailabilityUpdate,
): Promise<DriverProfileRead> {
  const response = await apiClient.patch<DriverProfileRead>(
    "/drivers/me/availability",
    payload,
  );
  return response.data;
}

export async function getDriverLocation(): Promise<DriverLocationRead> {
  const response = await apiClient.get<DriverLocationRead>("/drivers/me/location");
  return response.data;
}

export async function updateDriverLocation(
  payload: DriverLocationUpdate,
): Promise<DriverLocationRead> {
  const response = await apiClient.put<DriverLocationRead>(
    "/drivers/me/location",
    payload,
  );
  return response.data;
}

export async function deactivateDriverAccount(): Promise<UserRead> {
  const response = await apiClient.post<UserRead>("/users/me/deactivate");
  return response.data;
}
