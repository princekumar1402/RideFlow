import { apiClient } from "@/api/client";
import type {
  DriverTripListResponse,
  DriverTripRead,
  DriverTripStatus,
} from "@/types/driver";
import type {
  CancellationChargeRead,
  PaymentRead,
  TripDriverLocationRead,
  TripFareRead,
} from "@/types/passenger";

export interface ListDriverTripsParams {
  status?: DriverTripStatus;
  limit?: number;
  offset?: number;
}

export async function getDriverActiveTrip(): Promise<DriverTripRead | null> {
  const response = await apiClient.get<DriverTripRead | null>(
    "/drivers/me/active-trip",
  );
  return response.data;
}

export async function listDriverTrips(
  params: ListDriverTripsParams = {},
): Promise<DriverTripListResponse> {
  const response = await apiClient.get<DriverTripListResponse>(
    "/drivers/me/trips",
    { params },
  );
  return response.data;
}

export async function getDriverTrip(tripId: string): Promise<DriverTripRead> {
  const response = await apiClient.get<DriverTripRead>(`/trips/${tripId}`);
  return response.data;
}

export async function startDriverTrip(tripId: string): Promise<DriverTripRead> {
  const response = await apiClient.post<DriverTripRead>(`/trips/${tripId}/start`);
  return response.data;
}

export async function completeDriverTrip(tripId: string): Promise<DriverTripRead> {
  const response = await apiClient.post<DriverTripRead>(
    `/trips/${tripId}/complete`,
  );
  return response.data;
}

export async function cancelDriverTrip(
  tripId: string,
  cancellationReason?: string,
): Promise<DriverTripRead> {
  const response = await apiClient.post<DriverTripRead>(
    `/trips/${tripId}/cancel`,
    cancellationReason ? { cancellation_reason: cancellationReason } : undefined,
  );
  return response.data;
}

export async function getDriverTripLocation(
  tripId: string,
): Promise<TripDriverLocationRead> {
  const response = await apiClient.get<TripDriverLocationRead>(
    `/trips/${tripId}/driver-location`,
  );
  return response.data;
}

export async function getDriverTripFare(tripId: string): Promise<TripFareRead> {
  const response = await apiClient.get<TripFareRead>(`/trips/${tripId}/fare`);
  return response.data;
}

export async function getDriverTripPayment(tripId: string): Promise<PaymentRead> {
  const response = await apiClient.get<PaymentRead>(`/trips/${tripId}/payment`);
  return response.data;
}

export async function settleDriverCashPayment(
  tripId: string,
  idempotencyKey: string,
): Promise<PaymentRead> {
  const response = await apiClient.post<PaymentRead>(
    `/trips/${tripId}/payments/cash`,
    { method: "cash" },
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}

export async function getDriverTripCancellationCharge(
  tripId: string,
): Promise<CancellationChargeRead> {
  const response = await apiClient.get<CancellationChargeRead>(
    `/trips/${tripId}/cancellation-charge`,
  );
  return response.data;
}
