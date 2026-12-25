import { apiClient } from "@/api/client";
import type {
  AdminDispatchRead,
  AdminPaymentRead,
  AdminRefundRead,
  AdminTripFareRead,
  AdminTripRead,
} from "@/types/admin";

export async function getAdminDispatchById(
  dispatchId: string,
): Promise<AdminDispatchRead> {
  const response = await apiClient.get<AdminDispatchRead>(
    `/dispatch/${dispatchId}`,
  );
  return response.data;
}

export async function getAdminDispatchByRideId(
  rideId: string,
): Promise<AdminDispatchRead> {
  const response = await apiClient.get<AdminDispatchRead>(
    `/dispatch/rides/${rideId}`,
  );
  return response.data;
}

export async function getAdminTripById(tripId: string): Promise<AdminTripRead> {
  const response = await apiClient.get<AdminTripRead>(`/trips/${tripId}`);
  return response.data;
}

export async function getAdminTripByRideId(
  rideId: string,
): Promise<AdminTripRead> {
  const response = await apiClient.get<AdminTripRead>(`/trips/rides/${rideId}`);
  return response.data;
}

export async function getAdminTripFare(
  tripId: string,
): Promise<AdminTripFareRead> {
  const response = await apiClient.get<AdminTripFareRead>(
    `/trips/${tripId}/fare`,
  );
  return response.data;
}

export async function getAdminTripPayment(
  tripId: string,
): Promise<AdminPaymentRead> {
  const response = await apiClient.get<AdminPaymentRead>(
    `/trips/${tripId}/payment`,
  );
  return response.data;
}

export async function listAdminPaymentRefunds(
  paymentId: string,
  params?: { limit?: number; offset?: number },
): Promise<AdminPaginatedResponse<AdminRefundRead>> {
  const response = await apiClient.get<
    AdminPaginatedResponse<AdminRefundRead>
  >(`/payments/${paymentId}/refunds`, { params });
  return response.data;
}

export async function getAdminRefundById(
  refundId: string,
): Promise<AdminRefundRead> {
  const response = await apiClient.get<AdminRefundRead>(`/refunds/${refundId}`);
  return response.data;
}

export interface AdminPaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export async function adminListPayments(params?: {
  status?: string;
  method?: string;
  provider?: string;
  trip_id?: string;
  passenger_id?: string;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminPaginatedResponse<AdminPaymentRead>> {
  const response = await apiClient.get<AdminPaginatedResponse<AdminPaymentRead>>(
    "/admin/payments",
    { params },
  );
  return response.data;
}

export async function adminListRefunds(params?: {
  status?: string;
  method?: string;
  provider?: string;
  payment_id?: string;
  trip_id?: string;
  passenger_id?: string;
  manual_review_required?: boolean;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminPaginatedResponse<AdminRefundRead>> {
  const response = await apiClient.get<AdminPaginatedResponse<AdminRefundRead>>(
    "/admin/refunds",
    { params },
  );
  return response.data;
}
