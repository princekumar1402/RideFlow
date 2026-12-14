import { apiClient } from "@/api/client";
import type { WsTicketRequest, WsTicketResponse } from "@/types/passenger";

export async function issueWsTicket(
  payload: WsTicketRequest
): Promise<WsTicketResponse> {
  const response = await apiClient.post<WsTicketResponse>(
    "/ws/tickets",
    payload
  );
  return response.data;
}
