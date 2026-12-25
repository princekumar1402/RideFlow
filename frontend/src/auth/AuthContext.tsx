import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type PropsWithChildren,
} from "react";
import {
  createDriverProfileApi,
  getAdminStatusApi,
  getCurrentUserApi,
  loginApi,
  logoutApi,
  registerApi,
  upsertPassengerProfileApi,
} from "@/api/auth";
import {
  performSingleFlightRefresh,
  registerAuthCallbacks,
} from "@/api/client";
import { queryClient } from "@/app/queryClient";
import {
  clearTokens,
  getAccessToken,
  getRefreshToken,
  setTokenPair,
} from "@/auth/tokenStorage";
import {
  extractApiErrorMessage,
  type ProfileCompletionFormValues,
  type RegisterFormValues,
} from "@/lib/validation";
import type {
  AuthStatus,
  ProfileBootstrapPending,
  RegistrableRole,
  UserLoginRequest,
  UserRead,
} from "@/types/auth";

export class AdminAccessDeniedError extends Error {
  constructor(
    message = "Administrator access required. This account does not have role=admin privileges."
  ) {
    super(message);
    this.name = "AdminAccessDeniedError";
  }
}

export interface RegisterBootstrapResult {
  user: UserRead;
  profileCompleted: boolean;
  profileError?: string;
}

export interface AuthContextValue {
  status: AuthStatus;
  user: UserRead | null;
  accessToken: string | null;
  profileBootstrapPending: ProfileBootstrapPending | null;
  reloginNotice: string | null;
  login: (payload: UserLoginRequest) => Promise<UserRead>;
  loginAdmin: (payload: UserLoginRequest) => Promise<UserRead>;
  registerAndBootstrap: (
    payload: RegisterFormValues
  ) => Promise<RegisterBootstrapResult>;
  retryProfileBootstrap: (
    payload: ProfileCompletionFormValues
  ) => Promise<void>;
  dismissProfileBootstrapPending: () => void;
  updateUser: (nextUser: UserRead) => void;
  reloadCurrentUser: () => Promise<UserRead | null>;
  clearSessionForRelogin: (notice?: string) => void;
  logout: () => Promise<void>;
  refreshSession: () => Promise<UserRead | null>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: PropsWithChildren) {
  const [status, setStatus] = useState<AuthStatus>(() =>
    getRefreshToken() || getAccessToken() ? "loading" : "unauthenticated"
  );
  const [user, setUser] = useState<UserRead | null>(null);
  const [accessToken, setAccessTokenState] = useState<string | null>(() =>
    getAccessToken()
  );
  const [profileBootstrapPending, setProfileBootstrapPending] =
    useState<ProfileBootstrapPending | null>(null);
  const [reloginNotice, setReloginNotice] = useState<string | null>(null);

  const resetLocalSession = useCallback(() => {
    clearTokens();
    setAccessTokenState(null);
    setUser(null);
    setProfileBootstrapPending(null);
    setStatus("unauthenticated");
    queryClient.clear();
  }, []);

  useEffect(() => {
    return registerAuthCallbacks({
      onTokensRefreshed: (nextAccessToken) => {
        setAccessTokenState(nextAccessToken);
      },
      onSessionInvalidated: () => {
        setAccessTokenState(null);
        setUser(null);
        setProfileBootstrapPending(null);
        setStatus("unauthenticated");
        queryClient.clear();
      },
    });
  }, []);

  const refreshSession = useCallback(async (): Promise<UserRead | null> => {
    const newAccessToken = await performSingleFlightRefresh();
    if (!newAccessToken) {
      return null;
    }
    try {
      const me = await getCurrentUserApi();
      if (!me.is_active) {
        resetLocalSession();
        return null;
      }
      setAccessTokenState(getAccessToken());
      setUser(me);
      setStatus("authenticated");
      return me;
    } catch {
      resetLocalSession();
      return null;
    }
  }, [resetLocalSession]);

  useEffect(() => {
    let active = true;

    async function bootstrapSession() {
      const existingRefresh = getRefreshToken();
      const existingAccess = getAccessToken();

      if (!existingRefresh && !existingAccess) {
        if (active) {
          setStatus("unauthenticated");
        }
        return;
      }

      const token = existingAccess ?? (await performSingleFlightRefresh());
      if (!token) {
        if (active) {
          resetLocalSession();
        }
        return;
      }

      try {
        const me = await getCurrentUserApi();
        if (!active) {
          return;
        }
        if (!me.is_active) {
          resetLocalSession();
          return;
        }
        setAccessTokenState(getAccessToken());
        setUser(me);
        setStatus("authenticated");
      } catch {
        if (active) {
          resetLocalSession();
        }
      }
    }

    void bootstrapSession();

    return () => {
      active = false;
    };
  }, [resetLocalSession]);

  const login = useCallback(
    async (payload: UserLoginRequest): Promise<UserRead> => {
      const tokens = await loginApi(payload);
      setTokenPair(tokens.access_token, tokens.refresh_token);
      setAccessTokenState(tokens.access_token);

      try {
        const me = await getCurrentUserApi();
        if (!me.is_active) {
          throw new Error("Account is inactive.");
        }
        setAccessTokenState(getAccessToken());
        setUser(me);
        setProfileBootstrapPending(null);
        setReloginNotice(null);
        setStatus("authenticated");
        queryClient.clear();
        return me;
      } catch (err) {
        resetLocalSession();
        throw err;
      }
    },
    [resetLocalSession]
  );

  const loginAdmin = useCallback(
    async (payload: UserLoginRequest): Promise<UserRead> => {
      const tokens = await loginApi(payload);
      setTokenPair(tokens.access_token, tokens.refresh_token);
      setAccessTokenState(tokens.access_token);

      try {
        const me = await getCurrentUserApi();
        if (me.role !== "admin") {
          const latestRefresh = getRefreshToken() ?? tokens.refresh_token;
          try {
            await logoutApi({ refresh_token: latestRefresh });
          } catch {
            // Best-effort revocation when rejecting non-admin login.
          }
          resetLocalSession();
          throw new AdminAccessDeniedError();
        }

        await getAdminStatusApi();
        setAccessTokenState(getAccessToken());
        setUser(me);
        setProfileBootstrapPending(null);
        setReloginNotice(null);
        setStatus("authenticated");
        queryClient.clear();
        return me;
      } catch (err) {
        if (!(err instanceof AdminAccessDeniedError)) {
          const latestRefresh = getRefreshToken() ?? tokens.refresh_token;
          if (latestRefresh) {
            try {
              await logoutApi({ refresh_token: latestRefresh });
            } catch {
              // Ignore best-effort logout errors.
            }
          }
          resetLocalSession();
        }
        throw err;
      }
    },
    [resetLocalSession]
  );

  const registerAndBootstrap = useCallback(
    async (
      payload: RegisterFormValues
    ): Promise<RegisterBootstrapResult> => {
      await registerApi({
        email: payload.email,
        password: payload.password,
        role: payload.role,
      });

      const tokens = await loginApi({
        email: payload.email,
        password: payload.password,
      });
      setTokenPair(tokens.access_token, tokens.refresh_token);
      setAccessTokenState(tokens.access_token);

      let me: UserRead;
      try {
        me = await getCurrentUserApi();
      } catch (err) {
        resetLocalSession();
        throw err;
      }

      setAccessTokenState(getAccessToken());
      setUser(me);
      setStatus("authenticated");

      try {
        if (payload.role === "passenger") {
          await upsertPassengerProfileApi({
            full_name: payload.full_name,
            phone_number: payload.phone_number,
          });
        } else {
          await createDriverProfileApi({
            full_name: payload.full_name,
            phone_number: payload.phone_number,
          });
        }
        setProfileBootstrapPending(null);
        return { user: me, profileCompleted: true };
      } catch (profileErr) {
        const errorMessage = extractApiErrorMessage(
          profileErr,
          "Account was created, but profile initialization failed. Please retry completing your profile."
        );
        setProfileBootstrapPending({
          role: payload.role,
          fullName: payload.full_name,
          phoneNumber: payload.phone_number,
          errorMessage,
        });
        return { user: me, profileCompleted: false, profileError: errorMessage };
      }
    },
    [resetLocalSession]
  );

  const retryProfileBootstrap = useCallback(
    async (payload: ProfileCompletionFormValues): Promise<void> => {
      if (!user) {
        throw new Error("You must be signed in to complete your profile.");
      }
      const targetRole: RegistrableRole =
        user.role === "driver" ? "driver" : "passenger";

      try {
        if (targetRole === "passenger") {
          await upsertPassengerProfileApi({
            full_name: payload.full_name,
            phone_number: payload.phone_number,
          });
        } else {
          await createDriverProfileApi({
            full_name: payload.full_name,
            phone_number: payload.phone_number,
          });
        }
        setProfileBootstrapPending(null);
      } catch (err) {
        const errorMessage = extractApiErrorMessage(
          err,
          "Unable to complete profile setup. Please check your details and try again."
        );
        setProfileBootstrapPending({
          role: targetRole,
          fullName: payload.full_name,
          phoneNumber: payload.phone_number,
          errorMessage,
        });
        throw err;
      }
    },
    [user]
  );

  const dismissProfileBootstrapPending = useCallback(() => {
    setProfileBootstrapPending(null);
  }, []);

  const updateUser = useCallback((nextUser: UserRead) => {
    setUser(nextUser);
  }, []);

  const reloadCurrentUser = useCallback(async (): Promise<UserRead | null> => {
    if (!getAccessToken() && !getRefreshToken()) {
      return null;
    }
    try {
      const me = await getCurrentUserApi();
      setUser(me);
      return me;
    } catch {
      return null;
    }
  }, []);

  const clearSessionForRelogin = useCallback(
    (notice?: string) => {
      resetLocalSession();
      setReloginNotice(notice ?? null);
    },
    [resetLocalSession]
  );

  const logout = useCallback(async (): Promise<void> => {
    const refreshToken = getRefreshToken();
    try {
      if (refreshToken) {
        await logoutApi({ refresh_token: refreshToken });
      }
    } catch {
      // Logout must always clear client state even if server call fails.
    } finally {
      resetLocalSession();
    }
  }, [resetLocalSession]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      accessToken,
      profileBootstrapPending,
      reloginNotice,
      login,
      loginAdmin,
      registerAndBootstrap,
      retryProfileBootstrap,
      dismissProfileBootstrapPending,
      updateUser,
      reloadCurrentUser,
      clearSessionForRelogin,
      logout,
      refreshSession,
    }),
    [
      status,
      user,
      accessToken,
      profileBootstrapPending,
      reloginNotice,
      login,
      loginAdmin,
      registerAndBootstrap,
      retryProfileBootstrap,
      dismissProfileBootstrapPending,
      updateUser,
      reloadCurrentUser,
      clearSessionForRelogin,
      logout,
      refreshSession,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider.");
  }
  return ctx;
}
