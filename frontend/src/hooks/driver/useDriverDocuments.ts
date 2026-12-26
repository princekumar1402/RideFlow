import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  listDriverDocuments,
  listVehicleDocuments,
  replaceDriverDocument,
  replaceVehicleDocument,
  uploadDriverDocument,
  uploadVehicleDocument,
  type ReplaceKycDocumentInput,
  type UploadKycDocumentInput,
} from "@/api/driver/documents";

export const driverDocumentQueryKeys = {
  driverList: (includeHistory: boolean) =>
    ["driver", "documents", "driver", includeHistory] as const,
  vehicleList: (vehicleId: string, includeHistory: boolean) =>
    ["driver", "documents", "vehicle", vehicleId, includeHistory] as const,
};

export function useDriverDocumentsQuery(
  includeHistory = false,
  enabled = true,
) {
  return useQuery({
    queryKey: driverDocumentQueryKeys.driverList(includeHistory),
    queryFn: () => listDriverDocuments(includeHistory),
    enabled,
  });
}

export function useVehicleDocumentsQuery(
  vehicleId: string,
  includeHistory = false,
  enabled = true,
) {
  return useQuery({
    queryKey: driverDocumentQueryKeys.vehicleList(vehicleId, includeHistory),
    queryFn: () => listVehicleDocuments(vehicleId, includeHistory),
    enabled: enabled && Boolean(vehicleId),
  });
}

export function useUploadDriverDocumentMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: UploadKycDocumentInput) => uploadDriverDocument(input),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["driver", "documents", "driver"],
      });
    },
  });
}

export function useReplaceDriverDocumentMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: ReplaceKycDocumentInput) => replaceDriverDocument(input),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["driver", "documents", "driver"],
      });
    },
  });
}

export function useUploadVehicleDocumentMutation(vehicleId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: UploadKycDocumentInput) =>
      uploadVehicleDocument(vehicleId, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["driver", "documents", "vehicle", vehicleId],
      });
    },
  });
}

export function useReplaceVehicleDocumentMutation(vehicleId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (input: ReplaceKycDocumentInput) =>
      replaceVehicleDocument(vehicleId, input),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: ["driver", "documents", "vehicle", vehicleId],
      });
    },
  });
}
