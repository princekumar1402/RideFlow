import { apiClient } from "@/api/client";
import type {
  TripCancelRequest,
  TripDriverLocationRead,
  TripFareRead,
  TripLocationHistoryPage,
  TripRead,
} from "@/types/passenger";

export async function getTripByRideId(rideId: string): Promise<TripRead> {
  const response = await apiClient.get<TripRead>(`/trips/rides/${rideId}`);
  return response.data;
}

export async function getTrip(tripId: string): Promise<TripRead> {
  const response = await apiClient.get<TripRead>(`/trips/${tripId}`);
  return response.data;
}

export async function cancelTrip(
  tripId: string,
  payload?: TripCancelRequest
): Promise<TripRead> {
  const response = await apiClient.post<TripRead>(
    `/trips/${tripId}/cancel`,
    payload ?? {}
  );
  return response.data;
}

export async function getTripDriverLocation(
  tripId: string
): Promise<TripDriverLocationRead> {
  const response = await apiClient.get<TripDriverLocationRead>(
    `/trips/${tripId}/driver-location`
  );
  return response.data;
}

export async function getTripLocationHistory(
  tripId: string,
  params: { limit?: number; offset?: number } = {}
): Promise<TripLocationHistoryPage> {
  const response = await apiClient.get<TripLocationHistoryPage>(
    `/trips/${tripId}/location-history`,
    { params }
  );
  return response.data;
}

export async function getTripFare(tripId: string): Promise<TripFareRead> {
  const response = await apiClient.get<TripFareRead>(`/trips/${tripId}/fare`);
  return response.data;
}
