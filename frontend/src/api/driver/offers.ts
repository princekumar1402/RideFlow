import { apiClient } from "@/api/client";
import type {
  DispatchDeclineRequest,
  DispatchDeclineResponse,
  DispatchRead,
  DriverOfferListResponse,
  DriverTripRead,
} from "@/types/driver";

export async function listDriverOffers(): Promise<DriverOfferListResponse> {
  const response = await apiClient.get<DriverOfferListResponse>(
    "/drivers/me/offers",
  );
  return response.data;
}

export async function getDispatchById(dispatchId: string): Promise<DispatchRead> {
  const response = await apiClient.get<DispatchRead>(`/dispatch/${dispatchId}`);
  return response.data;
}

export async function acceptDispatchOffer(
  dispatchId: string,
): Promise<DriverTripRead> {
  const response = await apiClient.post<DriverTripRead>(
    `/dispatch/${dispatchId}/accept`,
  );
  return response.data;
}

export async function declineDispatchOffer(
  dispatchId: string,
  payload?: DispatchDeclineRequest,
): Promise<DispatchDeclineResponse> {
  const response = await apiClient.post<DispatchDeclineResponse>(
    `/dispatch/${dispatchId}/decline`,
    payload ?? {},
  );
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
