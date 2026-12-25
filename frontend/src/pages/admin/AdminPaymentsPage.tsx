import { useState } from "react";
import { ArrowLeft, ArrowRight } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useAdminPaymentRefundsQuery,
  useAdminPaymentsListQuery,
  useAdminRefundLookupQuery,
  useAdminRefundsListQuery,
  useAdminTripPaymentQuery,
} from "@/hooks/admin/useAdminOperations";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";

const PAGE_SIZE = 20;
const UUID_REGEX =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type PaymentLookupMode = "trip_id" | "refund_id";
type AdminPaymentTab = "payments" | "refunds" | "lookup";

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
  const [activeTab, setActiveTab] = useState<AdminPaymentTab>("payments");

  // Global payments list state
  const [payOffset, setPayOffset] = useState(0);
  const [payStatus, setPayStatus] = useState("");
  const [payMethod, setPayMethod] = useState("");
  const [payProvider, setPayProvider] = useState("");

  // Global refunds list state
  const [refOffset, setRefOffset] = useState(0);
  const [refStatus, setRefStatus] = useState("");
  const [refManualReviewOnly, setRefManualReviewOnly] = useState(false);

  // Direct lookup state
  const [mode, setMode] = useState<PaymentLookupMode>("trip_id");
  const [inputValue, setInputValue] = useState("");
  const [submittedId, setSubmittedId] = useState("");
  const [submittedMode, setSubmittedMode] = useState<PaymentLookupMode>("trip_id");
  const [validationError, setValidationError] = useState<string | null>(null);

  const paymentsListQuery = useAdminPaymentsListQuery(
    {
      status: payStatus || undefined,
      method: payMethod || undefined,
      provider: payProvider || undefined,
      limit: PAGE_SIZE,
      offset: payOffset,
    },
    activeTab === "payments",
  );

  const refundsListQuery = useAdminRefundsListQuery(
    {
      status: refStatus || undefined,
      manual_review_required: refManualReviewOnly ? true : undefined,
      limit: PAGE_SIZE,
      offset: refOffset,
    },
    activeTab === "refunds",
  );

  const paymentQuery = useAdminTripPaymentQuery(
    submittedId,
    activeTab === "lookup" &&
      submittedMode === "trip_id" &&
      Boolean(submittedId),
  );
  const payment = paymentQuery.data;

  const paymentRefundsQuery = useAdminPaymentRefundsQuery(
    payment?.id,
    activeTab === "lookup" &&
      submittedMode === "trip_id" &&
      Boolean(payment?.id),
  );

  const refundQuery = useAdminRefundLookupQuery(
    submittedId,
    activeTab === "lookup" &&
      submittedMode === "refund_id" &&
      Boolean(submittedId),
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

  const payItems = paymentsListQuery.data?.items ?? [];
  const totalPay = paymentsListQuery.data?.total ?? 0;
  const hasPrevPay = payOffset > 0;
  const hasNextPay = payOffset + payItems.length < totalPay;

  const refItems = refundsListQuery.data?.items ?? [];
  const totalRef = refundsListQuery.data?.total ?? 0;
  const hasPrevRef = refOffset > 0;
  const hasNextRef = refOffset + refItems.length < totalRef;

  const isLoadingLookup =
    submittedMode === "trip_id" ? paymentQuery.isLoading : refundQuery.isLoading;
  const isFetchingLookup =
    submittedMode === "trip_id" ? paymentQuery.isFetching : refundQuery.isFetching;
  const activeLookupError =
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
            Browse global payments and refunds or inspect records by Trip ID or
            Refund ID.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant={activeTab === "payments" ? "default" : "secondary"}
            onClick={() => setActiveTab("payments")}
          >
            Payments
          </Button>
          <Button
            type="button"
            size="sm"
            variant={activeTab === "refunds" ? "default" : "secondary"}
            onClick={() => setActiveTab("refunds")}
          >
            Refunds
          </Button>
          <Button
            type="button"
            size="sm"
            variant={activeTab === "lookup" ? "default" : "secondary"}
            onClick={() => setActiveTab("lookup")}
          >
            Direct Lookup
          </Button>
        </div>
      </div>

      {activeTab === "payments" ? (
        <Card>
          <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <CardTitle>All Payments</CardTitle>
            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter payments by status"
                value={payStatus}
                onChange={(e) => {
                  setPayStatus(e.target.value);
                  setPayOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Statuses</option>
                <option value="pending">pending</option>
                <option value="authorized">authorized</option>
                <option value="captured">captured</option>
                <option value="failed">failed</option>
                <option value="cancelled">cancelled</option>
                <option value="partially_refunded">partially_refunded</option>
                <option value="refunded">refunded</option>
              </select>
              <select
                aria-label="Filter payments by method"
                value={payMethod}
                onChange={(e) => {
                  setPayMethod(e.target.value);
                  setPayOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Methods</option>
                <option value="online_gateway">online_gateway</option>
                <option value="cash">cash</option>
              </select>
              <select
                aria-label="Filter payments by provider"
                value={payProvider}
                onChange={(e) => {
                  setPayProvider(e.target.value);
                  setPayOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Providers</option>
                <option value="razorpay">razorpay</option>
                <option value="fake">fake</option>
                <option value="cash">cash</option>
              </select>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            {paymentsListQuery.isLoading ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                Loading payments...
              </p>
            ) : paymentsListQuery.isError ? (
              <div
                role="alert"
                className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
              >
                <span>
                  {extractApiErrorMessage(
                    paymentsListQuery.error,
                    "Unable to load payments.",
                  )}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => void paymentsListQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : payItems.length === 0 && payOffset === 0 ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                No payments match the selected filters.
              </p>
            ) : (
              <>
                {payItems.length === 0 ? (
                  <p className="py-8 text-center text-body-sm text-secondary-text">
                    No more payments on this page. Use Previous to return.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-body-sm">
                      <thead>
                        <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                          <th className="py-3 pr-4 font-semibold">Payment / Trip</th>
                          <th className="py-3 pr-4 font-semibold">Passenger</th>
                          <th className="py-3 pr-4 font-semibold">Method / Provider</th>
                          <th className="py-3 pr-4 font-semibold">Amount</th>
                          <th className="py-3 pr-4 font-semibold">Status</th>
                          <th className="py-3 pr-4 font-semibold">Gateway Ref</th>
                          <th className="py-3 font-semibold">Created</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {payItems.map((item) => (
                          <tr key={item.id}>
                            <td className="py-3 pr-4 font-mono text-xs text-foreground">
                              <div>{item.id.slice(0, 8)}</div>
                              <div className="text-secondary-text">
                                TRIP {item.trip_id.slice(0, 8)}
                              </div>
                            </td>
                            <td className="py-3 pr-4 font-mono text-xs text-secondary-text">
                              {item.passenger_id.slice(0, 8)}
                            </td>
                            <td className="py-3 pr-4 text-xs text-foreground">
                              {item.method} ({item.provider})
                            </td>
                            <td className="py-3 pr-4 font-semibold tabular-nums text-foreground">
                              {formatInrFromPaise(item.amount_paise)}
                            </td>
                            <td className="py-3 pr-4">
                              <Badge variant={getPaymentStatusVariant(item.status)}>
                                {item.status}
                              </Badge>
                            </td>
                            <td className="py-3 pr-4 font-mono text-xs text-secondary-text">
                              {item.gateway_payment_id ?? item.gateway_order_id ?? "—"}
                            </td>
                            <td className="py-3 text-xs text-secondary-text">
                              {formatDateTime(item.created_at)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-4">
                  <span className="text-xs text-secondary-text">
                    Showing {payItems.length} of {totalPay} payments
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasPrevPay}
                      onClick={() =>
                        setPayOffset(Math.max(0, payOffset - PAGE_SIZE))
                      }
                    >
                      <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                      Previous
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasNextPay}
                      onClick={() => setPayOffset(payOffset + PAGE_SIZE)}
                    >
                      Next
                      <ArrowRight className="h-4 w-4" aria-hidden={true} />
                    </Button>
                  </div>
                </div>
              </>
            )}
          </CardContent>
        </Card>
      ) : activeTab === "refunds" ? (
        <Card>
          <CardHeader className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <CardTitle>All Refunds</CardTitle>
            <div className="flex flex-wrap items-center gap-3">
              <select
                aria-label="Filter refunds by status"
                value={refStatus}
                onChange={(e) => {
                  setRefStatus(e.target.value);
                  setRefOffset(0);
                }}
                className="h-9 rounded border border-border bg-surface px-2.5 text-xs text-foreground"
              >
                <option value="">All Statuses</option>
                <option value="pending">pending</option>
                <option value="processing">processing</option>
                <option value="succeeded">succeeded</option>
                <option value="failed">failed</option>
                <option value="cancelled">cancelled</option>
              </select>
              <label className="flex items-center gap-1.5 text-xs text-foreground">
                <input
                  type="checkbox"
                  checked={refManualReviewOnly}
                  onChange={(e) => {
                    setRefManualReviewOnly(e.target.checked);
                    setRefOffset(0);
                  }}
                />
                Manual Review Only
              </label>
            </div>
          </CardHeader>
          <CardContent className="space-y-4">
            {refundsListQuery.isLoading ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                Loading refunds...
              </p>
            ) : refundsListQuery.isError ? (
              <div
                role="alert"
                className="flex items-center justify-between gap-4 rounded border border-danger/30 bg-danger-container p-4 text-body-sm text-danger-on-container"
              >
                <span>
                  {extractApiErrorMessage(
                    refundsListQuery.error,
                    "Unable to load refunds.",
                  )}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => void refundsListQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : refItems.length === 0 && refOffset === 0 ? (
              <p className="py-10 text-center text-body-sm text-secondary-text">
                No refunds match the selected filters.
              </p>
            ) : (
              <>
                {refItems.length === 0 ? (
                  <p className="py-8 text-center text-body-sm text-secondary-text">
                    No more refunds on this page. Use Previous to return.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-body-sm">
                      <thead>
                        <tr className="border-b border-border text-xs uppercase tracking-wider text-secondary-text">
                          <th className="py-3 pr-4 font-semibold">Refund / Payment</th>
                          <th className="py-3 pr-4 font-semibold">Amount</th>
                          <th className="py-3 pr-4 font-semibold">Status</th>
                          <th className="py-3 pr-4 font-semibold">Reason</th>
                          <th className="py-3 font-semibold">Created</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-border">
                        {refItems.map((ref) => (
                          <tr key={ref.id}>
                            <td className="py-3 pr-4 font-mono text-xs text-foreground">
                              <div>{ref.id.slice(0, 8)}</div>
                              <div className="text-secondary-text">
                                PAY {ref.payment_id.slice(0, 8)}
                              </div>
                            </td>
                            <td className="py-3 pr-4 font-semibold tabular-nums text-foreground">
                              {formatInrFromPaise(ref.amount_paise)}
                            </td>
                            <td className="py-3 pr-4">
                              <Badge variant={getPaymentStatusVariant(ref.status)}>
                                {ref.status}
                              </Badge>
                            </td>
                            <td className="py-3 pr-4 text-xs text-secondary-text">
                              {ref.reason}
                            </td>
                            <td className="py-3 text-xs text-secondary-text">
                              {formatDateTime(ref.created_at)}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}

                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-4">
                  <span className="text-xs text-secondary-text">
                    Showing {refItems.length} of {totalRef} refunds
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasPrevRef}
                      onClick={() =>
                        setRefOffset(Math.max(0, refOffset - PAGE_SIZE))
                      }
                    >
                      <ArrowLeft className="h-4 w-4" aria-hidden={true} />
                      Previous
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasNextRef}
                      onClick={() => setRefOffset(refOffset + PAGE_SIZE)}
                    >
                      Next
                      <ArrowRight className="h-4 w-4" aria-hidden={true} />
                    </Button>
                  </div>
                </div>
              </>
            )}
          </CardContent>
        </Card>
      ) : (
        <>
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
                      <option value="trip_id">
                        Trip ID (Payment + Refunds)
                      </option>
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
                  <Button type="submit" disabled={isFetchingLookup}>
                    {isFetchingLookup ? "Looking up..." : "Lookup Record"}
                  </Button>
                  {submittedId && (
                    <Button
                      type="button"
                      variant="secondary"
                      onClick={handleReset}
                    >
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
                Enter a Trip UUID or Refund UUID above to inspect payment or
                refund details.
              </CardContent>
            </Card>
          )}

          {submittedId && isLoadingLookup && (
            <Card>
              <CardContent className="py-10 text-center text-body-sm text-secondary-text">
                Loading payment record...
              </CardContent>
            </Card>
          )}

          {submittedId && activeLookupError ? (
            <Card>
              <CardContent className="space-y-3 py-6">
                <p role="alert" className="text-body-sm text-danger">
                  {extractApiErrorMessage(
                    activeLookupError,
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
                      <dt className="text-caption text-secondary-text">
                        Payment ID
                      </dt>
                      <dd className="mt-1 font-mono text-body-sm text-primary-text">
                        {payment.id}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption text-secondary-text">
                        Method / Provider
                      </dt>
                      <dd className="mt-1 text-body-sm text-primary-text">
                        {payment.method} / {payment.provider}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption text-secondary-text">
                        Amount
                      </dt>
                      <dd className="mt-1 text-body-sm font-semibold tabular-nums text-primary-text">
                        {formatInrFromPaise(payment.amount_paise)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption text-secondary-text">
                        Captured
                      </dt>
                      <dd className="mt-1 text-body-sm tabular-nums text-primary-text">
                        {formatInrFromPaise(payment.captured_amount_paise)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption text-secondary-text">
                        Refunded
                      </dt>
                      <dd className="mt-1 text-body-sm tabular-nums text-primary-text">
                        {formatInrFromPaise(payment.refunded_amount_paise)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-caption text-secondary-text">
                        Created
                      </dt>
                      <dd className="mt-1 text-body-sm text-primary-text">
                        {formatDateTime(payment.created_at)}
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
                  {paymentRefundsQuery.isLoading ? (
                    <p className="text-body-sm text-secondary-text">
                      Loading refunds...
                    </p>
                  ) : paymentRefundsQuery.data?.items?.length ? (
                    <div className="space-y-2">
                      {paymentRefundsQuery.data.items.map((ref) => (
                        <div
                          key={ref.id}
                          className="flex flex-wrap items-center justify-between gap-2 rounded border border-border p-3 text-body-sm"
                        >
                          <div>
                            <span className="font-mono text-xs">{ref.id}</span>
                            <div className="text-xs text-secondary-text">
                              Reason: {ref.reason}
                            </div>
                          </div>
                          <span className="tabular-nums font-medium">
                            {formatInrFromPaise(ref.amount_paise)}
                          </span>
                          <Badge variant={getPaymentStatusVariant(ref.status)}>
                            {ref.status}
                          </Badge>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-body-sm text-secondary-text">
                      No refunds recorded for this payment.
                    </p>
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
                    <dt className="text-caption text-secondary-text">
                      Refund ID
                    </dt>
                    <dd className="mt-1 font-mono text-body-sm text-primary-text">
                      {refundQuery.data.id}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption text-secondary-text">
                      Payment ID
                    </dt>
                    <dd className="mt-1 font-mono text-body-sm text-primary-text">
                      {refundQuery.data.payment_id}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption text-secondary-text">Amount</dt>
                    <dd className="mt-1 text-body-sm font-semibold tabular-nums text-primary-text">
                      {formatInrFromPaise(refundQuery.data.amount_paise)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-caption text-secondary-text">Reason</dt>
                    <dd className="mt-1 text-body-sm text-primary-text">
                      {refundQuery.data.reason}
                    </dd>
                  </div>
                </dl>
              </CardContent>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
