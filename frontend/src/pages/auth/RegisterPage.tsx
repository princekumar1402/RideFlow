import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, CarFront, Mail, User } from "lucide-react";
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
        title="Complete your profile"
        subtitle={`Signed in as ${user.email}. Finish setting up your ${profileBootstrapPending.role} profile without re-creating your account.`}
      >
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded border border-danger/20 bg-danger-container p-gutter-md"
        >
          <AlertCircle
            className="mt-0.5 h-[18px] w-[18px] shrink-0 text-danger-on-container"
            aria-hidden="true"
          />
          <div className="flex flex-col gap-0.5">
            <span className="text-label-sm text-danger-on-container">
              Account created, profile setup needs attention
            </span>
            <span className="text-body-sm text-danger-on-container">
              {profileBootstrapPending.errorMessage}
            </span>
          </div>
        </div>

        <form
          noValidate
          onSubmit={handleProfileRetrySubmit(onRetryProfile)}
          className="flex flex-col gap-gutter-md"
        >
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="retry-full-name"
              className="text-label-sm text-foreground"
            >
              Full name
            </label>
            <input
              id="retry-full-name"
              type="text"
              placeholder="Ananya Sharma"
              aria-invalid={profileRetryErrors.full_name ? "true" : undefined}
              className={cn(
                "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                profileRetryErrors.full_name
                  ? "border-danger focus:border-danger focus:ring-danger-container"
                  : "border-border focus:border-primary focus:ring-primary-container"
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
      title="Create your RideFlow account"
      subtitle="Register as a Passenger to book rides or as a Driver to complete onboarding."
    >
      <div className="flex flex-col gap-1.5">
        <span className="text-label-sm text-foreground">Account role</span>
        <div className="grid grid-cols-2 gap-gutter-sm">
          <button
            type="button"
            aria-pressed={selectedRole === "passenger"}
            onClick={() => selectRole("passenger")}
            className={cn(
              "flex items-center justify-center gap-2 rounded border px-3 py-2.5 text-label-lg transition-colors duration-state",
              selectedRole === "passenger"
                ? "border-primary bg-primary-container/30 text-primary-on-container"
                : "border-border bg-surface text-foreground hover:bg-surface-subtle"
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
              "flex items-center justify-center gap-2 rounded border px-3 py-2.5 text-label-lg transition-colors duration-state",
              selectedRole === "driver"
                ? "border-primary bg-primary-container/30 text-primary-on-container"
                : "border-border bg-surface text-foreground hover:bg-surface-subtle"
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
          className="flex items-start gap-2.5 rounded border border-danger/20 bg-danger-container p-gutter-md"
        >
          <AlertCircle
            className="mt-0.5 h-[18px] w-[18px] shrink-0 text-danger-on-container"
            aria-hidden="true"
          />
          <div className="flex flex-col gap-0.5">
            <span className="text-label-sm text-danger-on-container">
              Registration failed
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
            htmlFor="reg-full-name"
            className="text-label-sm text-foreground"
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
              "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
              errors.full_name
                ? "border-danger focus:border-danger focus:ring-danger-container"
                : "border-border focus:border-primary focus:ring-primary-container"
            )}
            {...register("full_name")}
          />
          {errors.full_name ? (
            <p className="text-body-sm text-danger">
              {errors.full_name.message}
            </p>
          ) : null}
        </div>

        <div className="grid grid-cols-1 gap-gutter-md sm:grid-cols-2">
          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="reg-email"
              className="text-label-sm text-foreground"
            >
              Email address
            </label>
            <div className="relative flex items-center">
              <Mail
                className="pointer-events-none absolute left-3 h-[18px] w-[18px] text-secondary-text"
                aria-hidden="true"
              />
              <input
                id="reg-email"
                type="email"
                autoComplete="email"
                placeholder="you@example.com"
                aria-invalid={errors.email ? "true" : undefined}
                className={cn(
                  "w-full rounded border bg-surface py-2 pl-9 pr-3 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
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
              htmlFor="reg-phone"
              className="text-label-sm text-foreground"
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
                "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                errors.phone_number
                  ? "border-danger focus:border-danger focus:ring-danger-container"
                  : "border-border focus:border-primary focus:ring-primary-container"
              )}
              {...register("phone_number")}
            />
            {errors.phone_number ? (
              <p className="text-body-sm text-danger">
                {errors.phone_number.message}
              </p>
            ) : null}
          </div>
        </div>

        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="reg-password"
            className="text-label-sm text-foreground"
          >
            Password
          </label>
          <PasswordInput
            id="reg-password"
            autoComplete="new-password"
            placeholder="Minimum 8 characters"
            className="py-2"
            error={errors.password?.message}
            {...register("password")}
          />
          {errors.password ? (
            <p className="text-body-sm text-danger">
              {errors.password.message}
            </p>
          ) : null}
          <span className="text-body-sm text-secondary-text">
            Submitted to{" "}
            <span className="font-mono text-mono-sm">
              POST /api/v1/auth/register
            </span>
          </span>
        </div>

        <Button
          type="submit"
          disabled={isSubmitting}
          className="h-auto w-full py-2.5"
        >
          {isSubmitting ? "Creating account..." : "Create Account"}
        </Button>
      </form>

      <footer className="flex items-center justify-between border-t border-border pt-gutter-sm text-body-sm">
        <span className="text-secondary-text">Already have an account?</span>
        <Link
          to="/login"
          className="text-label-lg text-primary hover:text-primary-hover"
        >
          Sign in
        </Link>
      </footer>
    </AuthShell>
  );
}
