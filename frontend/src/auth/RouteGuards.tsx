import { Loader2 } from "lucide-react";
import { Navigate, Outlet, useLocation } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import type { UserRole } from "@/types/common";

export function getRoleHomePath(role: UserRole): string {
  switch (role) {
    case "passenger":
      return "/passenger";
    case "driver":
      return "/driver";
    case "admin":
      return "/admin";
  }
}

function isDestinationAllowedForRole(
  pathname: string,
  role: UserRole
): boolean {
  if (pathname.startsWith("/passenger")) {
    return role === "passenger";
  }
  if (pathname.startsWith("/driver")) {
    return role === "driver";
  }
  if (pathname.startsWith("/admin")) {
    return role === "admin";
  }
  return true;
}

export function resolvePostAuthDestination(
  fromLocation: { pathname?: string; search?: string } | undefined,
  role: UserRole
): string {
  const pathname = fromLocation?.pathname;
  if (
    pathname &&
    pathname !== "/login" &&
    pathname !== "/driver/login" &&
    pathname !== "/register" &&
    pathname !== "/admin/login" &&
    isDestinationAllowedForRole(pathname, role)
  ) {
    return `${pathname}${fromLocation?.search ?? ""}`;
  }
  return getRoleHomePath(role);
}

export function SessionLoadingScreen() {
  return (
    <div
      role="status"
      aria-live="polite"
      className="flex min-h-screen flex-col items-center justify-center gap-3 bg-background p-gutter-lg text-center"
    >
      <Loader2
        className="h-7 w-7 animate-spin text-primary"
        aria-hidden="true"
      />
      <p className="text-body-md text-secondary-text">
        Verifying RideFlow session...
      </p>
    </div>
  );
}

export function PublicOnlyRoute() {
  const { status, user, profileBootstrapPending } = useAuth();
  const location = useLocation();

  if (status === "loading") {
    return <SessionLoadingScreen />;
  }

  // Allow staying on /register when finishing a recoverable profile setup step.
  if (
    status === "authenticated" &&
    profileBootstrapPending &&
    location.pathname === "/register"
  ) {
    return <Outlet />;
  }

  if (status === "authenticated" && user) {
    const state = location.state as
      | { from?: { pathname?: string; search?: string } }
      | null
      | undefined;
    const target = resolvePostAuthDestination(state?.from, user.role);
    return <Navigate to={target} replace />;
  }

  return <Outlet />;
}

interface ProtectedRouteProps {
  allowedRoles?: UserRole[];
  loginPath?: string;
}

export function ProtectedRoute({
  allowedRoles,
  loginPath,
}: ProtectedRouteProps) {
  const { status, user } = useAuth();
  const location = useLocation();

  if (status === "loading") {
    return <SessionLoadingScreen />;
  }

  if (status === "unauthenticated" || !user) {
    const fallbackLogin =
      loginPath ??
      (allowedRoles?.length === 1 && allowedRoles[0] === "admin"
        ? "/admin/login"
        : "/login");
    return <Navigate to={fallbackLogin} replace state={{ from: location }} />;
  }

  if (allowedRoles && !allowedRoles.includes(user.role)) {
    return <Navigate to={getRoleHomePath(user.role)} replace />;
  }

  return <Outlet />;
}

export function RoleHomeRedirect() {
  const { status, user } = useAuth();

  if (status === "loading") {
    return <SessionLoadingScreen />;
  }

  if (status === "authenticated" && user) {
    return <Navigate to={getRoleHomePath(user.role)} replace />;
  }

  return <Navigate to="/login" replace />;
}
