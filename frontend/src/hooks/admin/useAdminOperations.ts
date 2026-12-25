import { useQuery } from "@tanstack/react-query";
import {
  adminListDispatches,
  adminListPayments,
  adminListRefunds,
  adminListRides,
  adminListTrips,
  getAdminDispatchById,
  getAdminDispatchByRideId,
  getAdminRefundById,
  getAdminTripById,
  getAdminTripByRideId,
  getAdminTripFare,
  getAdminTripPayment,
  listAdminPaymentRefunds,
} from "@/api/admin/operations";
import { shouldRetryAdminQuery } from "@/hooks/admin/useAdminDashboard";

export const adminOperationsQueryKeys = {
  dispatchById: (dispatchId: string) =>
    ["admin", "operations", "dispatch", "id", dispatchId] as const,
  dispatchByRide: (rideId: string) =>
    ["admin", "operations", "dispatch", "ride", rideId] as const,
  tripById: (tripId: string) =>
    ["admin", "operations", "trip", "id", tripId] as const,
  tripByRide: (rideId: string) =>
    ["admin", "operations", "trip", "ride", rideId] as const,
  tripFare: (tripId: string) =>
    ["admin", "operations", "trip", "fare", tripId] as const,
  tripPayment: (tripId: string) =>
    ["admin", "operations", "payment", "trip", tripId] as const,
  paymentsList: (params?: Record<string, unknown>) =>
    ["admin", "operations", "payments", "list", params ?? "default"] as const,
  refundsList: (params?: Record<string, unknown>) =>
    ["admin", "operations", "refunds", "list", params ?? "default"] as const,
  ridesList: (params?: Record<string, unknown>) =>
    ["admin", "operations", "rides", "list", params ?? "default"] as const,
  tripsList: (params?: Record<string, unknown>) =>
    ["admin", "operations", "trips", "list", params ?? "default"] as const,
  dispatchesList: (params?: Record<string, unknown>) =>
    ["admin", "operations", "dispatches", "list", params ?? "default"] as const,
  paymentRefunds: (paymentId: string) =>
    ["admin", "operations", "refunds", "payment", paymentId] as const,
  refundById: (refundId: string) =>
    ["admin", "operations", "refund", "id", refundId] as const,
};

export function useAdminDispatchLookupQuery(
  mode: "dispatch_id" | "ride_id",
  lookupId: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey:
      mode === "dispatch_id"
        ? adminOperationsQueryKeys.dispatchById(lookupId)
        : adminOperationsQueryKeys.dispatchByRide(lookupId),
    queryFn: () =>
      mode === "dispatch_id"
        ? getAdminDispatchById(lookupId)
        : getAdminDispatchByRideId(lookupId),
    enabled: enabled && Boolean(lookupId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminTripLookupQuery(
  mode: "trip_id" | "ride_id",
  lookupId: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey:
      mode === "trip_id"
        ? adminOperationsQueryKeys.tripById(lookupId)
        : adminOperationsQueryKeys.tripByRide(lookupId),
    queryFn: () =>
      mode === "trip_id"
        ? getAdminTripById(lookupId)
        : getAdminTripByRideId(lookupId),
    enabled: enabled && Boolean(lookupId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminTripFareQuery(
  tripId: string | undefined,
  enabled: boolean,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.tripFare(tripId ?? ""),
    queryFn: () => getAdminTripFare(tripId!),
    enabled: enabled && Boolean(tripId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminTripPaymentQuery(
  tripId: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.tripPayment(tripId),
    queryFn: () => getAdminTripPayment(tripId),
    enabled: enabled && Boolean(tripId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminPaymentRefundsQuery(
  paymentId: string | undefined,
  enabled: boolean,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.paymentRefunds(paymentId ?? ""),
    queryFn: () => listAdminPaymentRefunds(paymentId!),
    enabled: enabled && Boolean(paymentId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminRefundLookupQuery(
  refundId: string,
  enabled: boolean,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.refundById(refundId),
    queryFn: () => getAdminRefundById(refundId),
    enabled: enabled && Boolean(refundId),
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminPaymentsListQuery(
  params: {
    status?: string;
    method?: string;
    provider?: string;
    trip_id?: string;
    passenger_id?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.paymentsList(
      params as Record<string, unknown>,
    ),
    queryFn: () => adminListPayments(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminRefundsListQuery(
  params: {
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
  } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.refundsList(
      params as Record<string, unknown>,
    ),
    queryFn: () => adminListRefunds(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminRidesListQuery(
  params: {
    status?: string;
    ride_type?: string;
    passenger_id?: string;
    q?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.ridesList(
      params as Record<string, unknown>,
    ),
    queryFn: () => adminListRides(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminTripsListQuery(
  params: {
    status?: string;
    passenger_id?: string;
    driver_profile_id?: string;
    q?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.tripsList(
      params as Record<string, unknown>,
    ),
    queryFn: () => adminListTrips(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminDispatchesListQuery(
  params: {
    status?: string;
    ride_request_id?: string;
    driver_profile_id?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true,
) {
  return useQuery({
    queryKey: adminOperationsQueryKeys.dispatchesList(
      params as Record<string, unknown>,
    ),
    queryFn: () => adminListDispatches(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}
