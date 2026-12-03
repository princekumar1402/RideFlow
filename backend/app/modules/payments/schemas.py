"""
RideFlow — Payments Domain Schemas (Milestone 10, Phase 2)
"""

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.payments.models import (
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
)


class OnlinePaymentInitiateRequest(BaseModel):
    """
    Optional request body for `POST /api/v1/trips/{trip_id}/payments`.
    Strictly forbids client-supplied monetary amounts (`extra="forbid"`).
    """

    model_config = ConfigDict(extra="forbid")

    method: Literal[PaymentMethod.ONLINE_GATEWAY] = PaymentMethod.ONLINE_GATEWAY


class CashPaymentSettleRequest(BaseModel):
    """
    Optional request body for `POST /api/v1/trips/{trip_id}/payments/cash`.
    Strictly forbids client-supplied monetary amounts (`extra="forbid"`).
    """

    model_config = ConfigDict(extra="forbid")

    method: Literal[PaymentMethod.CASH] = PaymentMethod.CASH


class PaymentRead(BaseModel):
    """Safe public representation of a `Payment` (never exposes secrets or raw gateway payloads)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    trip_id: uuid.UUID
    passenger_id: uuid.UUID
    settled_by_user_id: uuid.UUID | None
    method: PaymentMethod
    provider: PaymentProvider
    status: PaymentStatus
    currency: str
    amount_paise: int
    captured_amount_paise: int
    refunded_amount_paise: int
    gateway_order_id: str | None
    gateway_payment_id: str | None
    paid_at: datetime | None
    failed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PaymentInitiateResponse(BaseModel):
    """
    Response for `POST /api/v1/trips/{trip_id}/payments`.
    Contains only safe checkout parameters (`checkout_order_id`, `checkout_key_id`).
    """

    payment: PaymentRead
    checkout_order_id: str | None
    checkout_key_id: str | None


class PaymentVerifyRequest(BaseModel):
    """
    Request payload for `POST /api/v1/trips/{trip_id}/payments/verify`.
    Strictly forbids client-supplied amount, currency, or status (`extra="forbid"`).
    """

    model_config = ConfigDict(extra="forbid")

    razorpay_order_id: str = Field(..., min_length=1, max_length=128)
    razorpay_payment_id: str = Field(..., min_length=1, max_length=128)
    razorpay_signature: str = Field(..., min_length=1, max_length=256)

    @field_validator("razorpay_order_id", "razorpay_payment_id", "razorpay_signature")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class WebhookAckResponse(BaseModel):
    """Safe acknowledgment response for `POST /api/v1/webhooks/razorpay`."""

    status: str
    event_id: str
    processing_status: str


class ReconciliationResultRead(BaseModel):
    """Safe normalized response for `POST /api/v1/admin/payments/{payment_id}/reconcile`."""

    payment: PaymentRead
    outcome: Literal[
        "captured",
        "authorized",
        "failed",
        "pending",
        "uncertain",
        "conflicting",
        "rejected",
        "already_terminal",
    ]
    detail: str | None = None
