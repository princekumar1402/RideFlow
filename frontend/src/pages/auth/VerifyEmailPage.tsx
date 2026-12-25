import { useEffect, useRef, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, CheckCircle2, Mail } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useSearchParams } from "react-router-dom";
import { resendVerificationApi, verifyEmailApi } from "@/api/auth";
import { useAuth } from "@/auth/AuthContext";
import { getRoleHomePath } from "@/auth/RouteGuards";
import { AuthShell } from "@/components/auth/AuthShell";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import {
  extractApiErrorMessage,
  forgotPasswordSchema,
  type ForgotPasswordFormValues,
} from "@/lib/validation";

export function VerifyEmailPage() {
  const [searchParams] = useSearchParams();
  const tokenParam = (searchParams.get("token") ?? "").trim();
  const { user, reloadCurrentUser } = useAuth();

  const [verifyState, setVerifyState] = useState<
    "idle" | "verifying" | "verified" | "error"
  >(tokenParam ? "verifying" : "idle");
  const [verifyMessage, setVerifyMessage] = useState<string | null>(null);
  const [resendMessage, setResendMessage] = useState<string | null>(null);
  const [resendError, setResendError] = useState<string | null>(null);
  const attemptedTokenRef = useRef<string | null>(null);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<ForgotPasswordFormValues>({
    resolver: zodResolver(forgotPasswordSchema),
    defaultValues: { email: user?.email ?? "" },
  });

  useEffect(() => {
    if (!tokenParam || attemptedTokenRef.current === tokenParam) {
      return;
    }
    attemptedTokenRef.current = tokenParam;
    let active = true;

    async function runVerification() {
      setVerifyState("verifying");
      setVerifyMessage(null);
      try {
        const res = await verifyEmailApi({ token: tokenParam });
        if (!active) {
          return;
        }
        setVerifyState("verified");
        setVerifyMessage(res.message);
        await reloadCurrentUser();
      } catch (error) {
        if (!active) {
          return;
        }
        setVerifyState("error");
        setVerifyMessage(
          extractApiErrorMessage(
            error,
            "Invalid or expired email verification token."
          )
        );
      }
    }

    void runVerification();
    return () => {
      active = false;
    };
  }, [tokenParam, reloadCurrentUser]);

  const onResend = async (values: ForgotPasswordFormValues) => {
    setResendMessage(null);
    setResendError(null);
    try {
      const res = await resendVerificationApi({ email: values.email });
      setResendMessage(res.message);
    } catch (error) {
      setResendError(
        extractApiErrorMessage(
          error,
          "Unable to resend verification email. Please try again later."
        )
      );
    }
  };

  return (
    <AuthShell
      title="Email verification"
      subtitle="Verify your RideFlow email address or request a fresh verification link."
    >
      {verifyState === "verifying" ? (
        <div
          role="status"
          className="rounded border border-border bg-surface-subtle p-gutter-md text-body-sm text-secondary-text"
        >
          Verifying your email address...
        </div>
      ) : null}

      {verifyState === "verified" && verifyMessage ? (
        <div className="space-y-4">
          <div
            role="status"
            className="flex items-start gap-2.5 rounded border border-success/30 bg-success-container p-gutter-md text-body-sm text-success-on-container"
          >
            <CheckCircle2 className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
            <span>{verifyMessage}</span>
          </div>
          <Link to={user ? getRoleHomePath(user.role) : "/login"} className="block">
            <Button type="button" className="w-full">
              {user ? "Return to Dashboard" : "Continue to Sign In"}
            </Button>
          </Link>
        </div>
      ) : null}

      {verifyState === "error" && verifyMessage ? (
        <div
          role="alert"
          className="flex items-start gap-2.5 rounded border border-danger/20 bg-danger-container p-gutter-md text-body-sm text-danger-on-container"
        >
          <AlertCircle className="mt-0.5 h-[18px] w-[18px] shrink-0" aria-hidden="true" />
          <span>{verifyMessage}</span>
        </div>
      ) : null}

      {verifyState !== "verified" ? (
        <form
          noValidate
          onSubmit={handleSubmit(onResend)}
          className="flex flex-col gap-gutter-md border-t border-border pt-gutter-md"
        >
          <p className="text-body-sm text-secondary-text">
            Need a new verification link? Enter your account email below.
          </p>

          {resendMessage ? (
            <div
              role="status"
              className="flex items-start gap-2 rounded border border-success/30 bg-success-container p-3 text-body-sm text-success-on-container"
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{resendMessage}</span>
            </div>
          ) : null}

          {resendError ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{resendError}</span>
            </div>
          ) : null}

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="verify-resend-email"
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
                id="verify-resend-email"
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

          <Button type="submit" disabled={isSubmitting} className="w-full">
            {isSubmitting ? "Sending..." : "Resend Verification Email"}
          </Button>
        </form>
      ) : null}

      <footer className="flex items-center justify-between border-t border-border pt-gutter-sm text-body-sm">
        <Link
          to={user ? getRoleHomePath(user.role) : "/login"}
          className="text-label-sm text-primary hover:text-primary-hover"
        >
          {user ? "Back to Dashboard" : "Back to Sign In"}
        </Link>
      </footer>
    </AuthShell>
  );
}
