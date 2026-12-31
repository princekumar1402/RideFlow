"""
RideFlow — Shared Auth Email Request Builder & Constants (Milestone 19.3)

Centralizes template formatting for authentication verification and password-reset
emails so both `AuthService` (fast-path) and `EmailDeliveryWorker` (durable retry)
render identical emails without duplicating link or copy logic.
"""

from __future__ import annotations

import uuid

from app.core.config import Settings, settings
from app.modules.notifications.email_provider import EmailSendRequest

AUTH_EMAIL_VERIFICATION_EVENT = "auth.email_verification"
AUTH_PASSWORD_RESET_EVENT = "auth.password_reset"
AUTH_EMAIL_EVENT_TYPES = (
    AUTH_EMAIL_VERIFICATION_EVENT,
    AUTH_PASSWORD_RESET_EVENT,
)


def build_auth_email_request(
    *,
    event_type: str,
    delivery_id: uuid.UUID,
    notification_id: uuid.UUID,
    recipient_email: str,
    raw_token: str,
    idempotency_key: str,
    settings_obj: Settings | None = None,
) -> EmailSendRequest:
    """Build an EmailSendRequest for an authentication action token."""
    cfg = settings_obj or settings
    if event_type == AUTH_EMAIL_VERIFICATION_EVENT:
        verify_link = f"{cfg.FRONTEND_BASE_URL}/verify-email?token={raw_token}"
        ttl_hours = max(1, cfg.AUTH_EMAIL_VERIFICATION_TOKEN_EXPIRE_MINUTES // 60)
        return EmailSendRequest(
            delivery_id=delivery_id,
            notification_id=notification_id,
            recipient_email=recipient_email,
            subject="Verify your RideFlow email address",
            body_text=(
                "Welcome to RideFlow! Please verify your email address.\n\n"
                f"Use this link within {ttl_hours} hours to verify your account:\n"
                f"{verify_link}\n\n"
                "If you did not create a RideFlow account, you can safely ignore this email."
            ),
            from_address=cfg.NOTIFICATION_EMAIL_FROM_ADDRESS,
            idempotency_key=idempotency_key,
        )

    if event_type == AUTH_PASSWORD_RESET_EVENT:
        reset_link = f"{cfg.FRONTEND_BASE_URL}/reset-password?token={raw_token}"
        ttl_minutes = cfg.AUTH_PASSWORD_RESET_TOKEN_EXPIRE_MINUTES
        return EmailSendRequest(
            delivery_id=delivery_id,
            notification_id=notification_id,
            recipient_email=recipient_email,
            subject="Reset your RideFlow password",
            body_text=(
                "We received a request to reset your RideFlow password.\n\n"
                f"Use this link within {ttl_minutes} minutes to choose a new password:\n"
                f"{reset_link}\n\n"
                "If you did not request a password reset, you can safely ignore this email."
            ),
            from_address=cfg.NOTIFICATION_EMAIL_FROM_ADDRESS,
            idempotency_key=idempotency_key,
        )

    raise ValueError(f"Unsupported auth email event_type: {event_type}")
