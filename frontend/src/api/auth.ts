import { apiClient } from "@/api/client";
import type {
  AdminStatusResponse,
  DriverProfileCreate,
  DriverProfileRead,
  LogoutRequest,
  LogoutResponse,
  PassengerProfileRead,
  PassengerProfileUpsert,
  RefreshTokenRequest,
  TokenPairResponse,
  UserLoginRequest,
  UserRead,
  UserRegisterRequest,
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
