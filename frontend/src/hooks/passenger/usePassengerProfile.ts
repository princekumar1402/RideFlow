import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  deactivateAccount,
  getCurrentUser,
  getPassengerProfile,
  patchPassengerProfile,
  upsertPassengerProfile,
} from "@/api/passenger/profile";
import { useAuth } from "@/auth/AuthContext";
import type {
  PassengerProfileRead,
  PassengerProfileUpdate,
  PassengerProfileUpsert,
} from "@/types/passenger";

export const passengerQueryKeys = {
  all: ["passenger"] as const,
  me: () => ["passenger", "me"] as const,
  profile: () => ["passenger", "profile"] as const,
  unreadCount: () => ["passenger", "notifications", "unread-count"] as const,
};

function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useCurrentUserQuery(enabled = true) {
  return useQuery({
    queryKey: passengerQueryKeys.me(),
    queryFn: getCurrentUser,
    enabled,
    retry: shouldRetryQuery,
  });
}

export function usePassengerProfileQuery(enabled = true) {
  return useQuery<PassengerProfileRead | null>({
    queryKey: passengerQueryKeys.profile(),
    queryFn: async () => {
      try {
        return await getPassengerProfile();
      } catch (error) {
        if (axios.isAxiosError(error) && error.response?.status === 404) {
          return null;
        }
        throw error;
      }
    },
    enabled,
    retry: shouldRetryQuery,
  });
}

export function useUpsertPassengerProfileMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: PassengerProfileUpsert) =>
      upsertPassengerProfile(payload),
    onSuccess: (profile) => {
      queryClient.setQueryData(passengerQueryKeys.profile(), profile);
    },
  });
}

export function usePatchPassengerProfileMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (payload: PassengerProfileUpdate) =>
      patchPassengerProfile(payload),
    onSuccess: (profile) => {
      queryClient.setQueryData(passengerQueryKeys.profile(), profile);
    },
  });
}

export function useDeactivateAccountMutation() {
  const { logout } = useAuth();
  return useMutation({
    mutationFn: () => deactivateAccount({ confirm: true }),
    onSuccess: async () => {
      await logout();
    },
  });
}
