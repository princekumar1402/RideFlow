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

export type AdminAuditTargetType = "driver_profile" | "vehicle" | "passenger_user";

export type AdminAuditAction =
  | "driver_approved"
  | "driver_rejected"
  | "driver_suspended"
  | "driver_reinstated"
  | "vehicle_verified"
  | "vehicle_rejected"
  | "vehicle_suspended"
  | "vehicle_reinstated"
  | "passenger_suspended"
  | "passenger_activated";

export interface AdminPassengerSummary {
  user_id: string;
  email: string;
  user_full_name: string | null;
  is_active: boolean;
  email_verified_at: string | null;
  has_profile: boolean;
  passenger_profile_id: string | null;
  profile_full_name: string | null;
  phone_number: string | null;
  ride_count: number;
  created_at: string;
  updated_at: string;
}

export interface AdminPassengerDetail extends AdminPassengerSummary {
  completed_trips_count: number;
  active_ride_id: string | null;
}

export interface AdminPassengerListResponse {
  items: AdminPassengerSummary[];
  total: number;
  limit: number;
  offset: number;
}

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

export interface AdminRideSummary {
  id: string;
  passenger_id: string;
  passenger_display_name: string | null;
  pickup_address: string;
  dropoff_address: string;
  ride_type: string;
  passenger_count: number;
  status: string;
  requested_at: string;
  expires_at: string;
  created_at: string;
  trip_id: string | null;
  dispatch_id: string | null;
}

export interface AdminTripSummary {
  id: string;
  ride_request_id: string;
  dispatch_id: string;
  passenger_id: string;
  driver_profile_id: string;
  passenger_display_name: string | null;
  driver_display_name: string | null;
  pickup_address: string | null;
  dropoff_address: string | null;
  status: string;
  total_amount_paise: number | null;
  accepted_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  created_at: string;
}

export interface AdminAnalyticsSummaryResponse {
  lookback_hours: number;
  generated_at: string;
  passengers: {
    total_passengers: number;
    active_passengers: number;
    suspended_passengers: number;
  };
  drivers: {
    total_drivers: number;
    pending_drivers: number;
    approved_drivers: number;
    rejected_drivers: number;
    suspended_drivers: number;
    online_drivers: number;
    on_trip_drivers: number;
    offline_drivers: number;
  };
  vehicles: {
    total_vehicles: number;
    pending_vehicles: number;
    verified_vehicles: number;
    rejected_vehicles: number;
    suspended_vehicles: number;
    active_vehicles: number;
  };
  rides: {
    total_rides: number;
    requested_rides: number;
    completed_rides: number;
    cancelled_rides: number;
    expired_rides: number;
    window_rides: number;
  };
  trips: {
    total_trips: number;
    created_trips: number;
    accepted_trips: number;
    in_progress_trips: number;
    completed_trips: number;
    cancelled_trips: number;
    window_trips: number;
    window_completed_trips: number;
  };
  dispatches: {
    total_dispatches: number;
    searching_dispatches: number;
    matched_dispatches: number;
    completed_dispatches: number;
    no_drivers_found_dispatches: number;
    cancelled_dispatches: number;
    expired_dispatches: number;
  };
  payments: {
    total_payments: number;
    captured_payments: number;
    failed_payments: number;
    total_captured_paise: number;
    window_captured_paise: number;
  };
  refunds: {
    total_refunds: number;
    succeeded_refunds: number;
    pending_refunds: number;
    failed_refunds: number;
    total_refunded_paise: number;
  };
  payouts: {
    total_payouts: number;
    pending_payouts: number;
    paid_payouts: number;
    failed_payouts: number;
    pending_payout_paise: number;
    paid_payout_paise: number;
  };
  reconciliation: {
    open_discrepancies: number;
  };
}

export interface AdminDispatchSummary {
  id: string;
  ride_request_id: string;
  driver_profile_id: string | null;
  driver_display_name: string | null;
  status: string;
  candidate_distance: number | null;
  attempt_count: number;
  latest_attempt_number: number | null;
  assigned_at: string | null;
  offer_expires_at: string | null;
  cancelled_at: string | null;
  created_at: string;
}

export interface AdminAnalyticsSummaryResponse {
  lookback_hours: number;
  generated_at: string;
  passengers: {
    total_passengers: number;
    active_passengers: number;
    suspended_passengers: number;
  };
  drivers: {
    total_drivers: number;
    pending_drivers: number;
    approved_drivers: number;
    rejected_drivers: number;
    suspended_drivers: number;
    online_drivers: number;
    on_trip_drivers: number;
    offline_drivers: number;
  };
  vehicles: {
    total_vehicles: number;
    pending_vehicles: number;
    verified_vehicles: number;
    rejected_vehicles: number;
    suspended_vehicles: number;
    active_vehicles: number;
  };
  rides: {
    total_rides: number;
    requested_rides: number;
    completed_rides: number;
    cancelled_rides: number;
    expired_rides: number;
    window_rides: number;
  };
  trips: {
    total_trips: number;
    created_trips: number;
    accepted_trips: number;
    in_progress_trips: number;
    completed_trips: number;
    cancelled_trips: number;
    window_trips: number;
    window_completed_trips: number;
  };
  dispatches: {
    total_dispatches: number;
    searching_dispatches: number;
    matched_dispatches: number;
    completed_dispatches: number;
    no_drivers_found_dispatches: number;
    cancelled_dispatches: number;
    expired_dispatches: number;
  };
  payments: {
    total_payments: number;
    captured_payments: number;
    failed_payments: number;
    total_captured_paise: number;
    window_captured_paise: number;
  };
  refunds: {
    total_refunds: number;
    succeeded_refunds: number;
    pending_refunds: number;
    failed_refunds: number;
    total_refunded_paise: number;
  };
  payouts: {
    total_payouts: number;
    pending_payouts: number;
    paid_payouts: number;
    failed_payouts: number;
    pending_payout_paise: number;
    paid_payout_paise: number;
  };
  reconciliation: {
    open_discrepancies: number;
  };
}


export type SettlementBatchStatus =
  | "created"
  | "processing"
  | "completed"
  | "partially_failed"
  | "failed";

export type SettlementBatchItemStatus =
  | "pending"
  | "processing"
  | "paid"
  | "failed"
  | "skipped";

export interface SettlementBatchCreateRequest {
  payout_ids?: string[];
  driver_profile_ids?: string[];
  limit?: number;
  notes?: string;
}

export interface SettlementBatchItemRead {
  id: string;
  batch_id: string;
  payout_id: string;
  driver_profile_id: string;
  amount_paise: number;
  item_status: SettlementBatchItemStatus;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface SettlementBatchRead {
  id: string;
  batch_reference: string;
  idempotency_key: string;
  provider: "fake" | "bank_transfer";
  status: SettlementBatchStatus;
  total_payouts_count: number;
  succeeded_count: number;
  failed_count: number;
  total_amount_paise: number;
  currency: string;
  created_by_user_id: string;
  started_at: string | null;
  completed_at: string | null;
  notes: string | null;
  created_at: string;
  updated_at: string;
}

export interface SettlementBatchDetailRead extends SettlementBatchRead {
  items: SettlementBatchItemRead[];
}
