import type { UserRole } from "@/types/common";

export type RegistrableRole = "passenger" | "driver";

export interface UserRegisterRequest {
  email: string;
  password: string;
  role: RegistrableRole;
}

export interface UserLoginRequest {
  email: string;
  password: string;
}

export interface TokenPairResponse {
  access_token: string;
  refresh_token: string;
  token_type: "bearer";
  expires_in: number;
}

export interface RefreshTokenRequest {
  refresh_token: string;
}

export interface LogoutRequest {
  refresh_token: string;
}

export interface LogoutResponse {
  message: string;
}

export interface UserRead {
  id: string;
  email: string;
  full_name?: string | null;
  role: UserRole;
  is_active: boolean;
  email_verified_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface UserSelfUpdateRequest {
  full_name: string | null;
}

export interface ForgotPasswordRequest {
  email: string;
}

export interface ForgotPasswordResponse {
  message: string;
}

export interface ResetPasswordRequest {
  token: string;
  new_password: string;
}

export interface PasswordResetResponse {
  message: string;
}

export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
}

export interface PasswordChangeResponse {
  message: string;
  sessions_revoked: number;
}

export interface VerifyEmailRequest {
  token: string;
}

export interface VerifyEmailResponse {
  message: string;
  email_verified_at: string;
}

export interface ResendVerificationRequest {
  email: string;
}

export interface ResendVerificationResponse {
  message: string;
}

export interface PassengerProfileUpsert {
  full_name: string;
  phone_number?: string | null;
  emergency_contact_name?: string | null;
  emergency_contact_phone?: string | null;
  default_pickup_notes?: string | null;
}

export interface PassengerProfileRead {
  id: string;
  user_id: string;
  full_name: string;
  phone_number: string | null;
  emergency_contact_name: string | null;
  emergency_contact_phone: string | null;
  default_pickup_notes: string | null;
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

export interface DriverProfileRead {
  id: string;
  user_id: string;
  full_name: string | null;
  phone_number: string | null;
}

export interface AdminStatusResponse {
  status: string;
  user_id: string;
  role: UserRole;
}

export type AuthStatus = "loading" | "authenticated" | "unauthenticated";

export interface ProfileBootstrapPending {
  role: RegistrableRole;
  fullName: string;
  phoneNumber: string;
  errorMessage: string;
}
