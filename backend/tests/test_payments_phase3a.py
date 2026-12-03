"""
RideFlow — Milestone 10 Phase 3A Tests:
Settings, WebhookEvent Model, Payment Reconciliation Extensions & Constraints
"""

from datetime import datetime, timedelta, timezone
import hashlib
import uuid

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

import app.modules.auth.models  # noqa: F401
from app.core.config import Settings
from app.database.session import async_session_factory
from app.modules.payments.models import (
    Payment,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    WebhookEvent,
    WebhookProcessingStatus,
)


class TestPhase3ASettings:
    def test_phase3a_defaults_and_bounds_validation(self) -> None:
        s = Settings()
        assert s.PAYMENT_RECONCILE_MIN_AGE_SECONDS == 120
        assert s.PAYMENT_RECONCILE_MAX_ATTEMPTS == 10
        assert s.PAYMENT_RECONCILE_BATCH_SIZE == 50
        assert s.PAYMENT_RECONCILE_LEASE_TTL_SECONDS == 60
        assert s.PAYMENT_WEBHOOK_MAX_ATTEMPTS == 10
        assert s.PAYMENT_WEBHOOK_BATCH_SIZE == 50
        assert s.PAYMENT_WEBHOOK_LEASE_TTL_SECONDS == 30

        with pytest.raises(ValueError):
            Settings(PAYMENT_RECONCILE_MIN_AGE_SECONDS=-1)
        for bad_kw in (
            {"PAYMENT_RECONCILE_MAX_ATTEMPTS": 0},
            {"PAYMENT_RECONCILE_BATCH_SIZE": 0},
            {"PAYMENT_RECONCILE_LEASE_TTL_SECONDS": 0},
            {"PAYMENT_WEBHOOK_MAX_ATTEMPTS": 0},
            {"PAYMENT_WEBHOOK_BATCH_SIZE": 0},
            {"PAYMENT_WEBHOOK_LEASE_TTL_SECONDS": 0},
        ):
            with pytest.raises(ValueError):
                Settings(**bad_kw)

    def test_production_staging_require_webhook_secret(self) -> None:
        base_kwargs = {
            "APP_ENV": "production",
            "DEBUG": False,
            "SECRET_KEY": "a" * 32,
            "DATABASE_URL": "postgresql+asyncpg://u:realpass@localhost/db",
            "PAYMENT_PROVIDER": "razorpay",
            "RAZORPAY_KEY_ID": "rzp_live_123",
            "RAZORPAY_KEY_SECRET": "rzp_live_secret",
        }
        with pytest.raises(ValueError, match="RAZORPAY_WEBHOOK_SECRET"):
            Settings(**base_kwargs, RAZORPAY_WEBHOOK_SECRET="")

        with pytest.raises(ValueError, match="RAZORPAY_WEBHOOK_SECRET"):
            Settings(**{**base_kwargs, "APP_ENV": "staging"}, RAZORPAY_WEBHOOK_SECRET="   ")

        ok = Settings(**base_kwargs, RAZORPAY_WEBHOOK_SECRET="whsec_live_123")
        assert ok.RAZORPAY_WEBHOOK_SECRET == "whsec_live_123"


class TestPhase3AModelsAndConstraints:
    @pytest.mark.asyncio
    async def test_webhook_event_persistence_uniqueness_and_checks(self) -> None:
        event_id_1 = f"evt_{uuid.uuid4().hex[:16]}"
        event_id_2 = f"evt_{uuid.uuid4().hex[:16]}"
        sha = hashlib.sha256(b'{"event":"payment.captured"}').hexdigest()
        created_ids: list[uuid.UUID] = []

        try:
            async with async_session_factory() as session:
                async with session.begin():
                    ev = WebhookEvent(
                        provider=PaymentProvider.FAKE,
                        event_id=event_id_1,
                        event_type="payment.captured",
                        payload_sha256=sha,
                        signature_verified=True,
                        payload_sanitized={"event": "payment.captured"},
                    )
                    session.add(ev)
                    await session.flush()
                    created_ids.append(ev.id)
                    assert ev.processing_status == WebhookProcessingStatus.RECEIVED
                    assert ev.processing_attempts == 0
                    assert ev.is_retryable is True

            # Duplicate (provider, event_id) rejected by unique constraint
            async with async_session_factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(
                            WebhookEvent(
                                provider=PaymentProvider.FAKE,
                                event_id=event_id_1,
                                event_type="payment.captured",
                                payload_sha256=sha,
                                signature_verified=True,
                            )
                        )

            # Same event_id under different provider is allowed
            async with async_session_factory() as session:
                async with session.begin():
                    ev_rzp = WebhookEvent(
                        provider=PaymentProvider.RAZORPAY,
                        event_id=event_id_1,
                        event_type="payment.captured",
                        payload_sha256=sha,
                        signature_verified=True,
                    )
                    session.add(ev_rzp)
                    await session.flush()
                    created_ids.append(ev_rzp.id)

            # Invalid payload_sha256 length rejected
            async with async_session_factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(
                            WebhookEvent(
                                provider=PaymentProvider.FAKE,
                                event_id=event_id_2,
                                event_type="payment.captured",
                                payload_sha256="short",
                                signature_verified=True,
                            )
                        )

            # Negative processing_attempts rejected
            async with async_session_factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(
                            WebhookEvent(
                                provider=PaymentProvider.FAKE,
                                event_id=event_id_2,
                                event_type="payment.captured",
                                payload_sha256=sha,
                                signature_verified=True,
                                processing_attempts=-1,
                            )
                        )
        finally:
            if created_ids:
                async with async_session_factory() as session:
                    async with session.begin():
                        await session.execute(
                            delete(WebhookEvent).where(WebhookEvent.id.in_(created_ids))
                        )

    def test_payment_reconciliation_fields_and_phase2_compatibility(self) -> None:
        now = datetime.now(timezone.utc)
        lease_tok = uuid.uuid4()
        p = Payment(
            trip_id=uuid.uuid4(),
            passenger_id=uuid.uuid4(),
            method=PaymentMethod.ONLINE_GATEWAY,
            provider=PaymentProvider.FAKE,
            status=PaymentStatus.PENDING,
            currency="INR",
            amount_paise=15000,
            captured_amount_paise=0,
            refunded_amount_paise=0,
            idempotency_key="p3a_k1",
            reconcile_attempts=2,
            next_reconcile_at=now + timedelta(minutes=5),
            reconcile_lease_token=lease_tok,
            reconcile_lease_expires_at=now + timedelta(seconds=60),
        )
        assert p.reconcile_attempts == 2
        assert p.reconcile_lease_token == lease_tok
        p.transition_to(PaymentStatus.CAPTURED)
        assert p.status == PaymentStatus.CAPTURED
