import { useQuery } from "@tanstack/react-query";
import axios from "axios";
import { estimateFare } from "@/api/passenger/fare";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import type { FareEstimateRequest, FareQuoteRead } from "@/types/passenger";

export function useFareEstimateQuery(
  request: FareEstimateRequest | null,
  enabled = true
) {
  return useQuery<FareQuoteRead>({
    queryKey: passengerQueryKeys.fareEstimate(request),
    queryFn: () => estimateFare(request!),
    enabled: Boolean(request) && enabled,
    staleTime: 60_000,
    retry: (failureCount, error) => {
      if (axios.isAxiosError(error)) {
        const status = error.response?.status;
        if (
          status === 400 ||
          status === 401 ||
          status === 403 ||
          status === 422
        ) {
          return false;
        }
      }
      return failureCount < 1;
    },
  });
}
