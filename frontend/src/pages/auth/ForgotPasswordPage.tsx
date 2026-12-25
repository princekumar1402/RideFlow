import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, CheckCircle2, Mail } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";
import { forgotPasswordApi } from "@/api/auth";
import { AuthShell } from "@/components/auth/AuthShell";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  extractApiErrorMessage,
  forgotPasswordSchema,
  type ForgotPasswordFormValues,
} from "@/lib/validation";

export function ForgotPasswordPage() {
  const [submittedMessage, setSubmittedMessage] = useState<string | null>(null);
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ForgotPasswordFormValues>({
    resolver: zodResolver(forgotPasswordSchema),
    defaultValues: { email: "" },
  });

  const onSubmit = async (values: ForgotPasswordFormValues) => {
    setServerError(null);
    setSubmittedMessage(null);
    try {
      const response = await forgotPasswordApi({ email: values.email });
      setSubmittedMessage(response.message);
    } catch (error) {
      setServerError(
        extractApiErrorMessage(
          error,
          "Unable to process password reset request. Please try again later."
        )
      );
    }
  };

  return (
    <AuthShell
      title="Reset your password"
      subtitle="Enter the email address associated with your RideFlow account and we will send password reset instructions."
    >
      {submittedMessage ? (
        <div
          role="status"
          className="flex items-start gap-2.5 rounded border border-success/30 bg-success-container p-gutter-md text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
          <span>{submittedMessage}</span>
        </div>
      ) : null}

      {serverError ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded border border-danger/20 bg-danger-container p-gutter-md text-body-sm text-danger-on-container"
        >
          <AlertCircle className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
          <span>{serverError}</span>
        </div>
      ) : null}

      <form
        noValidate
        onSubmit={handleSubmit(onSubmit)}
        className="flex flex-col gap-gutter-md"
      >
        <div className="flex flex-col gap-1.5">
          <label
            htmlFor="forgot-email"
            className="text-label-sm text-foreground"
          >
            Email address
          </label>
          <div className="relative">
            <Mail
              className="pointer-events-none absolute left-3 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-secondary-text"
              aria-hidden="true"
            />
            <input
              id="forgot-email"
              type="email"
              autoComplete="email"
              placeholder="name@example.com"
              aria-invalid={errors.email ? "true" : undefined}
              className={cn(
                "w-full rounded border bg-surface py-2 pl-10 pr-3 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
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

        <Button
          type="submit"
          disabled={isSubmitting}
          className="mt-1 h-auto w-full py-2.5"
        >
          {isSubmitting ? "Sending reset link..." : "Send Reset Link"}
        </Button>
      </form>

      <footer className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-gutter-sm text-body-sm">
        <Link
          to="/login"
          className="text-label-lg text-primary hover:text-primary-hover"
        >
          &larr; Back to Sign In
        </Link>
        <Link
          to="/admin/login"
          className="text-label-sm text-secondary-text hover:text-foreground"
        >
          Admin Console
        </Link>
      </footer>
    </AuthShell>
  );
}
