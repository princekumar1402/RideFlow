import { Component, type ErrorInfo, type ReactNode, useMemo, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  Briefcase,
  CheckCircle2,
  Home,
  MapPin,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";
import { useForm } from "react-hook-form";
import { useAuth } from "@/auth/AuthContext";
import { CoordinatePickerMap } from "@/components/passenger/CoordinatePickerMap";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCreateSavedPlaceMutation,
  useDeleteSavedPlaceMutation,
  useSavedPlacesQuery,
  useUpdateSavedPlaceMutation,
} from "@/hooks/passenger";
import { isValidLatLng, mapConfig } from "@/lib/mapConfig";
import { cn } from "@/lib/utils";
import {
  MAX_SAVED_PLACES_PER_USER,
  emptyToNull,
  extractApiErrorMessage,
  savedPlaceFormSchema,
  type SavedPlaceFormValues,
} from "@/lib/validation";
import type {
  SavedPlaceRead,
  SavedPlaceType,
  SavedPlaceUpdate,
} from "@/types/passenger";

class MapErrorBoundary extends Component<
  { children: ReactNode },
  { hasError: boolean }
> {
  state = { hasError: false };

  static getDerivedStateFromError(): { hasError: boolean } {
    return { hasError: true };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Handled via fallback UI so map failures never crash the page.
  }

  render() {
    if (this.state.hasError) {
      return (
        <div
          role="alert"
          className="rounded-md border border-border bg-surface-subtle p-gutter-md text-body-sm text-secondary-text"
        >
          Map preview is temporarily unavailable. You can still enter address and
          coordinates manually below.
        </div>
      );
    }
    return this.props.children;
  }
}

const PLACE_TYPE_META: Record<
  SavedPlaceType,
  {
    label: string;
    icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }>;
  }
> = {
  home: { label: "Home", icon: Home },
  work: { label: "Work", icon: Briefcase },
  custom: { label: "Custom", icon: MapPin },
};

const DEFAULT_COORDS = {
  lat: mapConfig.defaultCenter.lat,
  lng: mapConfig.defaultCenter.lng,
};

export function SavedPlacesPage() {
  const { user: authUser } = useAuth();
  const savedPlacesQuery = useSavedPlacesQuery(
    { limit: 50, offset: 0 },
    Boolean(authUser)
  );
  const createMutation = useCreateSavedPlaceMutation();
  const updateMutation = useUpdateSavedPlaceMutation();
  const deleteMutation = useDeleteSavedPlaceMutation();

  const [filterType, setFilterType] = useState<SavedPlaceType | "all">("all");
  const [formOpen, setFormOpen] = useState(false);
  const [editingPlace, setEditingPlace] = useState<SavedPlaceRead | null>(null);
  const [deletingPlace, setDeletingPlace] = useState<SavedPlaceRead | null>(null);
  const [feedbackSuccess, setFeedbackSuccess] = useState<string | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    reset,
    setValue,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<SavedPlaceFormValues>({
    resolver: zodResolver(savedPlaceFormSchema),
    defaultValues: {
      place_type: "custom",
      label: "",
      address: "",
      landmark: "",
      latitude: DEFAULT_COORDS.lat,
      longitude: DEFAULT_COORDS.lng,
    },
  });

  const watchedLat = watch("latitude");
  const watchedLng = watch("longitude");
  const safeMapLat = isValidLatLng(watchedLat, watchedLng)
    ? watchedLat
    : DEFAULT_COORDS.lat;
  const safeMapLng = isValidLatLng(watchedLat, watchedLng)
    ? watchedLng
    : DEFAULT_COORDS.lng;

  const allPlaces = useMemo(
    () => savedPlacesQuery.data?.items ?? [],
    [savedPlacesQuery.data?.items]
  );
  const totalCount = savedPlacesQuery.data?.total ?? allPlaces.length;
  const isAtLimit = totalCount >= MAX_SAVED_PLACES_PER_USER;

  const filteredPlaces = useMemo(() => {
    if (filterType === "all") {
      return allPlaces;
    }
    return allPlaces.filter((place) => place.place_type === filterType);
  }, [allPlaces, filterType]);

  const isSaving =
    isSubmitting || createMutation.isPending || updateMutation.isPending;

  const openCreateForm = () => {
    setFeedbackSuccess(null);
    setFeedbackError(null);
    setEditingPlace(null);
    reset({
      place_type: "custom",
      label: "",
      address: "",
      landmark: "",
      latitude: DEFAULT_COORDS.lat,
      longitude: DEFAULT_COORDS.lng,
    });
    setFormOpen(true);
  };

  const openEditForm = (place: SavedPlaceRead) => {
    setFeedbackSuccess(null);
    setFeedbackError(null);
    setEditingPlace(place);
    reset({
      place_type: place.place_type,
      label: place.label,
      address: place.address,
      landmark: place.landmark ?? "",
      latitude: place.latitude,
      longitude: place.longitude,
    });
    setFormOpen(true);
  };

  const closeForm = () => {
    setFormOpen(false);
    setEditingPlace(null);
  };

  const handleMapSelect = (lat: number, lng: number) => {
    const roundedLat = Number(lat.toFixed(6));
    const roundedLng = Number(lng.toFixed(6));
    setValue("latitude", roundedLat, { shouldValidate: true, shouldDirty: true });
    setValue("longitude", roundedLng, { shouldValidate: true, shouldDirty: true });
  };

  const onSubmit = async (values: SavedPlaceFormValues) => {
    setFeedbackSuccess(null);
    setFeedbackError(null);
    const cleanedLandmark = emptyToNull(values.landmark);

    try {
      if (editingPlace) {
        const patch: SavedPlaceUpdate = {};
        if (values.place_type !== editingPlace.place_type) {
          patch.place_type = values.place_type;
        }
        if (values.label.trim() !== editingPlace.label) {
          patch.label = values.label.trim();
        }
        if (values.address.trim() !== editingPlace.address) {
          patch.address = values.address.trim();
        }
        if (cleanedLandmark !== (editingPlace.landmark ?? null)) {
          patch.landmark = cleanedLandmark;
        }
        if (values.latitude !== editingPlace.latitude) {
          patch.latitude = values.latitude;
        }
        if (values.longitude !== editingPlace.longitude) {
          patch.longitude = values.longitude;
        }

        if (Object.keys(patch).length === 0) {
          setFeedbackSuccess("No changes to save.");
          closeForm();
          return;
        }

        await updateMutation.mutateAsync({
          placeId: editingPlace.id,
          payload: patch,
        });
        setFeedbackSuccess("Saved place updated successfully.");
        closeForm();
        return;
      }

      if (isAtLimit) {
        setFeedbackError(
          `Maximum of ${MAX_SAVED_PLACES_PER_USER} saved places reached.`
        );
        return;
      }

      await createMutation.mutateAsync({
        place_type: values.place_type,
        label: values.label.trim(),
        address: values.address.trim(),
        landmark: cleanedLandmark,
        latitude: values.latitude,
        longitude: values.longitude,
      });
      setFeedbackSuccess("Saved place added successfully.");
      closeForm();
    } catch (error) {
      setFeedbackError(
        extractApiErrorMessage(
          error,
          "Unable to save this place. Please review your details and try again."
        )
      );
    }
  };

  const handleConfirmDelete = async () => {
    if (!deletingPlace) {
      return;
    }
    setFeedbackSuccess(null);
    setFeedbackError(null);
    try {
      await deleteMutation.mutateAsync(deletingPlace.id);
      setFeedbackSuccess(`Deleted "${deletingPlace.label}".`);
      if (editingPlace?.id === deletingPlace.id) {
        closeForm();
      }
      setDeletingPlace(null);
    } catch (error) {
      setFeedbackError(
        extractApiErrorMessage(
          error,
          "Unable to delete saved place right now. Please try again."
        )
      );
    }
  };

  if (savedPlacesQuery.isLoading) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading saved places"
        className="mx-auto flex max-w-[1040px] flex-col gap-gutter-lg"
      >
        <div className="h-8 w-56 animate-pulse rounded bg-surface-subtle" />
        <div className="h-28 w-full animate-pulse rounded-md border border-border bg-surface" />
        <div className="h-56 w-full animate-pulse rounded-md border border-border bg-surface" />
      </div>
    );
  }

  if (savedPlacesQuery.isError) {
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
                Failed to load saved places
              </p>
              <p className="text-body-sm text-danger-on-container">
                {extractApiErrorMessage(
                  savedPlacesQuery.error,
                  "Could not fetch your saved places from the server."
                )}
              </p>
            </div>
          </div>
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              void savedPlacesQuery.refetch();
            }}
          >
            Retry
          </Button>
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto flex max-w-[1040px] flex-col gap-gutter-lg">
      {/* Page Header */}
      <div className="flex flex-col justify-between gap-gutter-md sm:flex-row sm:items-center">
        <div>
          <h1 className="text-headline-md text-foreground">Saved Places</h1>
          <p className="mt-1 text-body-md text-secondary-text">
            Manage your Home, Work, and frequent pickup or drop-off addresses.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-gutter-sm">
          <Badge variant={isAtLimit ? "warning" : "neutral"}>
            {totalCount} / {MAX_SAVED_PLACES_PER_USER} saved
          </Badge>
          <Button
            type="button"
            variant="default"
            disabled={isAtLimit || isSaving}
            onClick={openCreateForm}
          >
            <Plus className="h-4 w-4" aria-hidden="true" />
            <span>Add Saved Place</span>
          </Button>
        </div>
      </div>

      {isAtLimit && !formOpen ? (
        <div
          role="status"
          className="rounded-md border border-warning/30 bg-warning-container px-gutter-md py-3 text-body-sm text-warning-on-container"
        >
          You have reached the maximum of {MAX_SAVED_PLACES_PER_USER} saved
          places. Edit or delete an existing place to add a new one.
        </div>
      ) : null}

      {feedbackSuccess ? (
        <div
          role="status"
          className="flex items-center gap-2 rounded-md border border-success/30 bg-success-container px-gutter-md py-3 text-body-sm text-success-on-container"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedbackSuccess}</span>
        </div>
      ) : null}

      {feedbackError ? (
        <div
          role="alert"
          className="flex items-center gap-2 rounded-md border border-danger/30 bg-danger-container px-gutter-md py-3 text-body-sm text-danger-on-container"
        >
          <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{feedbackError}</span>
        </div>
      ) : null}

      {/* Add / Edit Form */}
      {formOpen ? (
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between gap-2">
              <CardTitle>
                {editingPlace
                  ? `Edit Saved Place: ${editingPlace.label}`
                  : "Add New Saved Place"}
              </CardTitle>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={closeForm}
                disabled={isSaving}
              >
                Cancel
              </Button>
            </div>
          </CardHeader>
          <CardContent>
            <form
              onSubmit={handleSubmit(onSubmit)}
              noValidate
              className="flex flex-col gap-gutter-md"
            >
              <div className="grid grid-cols-1 gap-gutter-md md:grid-cols-2">
                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="saved-place-type"
                    className="text-label-md text-foreground"
                  >
                    Place type
                  </label>
                  <select
                    id="saved-place-type"
                    {...register("place_type")}
                    className="h-10 w-full rounded border border-border bg-surface px-3 text-body-md text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                  >
                    <option value="home">Home</option>
                    <option value="work">Work</option>
                    <option value="custom">Custom</option>
                  </select>
                  {errors.place_type ? (
                    <p className="text-body-sm text-danger">
                      {errors.place_type.message}
                    </p>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="saved-place-label"
                    className="text-label-md text-foreground"
                  >
                    Label
                  </label>
                  <input
                    id="saved-place-label"
                    type="text"
                    maxLength={60}
                    placeholder="e.g. Home, Office, Gym"
                    {...register("label")}
                    className="h-10 w-full rounded border border-border bg-surface px-3 text-body-md text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                  />
                  {errors.label ? (
                    <p className="text-body-sm text-danger">
                      {errors.label.message}
                    </p>
                  ) : null}
                </div>
              </div>

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="saved-place-address"
                  className="text-label-md text-foreground"
                >
                  Address
                </label>
                <input
                  id="saved-place-address"
                  type="text"
                  maxLength={255}
                  placeholder="100ft Rd, Indiranagar, Bengaluru"
                  {...register("address")}
                  className="h-10 w-full rounded border border-border bg-surface px-3 text-body-md text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                />
                {errors.address ? (
                  <p className="text-body-sm text-danger">
                    {errors.address.message}
                  </p>
                ) : null}
              </div>

              <div className="flex flex-col gap-1.5">
                <label
                  htmlFor="saved-place-landmark"
                  className="text-label-md text-foreground"
                >
                  Landmark (optional)
                </label>
                <input
                  id="saved-place-landmark"
                  type="text"
                  maxLength={120}
                  placeholder="Near Indiranagar Metro Station"
                  {...register("landmark")}
                  className="h-10 w-full rounded border border-border bg-surface px-3 text-body-md text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                />
                {errors.landmark ? (
                  <p className="text-body-sm text-danger">
                    {errors.landmark.message}
                  </p>
                ) : null}
              </div>

              <div className="grid grid-cols-1 gap-gutter-md sm:grid-cols-2">
                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="saved-place-latitude"
                    className="text-label-md text-foreground"
                  >
                    Latitude
                  </label>
                  <input
                    id="saved-place-latitude"
                    type="number"
                    step="any"
                    {...register("latitude", { valueAsNumber: true })}
                    className="h-10 w-full rounded border border-border bg-surface px-3 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                  />
                  {errors.latitude ? (
                    <p className="text-body-sm text-danger">
                      {errors.latitude.message}
                    </p>
                  ) : null}
                </div>

                <div className="flex flex-col gap-1.5">
                  <label
                    htmlFor="saved-place-longitude"
                    className="text-label-md text-foreground"
                  >
                    Longitude
                  </label>
                  <input
                    id="saved-place-longitude"
                    type="number"
                    step="any"
                    {...register("longitude", { valueAsNumber: true })}
                    className="h-10 w-full rounded border border-border bg-surface px-3 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary/20"
                  />
                  {errors.longitude ? (
                    <p className="text-body-sm text-danger">
                      {errors.longitude.message}
                    </p>
                  ) : null}
                </div>
              </div>

              <MapErrorBoundary>
                <CoordinatePickerMap
                  pickupLat={safeMapLat}
                  pickupLng={safeMapLng}
                  dropoffLat={safeMapLat}
                  dropoffLng={safeMapLng}
                  onSelectPickup={handleMapSelect}
                  onSelectDropoff={handleMapSelect}
                  interactive
                  caption="Saved Place Location Map"
                />
              </MapErrorBoundary>

              <div className="flex flex-wrap items-center justify-end gap-gutter-sm border-t border-border pt-gutter-md">
                <Button
                  type="button"
                  variant="secondary"
                  onClick={closeForm}
                  disabled={isSaving}
                >
                  Cancel
                </Button>
                <Button type="submit" variant="default" disabled={isSaving}>
                  {isSaving
                    ? "Saving..."
                    : editingPlace
                      ? "Save Changes"
                      : "Save Place"}
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {/* Filter Tabs */}
      <div
        role="group"
        aria-label="Filter saved places by type"
        className="flex flex-wrap items-center gap-2"
      >
        {(["all", "home", "work", "custom"] as const).map((type) => (
          <button
            key={type}
            type="button"
            aria-pressed={filterType === type}
            onClick={() => setFilterType(type)}
            className={cn(
              "rounded-md border px-3 py-1.5 text-label-md transition-colors duration-state",
              filterType === type
                ? "border-primary bg-primary-container text-primary-on-container"
                : "border-border bg-surface text-secondary-text hover:bg-surface-subtle hover:text-foreground"
            )}
          >
            {type === "all" ? "All" : PLACE_TYPE_META[type].label}
          </button>
        ))}
      </div>

      {/* Delete Confirmation Dialog */}
      {deletingPlace ? (
        <div
          role="alertdialog"
          aria-labelledby="delete-saved-place-title"
          className="flex flex-col justify-between gap-gutter-md rounded-md border border-danger/30 bg-danger-container p-gutter-md sm:flex-row sm:items-center"
        >
          <div>
            <p
              id="delete-saved-place-title"
              className="text-label-lg text-danger-on-container"
            >
              Delete "{deletingPlace.label}"?
            </p>
            <p className="text-body-sm text-danger-on-container">
              This saved location will be permanently removed from your account.
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-gutter-sm">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={deleteMutation.isPending}
              onClick={() => setDeletingPlace(null)}
            >
              Cancel
            </Button>
            <Button
              type="button"
              variant="danger"
              size="sm"
              disabled={deleteMutation.isPending}
              onClick={() => {
                void handleConfirmDelete();
              }}
            >
              {deleteMutation.isPending ? "Deleting..." : "Confirm Delete"}
            </Button>
          </div>
        </div>
      ) : null}

      {/* Saved Places List or Empty State */}
      {filteredPlaces.length === 0 ? (
        <Card>
          <CardContent className="flex flex-col items-center justify-center gap-3 py-12 text-center">
            <MapPin
              className="h-8 w-8 text-secondary-text"
              aria-hidden="true"
            />
            <div>
              <p className="text-title-md text-foreground">
                {allPlaces.length === 0
                  ? "No saved places yet"
                  : `No ${filterType} places saved`}
              </p>
              <p className="mt-1 text-body-sm text-secondary-text">
                {allPlaces.length === 0
                  ? "Add your Home, Work, or favorite destinations to manage them here."
                  : "Try switching the filter or adding a new saved place."}
              </p>
            </div>
            {!isAtLimit && !formOpen ? (
              <Button type="button" variant="default" onClick={openCreateForm}>
                <Plus className="h-4 w-4" aria-hidden="true" />
                <span>Add Saved Place</span>
              </Button>
            ) : null}
          </CardContent>
        </Card>
      ) : (
        <div className="grid grid-cols-1 gap-gutter-md md:grid-cols-2">
          {filteredPlaces.map((place) => {
            const meta = PLACE_TYPE_META[place.place_type];
            const Icon = meta.icon;
            return (
              <Card key={place.id}>
                <CardContent className="flex flex-col justify-between gap-gutter-md p-gutter-lg">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-start gap-3">
                      <span className="mt-0.5 inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-primary-container text-primary-on-container">
                        <Icon className="h-4 w-4" aria-hidden={true} />
                      </span>
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <h2 className="text-title-md text-foreground">
                            {place.label}
                          </h2>
                          <Badge variant="neutral">{meta.label}</Badge>
                        </div>
                        <p className="mt-1 text-body-sm text-foreground">
                          {place.address}
                        </p>
                        {place.landmark ? (
                          <p className="mt-0.5 text-body-sm text-secondary-text">
                            Landmark: {place.landmark}
                          </p>
                        ) : null}
                        <p className="mt-1 font-mono text-mono-sm text-secondary-text">
                          {place.latitude.toFixed(4)},{" "}
                          {place.longitude.toFixed(4)}
                        </p>
                      </div>
                    </div>
                  </div>

                  <div className="flex items-center justify-end gap-2 border-t border-border pt-3">
                    <Button
                      type="button"
                      variant="secondary"
                      size="sm"
                      aria-label={`Edit ${place.label}`}
                      onClick={() => openEditForm(place)}
                    >
                      <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Edit</span>
                    </Button>
                    <Button
                      type="button"
                      variant="danger"
                      size="sm"
                      aria-label={`Delete ${place.label}`}
                      onClick={() => setDeletingPlace(place)}
                    >
                      <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                      <span>Delete</span>
                    </Button>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
