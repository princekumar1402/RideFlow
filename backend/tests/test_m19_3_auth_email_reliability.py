"""
RideFlow — Milestone 19.3: Authentication Email Reliability Tests (Fake Provider Only)
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, update

from app.core.config import settings
from app.core.security import (
    decrypt_auth_delivery_token,
    encrypt_auth_delivery_token,
    generate_refresh_token,
    hash_password,
)
from app.database.session import async_session_factory
from app.main import app
from app.modules.auth.dependencies import get_auth_email_provider
from app.modules.auth.models import AuthActionToken, AuthTokenPurpose
from app.modules.notifications.auth_email import (
    AUTH_EMAIL_VERIFICATION_EVENT,
    AUTH_PASSWORD_RESET_EVENT,
)
from app.modules.notifications.email_provider import (
    EmailSendRequest,
    EmailSendResult,
    FakeEmailProvider,
)
from app.modules.notifications.email_worker import EmailDeliveryWorker
from app.modules.notifications.models import (
    Notification,
    NotificationAttemptEventType,
    NotificationChannel,
    NotificationDelivery,
    NotificationDeliveryAttempt,
    NotificationDeliveryStatus,
    NotificationOutboxEvent,
)
from app.modules.notifications.repository import NotificationRepository
from app.modules.notifications.service import NotificationService
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


class _FlakyFakeProvider(FakeEmailProvider):
    """FakeEmailProvider subclass that simulates transient/permanent outcomes."""

    def __init__(self, outcomes: list[str]) -> None:
        super().__init__()
        self._outcomes = list(outcomes)

    async def send_email(self, request: EmailSendRequest) -> EmailSendResult:
        outcome = self._outcomes.pop(0) if self._outcomes else "sent"
        if outcome == "sent":
            return await super().send_email(request)
        if outcome == "transient_failure":
            return EmailSendResult(
                outcome="transient_failure",
                provider_name=self.provider_name,
                error_code="SMTP_TEMP_421",
                error_message="Temporary provider busy",
                supports_idempotency=True,
            )
        return EmailSendResult(
            outcome="permanent_failure",
            provider_name=self.provider_name,
            error_code="SMTP_PERM_550",
            error_message="Mailbox unavailable",
            supports_idempotency=True,
        )


class _NonIdempotentUncertainFakeProvider(FakeEmailProvider):
    """FakeEmailProvider subclass simulating non-idempotent uncertain delivery."""

    def __init__(self) -> None:
        super().__init__(supports_idempotency=False)

    async def send_email(self, request: EmailSendRequest) -> EmailSendResult:
        return EmailSendResult(
            outcome="uncertain",
            provider_name=self.provider_name,
            error_code="SMTP_TIMEOUT",
            error_message="Connection dropped after DATA before acknowledgement",
            supports_idempotency=False,
        )


def _extract_token(body: str) -> str:
    for line in body.splitlines():
        if "token=" in line:
            return line.split("token=", 1)[1].strip()
    raise AssertionError("Token not found in email body")


@pytest.mark.asyncio
async def test_verification_and_reset_queued_and_delivered_without_token_leakage(
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = _email("m19_3_ok")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: fake_email

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            with caplog.at_level(logging.DEBUG):
                r_reg = await client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": "valid-pass-8", "role": "passenger"},
                )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])
            assert len(fake_email.captured_messages) == 1
            verify_token = _extract_token(fake_email.captured_messages[0].body_text)

            async with async_session_factory() as session:
                notifs = list(
                    (
                        await session.execute(
                            select(Notification).where(
                                Notification.recipient_user_id == user_id,
                                Notification.event_type == AUTH_EMAIL_VERIFICATION_EVENT,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(notifs) == 1
                notif = notifs[0]
                assert verify_token not in notif.body
                assert verify_token not in str(notif.data)

                ws_outbox = (
                    await session.execute(
                        select(NotificationOutboxEvent).where(
                            NotificationOutboxEvent.notification_id == notif.id
                        )
                    )
                ).scalar_one_or_none()
                assert ws_outbox is None

                unread = await NotificationRepository(session).count_unread_for_recipient(
                    user_id
                )
                assert unread == 0

                deliveries = list(
                    (
                        await session.execute(
                            select(NotificationDelivery).where(
                                NotificationDelivery.notification_id == notif.id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(deliveries) == 1
                assert deliveries[0].channel == NotificationChannel.EMAIL
                assert deliveries[0].status == NotificationDeliveryStatus.SENT

                attempts = list(
                    (
                        await session.execute(
                            select(NotificationDeliveryAttempt).where(
                                NotificationDeliveryAttempt.delivery_id == deliveries[0].id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert {a.event_type for a in attempts} == {
                    NotificationAttemptEventType.INITIATED,
                    NotificationAttemptEventType.SUCCEEDED,
                }
                for att in attempts:
                    assert verify_token not in (att.error_message or "")

                action_tok = (
                    await session.execute(
                        select(AuthActionToken).where(
                            AuthActionToken.user_id == user_id,
                            AuthActionToken.purpose == AuthTokenPurpose.EMAIL_VERIFICATION,
                        )
                    )
                ).scalar_one()
                assert action_tok.encrypted_delivery_token is None

            r_verify = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": verify_token},
            )
            assert r_verify.status_code == 200
            r_verify_again = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": verify_token},
            )
            assert r_verify_again.status_code == 400

            fake_email.clear()
            with caplog.at_level(logging.DEBUG):
                r_forgot = await client.post(
                    "/api/v1/auth/forgot-password",
                    json={"email": email},
                )
            assert r_forgot.status_code == 202
            assert len(fake_email.captured_messages) == 1
            reset_token = _extract_token(fake_email.captured_messages[0].body_text)

            r_reset = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": reset_token, "new_password": "new-valid-pass-9"},
            )
            assert r_reset.status_code == 200
            r_reset_again = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": reset_token, "new_password": "new-valid-pass-10"},
            )
            assert r_reset_again.status_code == 400

            assert verify_token not in caplog.text
            assert reset_token not in caplog.text
    finally:
        app.dependency_overrides.clear()
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_transient_failure_retries_via_worker_and_permanent_failure_dead_letters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email_retry = _email("m19_3_retry")
    email_perm = _email("m19_3_perm")
    flaky_provider = _FlakyFakeProvider(["transient_failure", "sent"])
    perm_provider = _FlakyFakeProvider(["permanent_failure"])

    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_DELIVERY_ENABLED", True)
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_PROVIDER", "fake")
    monkeypatch.setattr(settings, "NOTIFICATION_FAKE_EMAIL_ENABLED", True)

    app.dependency_overrides[get_auth_email_provider] = lambda: flaky_provider
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email_retry, "password": "valid-pass-8", "role": "passenger"},
            )
            assert r_reg.status_code == 201
            retry_user_id = uuid.UUID(r_reg.json()["id"])
            assert len(flaky_provider.captured_messages) == 0

            async with async_session_factory() as session:
                async with session.begin():
                    tok = (
                        await session.execute(
                            select(AuthActionToken).where(
                                AuthActionToken.user_id == retry_user_id
                            )
                        )
                    ).scalar_one()
                    assert tok.encrypted_delivery_token is not None
                    decrypted = decrypt_auth_delivery_token(tok.encrypted_delivery_token)
                    assert len(decrypted) >= 32

                    delivery = (
                        await session.execute(
                            select(NotificationDelivery)
                            .join(Notification)
                            .where(Notification.recipient_user_id == retry_user_id)
                        )
                    ).scalar_one()
                    assert delivery.status == NotificationDeliveryStatus.FAILED
                    assert delivery.attempt_count == 1
                    delivery.next_retry_at = datetime.now(timezone.utc) - timedelta(
                        seconds=1
                    )

            worker = EmailDeliveryWorker(
                session_factory=async_session_factory,
                provider=flaky_provider,
            )
            report = await worker.run_once(batch_size=10)
            assert report.sent >= 1
            assert len(flaky_provider.captured_messages) == 1
            retried_token = _extract_token(flaky_provider.captured_messages[0].body_text)
            assert retried_token == decrypted

            async with async_session_factory() as session:
                tok_after = (
                    await session.execute(
                        select(AuthActionToken).where(
                            AuthActionToken.user_id == retry_user_id
                        )
                    )
                ).scalar_one()
                assert tok_after.encrypted_delivery_token is None

            r_verify = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": retried_token},
            )
            assert r_verify.status_code == 200

            app.dependency_overrides[get_auth_email_provider] = lambda: perm_provider
            r_perm = await client.post(
                "/api/v1/auth/register",
                json={"email": email_perm, "password": "valid-pass-8", "role": "passenger"},
            )
            assert r_perm.status_code == 201
            perm_user_id = uuid.UUID(r_perm.json()["id"])

            async with async_session_factory() as session:
                delivery_perm = (
                    await session.execute(
                        select(NotificationDelivery)
                        .join(Notification)
                        .where(Notification.recipient_user_id == perm_user_id)
                    )
                ).scalar_one()
                assert delivery_perm.status == NotificationDeliveryStatus.DEAD_LETTER
                tok_perm = (
                    await session.execute(
                        select(AuthActionToken).where(
                            AuthActionToken.user_id == perm_user_id
                        )
                    )
                ).scalar_one()
                assert tok_perm.encrypted_delivery_token is None
    finally:
        app.dependency_overrides.clear()
        await _cleanup_users([email_retry, email_perm])


@pytest.mark.asyncio
async def test_pending_auth_email_survives_disabled_api_and_recovers_on_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = _email("m19_3_recover")
    fake_email = FakeEmailProvider()

    app.dependency_overrides[get_auth_email_provider] = lambda: None
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_DELIVERY_ENABLED", True)
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_PROVIDER", "fake")
    monkeypatch.setattr(settings, "NOTIFICATION_FAKE_EMAIL_ENABLED", True)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "valid-pass-8", "role": "passenger"},
            )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])

            async with async_session_factory() as session:
                delivery = (
                    await session.execute(
                        select(NotificationDelivery)
                        .join(Notification)
                        .where(Notification.recipient_user_id == user_id)
                    )
                ).scalar_one()
                assert delivery.status == NotificationDeliveryStatus.PENDING

            worker = EmailDeliveryWorker(
                session_factory=async_session_factory,
                provider=fake_email,
            )
            report = await worker.run_once(batch_size=10)
            assert report.sent >= 1
            assert len(fake_email.captured_messages) == 1
            token = _extract_token(fake_email.captured_messages[0].body_text)

            r_verify = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": token},
            )
            assert r_verify.status_code == 200
    finally:
        app.dependency_overrides.clear()
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_expired_invalid_and_idempotent_auth_email_handling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = _email("m19_3_exp")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: None
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_DELIVERY_ENABLED", True)
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_PROVIDER", "fake")
    monkeypatch.setattr(settings, "NOTIFICATION_FAKE_EMAIL_ENABLED", True)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            r_reg = await client.post(
                "/api/v1/auth/register",
                json={"email": email, "password": "valid-pass-8", "role": "passenger"},
            )
            assert r_reg.status_code == 201
            user_id = uuid.UUID(r_reg.json()["id"])

            async with async_session_factory() as session:
                async with session.begin():
                    tok = (
                        await session.execute(
                            select(AuthActionToken).where(
                                AuthActionToken.user_id == user_id
                            )
                        )
                    ).scalar_one()
                    dup = await NotificationService(session).enqueue_in_tx(
                        recipient_user_id=user_id,
                        recipient_role=UserRole.PASSENGER,
                        event_type=AUTH_EMAIL_VERIFICATION_EVENT,
                        idempotency_key=f"auth-email-verification:{tok.id}",
                        source_entity_type="auth_action_token",
                        source_entity_id=str(tok.id),
                        email_only=True,
                    )
                    assert dup.created is False

                    await session.execute(
                        update(AuthActionToken)
                        .where(AuthActionToken.id == tok.id)
                        .values(
                            expires_at=datetime.now(timezone.utc) - timedelta(minutes=5)
                        )
                    )

            worker = EmailDeliveryWorker(
                session_factory=async_session_factory,
                provider=fake_email,
            )
            report = await worker.run_once(batch_size=10)
            assert report.dead_lettered >= 1
            assert len(fake_email.captured_messages) == 0

            r_bad_verify = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": "invalid-token-value"},
            )
            assert r_bad_verify.status_code == 400
            r_bad_reset = await client.post(
                "/api/v1/auth/reset-password",
                json={"token": "invalid-token-value", "new_password": "valid-pass-9"},
            )
            assert r_bad_reset.status_code == 400
    finally:
        app.dependency_overrides.clear()
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_auth_token_purpose_mismatch_is_rejected_and_scrubbed(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = _email("m19_3_mismatch")
    fake_email = FakeEmailProvider()
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_DELIVERY_ENABLED", True)
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_PROVIDER", "fake")
    monkeypatch.setattr(settings, "NOTIFICATION_FAKE_EMAIL_ENABLED", True)

    try:
        async with async_session_factory() as session:
            async with session.begin():
                user = User(
                    email=email,
                    hashed_password=hash_password("valid-pass-8"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(user)
                await session.flush()

                now = datetime.now(timezone.utc)
                raw_reset, hash_reset = generate_refresh_token()
                tok_reset = AuthActionToken(
                    user_id=user.id,
                    purpose=AuthTokenPurpose.PASSWORD_RESET,
                    token_hash=hash_reset,
                    expires_at=now + timedelta(minutes=30),
                    encrypted_delivery_token=encrypt_auth_delivery_token(raw_reset),
                )
                raw_verify, hash_verify = generate_refresh_token()
                tok_verify = AuthActionToken(
                    user_id=user.id,
                    purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                    token_hash=hash_verify,
                    expires_at=now + timedelta(minutes=30),
                    encrypted_delivery_token=encrypt_auth_delivery_token(raw_verify),
                )
                session.add_all([tok_reset, tok_verify])
                await session.flush()

                await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type=AUTH_EMAIL_VERIFICATION_EVENT,
                    idempotency_key=f"mismatch-verify:{tok_reset.id}",
                    source_entity_type="auth_action_token",
                    source_entity_id=str(tok_reset.id),
                    email_only=True,
                )
                await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=user.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type=AUTH_PASSWORD_RESET_EVENT,
                    idempotency_key=f"mismatch-reset:{tok_verify.id}",
                    source_entity_type="auth_action_token",
                    source_entity_id=str(tok_verify.id),
                    email_only=True,
                )

        worker = EmailDeliveryWorker(
            session_factory=async_session_factory,
            provider=fake_email,
        )
        with caplog.at_level(logging.DEBUG):
            report = await worker.run_once(batch_size=10)

        assert report.dead_lettered >= 2
        assert len(fake_email.captured_messages) == 0
        assert raw_reset not in caplog.text
        assert raw_verify not in caplog.text

        async with async_session_factory() as session:
            deliveries = list(
                (
                    await session.execute(
                        select(NotificationDelivery)
                        .join(Notification)
                        .where(Notification.recipient_user_id == user.id)
                    )
                )
                .scalars()
                .all()
            )
            assert len(deliveries) == 2
            assert all(d.status == NotificationDeliveryStatus.DEAD_LETTER for d in deliveries)

            tokens = list(
                (
                    await session.execute(
                        select(AuthActionToken).where(AuthActionToken.user_id == user.id)
                    )
                )
                .scalars()
                .all()
            )
            assert all(t.encrypted_delivery_token is None for t in tokens)
    finally:
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_uncertain_manual_review_scrubs_encrypted_token_and_preserves_audit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email_a = _email("m19_3_unc_send")
    email_b = _email("m19_3_unc_lease")
    uncertain_provider = _NonIdempotentUncertainFakeProvider()
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_DELIVERY_ENABLED", True)
    monkeypatch.setattr(settings, "NOTIFICATION_EMAIL_PROVIDER", "fake")
    monkeypatch.setattr(settings, "NOTIFICATION_FAKE_EMAIL_ENABLED", True)

    try:
        async with async_session_factory() as session:
            async with session.begin():
                user_a = User(
                    email=email_a,
                    hashed_password=hash_password("valid-pass-8"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(user_a)
                await session.flush()

                raw_a, hash_a = generate_refresh_token()
                tok_a = AuthActionToken(
                    user_id=user_a.id,
                    purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                    token_hash=hash_a,
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
                    encrypted_delivery_token=encrypt_auth_delivery_token(raw_a),
                )
                session.add(tok_a)
                await session.flush()

                enq_a = await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=user_a.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type=AUTH_EMAIL_VERIFICATION_EVENT,
                    idempotency_key=f"uncertain-send:{tok_a.id}",
                    source_entity_type="auth_action_token",
                    source_entity_id=str(tok_a.id),
                    email_only=True,
                )

        worker = EmailDeliveryWorker(
            session_factory=async_session_factory,
            provider=uncertain_provider,
        )
        report_a = await worker.run_once(batch_size=10, delivery_id=enq_a.email_delivery_id)
        assert report_a.uncertain_manual_review == 1

        async with async_session_factory() as session:
            del_a = await session.get(NotificationDelivery, enq_a.email_delivery_id)
            assert del_a is not None
            assert del_a.status == NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW
            tok_a_db = await session.get(AuthActionToken, tok_a.id)
            assert tok_a_db is not None
            assert tok_a_db.encrypted_delivery_token is None
            attempts_a = list(
                (
                    await session.execute(
                        select(NotificationDeliveryAttempt).where(
                            NotificationDeliveryAttempt.delivery_id == del_a.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert any(
                a.event_type == NotificationAttemptEventType.UNCERTAIN for a in attempts_a
            )

        async with async_session_factory() as session:
            async with session.begin():
                user_b = User(
                    email=email_b,
                    hashed_password=hash_password("valid-pass-8"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add(user_b)
                await session.flush()

                raw_b, hash_b = generate_refresh_token()
                tok_b = AuthActionToken(
                    user_id=user_b.id,
                    purpose=AuthTokenPurpose.PASSWORD_RESET,
                    token_hash=hash_b,
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
                    encrypted_delivery_token=encrypt_auth_delivery_token(raw_b),
                )
                session.add(tok_b)
                await session.flush()

                enq_b = await NotificationService(session).enqueue_in_tx(
                    recipient_user_id=user_b.id,
                    recipient_role=UserRole.PASSENGER,
                    event_type=AUTH_PASSWORD_RESET_EVENT,
                    idempotency_key=f"uncertain-lease:{tok_b.id}",
                    source_entity_type="auth_action_token",
                    source_entity_id=str(tok_b.id),
                    email_only=True,
                )
                notif_b = await session.get(Notification, enq_b.notification_id)
                del_b = await session.get(NotificationDelivery, enq_b.email_delivery_id)
                assert notif_b is not None and del_b is not None
                lease_tok = uuid.uuid4()
                del_b.status = NotificationDeliveryStatus.PROCESSING
                del_b.attempt_count = 1
                del_b.lease_token = lease_tok
                del_b.lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
                session.add(
                    NotificationDeliveryAttempt(
                        delivery_id=del_b.id,
                        notification_id=enq_b.notification_id,
                        notification_category=notif_b.category,
                        attempt_number=1,
                        event_type=NotificationAttemptEventType.INITIATED,
                        lease_token=lease_tok,
                        provider_name="fake",
                    )
                )

        report_b = await worker.run_once(batch_size=10)
        assert report_b.uncertain_manual_review >= 1

        async with async_session_factory() as session:
            del_b_after = await session.get(NotificationDelivery, enq_b.email_delivery_id)
            assert del_b_after is not None
            assert del_b_after.status == NotificationDeliveryStatus.UNCERTAIN_MANUAL_REVIEW
            tok_b_after = await session.get(AuthActionToken, tok_b.id)
            assert tok_b_after is not None
            assert tok_b_after.encrypted_delivery_token is None
    finally:
        await _cleanup_users([email_a, email_b])
