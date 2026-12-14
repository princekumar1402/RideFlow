import { apiClient } from "@/api/client";
import type { FareEstimateRequest, FareQuoteRead } from "@/types/passenger";

export async function estimateFare(
  payload: FareEstimateRequest
): Promise<FareQuoteRead> {
  const response = await apiClient.post<FareQuoteRead>(
    "/fares/estimate",
    payload
  );
  return response.data;
}
