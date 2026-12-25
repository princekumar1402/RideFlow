"""
RideFlow — Notification Templates, Sanitization & Mandatory Channel Policy
(Milestone 11, Checkpoint 11A)
"""

from dataclasses import dataclass
from typing import Any

from app.modules.notifications.models import (
    NotificationCategory,
    NotificationChannel,
    NotificationPriority,
)
from app.modules.payments.gateway import sanitize_gateway_payload

_EXTRA_SENSITIVE_KEYS = frozenset(
    {
        "email",
        "phone",
        "phone_number",
        "mobile",
        "account_number",
        "ifsc",
        "upi_id",
        "iban",
        "card",
        "cvv",
        "jwt",
        "access_token",
        "refresh_token",
        "ticket",
        "api_key",
        "webhook_secret",
        "signature",
        "razorpay_signature",
        "password",
    }
)


def sanitize_notification_data(raw: dict[str, Any] | None) -> dict[str, Any]:
    """
    Strip sensitive financial, credential, and PII keys before persisting
    notification JSONB metadata or publishing to WebSocket clients.
    """
    if not raw:
        return {}
    cleaned = sanitize_gateway_payload(raw) or {}
    return _strip_extra_keys(cleaned)


def _strip_extra_keys(obj: Any) -> Any:
    if isinstance(obj, dict):
        result: dict[str, Any] = {}
        for k, v in obj.items():
            if str(k).strip().lower() in _EXTRA_SENSITIVE_KEYS or v == "***REDACTED***":
                continue
            result[str(k)] = _strip_extra_keys(v)
        return result
    if isinstance(obj, list):
        return [_strip_extra_keys(item) for item in obj]
    return obj


@dataclass(frozen=True, slots=True)
class NotificationTemplateSpec:
    """Server-side definition for a supported RideFlow notification event."""

    event_type: str
    category: NotificationCategory
    priority: NotificationPriority
    is_mandatory: bool
    mandatory_channels: frozenset[NotificationChannel]
    default_email: bool
    title_template: str
    body_template: str


_TEMPLATES: dict[str, NotificationTemplateSpec] = {
    "ride.requested": NotificationTemplateSpec(
        event_type="ride.requested",
        category=NotificationCategory.TRIP,
        priority=NotificationPriority.NORMAL,
        is_mandatory=False,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Ride requested",
        body_template="Your {ride_type} ride request has been created.",
    ),
    "ride.driver_assigned": NotificationTemplateSpec(
        event_type="ride.driver_assigned",
        category=NotificationCategory.TRIP,
        priority=NotificationPriority.HIGH,
        is_mandatory=True,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Driver assigned",
        body_template="A driver has accepted your ride and is on the way.",
    ),
    "trip.started": NotificationTemplateSpec(
        event_type="trip.started",
        category=NotificationCategory.TRIP,
        priority=NotificationPriority.HIGH,
        is_mandatory=True,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Trip started",
        body_template="Your trip has started.",
    ),
    "trip.completed": NotificationTemplateSpec(
        event_type="trip.completed",
        category=NotificationCategory.TRIP,
        priority=NotificationPriority.NORMAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Trip completed",
        body_template="Your trip is complete. Total fare: {fare_display}.",
    ),
    "trip.cancelled": NotificationTemplateSpec(
        event_type="trip.cancelled",
        category=NotificationCategory.TRIP,
        priority=NotificationPriority.HIGH,
        is_mandatory=True,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Trip cancelled",
        body_template="Your trip was cancelled ({reason}).",
    ),
    "dispatch.offer_created": NotificationTemplateSpec(
        event_type="dispatch.offer_created",
        category=NotificationCategory.DISPATCH,
        priority=NotificationPriority.HIGH,
        is_mandatory=False,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="New ride dispatch",
        body_template="You have been matched to a new ride request.",
    ),
    "dispatch.cancelled": NotificationTemplateSpec(
        event_type="dispatch.cancelled",
        category=NotificationCategory.DISPATCH,
        priority=NotificationPriority.NORMAL,
        is_mandatory=False,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Dispatch cancelled",
        body_template="The ride dispatch assignment was cancelled.",
    ),
    "dispatch.offer_expired": NotificationTemplateSpec(
        event_type="dispatch.offer_expired",
        category=NotificationCategory.DISPATCH,
        priority=NotificationPriority.NORMAL,
        is_mandatory=False,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Ride offer expired",
        body_template="The ride dispatch offer expired before acceptance.",
    ),
    "dispatch.no_drivers_found": NotificationTemplateSpec(
        event_type="dispatch.no_drivers_found",
        category=NotificationCategory.DISPATCH,
        priority=NotificationPriority.HIGH,
        is_mandatory=False,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="No drivers available",
        body_template="No available drivers could accept your ride request.",
    ),
    "payment.succeeded": NotificationTemplateSpec(
        event_type="payment.succeeded",
        category=NotificationCategory.PAYMENT,
        priority=NotificationPriority.NORMAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Payment confirmed",
        body_template="Payment of {amount_display} was captured successfully.",
    ),
    "payment.failed": NotificationTemplateSpec(
        event_type="payment.failed",
        category=NotificationCategory.PAYMENT,
        priority=NotificationPriority.HIGH,
        is_mandatory=True,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Payment failed",
        body_template="Payment of {amount_display} failed. Please retry.",
    ),
    "refund.initiated": NotificationTemplateSpec(
        event_type="refund.initiated",
        category=NotificationCategory.PAYMENT,
        priority=NotificationPriority.NORMAL,
        is_mandatory=True,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Refund initiated",
        body_template="A refund of {amount_display} has been initiated.",
    ),
    "refund.succeeded": NotificationTemplateSpec(
        event_type="refund.succeeded",
        category=NotificationCategory.PAYMENT,
        priority=NotificationPriority.NORMAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Refund completed",
        body_template="Your refund of {amount_display} has succeeded.",
    ),
    "refund.failed": NotificationTemplateSpec(
        event_type="refund.failed",
        category=NotificationCategory.PAYMENT,
        priority=NotificationPriority.HIGH,
        is_mandatory=True,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Refund failed",
        body_template="Your refund of {amount_display} could not be completed.",
    ),
    "earnings.credited": NotificationTemplateSpec(
        event_type="earnings.credited",
        category=NotificationCategory.PAYOUT,
        priority=NotificationPriority.NORMAL,
        is_mandatory=False,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Earnings credited",
        body_template="Trip earnings of {amount_display} have been credited.",
    ),
    "payout.initiated": NotificationTemplateSpec(
        event_type="payout.initiated",
        category=NotificationCategory.PAYOUT,
        priority=NotificationPriority.NORMAL,
        is_mandatory=True,
        mandatory_channels=frozenset({NotificationChannel.IN_APP}),
        default_email=False,
        title_template="Payout initiated",
        body_template="Your payout of {amount_display} is being processed.",
    ),
    "payout.paid": NotificationTemplateSpec(
        event_type="payout.paid",
        category=NotificationCategory.PAYOUT,
        priority=NotificationPriority.NORMAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Payout completed",
        body_template="Your payout of {amount_display} has been paid.",
    ),
    "payout.failed": NotificationTemplateSpec(
        event_type="payout.failed",
        category=NotificationCategory.PAYOUT,
        priority=NotificationPriority.HIGH,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Payout failed",
        body_template="Your payout of {amount_display} failed or was reversed.",
    ),
    "payout.reversed": NotificationTemplateSpec(
        event_type="payout.reversed",
        category=NotificationCategory.PAYOUT,
        priority=NotificationPriority.HIGH,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Payout reversed",
        body_template="Your payout of {amount_display} was reversed and returned to your available balance.",
    ),
    "alert.refund_manual_review": NotificationTemplateSpec(
        event_type="alert.refund_manual_review",
        category=NotificationCategory.ADMIN_ALERT,
        priority=NotificationPriority.CRITICAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Admin Alert: Refund requires manual review",
        body_template="Refund {refund_id} requires manual review.",
    ),
    "alert.payout_failed": NotificationTemplateSpec(
        event_type="alert.payout_failed",
        category=NotificationCategory.ADMIN_ALERT,
        priority=NotificationPriority.CRITICAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Admin Alert: Payout failed",
        body_template="Driver payout {payout_id} failed or was reversed.",
    ),
    "alert.payout_manual_review": NotificationTemplateSpec(
        event_type="alert.payout_manual_review",
        category=NotificationCategory.ADMIN_ALERT,
        priority=NotificationPriority.CRITICAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Admin Alert: Payout requires manual review",
        body_template="Driver payout {payout_id} requires manual review.",
    ),
    "alert.reconciliation_discrepancy": NotificationTemplateSpec(
        event_type="alert.reconciliation_discrepancy",
        category=NotificationCategory.ADMIN_ALERT,
        priority=NotificationPriority.CRITICAL,
        is_mandatory=True,
        mandatory_channels=frozenset(
            {NotificationChannel.IN_APP, NotificationChannel.EMAIL}
        ),
        default_email=True,
        title_template="Admin Alert: Financial discrepancy detected",
        body_template="Discrepancy {discrepancy_code} detected for {entity_type} {entity_id}.",
    ),
}


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "N/A"


def format_paise(amount_paise: int | None, currency: str = "INR") -> str:
    """Format integer paise safely for user-facing notification text."""
    if amount_paise is None:
        return "N/A"
    major = amount_paise / 100
    return f"{currency.upper()} {major:.2f}"


def get_template(event_type: str) -> NotificationTemplateSpec:
    """Return the registered template spec for `event_type` or raise KeyError."""
    if event_type not in _TEMPLATES:
        raise KeyError(f"Unknown notification event_type: {event_type!r}")
    return _TEMPLATES[event_type]


def render_notification(
    event_type: str,
    context: dict[str, Any] | None = None,
) -> tuple[NotificationTemplateSpec, str, str, dict[str, Any]]:
    """Render title, body, and sanitized JSONB data for `event_type`."""
    spec = get_template(event_type)
    safe_ctx = _SafeFormatDict(context or {})
    title = spec.title_template.format_map(safe_ctx)[:160]
    body = spec.body_template.format_map(safe_ctx)
    sanitized_data = sanitize_notification_data(context)
    return spec, title, body, sanitized_data


def is_preference_locked(
    category: NotificationCategory,
    channel: NotificationChannel,
) -> bool:
    """
    Return True if a category/channel combination cannot be disabled by user
    preferences (all `in_app` notifications and all `admin_alert` channels).
    """
    if channel == NotificationChannel.IN_APP:
        return True
    if category == NotificationCategory.ADMIN_ALERT:
        return True
    return False
