import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  cancelRideRequest,
  createRideRequest,
  getActiveRideRequest,
  getRideRequest,
  listRideRequests,
  type ListRidesParams,
} from "@/api/passenger/rides";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import type {
  RideActiveRead,
  RideCancelRequest,
  RideRequestCreate,
} from "@/types/passenger";

function shouldRetryRideQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404 || status === 409) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useActiveRideQuery(enabled = true) {
  return useQuery<RideActiveRead | null>({
    queryKey: passengerQueryKeys.activeRide(),
    queryFn: () => getActiveRideRequest(),
    enabled,
    retry: shouldRetryRideQuery,
  });
}

export function useRideRequestsQuery(
  params: ListRidesParams = {},
  enabled = true
) {
  return useQuery({
    queryKey: passengerQueryKeys.rides(params),
    queryFn: () => listRideRequests(params),
    enabled,
    retry: shouldRetryRideQuery,
  });
}

export function useRideRequestQuery(
  rideId: string | undefined,
  options: { enabled?: boolean; refetchIntervalMs?: number | false } = {}
) {
  const { enabled = true, refetchIntervalMs = false } = options;
  return useQuery({
    queryKey: passengerQueryKeys.ride(rideId ?? ""),
    queryFn: () => getRideRequest(rideId!),
    enabled: Boolean(rideId) && enabled,
    retry: shouldRetryRideQuery,
    refetchInterval: (query) => {
      if (!refetchIntervalMs) {
        return false;
      }
      const status = query.state.data?.status;
      return status === "requested" ? refetchIntervalMs : false;
    },
  });
}

export function useCreateRideMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: RideRequestCreate) => createRideRequest(payload),
    onSuccess: (ride) => {
      queryClient.setQueryData(passengerQueryKeys.ride(ride.id), ride);
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "rides"],
      });
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.activeRide(),
      });
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.activeTrip(),
      });
    },
  });
}

export function useCancelRideMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      rideId,
      payload,
    }: {
      rideId: string;
      payload?: RideCancelRequest;
    }) => cancelRideRequest(rideId, payload),
    onSuccess: (ride) => {
      queryClient.setQueryData(passengerQueryKeys.ride(ride.id), ride);
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "rides"],
      });
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.dispatch(ride.id),
      });
    },
  });
}
