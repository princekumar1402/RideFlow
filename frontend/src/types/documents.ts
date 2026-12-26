export type KycOwnerType = "driver" | "vehicle";

export type KycDocumentStatus =
  | "pending_review"
  | "approved"
  | "rejected"
  | "superseded";

export type KycDocumentCategory = "driving_license" | "registration_certificate";

export interface KycDocumentRead {
  id: string;
  owner_type: KycOwnerType;
  driver_profile_id: string;
  vehicle_id: string | null;
  document_category: string;
  version: number;
  is_current: boolean;
  replaces_document_id: string | null;
  original_filename: string;
  content_type: string;
  file_size_bytes: number;
  sha256_checksum: string;
  status: KycDocumentStatus;
  expires_at: string | null;
  rejection_reason: string | null;
  reviewed_by_admin_id: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface KycDocumentListResponse {
  items: KycDocumentRead[];
  total: number;
}

export interface AdminKycDocumentListResponse {
  items: KycDocumentRead[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminKycDocumentDetail extends KycDocumentRead {
  history: KycDocumentRead[];
}

export interface AdminKycDocumentListParams {
  owner_type?: KycOwnerType;
  status?: KycDocumentStatus;
  category?: string;
  driver_profile_id?: string;
  vehicle_id?: string;
  is_current?: boolean;
  limit?: number;
  offset?: number;
}
