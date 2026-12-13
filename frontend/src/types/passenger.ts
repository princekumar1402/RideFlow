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
