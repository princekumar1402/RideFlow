import { apiClient } from "@/api/client";
import type {
  CancellationChargePayResponse,
  CancellationChargeRead,
  PaymentInitiateResponse,
  PaymentRead,
  PaymentVerifyRequest,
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

export async function verifyTripOnlinePayment(
  tripId: string,
  payload: PaymentVerifyRequest
): Promise<PaymentRead> {
  const response = await apiClient.post<PaymentRead>(
    `/trips/${tripId}/payments/verify`,
    payload
  );
  return response.data;
}

export async function payTripCancellationCharge(
  tripId: string,
  idempotencyKey: string
): Promise<CancellationChargePayResponse> {
  const response = await apiClient.post<CancellationChargePayResponse>(
    `/trips/${tripId}/cancellation-charge/pay`,
    undefined,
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
): Promise<PaginatedResponse<RefundRead>> {
  const response = await apiClient.get<PaginatedResponse<RefundRead>>(
    `/payments/${paymentId}/refunds`,
    { params }
  );
  return response.data;
}

export async function getRefundById(refundId: string): Promise<RefundRead> {
  const response = await apiClient.get<RefundRead>(`/refunds/${refundId}`);
  return response.data;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export async function listMyPayments(
  params: {
    status?: string;
    method?: string;
    trip_id?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {}
): Promise<PaginatedResponse<PaymentRead>> {
  const response = await apiClient.get<PaginatedResponse<PaymentRead>>(
    "/payments",
    { params }
  );
  return response.data;
}

export async function getPaymentById(paymentId: string): Promise<PaymentRead> {
  const response = await apiClient.get<PaymentRead>(`/payments/${paymentId}`);
  return response.data;
}

export async function listMyRefunds(
  params: {
    status?: string;
    payment_id?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {}
): Promise<PaginatedResponse<RefundRead>> {
  const response = await apiClient.get<PaginatedResponse<RefundRead>>(
    "/refunds",
    { params }
  );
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
