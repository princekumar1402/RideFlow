import { apiClient } from "@/api/client";
import type {
  AccountDeactivateRequest,
  AccountDeactivateResponse,
  PassengerProfileRead,
  PassengerProfileUpdate,
  PassengerProfileUpsert,
  UserRead,
} from "@/types/passenger";

export async function getCurrentUser(): Promise<UserRead> {
  const response = await apiClient.get<UserRead>("/users/me");
  return response.data;
}

export async function getPassengerProfile(): Promise<PassengerProfileRead> {
  const response = await apiClient.get<PassengerProfileRead>(
    "/users/me/passenger-profile"
  );
  return response.data;
}

export async function upsertPassengerProfile(
  payload: PassengerProfileUpsert
): Promise<PassengerProfileRead> {
  const response = await apiClient.put<PassengerProfileRead>(
    "/users/me/passenger-profile",
    payload
  );
  return response.data;
}

export async function patchPassengerProfile(
  payload: PassengerProfileUpdate
): Promise<PassengerProfileRead> {
  const response = await apiClient.patch<PassengerProfileRead>(
    "/users/me/passenger-profile",
    payload
  );
  return response.data;
}

export async function deactivateAccount(
  payload: AccountDeactivateRequest
): Promise<AccountDeactivateResponse> {
  const response = await apiClient.post<AccountDeactivateResponse>(
    "/users/me/deactivate",
    payload
  );
  return response.data;
}
