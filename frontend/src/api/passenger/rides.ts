import { apiClient } from "@/api/client";
import type {
  RideActiveRead,
  RideCancelRequest,
  RideRequestCreate,
  RideRequestListResponse,
  RideRequestRead,
  RideRequestStatus,
  RideType,
} from "@/types/passenger";

export interface ListRidesParams {
  status?: RideRequestStatus;
  q?: string;
  ride_type?: RideType;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}

export async function createRideRequest(
  payload: RideRequestCreate
): Promise<RideRequestRead> {
  const response = await apiClient.post<RideRequestRead>("/rides", payload);
  return response.data;
}

export async function getActiveRideRequest(): Promise<RideActiveRead | null> {
  const response = await apiClient.get<RideActiveRead | null>("/rides/active");
  return response.data;
}

export async function listRideRequests(
  params: ListRidesParams = {}
): Promise<RideRequestListResponse> {
  const response = await apiClient.get<RideRequestListResponse>("/rides", {
    params,
  });
  return response.data;
}

export async function getRideRequest(
  rideId: string
): Promise<RideRequestRead> {
  const response = await apiClient.get<RideRequestRead>(`/rides/${rideId}`);
  return response.data;
}

export async function cancelRideRequest(
  rideId: string,
  payload?: RideCancelRequest
): Promise<RideRequestRead> {
  const response = await apiClient.post<RideRequestRead>(
    `/rides/${rideId}/cancel`,
    payload ?? {}
  );
  return response.data;
}
