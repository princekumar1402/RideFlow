export type DriverOnboardingStatus = "incomplete" | "submitted" | "completed";
export type DriverApprovalStatus = "pending" | "approved" | "rejected" | "suspended";
export type DriverAvailabilityStatus = "offline" | "online" | "on_trip";

export type VehicleType = "sedan" | "hatchback" | "suv" | "van";
export type VehicleVerificationStatus = "pending" | "verified" | "rejected" | "suspended";

export interface DriverAccessResponse {
  status: string;
  user_id: string;
  role: "driver";
}

export interface DriverProfileRead {
  id: string;
  user_id: string;
  full_name: string | null;
  phone_number: string | null;
  license_number: string | null;
  license_state: string | null;
  license_country: string | null;
  license_expiry_date: string | null;
  city: string | null;
  service_area: string | null;
  onboarding_status: DriverOnboardingStatus;
  approval_status: DriverApprovalStatus;
  availability_status: DriverAvailabilityStatus;
  submitted_at: string | null;
  rejection_reason: string | null;
  suspension_reason: string | null;
  reviewed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DriverProfileCreate {
  full_name?: string | null;
  phone_number?: string | null;
  license_number?: string | null;
  license_state?: string | null;
  license_country?: string | null;
  license_expiry_date?: string | null;
  city?: string | null;
  service_area?: string | null;
}

export interface DriverProfileUpdate {
  full_name?: string;
  phone_number?: string;
  license_number?: string;
  license_state?: string | null;
  license_country?: string;
  license_expiry_date?: string;
  city?: string;
  service_area?: string | null;
}

export interface DriverAvailabilityRead {
  availability_status: DriverAvailabilityStatus;
  approval_status: DriverApprovalStatus;
  onboarding_status: DriverOnboardingStatus;
  can_go_online: boolean;
  blockers: string[];
}

export interface DriverAvailabilityUpdate {
  availability_status: "online" | "offline";
}

export interface DriverLocationUpdate {
  latitude: number;
  longitude: number;
  accuracy_meters?: number | null;
  speed_mps?: number | null;
  heading_deg?: number | null;
  recorded_at?: string | null;
}

export interface DriverLocationRead {
  driver_profile_id: string;
  latitude: number;
  longitude: number;
  accuracy_meters: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  recorded_at: string | null;
  updated_at: string;
  redis_synced: boolean;
  live_broadcast_sent: boolean;
}

export type DriverLocationWsStatus =
  | "disconnected"
  | "connecting"
  | "connected"
  | "reconnecting"
  | "fallback_polling"
  | "error";

export type DriverLocationWsFrame =
  | { type: "connected"; driver_profile_id: string }
  | {
      type: "ack";
      recorded_at?: string | null;
      redis_synced?: boolean;
      db_synced?: boolean;
    }
  | { type: "heartbeat" }
  | { type: "pong" }
  | { type: "error"; code: string; detail: unknown };

export type GeolocationPermissionStatus =
  | "prompt"
  | "granted"
  | "denied"
  | "unsupported";

export interface GeolocationReading {
  latitude: number;
  longitude: number;
  accuracy_meters: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  recorded_at: string;
  timestamp_ms: number;
}

export type DispatchStatus =
  | "searching"
  | "matched"
  | "no_drivers_found"
  | "cancelled"
  | "expired"
  | "completed";

export interface DispatchRead {
  id: string;
  ride_request_id: string;
  driver_profile_id: string | null;
  status: DispatchStatus;
  candidate_distance: number | null;
  assigned_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  notes: string | null;
  offer_expires_at?: string | null;
  attempt_count?: number | null;
  pickup_address?: string | null;
  pickup_latitude?: number | null;
  pickup_longitude?: number | null;
  dropoff_address?: string | null;
  dropoff_latitude?: number | null;
  dropoff_longitude?: number | null;
  ride_type?: string | null;
  passenger_count?: number | null;
  passenger_name?: string | null;
  estimated_fare_paise?: number | null;
  estimated_distance_meters?: number | null;
  created_at: string;
  updated_at: string;
}

export interface DriverOfferListResponse {
  items: DispatchRead[];
  total: number;
}

export interface DispatchDeclineRequest {
  reason?: string | null;
}

export interface DispatchDeclineResponse {
  dispatch_id: string;
  ride_request_id: string;
  outcome: "declined";
  reassignment_status: "reassigned" | "no_drivers_found" | "expired";
}

export type DriverTripStatus =
  | "created"
  | "accepted"
  | "in_progress"
  | "completed"
  | "cancelled";

export interface DriverTripRead {
  id: string;
  ride_request_id: string;
  dispatch_id: string;
  passenger_id: string;
  driver_profile_id: string;
  status: DriverTripStatus;
  accepted_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  pickup_address?: string | null;
  pickup_latitude?: number | null;
  pickup_longitude?: number | null;
  dropoff_address?: string | null;
  dropoff_latitude?: number | null;
  dropoff_longitude?: number | null;
  ride_type?: string | null;
  passenger_count?: number | null;
  driver_name?: string | null;
  vehicle_make?: string | null;
  vehicle_model?: string | null;
  vehicle_color?: string | null;
  vehicle_license_plate?: string | null;
  vehicle_type?: string | null;
  passenger_name?: string | null;
  estimated_fare_paise?: number | null;
  final_fare_paise?: number | null;
  created_at: string;
  updated_at: string;
}

export interface DriverTripListResponse {
  items: DriverTripRead[];
  total: number;
  limit: number;
  offset: number;
}

export type LedgerEntryType =
  | "trip_earning_credit"
  | "cash_commission_debit"
  | "refund_reversal_debit"
  | "cash_refund_credit"
  | "cancellation_share_credit"
  | "payout_reserve_debit"
  | "payout_release_credit"
  | "admin_adjustment";

export interface DriverEarningsSummaryRead {
  driver_profile_id: string;
  currency: string;
  lifetime_earned_paise: number;
  pending_earnings_paise: number;
  available_balance_paise: number;
  reserved_payout_paise: number;
  settled_payout_paise: number;
  deficit_paise: number;
}

export interface DriverLedgerEntryRead {
  id: string;
  driver_profile_id: string;
  entry_type: LedgerEntryType;
  amount_paise: number;
  currency: string;
  trip_id: string | null;
  payment_id: string | null;
  refund_id: string | null;
  payout_id: string | null;
  created_by_user_id: string | null;
  description: string;
  calculation_snapshot: Record<string, unknown> | null;
  created_at: string;
}

export type PayoutMethodType = "bank_account" | "upi";
export type PayoutMethodVerificationStatus = "pending" | "verified" | "rejected";
export type PayoutProvider = "fake" | "bank_transfer";
export type PayoutStatus =
  | "pending"
  | "approved"
  | "processing"
  | "paid"
  | "failed"
  | "reversed"
  | "cancelled";

export interface PayoutMethodCreateRequest {
  method_type: PayoutMethodType;
  masked_account: string;
  account_holder_name: string;
  is_primary?: boolean;
}

export interface DriverPayoutMethodRead {
  id: string;
  driver_profile_id: string;
  method_type: PayoutMethodType;
  provider: PayoutProvider;
  masked_account: string;
  account_holder_name: string;
  verification_status: PayoutMethodVerificationStatus;
  is_primary: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
}

export interface PayoutCreateRequest {
  amount_paise: number;
  payout_method_id?: string | null;
}

export interface PayoutCancelRequest {
  reason?: string;
}

export interface DriverPayoutRead {
  id: string;
  driver_profile_id: string;
  payout_method_id: string;
  initiated_by_user_id: string;
  approved_by_user_id: string | null;
  provider: PayoutProvider;
  status: PayoutStatus;
  amount_paise: number;
  currency: string;
  gateway_payout_id: string | null;
  manual_review_required: boolean;
  approved_at: string | null;
  paid_at: string | null;
  failed_at: string | null;
  reversed_at: string | null;
  failure_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface VehicleRead {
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
  is_eligible_for_dispatch: boolean;
  created_at: string;
  updated_at: string;
}

export interface VehicleListResponse {
  items: VehicleRead[];
  total: number;
  primary_vehicle_id: string | null;
}

export interface VehicleCreate {
  make: string;
  model: string;
  year: number;
  color: string;
  vehicle_type: VehicleType;
  registration_number: string;
  seating_capacity: number;
  vin?: string | null;
}

export interface VehicleUpdate {
  make?: string;
  model?: string;
  year?: number;
  color?: string;
  vehicle_type?: VehicleType;
  registration_number?: string;
  seating_capacity?: number;
  vin?: string | null;
}


export type EarningsAnalyticsGranularity = "daily" | "weekly" | "monthly";

export interface DriverEarningsPeriodItem {
  period_start: string;
  period_end: string;
  total_earnings_paise: number;
  gross_credits_paise: number;
  deductions_and_reversals_paise: number;
  completed_trips: number;
  online_seconds: number;
  online_hours: number;
  earnings_per_online_hour_paise: number | null;
}

export interface DriverEarningsAnalyticsRead {
  timezone: string;
  currency: string;
  granularity: EarningsAnalyticsGranularity;
  date_from: string;
  date_to: string;
  total_earnings_paise: number;
  gross_credits_paise: number;
  deductions_and_reversals_paise: number;
  total_completed_trips: number;
  total_online_seconds: number;
  total_online_hours: number;
  earnings_per_online_hour_paise: number | null;
  currently_online: boolean;
  active_session_started_at: string | null;
  periods: DriverEarningsPeriodItem[];
}

export interface DriverRideEarningRead {
  trip_id: string;
  completed_at: string;
  currency: string;
  gross_fare_paise: number;
  platform_fee_paise: number;
  commission_bps: number | null;
  commission_paise: number | null;
  original_net_earning_paise: number;
  adjustments_paise: number;
  net_driver_earning_paise: number;
  payment_method: "online_gateway" | "cash" | null;
  payment_status: string | null;
  has_adjustments: boolean;
}
