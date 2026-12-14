import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  createDriverProfile,
  deactivateDriverAccount,
  getDriverAccess,
  getDriverAvailability,
  getDriverLocation,
  getDriverProfile,
  patchDriverProfile,
  submitDriverOnboarding,
  updateDriverAvailability,
} from "@/api/driver/profile";
import { useAuth } from "@/auth/AuthContext";
import type {
  DriverAvailabilityUpdate,
  DriverProfileCreate,
  DriverProfileRead,
  DriverProfileUpdate,
} from "@/types/driver";

export const driverQueryKeys = {
  all: ["driver"] as const,
  access: () => ["driver", "access"] as const,
  profile: () => ["driver", "profile"] as const,
  availability: () => ["driver", "availability"] as const,
  location: () => ["driver", "location"] as const,
  vehicles: (includeInactive = false) =>
    ["driver", "vehicles", { includeInactive }] as const,
};

function shouldRetryDriverQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403 || status === 404) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useDriverAccessQuery(enabled = true) {
  return useQuery({
    queryKey: driverQueryKeys.access(),
    queryFn: getDriverAccess,
    enabled,
    retry: shouldRetryDriverQuery,
  });
}

export function useDriverProfileQuery(enabled = true) {
  return useQuery({
    queryKey: driverQueryKeys.profile(),
    queryFn: getDriverProfile,
    enabled,
    retry: shouldRetryDriverQuery,
  });
}

export function useDriverAvailabilityQuery(enabled = true) {
  return useQuery({
    queryKey: driverQueryKeys.availability(),
    queryFn: getDriverAvailability,
    enabled,
    retry: shouldRetryDriverQuery,
  });
}

export function useUpdateDriverAvailabilityMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: DriverAvailabilityUpdate) =>
      updateDriverAvailability(payload),
    onSuccess: (profile: DriverProfileRead) => {
      queryClient.setQueryData(driverQueryKeys.profile(), profile);
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.profile() });
      void queryClient.invalidateQueries({
        queryKey: driverQueryKeys.availability(),
      });
    },
  });
}

export function useDriverLocationQuery(enabled = true) {
  return useQuery({
    queryKey: driverQueryKeys.location(),
    queryFn: getDriverLocation,
    enabled,
    retry: shouldRetryDriverQuery,
  });
}

export function useCreateDriverProfileMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: DriverProfileCreate) => createDriverProfile(payload),
    onSuccess: (profile: DriverProfileRead) => {
      queryClient.setQueryData(driverQueryKeys.profile(), profile);
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.availability() });
    },
  });
}

export function usePatchDriverProfileMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: DriverProfileUpdate) => patchDriverProfile(payload),
    onSuccess: (profile: DriverProfileRead) => {
      queryClient.setQueryData(driverQueryKeys.profile(), profile);
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.availability() });
    },
  });
}

export function useSubmitDriverOnboardingMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: submitDriverOnboarding,
    onSuccess: (profile: DriverProfileRead) => {
      queryClient.setQueryData(driverQueryKeys.profile(), profile);
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.availability() });
    },
  });
}

export function useDeactivateDriverAccountMutation() {
  const queryClient = useQueryClient();
  const { logout } = useAuth();

  return useMutation({
    mutationFn: deactivateDriverAccount,
    onSuccess: async () => {
      queryClient.removeQueries({ queryKey: driverQueryKeys.all });
      await logout();
    },
  });
}
