import { useState } from "react";
import { AlertCircle, Info, ShieldAlert } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useDeactivateDriverAccountMutation,
  useDriverProfileQuery,
  useDriverVehiclesQuery,
} from "@/hooks/driver";
import { extractApiErrorMessage } from "@/lib/validation";

export function DriverProfilePage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const [confirmDeactivate, setConfirmDeactivate] = useState(false);
  const [deactivateError, setDeactivateError] = useState<string | null>(null);

  const { data: profile, isLoading } = useDriverProfileQuery(Boolean(user));
  const { data: vehiclesData } = useDriverVehiclesQuery(false, Boolean(profile));
  const deactivateAccountMutation = useDeactivateDriverAccountMutation();

  const primaryVehicle = vehiclesData?.items.find((v) => v.is_primary);
  const displayName = profile?.full_name || user?.email || "Driver";

  const handleDeactivateAccount = async () => {
    setDeactivateError(null);
    try {
      await deactivateAccountMutation.mutateAsync();
      navigate("/login", { replace: true });
    } catch (err) {
      setDeactivateError(
        extractApiErrorMessage(err, "Unable to deactivate account."),
      );
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-4xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-headline-md text-foreground">Driver Profile</h1>
          <p className="text-body-md text-secondary-text">
            View your driver identity, credentials, and account status.
          </p>
        </div>
        <Link to="/driver/onboarding">
          <Button type="button" variant="secondary">
            Edit Onboarding
          </Button>
        </Link>
      </div>

      {isLoading ? (
        <div className="h-40 animate-pulse rounded bg-surface-subtle" aria-busy="true" />
      ) : (
        <>
          <Card>
            <CardHeader>
              <CardTitle>Identity Summary</CardTitle>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-gutter-md text-body-md sm:grid-cols-2">
              <div>
                <span className="block text-body-sm text-secondary-text">Name</span>
                <span className="text-label-lg text-foreground">{displayName}</span>
              </div>
              <div>
                <span className="block text-body-sm text-secondary-text">Email</span>
                <span className="text-foreground">{user?.email ?? "—"}</span>
              </div>
              <div>
                <span className="block text-body-sm text-secondary-text">Phone</span>
                <span className="text-foreground">{profile?.phone_number ?? "—"}</span>
              </div>
              <div>
                <span className="block text-body-sm text-secondary-text">Driver ID & Role</span>
                <span className="font-mono text-body-sm text-foreground">
                  {profile?.id ?? user?.id ?? "—"} • DRIVER
                </span>
              </div>
              <div>
                <span className="block text-body-sm text-secondary-text">Approval Status</span>
                <Badge
                  variant={
                    profile?.approval_status === "approved"
                      ? "success"
                      : profile?.approval_status === "rejected" ||
                          profile?.approval_status === "suspended"
                        ? "danger"
                        : "warning"
                  }
                >
                  {profile?.approval_status ?? "No Profile"}
                </Badge>
              </div>
              <div>
                <span className="block text-body-sm text-secondary-text">Operating City</span>
                <span className="text-foreground">{profile?.city ?? "—"}</span>
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Driver Credentials (Read-Only)</CardTitle>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-gutter-md text-body-md sm:grid-cols-2">
              <div>
                <span className="block text-body-sm text-secondary-text">
                  License Number
                </span>
                <span className="font-mono text-foreground">
                  {profile?.license_number ?? "—"}
                </span>
              </div>
              <div>
                <span className="block text-body-sm text-secondary-text">
                  License Expiry
                </span>
                <span className="text-foreground">
                  {profile?.license_expiry_date ?? "—"}
                </span>
              </div>
              <div className="sm:col-span-2">
                <span className="block text-body-sm text-secondary-text">
                  Primary Vehicle
                </span>
                <span className="text-foreground">
                  {primaryVehicle
                    ? `${primaryVehicle.make} ${primaryVehicle.model} (${primaryVehicle.registration_number})`
                    : "None"}
                </span>
              </div>
            </CardContent>
          </Card>

          <div className="flex items-start gap-2 rounded border border-border bg-surface-subtle p-4 text-body-sm text-secondary-text">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
            <span>
              Password change and password reset endpoints are not implemented in the current backend API.
            </span>
          </div>

          <Card className="border-danger/40">
            <CardHeader>
              <CardTitle className="flex items-center gap-2 text-danger">
                <ShieldAlert className="h-5 w-5" aria-hidden="true" />
                Deactivate Account
              </CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-gutter-md">
              <p className="text-body-sm text-secondary-text">
                Deactivating your account disables sign-in and revokes active sessions.
              </p>

              {deactivateError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{deactivateError}</span>
                </div>
              ) : null}

              {confirmDeactivate ? (
                <div className="flex flex-wrap items-center gap-3 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container">
                  <span>Confirm permanent account deactivation?</span>
                  <Button
                    type="button"
                    variant="danger"
                    size="sm"
                    disabled={deactivateAccountMutation.isPending}
                    onClick={() => {
                      void handleDeactivateAccount();
                    }}
                  >
                    {deactivateAccountMutation.isPending
                      ? "Deactivating..."
                      : "Confirm Deactivation"}
                  </Button>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    onClick={() => setConfirmDeactivate(false)}
                  >
                    Cancel
                  </Button>
                </div>
              ) : (
                <div>
                  <Button
                    type="button"
                    variant="danger"
                    onClick={() => setConfirmDeactivate(true)}
                  >
                    Deactivate Account
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
}
