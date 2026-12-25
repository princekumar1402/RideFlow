import { useRef, useState } from "react";
import { AlertCircle, ArrowLeft, CheckCircle2, Info, RefreshCw } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { CoordinatePickerMap } from "@/components/passenger/CoordinatePickerMap";
import { StatusBadge } from "@/components/passenger/StatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCancelTripMutation,
  useInitiateOnlinePaymentMutation,
  usePayCancellationChargeMutation,
  useRideRequestQuery,
  useTripByRideQuery,
  useTripCancellationChargeQuery,
  useTripFareQuery,
  useTripLocationHistoryQuery,
  useTripPaymentQuery,
  useTripQuery,
  useVerifyOnlinePaymentMutation,
} from "@/hooks/passenger";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type { PaymentInitiateResponse } from "@/types/passenger";

function generatePaymentIdempotencyKey(prefix: string): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `${prefix}-${crypto.randomUUID()}`;
  }
  return `${prefix}-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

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

export function TripDetailsPage() {
  const { rideId: paramRideId, tripId: paramTripId } = useParams<{
    rideId?: string;
    tripId?: string;
  }>();

  const [cancelError, setCancelError] = useState<string | null>(null);
  const [checkoutData, setCheckoutData] =
    useState<PaymentInitiateResponse | null>(null);
  const [verifyPaymentId, setVerifyPaymentId] = useState("");
  const [verifySignature, setVerifySignature] = useState("");
  const [paymentFeedback, setPaymentFeedback] = useState<string | null>(null);
  const [paymentError, setPaymentError] = useState<string | null>(null);
  const [chargeFeedback, setChargeFeedback] = useState<string | null>(null);
  const [chargeError, setChargeError] = useState<string | null>(null);

  const paymentIdempotencyRef = useRef<{ tripId: string; key: string } | null>(
    null
  );
  const chargeIdempotencyRef = useRef<{ tripId: string; key: string } | null>(
    null
  );

  const directTripQuery = useTripQuery(paramTripId, {
    enabled: Boolean(paramTripId),
  });
  const tripByRideQuery = useTripByRideQuery(
    paramRideId,
    Boolean(paramRideId) && !paramTripId
  );

  const trip = paramTripId ? directTripQuery.data : tripByRideQuery.data;
  const resolvedRideId = paramRideId ?? trip?.ride_request_id;

  const rideQuery = useRideRequestQuery(resolvedRideId, {
    enabled: Boolean(resolvedRideId),
  });

  const resolvedTripId = trip?.id;
  const fareQuery = useTripFareQuery(resolvedTripId, Boolean(resolvedTripId));
  const locationHistoryQuery = useTripLocationHistoryQuery(
    resolvedTripId,
    Boolean(resolvedTripId)
  );
  const paymentQuery = useTripPaymentQuery(
    resolvedTripId,
    Boolean(resolvedTripId)
  );
  const chargeQuery = useTripCancellationChargeQuery(
    resolvedTripId,
    Boolean(resolvedTripId)
  );
  const cancelTripMutation = useCancelTripMutation();
  const initiatePaymentMutation = useInitiateOnlinePaymentMutation();
  const verifyPaymentMutation = useVerifyOnlinePaymentMutation();
  const payChargeMutation = usePayCancellationChargeMutation();

  const isLoadingPrimary =
    (paramTripId ? directTripQuery.isLoading : tripByRideQuery.isLoading) ||
    rideQuery.isLoading;

  const primaryError =
    (paramTripId ? directTripQuery.error : tripByRideQuery.error) ??
    rideQuery.error;

  if (isLoadingPrimary) {
    return (
      <div
        aria-busy="true"
        aria-label="Loading trip details"
        className="flex flex-col gap-gutter-lg"
      >
        <div className="h-8 w-56 animate-pulse rounded bg-surface-subtle" />
        <div className="h-72 w-full animate-pulse rounded-md border border-border bg-surface" />
      </div>
    );
  }

  if (primaryError) {
    return (
      <div
        role="alert"
        className="flex flex-col justify-between gap-3 rounded-md border border-danger/30 bg-danger-container p-gutter-lg sm:flex-row sm:items-center"
      >
        <div className="flex items-start gap-2.5">
          <AlertCircle
            className="mt-0.5 h-5 w-5 shrink-0 text-danger-on-container"
            aria-hidden="true"
          />
          <div>
            <p className="text-label-lg text-danger-on-container">
              Unable to load details
            </p>
            <p className="text-body-sm text-danger-on-container">
              {extractApiErrorMessage(
                primaryError,
                "Trip or ride details could not be retrieved."
              )}
            </p>
          </div>
        </div>
        <Button
          type="button"
          variant="secondary"
          onClick={() => {
            if (paramTripId) {
              void directTripQuery.refetch();
            } else {
              void tripByRideQuery.refetch();
            }
            void rideQuery.refetch();
          }}
        >
          <RefreshCw className="h-4 w-4" aria-hidden="true" />
          <span>Retry</span>
        </Button>
      </div>
    );
  }

  const ride = rideQuery.data;
  const fare = fareQuery.data;
  const payment = paymentQuery.data;
  const charge = chargeQuery.data;
  const history = locationHistoryQuery.data;

  const canCancelTrip =
    trip &&
    (trip.status === "created" ||
      trip.status === "accepted" ||
      trip.status === "in_progress");

  const handleCancelTrip = () => {
    if (!trip || cancelTripMutation.isPending) {
      return;
    }
    setCancelError(null);
    cancelTripMutation.mutate(
      {
        tripId: trip.id,
        payload: { cancellation_reason: "Cancelled by passenger" },
      },
      {
        onError: (err) => {
          setCancelError(
            extractApiErrorMessage(err, "Unable to cancel this trip.")
          );
        },
      }
    );
  };

  return (
    <div className="mx-auto flex max-w-[1200px] flex-col gap-gutter-lg">
      <div className="flex flex-col justify-between gap-gutter-sm sm:flex-row sm:items-center">
        <div>
          <Link
            to="/passenger/rides"
            className="inline-flex items-center gap-1.5 text-label-sm text-secondary-text hover:text-foreground"
          >
            <ArrowLeft className="h-4 w-4" aria-hidden="true" />
            <span>Back to Ride Requests</span>
          </Link>
          <div className="mt-1 flex flex-wrap items-center gap-2.5">
            <h1 className="text-headline-lg text-foreground">
              {trip ? "Trip Details" : "Ride Request Details"}
            </h1>
            {trip ? (
              <StatusBadge status={trip.status} />
            ) : ride ? (
              <StatusBadge status={ride.status} />
            ) : null}
          </div>
          <p className="mt-1 font-mono text-mono-sm text-secondary-text">
            {trip ? `TRIP ${trip.id}` : `RIDE ${ride?.id ?? "—"}`}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {trip &&
          (trip.status === "accepted" || trip.status === "in_progress") ? (
            <Link
              to={`/passenger/trips/${trip.id}`}
              className="inline-flex h-10 items-center justify-center rounded bg-primary px-4 text-label-lg text-primary-foreground hover:bg-primary-hover"
            >
              Track Live Trip
            </Link>
          ) : null}
          {canCancelTrip ? (
            <Button
              type="button"
              variant="danger"
              disabled={cancelTripMutation.isPending}
              onClick={handleCancelTrip}
            >
              {cancelTripMutation.isPending ? "Cancelling..." : "Cancel Trip"}
            </Button>
          ) : null}
        </div>
      </div>

      {cancelError ? (
        <div
          role="alert"
          className="flex items-start gap-2 rounded-md border border-danger/20 bg-danger-container p-gutter-md text-body-sm text-danger-on-container"
        >
          <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
          <span>{cancelError}</span>
        </div>
      ) : null}

      {/* No-Trip State (cancelled/expired ride before dispatch matched) */}
      {!trip ? (
        <div
          role="status"
          className="flex items-start gap-3 rounded-md border border-border bg-surface-subtle p-gutter-md text-body-sm text-surface-on-subtle"
        >
          <Info className="mt-0.5 h-5 w-5 shrink-0" aria-hidden="true" />
          <div>
            <p className="text-label-lg text-foreground">
              No trip record exists for this ride request
            </p>
            <p className="mt-0.5">
              This ride request did not transition into an assigned trip (current
              status: <strong>{ride?.status ?? "unknown"}</strong>).
              {ride?.cancellation_reason
                ? ` Reason: ${ride.cancellation_reason}`
                : ""}
            </p>
          </div>
        </div>
      ) : null}

      <div className="grid grid-cols-1 gap-gutter-lg lg:grid-cols-12">
        {/* Left: Route, Map & Timestamps */}
        <div className="flex flex-col gap-gutter-lg lg:col-span-7">
          {ride ? (
            <CoordinatePickerMap
              pickupLat={ride.pickup_latitude}
              pickupLng={ride.pickup_longitude}
              dropoffLat={ride.dropoff_latitude}
              dropoffLng={ride.dropoff_longitude}
              interactive={false}
              caption="Trip Route Overview"
            />
          ) : null}

          <Card>
            <CardHeader className="border-b border-border pb-3">
              <CardTitle>Route &amp; Lifecycle Timestamps</CardTitle>
            </CardHeader>
            <CardContent className="space-y-4 pt-gutter-md text-body-sm">
              {ride ? (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Pickup
                    </span>
                    <p className="text-foreground">{ride.pickup_address}</p>
                  </div>
                  <div>
                    <span className="text-label-sm text-secondary-text">
                      Destination
                    </span>
                    <p className="text-foreground">{ride.dropoff_address}</p>
                  </div>
                </div>
              ) : null}

              {trip ? (
                <dl className="grid grid-cols-1 gap-2 border-t border-border pt-3 sm:grid-cols-2">
                  <div>
                    <dt className="text-label-sm text-secondary-text">
                      Driver Profile ID
                    </dt>
                    <dd className="font-mono text-mono-sm text-foreground">
                      {trip.driver_profile_id}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-label-sm text-secondary-text">
                      GPS Waypoints Recorded
                    </dt>
                    <dd className="text-foreground">
                      {history ? history.total : "Unavailable"}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-label-sm text-secondary-text">
                      Accepted At
                    </dt>
                    <dd className="text-foreground">
                      {formatTimestamp(trip.accepted_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-label-sm text-secondary-text">
                      Started At
                    </dt>
                    <dd className="text-foreground">
                      {formatTimestamp(trip.started_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-label-sm text-secondary-text">
                      Completed At
                    </dt>
                    <dd className="text-foreground">
                      {formatTimestamp(trip.completed_at)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-label-sm text-secondary-text">
                      Cancelled At
                    </dt>
                    <dd className="text-foreground">
                      {formatTimestamp(trip.cancelled_at)}
                    </dd>
                  </div>
                </dl>
              ) : null}
            </CardContent>
          </Card>
        </div>

        {/* Right: Fare, Payment & Cancellation Charge */}
        <div className="flex flex-col gap-gutter-lg lg:col-span-5">
          {trip ? (
            <>
              <Card>
                <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
                  <CardTitle>Final Fare Breakdown</CardTitle>
                  {fare ? (
                    <Badge variant="success">Finalized</Badge>
                  ) : (
                    <Badge variant="neutral">Not Finalized</Badge>
                  )}
                </CardHeader>
                <CardContent className="pt-gutter-md text-body-sm">
                  {fareQuery.isLoading ? (
                    <div className="h-28 animate-pulse rounded bg-surface-subtle" />
                  ) : fare ? (
                    <dl className="space-y-2">
                      <div className="flex justify-between">
                        <dt className="text-secondary-text">Base Fare</dt>
                        <dd className="tabular-nums">
                          {formatInrFromPaise(fare.base_fare_paise)}
                        </dd>
                      </div>
                      <div className="flex justify-between">
                        <dt className="text-secondary-text">Distance Charge</dt>
                        <dd className="tabular-nums">
                          {formatInrFromPaise(fare.distance_fare_paise)}
                        </dd>
                      </div>
                      <div className="flex justify-between">
                        <dt className="text-secondary-text">Time Charge</dt>
                        <dd className="tabular-nums">
                          {formatInrFromPaise(fare.time_fare_paise)}
                        </dd>
                      </div>
                      <div className="flex justify-between">
                        <dt className="text-secondary-text">
                          Platform Fee &amp; Taxes
                        </dt>
                        <dd className="tabular-nums">
                          {formatInrFromPaise(fare.platform_fee_paise)}
                        </dd>
                      </div>
                      {fare.cancellation_fee_paise > 0 ? (
                        <div className="flex justify-between">
                          <dt className="text-secondary-text">
                            Cancellation Fee
                          </dt>
                          <dd className="tabular-nums">
                            {formatInrFromPaise(fare.cancellation_fee_paise)}
                          </dd>
                        </div>
                      ) : null}
                      <div className="flex justify-between border-t border-border pt-2 text-title-md">
                        <dt className="text-foreground">Total Fare</dt>
                        <dd className="tabular-nums text-foreground">
                          {formatInrFromPaise(fare.total_amount_paise)}
                        </dd>
                      </div>
                    </dl>
                  ) : (
                    <p className="text-secondary-text">
                      Final fare is not available yet for this trip.
                    </p>
                  )}
                </CardContent>
              </Card>

              <Card>
                <CardHeader className="border-b border-border pb-3">
                  <CardTitle>Payment Summary</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 pt-gutter-md text-body-sm">
                  {paymentFeedback ? (
                    <div
                      role="status"
                      className="flex items-center gap-2 rounded bg-success-container px-3 py-2 text-success-on-container"
                    >
                      <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                      <span>{paymentFeedback}</span>
                    </div>
                  ) : null}
                  {paymentError ? (
                    <div
                      role="alert"
                      className="flex items-center gap-2 rounded bg-danger-container px-3 py-2 text-danger-on-container"
                    >
                      <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                      <span>{paymentError}</span>
                    </div>
                  ) : null}

                  {paymentQuery.isLoading ? (
                    <div className="h-20 animate-pulse rounded bg-surface-subtle" />
                  ) : payment ? (
                    <>
                      <dl className="space-y-2">
                        <div className="flex justify-between">
                          <dt className="text-secondary-text">Payment ID</dt>
                          <dd className="font-mono text-mono-sm text-foreground">
                            {payment.id}
                          </dd>
                        </div>
                        <div className="flex justify-between">
                          <dt className="text-secondary-text">Status</dt>
                          <dd className="capitalize text-foreground">
                            {payment.status}
                          </dd>
                        </div>
                        <div className="flex justify-between">
                          <dt className="text-secondary-text">Amount</dt>
                          <dd className="tabular-nums text-foreground">
                            {formatInrFromPaise(payment.amount_paise)}
                          </dd>
                        </div>
                        {payment.gateway_order_id ? (
                          <div className="flex justify-between">
                            <dt className="text-secondary-text">Order ID</dt>
                            <dd className="font-mono text-mono-sm text-foreground">
                              {payment.gateway_order_id}
                            </dd>
                          </div>
                        ) : null}
                      </dl>

                      {payment.status === "pending" &&
                      (payment.gateway_order_id ||
                        checkoutData?.checkout_order_id) ? (
                        <form
                          onSubmit={(e) => {
                            e.preventDefault();
                            if (verifyPaymentMutation.isPending) {
                              return;
                            }
                            const orderId =
                              checkoutData?.checkout_order_id ??
                              payment.gateway_order_id ??
                              "";
                            if (
                              !orderId ||
                              !verifyPaymentId.trim() ||
                              !verifySignature.trim()
                            ) {
                              setPaymentError(
                                "Gateway payment ID and signature are required to verify checkout."
                              );
                              return;
                            }
                            setPaymentError(null);
                            setPaymentFeedback(null);
                            verifyPaymentMutation.mutate(
                              {
                                tripId: trip.id,
                                payload: {
                                  razorpay_order_id: orderId,
                                  razorpay_payment_id: verifyPaymentId.trim(),
                                  razorpay_signature: verifySignature.trim(),
                                },
                              },
                              {
                                onSuccess: (verified) => {
                                  setPaymentFeedback(
                                    `Payment verification status: ${verified.status}.`
                                  );
                                  setCheckoutData(null);
                                },
                                onError: (err) => {
                                  setPaymentError(
                                    extractApiErrorMessage(
                                      err,
                                      "Payment verification failed."
                                    )
                                  );
                                },
                              }
                            );
                          }}
                          className="space-y-2 rounded border border-border bg-surface-subtle p-3"
                        >
                          <p className="text-label-sm text-foreground">
                            Verify Online Checkout
                          </p>
                          <p className="text-xs text-secondary-text">
                            Live Razorpay Test Mode checkout is pending live
                            sandbox credentials. Submit gateway callback
                            parameters for authoritative backend verification.
                          </p>
                          <input
                            type="text"
                            aria-label="Gateway Payment ID"
                            placeholder="razorpay_payment_id"
                            value={verifyPaymentId}
                            onChange={(e) => setVerifyPaymentId(e.target.value)}
                            className="w-full rounded border border-border bg-surface px-2.5 py-1.5 font-mono text-xs text-foreground"
                          />
                          <input
                            type="text"
                            aria-label="Gateway Signature"
                            placeholder="razorpay_signature"
                            value={verifySignature}
                            onChange={(e) => setVerifySignature(e.target.value)}
                            className="w-full rounded border border-border bg-surface px-2.5 py-1.5 font-mono text-xs text-foreground"
                          />
                          <Button
                            type="submit"
                            size="sm"
                            disabled={verifyPaymentMutation.isPending}
                          >
                            {verifyPaymentMutation.isPending
                              ? "Verifying..."
                              : "Verify Payment"}
                          </Button>
                        </form>
                      ) : null}

                      {(payment.status === "failed" ||
                        payment.status === "cancelled") &&
                      trip.status === "completed" ? (
                        <Button
                          type="button"
                          size="sm"
                          disabled={initiatePaymentMutation.isPending}
                          onClick={() => {
                            if (initiatePaymentMutation.isPending) {
                              return;
                            }
                            setPaymentError(null);
                            setPaymentFeedback(null);
                            if (
                              !paymentIdempotencyRef.current ||
                              paymentIdempotencyRef.current.tripId !== trip.id
                            ) {
                              paymentIdempotencyRef.current = {
                                tripId: trip.id,
                                key: generatePaymentIdempotencyKey("pay"),
                              };
                            }
                            initiatePaymentMutation.mutate(
                              {
                                tripId: trip.id,
                                idempotencyKey:
                                  paymentIdempotencyRef.current.key,
                              },
                              {
                                onSuccess: (res) => {
                                  paymentIdempotencyRef.current = null;
                                  setCheckoutData(res);
                                  setPaymentFeedback(
                                    `Payment order initiated (${res.payment.status}).`
                                  );
                                },
                                onError: (err) => {
                                  setPaymentError(
                                    extractApiErrorMessage(
                                      err,
                                      "Unable to initiate online payment."
                                    )
                                  );
                                },
                              }
                            );
                          }}
                        >
                          {initiatePaymentMutation.isPending
                            ? "Initiating..."
                            : "Retry Online Payment"}
                        </Button>
                      ) : null}

                      <div className="flex flex-wrap gap-2 pt-1">
                        <Link
                          to={`/passenger/payments?tripId=${trip.id}`}
                          className="inline-flex h-9 items-center justify-center rounded border border-border bg-surface px-3 text-label-sm text-foreground hover:bg-surface-subtle"
                        >
                          View Payment Details
                        </Link>
                        <Link
                          to={`/passenger/refunds?paymentId=${payment.id}`}
                          className="inline-flex h-9 items-center justify-center rounded border border-border bg-surface px-3 text-label-sm text-foreground hover:bg-surface-subtle"
                        >
                          View Refund Status
                        </Link>
                      </div>
                    </>
                  ) : (
                    <div className="space-y-3">
                      <p className="text-secondary-text">
                        No payment record has been created for this trip yet.
                      </p>
                      {trip.status === "completed" ? (
                        <Button
                          type="button"
                          size="sm"
                          disabled={initiatePaymentMutation.isPending}
                          onClick={() => {
                            if (initiatePaymentMutation.isPending) {
                              return;
                            }
                            setPaymentError(null);
                            setPaymentFeedback(null);
                            if (
                              !paymentIdempotencyRef.current ||
                              paymentIdempotencyRef.current.tripId !== trip.id
                            ) {
                              paymentIdempotencyRef.current = {
                                tripId: trip.id,
                                key: generatePaymentIdempotencyKey("pay"),
                              };
                            }
                            initiatePaymentMutation.mutate(
                              {
                                tripId: trip.id,
                                idempotencyKey:
                                  paymentIdempotencyRef.current.key,
                              },
                              {
                                onSuccess: (res) => {
                                  paymentIdempotencyRef.current = null;
                                  setCheckoutData(res);
                                  setPaymentFeedback(
                                    `Payment order initiated (${res.payment.status}).`
                                  );
                                },
                                onError: (err) => {
                                  setPaymentError(
                                    extractApiErrorMessage(
                                      err,
                                      "Unable to initiate online payment."
                                    )
                                  );
                                },
                              }
                            );
                          }}
                        >
                          {initiatePaymentMutation.isPending
                            ? "Initiating..."
                            : "Pay Online"}
                        </Button>
                      ) : null}
                    </div>
                  )}
                </CardContent>
              </Card>

              {charge ? (
                <Card>
                  <CardHeader className="border-b border-border pb-3">
                    <CardTitle>Cancellation Charge</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 pt-gutter-md text-body-sm">
                    {chargeFeedback ? (
                      <div
                        role="status"
                        className="rounded bg-success-container px-3 py-2 text-success-on-container"
                      >
                        {chargeFeedback}
                      </div>
                    ) : null}
                    {chargeError ? (
                      <div
                        role="alert"
                        className="rounded bg-danger-container px-3 py-2 text-danger-on-container"
                      >
                        {chargeError}
                      </div>
                    ) : null}
                    <div className="flex justify-between">
                      <span className="text-secondary-text">Fee</span>
                      <span className="tabular-nums text-foreground">
                        {formatInrFromPaise(charge.fee_paise)}
                      </span>
                    </div>
                    <div className="flex justify-between">
                      <span className="text-secondary-text">
                        Settlement Status
                      </span>
                      <span className="capitalize text-foreground">
                        {charge.settlement_status}
                      </span>
                    </div>
                    {charge.settlement_status === "pending" ? (
                      <Button
                        type="button"
                        size="sm"
                        disabled={payChargeMutation.isPending}
                        onClick={() => {
                          if (payChargeMutation.isPending) {
                            return;
                          }
                          setChargeError(null);
                          setChargeFeedback(null);
                          if (
                            !chargeIdempotencyRef.current ||
                            chargeIdempotencyRef.current.tripId !== trip.id
                          ) {
                            chargeIdempotencyRef.current = {
                              tripId: trip.id,
                              key: generatePaymentIdempotencyKey("cancel-pay"),
                            };
                          }
                          payChargeMutation.mutate(
                            {
                              tripId: trip.id,
                              idempotencyKey: chargeIdempotencyRef.current.key,
                            },
                            {
                              onSuccess: (res) => {
                                chargeIdempotencyRef.current = null;
                                setCheckoutData({
                                  payment: res.payment,
                                  checkout_order_id: res.checkout_order_id,
                                  checkout_key_id: res.checkout_key_id,
                                });
                                setChargeFeedback(
                                  `Cancellation charge payment initiated (${res.payment.status}).`
                                );
                              },
                              onError: (err) => {
                                setChargeError(
                                  extractApiErrorMessage(
                                    err,
                                    "Unable to initiate cancellation charge payment."
                                  )
                                );
                              },
                            }
                          );
                        }}
                      >
                        {payChargeMutation.isPending
                          ? "Initiating..."
                          : "Pay Cancellation Charge"}
                      </Button>
                    ) : null}
                  </CardContent>
                </Card>
              ) : null}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
