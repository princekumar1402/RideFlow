import { useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import axios from "axios";
import { AlertCircle, AlertTriangle, Car, CheckCircle2, Plus } from "lucide-react";
import { useForm } from "react-hook-form";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { DriverKycDocumentSection } from "@/components/driver/DriverKycDocumentSection";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCreateDriverVehicleMutation,
  useDeactivateDriverVehicleMutation,
  useDriverProfileQuery,
  useDriverVehiclesQuery,
  usePatchDriverVehicleMutation,
  useSetPrimaryDriverVehicleMutation,
} from "@/hooks/driver";
import { type VehicleFormValues, vehicleFormSchema } from "@/lib/driverValidation";
import { extractApiErrorMessage } from "@/lib/validation";
import type { VehicleRead } from "@/types/driver";

function verificationBadgeVariant(status: VehicleRead["verification_status"]) {
  switch (status) {
    case "verified":
      return "success" as const;
    case "rejected":
    case "suspended":
      return "danger" as const;
    default:
      return "warning" as const;
  }
}

export function VehicleManagementPage() {
  const [includeInactive, setIncludeInactive] = useState(false);
  const [formMode, setFormMode] = useState<"closed" | "add" | "edit">("closed");
  const [editingVehicle, setEditingVehicle] = useState<VehicleRead | null>(null);
  const [editReviewConfirmed, setEditReviewConfirmed] = useState(false);
  const [confirmDeactivateId, setConfirmDeactivateId] = useState<string | null>(null);
  const [actionSuccess, setActionSuccess] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const {
    data: profile,
    isLoading: isProfileLoading,
    isError: isProfileError,
    error: profileError,
  } = useDriverProfileQuery(true);

  const isMissingProfile =
    isProfileError &&
    axios.isAxiosError(profileError) &&
    profileError.response?.status === 404;

  const {
    data: vehiclesData,
    isLoading: isVehiclesLoading,
    isError: isVehiclesError,
    error: vehiclesError,
    refetch: refetchVehicles,
  } = useDriverVehiclesQuery(includeInactive, Boolean(profile));

  const createMutation = useCreateDriverVehicleMutation();
  const patchMutation = usePatchDriverVehicleMutation();
  const setPrimaryMutation = useSetPrimaryDriverVehicleMutation();
  const deactivateMutation = useDeactivateDriverVehicleMutation();

  const {
    register,
    handleSubmit,
    reset,
    formState: { errors },
  } = useForm<VehicleFormValues>({
    resolver: zodResolver(vehicleFormSchema),
    defaultValues: {
      make: "",
      model: "",
      year: 2022,
      color: "",
      vehicle_type: "sedan",
      registration_number: "",
      seating_capacity: 4,
      vin: "",
    },
  });

  const openAddForm = () => {
    setActionError(null);
    setActionSuccess(null);
    setEditingVehicle(null);
    setEditReviewConfirmed(false);
    reset({
      make: "",
      model: "",
      year: 2022,
      color: "",
      vehicle_type: "sedan",
      registration_number: "",
      seating_capacity: 4,
      vin: "",
    });
    setFormMode("add");
  };

  const openEditForm = (vehicle: VehicleRead) => {
    setActionError(null);
    setActionSuccess(null);
    setEditingVehicle(vehicle);
    setEditReviewConfirmed(false);
    reset({
      make: vehicle.make,
      model: vehicle.model,
      year: vehicle.year,
      color: vehicle.color,
      vehicle_type: vehicle.vehicle_type,
      registration_number: vehicle.registration_number,
      seating_capacity: vehicle.seating_capacity,
      vin: vehicle.vin ?? "",
    });
    setFormMode("edit");
  };

  const onSubmitVehicle = async (values: VehicleFormValues) => {
    setActionError(null);
    setActionSuccess(null);

    if (formMode === "edit" && editingVehicle && !editReviewConfirmed) {
      setActionError(
        "Please confirm that editing vehicle details resets verification status to PENDING.",
      );
      return;
    }

    const normalizedVin = values.vin ? values.vin : null;

    try {
      if (formMode === "add") {
        await createMutation.mutateAsync({
          make: values.make,
          model: values.model,
          year: values.year,
          color: values.color,
          vehicle_type: values.vehicle_type,
          registration_number: values.registration_number,
          seating_capacity: values.seating_capacity,
          vin: normalizedVin,
        });
        setActionSuccess("Vehicle registered.");
      } else if (formMode === "edit" && editingVehicle) {
        await patchMutation.mutateAsync({
          vehicleId: editingVehicle.id,
          payload: {
            make: values.make,
            model: values.model,
            year: values.year,
            color: values.color,
            vehicle_type: values.vehicle_type,
            registration_number: values.registration_number,
            seating_capacity: values.seating_capacity,
            vin: normalizedVin,
          },
        });
        setActionSuccess("Vehicle updated and queued for re-verification.");
      }
      setFormMode("closed");
      setEditingVehicle(null);
      setEditReviewConfirmed(false);
    } catch (err) {
      setActionError(extractApiErrorMessage(err, "Unable to save vehicle."));
    }
  };

  const handleSetPrimary = async (vehicleId: string) => {
    setActionError(null);
    setActionSuccess(null);
    try {
      await setPrimaryMutation.mutateAsync(vehicleId);
      setActionSuccess("Primary vehicle updated.");
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to set primary vehicle."),
      );
    }
  };

  const handleDeactivate = async (vehicleId: string) => {
    setActionError(null);
    setActionSuccess(null);
    try {
      await deactivateMutation.mutateAsync(vehicleId);
      setConfirmDeactivateId(null);
      setActionSuccess("Vehicle deactivated.");
    } catch (err) {
      setActionError(
        extractApiErrorMessage(err, "Unable to deactivate vehicle."),
      );
    }
  };

  const items = vehiclesData?.items ?? [];
  const isSubmitting = createMutation.isPending || patchMutation.isPending;

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-gutter-lg">
      <div className="flex flex-col gap-gutter-md sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-headline-md text-foreground">Vehicle Management</h1>
          <p className="text-body-md text-secondary-text">
            Register vehicles, select your primary vehicle, and track verification status.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <label className="flex items-center gap-2 text-body-sm text-secondary-text">
            <input
              type="checkbox"
              checked={includeInactive}
              onChange={(e) => setIncludeInactive(e.target.checked)}
            />
            <span>Include inactive</span>
          </label>
          <Button
            type="button"
            disabled={!profile}
            onClick={openAddForm}
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            Add Vehicle
          </Button>
        </div>
      </div>

      {actionError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded border border-danger/30 bg-danger-container px-3 py-2 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{actionError}</span>
        </div>
      ) : null}

      {actionSuccess ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded border border-success/30 bg-success-container px-3 py-2 text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{actionSuccess}</span>
        </div>
      ) : null}

      {formMode !== "closed" ? (
        <Card>
          <CardHeader>
            <CardTitle>
              {formMode === "add" ? "Register New Vehicle" : "Edit Vehicle Details"}
            </CardTitle>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={(e) => {
                void handleSubmit(onSubmitVehicle)(e);
              }}
              className="flex flex-col gap-gutter-md"
              noValidate
            >
              <div className="grid grid-cols-1 gap-gutter-md sm:grid-cols-2 lg:grid-cols-4">
                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-make" className="text-label-md text-foreground">
                    Make
                  </label>
                  <input
                    id="veh-make"
                    type="text"
                    placeholder="Hyundai"
                    className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                    {...register("make")}
                  />
                  {errors.make ? (
                    <span className="text-body-sm text-danger">{errors.make.message}</span>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-model" className="text-label-md text-foreground">
                    Model
                  </label>
                  <input
                    id="veh-model"
                    type="text"
                    placeholder="Aura SX"
                    className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                    {...register("model")}
                  />
                  {errors.model ? (
                    <span className="text-body-sm text-danger">{errors.model.message}</span>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-year" className="text-label-md text-foreground">
                    Year
                  </label>
                  <input
                    id="veh-year"
                    type="number"
                    className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                    {...register("year")}
                  />
                  {errors.year ? (
                    <span className="text-body-sm text-danger">{errors.year.message}</span>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-color" className="text-label-md text-foreground">
                    Color
                  </label>
                  <input
                    id="veh-color"
                    type="text"
                    placeholder="White"
                    className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                    {...register("color")}
                  />
                  {errors.color ? (
                    <span className="text-body-sm text-danger">{errors.color.message}</span>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-type" className="text-label-md text-foreground">
                    Vehicle Type
                  </label>
                  <select
                    id="veh-type"
                    className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                    {...register("vehicle_type")}
                  >
                    <option value="sedan">Sedan</option>
                    <option value="hatchback">Hatchback</option>
                    <option value="suv">SUV</option>
                    <option value="van">Van</option>
                  </select>
                </div>

                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-reg" className="text-label-md text-foreground">
                    Registration Number
                  </label>
                  <input
                    id="veh-reg"
                    type="text"
                    placeholder="KA-01-MN-4821"
                    className="h-10 rounded border border-border bg-surface px-3 font-mono text-body-md text-foreground"
                    {...register("registration_number")}
                  />
                  {errors.registration_number ? (
                    <span className="text-body-sm text-danger">
                      {errors.registration_number.message}
                    </span>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-seats" className="text-label-md text-foreground">
                    Seating Capacity
                  </label>
                  <input
                    id="veh-seats"
                    type="number"
                    min={1}
                    max={8}
                    className="h-10 rounded border border-border bg-surface px-3 text-body-md text-foreground"
                    {...register("seating_capacity")}
                  />
                  {errors.seating_capacity ? (
                    <span className="text-body-sm text-danger">
                      {errors.seating_capacity.message}
                    </span>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1">
                  <label htmlFor="veh-vin" className="text-label-md text-foreground">
                    VIN (Optional)
                  </label>
                  <input
                    id="veh-vin"
                    type="text"
                    placeholder="17-char ISO 3779"
                    className="h-10 rounded border border-border bg-surface px-3 font-mono text-body-md text-foreground"
                    {...register("vin")}
                  />
                  {errors.vin ? (
                    <span className="text-body-sm text-danger">{errors.vin.message}</span>
                  ) : null}
                </div>
              </div>

              {formMode === "edit" ? (
                <div
                  role="alert"
                  className="flex flex-col gap-2 rounded border border-warning/40 bg-warning-container p-3 text-body-sm text-warning-on-container"
                >
                  <div className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                      Warning: Editing vehicle details resets its verification status to PENDING until re-verified by an admin.
                    </span>
                  </div>
                  <label className="flex items-center gap-2 font-medium">
                    <input
                      type="checkbox"
                      checked={editReviewConfirmed}
                      onChange={(e) => setEditReviewConfirmed(e.target.checked)}
                    />
                    <span>I understand this vehicle will require re-verification.</span>
                  </label>
                </div>
              ) : null}

              <div className="flex flex-wrap items-center gap-2">
                <Button type="submit" disabled={isSubmitting}>
                  {isSubmitting
                    ? "Saving..."
                    : formMode === "add"
                      ? "Save Vehicle"
                      : "Save Changes"}
                </Button>
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => {
                    setFormMode("closed");
                    setEditingVehicle(null);
                  }}
                >
                  Cancel
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {isProfileLoading || isVehiclesLoading ? (
        <div className="grid grid-cols-1 gap-gutter-md md:grid-cols-2" aria-busy="true">
          <div className="h-44 animate-pulse rounded bg-surface-subtle" />
          <div className="h-44 animate-pulse rounded bg-surface-subtle" />
        </div>
      ) : isMissingProfile ? (
        <Card>
          <CardContent className="flex flex-col items-start gap-3 py-6">
            <p className="text-body-md text-secondary-text">
              Create your driver onboarding profile before adding vehicles.
            </p>
            <Link to="/driver/onboarding">
              <Button type="button">Go to Onboarding</Button>
            </Link>
          </CardContent>
        </Card>
      ) : isVehiclesError ? (
        <div
          role="alert"
          className="flex flex-col items-start gap-3 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
        >
          <span>
            {extractApiErrorMessage(vehiclesError, "Unable to load vehicles.")}
          </span>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => {
              void refetchVehicles();
            }}
          >
            Retry
          </Button>
        </div>
      ) : items.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center justify-center gap-2 py-10 text-center">
            <Car className="h-8 w-8 text-secondary-text" aria-hidden="true" />
            <p className="text-label-lg text-foreground">No vehicles registered</p>
            <p className="text-body-sm text-secondary-text">
              Add your first vehicle to become eligible for driver dispatch.
            </p>
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-gutter-md md:grid-cols-2">
          {items.map((vehicle) => (
            <Card key={vehicle.id}>
              <CardHeader className="flex flex-row items-start justify-between gap-2">
                <div>
                  <CardTitle>
                    {vehicle.make} {vehicle.model}
                  </CardTitle>
                  <p className="font-mono text-body-sm text-secondary-text">
                    {vehicle.registration_number}
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {vehicle.is_primary ? <Badge variant="primary">Primary</Badge> : null}
                  <Badge variant={verificationBadgeVariant(vehicle.verification_status)}>
                    {vehicle.verification_status}
                  </Badge>
                  {!vehicle.is_active ? <Badge variant="neutral">Inactive</Badge> : null}
                </div>
              </CardHeader>
              <CardContent className="flex flex-col gap-gutter-md">
                <div className="grid grid-cols-3 gap-2 text-body-sm">
                  <div>
                    <span className="block text-secondary-text">Type</span>
                    <span className="capitalize text-foreground">{vehicle.vehicle_type}</span>
                  </div>
                  <div>
                    <span className="block text-secondary-text">Color / Year</span>
                    <span className="text-foreground">
                      {vehicle.color} ({vehicle.year})
                    </span>
                  </div>
                  <div>
                    <span className="block text-secondary-text">Seats</span>
                    <span className="text-foreground">{vehicle.seating_capacity}</span>
                  </div>
                </div>

                {vehicle.rejection_reason ? (
                  <p className="text-body-sm text-danger">
                    Rejected: {vehicle.rejection_reason}
                  </p>
                ) : null}

                <DriverKycDocumentSection
                  ownerType="vehicle"
                  vehicleId={vehicle.id}
                  category="registration_certificate"
                  title="Registration Certificate (RC)"
                  description="Upload the official vehicle registration certificate (JPEG, PNG, or PDF)."
                  compact
                />

                {vehicle.is_active ? (
                  confirmDeactivateId === vehicle.id ? (
                    <div
                      role="alert"
                      className="flex flex-wrap items-center justify-between gap-2 rounded border border-danger/30 bg-danger-container p-3 text-body-sm text-danger-on-container"
                    >
                      <span>Deactivate {vehicle.registration_number}?</span>
                      <div className="flex items-center gap-2">
                        <Button
                          type="button"
                          variant="danger"
                          size="sm"
                          disabled={deactivateMutation.isPending}
                          onClick={() => {
                            void handleDeactivate(vehicle.id);
                          }}
                        >
                          {deactivateMutation.isPending
                            ? "Deactivating..."
                            : "Confirm Deactivate"}
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          onClick={() => setConfirmDeactivateId(null)}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <div className="flex flex-wrap items-center gap-2">
                      {!vehicle.is_primary ? (
                        <Button
                          type="button"
                          variant="secondary"
                          size="sm"
                          disabled={setPrimaryMutation.isPending}
                          onClick={() => {
                            void handleSetPrimary(vehicle.id);
                          }}
                        >
                          Set as Primary
                        </Button>
                      ) : null}
                      <Button
                        type="button"
                        variant="secondary"
                        size="sm"
                        onClick={() => openEditForm(vehicle)}
                      >
                        Edit Details
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setConfirmDeactivateId(vehicle.id)}
                      >
                        Deactivate
                      </Button>
                    </div>
                  )
                ) : null}
              </CardContent>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
