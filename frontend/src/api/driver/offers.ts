import { apiClient } from "@/api/client";
import type { DispatchRead, DriverTripRead } from "@/types/driver";

export async function getDispatchById(dispatchId: string): Promise<DispatchRead> {
  const response = await apiClient.get<DispatchRead>(`/dispatch/${dispatchId}`);
  return response.data;
}

export async function createTripFromDispatch(
  dispatchId: string,
): Promise<DriverTripRead> {
  const response = await apiClient.post<DriverTripRead>(
    `/trips/from-dispatch/${dispatchId}`,
  );
  return response.data;
}

export async function acceptDriverTrip(tripId: string): Promise<DriverTripRead> {
  const response = await apiClient.post<DriverTripRead>(
    `/trips/${tripId}/accept`,
  );
  return response.data;
}
