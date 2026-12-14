import { apiClient } from "@/api/client";
import type { DispatchCreateRequest, DispatchRead } from "@/types/passenger";

export async function initiateRideDispatch(
  rideId: string,
  payload?: DispatchCreateRequest
): Promise<DispatchRead> {
  const response = await apiClient.post<DispatchRead>(
    `/rides/${rideId}/dispatch`,
    payload ?? null
  );
  return response.data;
}

export async function getRideDispatch(rideId: string): Promise<DispatchRead> {
  const response = await apiClient.get<DispatchRead>(
    `/rides/${rideId}/dispatch`
  );
  return response.data;
}

export async function cancelDispatch(
  dispatchId: string,
  cancellationReason?: string
): Promise<DispatchRead> {
  const response = await apiClient.post<DispatchRead>(
    `/dispatch/${dispatchId}/cancel`,
    cancellationReason ? { cancellation_reason: cancellationReason } : {}
  );
  return response.data;
}
