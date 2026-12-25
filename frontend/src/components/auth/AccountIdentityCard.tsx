import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, CheckCircle2, UserPen } from "lucide-react";
import { useForm } from "react-hook-form";
import { updateCurrentUserApi } from "@/api/auth";
import { queryClient } from "@/app/queryClient";
import { useAuth } from "@/auth/AuthContext";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { cn } from "@/lib/utils";
import {
  emptyToNull,
  extractApiErrorMessage,
  userIdentityFormSchema,
  type UserIdentityFormValues,
} from "@/lib/validation";

export function AccountIdentityCard() {
  const { user, updateUser } = useAuth();
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<UserIdentityFormValues>({
    resolver: zodResolver(userIdentityFormSchema),
    defaultValues: {
      full_name: user?.full_name ?? "",
    },
  });

  useEffect(() => {
    reset({ full_name: user?.full_name ?? "" });
  }, [user?.full_name, reset]);

  const onSubmit = async (values: UserIdentityFormValues) => {
    setSaveSuccess(null);
    setSaveError(null);
    try {
      const updated = await updateCurrentUserApi({
        full_name: emptyToNull(values.full_name),
      });
      updateUser(updated);
      queryClient.setQueryData(["users", "me"], updated);
      setSaveSuccess("Display name updated.");
    } catch (error) {
      setSaveError(
        extractApiErrorMessage(
          error,
          "Unable to update display name. Please try again."
        )
      );
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <UserPen className="h-5 w-5 text-primary" aria-hidden="true" />
          Account Display Name
        </CardTitle>
      </CardHeader>
      <CardContent>
        <form
          noValidate
          onSubmit={handleSubmit(onSubmit)}
          className="space-y-4"
        >
          {saveSuccess ? (
            <div
              role="status"
              className="flex items-start gap-2 rounded border border-success/30 bg-success-container p-3 text-body-sm text-success-on-container"
            >
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{saveSuccess}</span>
            </div>
          ) : null}

          {saveError ? (
            <div
              role="alert"
              className="flex items-start gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{saveError}</span>
            </div>
          ) : null}

          <div className="flex flex-col gap-1.5">
            <label
              htmlFor="account-full-name"
              className="text-label-sm text-foreground"
            >
              Full Name
            </label>
            <input
              id="account-full-name"
              type="text"
              placeholder="Prince Kumar"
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
            ) : (
              <p className="text-body-sm text-secondary-text">
                Updates account-level identity via{" "}
                <code className="font-mono text-mono-sm">PATCH /api/v1/users/me</code>.
                Email address and role remain read-only.
              </p>
            )}
          </div>

          <div className="flex justify-end">
            <Button type="submit" disabled={isSubmitting}>
              {isSubmitting ? "Saving..." : "Save Display Name"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
