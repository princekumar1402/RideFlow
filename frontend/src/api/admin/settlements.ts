import { apiClient } from "@/api/client";
import type { AdminPaginatedResponse } from "@/api/admin/operations";
import type {
  SettlementBatchCreateRequest,
  SettlementBatchDetailRead,
  SettlementBatchRead,
  SettlementBatchStatus,
} from "@/types/admin";
import type { PayoutProvider } from "@/types/driver";

export async function createAdminSettlementBatch(
  idempotencyKey: string,
  payload?: SettlementBatchCreateRequest,
): Promise<SettlementBatchDetailRead> {
  const response = await apiClient.post<SettlementBatchDetailRead>(
    "/admin/settlements/batches",
    payload ?? {},
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}

export async function listAdminSettlementBatches(params?: {
  status?: SettlementBatchStatus;
  provider?: PayoutProvider;
  created_from?: string;
  created_to?: string;
  limit?: number;
  offset?: number;
}): Promise<AdminPaginatedResponse<SettlementBatchRead>> {
  const response = await apiClient.get<
    AdminPaginatedResponse<SettlementBatchRead>
  >("/admin/settlements/batches", { params });
  return response.data;
}

export async function getAdminSettlementBatchDetail(
  batchId: string,
): Promise<SettlementBatchDetailRead> {
  const response = await apiClient.get<SettlementBatchDetailRead>(
    `/admin/settlements/batches/${batchId}`,
  );
  return response.data;
}

export async function retryAdminSettlementBatch(
  batchId: string,
  idempotencyKey: string,
): Promise<SettlementBatchDetailRead> {
  const response = await apiClient.post<SettlementBatchDetailRead>(
    `/admin/settlements/batches/${batchId}/retry-failed`,
    undefined,
    {
      headers: {
        "Idempotency-Key": idempotencyKey,
      },
    },
  );
  return response.data;
}
