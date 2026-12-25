import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  cancelDriverTrip,
  completeDriverTrip,
  getDriverActiveTrip,
  getDriverTrip,
  getDriverTripCancellationCharge,
  getDriverTripFare,
  getDriverTripLocation,
  getDriverTripPayment,
  listDriverTrips,
  settleDriverCashPayment,
  startDriverTrip,
  type ListDriverTripsParams,
} from "@/api/driver/trips";
import { driverQueryKeys } from "@/hooks/driver/useDriverProfile";
import type { DriverTripRead } from "@/types/driver";
import type { PaymentRead } from "@/types/passenger";

export const driverTripQueryKeys = {
  activeTrip: () => ["driver", "trips", "active"] as const,
  trips: (params?: ListDriverTripsParams) =>
    ["driver", "trips", params ?? "all"] as const,
  trip: (tripId: string) => ["driver", "trip", tripId] as const,
  location: (tripId: string) => ["driver", "trip", tripId, "location"] as const,
  fare: (tripId: string) => ["driver", "trip", tripId, "fare"] as const,
  payment: (tripId: string) => ["driver", "trip", tripId, "payment"] as const,
  cancellationCharge: (tripId: string) =>
    ["driver", "trip", tripId, "cancellation-charge"] as const,
};

function shouldRetryTripQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404 || status === 409) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useDriverActiveTripQuery(enabled = true) {
  return useQuery({
    queryKey: driverTripQueryKeys.activeTrip(),
    queryFn: () => getDriverActiveTrip(),
    enabled,
    retry: shouldRetryTripQuery,
  });
}

export function useDriverTripsQuery(
  params: ListDriverTripsParams = {},
  enabled = true,
) {
  return useQuery({
    queryKey: driverTripQueryKeys.trips(params),
    queryFn: () => listDriverTrips(params),
    enabled,
    retry: shouldRetryTripQuery,
  });
}

export function useDriverTripQuery(tripId: string | undefined, enabled = true) {
  return useQuery({
    queryKey: driverTripQueryKeys.trip(tripId ?? ""),
    queryFn: () => getDriverTrip(tripId!),
    enabled: enabled && Boolean(tripId),
    retry: shouldRetryTripQuery,
  });
}

export function useDriverTripLocationQuery(
  tripId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: driverTripQueryKeys.location(tripId ?? ""),
    queryFn: () => getDriverTripLocation(tripId!),
    enabled: enabled && Boolean(tripId),
    retry: shouldRetryTripQuery,
  });
}

export function useDriverTripFareQuery(
  tripId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: driverTripQueryKeys.fare(tripId ?? ""),
    queryFn: () => getDriverTripFare(tripId!),
    enabled: enabled && Boolean(tripId),
    retry: shouldRetryTripQuery,
  });
}

export function useDriverTripPaymentQuery(
  tripId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: driverTripQueryKeys.payment(tripId ?? ""),
    queryFn: () => getDriverTripPayment(tripId!),
    enabled: enabled && Boolean(tripId),
    retry: shouldRetryTripQuery,
  });
}

export function useDriverTripCancellationChargeQuery(
  tripId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: driverTripQueryKeys.cancellationCharge(tripId ?? ""),
    queryFn: () => getDriverTripCancellationCharge(tripId!),
    enabled: enabled && Boolean(tripId),
    retry: shouldRetryTripQuery,
  });
}

export function useStartDriverTripMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (tripId: string) => startDriverTrip(tripId),
    onSuccess: (trip: DriverTripRead) => {
      queryClient.setQueryData(driverTripQueryKeys.trip(trip.id), trip);
      void queryClient.invalidateQueries({
        queryKey: driverTripQueryKeys.trip(trip.id),
      });
      void queryClient.invalidateQueries({ queryKey: ["driver", "trips"] });
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.profile() });
      void queryClient.invalidateQueries({
        queryKey: driverQueryKeys.availability(),
      });
    },
  });
}

export function useCompleteDriverTripMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (tripId: string) => completeDriverTrip(tripId),
    onSuccess: (trip: DriverTripRead) => {
      queryClient.setQueryData(driverTripQueryKeys.trip(trip.id), trip);
      void queryClient.invalidateQueries({
        queryKey: driverTripQueryKeys.trip(trip.id),
      });
      void queryClient.invalidateQueries({
        queryKey: driverTripQueryKeys.fare(trip.id),
      });
      void queryClient.invalidateQueries({
        queryKey: driverTripQueryKeys.payment(trip.id),
      });
      void queryClient.invalidateQueries({ queryKey: ["driver", "trips"] });
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.profile() });
      void queryClient.invalidateQueries({
        queryKey: driverQueryKeys.availability(),
      });
    },
  });
}

export function useCancelDriverTripMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      tripId,
      cancellationReason,
    }: {
      tripId: string;
      cancellationReason?: string;
    }) => cancelDriverTrip(tripId, cancellationReason),
    onSuccess: (trip: DriverTripRead) => {
      queryClient.setQueryData(driverTripQueryKeys.trip(trip.id), trip);
      void queryClient.invalidateQueries({
        queryKey: driverTripQueryKeys.trip(trip.id),
      });
      void queryClient.invalidateQueries({
        queryKey: driverTripQueryKeys.cancellationCharge(trip.id),
      });
      void queryClient.invalidateQueries({ queryKey: ["driver", "trips"] });
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.profile() });
      void queryClient.invalidateQueries({
        queryKey: driverQueryKeys.availability(),
      });
    },
  });
}

export function useSettleCashPaymentMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      tripId,
      idempotencyKey,
    }: {
      tripId: string;
      idempotencyKey: string;
    }) => settleDriverCashPayment(tripId, idempotencyKey),
    onSuccess: (payment: PaymentRead) => {
      queryClient.setQueryData(
        driverTripQueryKeys.payment(payment.trip_id),
        payment,
      );
      void queryClient.invalidateQueries({
        queryKey: driverTripQueryKeys.payment(payment.trip_id),
      });
    },
  });
}
