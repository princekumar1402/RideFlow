import { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, Info, Navigation } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useDriverEarningsLedgerQuery, useDriverProfileQuery } from "@/hooks/driver";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type { LedgerEntryType } from "@/types/driver";

const PAGE_SIZE = 20;

const ENTRY_TYPE_LABELS: Record<LedgerEntryType, string> = {
  trip_earning_credit: "Trip Earning",
  cash_commission_debit: "Cash Commission",
  refund_reversal_debit: "Refund Reversal",
  cash_refund_credit: "Cash Refund Credit",
  cancellation_share_credit: "Cancellation Share",
  payout_reserve_debit: "Payout Reserved",
  payout_release_credit: "Payout Released",
  admin_adjustment: "Admin Adjustment",
};

function formatDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function DriverTripHistoryPage() {
  const [offset, setOffset] = useState(0);
  const { data: profile, isLoading: profileLoading } = useDriverProfileQuery();
  const ledgerQuery = useDriverEarningsLedgerQuery(
    { limit: PAGE_SIZE, offset },
    Boolean(profile),
  );

  const entries = ledgerQuery.data ?? [];
  const hasPrev = offset > 0;
  const hasNext = entries.length === PAGE_SIZE;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-slate-900">
            Trip History
          </h1>
          <p className="text-sm text-slate-500">
            Completed trip earnings and settlement entries linked to your driver ledger.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link
            to="/driver/earnings"
            className="inline-flex h-10 items-center justify-center rounded-xl border border-slate-200 bg-white px-4 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            View Earnings Summary
          </Link>
        </div>
      </div>

      <div
        role="note"
        className="flex items-start gap-3 rounded-xl border border-blue-200 bg-blue-50 px-4 py-3 text-sm text-blue-900"
      >
        <Info className="mt-0.5 h-4 w-4 shrink-0 text-blue-600" aria-hidden="true" />
        <p>
          <strong>Ledger-backed history:</strong> RideFlow currently surfaces driver trip
          history from your settled earnings ledger. Zero-earning or unsettled cancelled
          trips without a ledger entry do not appear in this list.
        </p>
      </div>

      {profileLoading || ledgerQuery.isLoading ? (
        <Card>
          <CardContent className="py-12 text-center text-sm text-slate-500">
            Loading trip history...
          </CardContent>
        </Card>
      ) : ledgerQuery.isError ? (
        <Card>
          <CardContent className="py-8">
            <div
              role="alert"
              className="flex flex-col items-start justify-between gap-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 sm:flex-row sm:items-center"
            >
              <div className="flex items-center gap-2">
                <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span>
                  {extractApiErrorMessage(
                    ledgerQuery.error,
                    "Unable to load trip history right now.",
                  )}
                </span>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void ledgerQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          </CardContent>
        </Card>
      ) : entries.length === 0 && offset === 0 ? (
        <Card>
          <CardContent className="py-12 text-center">
            <Navigation
              className="mx-auto mb-3 h-10 w-10 text-slate-300"
              aria-hidden="true"
            />
            <p className="text-base font-semibold text-slate-900">
              No trip ledger entries yet
            </p>
            <p className="mt-1 text-sm text-slate-500">
              Go online from your dashboard to accept ride offers and earn on completed trips.
            </p>
            <Link
              to="/driver"
              className="mt-4 inline-flex h-10 items-center justify-center rounded-xl bg-primary px-4 text-sm font-medium text-white hover:bg-primary/90"
            >
              Back to Dashboard
            </Link>
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between gap-4">
            <div>
              <CardTitle>Trip &amp; Ledger Entries</CardTitle>
              <p className="text-sm text-slate-500">
                {entries.length === 0
                  ? "No more trip ledger entries on this page."
                  : `Showing entries ${offset + 1}–${offset + entries.length}`}
              </p>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            {entries.length === 0 ? (
              <p className="py-8 text-center text-sm text-slate-500">
                No trip ledger entries on this page. Use Previous to return.
              </p>
            ) : (
              <div className="divide-y divide-slate-100">
                {entries.map((entry) => {
                  const isCredit = entry.amount_paise >= 0;
                  return (
                    <div
                      key={entry.id}
                      className="flex flex-col justify-between gap-3 py-4 first:pt-0 last:pb-0 sm:flex-row sm:items-center"
                    >
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant="neutral">
                            {ENTRY_TYPE_LABELS[entry.entry_type] ?? entry.entry_type}
                          </Badge>
                          <span className="text-xs text-slate-500">
                            {formatDateTime(entry.created_at)}
                          </span>
                        </div>
                        <p className="text-sm font-medium text-slate-900">
                          {entry.description}
                        </p>
                        {entry.trip_id && (
                          <p className="text-xs text-slate-500">
                            Trip ID:{" "}
                            <Link
                              to={`/driver/trips/${entry.trip_id}`}
                              className="font-mono font-medium text-primary hover:underline"
                            >
                              {entry.trip_id}
                            </Link>
                          </p>
                        )}
                      </div>

                      <div className="flex items-center justify-between gap-4 sm:justify-end">
                        <span
                          className={`text-base font-semibold tabular-nums ${
                            isCredit ? "text-emerald-700" : "text-rose-700"
                          }`}
                        >
                          {isCredit ? "+" : ""}
                          {formatInrFromPaise(entry.amount_paise)}
                        </span>
                        {entry.trip_id && (
                          <Link
                            to={`/driver/trips/${entry.trip_id}`}
                            className="inline-flex h-8 items-center justify-center rounded-lg border border-slate-200 px-3 text-xs font-medium text-slate-700 hover:bg-slate-50"
                          >
                            View Trip
                          </Link>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            <div className="flex items-center justify-between border-t border-slate-100 pt-4">
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={!hasPrev || ledgerQuery.isFetching}
                onClick={() => setOffset((prev) => Math.max(0, prev - PAGE_SIZE))}
              >
                <ArrowLeft className="mr-1.5 h-4 w-4" aria-hidden="true" />
                Previous
              </Button>
              <span className="text-xs text-slate-500">
                Page {Math.floor(offset / PAGE_SIZE) + 1}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={!hasNext || ledgerQuery.isFetching}
                onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
              >
                Next
                <ArrowRight className="ml-1.5 h-4 w-4" aria-hidden="true" />
              </Button>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
