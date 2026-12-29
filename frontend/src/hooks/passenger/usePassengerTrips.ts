import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  cancelTrip,
  getActivePassengerTrip,
  getTrip,
  getTripByRideId,
  getTripDriverLocation,
  getTripFare,
  getTripLocationHistory,
  listPassengerTrips,
  type ListPassengerTripsParams,
} from "@/api/passenger/trips";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import type {
  TripCancelRequest,
  TripDriverLocationRead,
  TripFareRead,
  TripListResponse,
  TripLocationHistoryPage,
  TripRead,
  TripStatus,
} from "@/types/passenger";

export const TERMINAL_TRIP_STATUSES: ReadonlySet<TripStatus> = new Set([
  "completed",
  "cancelled",
]);

export function isTerminalTripStatus(status?: TripStatus): boolean {
  return Boolean(status && TERMINAL_TRIP_STATUSES.has(status));
}

function shouldRetryTripQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404 || status === 409) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useActivePassengerTripQuery(enabled = true) {
  return useQuery<TripRead | null>({
    queryKey: passengerQueryKeys.activeTrip(),
    queryFn: () => getActivePassengerTrip(),
    enabled,
    retry: shouldRetryTripQuery,
  });
}

export function usePassengerTripsQuery(
  params: ListPassengerTripsParams = {},
  enabled = true
) {
  return useQuery<TripListResponse>({
    queryKey: passengerQueryKeys.trips(params),
    queryFn: () => listPassengerTrips(params),
    enabled,
    retry: shouldRetryTripQuery,
  });
}

export function useTripByRideQuery(
  rideId: string | undefined,
  enabled = true,
  refetchIntervalMs: number | false = false
) {
  return useQuery<TripRead | null>({
    queryKey: passengerQueryKeys.tripByRide(rideId ?? ""),
    queryFn: async () => {
      try {
        return await getTripByRideId(rideId!);
      } catch (error) {
        if (axios.isAxiosError(error) && error.response?.status === 404) {
          return null;
        }
        throw error;
      }
    },
    enabled: Boolean(rideId) && enabled,
    retry: shouldRetryTripQuery,
    refetchInterval: (query) =>
      query.state.data === null && refetchIntervalMs
        ? refetchIntervalMs
        : false,
  });
}

export function useTripQuery(
  tripId: string | undefined,
  options: { enabled?: boolean; refetchIntervalMs?: number | false } = {}
) {
  const { enabled = true, refetchIntervalMs = false } = options;
  return useQuery<TripRead>({
    queryKey: passengerQueryKeys.trip(tripId ?? ""),
    queryFn: () => getTrip(tripId!),
    enabled: Boolean(tripId) && enabled,
    retry: shouldRetryTripQuery,
    refetchInterval: (query) => {
      if (!refetchIntervalMs) {
        return false;
      }
      const status = query.state.data?.status;
      return isTerminalTripStatus(status) ? false : refetchIntervalMs;
    },
  });
}

export function useTripDriverLocationQuery(
  tripId: string | undefined,
  options: {
    enabled?: boolean;
    pollIntervalMs?: number | false;
  } = {}
) {
  const { enabled = true, pollIntervalMs = false } = options;
  return useQuery<TripDriverLocationRead>({
    queryKey: passengerQueryKeys.tripDriverLocation(tripId ?? ""),
    queryFn: () => getTripDriverLocation(tripId!),
    enabled: Boolean(tripId) && enabled,
    retry: shouldRetryTripQuery,
    refetchInterval: pollIntervalMs,
  });
}

export function useTripFareQuery(tripId: string | undefined, enabled = true) {
  return useQuery<TripFareRead | null>({
    queryKey: passengerQueryKeys.tripFare(tripId ?? ""),
    queryFn: async () => {
      try {
        return await getTripFare(tripId!);
      } catch (error) {
        if (
          axios.isAxiosError(error) &&
          (error.response?.status === 404 || error.response?.status === 409)
        ) {
          return null;
        }
        throw error;
      }
    },
    enabled: Boolean(tripId) && enabled,
    retry: shouldRetryTripQuery,
  });
}

export function useTripLocationHistoryQuery(
  tripId: string | undefined,
  enabled = true
) {
  return useQuery<TripLocationHistoryPage>({
    queryKey: passengerQueryKeys.tripLocationHistory(tripId ?? ""),
    queryFn: () => getTripLocationHistory(tripId!, { limit: 100, offset: 0 }),
    enabled: Boolean(tripId) && enabled,
    retry: shouldRetryTripQuery,
  });
}

export function useCancelTripMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      tripId,
      payload,
    }: {
      tripId: string;
      payload?: TripCancelRequest;
    }) => cancelTrip(tripId, payload),
    onSuccess: (trip) => {
      queryClient.setQueryData(passengerQueryKeys.trip(trip.id), trip);
      queryClient.setQueryData(
        passengerQueryKeys.tripByRide(trip.ride_request_id),
        trip
      );
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.ride(trip.ride_request_id),
      });
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "rides"],
      });
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.dispatch(trip.ride_request_id),
      });
    },
  });
}
