import type { UserRole } from "@/types/common";
import type {
  DriverApprovalStatus,
  DriverAvailabilityStatus,
  DriverOnboardingStatus,
  DriverPayoutRead,
  VehicleType,
  VehicleVerificationStatus,
} from "@/types/driver";

export interface AdminStatusResponse {
  status: string;
  user_id: string;
  role: UserRole;
}

export interface AdminReasonRequest {
  reason: string;
}

export interface AdminOptionalReasonRequest {
  reason?: string | null;
}

export interface AdminDriverVehicleSummary {
  id: string;
  make: string;
  model: string;
  year: number;
  color: string;
  vehicle_type: VehicleType;
  registration_number: string;
  vin: string | null;
  seating_capacity: number;
  is_primary: boolean;
  is_active: boolean;
  verification_status: VehicleVerificationStatus;
  rejection_reason: string | null;
  suspension_reason: string | null;
  reviewed_at: string | null;
  is_eligible_for_dispatch: boolean;
  created_at: string;
  updated_at: string;
}

export interface AdminDriverSummary {
  id: string;
  user_id: string;
  email: string;
  user_is_active: boolean;
  full_name: string | null;
  phone_number: string | null;
  city: string | null;
  service_area: string | null;
  license_country: string | null;
  license_expiry_date: string | null;
  onboarding_status: DriverOnboardingStatus;
  approval_status: DriverApprovalStatus;
  availability_status: DriverAvailabilityStatus;
  submitted_at: string | null;
  reviewed_at: string | null;
  reviewed_by_admin_id: string | null;
  rejection_reason: string | null;
  suspension_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdminDriverDetail extends AdminDriverSummary {
  license_number: string | null;
  license_state: string | null;
  vehicles: AdminDriverVehicleSummary[];
}

export interface AdminDriverListResponse {
  items: AdminDriverSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminVehicleDriverSummary {
  driver_profile_id: string;
  user_id: string;
  email: string;
  user_is_active: boolean;
  full_name: string | null;
  city: string | null;
  onboarding_status: DriverOnboardingStatus;
  approval_status: DriverApprovalStatus;
  availability_status: DriverAvailabilityStatus;
}

export interface AdminVehicleSummary {
  id: string;
  driver_profile_id: string;
  make: string;
  model: string;
  year: number;
  color: string;
  vehicle_type: VehicleType;
  registration_number: string;
  vin: string | null;
  seating_capacity: number;
  is_primary: boolean;
  is_active: boolean;
  verification_status: VehicleVerificationStatus;
  rejection_reason: string | null;
  suspension_reason: string | null;
  reviewed_at: string | null;
  reviewed_by_admin_id: string | null;
  is_eligible_for_dispatch: boolean;
  created_at: string;
  updated_at: string;
}

export interface AdminVehicleDetail extends AdminVehicleSummary {
  driver: AdminVehicleDriverSummary;
}

export interface AdminVehicleListResponse {
  items: AdminVehicleSummary[];
  total: number;
  limit: number;
  offset: number;
}

export type AdminAuditTargetType = "driver_profile" | "vehicle";

export type AdminAuditAction =
  | "driver_approved"
  | "driver_rejected"
  | "driver_suspended"
  | "driver_reinstated"
  | "vehicle_verified"
  | "vehicle_rejected"
  | "vehicle_suspended"
  | "vehicle_reinstated";

export interface AdminAuditLogRead {
  id: string;
  admin_user_id: string | null;
  target_type: AdminAuditTargetType;
  target_user_id: string | null;
  target_driver_profile_id: string | null;
  target_vehicle_id: string | null;
  action: AdminAuditAction;
  previous_status: string;
  new_status: string;
  reason: string | null;
  audit_metadata: Record<string, unknown> | null;
  created_at: string;
}

export interface AdminAuditLogListResponse {
  items: AdminAuditLogRead[];
  total: number;
  limit: number;
  offset: number;
}

export interface AdminDeliverySummaryStats {
  lookback_hours: number;
  total: number;
  by_status: Record<string, number>;
  by_channel: Record<string, number>;
  by_category: Record<string, number>;
}

export type ReconciliationRunType = "scheduled" | "manual";
export type ReconciliationRunStatus =
  | "running"
  | "completed"
  | "completed_with_errors"
  | "failed";

export interface FinancialReconciliationRunRead {
  id: string;
  run_type: ReconciliationRunType;
  status: ReconciliationRunStatus;
  triggered_by_user_id: string | null;
  lookback_hours: number;
  batch_size: number;
  started_at: string;
  completed_at: string | null;
  summary_counts: Record<string, number> | null;
  error_description: string | null;
  created_at: string;
}

export type DiscrepancySeverity = "low" | "medium" | "high" | "critical";
export type DiscrepancyStatus = "open" | "resolved" | "dismissed";

export interface FinancialDiscrepancyRead {
  id: string;
  discrepancy_code: string;
  severity: DiscrepancySeverity;
  status: DiscrepancyStatus;
  entity_type: string;
  entity_id: string;
  dedupe_key: string;
  occurrence_count: number;
  first_detected_run_id: string;
  last_detected_run_id: string;
  expected_amount_paise: number | null;
  actual_amount_paise: number | null;
  currency: string | null;
  details_sanitized: Record<string, unknown>;
  resolved_by_user_id: string | null;
  resolution_action: string | null;
  resolution_reason: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}

export type AdminPayoutRead = DriverPayoutRead;

export interface PayoutReconcileResultRead {
  payout: DriverPayoutRead;
  outcome:
    | "paid"
    | "processing"
    | "failed"
    | "reversed"
    | "pending"
    | "uncertain"
    | "conflicting"
    | "manual_review"
    | "already_terminal";
  detail: string | null;
}

export interface ReconciliationRunCreateRequest {
  dry_run?: boolean;
  lookback_hours?: number | null;
  batch_size?: number | null;
  grace_seconds?: number | null;
}

export interface DetectedFindingRead {
  discrepancy_code: string;
  severity: DiscrepancySeverity;
  entity_type: string;
  entity_id: string;
  dedupe_key: string;
  expected_amount_paise: number | null;
  actual_amount_paise: number | null;
  currency: string | null;
  details_sanitized: Record<string, unknown>;
}

export interface ReconciliationRunExecuteResponse {
  run_id: string | null;
  run_type: ReconciliationRunType;
  dry_run: boolean;
  status: ReconciliationRunStatus;
  lookback_hours: number;
  batch_size: number;
  summary_counts: Record<string, number>;
  findings: DetectedFindingRead[];
}

export interface FinancialReconciliationRunFindingRead {
  id: string;
  run_id: string;
  discrepancy_id: string;
  observed_at: string;
  details_snapshot: Record<string, unknown>;
}

export interface FinancialReconciliationRunDetailRead
  extends FinancialReconciliationRunRead {
  findings: FinancialReconciliationRunFindingRead[];
}

export interface FinancialDiscrepancyDetailRead
  extends FinancialDiscrepancyRead {
  observations: FinancialReconciliationRunFindingRead[];
}

export type DiscrepancyResolveAction =
  | "repair_missing_earning"
  | "repair_missing_reversal"
  | "confirm_resolved"
  | "dismiss";

export interface DiscrepancyResolveRequest {
  action: DiscrepancyResolveAction;
  reason: string;
}

export interface FinancialAuditLogRead {
  id: string;
  admin_user_id: string;
  action: string;
  entity_type: string;
  entity_id: string;
  discrepancy_id: string | null;
  reason: string;
  before_state: Record<string, unknown> | null;
  after_state: Record<string, unknown> | null;
  created_at: string;
}

export interface AdminDeliveryAttemptRead {
  id: string;
  delivery_id: string;
  notification_id: string;
  notification_category: string;
  attempt_number: number;
  event_type: string;
  provider_name: string;
  provider_message_id: string | null;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
}

export interface AdminDeliverySummaryRead {
  id: string;
  notification_id: string;
  recipient_user_id: string;
  category: string;
  channel: string;
  status: string;
  attempt_count: number;
  max_attempts: number;
  next_retry_at: string | null;
  provider_name: string | null;
  provider_message_id: string | null;
  last_error: string | null;
  sent_at: string | null;
  is_leased: boolean;
  lease_expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdminDeliveryPage {
  total: number;
  limit: number;
  offset: number;
  items: AdminDeliverySummaryRead[];
}

export interface AdminDeliveryDetailRead extends AdminDeliverySummaryRead {
  attempts: AdminDeliveryAttemptRead[];
}

export interface AdminDeliveryAttemptPage {
  total: number;
  limit: number;
  offset: number;
  items: AdminDeliveryAttemptRead[];
}

export interface AdminDeliveryRetryRequest {
  reason: string;
  allow_dead_letter_override?: boolean;
}

export type AdminUncertainResolution =
  | "confirmed_delivered"
  | "confirmed_not_delivered"
  | "unable_to_determine";

export interface AdminUncertainResolveRequest {
  resolution: AdminUncertainResolution;
  reason: string;
  provider_message_id?: string | null;
}

export interface AdminDeliveryActionResponse {
  delivery_id: string;
  previous_status: string;
  new_status: string;
  attempt_count: number;
  max_attempts: number;
  next_retry_at: string | null;
  idempotent_replay: boolean;
  audit_log_id: string;
}

export interface AdminDispatchRead {
  id: string;
  ride_request_id: string;
  driver_profile_id: string | null;
  status: string;
  candidate_distance: number | null;
  assigned_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdminTripRead {
  id: string;
  ride_request_id: string;
  dispatch_id: string;
  passenger_id: string;
  driver_profile_id: string;
  status: string;
  accepted_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdminTripFareRead {
  id: string;
  trip_id: string;
  ride_type: string;
  currency: string;
  actual_distance_meters: number;
  actual_duration_seconds: number;
  base_fare_paise: number;
  distance_fare_paise: number;
  time_fare_paise: number;
  platform_fee_paise: number;
  total_amount_paise: number;
  surge_multiplier: string;
  finalized_at: string;
}

export interface AdminPaymentRead {
  id: string;
  trip_id: string;
  passenger_id: string;
  settled_by_user_id: string | null;
  method: string;
  provider: string;
  status: string;
  currency: string;
  amount_paise: number;
  captured_amount_paise: number;
  refunded_amount_paise: number;
  gateway_order_id: string | null;
  gateway_payment_id: string | null;
  paid_at: string | null;
  failed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AdminRefundRead {
  id: string;
  payment_id: string;
  trip_id: string;
  passenger_id: string;
  initiated_by_user_id: string;
  settled_by_user_id: string | null;
  settlement_reference: string | null;
  method: string;
  provider: string;
  status: string;
  amount_paise: number;
  currency: string;
  reason: string;
  gateway_refund_id: string | null;
  manual_review_required: boolean;
  processed_at: string | null;
  failed_at: string | null;
  created_at: string;
  updated_at: string;
}
