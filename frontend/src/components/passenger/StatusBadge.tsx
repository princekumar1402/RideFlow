import { Badge, type BadgeProps } from "@/components/ui/badge";
import type {
  DispatchStatus,
  RideRequestStatus,
  TripStatus,
} from "@/types/passenger";

type AnyStatus = RideRequestStatus | DispatchStatus | TripStatus;

const STATUS_META: Record<
  AnyStatus,
  { label: string; variant: NonNullable<BadgeProps["variant"]> }
> = {
  requested: { label: "Requested", variant: "warning" },
  searching: { label: "Searching", variant: "warning" },
  matched: { label: "Matched", variant: "success" },
  created: { label: "Created", variant: "neutral" },
  accepted: { label: "Accepted", variant: "primary" },
  in_progress: { label: "In Progress", variant: "primary" },
  completed: { label: "Completed", variant: "success" },
  no_drivers_found: { label: "No Drivers Found", variant: "danger" },
  cancelled: { label: "Cancelled", variant: "neutral" },
  expired: { label: "Expired", variant: "neutral" },
};

interface StatusBadgeProps {
  status: AnyStatus;
  className?: string;
}

export function StatusBadge({ status, className }: StatusBadgeProps) {
  const meta = STATUS_META[status] ?? {
    label: status,
    variant: "neutral" as const,
  };
  return (
    <Badge variant={meta.variant} className={className}>
      {meta.label}
    </Badge>
  );
}
