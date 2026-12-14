import { apiClient } from "@/api/client";
import type {
  CancellationChargeRead,
  PaymentInitiateResponse,
  PaymentRead,
  RefundRead,
} from "@/types/passenger";

export async function getTripPayment(tripId: string): Promise<PaymentRead> {
  const response = await apiClient.get<PaymentRead>(
    `/trips/${tripId}/payment`
  );
  return response.data;
}

export async function initiateTripOnlinePayment(
  tripId: string,
  idempotencyKey: string
): Promise<PaymentInitiateResponse> {
  const response = await apiClient.post<PaymentInitiateResponse>(
    `/trips/${tripId}/payments`,
    { method: "online_gateway" },
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    }
  );
  return response.data;
}

export async function listPaymentRefunds(
  paymentId: string,
  params: { limit?: number; offset?: number } = {}
): Promise<RefundRead[]> {
  const response = await apiClient.get<RefundRead[]>(
    `/payments/${paymentId}/refunds`,
    { params }
  );
  return response.data;
}

export async function getRefundById(refundId: string): Promise<RefundRead> {
  const response = await apiClient.get<RefundRead>(`/refunds/${refundId}`);
  return response.data;
}

export async function getTripCancellationCharge(
  tripId: string
): Promise<CancellationChargeRead> {
  const response = await apiClient.get<CancellationChargeRead>(
    `/trips/${tripId}/cancellation-charge`
  );
  return response.data;
}
