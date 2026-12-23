import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminPaymentRefundsQuery,
  useAdminRefundLookupQuery,
  useAdminTripPaymentQuery,
} from "@/hooks/admin/useAdminOperations";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";

const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type PaymentLookupMode = "trip_id" | "refund_id";

function getPaymentStatusVariant(status: string) {
  switch (status) {
    case "paid":
    case "captured":
    case "succeeded":
    case "processed":
      return "success";
    case "pending":
    case "authorized":
    case "processing":
      return "warning";
    case "failed":
    case "cancelled":
      return "danger";
    default:
      return "neutral";
  }
}

function formatDateTime(value: string | null): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
}

export function AdminPaymentsPage() {
  const [mode, setMode] = useState<PaymentLookupMode>("trip_id");
  const [inputValue, setInputValue] = useState("");
  const [submittedId, setSubmittedId] = useState("");
  const [submittedMode, setSubmittedMode] = useState<PaymentLookupMode>("trip_id");
  const [validationError, setValidationError] = useState<string | null>(null);

  const paymentQuery = useAdminTripPaymentQuery(
    submittedId,
    submittedMode === "trip_id" && Boolean(submittedId),
  );
  const payment = paymentQuery.data;

  const paymentRefundsQuery = useAdminPaymentRefundsQuery(
    payment?.id,
    submittedMode === "trip_id" && Boolean(payment?.id),
  );

  const refundQuery = useAdminRefundLookupQuery(
    submittedId,
    submittedMode === "refund_id" && Boolean(submittedId),
  );

  function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = inputValue.trim();
    if (!UUID_REGEX.test(trimmed)) {
      setValidationError(
        `Enter a valid UUID for ${mode === "trip_id" ? "Trip ID" : "Refund ID"}.`,
      );
      return;
    }
    setValidationError(null);
    setSubmittedMode(mode);
    setSubmittedId(trimmed);
  }

  function handleReset() {
    setInputValue("");
    setSubmittedId("");
    setValidationError(null);
  }

  const isLoading =
    submittedMode === "trip_id" ? paymentQuery.isLoading : refundQuery.isLoading;
  const isFetching =
    submittedMode === "trip_id" ? paymentQuery.isFetching : refundQuery.isFetching;
  const activeError =
    submittedMode === "trip_id"
      ? paymentQuery.isError
        ? paymentQuery.error
        : null
      : refundQuery.isError
        ? refundQuery.error
        : null;

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-h1 font-bold text-primary-text">
            Payment &amp; Refund Management
          </h1>
          <p className="mt-1 text-body-sm text-secondary-text">
            Inspect payment records by Trip ID (including associated refunds) or
            inspect an individual refund by Refund ID.
          </p>
        </div>
        <Badge variant="neutral">Read-Only Lookup</Badge>
      </div>

      <Card>
        <CardContent className="pt-6">
          <div
            role="note"
            className="rounded-lg border border-border-default bg-surface-muted p-4 text-body-sm text-secondary-text"
          >
            <p className="font-semibold text-primary-text">
              Backend Scope Notice
            </p>
            <p className="mt-1">
              Global payment and refund list endpoints do not exist in the
              current FastAPI backend. Use a Trip ID to inspect a trip&apos;s
              payment and refunds, or a Refund ID to inspect a specific refund.
            </p>
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Lookup Payment or Refund</CardTitle>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-3">
              <div>
                <label
                  htmlFor="payment-lookup-mode"
                  className="mb-1.5 block text-body-sm font-medium text-primary-text"
                >
                  Lookup By
                </label>
                <select
                  id="payment-lookup-mode"
                  value={mode}
                  onChange={(e) => {
                    setMode(e.target.value as PaymentLookupMode);
                    setValidationError(null);
                  }}
                  className="w-full rounded-lg border border-border-default bg-surface-card px-3 py-2 text-body-sm text-primary-text focus:border-primary focus:outline-none"
                >
                  <option value="trip_id">Trip ID (Payment + Refunds)</option>
                  <option value="refund_id">Refund ID</option>
                </select>
              </div>

              <div className="sm:col-span-2">
                <label
                  htmlFor="payment-lookup-id"
                  className="mb-1.5 block text-body-sm font-medium text-primary-text"
                >
                  {mode === "trip_id" ? "Trip UUID" : "Refund UUID"}
                </label>
                <input
                  id="payment-lookup-id"
                  type="text"
                  value={inputValue}
                  onChange={(e) => setInputValue(e.target.value)}
                  placeholder="e.g. 550e8400-e29b-41d4-a716-446655440000"
                  className="w-full rounded-lg border border-border-default bg-surface-card px-3 py-2 font-mono text-body-sm text-primary-text focus:border-primary focus:outline-none"
                />
              </div>
            </div>

            {validationError && (
              <p role="alert" className="text-body-sm text-danger">
                {validationError}
              </p>
            )}

            <div className="flex flex-wrap gap-3">
              <Button type="submit" disabled={isFetching}>
                {isFetching ? "Looking up..." : "Lookup Record"}
              </Button>
              {submittedId && (
                <Button type="button" variant="secondary" onClick={handleReset}>
                  Clear
                </Button>
              )}
            </div>
          </form>
        </CardContent>
      </Card>

      {!submittedId && (
        <Card>
          <CardContent className="py-10 text-center text-body-sm text-secondary-text">
            Enter a Trip UUID or Refund UUID above to inspect payment or refund
            details.
          </CardContent>
        </Card>
      )}

      {submittedId && isLoading && (
        <Card>
          <CardContent className="py-10 text-center text-body-sm text-secondary-text">
            Loading payment record...
          </CardContent>
        </Card>
      )}

      {submittedId && activeError ? (
        <Card>
          <CardContent className="space-y-3 py-6">
            <p role="alert" className="text-body-sm text-danger">
              {extractApiErrorMessage(
                activeError,
                "Failed to load payment or refund record.",
              )}
            </p>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => {
                if (submittedMode === "trip_id") {
                  void paymentQuery.refetch();
                } else {
                  void refundQuery.refetch();
                }
              }}
            >
              Retry
            </Button>
          </CardContent>
        </Card>
      ) : null}

      {submittedMode === "trip_id" && payment && (
        <div className="space-y-6">
          <Card>
            <CardHeader className="flex flex-row items-center justify-between gap-4">
              <CardTitle>Payment Details</CardTitle>
              <Badge variant={getPaymentStatusVariant(payment.status)}>
                {payment.status}
              </Badge>
            </CardHeader>
            <CardContent>
              <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Payment ID
                  </dt>
                  <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                    {payment.id}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Trip ID
                  </dt>
                  <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                    {payment.trip_id}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Passenger ID
                  </dt>
                  <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                    {payment.passenger_id}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Amount
                  </dt>
                  <dd className="mt-1 text-h3 font-semibold text-primary-text">
                    {formatInrFromPaise(payment.amount_paise)}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Captured Amount
                  </dt>
                  <dd className="mt-1 text-body-sm text-primary-text">
                    {formatInrFromPaise(payment.captured_amount_paise)}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Refunded Amount
                  </dt>
                  <dd className="mt-1 text-body-sm text-primary-text">
                    {formatInrFromPaise(payment.refunded_amount_paise)}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Method / Provider
                  </dt>
                  <dd className="mt-1 text-body-sm text-primary-text">
                    {payment.method} / {payment.provider}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Gateway Order / Payment ID
                  </dt>
                  <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                    {payment.gateway_order_id ?? "—"} /{" "}
                    {payment.gateway_payment_id ?? "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-caption font-medium text-secondary-text">
                    Paid / Failed At
                  </dt>
                  <dd className="mt-1 text-body-sm text-primary-text">
                    {formatDateTime(payment.paid_at)} /{" "}
                    {formatDateTime(payment.failed_at)}
                  </dd>
                </div>
              </dl>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Associated Refunds</CardTitle>
            </CardHeader>
            <CardContent>
              {paymentRefundsQuery.isLoading && (
                <p className="text-body-sm text-secondary-text">
                  Loading refunds...
                </p>
              )}
              {paymentRefundsQuery.isError && (
                <p role="alert" className="text-body-sm text-danger">
                  {extractApiErrorMessage(
                    paymentRefundsQuery.error,
                    "Failed to load refunds for this payment.",
                  )}
                </p>
              )}
              {paymentRefundsQuery.data &&
                paymentRefundsQuery.data.length === 0 && (
                  <p className="text-body-sm text-secondary-text">
                    No refunds recorded for this payment.
                  </p>
                )}
              {paymentRefundsQuery.data &&
                paymentRefundsQuery.data.length > 0 && (
                  <div className="space-y-3">
                    {paymentRefundsQuery.data.map((refund) => (
                      <div
                        key={refund.id}
                        className="rounded-lg border border-border-default p-4"
                      >
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <span className="font-mono text-body-sm text-primary-text">
                            {refund.id}
                          </span>
                          <Badge variant={getPaymentStatusVariant(refund.status)}>
                            {refund.status}
                          </Badge>
                        </div>
                        <div className="mt-2 grid gap-2 text-body-sm text-secondary-text sm:grid-cols-3">
                          <span>
                            Amount:{" "}
                            <strong className="text-primary-text">
                              {formatInrFromPaise(refund.amount_paise)}
                            </strong>
                          </span>
                          <span>Reason: {refund.reason}</span>
                          <span>
                            Created: {formatDateTime(refund.created_at)}
                          </span>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
            </CardContent>
          </Card>
        </div>
      )}

      {submittedMode === "refund_id" && refundQuery.data && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-4">
            <CardTitle>Refund Details</CardTitle>
            <Badge variant={getPaymentStatusVariant(refundQuery.data.status)}>
              {refundQuery.data.status}
            </Badge>
          </CardHeader>
          <CardContent>
            <dl className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              <div>
                <dt className="text-caption font-medium text-secondary-text">
                  Refund ID
                </dt>
                <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                  {refundQuery.data.id}
                </dd>
              </div>
              <div>
                <dt className="text-caption font-medium text-secondary-text">
                  Payment ID
                </dt>
                <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                  {refundQuery.data.payment_id}
                </dd>
              </div>
              <div>
                <dt className="text-caption font-medium text-secondary-text">
                  Trip ID
                </dt>
                <dd className="mt-1 break-all font-mono text-body-sm text-primary-text">
                  {refundQuery.data.trip_id}
                </dd>
              </div>
              <div>
                <dt className="text-caption font-medium text-secondary-text">
                  Refund Amount
                </dt>
                <dd className="mt-1 text-h3 font-semibold text-primary-text">
                  {formatInrFromPaise(refundQuery.data.amount_paise)}
                </dd>
              </div>
              <div>
                <dt className="text-caption font-medium text-secondary-text">
                  Method / Provider
                </dt>
                <dd className="mt-1 text-body-sm text-primary-text">
                  {refundQuery.data.method} / {refundQuery.data.provider}
                </dd>
              </div>
              <div>
                <dt className="text-caption font-medium text-secondary-text">
                  Manual Review Required
                </dt>
                <dd className="mt-1 text-body-sm text-primary-text">
                  {refundQuery.data.manual_review_required ? "Yes" : "No"}
                </dd>
              </div>
              <div className="sm:col-span-2 lg:col-span-3">
                <dt className="text-caption font-medium text-secondary-text">
                  Reason
                </dt>
                <dd className="mt-1 text-body-sm text-primary-text">
                  {refundQuery.data.reason}
                </dd>
              </div>
            </dl>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
