import { useQuery } from "@tanstack/react-query";
import {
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
