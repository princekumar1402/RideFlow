import { useEffect, useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Info, RefreshCw, Search } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useMyRefundsQuery,
  usePaymentRefundsQuery,
  useRefundQuery,
} from "@/hooks/passenger";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type { RefundRead, RefundStatus } from "@/types/passenger";

const PAGE_SIZE = 20;

function getRefundVariant(status: RefundStatus) {
  switch (status) {
    case "succeeded":
      return "success" as const;
    case "failed":
    case "cancelled":
      return "danger" as const;
    case "pending":
    case "processing":
      return "warning" as const;
    default:
      return "neutral" as const;
  }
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

export function RefundStatusPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const paymentIdParam = searchParams.get("paymentId")?.trim() || "";
  const refundIdParam = searchParams.get("refundId")?.trim() || "";

  const [lookupMode, setLookupMode] = useState<"payment" | "refund">(
    refundIdParam ? "refund" : "payment"
  );
  const [idInput, setIdInput] = useState(refundIdParam || paymentIdParam);
  const [statusFilter, setStatusFilter] = useState("");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    if (refundIdParam) {
      setLookupMode("refund");
      setIdInput(refundIdParam);
    } else if (paymentIdParam) {
      setLookupMode("payment");
      setIdInput(paymentIdParam);
    }
  }, [paymentIdParam, refundIdParam]);

  const isFilteredLookup = Boolean(paymentIdParam || refundIdParam);

  const myRefundsQuery = useMyRefundsQuery(
    {
      status: statusFilter || undefined,
      limit: PAGE_SIZE,
      offset,
    },
    !isFilteredLookup
  );

  const paymentRefundsQuery = usePaymentRefundsQuery(
    paymentIdParam || undefined,
    Boolean(paymentIdParam) && !refundIdParam
  );
  const singleRefundQuery = useRefundQuery(
    refundIdParam || undefined,
    Boolean(refundIdParam)
  );

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = idInput.trim();
    if (!cleaned) {
      setSearchParams({});
      return;
    }
    if (lookupMode === "payment") {
      setSearchParams({ paymentId: cleaned });
    } else {
      setSearchParams({ refundId: cleaned });
    }
  };

  const refunds: RefundRead[] = refundIdParam
    ? singleRefundQuery.data
      ? [singleRefundQuery.data]
      : []
    : paymentIdParam
      ? (paymentRefundsQuery.data?.items ?? [])
      : (myRefundsQuery.data?.items ?? []);

  const totalRefunds = !isFilteredLookup
    ? (myRefundsQuery.data?.total ?? 0)
    : paymentIdParam
      ? (paymentRefundsQuery.data?.total ?? refunds.length)
      : refunds.length;

  const hasPrev = !isFilteredLookup && offset > 0;
  const hasNext = !isFilteredLookup && offset + refunds.length < totalRefunds;

  const isLoading = refundIdParam
    ? singleRefundQuery.isLoading
    : paymentIdParam
      ? paymentRefundsQuery.isLoading
      : myRefundsQuery.isLoading;
  const activeError = refundIdParam
    ? singleRefundQuery.error
    : paymentIdParam
      ? paymentRefundsQuery.error
      : myRefundsQuery.error;

  return (
    <div className="flex flex-col gap-gutter-lg">
      <div>
        <h1 className="text-headline-lg text-foreground">Refund Status</h1>
        <p className="text-body-md text-secondary-text">
          Track your refund requests and inspect status updates by Payment ID or
          Refund ID.
        </p>
      </div>

      {/* Read-Only Notice */}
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
            Read-Only Refund Tracking
          </p>
          <p className="mt-0.5">
            Refund initiation is restricted to RideFlow Operations/Admin
            accounts. Refunds are only marked succeeded once confirmed by the
            backend.
          </p>
        </div>
      </div>

      {/* Lookup Card */}
      <Card>
        <CardHeader className="border-b border-border pb-3">
          <CardTitle>Lookup Refund Status</CardTitle>
        </CardHeader>
        <CardContent className="pt-gutter-md">
          <form
            onSubmit={handleSearch}
            className="flex flex-col gap-gutter-sm sm:flex-row sm:items-center"
          >
            <div className="flex gap-1.5">
              <button
                type="button"
                aria-pressed={lookupMode === "payment"}
                onClick={() => setLookupMode("payment")}
                className={
                  lookupMode === "payment"
                    ? "rounded bg-primary px-3 py-2 text-label-sm text-primary-foreground"
                    : "rounded border border-border bg-surface px-3 py-2 text-label-sm text-foreground hover:bg-surface-subtle"
                }
              >
                By Payment ID
              </button>
              <button
                type="button"
                aria-pressed={lookupMode === "refund"}
                onClick={() => setLookupMode("refund")}
                className={
                  lookupMode === "refund"
                    ? "rounded bg-primary px-3 py-2 text-label-sm text-primary-foreground"
                    : "rounded border border-border bg-surface px-3 py-2 text-label-sm text-foreground hover:bg-surface-subtle"
                }
              >
                By Refund ID
              </button>
            </div>

            <div className="relative flex-1">
              <Search
                className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-secondary-text"
                aria-hidden="true"
              />
              <input
                type="text"
                aria-label={
                  lookupMode === "payment" ? "Payment ID" : "Refund ID"
                }
                placeholder={
                  lookupMode === "payment"
                    ? "Enter Payment UUID..."
                    : "Enter Refund UUID..."
                }
                value={idInput}
                onChange={(e) => setIdInput(e.target.value)}
                className="w-full rounded border border-border bg-surface py-2 pl-9 pr-3 font-mono text-mono-sm text-foreground focus:border-primary focus:outline-none focus:ring-2 focus:ring-primary-container"
              />
            </div>

            <Button type="submit">Lookup</Button>
            {isFilteredLookup ? (
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  setIdInput("");
                  setSearchParams({});
                }}
              >
                Show All
              </Button>
            ) : null}
          </form>
        </CardContent>
      </Card>

      {/* Results Card */}
      <Card>
        <CardHeader className="flex flex-col gap-3 border-b border-border pb-3 sm:flex-row sm:items-center sm:justify-between">
          <CardTitle>
            {isFilteredLookup ? "Lookup Refund Records" : "My Refunds"}
          </CardTitle>
          {!isFilteredLookup ? (
            <select
              aria-label="Filter by refund status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
              }}
              className="h-9 rounded border border-border bg-surface px-2.5 text-body-sm text-foreground"
            >
              <option value="">All Statuses</option>
              <option value="pending">pending</option>
              <option value="processing">processing</option>
              <option value="succeeded">succeeded</option>
              <option value="failed">failed</option>
              <option value="cancelled">cancelled</option>
            </select>
          ) : null}
        </CardHeader>
        <CardContent className="space-y-4 pt-gutter-md text-body-sm">
          {isLoading ? (
            <div
              aria-busy="true"
              className="h-28 animate-pulse rounded bg-surface-subtle"
            />
          ) : activeError ? (
            <div
              role="alert"
              className="flex flex-col justify-between gap-3 rounded bg-danger-container p-gutter-md text-danger-on-container sm:flex-row sm:items-center"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  {extractApiErrorMessage(
                    activeError,
                    "Unable to retrieve refund status."
                  )}
                </span>
              </div>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => {
                  if (refundIdParam) {
                    void singleRefundQuery.refetch();
                  } else if (paymentIdParam) {
                    void paymentRefundsQuery.refetch();
                  } else {
                    void myRefundsQuery.refetch();
                  }
                }}
              >
                <RefreshCw className="h-4 w-4" aria-hidden="true" />
                <span>Retry</span>
              </Button>
            </div>
          ) : refunds.length === 0 && offset === 0 ? (
            <p className="py-6 text-center text-secondary-text">
              {isFilteredLookup
                ? "No refund records found for this lookup."
                : "No refund records found."}
            </p>
          ) : (
            <>
              {refunds.length === 0 ? (
                <p className="py-6 text-center text-secondary-text">
                  No more refund records on this page. Use Previous to return.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full border-collapse text-left">
                    <thead>
                      <tr className="border-b border-border text-label-sm text-secondary-text">
                        <th className="py-2 pr-4 font-medium">Refund ID</th>
                        <th className="py-2 pr-4 font-medium">Status</th>
                        <th className="py-2 pr-4 font-medium">Amount</th>
                        <th className="py-2 pr-4 font-medium">Reason</th>
                        <th className="py-2 font-medium">Updated</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {refunds.map((ref) => (
                        <tr key={ref.id}>
                          <td className="py-3 pr-4 font-mono text-mono-sm text-foreground">
                            <div>{ref.id}</div>
                            <div className="text-secondary-text">
                              PAY {ref.payment_id}
                            </div>
                          </td>
                          <td className="py-3 pr-4">
                            <Badge variant={getRefundVariant(ref.status)}>
                              {ref.status}
                            </Badge>
                          </td>
                          <td className="py-3 pr-4 tabular-nums font-medium text-foreground">
                            {formatInrFromPaise(ref.amount_paise)}
                          </td>
                          <td className="py-3 pr-4 text-surface-on-subtle">
                            {ref.reason}
                          </td>
                          <td className="py-3 text-secondary-text">
                            {formatTimestamp(ref.processed_at ?? ref.updated_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              {!isFilteredLookup ? (
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
                  <span className="text-xs text-secondary-text">
                    Showing {refunds.length} of {totalRefunds} refunds
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasPrev}
                      onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                    >
                      <ArrowLeft className="h-4 w-4" aria-hidden="true" />
                      <span>Previous</span>
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      disabled={!hasNext}
                      onClick={() => setOffset(offset + PAGE_SIZE)}
                    >
                      <span>Next</span>
                      <ArrowRight className="h-4 w-4" aria-hidden="true" />
                    </Button>
                  </div>
                </div>
              ) : null}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
