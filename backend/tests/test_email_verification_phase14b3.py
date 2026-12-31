"""
RideFlow — M14B.3 Tests:
Email Verification & Resend Verification Lifecycle
"""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from urllib.parse import parse_qs, urlparse
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select, update

from app.core import rate_limit as rl_module
from app.core.config import settings
from app.core.security import generate_refresh_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.auth.dependencies import get_auth_email_provider
from app.modules.auth.models import AuthActionToken, AuthTokenPurpose
from app.modules.notifications.email_provider import FakeEmailProvider
from app.modules.notifications.models import Notification, NotificationOutboxEvent
from app.modules.users.models import User


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails if e]
    if not normalized:
        return
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


def _extract_token(body_text: str) -> str:
    for line in body_text.splitlines():
        if "token=" in line:
            parsed = urlparse(line.strip())
            values = parse_qs(parsed.query).get("token")
            if values:
                return values[0]
    raise AssertionError("Verification token URL not found in email body")


@pytest.mark.asyncio
async def test_email_verification_lifecycle_cooldown_and_token_hygiene(
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = _email("m14b3_verify")
    unknown_email = _email("m14b3_unknown")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: fake_email

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1. Registration issues 24h verification token + email
            with caplog.at_level(logging.DEBUG):
                r_reg = await client.post(
                    "/api/v1/auth/register",
                    json={"email": email, "password": "valid-pass-8", "role": "passenger"},
                )
            assert r_reg.status_code == 201
            assert r_reg.json()["email_verified_at"] is None
            user_id = uuid.UUID(r_reg.json()["id"])
            assert len(fake_email.captured_messages) == 1
            first_token = _extract_token(fake_email.captured_messages[0].body_text)

            # Unverified user can still log in when AUTH_REQUIRE_EMAIL_VERIFICATION is False
            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": email, "password": "valid-pass-8"},
            )
            assert r_login.status_code == 200

            # 2. Resend within 60s cooldown returns generic 202 without sending another email
            r_cooldown = await client.post(
                "/api/v1/auth/resend-verification",
                json={"email": email},
            )
            r_unknown = await client.post(
                "/api/v1/auth/resend-verification",
                json={"email": unknown_email},
            )
            assert r_cooldown.status_code == 202
            assert r_unknown.status_code == 202
            assert r_cooldown.json() == r_unknown.json()
            assert r_cooldown.headers["cache-control"] == "no-store"
            assert len(fake_email.captured_messages) == 1

            # 3. Simulate cooldown elapsed -> resend issues new token & invalidates old one
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(AuthActionToken)
                        .where(
                            AuthActionToken.user_id == user_id,
                            AuthActionToken.purpose == AuthTokenPurpose.EMAIL_VERIFICATION,
                        )
                        .values(
                            created_at=datetime.now(timezone.utc)
                            - timedelta(seconds=settings.AUTH_TOKEN_RESEND_COOLDOWN_SECONDS + 5)
                        )
                    )

            r_resend = await client.post(
                "/api/v1/auth/resend-verification",
                json={"email": f"  {email.upper()}  "},
            )
            assert r_resend.status_code == 202
            assert len(fake_email.captured_messages) == 2
            second_token = _extract_token(fake_email.captured_messages[1].body_text)
            assert second_token != first_token

            # Old invalidated token fails with 400
            r_old = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": first_token},
            )
            assert r_old.status_code == 400
            assert r_old.headers["cache-control"] == "no-store"

            # 4. Valid verification succeeds and sets email_verified_at
            r_ok = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": second_token},
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["email_verified_at"] is not None
            assert r_ok.headers["cache-control"] == "no-store"

            # Reusing consumed token returns identical 400
            r_reuse = await client.post(
                "/api/v1/auth/verify-email",
                json={"token": second_token},
            )
            assert r_reuse.status_code == 400
            assert r_reuse.json()["detail"] == r_old.json()["detail"]

            # Resending for already-verified account returns 202 and sends 0 emails
            r_already = await client.post(
                "/api/v1/auth/resend-verification",
                json={"email": email},
            )
            assert r_already.status_code == 202
            assert len(fake_email.captured_messages) == 2

            # /users/me reflects verified timestamp
            me_res = await client.get(
                "/api/v1/users/me",
                headers={"Authorization": f"Bearer {r_login.json()['access_token']}"},
            )
            assert me_res.status_code == 200
            assert me_res.json()["email_verified_at"] is not None

        # 5. Zero raw token leakage into logs, notifications, or outbox
        assert first_token not in caplog.text
        assert second_token not in caplog.text
        async with async_session_factory() as session:
            notifs = list(
                (
                    await session.execute(
                        select(Notification).where(
                            Notification.recipient_user_id == user_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            for notif in notifs:
                assert first_token not in notif.body
                assert second_token not in notif.body
                assert first_token not in str(notif.data)
                assert second_token not in str(notif.data)
            assert (
                await session.execute(
                    select(func.count(NotificationOutboxEvent.id)).where(
                        NotificationOutboxEvent.recipient_user_id == user_id
                    )
                )
            ).scalar_one() == 0
    finally:
        app.dependency_overrides.pop(get_auth_email_provider, None)
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_verify_email_edge_cases_concurrency_and_optional_login_gate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    email = _email("m14b3_edge")
    inactive_email = _email("m14b3_inactive")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: fake_email

    try:
        async with async_session_factory() as session:
            async with session.begin():
                active_user = User(
                    email=email,
                    hashed_password=hash_password("valid-pass-8"),
                    is_active=True,
                )
                inactive_user = User(
                    email=inactive_email,
                    hashed_password=hash_password("valid-pass-8"),
                    is_active=False,
                )
                session.add_all([active_user, inactive_user])
                await session.flush()

                expired_raw, expired_hash = generate_refresh_token()
                reset_raw, reset_hash = generate_refresh_token()
                valid_raw, valid_hash = generate_refresh_token()
                inactive_raw, inactive_hash = generate_refresh_token()
                now = datetime.now(timezone.utc)

                session.add_all(
                    [
                        AuthActionToken(
                            user_id=active_user.id,
                            purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                            token_hash=expired_hash,
                            expires_at=now - timedelta(minutes=1),
                        ),
                        AuthActionToken(
                            user_id=active_user.id,
                            purpose=AuthTokenPurpose.PASSWORD_RESET,
                            token_hash=reset_hash,
                            expires_at=now + timedelta(hours=1),
                        ),
                        AuthActionToken(
                            user_id=active_user.id,
                            purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                            token_hash=valid_hash,
                            expires_at=now + timedelta(hours=24),
                        ),
                        AuthActionToken(
                            user_id=inactive_user.id,
                            purpose=AuthTokenPurpose.EMAIL_VERIFICATION,
                            token_hash=inactive_hash,
                            expires_at=now + timedelta(hours=24),
                        ),
                    ]
                )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Optional login gate when enabled blocks unverified login (403)
            monkeypatch.setattr(settings, "AUTH_REQUIRE_EMAIL_VERIFICATION", True)
            assert (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "valid-pass-8"},
                )
            ).status_code == 403
            monkeypatch.setattr(settings, "AUTH_REQUIRE_EMAIL_VERIFICATION", False)

            # Malformed / empty, unknown, expired, and wrong-purpose tokens
            assert (
                await client.post("/api/v1/auth/verify-email", json={"token": ""})
            ).status_code == 422
            r_unknown = await client.post(
                "/api/v1/auth/verify-email", json={"token": "malformed-unknown-token"}
            )
            r_expired = await client.post(
                "/api/v1/auth/verify-email", json={"token": expired_raw}
            )
            r_wrong = await client.post(
                "/api/v1/auth/verify-email", json={"token": reset_raw}
            )
            assert r_unknown.status_code == 400
            assert r_expired.status_code == 400
            assert r_wrong.status_code == 400
            assert (
                r_unknown.json()["detail"]
                == r_expired.json()["detail"]
                == r_wrong.json()["detail"]
            )

            # Inactive account: resend -> 202 (0 emails), verify -> 403
            assert (
                await client.post(
                    "/api/v1/auth/resend-verification",
                    json={"email": inactive_email},
                )
            ).status_code == 202
            assert len(fake_email.captured_messages) == 0
            assert (
                await client.post(
                    "/api/v1/auth/verify-email", json={"token": inactive_raw}
                )
            ).status_code == 403

            # Concurrent verify-email -> only 1 succeeds
            r1, r2 = await asyncio.gather(
                client.post("/api/v1/auth/verify-email", json={"token": valid_raw}),
                client.post("/api/v1/auth/verify-email", json={"token": valid_raw}),
            )
            assert sorted([r1.status_code, r2.status_code]) == [200, 400]

            # Verified user succeeds even when AUTH_REQUIRE_EMAIL_VERIFICATION=True
            monkeypatch.setattr(settings, "AUTH_REQUIRE_EMAIL_VERIFICATION", True)
            assert (
                await client.post(
                    "/api/v1/auth/login",
                    json={"email": email, "password": "valid-pass-8"},
                )
            ).status_code == 200
            monkeypatch.setattr(settings, "AUTH_REQUIRE_EMAIL_VERIFICATION", False)

            # Rate limiting on verify-email and dual resend-verification buckets
            class _FakeRedis:
                def __init__(self) -> None:
                    self.counts: dict[str, int] = {}

                async def eval(self, _script: str, _numkeys: int, key: str, window: int):
                    self.counts[key] = self.counts.get(key, 0) + 1
                    return [self.counts[key], window]

            fake_redis = _FakeRedis()
            monkeypatch.setattr(rl_module, "get_redis_client", lambda: fake_redis)
            monkeypatch.setattr(rl_module.settings, "RATE_LIMIT_ENABLED", True)
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_VERIFY_EMAIL_LIMIT", 1
            )
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_RESEND_VERIFICATION_LIMIT", 5
            )
            monkeypatch.setattr(
                rl_module.settings, "RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_LIMIT", 2
            )

            assert (
                await client.post("/api/v1/auth/verify-email", json={"token": "x"})
            ).status_code == 400
            assert (
                await client.post("/api/v1/auth/verify-email", json={"token": "x"})
            ).status_code == 429

            for idx in range(2):
                assert (
                    await client.post(
                        "/api/v1/auth/resend-verification",
                        json={"email": f"v{idx}@rideflow.example.com"},
                    )
                ).status_code == 202
            assert (
                await client.post(
                    "/api/v1/auth/resend-verification",
                    json={"email": "v_overflow@rideflow.example.com"},
                )
            ).status_code == 429
    finally:
        app.dependency_overrides.pop(get_auth_email_provider, None)
        await _cleanup_users([email, inactive_email])


@pytest.mark.asyncio
async def test_concurrent_resend_verification_respects_cooldown_and_single_active_token(
    caplog: pytest.LogCaptureFixture,
) -> None:
    email = _email("m14b3_concurrent_resend")
    fake_email = FakeEmailProvider()
    app.dependency_overrides[get_auth_email_provider] = lambda: fake_email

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
            assert len(fake_email.captured_messages) == 1
            fake_email.clear()

            # Age initial verification token past cooldown
            async with async_session_factory() as session:
                async with session.begin():
                    await session.execute(
                        update(AuthActionToken)
                        .where(
                            AuthActionToken.user_id == user_id,
                            AuthActionToken.purpose == AuthTokenPurpose.EMAIL_VERIFICATION,
                        )
                        .values(
                            created_at=datetime.now(timezone.utc)
                            - timedelta(seconds=settings.AUTH_TOKEN_RESEND_COOLDOWN_SECONDS + 5)
                        )
                    )

            with caplog.at_level(logging.DEBUG):
                r1, r2 = await asyncio.gather(
                    client.post(
                        "/api/v1/auth/resend-verification",
                        json={"email": email},
                    ),
                    client.post(
                        "/api/v1/auth/resend-verification",
                        json={"email": email},
                    ),
                )

            assert r1.status_code == 202
            assert r2.status_code == 202
            assert r1.json() == r2.json()
            # Only one concurrent request issues a new token and sends an email
            assert len(fake_email.captured_messages) == 1
            issued_token = _extract_token(fake_email.captured_messages[0].body_text)
            assert issued_token not in caplog.text

            async with async_session_factory() as session:
                active_tokens = (
                    await session.execute(
                        select(func.count(AuthActionToken.id)).where(
                            AuthActionToken.user_id == user_id,
                            AuthActionToken.purpose == AuthTokenPurpose.EMAIL_VERIFICATION,
                            AuthActionToken.used_at.is_(None),
                        )
                    )
                ).scalar_one()
                assert active_tokens == 1
    finally:
        app.dependency_overrides.pop(get_auth_email_provider, None)
        await _cleanup_users([email])


@pytest.mark.asyncio
async def test_resend_verification_independent_per_ip_email_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeRedis:
        def __init__(self) -> None:
            self.counts: dict[str, int] = {}

        async def eval(self, _script: str, _numkeys: int, key: str, window: int):
            self.counts[key] = self.counts.get(key, 0) + 1
            return [self.counts[key], window]

    fake_redis = _FakeRedis()
    monkeypatch.setattr(rl_module, "get_redis_client", lambda: fake_redis)
    monkeypatch.setattr(rl_module.settings, "RATE_LIMIT_ENABLED", True)
    monkeypatch.setattr(
        rl_module.settings, "RATE_LIMIT_AUTH_RESEND_VERIFICATION_IP_LIMIT", 10
    )
    monkeypatch.setattr(
        rl_module.settings, "RATE_LIMIT_AUTH_RESEND_VERIFICATION_LIMIT", 2
    )

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 2 requests for the same email succeed; 3rd hits per-IP+email limit (2 < 10)
        for _ in range(2):
            r_ok = await client.post(
                "/api/v1/auth/resend-verification",
                json={"email": "same-target@rideflow.example.com"},
            )
            assert r_ok.status_code == 202

        r_blocked = await client.post(
            "/api/v1/auth/resend-verification",
            json={"email": "same-target@rideflow.example.com"},
        )
        assert r_blocked.status_code == 429
        assert "retry-after" in r_blocked.headers

        # Different email from the same IP still succeeds because per-IP (10) is not reached
        r_other = await client.post(
            "/api/v1/auth/resend-verification",
            json={"email": "different-target@rideflow.example.com"},
        )
        assert r_other.status_code == 202
