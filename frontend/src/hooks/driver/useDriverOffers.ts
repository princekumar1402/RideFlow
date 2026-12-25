import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  acceptDispatchOffer,
  declineDispatchOffer,
  listDriverOffers,
} from "@/api/driver/offers";
import { driverQueryKeys } from "@/hooks/driver/useDriverProfile";
import { driverTripQueryKeys } from "@/hooks/driver/useDriverTrips";
import { extractApiErrorMessage } from "@/lib/validation";
import type {
  DispatchDeclineResponse,
  DispatchRead,
  DriverTripRead,
} from "@/types/driver";

const OFFER_POLL_WS_CONNECTED_MS = 15_000;
const OFFER_POLL_WS_DISCONNECTED_MS = 8_000;

function isValidDispatchRead(data: unknown): data is DispatchRead {
  if (typeof data !== "object" || data === null) {
    return false;
  }
  const obj = data as Record<string, unknown>;
  return (
    typeof obj.id === "string" &&
    typeof obj.ride_request_id === "string" &&
    typeof obj.status === "string"
  );
}

export function extractDispatchIdFromNotification(item: {
  event_type: string;
  data: Record<string, unknown>;
  source_entity_id: string | null;
}): string | null {
  if (item.event_type !== "dispatch.offer_created") {
    return null;
  }
  const fromData = item.data?.dispatch_id;
  if (typeof fromData === "string" && fromData.trim().length > 0) {
    return fromData.trim();
  }
  if (
    typeof item.source_entity_id === "string" &&
    item.source_entity_id.trim().length > 0
  ) {
    return item.source_entity_id.trim();
  }
  return null;
}

export interface DiscoveredDispatchOffer {
  dispatchId: string;
  notificationId: string;
  receivedAt: string;
  dispatch: DispatchRead | null;
  expiresAt: string | null;
  secondsRemaining: number | null;
  isExpired: boolean;
  isLoading: boolean;
  error: string | null;
}

export interface UseDriverOffersOptions {
  enabled: boolean;
  isWsConnected: boolean;
}

function computeCountdown(
  expiresAt: string | null | undefined,
  nowMs: number,
): { secondsRemaining: number | null; isExpired: boolean } {
  if (!expiresAt) {
    return { secondsRemaining: null, isExpired: false };
  }
  const expiresMs = Date.parse(expiresAt);
  if (Number.isNaN(expiresMs)) {
    return { secondsRemaining: null, isExpired: false };
  }
  const diffSeconds = Math.ceil((expiresMs - nowMs) / 1000);
  if (diffSeconds <= 0) {
    return { secondsRemaining: 0, isExpired: true };
  }
  return { secondsRemaining: diffSeconds, isExpired: false };
}

export function useDriverOffers({
  enabled,
  isWsConnected,
}: UseDriverOffersOptions) {
  const queryClient = useQueryClient();
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());
  const [acceptingDispatchId, setAcceptingDispatchId] = useState<string | null>(
    null,
  );
  const [decliningDispatchId, setDecliningDispatchId] = useState<string | null>(
    null,
  );
  const [acceptError, setAcceptError] = useState<string | null>(null);
  const [declineError, setDeclineError] = useState<string | null>(null);
  const [acceptedTrip, setAcceptedTrip] = useState<DriverTripRead | null>(null);
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const acceptingRef = useRef(false);
  const decliningRef = useRef(false);

  const pollInterval = isWsConnected
    ? OFFER_POLL_WS_CONNECTED_MS
    : OFFER_POLL_WS_DISCONNECTED_MS;

  const offersQuery = useQuery({
    queryKey: ["driver", "offers"] as const,
    queryFn: listDriverOffers,
    enabled,
    refetchInterval: enabled ? pollInterval : false,
  });

  const rawItems = offersQuery.data?.items ?? [];
  const hasExpiry = rawItems.some((item) => Boolean(item.offer_expires_at));

  useEffect(() => {
    if (!enabled || !hasExpiry) {
      return;
    }
    setNowMs(Date.now());
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => {
      window.clearInterval(timer);
    };
  }, [enabled, hasExpiry]);

  const offers = useMemo<DiscoveredDispatchOffer[]>(() => {
    return rawItems
      .filter((item) => isValidDispatchRead(item) && !dismissedIds.has(item.id))
      .map((item) => {
        const expiresAt = item.offer_expires_at ?? null;
        const { secondsRemaining, isExpired } = computeCountdown(
          expiresAt,
          nowMs,
        );
        return {
          dispatchId: item.id,
          notificationId: item.id,
          receivedAt: item.assigned_at ?? item.created_at,
          dispatch: item,
          expiresAt,
          secondsRemaining,
          isExpired,
          isLoading: false,
          error: null,
        };
      });
  }, [dismissedIds, nowMs, rawItems]);

  const dismissOfferLocally = useCallback((dispatchId: string) => {
    setDismissedIds((prev) => {
      const next = new Set(prev);
      next.add(dispatchId);
      return next;
    });
  }, []);

  const acceptOffer = useCallback(
    async (dispatchId: string): Promise<DriverTripRead | null> => {
      if (acceptingRef.current || decliningRef.current) {
        return null;
      }
      const target = offers.find((o) => o.dispatchId === dispatchId);
      if (target?.isExpired) {
        setAcceptError("This ride offer has expired.");
        void queryClient.invalidateQueries({ queryKey: ["driver", "offers"] });
        return null;
      }

      acceptingRef.current = true;
      setAcceptingDispatchId(dispatchId);
      setAcceptError(null);
      setDeclineError(null);

      try {
        const accepted = await acceptDispatchOffer(dispatchId);
        setAcceptedTrip(accepted);

        void queryClient.invalidateQueries({ queryKey: ["driver", "offers"] });
        void queryClient.invalidateQueries({
          queryKey: ["driver", "dispatch", dispatchId],
        });
        void queryClient.invalidateQueries({
          queryKey: driverTripQueryKeys.activeTrip(),
        });
        void queryClient.invalidateQueries({
          queryKey: ["driver", "trips"],
        });
        void queryClient.invalidateQueries({
          queryKey: driverQueryKeys.availability(),
        });
        void queryClient.invalidateQueries({
          queryKey: driverQueryKeys.profile(),
        });
        void queryClient.invalidateQueries({
          queryKey: ["passenger", "notifications", "list"],
        });

        return accepted;
      } catch (err) {
        if (
          axios.isAxiosError(err) &&
          (err.response?.status === 409 || err.response?.status === 410)
        ) {
          setAcceptError(
            extractApiErrorMessage(
              err,
              "This ride offer is no longer available (already accepted or expired).",
            ),
          );
          void queryClient.invalidateQueries({ queryKey: ["driver", "offers"] });
        } else {
          setAcceptError(
            extractApiErrorMessage(err, "Unable to accept ride offer."),
          );
        }
        return null;
      } finally {
        acceptingRef.current = false;
        setAcceptingDispatchId(null);
      }
    },
    [offers, queryClient],
  );

  const declineOffer = useCallback(
    async (
      dispatchId: string,
      reason?: string,
    ): Promise<DispatchDeclineResponse | null> => {
      if (acceptingRef.current || decliningRef.current) {
        return null;
      }
      decliningRef.current = true;
      setDecliningDispatchId(dispatchId);
      setDeclineError(null);
      setAcceptError(null);

      try {
        const response = await declineDispatchOffer(
          dispatchId,
          reason ? { reason } : undefined,
        );
        void queryClient.invalidateQueries({ queryKey: ["driver", "offers"] });
        void queryClient.invalidateQueries({
          queryKey: ["driver", "dispatch", dispatchId],
        });
        void queryClient.invalidateQueries({
          queryKey: driverQueryKeys.availability(),
        });
        void queryClient.invalidateQueries({
          queryKey: ["passenger", "notifications", "list"],
        });
        return response;
      } catch (err) {
        setDeclineError(
          extractApiErrorMessage(err, "Unable to decline ride offer."),
        );
        void queryClient.invalidateQueries({ queryKey: ["driver", "offers"] });
        return null;
      } finally {
        decliningRef.current = false;
        setDecliningDispatchId(null);
      }
    },
    [queryClient],
  );

  return {
    offers,
    isLoadingOffers: offersQuery.isLoading,
    offersError: offersQuery.isError
      ? extractApiErrorMessage(
          offersQuery.error,
          "Unable to load incoming ride offers.",
        )
      : null,
    acceptingDispatchId,
    decliningDispatchId,
    acceptError,
    declineError,
    acceptedTrip,
    acceptOffer,
    declineOffer,
    dismissOfferLocally,
    refetchOffers: offersQuery.refetch,
  };
}
