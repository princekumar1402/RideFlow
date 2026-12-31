import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  createSavedPlace,
  deleteSavedPlace,
  getSavedPlace,
  listSavedPlaces,
  updateSavedPlace,
} from "@/api/passenger/savedPlaces";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import type {
  SavedPlaceCreate,
  SavedPlaceListParams,
  SavedPlacePage,
  SavedPlaceRead,
  SavedPlaceUpdate,
} from "@/types/passenger";

function shouldRetrySavedPlaceQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useSavedPlacesQuery(
  params?: SavedPlaceListParams,
  enabled = true
) {
  return useQuery<SavedPlacePage>({
    queryKey: passengerQueryKeys.savedPlaces(params),
    queryFn: () => listSavedPlaces(params),
    enabled,
    retry: shouldRetrySavedPlaceQuery,
  });
}

export function useSavedPlaceQuery(placeId?: string, enabled = true) {
  return useQuery<SavedPlaceRead>({
    queryKey: passengerQueryKeys.savedPlace(placeId ?? ""),
    queryFn: () => getSavedPlace(placeId!),
    enabled: enabled && Boolean(placeId),
    retry: shouldRetrySavedPlaceQuery,
  });
}

export function useCreateSavedPlaceMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: SavedPlaceCreate) => createSavedPlace(payload),
    onSuccess: (created) => {
      queryClient.setQueryData(passengerQueryKeys.savedPlace(created.id), created);
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "saved-places"],
      });
    },
  });
}

export function useUpdateSavedPlaceMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      placeId,
      payload,
    }: {
      placeId: string;
      payload: SavedPlaceUpdate;
    }) => updateSavedPlace(placeId, payload),
    onSuccess: (updated) => {
      queryClient.setQueryData(passengerQueryKeys.savedPlace(updated.id), updated);
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "saved-places"],
      });
    },
  });
}

export function useDeleteSavedPlaceMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (placeId: string) => deleteSavedPlace(placeId),
    onSuccess: (_data, placeId) => {
      queryClient.removeQueries({
        queryKey: passengerQueryKeys.savedPlace(placeId),
      });
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "saved-places"],
      });
    },
  });
}
