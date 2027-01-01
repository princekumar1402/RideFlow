import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, ArrowRight, CheckCircle2, Mail } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { resolvePostAuthDestination } from "@/auth/RouteGuards";
import { AuthShell } from "@/components/auth/AuthShell";
import { PasswordInput } from "@/components/auth/PasswordInput";
import { cn } from "@/lib/utils";
import {
  extractApiErrorMessage,
  loginSchema,
  type LoginFormValues,
} from "@/lib/validation";

interface LoginPageProps {
  audience?: "passenger" | "driver";
}

export function LoginPage({ audience = "passenger" }: LoginPageProps) {
  const { login, reloginNotice } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const [serverError, setServerError] = useState<string | null>(null);
  const isDriver = audience === "driver";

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
      const user = await login(values);
      const state = location.state as
        | { from?: { pathname?: string; search?: string } }
        | null
        | undefined;
      const target = resolvePostAuthDestination(state?.from, user.role);
      navigate(target, { replace: true });
    } catch (error) {
      setServerError(
        extractApiErrorMessage(
          error,
          "Invalid email or password. Please verify your credentials and try again."
        )
      );
    }
  };

  return (
    <AuthShell
      variant={isDriver ? "driver" : "passenger"}
      badge={isDriver ? "Driver" : undefined}
      title={isDriver ? "Welcome back, Driver" : "Welcome back"}
      subtitle={
        isDriver
          ? "Sign in with your RideFlow driver account to manage availability, rides, and payouts."
          : "Sign in to your RideFlow account to book rides, track trips, or access your driver dashboard."
      }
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
          <AlertCircle
            className="mt-0.5 h-[18px] w-[18px] shrink-0 text-red-600"
            aria-hidden="true"
          />
          <div className="flex flex-col gap-0.5">
            <span className="text-xs font-bold uppercase tracking-wide text-red-700">
              Authentication failed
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
            htmlFor="login-email"
            className="text-xs font-semibold uppercase tracking-wide text-neutral-600"
          >
            Email address
          </label>
          <div className="relative flex items-center">
            <Mail
              className="pointer-events-none absolute left-3.5 h-[18px] w-[18px] text-neutral-400"
              aria-hidden="true"
            />
            <input
              id="login-email"
              type="email"
              autoComplete="email"
              placeholder={isDriver ? "driver@rideflow.in" : "you@example.com"}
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
              htmlFor="login-password"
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
            id="login-password"
            showLeadingIcon
            autoComplete="current-password"
            placeholder="Enter your password"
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
          className="mt-1 inline-flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-[#FACC15] px-5 text-sm font-bold text-[#111827] shadow-sm transition-all duration-150 hover:bg-[#EAB308] hover:shadow-md focus:outline-none focus-visible:ring-2 focus-visible:ring-[#111827] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
        >
          <span>{isSubmitting ? "Signing in..." : "Sign In"}</span>
          {!isSubmitting ? (
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          ) : null}
        </button>
      </form>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-neutral-600">
        <Link
          to="/verify-email"
          className="font-medium text-neutral-600 underline-offset-4 hover:text-[#111827] hover:underline"
        >
          Verify email
        </Link>
        {isDriver ? (
          <Link
            to="/login"
            className="font-semibold text-[#111827] underline-offset-4 hover:text-[#CA8A04] hover:underline"
          >
            Passenger Login &rarr;
          </Link>
        ) : (
          <Link
            to="/driver/login"
            className="font-semibold text-[#111827] underline-offset-4 hover:text-[#CA8A04] hover:underline"
          >
            Driver Login &rarr;
          </Link>
        )}
      </div>

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-200 pt-4 text-sm">
        <div className="flex items-center gap-1.5">
          <span className="text-neutral-600">
            {isDriver ? "Want to drive with us?" : "New to RideFlow?"}
          </span>
          <Link
            to={isDriver ? "/register?role=driver" : "/register"}
            className="font-bold text-[#111827] underline decoration-[#FACC15] decoration-2 underline-offset-4 hover:text-[#CA8A04]"
          >
            {isDriver ? "Become a Driver" : "Create an account"}
          </Link>
        </div>
        <Link
          to="/admin/login"
          className="text-xs font-medium text-neutral-500 transition-colors hover:text-[#111827]"
        >
          Admin Console
        </Link>
      </footer>
    </AuthShell>
  );
}
