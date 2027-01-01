import { useEffect, useMemo, useRef, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { AlertCircle, ArrowLeft, Car, MapPin, Users } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useAuth } from "@/auth/AuthContext";
import { CoordinatePickerMap } from "@/components/passenger/CoordinatePickerMap";
import { FareQuoteCard } from "@/components/passenger/FareQuoteCard";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCreateRideMutation,
  useFareEstimateQuery,
  usePassengerProfileQuery,
  useSavedPlacesQuery,
} from "@/hooks/passenger";
import { isValidLatLng } from "@/lib/mapConfig";
import {
  BENGALURU_LOCATION_PRESETS,
  type LocationPreset,
} from "@/lib/passengerPresets";
import { cn } from "@/lib/utils";
import {
  extractApiErrorMessage,
  rideBookingFormSchema,
  type RideBookingFormValues,
} from "@/lib/validation";
import type {
  FareEstimateRequest,
  RideType,
  SavedPlaceRead,
} from "@/types/passenger";

const RIDE_TYPE_OPTIONS: ReadonlyArray<{
  value: RideType;
  label: string;
  capacityLabel: string;
}> = [
  { value: "standard", label: "Standard", capacityLabel: "Up to 4" },
  { value: "premium", label: "Premium", capacityLabel: "Up to 4" },
  { value: "xl", label: "XL", capacityLabel: "Up to 6" },
];

export function BookRidePage() {
  const { user: authUser } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const presetFromNav = (
    location.state as { destinationPreset?: LocationPreset } | null | undefined
  )?.destinationPreset;

  const { data: profile } = usePassengerProfileQuery();
  const savedPlacesQuery = useSavedPlacesQuery(
    { limit: 50, offset: 0 },
    Boolean(authUser)
  );
  const createRideMutation = useCreateRideMutation();
  const submittingRef = useRef(false);

  const pickupParam = searchParams.get("pickup")?.trim() || "";
  const dropoffParam = searchParams.get("dropoff")?.trim() || "";
  const pickupIdParam = searchParams.get("pickupId")?.trim() || "";
  const dropoffIdParam = searchParams.get("dropoffId")?.trim() || "";
  const rideTypeParam = searchParams.get("rideType")?.trim() || "";

  const matchedPickupPreset =
    (pickupIdParam
      ? BENGALURU_LOCATION_PRESETS.find((preset) => preset.id === pickupIdParam)
      : undefined) ??
    (pickupParam
      ? BENGALURU_LOCATION_PRESETS.find(
          (preset) =>
            preset.address.toLowerCase() === pickupParam.toLowerCase() ||
            preset.label.toLowerCase() === pickupParam.toLowerCase()
        )
      : undefined);

  const matchedDropoffPreset =
    (dropoffIdParam
      ? BENGALURU_LOCATION_PRESETS.find((preset) => preset.id === dropoffIdParam)
      : undefined) ??
    (dropoffParam
      ? BENGALURU_LOCATION_PRESETS.find(
          (preset) =>
            preset.address.toLowerCase() === dropoffParam.toLowerCase() ||
            preset.label.toLowerCase() === dropoffParam.toLowerCase()
        )
      : undefined);

  const defaultPickup = matchedPickupPreset ?? BENGALURU_LOCATION_PRESETS[0];
  const defaultDropoff =
    matchedDropoffPreset ?? presetFromNav ?? BENGALURU_LOCATION_PRESETS[1];
  const initialRideType: RideType =
    rideTypeParam === "premium" || rideTypeParam === "xl"
      ? rideTypeParam
      : "standard";

  const [selectedPickupPlaceId, setSelectedPickupPlaceId] = useState("");
  const [selectedDropoffPlaceId, setSelectedDropoffPlaceId] = useState("");
  const [submitError, setSubmitError] = useState<{
    message: string;
    needsProfile?: boolean;
    hasActiveRide?: boolean;
  } | null>(null);

  const {
    register,
    handleSubmit,
    setValue,
    watch,
    formState: { errors },
  } = useForm<RideBookingFormValues>({
    resolver: zodResolver(rideBookingFormSchema),
    defaultValues: {
      pickup_address: pickupParam || defaultPickup.address,
      pickup_latitude: defaultPickup.latitude,
      pickup_longitude: defaultPickup.longitude,
      dropoff_address: dropoffParam || defaultDropoff.address,
      dropoff_latitude: defaultDropoff.latitude,
      dropoff_longitude: defaultDropoff.longitude,
      ride_type: initialRideType,
      passenger_count: 1,
    },
  });

  const pickupLat = watch("pickup_latitude");
  const pickupLng = watch("pickup_longitude");
  const dropoffLat = watch("dropoff_latitude");
  const dropoffLng = watch("dropoff_longitude");
  const rideType = watch("ride_type");

  const immediateEstimateRequest = useMemo<FareEstimateRequest | null>(() => {
    const validCoords =
      Number.isFinite(pickupLat) &&
      Number.isFinite(pickupLng) &&
      Number.isFinite(dropoffLat) &&
      Number.isFinite(dropoffLng) &&
      pickupLat >= -90 &&
      pickupLat <= 90 &&
      dropoffLat >= -90 &&
      dropoffLat <= 90 &&
      pickupLng >= -180 &&
      pickupLng <= 180 &&
      dropoffLng >= -180 &&
      dropoffLng <= 180 &&
      (pickupLat !== dropoffLat || pickupLng !== dropoffLng);

    if (!validCoords) {
      return null;
    }

    return {
      pickup_latitude: pickupLat,
      pickup_longitude: pickupLng,
      dropoff_latitude: dropoffLat,
      dropoff_longitude: dropoffLng,
      ride_type: rideType,
    };
  }, [pickupLat, pickupLng, dropoffLat, dropoffLng, rideType]);

  const [debouncedEstimateReq, setDebouncedEstimateReq] =
    useState<FareEstimateRequest | null>(immediateEstimateRequest);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedEstimateReq(immediateEstimateRequest);
    }, 250);
    return () => clearTimeout(timer);
  }, [immediateEstimateRequest]);

  const fareQuery = useFareEstimateQuery(debouncedEstimateReq);

  const validSavedPlaces = useMemo<SavedPlaceRead[]>(
    () =>
      (savedPlacesQuery.data?.items ?? []).filter((place) =>
        isValidLatLng(place.latitude, place.longitude)
      ),
    [savedPlacesQuery.data?.items]
  );

  // Clear deleted/unavailable selection IDs on refetch without overwriting manual form fields.
  useEffect(() => {
    if (
      selectedPickupPlaceId &&
      !validSavedPlaces.some((place) => place.id === selectedPickupPlaceId)
    ) {
      setSelectedPickupPlaceId("");
    }
    if (
      selectedDropoffPlaceId &&
      !validSavedPlaces.some((place) => place.id === selectedDropoffPlaceId)
    ) {
      setSelectedDropoffPlaceId("");
    }
  }, [validSavedPlaces, selectedPickupPlaceId, selectedDropoffPlaceId]);

  const applySavedPlace = (target: "pickup" | "dropoff", placeId: string) => {
    if (!placeId) {
      if (target === "pickup") {
        setSelectedPickupPlaceId("");
      } else {
        setSelectedDropoffPlaceId("");
      }
      return;
    }
    const place = validSavedPlaces.find((item) => item.id === placeId);
    if (!place) {
      return;
    }
    if (target === "pickup") {
      setSelectedPickupPlaceId(place.id);
      setValue("pickup_address", place.address, { shouldValidate: true });
      setValue("pickup_latitude", place.latitude, { shouldValidate: true });
      setValue("pickup_longitude", place.longitude, { shouldValidate: true });
    } else {
      setSelectedDropoffPlaceId(place.id);
      setValue("dropoff_address", place.address, { shouldValidate: true });
      setValue("dropoff_latitude", place.latitude, { shouldValidate: true });
      setValue("dropoff_longitude", place.longitude, { shouldValidate: true });
    }
  };

  const applyDestinationPreset = (preset: LocationPreset) => {
    setSelectedDropoffPlaceId("");
    setValue("dropoff_address", preset.address, { shouldValidate: true });
    setValue("dropoff_latitude", preset.latitude, { shouldValidate: true });
    setValue("dropoff_longitude", preset.longitude, { shouldValidate: true });
  };

  const onSubmit = async (values: RideBookingFormValues) => {
    if (submittingRef.current || createRideMutation.isPending) {
      return;
    }
    submittingRef.current = true;
    setSubmitError(null);
    try {
      const validFareQuoteId =
        fareQuery.data &&
        fareQuery.data.ride_type === values.ride_type &&
        Date.parse(fareQuery.data.expires_at) > Date.now()
          ? fareQuery.data.id
          : undefined;
      const ride = await createRideMutation.mutateAsync({
        ...values,
        ...(validFareQuoteId ? { fare_quote_id: validFareQuoteId } : {}),
      });
      navigate(`/passenger/rides/${ride.id}/finding`, { replace: true });
    } catch (error) {
      submittingRef.current = false;
      const message = extractApiErrorMessage(
        error,
        "Unable to create ride request. Please verify your details."
      );
      const lower = message.toLowerCase();
      setSubmitError({
        message,
        needsProfile: lower.includes("profile") || lower.includes("phone"),
        hasActiveRide: lower.includes("active"),
      });
    }
  };

  const missingPhonePrerequisite =
    profile === null || (profile !== undefined && !profile.phone_number);

  return (
    <div className="flex flex-col gap-gutter-lg">
      <div className="flex flex-col justify-between gap-2 sm:flex-row sm:items-center">
        <div>
          <Link
            to="/passenger"
            className="inline-flex items-center gap-1.5 text-label-sm text-secondary-text hover:text-foreground"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>Back to Dashboard</span>
          </Link>
          <h1 className="mt-1 text-headline-lg text-foreground">Book a Ride</h1>
          <p className="text-body-md text-secondary-text">
            Enter pickup and destination coordinates to get a backend fare
            estimate and request a ride.
          </p>
        </div>
      </div>

      {missingPhonePrerequisite ? (
        <div
          role="status"
          className="flex flex-col justify-between gap-gutter-sm rounded-md border border-warning/30 bg-warning-container p-gutter-md sm:flex-row sm:items-center"
        >
          <span className="text-body-sm text-warning-on-container">
            A passenger profile with a verified E.164 phone number is required
            before requesting a ride.
          </span>
          <Link
            to="/passenger/profile"
            className="inline-flex shrink-0 items-center justify-center rounded border border-warning/40 bg-surface px-3 py-1.5 text-label-sm text-foreground hover:bg-surface-subtle"
          >
            Complete Profile
          </Link>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-gutter-lg lg:grid-cols-12">
        {/* Left Column: Booking Form */}
        <div className="flex flex-col gap-gutter-md lg:col-span-5">
          <Card>
            <CardHeader>
              <CardTitle>Route &amp; Ride Details</CardTitle>
            </CardHeader>
            <CardContent>
              <form
                noValidate
                onSubmit={handleSubmit(onSubmit)}
                className="flex flex-col gap-gutter-md"
              >
                {submitError ? (
                  <div
                    role="alert"
                    className="flex flex-col gap-2 rounded border border-danger/20 bg-danger-container p-gutter-md text-body-sm text-danger-on-container"
                  >
                    <div className="flex items-start gap-2">
                      <AlertCircle
                        className="mt-0.5 h-4 w-4 shrink-0"
                        aria-hidden="true"
                      />
                      <span>{submitError.message}</span>
                    </div>
                    {submitError.needsProfile ? (
                      <Link
                        to="/passenger/profile"
                        className="text-label-sm underline"
                      >
                        Go to Passenger Profile &rarr;
                      </Link>
                    ) : null}
                    {submitError.hasActiveRide ? (
                      <Link
                        to="/passenger"
                        className="text-label-sm underline"
                      >
                        View Active Ride on Dashboard &rarr;
                      </Link>
                    ) : null}
                  </div>
                ) : null}

                {/* Pickup */}
                <div className="space-y-2 rounded border border-border bg-surface-subtle/50 p-3">
                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="book-pickup-saved-place"
                      className="flex items-center gap-1.5 text-label-sm text-secondary-text"
                    >
                      <MapPin className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                      <span>Saved pickup place</span>
                    </label>
                    <select
                      id="book-pickup-saved-place"
                      value={selectedPickupPlaceId}
                      disabled={savedPlacesQuery.isLoading || savedPlacesQuery.isError}
                      onChange={(e) => applySavedPlace("pickup", e.target.value)}
                      className="h-9 w-full rounded border border-border bg-surface px-2.5 text-body-sm text-foreground focus:border-primary focus:outline-none disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <option value="">
                        {savedPlacesQuery.isLoading
                          ? "Loading saved places..."
                          : validSavedPlaces.length === 0
                            ? "No saved places (manual entry)"
                            : "Choose a saved place (manual entry)"}
                      </option>
                      {validSavedPlaces.map((place) => (
                        <option key={place.id} value={place.id}>
                          {place.label} — {place.address}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="book-pickup-address"
                      className="text-label-sm text-foreground"
                    >
                      Pickup address
                    </label>
                    <input
                      id="book-pickup-address"
                      type="text"
                      aria-invalid={errors.pickup_address ? "true" : undefined}
                      className={cn(
                        "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground focus:outline-none focus:ring-2",
                        errors.pickup_address
                          ? "border-danger focus:ring-danger-container"
                          : "border-border focus:border-primary focus:ring-primary-container"
                      )}
                      {...register("pickup_address", {
                        onChange: () => setSelectedPickupPlaceId(""),
                      })}
                    />
                    {errors.pickup_address ? (
                      <p className="text-body-sm text-danger">
                        {errors.pickup_address.message}
                      </p>
                    ) : null}
                  </div>

                  <div className="grid grid-cols-2 gap-2">
                    <div className="flex flex-col gap-1">
                      <label
                        htmlFor="book-pickup-lat"
                        className="text-label-sm text-secondary-text"
                      >
                        Pickup latitude
                      </label>
                      <input
                        id="book-pickup-lat"
                        type="number"
                        step="any"
                        aria-invalid={errors.pickup_latitude ? "true" : undefined}
                        className="w-full rounded border border-border bg-surface px-2.5 py-1.5 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none"
                        {...register("pickup_latitude", {
                          valueAsNumber: true,
                          onChange: () => setSelectedPickupPlaceId(""),
                        })}
                      />
                      {errors.pickup_latitude ? (
                        <p className="text-body-sm text-danger">
                          {errors.pickup_latitude.message}
                        </p>
                      ) : null}
                    </div>
                    <div className="flex flex-col gap-1">
                      <label
                        htmlFor="book-pickup-lng"
                        className="text-label-sm text-secondary-text"
                      >
                        Pickup longitude
                      </label>
                      <input
                        id="book-pickup-lng"
                        type="number"
                        step="any"
                        aria-invalid={
                          errors.pickup_longitude ? "true" : undefined
                        }
                        className="w-full rounded border border-border bg-surface px-2.5 py-1.5 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none"
                        {...register("pickup_longitude", {
                          valueAsNumber: true,
                          onChange: () => setSelectedPickupPlaceId(""),
                        })}
                      />
                      {errors.pickup_longitude ? (
                        <p className="text-body-sm text-danger">
                          {errors.pickup_longitude.message}
                        </p>
                      ) : null}
                    </div>
                  </div>
                </div>

                {/* Drop-off */}
                <div className="space-y-2 rounded border border-border bg-surface-subtle/50 p-3">
                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="book-dropoff-saved-place"
                      className="flex items-center gap-1.5 text-label-sm text-secondary-text"
                    >
                      <MapPin className="h-3.5 w-3.5 text-primary" aria-hidden="true" />
                      <span>Saved destination place</span>
                    </label>
                    <select
                      id="book-dropoff-saved-place"
                      value={selectedDropoffPlaceId}
                      disabled={savedPlacesQuery.isLoading || savedPlacesQuery.isError}
                      onChange={(e) => applySavedPlace("dropoff", e.target.value)}
                      className="h-9 w-full rounded border border-border bg-surface px-2.5 text-body-sm text-foreground focus:border-primary focus:outline-none disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <option value="">
                        {savedPlacesQuery.isLoading
                          ? "Loading saved places..."
                          : validSavedPlaces.length === 0
                            ? "No saved places (manual entry)"
                            : "Choose a saved place (manual entry)"}
                      </option>
                      {validSavedPlaces.map((place) => (
                        <option key={place.id} value={place.id}>
                          {place.label} — {place.address}
                        </option>
                      ))}
                    </select>
                    {savedPlacesQuery.isError ? (
                      <p
                        aria-live="polite"
                        className="text-body-sm text-secondary-text"
                      >
                        Saved places could not be loaded. You can still enter
                        addresses manually or use presets.
                      </p>
                    ) : !savedPlacesQuery.isLoading && validSavedPlaces.length === 0 ? (
                      <p className="text-body-sm text-secondary-text">
                        No saved places yet.{" "}
                        <Link
                          to="/passenger/saved-places"
                          className="text-primary underline"
                        >
                          Manage saved places
                        </Link>
                      </p>
                    ) : null}
                  </div>

                  <div className="flex flex-col gap-1">
                    <label
                      htmlFor="book-dropoff-address"
                      className="text-label-sm text-foreground"
                    >
                      Destination address
                    </label>
                    <input
                      id="book-dropoff-address"
                      type="text"
                      aria-invalid={errors.dropoff_address ? "true" : undefined}
                      className={cn(
                        "w-full rounded border bg-surface px-3 py-2 text-body-md text-foreground focus:outline-none focus:ring-2",
                        errors.dropoff_address
                          ? "border-danger focus:ring-danger-container"
                          : "border-border focus:border-primary focus:ring-primary-container"
                      )}
                      {...register("dropoff_address", {
                        onChange: () => setSelectedDropoffPlaceId(""),
                      })}
                    />
                    {errors.dropoff_address ? (
                      <p className="text-body-sm text-danger">
                        {errors.dropoff_address.message}
                      </p>
                    ) : null}
                  </div>

                  <div className="grid grid-cols-2 gap-2">
                    <div className="flex flex-col gap-1">
                      <label
                        htmlFor="book-dropoff-lat"
                        className="text-label-sm text-secondary-text"
                      >
                        Destination latitude
                      </label>
                      <input
                        id="book-dropoff-lat"
                        type="number"
                        step="any"
                        aria-invalid={
                          errors.dropoff_latitude ? "true" : undefined
                        }
                        className="w-full rounded border border-border bg-surface px-2.5 py-1.5 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none"
                        {...register("dropoff_latitude", {
                          valueAsNumber: true,
                          onChange: () => setSelectedDropoffPlaceId(""),
                        })}
                      />
                      {errors.dropoff_latitude ? (
                        <p className="text-body-sm text-danger">
                          {errors.dropoff_latitude.message}
                        </p>
                      ) : null}
                    </div>
                    <div className="flex flex-col gap-1">
                      <label
                        htmlFor="book-dropoff-lng"
                        className="text-label-sm text-secondary-text"
                      >
                        Destination longitude
                      </label>
                      <input
                        id="book-dropoff-lng"
                        type="number"
                        step="any"
                        aria-invalid={
                          errors.dropoff_longitude ? "true" : undefined
                        }
                        className="w-full rounded border border-border bg-surface px-2.5 py-1.5 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none"
                        {...register("dropoff_longitude", {
                          valueAsNumber: true,
                          onChange: () => setSelectedDropoffPlaceId(""),
                        })}
                      />
                      {errors.dropoff_longitude ? (
                        <p className="text-body-sm text-danger">
                          {errors.dropoff_longitude.message}
                        </p>
                      ) : null}
                    </div>
                  </div>

                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {BENGALURU_LOCATION_PRESETS.slice(1).map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        onClick={() => applyDestinationPreset(preset)}
                        className="rounded-full border border-border bg-surface px-2.5 py-1 text-label-sm text-surface-on-subtle hover:bg-surface-subtle"
                      >
                        {preset.label}
                      </button>
                    ))}
                  </div>
                </div>

                {/* Ride Type & Passenger Count */}
                <div className="flex flex-col gap-1.5">
                  <span className="text-label-sm text-foreground">
                    Ride type
                  </span>
                  <div className="grid grid-cols-3 gap-2">
                    {RIDE_TYPE_OPTIONS.map((option) => (
                      <button
                        key={option.value}
                        type="button"
                        aria-pressed={rideType === option.value}
                        onClick={() =>
                          setValue("ride_type", option.value, {
                            shouldValidate: true,
                          })
                        }
                        className={cn(
                          "flex flex-col items-center rounded border px-2 py-2 text-center transition-colors duration-state",
                          rideType === option.value
                            ? "border-primary bg-primary-container/40 text-primary-on-container"
                            : "border-border bg-surface text-foreground hover:bg-surface-subtle"
                        )}
                      >
                        <Car className="mb-1 h-4 w-4" aria-hidden="true" />
                        <span className="text-label-sm">{option.label}</span>
                        <span className="text-body-sm text-secondary-text">
                          {option.capacityLabel}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>

                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="book-passenger-count"
                    className="flex items-center gap-1.5 text-label-sm text-foreground"
                  >
                    <Users className="h-4 w-4 text-secondary-text" aria-hidden="true" />
                    <span>Passenger count</span>
                  </label>
                  <input
                    id="book-passenger-count"
                    type="number"
                    min={1}
                    max={6}
                    aria-invalid={errors.passenger_count ? "true" : undefined}
                    className="w-full rounded border border-border bg-surface px-3 py-2 text-body-md text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary-container"
                    {...register("passenger_count", { valueAsNumber: true })}
                  />
                  {errors.passenger_count ? (
                    <p className="text-body-sm text-danger">
                      {errors.passenger_count.message}
                    </p>
                  ) : null}
                </div>

                <Button
                  type="submit"
                  disabled={createRideMutation.isPending}
                  className="w-full py-2.5"
                >
                  {createRideMutation.isPending
                    ? "Creating ride request..."
                    : "Confirm & Request Ride"}
                </Button>
              </form>
            </CardContent>
          </Card>
        </div>

        {/* Right Column: Map Picker & Backend Fare Breakdown */}
        <div className="flex flex-col gap-gutter-lg lg:col-span-7">
          <CoordinatePickerMap
            pickupLat={pickupLat}
            pickupLng={pickupLng}
            dropoffLat={dropoffLat}
            dropoffLng={dropoffLng}
            onSelectPickup={(lat, lng) => {
              setSelectedPickupPlaceId("");
              setValue("pickup_latitude", lat, { shouldValidate: true });
              setValue("pickup_longitude", lng, { shouldValidate: true });
            }}
            onSelectDropoff={(lat, lng) => {
              setSelectedDropoffPlaceId("");
              setValue("dropoff_latitude", lat, { shouldValidate: true });
              setValue("dropoff_longitude", lng, { shouldValidate: true });
            }}
          />

          <FareQuoteCard
            quote={fareQuery.data}
            isLoading={fareQuery.isLoading}
            isFetching={fareQuery.isFetching}
            error={fareQuery.error}
            onRefresh={() => {
              void fareQuery.refetch();
            }}
          />
        </div>
      </div>
    </div>
  );
}
