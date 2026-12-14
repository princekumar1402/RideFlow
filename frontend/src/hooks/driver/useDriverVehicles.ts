import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  createDriverVehicle,
  deactivateDriverVehicle,
  listDriverVehicles,
  patchDriverVehicle,
  setPrimaryDriverVehicle,
} from "@/api/driver/vehicles";
import { driverQueryKeys } from "@/hooks/driver/useDriverProfile";
import type { VehicleCreate, VehicleUpdate } from "@/types/driver";

export function useDriverVehiclesQuery(includeInactive = false, enabled = true) {
  return useQuery({
    queryKey: driverQueryKeys.vehicles(includeInactive),
    queryFn: () => listDriverVehicles(includeInactive),
    enabled,
    retry: (failureCount, error) => {
      if (axios.isAxiosError(error)) {
        const status = error.response?.status;
        if (status === 401 || status === 403 || status === 404) {
          return false;
        }
      }
      return failureCount < 1;
    },
  });
}

export function useCreateDriverVehicleMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (payload: VehicleCreate) => createDriverVehicle(payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["driver", "vehicles"] });
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.availability() });
    },
  });
}

export function usePatchDriverVehicleMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: ({
      vehicleId,
      payload,
    }: {
      vehicleId: string;
      payload: VehicleUpdate;
    }) => patchDriverVehicle(vehicleId, payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["driver", "vehicles"] });
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.availability() });
    },
  });
}

export function useSetPrimaryDriverVehicleMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (vehicleId: string) => setPrimaryDriverVehicle(vehicleId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["driver", "vehicles"] });
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.availability() });
    },
  });
}

export function useDeactivateDriverVehicleMutation() {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (vehicleId: string) => deactivateDriverVehicle(vehicleId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["driver", "vehicles"] });
      void queryClient.invalidateQueries({ queryKey: driverQueryKeys.availability() });
    },
  });
}
