import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  CheckCircle2,
  Info,
  MapPin,
  RefreshCw,
  UserCheck,
} from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { AccountSecurityCard } from "@/components/auth/AccountSecurityCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCurrentUserQuery,
  useDeactivateAccountMutation,
  usePassengerProfileQuery,
  usePatchPassengerProfileMutation,
  useUpsertPassengerProfileMutation,
} from "@/hooks/passenger";
import { cn } from "@/lib/utils";
import {
  emptyToNull,
  extractApiErrorMessage,
  passengerProfileFormSchema,
  type PassengerProfileFormValues,
} from "@/lib/validation";

function formatTimestamp(iso?: string | null): string {
  if (!iso) {
    return "—";
  }
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) {
    return iso;
  }
  return parsed.toLocaleDateString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  });
}

export function PassengerProfilePage() {
  const { user: authUser } = useAuth();
  const navigate = useNavigate();

  const userQuery = useCurrentUserQuery(Boolean(authUser));
  const profileQuery = usePassengerProfileQuery(Boolean(authUser));
  const upsertMutation = useUpsertPassengerProfileMutation();
  const patchMutation = usePatchPassengerProfileMutation();
  const deactivateMutation = useDeactivateAccountMutation();

  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [confirmDeactivateOpen, setConfirmDeactivateOpen] = useState(false);
  const [deactivateError, setDeactivateError] = useState<string | null>(null);

  const activeUser = userQuery.data ?? authUser;
  const profile = profileQuery.data;
  const isMissingProfile = profile === null;

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors, isSubmitting },
  } = useForm<PassengerProfileFormValues>({
    resolver: zodResolver(passengerProfileFormSchema),
    defaultValues: {
      full_name: "",
      phone_number: "",
      emergency_contact_name: "",
      emergency_contact_phone: "",
      default_pickup_notes: "",
    },
  });

  useEffect(() => {
    if (profile) {
      reset({
        full_name: profile.full_name,
        phone_number: profile.phone_number ?? "",
        emergency_contact_name: profile.emergency_contact_name ?? "",
        emergency_contact_phone: profile.emergency_contact_phone ?? "",
        default_pickup_notes: profile.default_pickup_notes ?? "",
      });
    }
  }, [profile, reset]);

  const onSubmit = async (values: PassengerProfileFormValues) => {
    setSaveSuccess(null);
    setSaveError(null);
    const payload = {
      full_name: values.full_name.trim(),
      phone_number: emptyToNull(values.phone_number),
      emergency_contact_name: emptyToNull(values.emergency_contact_name),
      emergency_contact_phone: emptyToNull(values.emergency_contact_phone),
      default_pickup_notes: emptyToNull(values.default_pickup_notes),
    };
    try {
      if (isMissingProfile) {
        await upsertMutation.mutateAsync(payload);
        setSaveSuccess("Passenger profile created successfully.");
      } else {
        await patchMutation.mutateAsync(payload);
        setSaveSuccess("Passenger profile updated successfully.");
      }
    } catch (error) {
      setSaveError(
        extractApiErrorMessage(
          error,
          "Unable to save passenger profile. Please check your details and try again."
        )
      );
    }
  };

  const handleConfirmDeactivate = async () => {
    setDeactivateError(null);
    try {
      await deactivateMutation.mutateAsync();
      navigate("/login", { replace: true });
    } catch (error) {
      setDeactivateError(
        extractApiErrorMessage(
          error,
          "Unable to deactivate account right now. Please try again."
        )
      );
    }
  };

  if (profileQuery.isLoading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading passenger profile"
        className="mx-auto flex max-w-[1040px] flex-col gap-gutter-lg"
      >
        <div className="h-8 w-56 animate-pulse rounded bg-surface-subtle" />
        <div className="h-28 w-full animate-pulse rounded-md border border-border bg-surface" />
        <div className="h-72 w-full animate-pulse rounded-md border border-border bg-surface" />
      </div>
    );
  }

  if (profileQuery.isError) {
    return (
      <div className="mx-auto flex max-w-[1040px] flex-col gap-gutter-md">
        <div
          role="alert"
          className="flex flex-col justify-between gap-gutter-md rounded-md border border-danger/30 bg-danger-container p-gutter-lg sm:flex-row sm:items-center"
        >
          <div className="flex items-start gap-2.5">
            <AlertCircle
              className="mt-0.5 h-5 w-5 shrink-0 text-danger-on-container"
              aria-hidden="true"
            />
            <div>
              <p className="text-label-lg text-danger-on-container">
                Failed to load passenger profile
              </p>
              <p className="text-body-sm text-danger-on-container">
                {extractApiErrorMessage(
                  profileQuery.error,
                  "Could not fetch your profile from the server."
                )}
              </p>
            </div>
          </div>
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              void profileQuery.refetch();
            }}
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
            <span>Retry</span>
          </Button>
        </div>
      </div>
    );
  }

  const displayName = profile?.full_name || "Complete Your Profile";
  const initialsSource = profile?.full_name || activeUser?.email || "P";
  const initials = initialsSource.trim().slice(0, 2).toUpperCase();

  return (
    <div className="mx-auto flex max-w-[1040px] flex-col gap-gutter-lg">
      <div>
        <h1 className="text-headline-lg text-foreground">Passenger Profile</h1>
        <p className="mt-1 text-body-md text-secondary-text">
          Account identity retrieved from{" "}
          <span className="font-mono text-mono-sm">GET /api/v1/users/me</span>.
        </p>
      </div>

      {/* Identity Header Card */}
      <Card>
        <CardContent className="flex flex-col justify-between gap-gutter-md p-gutter-lg sm:flex-row sm:items-center">
          <div className="flex items-center gap-gutter-md">
            <span
              aria-hidden="true"
              className="inline-flex h-16 w-16 shrink-0 items-center justify-center rounded-full border border-border bg-primary-container text-headline-md text-primary-on-container"
            >
              {initials}
            </span>
            <div className="flex flex-col gap-1">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-headline-md text-foreground">
                  {displayName}
                </h2>
                <Badge variant={activeUser?.is_active ? "success" : "danger"}>
                  {activeUser?.is_active ? "Active Account" : "Inactive"}
                </Badge>
              </div>
              <p className="text-body-sm text-secondary-text">
                {activeUser?.email ?? "—"}
                {profile?.phone_number ? ` • ${profile.phone_number}` : ""}
              </p>
              <span className="font-mono text-mono-sm text-secondary-text">
                USER-ID: {activeUser?.id ?? "—"} • Role:{" "}
                {(activeUser?.role ?? "passenger").toUpperCase()}
              </span>
            </div>
          </div>

          <div className="flex flex-col items-start gap-1 text-body-sm text-secondary-text sm:items-end">
            <span>Member since: {formatTimestamp(activeUser?.created_at)}</span>
            <span>
              Profile updated:{" "}
              {formatTimestamp(profile?.updated_at ?? activeUser?.updated_at)}
            </span>
          </div>
        </CardContent>
      </Card>

      {/* Recoverable 404 Profile-Completion Notice */}
      {isMissingProfile ? (
        <div
          role="status"
          className="flex items-start gap-3 rounded-md border border-warning/30 bg-warning-container p-gutter-md"
        >
          <UserCheck
            className="mt-0.5 h-5 w-5 shrink-0 text-warning-on-container"
            aria-hidden="true"
          />
          <div>
            <p className="text-label-lg text-warning-on-container">
              Complete your passenger profile
            </p>
            <p className="text-body-sm text-warning-on-container">
              No passenger profile record exists yet (404). Add your full name
              and E.164 phone number below to save your profile via{" "}
              <span className="font-mono text-mono-sm">
                PUT /api/v1/users/me/passenger-profile
              </span>
              .
            </p>
          </div>
        </div>
      ) : null}

      {/* Editable Profile Form */}
      <Card>
        <CardHeader className="border-b border-border pb-gutter-sm">
          <CardTitle>Personal &amp; Emergency Information</CardTitle>
          <p className="text-body-sm text-secondary-text">
            {isMissingProfile
              ? "Create your passenger profile before requesting rides."
              : "Update your contact details and default pickup instructions."}
          </p>
        </CardHeader>
        <CardContent className="pt-gutter-md">
          <form
            noValidate
            onSubmit={handleSubmit(onSubmit)}
            className="flex flex-col gap-gutter-md"
          >
            {saveSuccess ? (
              <div
                role="status"
                className="flex items-center gap-2.5 rounded border border-success/20 bg-success-container p-gutter-md text-body-sm text-success-on-container"
              >
                <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>{saveSuccess}</span>
              </div>
            ) : null}

            {saveError ? (
              <div
                role="alert"
                className="flex items-start gap-2.5 rounded border border-danger/20 bg-danger-container p-gutter-md text-body-sm text-danger-on-container"
              >
                <AlertCircle
                  className="mt-0.5 h-4 w-4 shrink-0"
                  aria-hidden="true"
                />
                <span>{saveError}</span>
              </div>
            ) : null}

            <div className="grid grid-cols-1 gap-gutter-md sm:grid-cols-2">
              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="profile-full-name"
                  className="text-label-sm text-foreground"
                >
                  Full name
                </label>
                <input
                  id="profile-full-name"
                  type="text"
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

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="profile-email"
                  className="text-label-sm text-foreground"
                >
                  Email address
                </label>
                <input
                  id="profile-email"
                  type="email"
                  readOnly
                  value={activeUser?.email ?? ""}
                  className="w-full rounded border border-border bg-surface-subtle px-3 py-2 text-body-md text-surface-on-subtle"
                />
              </div>

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="profile-phone"
                  className="text-label-sm text-foreground"
                >
                  Phone number
                </label>
                <input
                  id="profile-phone"
                  type="tel"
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

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="profile-emergency-name"
                  className="text-label-sm text-foreground"
                >
                  Emergency contact name
                </label>
                <input
                  id="profile-emergency-name"
                  type="text"
                  placeholder="Optional contact name"
                  aria-invalid={
                    errors.emergency_contact_name ? "true" : undefined
                  }
                  className={cn(
                    "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                    errors.emergency_contact_name
                      ? "border-danger focus:border-danger focus:ring-danger-container"
                      : "border-border focus:border-primary focus:ring-primary-container"
                  )}
                  {...register("emergency_contact_name")}
                />
                {errors.emergency_contact_name ? (
                  <p className="text-body-sm text-danger">
                    {errors.emergency_contact_name.message}
                  </p>
                ) : null}
              </div>

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="profile-emergency-phone"
                  className="text-label-sm text-foreground"
                >
                  Emergency contact phone
                </label>
                <input
                  id="profile-emergency-phone"
                  type="tel"
                  placeholder="+919845099999"
                  aria-invalid={
                    errors.emergency_contact_phone ? "true" : undefined
                  }
                  className={cn(
                    "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                    errors.emergency_contact_phone
                      ? "border-danger focus:border-danger focus:ring-danger-container"
                      : "border-border focus:border-primary focus:ring-primary-container"
                  )}
                  {...register("emergency_contact_phone")}
                />
                {errors.emergency_contact_phone ? (
                  <p className="text-body-sm text-danger">
                    {errors.emergency_contact_phone.message}
                  </p>
                ) : null}
              </div>

              <div className="flex flex-col gap-1.5 sm:col-span-2">
                <label
                  htmlFor="profile-pickup-notes"
                  className="text-label-sm text-foreground"
                >
                  Default pickup notes
                </label>
                <textarea
                  id="profile-pickup-notes"
                  rows={2}
                  placeholder="Optional pickup instructions (up to 255 characters)"
                  aria-invalid={
                    errors.default_pickup_notes ? "true" : undefined
                  }
                  className={cn(
                    "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground placeholder:text-secondary-text focus:outline-none focus:ring-2",
                    errors.default_pickup_notes
                      ? "border-danger focus:border-danger focus:ring-danger-container"
                      : "border-border focus:border-primary focus:ring-primary-container"
                  )}
                  {...register("default_pickup_notes")}
                />
                {errors.default_pickup_notes ? (
                  <p className="text-body-sm text-danger">
                    {errors.default_pickup_notes.message}
                  </p>
                ) : null}
              </div>
            </div>

            <div className="flex justify-end">
              <Button type="submit" disabled={isSubmitting}>
                {isSubmitting
                  ? "Saving profile..."
                  : isMissingProfile
                    ? "Create Profile"
                    : "Save Profile"}
              </Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <AccountSecurityCard
        email={activeUser?.email}
        emailVerifiedAt={activeUser?.email_verified_at}
        loginPath="/login"
      />

      {/* Saved Places Shortcut */}
      <section className="flex flex-col justify-between gap-gutter-md rounded-md border border-border bg-surface p-gutter-lg shadow-card sm:flex-row sm:items-center">
        <div className="flex items-start gap-3">
          <MapPin
            className="mt-0.5 h-5 w-5 shrink-0 text-primary"
            aria-hidden="true"
          />
          <div>
            <h3 className="text-title-md text-foreground">Saved Places</h3>
            <p className="mt-1 text-body-sm text-secondary-text">
              Manage your Home, Work, and frequent pickup or drop-off locations.
            </p>
          </div>
        </div>
        <Link
          to="/passenger/saved-places"
          className="inline-flex h-10 shrink-0 items-center justify-center rounded border border-border bg-surface px-4 text-label-lg text-foreground transition-colors duration-state hover:bg-surface-subtle"
        >
          Manage Saved Places
        </Link>
      </section>

      {/* Unsupported Wallet Notice (Deferred to M15) */}
      <section className="flex items-start gap-3 rounded-md border border-border bg-surface-subtle p-gutter-md">
        <Info
          className="mt-0.5 h-5 w-5 shrink-0 text-surface-on-subtle"
          aria-hidden="true"
        />
        <div>
          <h3 className="text-label-lg text-foreground">
            Passenger Wallet Unavailable
          </h3>
          <p className="mt-0.5 text-body-sm text-surface-on-subtle">
            Passenger wallet and stored payment methods are deferred to a future milestone.
          </p>
        </div>
      </section>

      {/* Deactivate Account Section */}
      <section className="flex flex-col justify-between gap-gutter-md rounded-md border border-danger/30 bg-surface p-gutter-lg shadow-card sm:flex-row sm:items-center">
        <div>
          <h3 className="text-title-md text-foreground">Deactivate Account</h3>
          <p className="mt-1 text-body-sm text-secondary-text">
            Deactivates your RideFlow account via{" "}
            <span className="font-mono text-mono-sm">
              POST /api/v1/users/me/deactivate
            </span>{" "}
            and revokes active sessions.
          </p>
        </div>
        <Button
          type="button"
          variant="danger"
          disabled={confirmDeactivateOpen || deactivateMutation.isPending}
          onClick={() => {
            setDeactivateError(null);
            setConfirmDeactivateOpen(true);
          }}
          className="shrink-0"
        >
          Deactivate Account
        </Button>
      </section>

      {confirmDeactivateOpen ? (
        <div
          role="alert"
          className="flex flex-col justify-between gap-gutter-md rounded-md border border-danger/30 bg-danger-container p-gutter-md sm:flex-row sm:items-center"
        >
          <div className="flex flex-col gap-1">
            <span className="text-body-sm text-danger-on-container">
              Confirm account deactivation? Active trips must be completed first.
            </span>
            {deactivateError ? (
              <span className="text-body-sm font-medium text-danger-on-container">
                {deactivateError}
              </span>
            ) : null}
          </div>
          <div className="flex shrink-0 items-center gap-gutter-sm">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={deactivateMutation.isPending}
              onClick={() => {
                setConfirmDeactivateOpen(false);
                setDeactivateError(null);
              }}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              size="sm"
              disabled={deactivateMutation.isPending}
              onClick={() => {
                void handleConfirmDeactivate();
              }}
            >
              {deactivateMutation.isPending
                ? "Deactivating..."
                : "Confirm Deactivation"}
            </Button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
