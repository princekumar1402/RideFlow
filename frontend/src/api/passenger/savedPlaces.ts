import { apiClient } from "@/api/client";
import type {
  SavedPlaceCreate,
  SavedPlaceListParams,
  SavedPlacePage,
  SavedPlaceRead,
  SavedPlaceUpdate,
} from "@/types/passenger";

export async function listSavedPlaces(
  params?: SavedPlaceListParams
): Promise<SavedPlacePage> {
  const response = await apiClient.get<SavedPlacePage>("/users/me/saved-places", {
    params,
  });
  return response.data;
}

export async function getSavedPlace(placeId: string): Promise<SavedPlaceRead> {
  const response = await apiClient.get<SavedPlaceRead>(
    `/users/me/saved-places/${placeId}`
  );
  return response.data;
}

export async function createSavedPlace(
  payload: SavedPlaceCreate
): Promise<SavedPlaceRead> {
  const response = await apiClient.post<SavedPlaceRead>(
    "/users/me/saved-places",
    payload
  );
  return response.data;
}

export async function updateSavedPlace(
  placeId: string,
  payload: SavedPlaceUpdate
): Promise<SavedPlaceRead> {
  const response = await apiClient.patch<SavedPlaceRead>(
    `/users/me/saved-places/${placeId}`,
    payload
  );
  return response.data;
}

export async function deleteSavedPlace(placeId: string): Promise<void> {
  await apiClient.delete(`/users/me/saved-places/${placeId}`);
}
