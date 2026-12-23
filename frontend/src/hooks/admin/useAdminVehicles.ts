import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { listAdminVehicles } from "@/api/admin/dashboard";
import {
  getAdminVehicleDetail,
  reinstateAdminVehicle,
  rejectAdminVehicle,
  suspendAdminVehicle,
  verifyAdminVehicle,
} from "@/api/admin/vehicles";
import {
  adminQueryKeys,
  shouldRetryAdminQuery,
} from "@/hooks/admin/useAdminDashboard";
import type {
  AdminOptionalReasonRequest,
  AdminReasonRequest,
} from "@/types/admin";

export interface AdminVehicleListParams {
  verification_status?: string;
  vehicle_type?: string;
  is_active?: boolean;
  driver_profile_id?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export const adminVehicleQueryKeys = {
  detail: (vehicleId: string) =>
    ["admin", "vehicles", "detail", vehicleId] as const,
};

export function useAdminVehiclesListQuery(
  params: AdminVehicleListParams,
  enabled = true,
) {
  return useQuery({
    queryKey: adminQueryKeys.vehicles(params as Record<string, unknown>),
    queryFn: () => listAdminVehicles(params),
    enabled,
    retry: shouldRetryAdminQuery,
  });
}

export function useAdminVehicleDetailQuery(
  vehicleId: string | undefined,
  enabled = true,
) {
  return useQuery({
    queryKey: adminVehicleQueryKeys.detail(vehicleId ?? ""),
    queryFn: () => getAdminVehicleDetail(vehicleId!),
    enabled: enabled && Boolean(vehicleId),
    retry: shouldRetryAdminQuery,
  });
}

function useInvalidateAdminVehicle(vehicleId: string | undefined) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: ["admin", "vehicles"] });
    if (vehicleId) {
      void queryClient.invalidateQueries({
        queryKey: adminVehicleQueryKeys.detail(vehicleId),
      });
    }
    void queryClient.invalidateQueries({ queryKey: ["admin", "drivers"] });
    void queryClient.invalidateQueries({ queryKey: ["admin", "audit-logs"] });
  };
}

export function useVerifyAdminVehicleMutation(vehicleId?: string) {
  const invalidate = useInvalidateAdminVehicle(vehicleId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload?: AdminOptionalReasonRequest;
    }) => verifyAdminVehicle(id, payload),
    onSuccess: invalidate,
  });
}

export function useRejectAdminVehicleMutation(vehicleId?: string) {
  const invalidate = useInvalidateAdminVehicle(vehicleId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => rejectAdminVehicle(id, payload),
    onSuccess: invalidate,
  });
}

export function useSuspendAdminVehicleMutation(vehicleId?: string) {
  const invalidate = useInvalidateAdminVehicle(vehicleId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => suspendAdminVehicle(id, payload),
    onSuccess: invalidate,
  });
}

export function useReinstateAdminVehicleMutation(vehicleId?: string) {
  const invalidate = useInvalidateAdminVehicle(vehicleId);
  return useMutation({
    mutationFn: ({
      id,
      payload,
    }: {
      id: string;
      payload: AdminReasonRequest;
    }) => reinstateAdminVehicle(id, payload),
    onSuccess: invalidate,
  });
}
