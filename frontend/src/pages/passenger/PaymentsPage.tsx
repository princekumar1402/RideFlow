import { useEffect, useState } from "react";
import { AlertCircle, Info, RefreshCw, Search } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useRideRequestsQuery,
  useTripByRideQuery,
  useTripPaymentQuery,
} from "@/hooks/passenger";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";

function formatTimestamp(iso?: string | null): string {
  if (!iso) {
    return "—";
  }
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    return iso;
  }
  return d.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function PaymentsPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const tripIdParam = searchParams.get("tripId")?.trim() || "";

  const [tripInput, setTripInput] = useState(tripIdParam);
  const [selectedRideId, setSelectedRideId] = useState<string | undefined>(
    undefined
  );

  useEffect(() => {
    setTripInput(tripIdParam);
  }, [tripIdParam]);

  const completedRidesQuery = useRideRequestsQuery({
    status: "completed",
    limit: 10,
    offset: 0,
  });

  const tripByRideQuery = useTripByRideQuery(
    selectedRideId,
    Boolean(selectedRideId)
  );

  useEffect(() => {
    if (tripByRideQuery.data?.id) {
      setSearchParams({ tripId: tripByRideQuery.data.id }, { replace: true });
    }
  }, [tripByRideQuery.data?.id, setSearchParams]);

  const paymentQuery = useTripPaymentQuery(
    tripIdParam || undefined,
    Boolean(tripIdParam)
  );

  const handleLookupSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = tripInput.trim();
    setSelectedRideId(undefined);
    if (cleaned) {
      setSearchParams({ tripId: cleaned });
    } else {
      setSearchParams({});
    }
  };

  const payment = paymentQuery.data;

  return (
    <div className="flex flex-col gap-gutter-lg">
      <div className="flex flex-col justify-between gap-gutter-sm sm:flex-row sm:items-center">
        <div>
          <h1 className="text-headline-lg text-foreground">
            Trip Payments
          </h1>
          <p className="text-body-md text-secondary-text">
            Inspect per-trip payment details via{" "}
            <span className="font-mono text-mono-sm">
              GET /api/v1/trips/&#123;trip_id&#125;/payment
            </span>
            .
          </p>
        </div>
        <Link
          to="/passenger/refunds"
          className="inline-flex h-10 items-center justify-center rounded border border-border bg-surface px-4 text-label-lg text-foreground hover:bg-surface-subtle"
        >
          View Refund Status &rarr;
        </Link>
      </div>

      {/* Unsupported Global List & Wallet Notices */}
      <div className="grid grid-cols-1 gap-gutter-md lg:grid-cols-2">
        <div
          role="status"
          className="flex items-start gap-3 rounded-md border border-border bg-surface-subtle p-gutter-md"
        >
          <Info
            className="mt-0.5 h-5 w-5 shrink-0 text-surface-on-subtle"
            aria-hidden="true"
          />
          <div className="text-body-sm text-surface-on-subtle">
            <p className="text-label-lg text-foreground">
              Per-Trip Payment Lookup Only
            </p>
            <p className="mt-0.5">
              The backend does not expose a passenger-wide{" "}
              <span className="font-mono text-mono-sm">GET /payments</span>{" "}
              list endpoint. Select a completed ride or enter a Trip ID below.
            </p>
          </div>
        </div>

        <div
          role="status"
          className="flex items-start gap-3 rounded-md border border-border bg-surface-subtle p-gutter-md"
        >
          <Info
            className="mt-0.5 h-5 w-5 shrink-0 text-surface-on-subtle"
            aria-hidden="true"
          />
          <div className="text-body-sm text-surface-on-subtle">
            <p className="text-label-lg text-foreground">No Passenger Wallet</p>
            <p className="mt-0.5">
              RideFlow settles payments per trip via Razorpay or cash; wallet
              balances and stored cards are not supported.
            </p>
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-gutter-lg lg:grid-cols-12">
        {/* Left: Lookup & Completed Rides Selector */}
        <div className="flex flex-col gap-gutter-md lg:col-span-5">
          <Card>
            <CardHeader className="border-b border-border pb-3">
              <CardTitle>Lookup by Trip ID</CardTitle>
            </CardHeader>
            <CardContent className="pt-gutter-md">
              <form
                onSubmit={handleLookupSubmit}
                className="flex flex-col gap-gutter-sm sm:flex-row"
              >
                <div className="relative flex-1">
                  <Search
                    className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-secondary-text"
                    aria-hidden="true"
                  />
                  <input
                    type="text"
                    aria-label="Trip ID"
                    placeholder="Enter Trip UUID..."
                    value={tripInput}
                    onChange={(e) => setTripInput(e.target.value)}
                    className="w-full rounded border border-border bg-surface py-2 pl-9 pr-3 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary-container"
                  />
                </div>
                <Button type="submit">Inspect</Button>
              </form>
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="border-b border-border pb-3">
              <CardTitle>Recent Completed Rides</CardTitle>
            </CardHeader>
            <CardContent className="space-y-2 pt-gutter-md text-body-sm">
              {completedRidesQuery.isLoading ? (
                <div className="h-20 animate-pulse rounded bg-surface-subtle" />
              ) : completedRidesQuery.data?.items.length ? (
                completedRidesQuery.data.items.map((ride) => (
                  <button
                    key={ride.id}
                    type="button"
                    onClick={() => setSelectedRideId(ride.id)}
                    className="flex w-full items-center justify-between rounded border border-border bg-surface px-3 py-2 text-left transition-colors duration-state hover:bg-surface-subtle"
                  >
                    <div className="min-w-0 pr-2">
                      <p className="truncate font-medium text-foreground">
                        {ride.pickup_address} &rarr; {ride.dropoff_address}
                      </p>
                      <p className="font-mono text-mono-sm text-secondary-text">
                        {ride.id}
                      </p>
                    </div>
                    <span className="shrink-0 text-label-sm text-primary">
                      Inspect
                    </span>
                  </button>
                ))
              ) : (
                <p className="text-secondary-text">
                  No completed rides available yet.
                </p>
              )}
              {tripByRideQuery.isError ? (
                <p role="alert" className="text-danger">
                  {extractApiErrorMessage(
                    tripByRideQuery.error,
                    "Could not resolve trip for selected ride."
                  )}
                </p>
              ) : null}
            </CardContent>
          </Card>
        </div>

        {/* Right: Payment Details */}
        <div className="lg:col-span-7">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
              <CardTitle>Payment Details</CardTitle>
              {payment ? (
                <Badge
                  variant={
                    payment.status === "captured"
                      ? "success"
                      : payment.status === "failed"
                        ? "danger"
                        : "warning"
                  }
                >
                  {payment.status}
                </Badge>
              ) : null}
            </CardHeader>
            <CardContent className="pt-gutter-md text-body-sm">
              {!tripIdParam ? (
                <p className="py-6 text-center text-secondary-text">
                  Enter a Trip ID or select a completed ride to inspect its
                  payment record.
                </p>
              ) : paymentQuery.isLoading ? (
                <div
                  aria-busy="true"
                  className="h-36 animate-pulse rounded bg-surface-subtle"
                />
              ) : paymentQuery.isError ? (
                <div
                  role="alert"
                  className="flex flex-col justify-between gap-3 rounded bg-danger-container p-gutter-md text-danger-on-container sm:flex-row sm:items-center"
                >
                  <div className="flex items-center gap-2">
                    <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                    <span>
                      {extractApiErrorMessage(
                        paymentQuery.error,
                        "Unable to retrieve payment details."
                      )}
                    </span>
                  </div>
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      void paymentQuery.refetch();
                    }}
                  >
                    <RefreshCw className="h-4 w-4" aria-hidden="true" />
                    <span>Retry</span>
                  </Button>
                </div>
              ) : !payment ? (
                <p className="py-6 text-center text-secondary-text">
                  No payment record found for trip{" "}
                  <span className="font-mono text-mono-sm text-foreground">
                    {tripIdParam}
                  </span>
                  .
                </p>
              ) : (
                <div className="space-y-4">
                  <dl className="space-y-2">
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Payment ID</dt>
                      <dd className="font-mono text-mono-sm text-foreground">
                        {payment.id}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Trip ID</dt>
                      <dd className="font-mono text-mono-sm text-foreground">
                        {payment.trip_id}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Method / Provider</dt>
                      <dd className="capitalize text-foreground">
                        {payment.method.replace("_", " ")} ({payment.provider})
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Amount</dt>
                      <dd className="tabular-nums font-semibold text-foreground">
                        {formatInrFromPaise(payment.amount_paise)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Captured Amount</dt>
                      <dd className="tabular-nums text-foreground">
                        {formatInrFromPaise(payment.captured_amount_paise)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Refunded Amount</dt>
                      <dd className="tabular-nums text-foreground">
                        {formatInrFromPaise(payment.refunded_amount_paise)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Paid At</dt>
                      <dd className="text-foreground">
                        {formatTimestamp(payment.paid_at)}
                      </dd>
                    </div>
                    <div className="flex justify-between gap-2">
                      <dt className="text-secondary-text">Created At</dt>
                      <dd className="text-foreground">
                        {formatTimestamp(payment.created_at)}
                      </dd>
                    </div>
                  </dl>

                  <div className="flex flex-wrap gap-2 border-t border-border pt-3">
                    <Link
                      to={`/passenger/trips/${payment.trip_id}/details`}
                      className="inline-flex h-9 items-center justify-center rounded border border-border bg-surface px-3 text-label-sm text-foreground hover:bg-surface-subtle"
                    >
                      View Trip Details
                    </Link>
                    <Link
                      to={`/passenger/refunds?paymentId=${payment.id}`}
                      className="inline-flex h-9 items-center justify-center rounded bg-primary px-3 text-label-sm text-primary-foreground hover:bg-primary-hover"
                    >
                      View Refund Status
                    </Link>
                  </div>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  );
}
