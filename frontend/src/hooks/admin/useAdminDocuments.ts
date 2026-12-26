import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  approveAdminKycDocument,
  getAdminKycDocumentDetail,
  listAdminDriverKycDocuments,
  listAdminKycDocuments,
  listAdminVehicleKycDocuments,
  rejectAdminKycDocument,
} from "@/api/admin/documents";
import type { AdminOptionalReasonRequest, AdminReasonRequest } from "@/types/admin";
import type { AdminKycDocumentListParams } from "@/types/documents";

export const adminDocumentQueryKeys = {
  all: ["admin", "documents"] as const,
  list: (params: AdminKycDocumentListParams) =>
    ["admin", "documents", "list", params] as const,
  detail: (documentId: string) =>
    ["admin", "documents", "detail", documentId] as const,
  driver: (driverId: string, includeHistory: boolean) =>
    ["admin", "documents", "driver", driverId, includeHistory] as const,
  vehicle: (vehicleId: string, includeHistory: boolean) =>
    ["admin", "documents", "vehicle", vehicleId, includeHistory] as const,
};

export function useAdminKycDocumentsQuery(
  params: AdminKycDocumentListParams,
  enabled = true,
) {
  return useQuery({
    queryKey: adminDocumentQueryKeys.list(params),
    queryFn: () => listAdminKycDocuments(params),
    enabled,
  });
}

export function useAdminKycDocumentDetailQuery(
  documentId: string | null,
  enabled = true,
) {
  return useQuery({
    queryKey: adminDocumentQueryKeys.detail(documentId ?? ""),
    queryFn: () => getAdminKycDocumentDetail(documentId!),
    enabled: enabled && Boolean(documentId),
  });
}

export function useAdminDriverKycDocumentsQuery(
  driverId: string | undefined,
  includeHistory = false,
  enabled = true,
) {
  return useQuery({
    queryKey: adminDocumentQueryKeys.driver(driverId ?? "", includeHistory),
    queryFn: () => listAdminDriverKycDocuments(driverId!, includeHistory),
    enabled: enabled && Boolean(driverId),
  });
}

export function useAdminVehicleKycDocumentsQuery(
  vehicleId: string | undefined,
  includeHistory = false,
  enabled = true,
) {
  return useQuery({
    queryKey: adminDocumentQueryKeys.vehicle(vehicleId ?? "", includeHistory),
    queryFn: () => listAdminVehicleKycDocuments(vehicleId!, includeHistory),
    enabled: enabled && Boolean(vehicleId),
  });
}

export function useApproveAdminKycDocumentMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (vars: {
      documentId: string;
      payload?: AdminOptionalReasonRequest;
    }) => approveAdminKycDocument(vars.documentId, vars.payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminDocumentQueryKeys.all });
    },
  });
}

export function useRejectAdminKycDocumentMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (vars: { documentId: string; payload: AdminReasonRequest }) =>
      rejectAdminKycDocument(vars.documentId, vars.payload),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminDocumentQueryKeys.all });
    },
  });
}
