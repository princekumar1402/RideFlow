import { zodResolver } from "@hookform/resolvers/zod";
import {
  AlertCircle,
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  CreditCard,
  Plus,
  Star,
  Trash2,
} from "lucide-react";
import { useRef, useState } from "react";
import { useForm } from "react-hook-form";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  useCancelPayoutMutation,
  useCreatePayoutMethodMutation,
  useDeletePayoutMethodMutation,
  useDriverEarningsSummaryQuery,
  useDriverPayoutDetailQuery,
  useDriverPayoutMethodsQuery,
  useDriverPayoutsQuery,
  useDriverProfileQuery,
  useRequestPayoutMutation,
  useSetPrimaryPayoutMethodMutation,
} from "@/hooks/driver";
import { formatInrFromPaise } from "@/lib/currency";
import {
  type PayoutMethodFormValues,
  type PayoutRequestFormValues,
  parseInrToPaise,
  payoutMethodCreateSchema,
  payoutRequestSchema,
} from "@/lib/driverValidation";
import { extractApiErrorMessage } from "@/lib/validation";
import type { DriverPayoutRead, PayoutStatus } from "@/types/driver";

const PAGE_SIZE = 20;

function generateIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `payout-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function formatDateTime(iso: string | null): string {
  if (!iso) {
    return "—";
  }
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) {
    return iso;
  }
  return date.toLocaleString("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

function getPayoutStatusVariant(
  status: PayoutStatus,
): "success" | "primary" | "warning" | "danger" | "neutral" {
  switch (status) {
    case "paid":
      return "success";
    case "failed":
    case "reversed":
    case "cancelled":
      return "danger";
    case "approved":
    case "processing":
      return "primary";
    default:
      return "neutral";
  }
}

export function DriverPayoutsPage() {
  const [offset, setOffset] = useState(0);
  const [selectedPayoutId, setSelectedPayoutId] = useState<string | null>(null);
  const [confirmDeleteMethodId, setConfirmDeleteMethodId] = useState<string | null>(null);
  const [confirmCancelPayoutId, setConfirmCancelPayoutId] = useState<string | null>(null);
  const [cancelReason, setCancelReason] = useState("");
  const [payoutSuccessMessage, setPayoutSuccessMessage] = useState<string | null>(null);
  const [methodFeedback, setMethodFeedback] = useState<string | null>(null);
  const [methodError, setMethodError] = useState<string | null>(null);

  const idempotencyRef = useRef<{ signature: string; key: string } | null>(null);

  const { data: profile } = useDriverProfileQuery();
  const summaryQuery = useDriverEarningsSummaryQuery(Boolean(profile));
  const methodsQuery = useDriverPayoutMethodsQuery(Boolean(profile));
  const payoutsQuery = useDriverPayoutsQuery(
    { limit: PAGE_SIZE, offset },
    Boolean(profile),
  );
  const payoutDetailQuery = useDriverPayoutDetailQuery(
    selectedPayoutId ?? undefined,
    Boolean(selectedPayoutId),
  );

  const createMethodMutation = useCreatePayoutMethodMutation();
  const setPrimaryMethodMutation = useSetPrimaryPayoutMethodMutation();
  const deleteMethodMutation = useDeletePayoutMethodMutation();
  const requestPayoutMutation = useRequestPayoutMutation();
  const cancelPayoutMutation = useCancelPayoutMutation();

  const payoutForm = useForm<PayoutRequestFormValues>({
    resolver: zodResolver(payoutRequestSchema),
    defaultValues: {
      amount_inr: "",
      payout_method_id: "",
    },
  });

  const methodForm = useForm<PayoutMethodFormValues>({
    resolver: zodResolver(payoutMethodCreateSchema),
    defaultValues: {
      method_type: "bank_account",
      masked_account: "",
      account_holder_name: "",
      is_primary: false,
    },
  });

  const activeMethods = (methodsQuery.data ?? []).filter((m) => m.is_active);
  const payouts = payoutsQuery.data?.items ?? [];
  const totalPayouts = payoutsQuery.data?.total ?? 0;
  const hasPrev = offset > 0;
  const hasNext = offset + payouts.length < totalPayouts;

  const handleRequestPayout = payoutForm.handleSubmit(async (values) => {
    setPayoutSuccessMessage(null);
    const amountPaise = parseInrToPaise(values.amount_inr);
    if (amountPaise === null) {
      payoutForm.setError("amount_inr", {
        message: "Enter a positive amount with at most 2 decimal places.",
      });
      return;
    }

    const methodId = values.payout_method_id?.trim() || null;
    const signature = `${amountPaise}:${methodId ?? "primary"}`;

    if (!idempotencyRef.current || idempotencyRef.current.signature !== signature) {
      idempotencyRef.current = {
        signature,
        key: generateIdempotencyKey(),
      };
    }

    try {
      const created = await requestPayoutMutation.mutateAsync({
        payload: {
          amount_paise: amountPaise,
          payout_method_id: methodId,
        },
        idempotencyKey: idempotencyRef.current.key,
      });
      idempotencyRef.current = null;
      payoutForm.reset({ amount_inr: "", payout_method_id: "" });
      setPayoutSuccessMessage(
        `Payout ${formatInrFromPaise(created.amount_paise)} requested (${created.status}).`,
      );
      setSelectedPayoutId(created.id);
    } catch {
      // Keep idempotencyRef.current intact so retrying the same request reuses the key.
    }
  });

  const handleAddMethod = methodForm.handleSubmit(async (values) => {
    setMethodFeedback(null);
    setMethodError(null);
    try {
      const created = await createMethodMutation.mutateAsync({
        method_type: values.method_type,
        masked_account: values.masked_account,
        account_holder_name: values.account_holder_name,
        is_primary: values.is_primary,
      });
      methodForm.reset({
        method_type: "bank_account",
        masked_account: "",
        account_holder_name: "",
        is_primary: false,
      });
      setMethodFeedback(`Added payout method ${created.masked_account}.`);
    } catch (err) {
      setMethodError(
        extractApiErrorMessage(err, "Unable to add payout method."),
      );
    }
  });

  const handleSetPrimaryMethod = async (methodId: string) => {
    setMethodFeedback(null);
    setMethodError(null);
    try {
      await setPrimaryMethodMutation.mutateAsync(methodId);
      setMethodFeedback("Primary payout method updated.");
    } catch (err) {
      setMethodError(
        extractApiErrorMessage(err, "Unable to update primary payout method."),
      );
    }
  };

  const handleConfirmDeleteMethod = async (methodId: string) => {
    setMethodFeedback(null);
    setMethodError(null);
    try {
      await deleteMethodMutation.mutateAsync(methodId);
      setConfirmDeleteMethodId(null);
      setMethodFeedback("Payout method removed.");
    } catch (err) {
      setMethodError(
        extractApiErrorMessage(err, "Unable to remove payout method."),
      );
    }
  };

  const handleConfirmCancelPayout = async (payout: DriverPayoutRead) => {
    try {
      await cancelPayoutMutation.mutateAsync({
        payoutId: payout.id,
        payload: cancelReason.trim() ? { reason: cancelReason.trim() } : undefined,
      });
      setConfirmCancelPayoutId(null);
      setCancelReason("");
    } catch {
      // Error surfaced from mutation state
    }
  };

  const detailPayout: DriverPayoutRead | undefined =
    payoutDetailQuery.data ?? payouts.find((p) => p.id === selectedPayoutId);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="font-heading text-2xl font-bold text-slate-900">
          Payouts & Methods
        </h1>
        <p className="text-sm text-slate-500">
          Manage your payout accounts, request withdrawals, and track payout status.
        </p>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <CreditCard className="h-5 w-5 text-primary" aria-hidden="true" />
              Request Payout
            </CardTitle>
            <p className="text-sm text-slate-500">
              Available balance:{" "}
              <span className="font-semibold text-slate-900">
                {summaryQuery.data
                  ? formatInrFromPaise(summaryQuery.data.available_balance_paise)
                  : "—"}
              </span>
            </p>
          </CardHeader>
          <CardContent>
            <form onSubmit={handleRequestPayout} className="space-y-4" noValidate>
              <div>
                <label
                  htmlFor="payout-amount-inr"
                  className="mb-1.5 block text-sm font-medium text-slate-700"
                >
                  Amount (INR)
                </label>
                <input
                  id="payout-amount-inr"
                  type="text"
                  inputMode="decimal"
                  placeholder="e.g. 1500.00"
                  className="flex h-10 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-primary/20"
                  {...payoutForm.register("amount_inr")}
                />
                {payoutForm.formState.errors.amount_inr && (
                  <p role="alert" className="mt-1 text-xs text-red-600">
                    {payoutForm.formState.errors.amount_inr.message}
                  </p>
                )}
              </div>

              <div>
                <label
                  htmlFor="payout-method-select"
                  className="mb-1.5 block text-sm font-medium text-slate-700"
                >
                  Payout Method
                </label>
                <select
                  id="payout-method-select"
                  className="flex h-10 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-primary/20"
                  {...payoutForm.register("payout_method_id")}
                >
                  <option value="">Use primary verified method</option>
                  {activeMethods.map((method) => (
                    <option key={method.id} value={method.id}>
                      {method.masked_account} ({method.method_type}) —{" "}
                      {method.verification_status}
                      {method.is_primary ? " [Primary]" : ""}
                    </option>
                  ))}
                </select>
              </div>

              {requestPayoutMutation.isError && (
                <div
                  role="alert"
                  className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700"
                >
                  <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>
                    {extractApiErrorMessage(
                      requestPayoutMutation.error,
                      "Unable to submit payout request.",
                    )}
                  </span>
                </div>
              )}

              {payoutSuccessMessage && (
                <div
                  role="status"
                  className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800"
                >
                  <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
                  <span>{payoutSuccessMessage}</span>
                </div>
              )}

              <Button
                type="submit"
                disabled={requestPayoutMutation.isPending}
                className="w-full"
              >
                {requestPayoutMutation.isPending
                  ? "Submitting Payout..."
                  : "Submit Payout Request"}
              </Button>
            </form>
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Payout Methods</CardTitle>
            <p className="text-sm text-slate-500">
              Only masked account identifiers are stored and displayed.
            </p>
          </CardHeader>
          <CardContent className="space-y-5">
            {methodsQuery.isLoading ? (
              <p className="text-sm text-slate-500">Loading payout methods...</p>
            ) : methodsQuery.isError ? (
              <div
                role="alert"
                className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700"
              >
                {extractApiErrorMessage(
                  methodsQuery.error,
                  "Unable to load payout methods.",
                )}
              </div>
            ) : activeMethods.length === 0 ? (
              <p className="text-sm text-slate-500">
                No active payout methods added yet. Add one below to request payouts.
              </p>
            ) : (
              <div className="space-y-2.5">
                {activeMethods.map((method) => (
                  <div
                    key={method.id}
                    className="rounded-xl border border-slate-200 p-3"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-mono text-sm font-semibold text-slate-900">
                            {method.masked_account}
                          </span>
                          <Badge variant="neutral">{method.method_type}</Badge>
                          <Badge
                            variant={
                              method.verification_status === "verified"
                                ? "success"
                                : method.verification_status === "rejected"
                                  ? "danger"
                                  : "warning"
                            }
                          >
                            {method.verification_status}
                          </Badge>
                          {method.is_primary && (
                            <Badge variant="primary">Primary</Badge>
                          )}
                        </div>
                        <p className="mt-1 text-xs text-slate-500">
                          {method.account_holder_name}
                        </p>
                      </div>

                      <div className="flex items-center gap-2">
                        {!method.is_primary && (
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            disabled={setPrimaryMethodMutation.isPending}
                            onClick={() => void handleSetPrimaryMethod(method.id)}
                          >
                            <Star className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                            Set Primary
                          </Button>
                        )}
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          disabled={deleteMethodMutation.isPending}
                          onClick={() => setConfirmDeleteMethodId(method.id)}
                        >
                          <Trash2 className="mr-1 h-3.5 w-3.5" aria-hidden="true" />
                          Delete
                        </Button>
                      </div>
                    </div>

                    {confirmDeleteMethodId === method.id && (
                      <div className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-50 p-2.5 text-xs">
                        <span className="text-slate-700">
                          Remove {method.masked_account}? Active payouts cannot use this method.
                        </span>
                        <div className="flex items-center gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            onClick={() => setConfirmDeleteMethodId(null)}
                          >
                            Keep
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="danger"
                            disabled={deleteMethodMutation.isPending}
                            onClick={() => void handleConfirmDeleteMethod(method.id)}
                          >
                            Confirm Delete
                          </Button>
                        </div>
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}

            {methodError && (
              <div
                role="alert"
                className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700"
              >
                {methodError}
              </div>
            )}

            {methodFeedback && (
              <p role="status" className="text-xs font-medium text-emerald-700">
                {methodFeedback}
              </p>
            )}

            <form
              onSubmit={handleAddMethod}
              className="space-y-3 border-t border-slate-100 pt-4"
              noValidate
            >
              <p className="text-sm font-semibold text-slate-900">
                Add Payout Method
              </p>
              <div className="grid gap-3 sm:grid-cols-2">
                <div>
                  <label
                    htmlFor="method-type"
                    className="mb-1 block text-xs font-medium text-slate-700"
                  >
                    Method Type
                  </label>
                  <select
                    id="method-type"
                    className="flex h-10 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900"
                    {...methodForm.register("method_type")}
                  >
                    <option value="bank_account">Bank Account</option>
                    <option value="upi">UPI</option>
                  </select>
                </div>
                <div>
                  <label
                    htmlFor="masked-account"
                    className="mb-1 block text-xs font-medium text-slate-700"
                  >
                    Masked Account / UPI ID
                  </label>
                  <input
                    id="masked-account"
                    placeholder="e.g. ****4321 or driver@upi"
                    className="flex h-10 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-primary/20"
                    {...methodForm.register("masked_account")}
                  />
                  {methodForm.formState.errors.masked_account && (
                    <p role="alert" className="mt-1 text-xs text-red-600">
                      {methodForm.formState.errors.masked_account.message}
                    </p>
                  )}
                </div>
              </div>

              <div>
                <label
                  htmlFor="account-holder-name"
                  className="mb-1 block text-xs font-medium text-slate-700"
                >
                  Account Holder Name
                </label>
                <input
                  id="account-holder-name"
                  placeholder="Full legal name"
                  className="flex h-10 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-primary/20"
                  {...methodForm.register("account_holder_name")}
                />
                {methodForm.formState.errors.account_holder_name && (
                  <p role="alert" className="mt-1 text-xs text-red-600">
                    {methodForm.formState.errors.account_holder_name.message}
                  </p>
                )}
              </div>

              <label className="flex items-center gap-2 text-xs text-slate-700">
                <input
                  type="checkbox"
                  className="h-4 w-4 rounded border-slate-300"
                  {...methodForm.register("is_primary")}
                />
                Set as primary payout method
              </label>

              <Button
                type="submit"
                variant="secondary"
                disabled={createMethodMutation.isPending}
              >
                <Plus className="mr-1.5 h-4 w-4" aria-hidden="true" />
                {createMethodMutation.isPending ? "Adding..." : "Add Payout Method"}
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Payout History</CardTitle>
          <p className="text-sm text-slate-500">
            Review past and pending payout requests. Only pending payouts can be cancelled.
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          {payoutsQuery.isLoading ? (
            <p className="py-8 text-center text-sm text-slate-500">
              Loading payouts...
            </p>
          ) : payoutsQuery.isError ? (
            <div
              role="alert"
              className="flex items-center justify-between gap-4 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700"
            >
              <span>
                {extractApiErrorMessage(payoutsQuery.error, "Unable to load payouts.")}
              </span>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => void payoutsQuery.refetch()}
              >
                Retry
              </Button>
            </div>
          ) : payouts.length === 0 && offset === 0 ? (
            <p className="py-8 text-center text-sm text-slate-500">
              No payout requests yet.
            </p>
          ) : (
            <div className="space-y-3">
              {payouts.length === 0 ? (
                <p className="py-8 text-center text-sm text-slate-500">
                  No more payout requests on this page. Use Previous to return.
                </p>
              ) : (
                payouts.map((payout) => (
                <div
                  key={payout.id}
                  className="rounded-xl border border-slate-200 p-4"
                >
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-base font-semibold tabular-nums text-slate-900">
                          {formatInrFromPaise(payout.amount_paise)}
                        </span>
                        <Badge variant={getPayoutStatusVariant(payout.status)}>
                          {payout.status}
                        </Badge>
                        {payout.manual_review_required && (
                          <Badge variant="warning">Manual Review</Badge>
                        )}
                      </div>
                      <p className="mt-1 text-xs text-slate-500">
                        Requested {formatDateTime(payout.created_at)} · Provider:{" "}
                        {payout.provider}
                      </p>
                    </div>

                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        size="sm"
                        variant="secondary"
                        onClick={() =>
                          setSelectedPayoutId((prev) =>
                            prev === payout.id ? null : payout.id,
                          )
                        }
                      >
                        {selectedPayoutId === payout.id ? "Hide Details" : "View Details"}
                      </Button>
                      {payout.status === "pending" && (
                        <Button
                          type="button"
                          size="sm"
                          variant="danger"
                          disabled={cancelPayoutMutation.isPending}
                          onClick={() => {
                            setConfirmCancelPayoutId(payout.id);
                            setCancelReason("");
                          }}
                        >
                          Cancel Payout
                        </Button>
                      )}
                    </div>
                  </div>

                  {confirmCancelPayoutId === payout.id && (
                    <div className="mt-3 space-y-2 rounded-lg bg-slate-50 p-3">
                      <p className="text-xs font-medium text-slate-700">
                        Confirm cancellation of {formatInrFromPaise(payout.amount_paise)} payout?
                      </p>
                      <input
                        placeholder="Optional cancellation reason"
                        value={cancelReason}
                        onChange={(e) => setCancelReason(e.target.value)}
                        className="flex h-10 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:outline-none focus:ring-2 focus:ring-primary/20"
                      />
                      <div className="flex items-center gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          onClick={() => setConfirmCancelPayoutId(null)}
                        >
                          Keep Payout
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="danger"
                          disabled={cancelPayoutMutation.isPending}
                          onClick={() => void handleConfirmCancelPayout(payout)}
                        >
                          Confirm Cancel
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
                ))
              )}

              {cancelPayoutMutation.isError && (
                <div
                  role="alert"
                  className="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-700"
                >
                  {extractApiErrorMessage(
                    cancelPayoutMutation.error,
                    "Unable to cancel payout.",
                  )}
                </div>
              )}

              <div className="flex items-center justify-between border-t border-slate-100 pt-4">
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  disabled={!hasPrev || payoutsQuery.isFetching}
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
                  disabled={!hasNext || payoutsQuery.isFetching}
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

      {selectedPayoutId && detailPayout && (
        <Card>
          <CardHeader className="flex flex-row items-center justify-between">
            <div>
              <CardTitle>Payout Details</CardTitle>
              <p className="font-mono text-xs text-slate-500">
                {detailPayout.id}
              </p>
            </div>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              onClick={() => setSelectedPayoutId(null)}
            >
              Close
            </Button>
          </CardHeader>
          <CardContent className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <p className="text-xs text-slate-500">Amount</p>
              <p className="font-semibold tabular-nums">
                {formatInrFromPaise(detailPayout.amount_paise)}
              </p>
            </div>
            <div>
              <p className="text-xs text-slate-500">Status</p>
              <p className="font-medium capitalize">{detailPayout.status}</p>
            </div>
            <div>
              <p className="text-xs text-slate-500">Provider</p>
              <p className="font-medium">{detailPayout.provider}</p>
            </div>
            <div>
              <p className="text-xs text-slate-500">Gateway Reference</p>
              <p className="font-mono text-xs">
                {detailPayout.gateway_payout_id ?? "—"}
              </p>
            </div>
            <div>
              <p className="text-xs text-slate-500">Approved At</p>
              <p>{formatDateTime(detailPayout.approved_at)}</p>
            </div>
            <div>
              <p className="text-xs text-slate-500">Paid At</p>
              <p>{formatDateTime(detailPayout.paid_at)}</p>
            </div>
            {detailPayout.failure_reason && (
              <div className="sm:col-span-2 lg:col-span-3">
                <p className="text-xs text-red-600">Failure / Cancellation Reason</p>
                <p className="text-sm text-red-700">{detailPayout.failure_reason}</p>
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
