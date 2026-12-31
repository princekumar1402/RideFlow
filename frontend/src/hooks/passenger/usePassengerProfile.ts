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
  savedPlaces: (params?: unknown) =>
    ["passenger", "saved-places", params ?? "all"] as const,
  savedPlace: (placeId: string) =>
    ["passenger", "saved-place", placeId] as const,
  unreadCount: () => ["passenger", "notifications", "unread-count"] as const,
  notifications: (params?: unknown) =>
    ["passenger", "notifications", "list", params ?? "all"] as const,
  notificationPreferences: () =>
    ["passenger", "notifications", "preferences"] as const,
  rides: (params?: unknown) =>
    ["passenger", "rides", params ?? "all"] as const,
  activeRide: () => ["passenger", "rides", "active"] as const,
  ride: (rideId: string) => ["passenger", "ride", rideId] as const,
  dispatch: (rideId: string) => ["passenger", "dispatch", rideId] as const,
  fareEstimate: (params: unknown) =>
    ["passenger", "fare-estimate", params] as const,
  activeTrip: () => ["passenger", "trips", "active"] as const,
  trips: (params?: unknown) =>
    ["passenger", "trips", params ?? "all"] as const,
  tripByRide: (rideId: string) => ["passenger", "trip-by-ride", rideId] as const,
  trip: (tripId: string) => ["passenger", "trip", tripId] as const,
  tripDriverLocation: (tripId: string) =>
    ["passenger", "trip-driver-location", tripId] as const,
  tripFare: (tripId: string) => ["passenger", "trip-fare", tripId] as const,
  tripLocationHistory: (tripId: string) =>
    ["passenger", "trip-location-history", tripId] as const,
  paymentsList: (params?: unknown) =>
    ["passenger", "payments", "list", params ?? "all"] as const,
  paymentDetail: (paymentId: string) =>
    ["passenger", "payments", "detail", paymentId] as const,
  tripPayment: (tripId: string) =>
    ["passenger", "trip-payment", tripId] as const,
  refundsList: (params?: unknown) =>
    ["passenger", "refunds", "list", params ?? "all"] as const,
  paymentRefunds: (paymentId: string) =>
    ["passenger", "payment-refunds", paymentId] as const,
  refund: (refundId: string) => ["passenger", "refund", refundId] as const,
  tripCancellationCharge: (tripId: string) =>
    ["passenger", "trip-cancellation-charge", tripId] as const,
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
