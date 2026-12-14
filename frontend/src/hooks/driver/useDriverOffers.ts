import { useCallback, useMemo, useRef, useState } from "react";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  acceptDriverTrip,
  createTripFromDispatch,
  getDispatchById,
} from "@/api/driver/offers";
import { driverQueryKeys } from "@/hooks/driver/useDriverProfile";
import { useNotificationsQuery } from "@/hooks/passenger/usePassengerNotifications";
import { extractApiErrorMessage } from "@/lib/validation";
import type { DispatchRead, DriverTripRead } from "@/types/driver";

const OFFER_NOTIFICATION_POLL_MS = 30_000;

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
  isLoading: boolean;
  error: string | null;
}

export interface UseDriverOffersOptions {
  enabled: boolean;
  isWsConnected: boolean;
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
  const [acceptError, setAcceptError] = useState<string | null>(null);
  const [acceptedTrip, setAcceptedTrip] = useState<DriverTripRead | null>(null);

  // Track trip created by from-dispatch so retries after partial accept failure
  // do not re-create a trip unnecessarily.
  const createdTripIdByDispatchRef = useRef<Record<string, string>>({});
  const acceptingRef = useRef(false);

  const pollInterval: number | false = isWsConnected
    ? false
    : OFFER_NOTIFICATION_POLL_MS;

  const notificationsQuery = useNotificationsQuery(
    {
      category: "dispatch",
      limit: 20,
      offset: 0,
    },
    enabled,
    pollInterval,
  );

  // Extract unique dispatch IDs from dispatch.offer_created notifications,
  // excluding any explicitly cancelled via dispatch.cancelled notifications
  // or locally dismissed by the driver.
  const offerNotifications = useMemo(() => {
    const items = notificationsQuery.data?.items ?? [];
    const cancelledIds = new Set<string>();
    for (const item of items) {
      if (item.event_type === "dispatch.cancelled") {
        const cid =
          typeof item.data?.dispatch_id === "string"
            ? item.data.dispatch_id
            : item.source_entity_id;
        if (cid) {
          cancelledIds.add(cid);
        }
      }
    }

    const seen = new Set<string>();
    const unique: Array<{
      dispatchId: string;
      notificationId: string;
      receivedAt: string;
    }> = [];

    for (const item of items) {
      const dispatchId = extractDispatchIdFromNotification(item);
      if (
        !dispatchId ||
        seen.has(dispatchId) ||
        cancelledIds.has(dispatchId) ||
        dismissedIds.has(dispatchId)
      ) {
        continue;
      }
      seen.add(dispatchId);
      unique.push({
        dispatchId,
        notificationId: item.id,
        receivedAt: item.created_at,
      });
    }
    return unique;
  }, [dismissedIds, notificationsQuery.data?.items]);

  const dispatchQueries = useQueries({
    queries: offerNotifications.map((entry) => ({
      queryKey: ["driver", "dispatch", entry.dispatchId] as const,
      queryFn: () => getDispatchById(entry.dispatchId),
      enabled: enabled && Boolean(entry.dispatchId),
      retry: (failureCount: number, error: unknown) => {
        if (axios.isAxiosError(error)) {
          const status = error.response?.status;
          if (status === 401 || status === 403 || status === 404) {
            return false;
          }
        }
        return failureCount < 1;
      },
    })),
  });

  const offers = useMemo<DiscoveredDispatchOffer[]>(() => {
    return offerNotifications.map((entry, idx) => {
      const q = dispatchQueries[idx];
      const rawData = q?.data;
      const validDispatch = isValidDispatchRead(rawData) ? rawData : null;
      const validationError =
        rawData !== undefined && !validDispatch
          ? "Received invalid dispatch payload from server."
          : null;

      return {
        dispatchId: entry.dispatchId,
        notificationId: entry.notificationId,
        receivedAt: entry.receivedAt,
        dispatch: validDispatch,
        isLoading: Boolean(q?.isLoading),
        error: q?.isError
          ? extractApiErrorMessage(q.error, "Unable to load offer details.")
          : validationError,
      };
    });
  }, [dispatchQueries, offerNotifications]);

  const dismissOfferLocally = useCallback((dispatchId: string) => {
    setDismissedIds((prev) => {
      const next = new Set(prev);
      next.add(dispatchId);
      return next;
    });
  }, []);

  const acceptOffer = useCallback(
    async (dispatchId: string): Promise<DriverTripRead | null> => {
      if (acceptingRef.current) {
        return null;
      }
      acceptingRef.current = true;
      setAcceptingDispatchId(dispatchId);
      setAcceptError(null);

      try {
        let tripId = createdTripIdByDispatchRef.current[dispatchId];
        if (!tripId) {
          const created = await createTripFromDispatch(dispatchId);
          tripId = created.id;
          createdTripIdByDispatchRef.current[dispatchId] = tripId;
        }

        const accepted = await acceptDriverTrip(tripId);
        delete createdTripIdByDispatchRef.current[dispatchId];
        setAcceptedTrip(accepted);

        void queryClient.invalidateQueries({
          queryKey: ["driver", "dispatch", dispatchId],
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
        if (axios.isAxiosError(err) && err.response?.status === 409) {
          setAcceptError(
            extractApiErrorMessage(
              err,
              "This ride offer is no longer available (already accepted or expired).",
            ),
          );
          void queryClient.invalidateQueries({
            queryKey: ["driver", "dispatch", dispatchId],
          });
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
    [queryClient],
  );

  return {
    offers,
    isLoadingOffers: notificationsQuery.isLoading,
    offersError: notificationsQuery.isError
      ? extractApiErrorMessage(
          notificationsQuery.error,
          "Unable to load incoming ride offers.",
        )
      : null,
    acceptingDispatchId,
    acceptError,
    acceptedTrip,
    acceptOffer,
    dismissOfferLocally,
    refetchOffers: notificationsQuery.refetch,
  };
}
