import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, ArrowRight, CarFront, Mail, User } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { getRoleHomePath } from "@/auth/RouteGuards";
import { AuthShell } from "@/components/auth/AuthShell";
import { PasswordInput } from "@/components/auth/PasswordInput";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  extractApiErrorMessage,
  profileCompletionSchema,
  registerSchema,
  type ProfileCompletionFormValues,
  type RegisterFormValues,
} from "@/lib/validation";
import type { RegistrableRole } from "@/types/auth";

export function RegisterPage() {
  const {
    user,
    registerAndBootstrap,
    retryProfileBootstrap,
    profileBootstrapPending,
    dismissProfileBootstrapPending,
  } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const [serverError, setServerError] = useState<string | null>(null);
  const initialRole: RegistrableRole =
    searchParams.get("role") === "driver" ? "driver" : "passenger";

  const {
    register,
    handleSubmit,
    setValue,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<RegisterFormValues>({
    resolver: zodResolver(registerSchema),
    defaultValues: {
      role: initialRole,
      full_name: "",
      phone_number: "",
      email: "",
      password: "",
    },
  });

  const {
    register: registerProfileRetry,
    handleSubmit: handleProfileRetrySubmit,
    reset: resetProfileRetry,
    formState: { errors: profileRetryErrors, isSubmitting: isRetryingProfile },
  } = useForm<ProfileCompletionFormValues>({
    resolver: zodResolver(profileCompletionSchema),
    defaultValues: {
      full_name: "",
      phone_number: "",
    },
  });

  useEffect(() => {
    if (profileBootstrapPending) {
      resetProfileRetry({
        full_name: profileBootstrapPending.fullName,
        phone_number: profileBootstrapPending.phoneNumber,
      });
    }
  }, [profileBootstrapPending, resetProfileRetry]);

  const selectedRole = watch("role");

  const selectRole = (role: RegistrableRole) => {
    setValue("role", role, { shouldValidate: true });
  };

  const onSubmit = async (values: RegisterFormValues) => {
    setServerError(null);
    try {
      const result = await registerAndBootstrap(values);
      if (result.profileCompleted) {
        navigate(getRoleHomePath(result.user.role), { replace: true });
      }
    } catch (error) {
      setServerError(
        extractApiErrorMessage(
          error,
          "Unable to create your account. Please review your details and try again."
        )
      );
    }
  };

  const onRetryProfile = async (values: ProfileCompletionFormValues) => {
    try {
      await retryProfileBootstrap(values);
      if (user) {
        navigate(getRoleHomePath(user.role), { replace: true });
      }
    } catch {
      // Error state is persisted into profileBootstrapPending by AuthProvider.
    }
  };

  const handleContinueWithoutProfile = () => {
    const targetRole = user?.role ?? profileBootstrapPending?.role ?? "passenger";
    dismissProfileBootstrapPending();
    navigate(getRoleHomePath(targetRole), { replace: true });
  };

  if (profileBootstrapPending && user) {
    return (
      <AuthShell
        maxWidth="lg"
        variant={profileBootstrapPending.role === "driver" ? "driver" : "passenger"}
        title="Complete your profile"
        subtitle={`Signed in as ${user.email}. Finish setting up your ${profileBootstrapPending.role} profile without re-creating your account.`}
      >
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
              Account created, profile setup needs attention
            </span>
            <span className="text-sm">
              {profileBootstrapPending.errorMessage}
            </span>
          </div>
        </div>

        <form
          noValidate
          onSubmit={handleProfileRetrySubmit(onRetryProfile)}
          className="flex flex-col gap-4"
        >
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="retry-full-name"
              className="text-xs font-semibold uppercase tracking-wide text-neutral-600"
            >
              Full name
            </label>
            <input
              id="retry-full-name"
              type="text"
              placeholder="Ananya Sharma"
              aria-invalid={profileRetryErrors.full_name ? "true" : undefined}
              className={cn(
                "h-11 w-full rounded-xl border bg-neutral-50 px-3.5 text-sm font-medium text-[#111827] placeholder:text-neutral-400 transition-colors focus:bg-white focus:outline-none focus:ring-2",
                profileRetryErrors.full_name
                  ? "border-red-500 focus:border-red-500 focus:ring-red-200"
                  : "border-neutral-300 focus:border-[#111827] focus:ring-[#FACC15]"
              )}
              {...registerProfileRetry("full_name")}
            />
            {profileRetryErrors.full_name ? (
              <p className="text-body-sm text-danger">
                {profileRetryErrors.full_name.message}
              </p>
            ) : null}
          </div>

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="retry-phone"
              className="text-label-sm text-foreground"
            >
              Phone number
            </label>
            <input
              id="retry-phone"
              type="tel"
              placeholder="+919845012345"
              aria-invalid={profileRetryErrors.phone_number ? "true" : undefined}
              className={cn(
                "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                profileRetryErrors.phone_number
                  ? "border-danger focus:border-danger focus:ring-danger-container"
                  : "border-border focus:border-primary focus:ring-primary-container"
              )}
              {...registerProfileRetry("phone_number")}
            />
            {profileRetryErrors.phone_number ? (
              <p className="text-body-sm text-danger">
                {profileRetryErrors.phone_number.message}
              </p>
            ) : null}
          </div>

          <div className="flex flex-col gap-gutter-sm sm:flex-row">
            <Button
              type="submit"
              disabled={isRetryingProfile}
              className="h-auto flex-1 py-2.5"
            >
              {isRetryingProfile
                ? "Saving profile..."
                : "Retry Profile Setup"}
            </Button>
            <Button
              type="button"
              variant="secondary"
              disabled={isRetryingProfile}
              onClick={handleContinueWithoutProfile}
              className="h-auto py-2.5"
            >
              Continue to Workspace
            </Button>
          </div>
        </form>
      </AuthShell>
    );
  }

  return (
    <AuthShell
      maxWidth="lg"
      variant={selectedRole === "driver" ? "driver" : "passenger"}
      title="Create your RideFlow account"
      subtitle="Register as a Passenger to book rides or as a Driver to complete onboarding."
    >
      <div className="flex flex-col gap-1.5">
        <span className="text-xs font-semibold uppercase tracking-wide text-neutral-600">
          Account role
        </span>
        <div className="grid grid-cols-2 gap-2.5">
          <button
            type="button"
            aria-pressed={selectedRole === "passenger"}
            onClick={() => selectRole("passenger")}
            className={cn(
              "flex h-11 items-center justify-center gap-2 rounded-xl border text-sm font-bold transition-all duration-150",
              selectedRole === "passenger"
                ? "border-[#111827] bg-[#FACC15] text-[#111827] shadow-sm"
                : "border-neutral-300 bg-neutral-50 text-neutral-700 hover:bg-neutral-100"
            )}
          >
            <User className="h-[18px] w-[18px]" aria-hidden="true" />
            <span>Passenger</span>
          </button>
          <button
            type="button"
            aria-pressed={selectedRole === "driver"}
            onClick={() => selectRole("driver")}
            className={cn(
              "flex h-11 items-center justify-center gap-2 rounded-xl border text-sm font-bold transition-all duration-150",
              selectedRole === "driver"
                ? "border-[#111827] bg-[#FACC15] text-[#111827] shadow-sm"
                : "border-neutral-300 bg-neutral-50 text-neutral-700 hover:bg-neutral-100"
            )}
          >
            <CarFront className="h-[18px] w-[18px]" aria-hidden="true" />
            <span>Driver</span>
          </button>
        </div>
      </div>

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
              Registration failed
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
            htmlFor="reg-full-name"
            className="text-xs font-semibold uppercase tracking-wide text-neutral-600"
          >
            Full name
          </label>
          <input
            id="reg-full-name"
            type="text"
            autoComplete="name"
            placeholder="Ananya Sharma"
            aria-invalid={errors.full_name ? "true" : undefined}
            className={cn(
              "h-11 w-full rounded-xl border bg-neutral-50 px-3.5 text-sm font-medium text-[#111827] placeholder:text-neutral-400 transition-colors focus:bg-white focus:outline-none focus:ring-2",
              errors.full_name
                ? "border-red-500 focus:border-red-500 focus:ring-red-200"
                : "border-neutral-300 focus:border-[#111827] focus:ring-[#FACC15]"
            )}
            {...register("full_name")}
          />
          {errors.full_name ? (
            <p className="text-xs font-medium text-red-600">
              {errors.full_name.message}
            </p>
          ) : null}
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="reg-email"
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
                id="reg-email"
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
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
            <label
              htmlFor="reg-phone"
              className="text-xs font-semibold uppercase tracking-wide text-neutral-600"
            >
              Phone number
            </label>
            <input
              id="reg-phone"
              type="tel"
              inputMode="tel"
              autoComplete="tel"
              placeholder="+919845012345"
              aria-invalid={errors.phone_number ? "true" : undefined}
              className={cn(
                "h-11 w-full rounded-xl border bg-neutral-50 px-3.5 text-sm font-medium text-[#111827] placeholder:text-neutral-400 transition-colors focus:bg-white focus:outline-none focus:ring-2",
                errors.phone_number
                  ? "border-red-500 focus:border-red-500 focus:ring-red-200"
                  : "border-neutral-300 focus:border-[#111827] focus:ring-[#FACC15]"
              )}
              {...register("phone_number")}
            />
            {errors.phone_number ? (
              <p className="text-xs font-medium text-red-600">
                {errors.phone_number.message}
              </p>
            ) : null}
          </div>
        </div>

        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="reg-password"
            className="text-xs font-semibold uppercase tracking-wide text-neutral-600"
          >
            Password
          </label>
          <PasswordInput
            id="reg-password"
            autoComplete="new-password"
            placeholder="Minimum 8 characters"
            error={errors.password?.message}
            {...register("password")}
          />
          {errors.password ? (
            <p className="text-xs font-medium text-red-600">
              {errors.password.message}
            </p>
          ) : null}
          <span className="text-xs text-neutral-500">
            Use at least 8 characters to keep your RideFlow account secure.
          </span>
        </div>

        <button
          type="submit"
          disabled={isSubmitting}
          className="mt-1 inline-flex h-12 w-full items-center justify-center gap-2 rounded-xl bg-[#FACC15] px-5 text-sm font-bold text-[#111827] shadow-sm transition-all duration-150 hover:bg-[#EAB308] hover:shadow-md focus:outline-none focus-visible:ring-2 focus-visible:ring-[#111827] focus-visible:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-60"
        >
          <span>{isSubmitting ? "Creating account..." : "Create Account"}</span>
          {!isSubmitting ? (
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          ) : null}
        </button>
      </form>

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-neutral-200 pt-4 text-sm">
        <span className="text-neutral-600">Already have an account?</span>
        <Link
          to={selectedRole === "driver" ? "/driver/login" : "/login"}
          className="font-bold text-[#111827] underline decoration-[#FACC15] decoration-2 underline-offset-4 hover:text-[#CA8A04]"
        >
          Sign in
        </Link>
      </footer>
    </AuthShell>
  );
}
