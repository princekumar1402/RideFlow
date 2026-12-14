import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  cancelDispatch,
  getRideDispatch,
  initiateRideDispatch,
} from "@/api/passenger/dispatch";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import type {
  DispatchCreateRequest,
  DispatchRead,
  DispatchStatus,
} from "@/types/passenger";

export const DISPATCH_POLL_INTERVAL_MS = 3_000;

export const TERMINAL_DISPATCH_STATUSES: ReadonlySet<DispatchStatus> = new Set([
  "matched",
  "completed",
  "no_drivers_found",
  "cancelled",
  "expired",
]);

export function isTerminalDispatchStatus(status?: DispatchStatus): boolean {
  return Boolean(status && TERMINAL_DISPATCH_STATUSES.has(status));
}

export function useRideDispatchQuery(
  rideId: string | undefined,
  options: {
    enabled?: boolean;
    pollIntervalMs?: number;
    pollWhileActive?: boolean;
  } = {}
) {
  const {
    enabled = true,
    pollIntervalMs = DISPATCH_POLL_INTERVAL_MS,
    pollWhileActive = true,
  } = options;

  return useQuery<DispatchRead | null>({
    queryKey: passengerQueryKeys.dispatch(rideId ?? ""),
    queryFn: async () => {
      try {
        return await getRideDispatch(rideId!);
      } catch (error) {
        if (axios.isAxiosError(error) && error.response?.status === 404) {
          return null;
        }
        throw error;
      }
    },
    enabled: Boolean(rideId) && enabled,
    retry: (failureCount, error) => {
      if (axios.isAxiosError(error)) {
        const status = error.response?.status;
        if (status === 401 || status === 403 || status === 404) {
          return false;
        }
      }
      return failureCount < 1;
    },
    refetchInterval: (query) => {
      if (!pollWhileActive) {
        return false;
      }
      const dispatch = query.state.data;
      if (!dispatch) {
        return false;
      }
      return dispatch.status === "searching" ? pollIntervalMs : false;
    },
  });
}

export function useInitiateDispatchMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      rideId,
      payload,
    }: {
      rideId: string;
      payload?: DispatchCreateRequest;
    }) => initiateRideDispatch(rideId, payload),
    onSuccess: (dispatch) => {
      queryClient.setQueryData(
        passengerQueryKeys.dispatch(dispatch.ride_request_id),
        dispatch
      );
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.ride(dispatch.ride_request_id),
      });
    },
  });
}

export function useCancelDispatchMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      dispatchId,
      cancellationReason,
    }: {
      dispatchId: string;
      rideId: string;
      cancellationReason?: string;
    }) => cancelDispatch(dispatchId, cancellationReason),
    onSuccess: (dispatch, variables) => {
      queryClient.setQueryData(
        passengerQueryKeys.dispatch(variables.rideId),
        dispatch
      );
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.ride(variables.rideId),
      });
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "rides"],
      });
    },
  });
}
