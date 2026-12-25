import { useState } from "react";
import { AlertCircle, ArrowLeft, ArrowRight, CreditCard, ReceiptText, Wallet } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useDriverEarningsLedgerQuery,
  useDriverEarningsSummaryQuery,
  useDriverProfileQuery,
} from "@/hooks/driver";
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

export function DriverEarningsPage() {
  const [offset, setOffset] = useState(0);
  const { data: profile, isLoading: profileLoading } = useDriverProfileQuery();
  const summaryQuery = useDriverEarningsSummaryQuery(Boolean(profile));
  const ledgerQuery = useDriverEarningsLedgerQuery(
    { limit: PAGE_SIZE, offset },
    Boolean(profile),
  );

  const summary = summaryQuery.data;
  const entries = ledgerQuery.data?.items ?? [];
  const totalEntries = ledgerQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + entries.length < totalEntries;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="font-heading text-2xl font-bold text-slate-900">
            Earnings & Ledger
          </h1>
          <p className="text-sm text-slate-500">
            Track your available balance, pending earnings, payouts, and ledger entries.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Link
            to="/driver/trips"
            className="inline-flex h-10 items-center justify-center rounded-xl border border-slate-200 bg-white px-4 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            Trip History
          </Link>
          <Link
            to="/driver/payouts"
            className="inline-flex h-10 items-center justify-center gap-2 rounded-xl bg-primary px-4 text-sm font-medium text-white hover:bg-primary/90"
          >
            <CreditCard className="h-4 w-4" aria-hidden="true" />
            Request Payout
          </Link>
        </div>
      </div>

      {profileLoading || summaryQuery.isLoading ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-slate-500">
            Loading earnings summary...
          </CardContent>
        </Card>
      ) : summaryQuery.isError ? (
        <div
          role="alert"
          className="flex flex-col items-start justify-between gap-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 sm:flex-row sm:items-center"
        >
          <div className="flex items-center gap-2">
            <AlertCircle className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {extractApiErrorMessage(
                summaryQuery.error,
                "Unable to load earnings summary.",
              )}
            </span>
          </div>
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => void summaryQuery.refetch()}
          >
            Retry
          </Button>
        </div>
      ) : summary ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Card className="border-emerald-200 bg-emerald-50/40">
            <CardHeader className="pb-2">
              <p className="flex items-center gap-1.5 text-sm text-emerald-800">
                <Wallet className="h-4 w-4" aria-hidden="true" />
                Available Balance
              </p>
              <CardTitle className="text-2xl font-bold tabular-nums text-emerald-950">
                {formatInrFromPaise(summary.available_balance_paise)}
              </CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-emerald-800">
              Ready to withdraw via your verified payout method.
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <p className="text-sm text-slate-500">Pending Earnings</p>
              <CardTitle className="text-2xl font-bold tabular-nums text-slate-900">
                {formatInrFromPaise(summary.pending_earnings_paise)}
              </CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-slate-500">
              Awaiting trip settlement or payment capture.
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <p className="text-sm text-slate-500">Lifetime Earned</p>
              <CardTitle className="text-2xl font-bold tabular-nums text-slate-900">
                {formatInrFromPaise(summary.lifetime_earned_paise)}
              </CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-slate-500">
              Cumulative net trip earnings credited.
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <p className="text-sm text-slate-500">Reserved for Payout</p>
              <CardTitle className="text-xl font-semibold tabular-nums text-slate-900">
                {formatInrFromPaise(summary.reserved_payout_paise)}
              </CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-slate-500">
              Held for pending or processing payouts.
            </CardContent>
          </Card>

          <Card>
            <CardHeader className="pb-2">
              <p className="text-sm text-slate-500">Settled Payouts</p>
              <CardTitle className="text-xl font-semibold tabular-nums text-slate-900">
                {formatInrFromPaise(summary.settled_payout_paise)}
              </CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-slate-500">
              Total funds paid out to your accounts.
            </CardContent>
          </Card>

          <Card className={summary.deficit_paise > 0 ? "border-amber-200 bg-amber-50/40" : ""}>
            <CardHeader className="pb-2">
              <p className="text-sm text-slate-500">Account Deficit</p>
              <CardTitle
                className={`text-xl font-semibold tabular-nums ${
                  summary.deficit_paise > 0 ? "text-amber-900" : "text-slate-900"
                }`}
              >
                {formatInrFromPaise(summary.deficit_paise)}
              </CardTitle>
            </CardHeader>
            <CardContent className="text-xs text-slate-500">
              {summary.deficit_paise > 0
                ? "Outstanding commission or adjustment balance."
                : "No outstanding deficit."}
            </CardContent>
          </Card>
        </div>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ReceiptText className="h-5 w-5 text-slate-500" aria-hidden="true" />
            Earnings Ledger
          </CardTitle>
          <p className="text-sm text-slate-500">
            Immutable chronological record of all credits, debits, and payout reservations.
          </p>
        </CardHeader>
        <CardContent>
          {ledgerQuery.isLoading ? (
            <p className="py-8 text-center text-sm text-slate-500">
              Loading ledger entries...
            </p>
          ) : ledgerQuery.isError ? (
            <div
              role="alert"
              className="flex flex-col items-start justify-between gap-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 sm:flex-row sm:items-center"
            >
              <span>
                {extractApiErrorMessage(
                  ledgerQuery.error,
                  "Unable to load earnings ledger.",
                )}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void ledgerQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : entries.length === 0 && offset === 0 ? (
            <p className="py-8 text-center text-sm text-slate-500">
              No ledger transactions recorded yet.
            </p>
          ) : (
            <div className="space-y-4">
              {entries.length === 0 ? (
                <p className="py-8 text-center text-sm text-slate-500">
                  No more ledger transactions on this page. Use Previous to return.
                </p>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead>
                      <tr className="border-b border-slate-200 text-xs uppercase tracking-wider text-slate-500">
                        <th className="py-3 pr-4 font-semibold">Date</th>
                        <th className="py-3 pr-4 font-semibold">Type</th>
                        <th className="py-3 pr-4 font-semibold">Description</th>
                        <th className="py-3 pr-4 font-semibold">Reference</th>
                        <th className="py-3 text-right font-semibold">Amount</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {entries.map((entry) => {
                        const isCredit = entry.amount_paise >= 0;
                        return (
                          <tr key={entry.id}>
                            <td className="whitespace-nowrap py-3 pr-4 text-xs text-slate-500">
                              {formatDateTime(entry.created_at)}
                            </td>
                            <td className="whitespace-nowrap py-3 pr-4">
                              <Badge variant="neutral">
                                {ENTRY_TYPE_LABELS[entry.entry_type] ?? entry.entry_type}
                              </Badge>
                            </td>
                            <td className="py-3 pr-4 text-slate-900">
                              {entry.description}
                            </td>
                            <td className="whitespace-nowrap py-3 pr-4 text-xs">
                              {entry.trip_id ? (
                                <Link
                                  to={`/driver/trips/${entry.trip_id}`}
                                  className="font-mono text-primary hover:underline"
                                >
                                  Trip {entry.trip_id.slice(0, 8)}
                                </Link>
                              ) : entry.payout_id ? (
                                <span className="font-mono text-slate-500">
                                  Payout {entry.payout_id.slice(0, 8)}
                                </span>
                              ) : (
                                <span className="text-slate-400">—</span>
                              )}
                            </td>
                            <td
                              className={`whitespace-nowrap py-3 text-right font-semibold tabular-nums ${
                                isCredit ? "text-emerald-700" : "text-rose-700"
                              }`}
                            >
                              {isCredit ? "+" : ""}
                              {formatInrFromPaise(entry.amount_paise)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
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
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
