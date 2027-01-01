import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { CheckCircle2, Mail, ShieldAlert, ShieldCheck } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { AdminAccessDeniedError, useAuth } from "@/auth/AuthContext";
import { resolvePostAuthDestination } from "@/auth/RouteGuards";
import { AuthShell } from "@/components/auth/AuthShell";
import { PasswordInput } from "@/components/auth/PasswordInput";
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
      variant="admin"
      badge="Admin"
      title="Operations Console Sign In"
      subtitle="Sign in with your RideFlow administrator account to manage drivers, vehicles, payouts, and reconciliation."
    >
      {routeNotice ? (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded-xl border border-emerald-200 bg-emerald-50 p-3.5 text-sm text-emerald-800"
        >
          <CheckCircle2
            className="mt-0.5 h-[18px] w-[18px] shrink-0"
            aria-hidden="true"
          />
          <span>{routeNotice}</span>
        </div>
      ) : null}

      {serverError ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded-xl border border-red-200 bg-red-50 p-3.5 text-red-800"
        >
          <ShieldAlert
            className="mt-0.5 h-[18px] w-[18px] shrink-0 text-red-600"
            aria-hidden="true"
          />
          <div className="flex flex-col gap-0.5">
            <span className="text-xs font-bold uppercase tracking-wide text-red-700">
              Administrator access required
            </span>
            <span className="text-sm">{serverError}</span>
          </div>
        </div>
      ) : null}

      <form
        noValidate
        onSubmit={handleSubmit(onSubmit)}
        className="flex flex-col gap-4"
      >
        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="admin-login-email"
            className="text-xs font-semibold uppercase tracking-wide text-neutral-600"
          >
            Admin email address
          </label>
          <div className="relative flex items-center">
            <Mail
              className="pointer-events-none absolute left-3.5 h-[18px] w-[18px] text-neutral-400"
              aria-hidden="true"
            />
            <input
              id="admin-login-email"
              type="email"
              autoComplete="email"
              placeholder="admin@rideflow.in"
              aria-invalid={errors.email ? "true" : undefined}
              className={cn(
                "h-11 w-full rounded-xl border bg-neutral-50 pl-10 pr-3.5 text-sm font-medium text-[#111827] placeholder:text-neutral-400 transition-colors focus:bg-white focus:outline-none focus:ring-2",
                errors.email
                  ? "border-red-500 focus:border-red-500 focus:ring-red-200"
                  : "border-neutral-300 focus:border-[#111827] focus:ring-[#FACC15]"
              )}
              {...register("email")}
            />
          </div>
          {errors.email ? (
            <p className="text-xs font-medium text-red-600">
              {errors.email.message}
            </p>
          ) : null}
        </div>

        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between gap-2">
            <label
              htmlFor="admin-login-password"
              className="text-xs font-semibold uppercase tracking-wide text-neutral-600"
            >
              Password
            </label>
            <Link
              to="/forgot-password"
              className="text-xs font-semibold text-[#111827] underline-offset-4 hover:text-[#CA8A04] hover:underline"
            >
              Forgot password?
            </Link>
          </div>
          <PasswordInput
            id="admin-login-password"
            showLeadingIcon
            autoComplete="current-password"
            placeholder="Enter administrator password"
            error={errors.password?.message}
            {...register("password")}
          />
          {errors.password ? (
            <p className="text-xs font-medium text-red-600">
              {errors.password.message}
            </p>
          ) : null}
        </div>

        <button
          type="submit"
          disabled={isSubmitting}
          className="mt-1 inline-flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-[#111827] px-5 text-sm font-bold text-white shadow-sm transition-all duration-150 hover:bg-neutral-800 hover:shadow-md focus:outline-none focus-visible:ring-2 focus-visible:ring-[#FACC15] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
        >
          <ShieldCheck
            className="h-[18px] w-[18px] text-[#FACC15]"
            aria-hidden="true"
          />
          <span>
            {isSubmitting ? "Verifying admin role..." : "Sign In to Console"}
          </span>
        </button>
      </form>

      <div className="flex items-center justify-end text-xs">
        <Link
          to="/verify-email"
          className="font-medium text-neutral-600 underline-offset-4 hover:text-[#111827] hover:underline"
        >
          Verify email
        </Link>
      </div>

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-200 pt-4 text-xs">
        <Link
          to="/login"
          className="font-semibold text-neutral-600 transition-colors hover:text-[#111827]"
        >
          &larr; Standard User Login
        </Link>
        <span className="inline-flex items-center gap-1.5 rounded-full bg-neutral-100 px-2.5 py-1 font-semibold text-neutral-700">
          <ShieldCheck className="h-3.5 w-3.5 text-[#111827]" aria-hidden="true" />
          Protected by JWT RBAC
        </span>
      </footer>
    </AuthShell>
  );
}
