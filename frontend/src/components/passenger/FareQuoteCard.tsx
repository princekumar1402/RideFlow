import { AlertCircle, RefreshCw } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { formatInrFromPaise } from "@/lib/currency";
import { extractApiErrorMessage } from "@/lib/validation";
import type { FareQuoteRead } from "@/types/passenger";

interface FareQuoteCardProps {
  quote?: FareQuoteRead;
  isLoading: boolean;
  isFetching?: boolean;
  error?: unknown;
  onRefresh?: () => void;
}

export function FareQuoteCard({
  quote,
  isLoading,
  isFetching = false,
  error,
  onRefresh,
}: FareQuoteCardProps) {
  if (isLoading) {
    return (
      <Card aria-busy="true" aria-label="Calculating fare estimate">
        <CardHeader>
          <CardTitle>Fare Estimate</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="h-6 w-32 animate-pulse rounded bg-surface-subtle" />
          <div className="h-24 w-full animate-pulse rounded bg-surface-subtle" />
        </CardContent>
      </Card>
    );
  }

  if (error) {
    return (
      <Card className="border-danger/30">
        <CardHeader>
          <CardTitle>Fare Estimate Unavailable</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <div
            role="alert"
            className="flex items-start gap-2 rounded bg-danger-container p-3 text-body-sm text-danger-on-container"
          >
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
            <span>
              {extractApiErrorMessage(
                error,
                "Unable to calculate fare estimate for these coordinates."
              )}
            </span>
          </div>
          {onRefresh ? (
            <div>
              <Button type="button" variant="secondary" size="sm" onClick={onRefresh}>
                <RefreshCw className="h-4 w-4" aria-hidden="true" />
                <span>Retry Estimate</span>
              </Button>
            </div>
          ) : null}
        </CardContent>
      </Card>
    );
  }

  if (!quote) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Fare Estimate</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-body-sm text-secondary-text">
            Enter valid, distinct pickup and destination coordinates to load an
            estimate from the backend.
          </p>
        </CardContent>
      </Card>
    );
  }

  const distanceKm = (quote.estimated_distance_meters / 1000).toFixed(1);
  const durationMins = Math.max(
    1,
    Math.round(quote.estimated_duration_seconds / 60)
  );
  const surgeNumber = Number(quote.surge_multiplier);

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between gap-2 border-b border-border pb-3">
        <div className="flex flex-col gap-0.5">
          <CardTitle>Fare Estimate</CardTitle>
          <span className="text-body-sm text-secondary-text">
            {distanceKm} km &bull; ~{durationMins} min ({quote.ride_type})
          </span>
        </div>
        <div className="flex items-center gap-2">
          <Badge variant="success">Estimate Ready</Badge>
          {onRefresh ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              disabled={isFetching}
              aria-label="Refresh fare estimate"
              onClick={onRefresh}
            >
              <RefreshCw
                className={isFetching ? "h-4 w-4 animate-spin" : "h-4 w-4"}
                aria-hidden="true"
              />
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="space-y-3 pt-gutter-md">
        <dl className="space-y-2 text-body-sm">
          <div className="flex items-center justify-between">
            <dt className="text-secondary-text">Base Fare</dt>
            <dd className="tabular-nums text-foreground">
              {formatInrFromPaise(quote.base_fare_paise)}
            </dd>
          </div>
          <div className="flex items-center justify-between">
            <dt className="text-secondary-text">Distance Charge</dt>
            <dd className="tabular-nums text-foreground">
              {formatInrFromPaise(quote.distance_fare_paise)}
            </dd>
          </div>
          <div className="flex items-center justify-between">
            <dt className="text-secondary-text">Time Charge</dt>
            <dd className="tabular-nums text-foreground">
              {formatInrFromPaise(quote.time_fare_paise)}
            </dd>
          </div>
          <div className="flex items-center justify-between">
            <dt className="text-secondary-text">Platform Fee &amp; Taxes</dt>
            <dd className="tabular-nums text-foreground">
              {formatInrFromPaise(quote.platform_fee_paise)}
            </dd>
          </div>
          {Number.isFinite(surgeNumber) && surgeNumber > 1 ? (
            <div className="flex items-center justify-between">
              <dt className="text-secondary-text">Surge Multiplier</dt>
              <dd className="tabular-nums text-warning">
                {quote.surge_multiplier}x
              </dd>
            </div>
          ) : null}
          <div className="flex items-center justify-between border-t border-border pt-2 text-title-md">
            <dt className="text-foreground">Estimated Total</dt>
            <dd className="tabular-nums text-foreground">
              {formatInrFromPaise(quote.total_amount_paise)}
            </dd>
          </div>
        </dl>
      </CardContent>
    </Card>
  );
}
