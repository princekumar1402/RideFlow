import { useState } from "react";
import axios from "axios";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Info,
  Navigation,
  ShieldAlert,
  ShieldCheck,
  Wifi,
  WifiOff,
  Zap,
} from "lucide-react";
import { Link, useNavigate, useOutletContext } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useDriverAvailabilityQuery,
  useDriverEarningsSummaryQuery,
  useDriverGeolocation,
  useDriverLocationWs,
  useDriverOffers,
  useDriverProfileQuery,
  useDriverVehiclesQuery,
  useUpdateDriverAvailabilityMutation,
} from "@/hooks/driver";
import { useDriverActiveTripQuery } from "@/hooks/driver/useDriverTrips";
import type { UseNotificationWsResult } from "@/hooks/passenger/useNotificationWs";
import { formatInrFromPaise } from "@/lib/currency";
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

function availabilityBadgeVariant(status?: string) {
  switch (status) {
    case "online":
      return "success" as const;
    case "on_trip":
      return "primary" as const;
    default:
      return "neutral" as const;
  }
}

function wsStatusBadgeVariant(status: string) {
  switch (status) {
    case "connected":
      return "success" as const;
    case "error":
      return "danger" as const;
    case "reconnecting":
    case "fallback_polling":
    case "connecting":
      return "warning" as const;
    default:
      return "neutral" as const;
  }
}

function dispatchBadgeVariant(status: string) {
  switch (status) {
    case "matched":
      return "success" as const;
    case "searching":
      return "warning" as const;
    case "expired":
    case "cancelled":
    case "no_drivers_found":
      return "danger" as const;
    default:
      return "neutral" as const;
  }
}

function formatGpsTimestamp(iso: string | null): string {
  if (!iso) {
    return "—";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleTimeString("en-IN", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatDistanceMeters(meters: number | null): string {
  if (typeof meters !== "number" || !Number.isFinite(meters)) {
    return "Unavailable";
  }
  if (meters >= 1000) {
    return `${(meters / 1000).toFixed(2)} km`;
  }
  return `${Math.round(meters)} m`;
}

export interface DriverOutletContext {
  notificationWs?: UseNotificationWsResult;
}

export function DriverDashboardPage() {
  const { user } = useAuth();
  const navigate = useNavigate();
  const outletContext = useOutletContext<DriverOutletContext | null>();
  const notificationWs = outletContext?.notificationWs;

  const [availabilitySuccess, setAvailabilitySuccess] = useState<string | null>(
    null,
  );
  const [availabilityError, setAvailabilityError] = useState<string | null>(
    null,
  );

  const {
    data: profile,
    isLoading: isProfileLoading,
    isError: isProfileError,
    error: profileError,
    refetch: refetchProfile,
  } = useDriverProfileQuery(Boolean(user));

  const isMissingProfile =
    isProfileError &&
    axios.isAxiosError(profileError) &&
    profileError.response?.status === 404;

  const {
    data: availability,
    isLoading: isAvailabilityLoading,
  } = useDriverAvailabilityQuery(Boolean(profile));

  const {
    data: vehiclesData,
    isLoading: isVehiclesLoading,
  } = useDriverVehiclesQuery(false, Boolean(profile));

  const {
    data: earningsSummary,
    isLoading: isEarningsLoading,
    isError: isEarningsError,
  } = useDriverEarningsSummaryQuery(Boolean(profile));

  const updateAvailabilityMutation = useUpdateDriverAvailabilityMutation();

  const currentAvailability =
    availability?.availability_status ?? profile?.availability_status ?? "offline";
  const isOnlineOrOnTrip = Boolean(
    profile &&
      (currentAvailability === "online" || currentAvailability === "on_trip"),
  );

  const geolocation = useDriverGeolocation({
    enabled: isOnlineOrOnTrip,
  });

  const locationWs = useDriverLocationWs({
    driverProfileId: profile?.id,
    enabled: isOnlineOrOnTrip,
    reading: geolocation.reading,
  });

  const offersState = useDriverOffers({
    enabled: Boolean(profile),
    isWsConnected: notificationWs?.connectionStatus === "connected",
  });
  const activeTripQuery = useDriverActiveTripQuery(Boolean(profile));
  const activeTrip = activeTripQuery.data ?? null;

  const primaryVehicle = vehiclesData?.items.find((v) => v.is_primary);
  const displayName = profile?.full_name || user?.email || "Driver";

  const handleToggleAvailability = async () => {
    if (!profile || updateAvailabilityMutation.isPending) {
      return;
    }
    if (currentAvailability === "on_trip") {
      return;
    }

    const nextStatus = currentAvailability === "online" ? "offline" : "online";
    setAvailabilitySuccess(null);
    setAvailabilityError(null);

    try {
      const updated = await updateAvailabilityMutation.mutateAsync({
        availability_status: nextStatus,
      });
      setAvailabilitySuccess(
        updated.availability_status === "online"
          ? "You are now online and streaming GPS location."
          : "You are now offline.",
      );
    } catch (err) {
      setAvailabilityError(
        extractApiErrorMessage(err, "Unable to update availability status."),
      );
    }
  };

  const handleAcceptOffer = async (dispatchId: string) => {
    const accepted = await offersState.acceptOffer(dispatchId);
    if (accepted) {
      navigate(`/driver/trips/${accepted.id}`);
    }
  };

  const handleDeclineOffer = async (dispatchId: string) => {
    await offersState.declineOffer(dispatchId);
  };

  const canAttemptOnline = Boolean(
    currentAvailability === "online" || availability?.can_go_online,
  );

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-headline-md text-foreground">
            Welcome back, {displayName}
          </h1>
          <p className="text-body-md text-secondary-text">
            Manage your onboarding verification, vehicles, availability, live GPS, and incoming offers.
          </p>
        </div>
        {profile ? (
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={approvalBadgeVariant(profile.approval_status)}>
              Approval: {profile.approval_status}
            </Badge>
            <Badge variant={availabilityBadgeVariant(currentAvailability)}>
              Availability: {currentAvailability}
            </Badge>
          </div>
        ) : null}
      </div>

      {isProfileLoading ? (
        <div className="grid grid-cols-1 gap-gutter-md md:grid-cols-3" aria-busy="true">
          <div className="h-32 animate-pulse rounded bg-surface-subtle" />
          <div className="h-32 animate-pulse rounded bg-surface-subtle" />
          <div className="h-32 animate-pulse rounded bg-surface-subtle" />
        </div>
      ) : isMissingProfile ? (
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <ShieldAlert className="h-5 w-5 text-warning" aria-hidden="true" />
              Complete Driver Onboarding
            </CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
            <p className="text-body-md text-secondary-text">
              Your driver profile has not been created yet. Complete your license and vehicle details to submit for admin approval.
            </p>
            <Link to="/driver/onboarding">
              <Button type="button">
                Start Onboarding
                <ArrowRight className="h-4 w-4" aria-hidden="true" />
              </Button>
            </Link>
          </CardContent>
        </Card>
      ) : isProfileError ? (
        <div
          role="alert"
          className="flex flex-col items-start gap-3 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {extractApiErrorMessage(profileError, "Unable to load driver dashboard.")}
            </span>
          </div>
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
      ) : profile ? (
        <>
          {/* Summary KPI Grid */}
          <div className="grid grid-cols-1 gap-gutter-md md:grid-cols-3">
            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-label-lg text-secondary-text">
                  Onboarding & Approval
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={approvalBadgeVariant(profile.approval_status)}>
                    {profile.approval_status}
                  </Badge>
                  <Badge variant="neutral">
                    Onboarding: {profile.onboarding_status}
                  </Badge>
                </div>
                <p className="text-body-sm text-secondary-text">
                  {profile.approval_status === "approved"
                    ? "Your driver account is approved."
                    : profile.rejection_reason
                      ? `Rejected: ${profile.rejection_reason}`
                      : "Submit your profile and verified vehicle for admin review."}
                </p>
                <Link
                  to="/driver/onboarding"
                  className="inline-flex items-center gap-1 text-label-md text-primary hover:underline"
                >
                  Open Onboarding
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-label-lg text-secondary-text">
                  Primary Vehicle
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-2">
                {isVehiclesLoading ? (
                  <div className="h-10 animate-pulse rounded bg-surface-subtle" />
                ) : primaryVehicle ? (
                  <>
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-title-md text-foreground">
                        {primaryVehicle.make} {primaryVehicle.model}
                      </span>
                      <Badge
                        variant={
                          primaryVehicle.verification_status === "verified"
                            ? "success"
                            : primaryVehicle.verification_status === "rejected" ||
                                primaryVehicle.verification_status === "suspended"
                              ? "danger"
                              : "warning"
                        }
                      >
                        {primaryVehicle.verification_status}
                      </Badge>
                    </div>
                    <span className="font-mono text-body-sm text-secondary-text">
                      {primaryVehicle.registration_number} • {primaryVehicle.vehicle_type}
                    </span>
                  </>
                ) : (
                  <p className="text-body-sm text-secondary-text">
                    No active primary vehicle registered yet.
                  </p>
                )}
                <Link
                  to="/driver/vehicles"
                  className="inline-flex items-center gap-1 text-label-md text-primary hover:underline"
                >
                  Manage Vehicles
                  <ArrowRight className="h-3.5 w-3.5" aria-hidden="true" />
                </Link>
              </CardContent>
            </Card>

            <Card>
              <CardHeader className="pb-2">
                <CardTitle className="text-label-lg text-secondary-text">
                  Availability Control
                </CardTitle>
              </CardHeader>
              <CardContent className="flex flex-col gap-3">
                {isAvailabilityLoading ? (
                  <div className="h-10 animate-pulse rounded bg-surface-subtle" />
                ) : (
                  <>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Badge variant={availabilityBadgeVariant(currentAvailability)}>
                        {currentAvailability}
                      </Badge>
                      <Button
                        type="button"
                        size="sm"
                        variant={
                          currentAvailability === "online" ? "secondary" : "default"
                        }
                        disabled={
                          updateAvailabilityMutation.isPending ||
                          currentAvailability === "on_trip" ||
                          !canAttemptOnline
                        }
                        onClick={() => {
                          void handleToggleAvailability();
                        }}
                      >
                        {updateAvailabilityMutation.isPending
                          ? "Updating..."
                          : currentAvailability === "on_trip"
                            ? "On Active Trip"
                            : currentAvailability === "online"
                              ? "Go Offline"
                              : "Go Online"}
                      </Button>
                    </div>
                    <p className="text-body-sm text-secondary-text">
                      {availability?.can_go_online
                        ? "Eligible to receive dispatch offers when online."
                        : "Resolve eligibility blockers below before going online."}
                    </p>
                  </>
                )}
              </CardContent>
            </Card>
          </div>

          {availabilityError ? (
            <div
              role="alert"
              className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-4 py-3 text-body-sm text-danger-on-container"
            >
              <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{availabilityError}</span>
            </div>
          ) : null}

          {availabilitySuccess ? (
            <div
              role="status"
              className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-4 py-3 text-body-sm text-success-on-container"
            >
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{availabilitySuccess}</span>
            </div>
          ) : null}

          {/* Availability Blockers */}
          {availability && availability.blockers.length > 0 ? (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <ShieldAlert className="h-5 w-5 text-warning" aria-hidden="true" />
                  Availability Blockers
                </CardTitle>
              </CardHeader>
              <CardContent>
                <ul className="flex list-disc flex-col gap-1.5 pl-5 text-body-md text-foreground">
                  {availability.blockers.map((blocker) => (
                    <li key={blocker}>{blocker}</li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          ) : null}

          {/* Incoming Ride Offers Section (Notification-Backed) */}
          <Card>
            <CardHeader className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <CardTitle className="flex items-center gap-2">
                <Zap className="h-5 w-5 text-primary" aria-hidden="true" />
                Incoming Ride Offers
              </CardTitle>
              <div className="flex flex-wrap items-center gap-2">
                <Badge
                  variant={
                    notificationWs?.connectionStatus === "connected"
                      ? "success"
                      : "warning"
                  }
                >
                  {notificationWs?.connectionStatus === "connected"
                    ? "Live offers connected"
                    : "REST polling fallback"}
                </Badge>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    void offersState.refetchOffers();
                  }}
                >
                  Refresh Offers
                </Button>
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-gutter-md">
              <div className="flex items-start gap-2 rounded border border-border bg-surface-subtle/60 px-3 py-2 text-body-sm text-secondary-text">
                <Info className="mt-0.5 h-4 w-4 shrink-0 text-primary" aria-hidden="true" />
                <span>
                  Offers are loaded from GET /drivers/me/offers. Passenger phone numbers remain masked until in-app contact is added.
                </span>
              </div>

              {offersState.acceptError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{offersState.acceptError}</span>
                </div>
              ) : null}

              {offersState.declineError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{offersState.declineError}</span>
                </div>
              ) : null}

              {activeTrip ? (
                <div
                  role="status"
                  className="flex flex-col justify-between gap-3 rounded border border-primary/30 bg-primary/5 px-4 py-3 sm:flex-row sm:items-center"
                >
                  <div className="space-y-0.5 text-body-sm">
                    <div className="flex items-center gap-2">
                      <span className="text-label-lg text-foreground">
                        Active Trip in Progress
                      </span>
                      <Badge variant="primary">{activeTrip.status}</Badge>
                    </div>
                    <p className="text-secondary-text">
                      {activeTrip.pickup_address ?? "Pickup"} →{" "}
                      {activeTrip.dropoff_address ?? "Dropoff"}
                    </p>
                  </div>
                  <Link
                    to={`/driver/trips/${activeTrip.id}`}
                    className="inline-flex h-9 items-center justify-center gap-1.5 rounded bg-primary px-3.5 text-label-sm text-primary-foreground hover:bg-primary-hover"
                  >
                    <Navigation className="h-4 w-4" aria-hidden="true" />
                    <span>Open Active Trip</span>
                  </Link>
                </div>
              ) : null}

              {offersState.acceptedTrip ? (
                <div
                  role="status"
                  className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-3 py-2 text-body-sm text-success-on-container"
                >
                  <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    Accepted trip {offersState.acceptedTrip.id} (status:{" "}
                    {offersState.acceptedTrip.status}).
                  </span>
                </div>
              ) : null}

              {offersState.offersError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{offersState.offersError}</span>
                </div>
              ) : null}

              {offersState.isLoadingOffers ? (
                <div className="h-24 animate-pulse rounded bg-surface-subtle" aria-busy="true" />
              ) : offersState.offers.length === 0 ? (
                <div className="rounded border border-dashed border-border bg-surface-subtle/40 px-4 py-8 text-center">
                  <p className="text-label-lg text-foreground">
                    {currentAvailability === "online"
                      ? "Listening for Ride Offers"
                      : "No Incoming Ride Offers"}
                  </p>
                  <p className="mt-1 text-body-sm text-secondary-text">
                    {currentAvailability === "online"
                      ? "New dispatch offers will appear here automatically."
                      : "Go online to receive incoming ride offers."}
                  </p>
                </div>
              ) : (
                <div className="flex flex-col gap-gutter-md">
                  {offersState.offers.map((offer) => {
                    const d = offer.dispatch;
                    const isMatched = d?.status === "matched";
                    const isAcceptingThis =
                      offersState.acceptingDispatchId === offer.dispatchId;
                    const isDecliningThis =
                      offersState.decliningDispatchId === offer.dispatchId;
                    const isMutatingOffer =
                      offersState.acceptingDispatchId !== null ||
                      offersState.decliningDispatchId !== null;

                    return (
                      <div
                        key={offer.dispatchId}
                        className="flex flex-col gap-3 rounded border border-border bg-surface p-4"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="font-mono text-label-lg text-foreground">
                              Dispatch {offer.dispatchId}
                            </span>
                            {d ? (
                              <Badge variant={dispatchBadgeVariant(d.status)}>
                                {d.status}
                              </Badge>
                            ) : null}
                            {offer.isExpired ? (
                              <Badge variant="danger">Expired</Badge>
                            ) : offer.secondsRemaining !== null ? (
                              <Badge variant="warning">
                                Expires in {offer.secondsRemaining}s
                              </Badge>
                            ) : null}
                          </div>
                          <span className="text-body-sm text-secondary-text">
                            Received {formatGpsTimestamp(offer.receivedAt)}
                          </span>
                        </div>

                        {offer.isLoading ? (
                          <div className="h-12 animate-pulse rounded bg-surface-subtle" />
                        ) : offer.error ? (
                          <p role="alert" className="text-body-sm text-danger">
                            {offer.error}
                          </p>
                        ) : d ? (
                          <div className="grid grid-cols-1 gap-2 text-body-sm sm:grid-cols-3">
                            <div>
                              <span className="block text-secondary-text">
                                Pickup &amp; Dropoff
                              </span>
                              <span className="text-foreground">
                                {d.pickup_address ?? "Pickup"} →{" "}
                                {d.dropoff_address ?? "Dropoff"}
                              </span>
                              {d.passenger_name ? (
                                <span className="block text-xs text-secondary-text">
                                  Passenger: {d.passenger_name}
                                </span>
                              ) : null}
                            </div>
                            <div>
                              <span className="block text-secondary-text">
                                Distance &amp; Ride Type
                              </span>
                              <span className="text-foreground">
                                {formatDistanceMeters(
                                  d.estimated_distance_meters ??
                                    d.candidate_distance,
                                )}
                                {d.ride_type ? ` • ${d.ride_type}` : ""}
                              </span>
                            </div>
                            <div>
                              <span className="block text-secondary-text">
                                Estimated Fare
                              </span>
                              <span className="font-medium text-foreground">
                                {d.estimated_fare_paise != null
                                  ? formatInrFromPaise(d.estimated_fare_paise)
                                  : "Fare pending"}
                              </span>
                            </div>
                          </div>
                        ) : null}

                        <div className="flex flex-wrap items-center gap-2 pt-1">
                          <Button
                            type="button"
                            size="sm"
                            disabled={
                              !isMatched || offer.isExpired || isMutatingOffer
                            }
                            onClick={() => {
                              void handleAcceptOffer(offer.dispatchId);
                            }}
                          >
                            {isAcceptingThis ? "Accepting..." : "Accept Offer"}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            disabled={isMutatingOffer}
                            onClick={() => {
                              void handleDeclineOffer(offer.dispatchId);
                            }}
                          >
                            {isDecliningThis ? "Declining..." : "Decline Offer"}
                          </Button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </CardContent>
          </Card>

          {/* Live GPS Telemetry Section */}
          <Card>
            <CardHeader className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <CardTitle className="flex items-center gap-2">
                <Navigation className="h-5 w-5 text-primary" aria-hidden="true" />
                GPS Location & WebSocket Telemetry
              </CardTitle>
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={wsStatusBadgeVariant(locationWs.connectionStatus)}>
                  {locationWs.connectionStatus === "connected" ? (
                    <Wifi className="h-3.5 w-3.5" aria-hidden="true" />
                  ) : (
                    <WifiOff className="h-3.5 w-3.5" aria-hidden="true" />
                  )}
                  WS: {locationWs.connectionStatus}
                </Badge>
                {locationWs.restFallbackActive ? (
                  <Badge variant="warning">REST Fallback Active</Badge>
                ) : null}
                {isOnlineOrOnTrip &&
                (locationWs.connectionStatus === "reconnecting" ||
                  locationWs.connectionStatus === "fallback_polling" ||
                  locationWs.connectionStatus === "error") ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={locationWs.reconnectNow}
                  >
                    Reconnect GPS
                  </Button>
                ) : null}
              </div>
            </CardHeader>
            <CardContent className="flex flex-col gap-gutter-md">
              {geolocation.error ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{geolocation.error}</span>
                </div>
              ) : null}

              {locationWs.lastError ? (
                <div
                  role="alert"
                  className="flex items-center gap-2 rounded border border-warning/40 bg-warning-container px-3 py-2 text-body-sm text-warning-on-container"
                >
                  <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{locationWs.lastError}</span>
                </div>
              ) : null}

              <div className="grid grid-cols-1 gap-gutter-md text-body-sm sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded border border-border bg-surface-subtle/50 p-3">
                  <span className="block text-secondary-text">Browser Permission</span>
                  <span className="mt-1 block text-label-lg capitalize text-foreground">
                    {geolocation.permissionStatus}
                  </span>
                </div>
                <div className="rounded border border-border bg-surface-subtle/50 p-3">
                  <span className="block text-secondary-text">GPS Acquisition</span>
                  <span className="mt-1 block text-label-lg capitalize text-foreground">
                    {isOnlineOrOnTrip ? geolocation.acquisitionStatus : "idle (offline)"}
                  </span>
                </div>
                <div className="rounded border border-border bg-surface-subtle/50 p-3">
                  <span className="block text-secondary-text">Accuracy</span>
                  <span className="mt-1 block font-mono text-label-lg text-foreground">
                    {geolocation.reading?.accuracy_meters != null
                      ? `${Math.round(geolocation.reading.accuracy_meters)} m`
                      : "—"}
                  </span>
                </div>
                <div className="rounded border border-border bg-surface-subtle/50 p-3">
                  <span className="block text-secondary-text">Last Confirmed Update</span>
                  <span className="mt-1 block font-mono text-label-lg text-foreground">
                    {formatGpsTimestamp(locationWs.lastAckAt)}
                  </span>
                </div>
              </div>

              {geolocation.reading ? (
                <p className="font-mono text-body-sm text-secondary-text">
                  Coordinates: {geolocation.reading.latitude.toFixed(5)},{" "}
                  {geolocation.reading.longitude.toFixed(5)}
                </p>
              ) : (
                <p className="text-body-sm text-secondary-text">
                  {isOnlineOrOnTrip
                    ? "Waiting for valid browser GPS coordinates..."
                    : "Go online to start browser GPS tracking and live telemetry streaming."}
                </p>
              )}
            </CardContent>
          </Card>

          {/* Earnings & Payouts Summary */}
          <Card>
            <CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2 text-title-md">
                <ShieldCheck className="h-5 w-5 text-primary" aria-hidden="true" />
                Earnings &amp; Payouts
              </CardTitle>
              <div className="flex flex-wrap items-center gap-3 text-body-sm">
                <Link
                  to="/driver/trips"
                  className="font-medium text-primary hover:underline"
                >
                  Trip History
                </Link>
                <Link
                  to="/driver/earnings"
                  className="font-medium text-primary hover:underline"
                >
                  Earnings Ledger
                </Link>
                <Link
                  to="/driver/payouts"
                  className="font-medium text-primary hover:underline"
                >
                  Payouts
                </Link>
              </div>
            </CardHeader>
            <CardContent>
              {isEarningsLoading ? (
                <p className="text-body-sm text-secondary-text">
                  Loading earnings summary...
                </p>
              ) : isEarningsError ? (
                <p className="text-body-sm text-secondary-text">
                  Earnings summary is temporarily unavailable.
                </p>
              ) : earningsSummary ? (
                <div className="grid grid-cols-1 gap-gutter-md text-body-sm sm:grid-cols-3">
                  <div className="rounded border border-border bg-surface-subtle/50 p-3">
                    <span className="block text-secondary-text">Available Balance</span>
                    <span className="mt-1 block text-label-lg tabular-nums text-foreground">
                      {formatInrFromPaise(earningsSummary.available_balance_paise)}
                    </span>
                  </div>
                  <div className="rounded border border-border bg-surface-subtle/50 p-3">
                    <span className="block text-secondary-text">Pending Earnings</span>
                    <span className="mt-1 block text-label-lg tabular-nums text-foreground">
                      {formatInrFromPaise(earningsSummary.pending_earnings_paise)}
                    </span>
                  </div>
                  <div className="rounded border border-border bg-surface-subtle/50 p-3">
                    <span className="block text-secondary-text">Lifetime Earned</span>
                    <span className="mt-1 block text-label-lg tabular-nums text-foreground">
                      {formatInrFromPaise(earningsSummary.lifetime_earned_paise)}
                    </span>
                  </div>
                </div>
              ) : null}
            </CardContent>
          </Card>
        </>
      ) : null}
    </div>
  );
}
