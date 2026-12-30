import { apiClient } from "@/api/client";
import type {
  TripMessageCreate,
  TripMessageListResponse,
  TripMessageRead,
} from "@/types/passenger";

export async function listTripMessages(
  tripId: string,
  params?: { after_seq?: number; limit?: number }
): Promise<TripMessageListResponse> {
  const response = await apiClient.get<TripMessageListResponse>(
    `/trips/${tripId}/messages`,
    { params }
  );
  return response.data;
}

export async function sendTripMessage(
  tripId: string,
  payload: TripMessageCreate
): Promise<TripMessageRead> {
  const response = await apiClient.post<TripMessageRead>(
    `/trips/${tripId}/messages`,
    payload
  );
  return response.data;
}
