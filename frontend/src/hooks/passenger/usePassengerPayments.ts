import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import axios from "axios";
import {
  getPaymentById,
  getRefundById,
  getTripCancellationCharge,
  getTripPayment,
  initiateTripOnlinePayment,
  listMyPayments,
  listMyRefunds,
  listPaymentRefunds,
  payTripCancellationCharge,
  verifyTripOnlinePayment,
  type PaginatedResponse,
} from "@/api/passenger/payments";
import { passengerQueryKeys } from "@/hooks/passenger/usePassengerProfile";
import type {
  CancellationChargeRead,
  PaymentRead,
  PaymentVerifyRequest,
  RefundRead,
} from "@/types/passenger";

function shouldRetryPaymentQuery(failureCount: number, error: unknown): boolean {
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (
      status === 400 ||
      status === 401 ||
      status === 403 ||
      status === 404 ||
      status === 409
    ) {
      return false;
    }
  }
  return failureCount < 1;
}

export function useTripPaymentQuery(
  tripId: string | undefined,
  enabled = true
) {
  return useQuery<PaymentRead | null>({
    queryKey: passengerQueryKeys.tripPayment(tripId ?? ""),
    queryFn: async () => {
      try {
        return await getTripPayment(tripId!);
      } catch (error) {
        if (axios.isAxiosError(error) && error.response?.status === 404) {
          return null;
        }
        throw error;
      }
    },
    enabled: Boolean(tripId) && enabled,
    retry: shouldRetryPaymentQuery,
  });
}

export function useInitiateOnlinePaymentMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      tripId,
      idempotencyKey,
    }: {
      tripId: string;
      idempotencyKey: string;
    }) => initiateTripOnlinePayment(tripId, idempotencyKey),
    onSuccess: (data) => {
      queryClient.setQueryData(
        passengerQueryKeys.tripPayment(data.payment.trip_id),
        data.payment
      );
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "payments"],
      });
    },
  });
}

export function useVerifyOnlinePaymentMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      tripId,
      payload,
    }: {
      tripId: string;
      payload: PaymentVerifyRequest;
    }) => verifyTripOnlinePayment(tripId, payload),
    onSuccess: (payment) => {
      queryClient.setQueryData(
        passengerQueryKeys.tripPayment(payment.trip_id),
        payment
      );
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "payments"],
      });
      void queryClient.invalidateQueries({
        queryKey: passengerQueryKeys.tripCancellationCharge(payment.trip_id),
      });
    },
  });
}

export function usePayCancellationChargeMutation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({
      tripId,
      idempotencyKey,
    }: {
      tripId: string;
      idempotencyKey: string;
    }) => payTripCancellationCharge(tripId, idempotencyKey),
    onSuccess: (data) => {
      queryClient.setQueryData(
        passengerQueryKeys.tripPayment(data.payment.trip_id),
        data.payment
      );
      queryClient.setQueryData(
        passengerQueryKeys.tripCancellationCharge(data.payment.trip_id),
        data.cancellation_charge
      );
      void queryClient.invalidateQueries({
        queryKey: ["passenger", "payments"],
      });
    },
  });
}

export function useMyPaymentsQuery(
  params: {
    status?: string;
    method?: string;
    trip_id?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true
) {
  return useQuery<PaginatedResponse<PaymentRead>>({
    queryKey: passengerQueryKeys.paymentsList(params),
    queryFn: () => listMyPayments(params),
    enabled,
    retry: shouldRetryPaymentQuery,
  });
}

export function usePaymentByIdQuery(
  paymentId: string | undefined,
  enabled = true
) {
  return useQuery<PaymentRead>({
    queryKey: passengerQueryKeys.paymentDetail(paymentId ?? ""),
    queryFn: () => getPaymentById(paymentId!),
    enabled: Boolean(paymentId) && enabled,
    retry: shouldRetryPaymentQuery,
  });
}

export function useMyRefundsQuery(
  params: {
    status?: string;
    payment_id?: string;
    created_from?: string;
    created_to?: string;
    limit?: number;
    offset?: number;
  } = {},
  enabled = true
) {
  return useQuery<PaginatedResponse<RefundRead>>({
    queryKey: passengerQueryKeys.refundsList(params),
    queryFn: () => listMyRefunds(params),
    enabled,
    retry: shouldRetryPaymentQuery,
  });
}

export function usePaymentRefundsQuery(
  paymentId: string | undefined,
  enabled = true
) {
  return useQuery<PaginatedResponse<RefundRead>>({
    queryKey: passengerQueryKeys.paymentRefunds(paymentId ?? ""),
    queryFn: () => listPaymentRefunds(paymentId!, { limit: 50, offset: 0 }),
    enabled: Boolean(paymentId) && enabled,
    retry: shouldRetryPaymentQuery,
  });
}

export function useRefundQuery(refundId: string | undefined, enabled = true) {
  return useQuery<RefundRead>({
    queryKey: passengerQueryKeys.refund(refundId ?? ""),
    queryFn: () => getRefundById(refundId!),
    enabled: Boolean(refundId) && enabled,
    retry: shouldRetryPaymentQuery,
  });
}

export function useTripCancellationChargeQuery(
  tripId: string | undefined,
  enabled = true
) {
  return useQuery<CancellationChargeRead | null>({
    queryKey: passengerQueryKeys.tripCancellationCharge(tripId ?? ""),
    queryFn: async () => {
      try {
        return await getTripCancellationCharge(tripId!);
      } catch (error) {
        if (axios.isAxiosError(error) && error.response?.status === 404) {
          return null;
        }
        throw error;
      }
    },
    enabled: Boolean(tripId) && enabled,
    retry: shouldRetryPaymentQuery,
  });
}
