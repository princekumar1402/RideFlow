import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import axios from "axios";
import { AlertCircle, AlertTriangle, CheckCircle2, Info, ShieldCheck } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { DriverKycDocumentSection } from "@/components/driver/DriverKycDocumentSection";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCreateDriverProfileMutation,
  useDriverAccessQuery,
  useDriverAvailabilityQuery,
  useDriverProfileQuery,
  useDriverVehiclesQuery,
  usePatchDriverProfileMutation,
  useSubmitDriverOnboardingMutation,
} from "@/hooks/driver";
import {
  type DriverProfileFormValues,
  driverProfileFormSchema,
} from "@/lib/driverValidation";
import { extractApiErrorMessage } from "@/lib/validation";

function approvalBadgeVariant(status?: string) {
  switch (status) {
    case "approved":
      return "success" as const;
    case "rejected":
    case "suspended":
      return "danger" as const;
    default:
      return "warning" as const;
  }
}

export function DriverOnboardingPage() {
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [licenseWarningConfirmed, setLicenseWarningConfirmed] = useState(false);

  const { data: accessData } = useDriverAccessQuery(true);
  const {
    data: profile,
    isLoading: isProfileLoading,
    isError: isProfileError,
    error: profileError,
    refetch: refetchProfile,
  } = useDriverProfileQuery(true);

  const isMissingProfile =
    isProfileError &&
    axios.isAxiosError(profileError) &&
    profileError.response?.status === 404;

  const { data: availability } = useDriverAvailabilityQuery(Boolean(profile));
  const { data: vehiclesData } = useDriverVehiclesQuery(false, Boolean(profile));

  const createProfileMutation = useCreateDriverProfileMutation();
  const patchProfileMutation = usePatchDriverProfileMutation();
  const submitOnboardingMutation = useSubmitDriverOnboardingMutation();

  const {
    register,
    handleSubmit,
    reset,
    watch,
    formState: { errors },
  } = useForm<DriverProfileFormValues>({
    resolver: zodResolver(driverProfileFormSchema),
    defaultValues: {
      full_name: "",
      phone_number: "",
      license_number: "",
      license_state: "",
      license_country: "IN",
      license_expiry_date: "",
      city: "",
      service_area: "",
    },
  });

  useEffect(() => {
    if (!profile) {
      return;
    }
    reset({
      full_name: profile.full_name ?? "",
      phone_number: profile.phone_number ?? "",
      license_number: profile.license_number ?? "",
      license_state: profile.license_state ?? "",
      license_country: profile.license_country ?? "IN",
      license_expiry_date: profile.license_expiry_date ?? "",
      city: profile.city ?? "",
      service_area: profile.service_area ?? "",
    });
    setLicenseWarningConfirmed(false);
  }, [profile, reset]);

  const watchedLicenseNumber = watch("license_number");
  const watchedLicenseState = watch("license_state");
  const watchedLicenseCountry = watch("license_country");
  const watchedLicenseExpiry = watch("license_expiry_date");

  const isApprovedLicenseDirty = Boolean(
    profile?.approval_status === "approved" &&
      (watchedLicenseNumber.trim().toUpperCase().replace(/\s+/g, "") !==
        (profile.license_number ?? "") ||
        watchedLicenseState.trim().toUpperCase() !== (profile.license_state ?? "") ||
        watchedLicenseCountry.trim().toUpperCase() !==
          (profile.license_country ?? "") ||
        watchedLicenseExpiry.trim() !== (profile.license_expiry_date ?? "")),
  );

  useEffect(() => {
    if (!isApprovedLicenseDirty) {
      setLicenseWarningConfirmed(false);
    }
  }, [isApprovedLicenseDirty]);

  const primaryVehicle = vehiclesData?.items.find((v) => v.is_primary);
  const isSaving = createProfileMutation.isPending || patchProfileMutation.isPending;

  const onSubmitProfile = async (values: DriverProfileFormValues) => {
    setSaveSuccess(null);
    setSaveError(null);

    if (isApprovedLicenseDirty && !licenseWarningConfirmed) {
      setSaveError(
        "Please confirm that changing license details will reset approval to PENDING and availability to OFFLINE.",
      );
      return;
    }

    const normalizedState = values.license_state || null;
    const normalizedArea = values.service_area || null;

    try {
      if (isMissingProfile || !profile) {
        await createProfileMutation.mutateAsync({
          full_name: values.full_name,
          phone_number: values.phone_number,
          license_number: values.license_number,
          license_state: normalizedState,
          license_country: values.license_country,
          license_expiry_date: values.license_expiry_date,
          city: values.city,
          service_area: normalizedArea,
        });
        setSaveSuccess("Driver onboarding profile created.");
      } else {
        await patchProfileMutation.mutateAsync({
          full_name: values.full_name,
          phone_number: values.phone_number,
          license_number: values.license_number,
          license_state: normalizedState,
          license_country: values.license_country,
          license_expiry_date: values.license_expiry_date,
          city: values.city,
          service_area: normalizedArea,
        });
        setSaveSuccess("Driver profile updated.");
      }
      setLicenseWarningConfirmed(false);
    } catch (err) {
      setSaveError(
        extractApiErrorMessage(err, "Unable to save driver profile."),
      );
    }
  };

  const handleSubmitForReview = async () => {
    setSaveSuccess(null);
    setSaveError(null);
    try {
      await submitOnboardingMutation.mutateAsync();
      setSaveSuccess("Onboarding submitted for admin review.");
    } catch (err) {
      setSaveError(
        extractApiErrorMessage(err, "Unable to submit onboarding for review."),
      );
    }
  };

  const canSubmitForReview = Boolean(
    profile &&
      profile.approval_status !== "suspended" &&
      profile.approval_status !== "approved" &&
      profile.onboarding_status !== "completed" &&
      (profile.onboarding_status === "incomplete" ||
        profile.approval_status === "rejected"),
  );

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-headline-md text-foreground">
            Driver Onboarding & Verification
          </h1>
          <p className="text-body-md text-secondary-text">
            Provide your license and city details, register a vehicle, and submit for approval.
          </p>
        </div>
        {profile ? (
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={approvalBadgeVariant(profile.approval_status)}>
              {profile.approval_status}
            </Badge>
            <Badge variant="neutral">
              Onboarding: {profile.onboarding_status}
            </Badge>
          </div>
        ) : (
          <Badge variant="warning">Profile Not Created</Badge>
        )}
      </div>

      {/* 3-Step Onboarding Progress */}
      <div className="grid grid-cols-1 gap-gutter-md md:grid-cols-3">
        <Card>
          <CardContent className="flex flex-col gap-1 py-4">
            <span className="text-label-sm text-secondary-text">Step 1</span>
            <span className="text-title-md text-foreground">Driver Profile</span>
            <Badge variant={profile ? "success" : "warning"} className="w-fit">
              {profile ? "Saved" : "Required"}
            </Badge>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="flex flex-col gap-1 py-4">
            <span className="text-label-sm text-secondary-text">Step 2</span>
            <span className="text-title-md text-foreground">Vehicle Registration</span>
            <Badge
              variant={
                primaryVehicle?.verification_status === "verified"
                  ? "success"
                  : primaryVehicle
                    ? "warning"
                    : "neutral"
              }
              className="w-fit"
            >
              {primaryVehicle
                ? primaryVehicle.verification_status
                : "Not Registered"}
            </Badge>
          </CardContent>
        </Card>
        <Card>
          <CardContent className="flex flex-col gap-1 py-4">
            <span className="text-label-sm text-secondary-text">Step 3</span>
            <span className="text-title-md text-foreground">Admin Submission</span>
            <Badge
              variant={approvalBadgeVariant(profile?.approval_status)}
              className="w-fit"
            >
              {profile?.approval_status ?? "Pending Profile"}
            </Badge>
          </CardContent>
        </Card>
      </div>

      {profile?.rejection_reason ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div>
            <p className="font-medium">Application Rejected</p>
            <p>{profile.rejection_reason}</p>
          </div>
        </div>
      ) : null}

      {profile?.suspension_reason ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <div>
            <p className="font-medium">Driver Account Suspended</p>
            <p>{profile.suspension_reason}</p>
          </div>
        </div>
      ) : null}

      {isProfileLoading ? (
        <div className="h-64 animate-pulse rounded bg-surface-subtle" aria-busy="true" />
      ) : isProfileError && !isMissingProfile ? (
        <div
          role="alert"
          className="flex flex-col items-start gap-3 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
        >
          <span>
            {extractApiErrorMessage(profileError, "Failed to load driver profile.")}
          </span>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => {
              void refetchProfile();
            }}
          >
            Retry
          </Button>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-gutter-lg lg:grid-cols-12">
          {/* Left: Profile Form */}
          <Card className="lg:col-span-7">
            <CardHeader>
              <CardTitle>Driver Details</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-gutter-md">
              {saveError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{saveError}</span>
                </div>
              ) : null}

              {saveSuccess ? (
                <div
                  role="status"
                  className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-3 py-2 text-body-sm text-success-on-container"
                >
                  <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{saveSuccess}</span>
                </div>
              ) : null}

              <form
                onSubmit={(e) => {
                  void handleSubmit(onSubmitProfile)(e);
                }}
                className="flex flex-col gap-gutter-md"
                noValidate
              >
                <div className="grid grid-cols-1 gap-gutter-md sm:grid-cols-2">
                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-full-name"
                      className="text-label-md text-foreground"
                    >
                      Full Name
                    </label>
                    <input
                      id="driver-full-name"
                      type="text"
                      className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                      {...register("full_name")}
                    />
                    {errors.full_name ? (
                      <span className="text-body-sm text-danger">
                        {errors.full_name.message}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-phone"
                      className="text-label-md text-foreground"
                    >
                      Phone Number (E.164)
                    </label>
                    <input
                      id="driver-phone"
                      type="tel"
                      placeholder="+919845012345"
                      className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                      {...register("phone_number")}
                    />
                    {errors.phone_number ? (
                      <span className="text-body-sm text-danger">
                        {errors.phone_number.message}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-license-number"
                      className="text-label-md text-foreground"
                    >
                      Driver License Number
                    </label>
                    <input
                      id="driver-license-number"
                      type="text"
                      placeholder="KA01-2020-0012345"
                      className="h-10 rounded border border-border bg-surface px-3 font-mono text-body-md text-foreground"
                      {...register("license_number")}
                    />
                    {errors.license_number ? (
                      <span className="text-body-sm text-danger">
                        {errors.license_number.message}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-license-expiry"
                      className="text-label-md text-foreground"
                    >
                      License Expiry Date
                    </label>
                    <input
                      id="driver-license-expiry"
                      type="date"
                      className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                      {...register("license_expiry_date")}
                    />
                    {errors.license_expiry_date ? (
                      <span className="text-body-sm text-danger">
                        {errors.license_expiry_date.message}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-license-state"
                      className="text-label-md text-foreground"
                    >
                      License State (Optional)
                    </label>
                    <input
                      id="driver-license-state"
                      type="text"
                      placeholder="KA"
                      className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                      {...register("license_state")}
                    />
                    {errors.license_state ? (
                      <span className="text-body-sm text-danger">
                        {errors.license_state.message}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-license-country"
                      className="text-label-md text-foreground"
                    >
                      License Country (ISO-2)
                    </label>
                    <input
                      id="driver-license-country"
                      type="text"
                      placeholder="IN"
                      maxLength={2}
                      className="h-10 rounded border border-border bg-surface px-3 font-mono text-body-md uppercase text-foreground"
                      {...register("license_country")}
                    />
                    {errors.license_country ? (
                      <span className="text-body-sm text-danger">
                        {errors.license_country.message}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-city"
                      className="text-label-md text-foreground"
                    >
                      Operating City
                    </label>
                    <input
                      id="driver-city"
                      type="text"
                      placeholder="Bengaluru"
                      className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                      {...register("city")}
                    />
                    {errors.city ? (
                      <span className="text-body-sm text-danger">
                        {errors.city.message}
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="driver-service-area"
                      className="text-label-md text-foreground"
                    >
                      Service Area (Optional)
                    </label>
                    <input
                      id="driver-service-area"
                      type="text"
                      placeholder="East Bengaluru"
                      className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                      {...register("service_area")}
                    />
                    {errors.service_area ? (
                      <span className="text-body-sm text-danger">
                        {errors.service_area.message}
                      </span>
                    ) : null}
                  </div>
                </div>

                {isApprovedLicenseDirty ? (
                  <div
                    role="alert"
                    className="flex flex-col gap-2 rounded border border-warning/40 bg-warning-container p-3 text-body-sm text-warning-on-container"
                  >
                    <div className="flex items-start gap-2">
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                      <span>
                        Warning: Updating license details on an approved driver resets approval status to PENDING and availability to OFFLINE until re-reviewed.
                      </span>
                    </div>
                    <label className="flex items-center gap-2 font-medium">
                      <input
                        type="checkbox"
                        checked={licenseWarningConfirmed}
                        onChange={(e) => setLicenseWarningConfirmed(e.target.checked)}
                      />
                      <span>I understand my approval and online availability will reset.</span>
                    </label>
                  </div>
                ) : null}

                <div className="flex flex-wrap items-center gap-3 pt-2">
                  <Button type="submit" disabled={isSaving}>
                    {isSaving
                      ? "Saving..."
                      : isMissingProfile
                        ? "Create Profile"
                        : "Save Profile"}
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={!canSubmitForReview || submitOnboardingMutation.isPending}
                    onClick={() => {
                      void handleSubmitForReview();
                    }}
                  >
                    {submitOnboardingMutation.isPending
                      ? "Submitting..."
                      : "Submit for Review"}
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>

          {/* Right: KYC Document, Vehicle & Access Summary */}
          <div className="flex flex-col gap-gutter-md lg:col-span-5">
            {profile ? (
              <Card>
                <CardHeader>
                  <CardTitle>KYC Documents</CardTitle>
                </CardHeader>
                <CardContent>
                  <DriverKycDocumentSection
                    ownerType="driver"
                    category="driving_license"
                    title="Driving Licence Document"
                    description="Upload a clear scan or photo of your valid driving licence for independent KYC review."
                  />
                </CardContent>
              </Card>
            ) : null}

            <Card>
              <CardHeader>
                <CardTitle>Primary Vehicle</CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                {primaryVehicle ? (
                  <>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-title-md text-foreground">
                        {primaryVehicle.make} {primaryVehicle.model}
                      </span>
                      <Badge
                        variant={
                          primaryVehicle.verification_status === "verified"
                            ? "success"
                            : "warning"
                        }
                      >
                        {primaryVehicle.verification_status}
                      </Badge>
                    </div>
                    <span className="font-mono text-body-sm text-secondary-text">
                      {primaryVehicle.registration_number} • {primaryVehicle.color} ({primaryVehicle.year})
                    </span>
                  </>
                ) : (
                  <p className="text-body-sm text-secondary-text">
                    {profile
                      ? "No primary vehicle registered yet."
                      : "Save your driver profile first to register vehicles."}
                  </p>
                )}
                <Link
                  to="/driver/vehicles"
                  className="text-label-md text-primary hover:underline"
                >
                  Go to Vehicle Management
                </Link>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2 text-title-md">
                  <ShieldCheck className="h-5 w-5 text-primary" aria-hidden="true" />
                  Driver Access & Blockers
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-3 text-body-sm">
                <div className="flex items-center gap-2">
                  <Info className="h-4 w-4 text-primary" aria-hidden="true" />
                  <span className="font-mono text-secondary-text">
                    GET /drivers/access: {accessData?.status ?? "checking..."}
                  </span>
                </div>
                {availability ? (
                  availability.blockers.length > 0 ? (
                    <ul className="list-disc space-y-1 pl-5 text-foreground">
                      {availability.blockers.map((b) => (
                        <li key={b}>{b}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-success-on-container">
                      No availability blockers remaining.
                    </p>
                  )
                ) : null}
              </CardContent>
            </Card>
          </div>
        </div>
      )}
    </div>
  );
}
