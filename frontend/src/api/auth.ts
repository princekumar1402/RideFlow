import { apiClient } from "@/api/client";
import type {
  AdminStatusResponse,
  ChangePasswordRequest,
  DriverProfileCreate,
  DriverProfileRead,
  ForgotPasswordRequest,
  ForgotPasswordResponse,
  LogoutRequest,
  LogoutResponse,
  PassengerProfileRead,
  PassengerProfileUpsert,
  PasswordChangeResponse,
  PasswordResetResponse,
  RefreshTokenRequest,
  ResendVerificationRequest,
  ResendVerificationResponse,
  ResetPasswordRequest,
  TokenPairResponse,
  UserLoginRequest,
  UserRead,
  UserRegisterRequest,
  UserSelfUpdateRequest,
  VerifyEmailRequest,
  VerifyEmailResponse,
} from "@/types/auth";

export async function registerApi(
  payload: UserRegisterRequest
): Promise<UserRead> {
  const response = await apiClient.post<UserRead>("/auth/register", payload, {
    _skipAuthRefresh: true,
  });
  return response.data;
}

export async function loginApi(
  payload: UserLoginRequest
): Promise<TokenPairResponse> {
  const response = await apiClient.post<TokenPairResponse>(
    "/auth/login",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function refreshApi(
  payload: RefreshTokenRequest
): Promise<TokenPairResponse> {
  const response = await apiClient.post<TokenPairResponse>(
    "/auth/refresh",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function logoutApi(
  payload: LogoutRequest
): Promise<LogoutResponse> {
  const response = await apiClient.post<LogoutResponse>(
    "/auth/logout",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function getCurrentUserApi(): Promise<UserRead> {
  const response = await apiClient.get<UserRead>("/users/me");
  return response.data;
}

export async function updateCurrentUserApi(
  payload: UserSelfUpdateRequest
): Promise<UserRead> {
  const response = await apiClient.patch<UserRead>("/users/me", payload);
  return response.data;
}

export async function forgotPasswordApi(
  payload: ForgotPasswordRequest
): Promise<ForgotPasswordResponse> {
  const response = await apiClient.post<ForgotPasswordResponse>(
    "/auth/forgot-password",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function resetPasswordApi(
  payload: ResetPasswordRequest
): Promise<PasswordResetResponse> {
  const response = await apiClient.post<PasswordResetResponse>(
    "/auth/reset-password",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function changePasswordApi(
  payload: ChangePasswordRequest
): Promise<PasswordChangeResponse> {
  const response = await apiClient.post<PasswordChangeResponse>(
    "/auth/change-password",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function verifyEmailApi(
  payload: VerifyEmailRequest
): Promise<VerifyEmailResponse> {
  const response = await apiClient.post<VerifyEmailResponse>(
    "/auth/verify-email",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function resendVerificationApi(
  payload: ResendVerificationRequest
): Promise<ResendVerificationResponse> {
  const response = await apiClient.post<ResendVerificationResponse>(
    "/auth/resend-verification",
    payload,
    { _skipAuthRefresh: true }
  );
  return response.data;
}

export async function upsertPassengerProfileApi(
  payload: PassengerProfileUpsert
): Promise<PassengerProfileRead> {
  const response = await apiClient.put<PassengerProfileRead>(
    "/users/me/passenger-profile",
    payload
  );
  return response.data;
}

export async function createDriverProfileApi(
  payload: DriverProfileCreate
): Promise<DriverProfileRead> {
  const response = await apiClient.post<DriverProfileRead>(
    "/drivers/me/profile",
    payload
  );
  return response.data;
}

export async function getAdminStatusApi(): Promise<AdminStatusResponse> {
  const response = await apiClient.get<AdminStatusResponse>("/admin/status");
  return response.data;
}
