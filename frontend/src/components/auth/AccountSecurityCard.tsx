import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  CheckCircle2,
  KeyRound,
  MailCheck,
  MailWarning,
} from "lucide-react";
import { useForm } from "react-hook-form";
import { useNavigate } from "react-router-dom";
import { changePasswordApi, resendVerificationApi } from "@/api/auth";
import { useAuth } from "@/auth/AuthContext";
import { PasswordInput } from "@/components/auth/PasswordInput";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  changePasswordSchema,
  extractApiErrorMessage,
  type ChangePasswordFormValues,
} from "@/lib/validation";

function formatVerifiedDate(iso?: string | null): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export interface AccountSecurityCardProps {
  email?: string | null;
  emailVerifiedAt?: string | null;
  loginPath?: string;
}

export function AccountSecurityCard({
  email,
  emailVerifiedAt,
  loginPath = "/login",
}: AccountSecurityCardProps) {
  const { clearSessionForRelogin } = useAuth();
  const navigate = useNavigate();

  const [resendLoading, setResendLoading] = useState(false);
  const [resendMessage, setResendMessage] = useState<string | null>(null);
  const [resendError, setResendError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<ChangePasswordFormValues>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: {
      current_password: "",
      new_password: "",
      confirm_password: "",
    },
  });

  const isVerified = Boolean(emailVerifiedAt);

  const handleResendVerification = async () => {
    if (!email) {
      return;
    }
    setResendLoading(true);
    setResendMessage(null);
    setResendError(null);
    try {
      const res = await resendVerificationApi({ email });
      setResendMessage(res.message);
    } catch (error) {
      setResendError(
        extractApiErrorMessage(
          error,
          "Unable to send verification email. Please try again later."
        )
      );
    } finally {
      setResendLoading(false);
    }
  };

  const onChangePassword = async (values: ChangePasswordFormValues) => {
    setPasswordError(null);
    try {
      await changePasswordApi({
        current_password: values.current_password,
        new_password: values.new_password,
      });
      reset();
      clearSessionForRelogin(
        "Password updated successfully. Please sign in with your new password."
      );
      navigate(loginPath, { replace: true });
    } catch (error) {
      setPasswordError(
        extractApiErrorMessage(
          error,
          "Unable to update password. Please verify your current password."
        )
      );
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <KeyRound className="h-5 w-5 text-primary" aria-hidden="true" />
          Account Security &amp; Verification
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-6">
        {/* Email Verification Status */}
        <div className="flex flex-col justify-between gap-3 rounded border border-border bg-surface-subtle/50 p-4 sm:flex-row sm:items-center">
          <div className="flex items-start gap-3">
            {isVerified ? (
              <MailCheck
                className="mt-0.5 h-5 w-5 shrink-0 text-success"
                aria-hidden="true"
              />
            ) : (
              <MailWarning
                className="mt-0.5 h-5 w-5 shrink-0 text-warning"
                aria-hidden="true"
              />
            )}
            <div className="space-y-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-label-lg text-foreground">
                  Email Verification
                </span>
                <Badge variant={isVerified ? "success" : "warning"}>
                  {isVerified ? "Verified" : "Unverified"}
                </Badge>
              </div>
              <p className="text-body-sm text-secondary-text">
                {isVerified
                  ? `Verified on ${formatVerifiedDate(emailVerifiedAt)}`
                  : "Verify your email address to secure account recovery."}
              </p>
            </div>
          </div>

          {!isVerified && email ? (
            <Button
              type="button"
              variant="secondary"
              disabled={resendLoading}
              onClick={() => void handleResendVerification()}
              className="shrink-0"
            >
              {resendLoading ? "Sending..." : "Resend Verification Email"}
            </Button>
          ) : null}
        </div>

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

        {/* Change Password Form */}
        <form
          noValidate
          onSubmit={handleSubmit(onChangePassword)}
          className="space-y-4 border-t border-border pt-4"
        >
          <div>
            <h3 className="text-title-md text-foreground">Change Password</h3>
            <p className="mt-0.5 text-body-sm text-secondary-text">
              Updating your password revokes all active sessions and requires a fresh sign-in.
            </p>
          </div>

          {passwordError ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{passwordError}</span>
            </div>
          ) : null}

          <div className="grid gap-4 sm:grid-cols-3">
            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="change-current-password"
                className="text-label-sm text-foreground"
              >
                Current Password
              </label>
              <PasswordInput
                id="change-current-password"
                autoComplete="current-password"
                placeholder="Enter current password"
                error={errors.current_password?.message}
                {...register("current_password")}
              />
              {errors.current_password ? (
                <p className="text-body-sm text-danger">
                  {errors.current_password.message}
                </p>
              ) : null}
            </div>

            <div className="flex flex-col gap-1.5">
              <label
                htmlFor="change-new-password"
                className="text-label-sm text-foreground"
              >
                New Password
              </label>
              <PasswordInput
                id="change-new-password"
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
                htmlFor="change-confirm-password"
                className="text-label-sm text-foreground"
              >
                Confirm New Password
              </label>
              <PasswordInput
                id="change-confirm-password"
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
          </div>

          <div className="flex justify-end">
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Updating password..." : "Update Password"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
