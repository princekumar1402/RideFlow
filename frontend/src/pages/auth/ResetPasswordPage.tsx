import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, CheckCircle2 } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useSearchParams } from "react-router-dom";
import { resetPasswordApi } from "@/api/auth";
import { AuthShell } from "@/components/auth/AuthShell";
import { PasswordInput } from "@/components/auth/PasswordInput";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  extractApiErrorMessage,
  resetPasswordSchema,
  type ResetPasswordFormValues,
} from "@/lib/validation";

export function ResetPasswordPage() {
  const [searchParams] = useSearchParams();
  const initialToken = searchParams.get("token") ?? "";
  const [successMessage, setSuccessMessage] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ResetPasswordFormValues>({
    resolver: zodResolver(resetPasswordSchema),
    defaultValues: {
      token: initialToken,
      new_password: "",
      confirm_password: "",
    },
  });

  const onSubmit = async (values: ResetPasswordFormValues) => {
    setServerError(null);
    setSuccessMessage(null);
    try {
      const response = await resetPasswordApi({
        token: values.token,
        new_password: values.new_password,
      });
      setSuccessMessage(response.message);
    } catch (error) {
      setServerError(
        extractApiErrorMessage(
          error,
          "Invalid or expired password reset token. Please request a new reset link."
        )
      );
    }
  };

  return (
    <AuthShell
      title="Choose a new password"
      subtitle="Enter your new password below. All previous sessions will be signed out."
    >
      {successMessage ? (
        <div className="space-y-4">
          <div
            role="status"
            className="flex items-start gap-2.5 rounded border border-success/30 bg-success-container p-gutter-md text-body-sm text-success-on-container"
          >
            <CheckCircle2 className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
            <span>{successMessage}</span>
          </div>
          <Link to="/login" className="block">
            <Button type="button" className="w-full">
              Continue to Sign In
            </Button>
          </Link>
        </div>
      ) : (
        <form
          noValidate
          onSubmit={handleSubmit(onSubmit)}
          className="flex flex-col gap-gutter-md"
        >
          {serverError ? (
            <div
              role="alert"
              className="flex items-start gap-2.5 rounded border border-danger/20 bg-danger-container p-gutter-md text-body-sm text-danger-on-container"
            >
              <AlertCircle className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
              <span>{serverError}</span>
            </div>
          ) : null}

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="reset-token"
              className="text-label-sm text-foreground"
            >
              Reset token
            </label>
            <input
              id="reset-token"
              type="text"
              placeholder="Paste reset token"
              aria-invalid={errors.token ? "true" : undefined}
              className={cn(
                "w-full rounded border bg-surface px-3 py-2 font-mono text-mono-sm text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                errors.token
                  ? "border-danger focus:border-danger focus:ring-danger-container"
                  : "border-border focus:border-primary focus:ring-primary-container"
              )}
              {...register("token")}
            />
            {errors.token ? (
              <p className="text-body-sm text-danger">{errors.token.message}</p>
            ) : null}
          </div>

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="reset-new-password"
              className="text-label-sm text-foreground"
            >
              New password
            </label>
            <PasswordInput
              id="reset-new-password"
              autoComplete="new-password"
              placeholder="Minimum 8 characters"
              error={errors.new_password?.message}
              {...register("new_password")}
            />
            {errors.new_password ? (
              <p className="text-body-sm text-danger">
                {errors.new_password.message}
              </p>
            ) : null}
          </div>

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="reset-confirm-password"
              className="text-label-sm text-foreground"
            >
              Confirm new password
            </label>
            <PasswordInput
              id="reset-confirm-password"
              autoComplete="new-password"
              placeholder="Re-enter new password"
              error={errors.confirm_password?.message}
              {...register("confirm_password")}
            />
            {errors.confirm_password ? (
              <p className="text-body-sm text-danger">
                {errors.confirm_password.message}
              </p>
            ) : null}
          </div>

          <Button
            type="submit"
            disabled={isSubmitting}
            className="mt-1 h-auto w-full py-2.5"
          >
            {isSubmitting ? "Resetting password..." : "Reset Password"}
          </Button>
        </form>
      )}

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-gutter-sm text-body-sm">
        <Link
          to="/forgot-password"
          className="text-label-sm text-primary hover:text-primary-hover"
        >
          Request a new reset link
        </Link>
        <Link
          to="/login"
          className="text-label-sm text-secondary-text hover:text-foreground"
        >
          Sign In
        </Link>
      </footer>
    </AuthShell>
  );
}
