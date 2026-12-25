import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { CheckCircle2, Mail, ShieldAlert, ShieldCheck } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { AdminAccessDeniedError, useAuth } from "@/auth/AuthContext";
import { resolvePostAuthDestination } from "@/auth/RouteGuards";
import { AuthShell } from "@/components/auth/AuthShell";
import { PasswordInput } from "@/components/auth/PasswordInput";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  extractApiErrorMessage,
  loginSchema,
  type LoginFormValues,
} from "@/lib/validation";

export function AdminLoginPage() {
  const { loginAdmin, reloginNotice } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const [serverError, setServerError] = useState<string | null>(null);
  const routeNotice =
    reloginNotice ??
    (location.state as { notice?: string } | null | undefined)?.notice ??
    (searchParams.get("passwordChanged") === "1"
      ? "Password updated successfully. Please sign in with your new password."
      : undefined);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: {
      email: "",
      password: "",
    },
  });

  const onSubmit = async (values: LoginFormValues) => {
    setServerError(null);
    try {
      const user = await loginAdmin(values);
      const state = location.state as
        | { from?: { pathname?: string; search?: string } }
        | null
        | undefined;
      const target = resolvePostAuthDestination(state?.from, user.role);
      navigate(target, { replace: true });
    } catch (error) {
      if (error instanceof AdminAccessDeniedError) {
        setServerError(error.message);
      } else {
        setServerError(
          extractApiErrorMessage(
            error,
            "Invalid credentials or account lacks role=admin privileges."
          )
        );
      }
    }
  };

  return (
    <AuthShell
      badge="Admin"
      title="Operations Console Sign In"
      subtitle="Sign in with your RideFlow administrator account to manage drivers, vehicles, payouts, and reconciliation."
    >
      {routeNotice ? (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded border border-success/30 bg-success-container p-gutter-md text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
          <span>{routeNotice}</span>
        </div>
      ) : null}

      {serverError ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded border border-danger/20 bg-danger-container p-gutter-md"
        >
          <ShieldAlert
            className="mt-0.5 h-[18px] w-[18px] shrink-0 text-danger-on-container"
            aria-hidden="true"
          />
          <div className="flex flex-col gap-0.5">
            <span className="text-label-sm text-danger-on-container">
              Administrator access required
            </span>
            <span className="text-body-sm text-danger-on-container">
              {serverError}
            </span>
          </div>
        </div>
      ) : null}

      <form
        noValidate
        onSubmit={handleSubmit(onSubmit)}
        className="flex flex-col gap-gutter-md"
      >
        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="admin-login-email"
            className="text-label-sm text-foreground"
          >
            Admin email address
          </label>
          <div className="relative flex items-center">
            <Mail
              className="pointer-events-none absolute left-3 h-[18px] w-[18px] text-secondary-text"
              aria-hidden="true"
            />
            <input
              id="admin-login-email"
              type="email"
              autoComplete="email"
              placeholder="admin@rideflow.in"
              aria-invalid={errors.email ? "true" : undefined}
              className={cn(
                "w-full rounded border bg-surface py-2.5 pl-9 pr-3 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                errors.email
                  ? "border-danger focus:border-danger focus:ring-danger-container"
                  : "border-border focus:border-primary focus:ring-primary-container"
              )}
              {...register("email")}
            />
          </div>
          {errors.email ? (
            <p className="text-body-sm text-danger">{errors.email.message}</p>
          ) : null}
        </div>

        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="admin-login-password"
            className="text-label-sm text-foreground"
          >
            Password
          </label>
          <PasswordInput
            id="admin-login-password"
            showLeadingIcon
            autoComplete="current-password"
            placeholder="Enter administrator password"
            error={errors.password?.message}
            {...register("password")}
          />
          {errors.password ? (
            <p className="text-body-sm text-danger">
              {errors.password.message}
            </p>
          ) : null}
        </div>

        <Button
          type="submit"
          disabled={isSubmitting}
          className="mt-1 h-auto w-full py-2.5"
        >
          <ShieldCheck className="h-[18px] w-[18px]" aria-hidden="true" />
          <span>
            {isSubmitting ? "Verifying admin role..." : "Sign In to Console"}
          </span>
        </Button>
      </form>

      <div className="flex items-center justify-between text-body-sm">
        <Link
          to="/forgot-password"
          className="text-label-sm text-primary hover:text-primary-hover"
        >
          Forgot password?
        </Link>
        <Link
          to="/verify-email"
          className="text-label-sm text-secondary-text hover:text-foreground"
        >
          Verify email
        </Link>
      </div>

      <footer className="flex items-center justify-between border-t border-border pt-gutter-sm text-body-sm">
        <Link
          to="/login"
          className="text-label-sm text-secondary-text hover:text-foreground"
        >
          &larr; Standard User Login
        </Link>
        <span className="text-label-sm text-surface-on-subtle">
          Protected by JWT RBAC
        </span>
      </footer>
    </AuthShell>
  );
}
