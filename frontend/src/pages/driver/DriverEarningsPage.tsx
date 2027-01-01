import { useState } from "react";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  BarChart3,
  Car,
  CreditCard,
  ReceiptText,
  Wallet,
} from "lucide-react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useDriverEarningsAnalyticsQuery,
  useDriverEarningsLedgerQuery,
  useDriverEarningsSummaryQuery,
  useDriverProfileQuery,
  useDriverRideEarningsQuery,
} from "@/hooks/driver";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type {
  EarningsAnalyticsGranularity,
  LedgerEntryType,
} from "@/types/driver";

const PAGE_SIZE = 20;
type EarningsTab = "ledger" | "analytics" | "rides";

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
  const [activeTab, setActiveTab] = useState<EarningsTab>("ledger");
  const [offset, setOffset] = useState(0);
  const [granularity, setGranularity] =
    useState<EarningsAnalyticsGranularity>("daily");
  const [analyticsFrom, setAnalyticsFrom] = useState("");
  const [analyticsTo, setAnalyticsTo] = useState("");
  const [ridesDateFrom, setRidesDateFrom] = useState("");
  const [ridesDateTo, setRidesDateTo] = useState("");
  const [ridesOffset, setRidesOffset] = useState(0);

  const { data: profile, isLoading: profileLoading } = useDriverProfileQuery();
  const summaryQuery = useDriverEarningsSummaryQuery(Boolean(profile));
  const ledgerQuery = useDriverEarningsLedgerQuery(
    { limit: PAGE_SIZE, offset },
    Boolean(profile) && activeTab === "ledger",
  );
  const analyticsQuery = useDriverEarningsAnalyticsQuery(
    {
      granularity,
      date_from: analyticsFrom || undefined,
      date_to: analyticsTo || undefined,
    },
    Boolean(profile) && activeTab === "analytics",
  );
  const rideEarningsQuery = useDriverRideEarningsQuery(
    {
      date_from: ridesDateFrom || undefined,
      date_to: ridesDateTo || undefined,
      limit: PAGE_SIZE,
      offset: ridesOffset,
    },
    Boolean(profile) && activeTab === "rides",
  );

  const summary = summaryQuery.data;
  const entries = ledgerQuery.data?.items ?? [];
  const totalEntries = ledgerQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + entries.length < totalEntries;

  const rideItems = rideEarningsQuery.data?.items ?? [];
  const totalRideItems = rideEarningsQuery.data?.total ?? 0;
  const hasRidesPrev = ridesOffset > 0;
  const hasRidesNext = ridesOffset + rideItems.length < totalRideItems;

  const analytics = analyticsQuery.data;
  const maxPeriodAbsPaise = Math.max(
    1,
    ...(analytics?.periods ?? []).map((p) => Math.abs(p.total_earnings_paise)),
  );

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

      {/* View Switcher Tabs */}
      <div
        role="tablist"
        aria-label="Driver earnings views"
        className="flex flex-wrap items-center gap-2"
      >
        <Button
          type="button"
          role="tab"
          aria-selected={activeTab === "ledger"}
          size="sm"
          variant={activeTab === "ledger" ? "default" : "secondary"}
          onClick={() => setActiveTab("ledger")}
        >
          <ReceiptText className="mr-1.5 h-4 w-4" aria-hidden="true" />
          Earnings Ledger
        </Button>
        <Button
          type="button"
          role="tab"
          aria-selected={activeTab === "analytics"}
          size="sm"
          variant={activeTab === "analytics" ? "default" : "secondary"}
          onClick={() => setActiveTab("analytics")}
        >
          <BarChart3 className="mr-1.5 h-4 w-4" aria-hidden="true" />
          Period Analytics
        </Button>
        <Button
          type="button"
          role="tab"
          aria-selected={activeTab === "rides"}
          size="sm"
          variant={activeTab === "rides" ? "default" : "secondary"}
          onClick={() => setActiveTab("rides")}
        >
          <Car className="mr-1.5 h-4 w-4" aria-hidden="true" />
          Ride-Wise Earnings
        </Button>
      </div>

      {activeTab === "analytics" ? (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle className="flex items-center gap-2">
                  <BarChart3 className="h-5 w-5 text-slate-500" aria-hidden="true" />
                  Period Analytics
                </CardTitle>
                <p className="text-sm text-slate-500">
                  Daily, weekly, and monthly net earnings, completed rides, and online hours (IST).
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {(["daily", "weekly", "monthly"] as const).map((g) => (
                  <Button
                    key={g}
                    type="button"
                    size="sm"
                    variant={granularity === g ? "default" : "secondary"}
                    onClick={() => setGranularity(g)}
                  >
                    {g.charAt(0).toUpperCase() + g.slice(1)}
                  </Button>
                ))}
                <input
                  aria-label="Analytics date from"
                  type="date"
                  value={analyticsFrom}
                  onChange={(e) => setAnalyticsFrom(e.target.value)}
                  className="h-9 rounded border border-slate-200 bg-white px-2.5 text-sm"
                />
                <input
                  aria-label="Analytics date to"
                  type="date"
                  value={analyticsTo}
                  onChange={(e) => setAnalyticsTo(e.target.value)}
                  className="h-9 rounded border border-slate-200 bg-white px-2.5 text-sm"
                />
                {(analyticsFrom || analyticsTo) ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      setAnalyticsFrom("");
                      setAnalyticsTo("");
                    }}
                  >
                    Clear Filters
                  </Button>
                ) : null}
              </div>
            </div>
          </CardHeader>
          <CardContent className="space-y-6">
            {analyticsQuery.isLoading ? (
              <p className="py-8 text-center text-sm text-slate-500">
                Loading period analytics...
              </p>
            ) : analyticsQuery.isError ? (
              <div
                role="alert"
                className="flex flex-col items-start justify-between gap-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 sm:flex-row sm:items-center"
              >
                <span>
                  {extractApiErrorMessage(
                    analyticsQuery.error,
                    "Unable to load period analytics.",
                  )}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => void analyticsQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : analytics ? (
              <>
                <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                  <div className="rounded-xl border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Period Net Earnings</p>
                    <p className="mt-1 text-lg font-bold tabular-nums text-slate-900">
                      {formatInrFromPaise(analytics.total_earnings_paise)}
                    </p>
                  </div>
                  <div className="rounded-xl border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Gross Credits</p>
                    <p className="mt-1 text-lg font-semibold tabular-nums text-emerald-700">
                      {formatInrFromPaise(analytics.gross_credits_paise)}
                    </p>
                  </div>
                  <div className="rounded-xl border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Deductions &amp; Reversals</p>
                    <p className="mt-1 text-lg font-semibold tabular-nums text-rose-700">
                      {formatInrFromPaise(analytics.deductions_and_reversals_paise)}
                    </p>
                  </div>
                  <div className="rounded-xl border border-slate-200 p-3">
                    <p className="text-xs text-slate-500">Rides / Online Hours</p>
                    <p className="mt-1 text-lg font-semibold tabular-nums text-slate-900">
                      {analytics.total_completed_trips} rides ·{" "}
                      {analytics.total_online_hours.toFixed(1)}h
                    </p>
                  </div>
                </div>

                {analytics.periods.length === 0 ? (
                  <p className="py-6 text-center text-sm text-slate-500">
                    No analytics data for this period.
                  </p>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-left text-sm">
                      <thead>
                        <tr className="border-b border-slate-200 text-xs uppercase tracking-wider text-slate-500">
                          <th className="py-2 pr-3">Period</th>
                          <th className="py-2 pr-3">Rides</th>
                          <th className="py-2 pr-3">Online Hours</th>
                          <th className="py-2 pr-3">Trend</th>
                          <th className="py-2 text-right">Net Earnings</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-slate-100">
                        {analytics.periods.map((period) => {
                          const widthPct = Math.max(
                            4,
                            Math.round(
                              (Math.abs(period.total_earnings_paise) /
                                maxPeriodAbsPaise) *
                                100,
                            ),
                          );
                          const isPositive = period.total_earnings_paise >= 0;
                          return (
                            <tr key={`${period.period_start}-${period.period_end}`}>
                              <td className="whitespace-nowrap py-2.5 pr-3 text-slate-700">
                                {period.period_start === period.period_end
                                  ? period.period_start
                                  : `${period.period_start} – ${period.period_end}`}
                              </td>
                              <td className="py-2.5 pr-3 tabular-nums">
                                {period.completed_trips}
                              </td>
                              <td className="py-2.5 pr-3 tabular-nums">
                                {period.online_hours.toFixed(1)}h
                              </td>
                              <td className="w-40 py-2.5 pr-3">
                                <div className="h-2.5 w-full overflow-hidden rounded bg-slate-100">
                                  <div
                                    className={`h-full rounded ${
                                      isPositive ? "bg-emerald-500" : "bg-rose-500"
                                    }`}
                                    style={{ width: `${widthPct}%` }}
                                  />
                                </div>
                              </td>
                              <td
                                className={`whitespace-nowrap py-2.5 text-right font-semibold tabular-nums ${
                                  isPositive ? "text-emerald-700" : "text-rose-700"
                                }`}
                              >
                                {formatInrFromPaise(period.total_earnings_paise)}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            ) : null}
          </CardContent>
        </Card>
      ) : activeTab === "rides" ? (
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div>
                <CardTitle className="flex items-center gap-2">
                  <Car className="h-5 w-5 text-slate-500" aria-hidden="true" />
                  Ride-Wise Earnings
                </CardTitle>
                <p className="text-sm text-slate-500">
                  Authoritative trip fare, platform fee, commission, and refund adjustments.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <input
                  aria-label="Ride earnings date from"
                  type="date"
                  value={ridesDateFrom}
                  onChange={(e) => {
                    setRidesOffset(0);
                    setRidesDateFrom(e.target.value);
                  }}
                  className="h-9 rounded border border-slate-200 bg-white px-2.5 text-sm"
                />
                <input
                  aria-label="Ride earnings date to"
                  type="date"
                  value={ridesDateTo}
                  onChange={(e) => {
                    setRidesOffset(0);
                    setRidesDateTo(e.target.value);
                  }}
                  className="h-9 rounded border border-slate-200 bg-white px-2.5 text-sm"
                />
                {(ridesDateFrom || ridesDateTo) ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    onClick={() => {
                      setRidesOffset(0);
                      setRidesDateFrom("");
                      setRidesDateTo("");
                    }}
                  >
                    Clear Filters
                  </Button>
                ) : null}
              </div>
            </div>
          </CardHeader>
          <CardContent>
            {rideEarningsQuery.isLoading ? (
              <p className="py-8 text-center text-sm text-slate-500">
                Loading ride-wise earnings...
              </p>
            ) : rideEarningsQuery.isError ? (
              <div
                role="alert"
                className="flex flex-col items-start justify-between gap-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700 sm:flex-row sm:items-center"
              >
                <span>
                  {extractApiErrorMessage(
                    rideEarningsQuery.error,
                    "Unable to load ride-wise earnings.",
                  )}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => void rideEarningsQuery.refetch()}
                >
                  Retry
                </Button>
              </div>
            ) : rideItems.length === 0 ? (
              <p className="py-8 text-center text-sm text-slate-500">
                No completed ride earnings found for the selected filters.
              </p>
            ) : (
              <div className="space-y-4">
                <div className="overflow-x-auto">
                  <table className="w-full min-w-[900px] text-left text-sm">
                    <thead>
                      <tr className="border-b border-slate-200 text-xs uppercase tracking-wider text-slate-500">
                        <th className="py-2.5 pr-3">Ride / Completed</th>
                        <th className="py-2.5 pr-3">Gross Fare</th>
                        <th className="py-2.5 pr-3">Platform Fee</th>
                        <th className="py-2.5 pr-3">Commission</th>
                        <th className="py-2.5 pr-3">Original Net</th>
                        <th className="py-2.5 pr-3">Adjustments</th>
                        <th className="py-2.5 pr-3">Payment</th>
                        <th className="py-2.5 text-right">Final Net</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {rideItems.map((ride) => (
                        <tr key={ride.trip_id}>
                          <td className="py-3 pr-3">
                            <Link
                              to={`/driver/trips/${ride.trip_id}`}
                              className="font-mono text-xs text-primary hover:underline"
                            >
                              {ride.trip_id.slice(0, 8)}
                            </Link>
                            <div className="text-xs text-slate-500">
                              {formatDateTime(ride.completed_at)}
                            </div>
                          </td>
                          <td className="py-3 pr-3 tabular-nums">
                            {formatInrFromPaise(ride.gross_fare_paise)}
                          </td>
                          <td className="py-3 pr-3 tabular-nums">
                            {formatInrFromPaise(ride.platform_fee_paise)}
                          </td>
                          <td className="py-3 pr-3 tabular-nums">
                            {ride.commission_paise !== null
                              ? formatInrFromPaise(ride.commission_paise)
                              : "—"}
                            {ride.commission_bps !== null ? (
                              <span className="ml-1 text-xs text-slate-500">
                                ({(ride.commission_bps / 100).toFixed(1)}%)
                              </span>
                            ) : null}
                          </td>
                          <td className="py-3 pr-3 tabular-nums">
                            {formatInrFromPaise(ride.original_net_earning_paise)}
                          </td>
                          <td
                            className={`py-3 pr-3 font-medium tabular-nums ${
                              ride.adjustments_paise < 0
                                ? "text-rose-700"
                                : ride.adjustments_paise > 0
                                  ? "text-emerald-700"
                                  : "text-slate-400"
                            }`}
                          >
                            {ride.adjustments_paise !== 0
                              ? formatInrFromPaise(ride.adjustments_paise)
                              : "—"}
                          </td>
                          <td className="py-3 pr-3 text-xs">
                            <div>{ride.payment_method ?? "—"}</div>
                            <Badge variant="neutral">
                              {ride.payment_status ?? "unknown"}
                            </Badge>
                          </td>
                          <td
                            className={`py-3 text-right font-semibold tabular-nums ${
                              ride.net_driver_earning_paise >= 0
                                ? "text-emerald-700"
                                : "text-rose-700"
                            }`}
                          >
                            {formatInrFromPaise(ride.net_driver_earning_paise)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                <div className="flex items-center justify-between border-t border-slate-100 pt-4">
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={!hasRidesPrev || rideEarningsQuery.isFetching}
                    onClick={() =>
                      setRidesOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                    }
                  >
                    <ArrowLeft className="mr-1.5 h-4 w-4" aria-hidden="true" />
                    Previous
                  </Button>
                  <span className="text-xs text-slate-500">
                    Page {Math.floor(ridesOffset / PAGE_SIZE) + 1} · {totalRideItems} total
                  </span>
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    disabled={!hasRidesNext || rideEarningsQuery.isFetching}
                    onClick={() => setRidesOffset((prev) => prev + PAGE_SIZE)}
                  >
                    Next
                    <ArrowRight className="ml-1.5 h-4 w-4" aria-hidden="true" />
                  </Button>
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      ) : (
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
      )}
    </div>
  );
}
