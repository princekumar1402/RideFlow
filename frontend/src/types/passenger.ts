export type {
  PassengerProfileRead,
  PassengerProfileUpsert,
  UserRead,
} from "@/types/auth";

export interface PassengerProfileUpdate {
  full_name?: string;
  phone_number?: string | null;
  emergency_contact_name?: string | null;
  emergency_contact_phone?: string | null;
  default_pickup_notes?: string | null;
}

export interface AccountDeactivateRequest {
  confirm: true;
}

export interface AccountDeactivateResponse {
  message: string;
}

export interface UnreadCountResponse {
  unread_count: number;
}

export type RideType = "standard" | "premium" | "xl";

export type RideRequestStatus =
  | "requested"
  | "completed"
  | "cancelled"
  | "expired";

export type DispatchStatus =
  | "searching"
  | "matched"
  | "completed"
  | "no_drivers_found"
  | "cancelled"
  | "expired";

export interface RideRequestCreate {
  pickup_address: string;
  pickup_latitude: number;
  pickup_longitude: number;
  dropoff_address: string;
  dropoff_latitude: number;
  dropoff_longitude: number;
  ride_type: RideType;
  passenger_count: number;
}

export interface RideCancelRequest {
  cancellation_reason?: string | null;
}

export interface RideRequestRead {
  id: string;
  passenger_id: string;
  pickup_address: string;
  pickup_latitude: number;
  pickup_longitude: number;
  dropoff_address: string;
  dropoff_latitude: number;
  dropoff_longitude: number;
  ride_type: RideType;
  passenger_count: number;
  status: RideRequestStatus;
  requested_at: string;
  expires_at: string;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  expired_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface RideRequestListResponse {
  items: RideRequestRead[];
  total: number;
  limit: number;
  offset: number;
}

export interface FareEstimateRequest {
  pickup_latitude: number;
  pickup_longitude: number;
  dropoff_latitude: number;
  dropoff_longitude: number;
  ride_type: RideType;
}

export interface FareQuoteRead {
  id: string;
  passenger_id: string;
  ride_request_id: string | null;
  ride_type: RideType;
  currency: string;
  distance_source: string;
  estimated_distance_meters: number;
  estimated_duration_seconds: number;
  base_fare_paise: number;
  distance_fare_paise: number;
  time_fare_paise: number;
  platform_fee_paise: number;
  total_amount_paise: number;
  surge_multiplier: string;
  expires_at: string;
  created_at: string;
}

export interface DispatchCreateRequest {
  search_radius_meters?: number | null;
  max_candidates?: number | null;
}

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
  created_at: string;
  updated_at: string;
}

export type TripStatus =
  | "created"
  | "accepted"
  | "in_progress"
  | "completed"
  | "cancelled";

export interface TripCancelRequest {
  cancellation_reason?: string | null;
}

export interface TripRead {
  id: string;
  ride_request_id: string;
  dispatch_id: string;
  passenger_id: string;
  driver_profile_id: string;
  status: TripStatus;
  accepted_at: string | null;
  started_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  cancellation_reason: string | null;
  created_at: string;
  updated_at: string;
}

export type WsTicketPurpose =
  | "driver_location"
  | "trip_tracking"
  | "user_notifications";

export interface WsTicketRequest {
  purpose: WsTicketPurpose;
  trip_id?: string | null;
}

export interface WsTicketResponse {
  ticket: string;
  expires_in: number;
  purpose: WsTicketPurpose;
  trip_id: string | null;
}

export type LocationFreshness = "live" | "stale" | "unavailable";
export type LocationSource = "redis" | "postgres_fallback" | "none";

export interface TripDriverLocationRead {
  trip_id: string;
  driver_profile_id: string;
  latitude: number | null;
  longitude: number | null;
  accuracy_meters: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  recorded_at: string | null;
  updated_at: string | null;
  freshness_status: LocationFreshness;
  source: LocationSource;
  realtime_available: boolean;
}

export type TripTrackingWsFrame =
  | ({ type: "snapshot" } & TripDriverLocationRead)
  | {
      type: "location_update";
      trip_id: string;
      driver_profile_id: string;
      latitude: number;
      longitude: number;
      accuracy_meters: number | null;
      speed_mps: number | null;
      heading_deg: number | null;
      recorded_at: string;
      updated_at: string;
      freshness_status: "live";
    }
  | {
      type: "trip_status";
      trip_id: string;
      status: TripStatus;
      reason?: string;
    }
  | { type: "heartbeat" }
  | { type: "pong" }
  | {
      type: "status";
      freshness?: LocationFreshness;
      realtime_available?: boolean;
    };

export type WsConnectionStatus =
  | "idle"
  | "connecting"
  | "connected"
  | "reconnecting"
  | "fallback_polling"
  | "disconnected"
  | "terminal";

export interface TripLocationHistoryItem {
  id: string;
  trip_id: string;
  driver_profile_id: string | null;
  latitude: number;
  longitude: number;
  accuracy_meters: number | null;
  speed_mps: number | null;
  heading_deg: number | null;
  recorded_at: string;
  created_at: string;
}

export interface TripLocationHistoryPage {
  trip_id: string;
  total: number;
  limit: number;
  offset: number;
  items: TripLocationHistoryItem[];
}

export interface TripFareRead {
  id: string;
  trip_id: string;
  fare_quote_id: string | null;
  ride_type: RideType;
  currency: string;
  distance_source: string;
  waypoint_count: number;
  actual_distance_meters: number;
  actual_duration_seconds: number;
  base_fare_paise: number;
  distance_fare_paise: number;
  time_fare_paise: number;
  platform_fee_paise: number;
  cancellation_fee_paise: number;
  total_amount_paise: number;
  surge_multiplier: string;
  pricing_snapshot: Record<string, unknown>;
  finalized_at: string;
  created_at: string;
}

export type PaymentMethod = "online_gateway" | "cash";
export type PaymentProvider = "razorpay" | "fake" | "cash";
export type PaymentStatus =
  | "pending"
  | "authorized"
  | "captured"
  | "failed"
  | "cancelled"
  | "partially_refunded"
  | "refunded";

export interface PaymentRead {
  id: string;
  trip_id: string;
  passenger_id: string;
  settled_by_user_id: string | null;
  method: PaymentMethod;
  provider: PaymentProvider;
  status: PaymentStatus;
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

export interface PaymentInitiateResponse {
  payment: PaymentRead;
  checkout_order_id: string | null;
  checkout_key_id: string | null;
}

export type RefundStatus =
  | "pending"
  | "processing"
  | "succeeded"
  | "failed"
  | "cancelled";

export interface RefundRead {
  id: string;
  payment_id: string;
  trip_id: string;
  passenger_id: string;
  initiated_by_user_id: string;
  settled_by_user_id: string | null;
  settlement_reference: string | null;
  method: PaymentMethod;
  provider: PaymentProvider;
  status: RefundStatus;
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

export type CancellationSettlementStatus =
  | "not_applicable"
  | "pending"
  | "settled"
  | "waived";

export interface CancellationChargeRead {
  id: string;
  trip_id: string;
  passenger_id: string;
  cancelled_by_user_id: string;
  cancelled_by_role: "passenger" | "driver" | "admin";
  trip_status_at_cancel: TripStatus;
  ride_type: RideType;
  fee_paise: number;
  currency: string;
  grace_period_applied: boolean;
  policy_snapshot: Record<string, unknown>;
  settlement_status: CancellationSettlementStatus;
  payment_id: string | null;
  created_at: string;
  updated_at: string;
}

export type NotificationCategory =
  | "trip"
  | "dispatch"
  | "payment"
  | "payout"
  | "admin_alert";

export type NotificationChannel = "in_app" | "email";

export type NotificationPriority = "low" | "normal" | "high" | "critical";

export interface NotificationRead {
  id: string;
  recipient_user_id: string;
  recipient_role: "passenger" | "driver" | "admin";
  event_type: string;
  category: NotificationCategory;
  priority: NotificationPriority;
  is_mandatory: boolean;
  title: string;
  body: string;
  data: Record<string, unknown>;
  source_entity_type: string | null;
  source_entity_id: string | null;
  read_at: string | null;
  archived_at: string | null;
  expires_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface NotificationPage {
  total: number;
  unread_count: number;
  limit: number;
  offset: number;
  items: NotificationRead[];
}

export interface MarkAllReadResponse {
  updated_count: number;
}

export interface NotificationEffectivePreferenceRead {
  category: NotificationCategory;
  channel: NotificationChannel;
  enabled: boolean;
  is_locked: boolean;
  is_default: boolean;
}

export interface NotificationPreferenceRead {
  id: string;
  user_id: string;
  category: NotificationCategory;
  channel: NotificationChannel;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface NotificationPreferenceUpdateItem {
  category: NotificationCategory;
  channel: NotificationChannel;
  enabled: boolean;
}

export interface NotificationPreferencesUpdateRequest {
  preferences: NotificationPreferenceUpdateItem[];
}

export type NotificationWsFrame =
  | {
      version?: string;
      type: "notification_snapshot";
      unread_count: number;
      items: NotificationRead[];
    }
  | {
      version?: string;
      type: "notification";
      notification_id: string;
      event_type: string;
      category: NotificationCategory;
      priority: NotificationPriority;
      title: string;
      body: string;
      data: Record<string, unknown>;
      created_at: string;
    }
  | { type: "heartbeat" }
  | { type: "pong" }
  | { type: "status"; realtime_available?: boolean };
