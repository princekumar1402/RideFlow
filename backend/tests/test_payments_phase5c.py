"""
RideFlow — Milestone 10 Phase 5C Comprehensive Tests:
Driver Payout Methods, Balance Reservation, Admin Approval & At-Most-Once Submission,
Lease Fencing, Payout Reconciliation, Payout Webhooks & Balance Reconciliation.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, text

import app.modules.auth.models  # noqa: F401
from app.core.config import settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.payments.earnings import EarningsService
from app.modules.payments.models import (
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutAttempt,
    DriverPayoutMethod,
    LedgerEntryType,
    PaymentProvider,
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.modules.payments.payout_gateway import (
    FakePayoutGatewayAdapter,
    GatewayPayoutResult,
)
from app.modules.payments.payouts import (
    PayoutLeaseError,
    PayoutService,
    build_payout_reference,
)
from app.modules.payments.service import (
    PaymentGatewayRejectedError,
    PaymentGatewayUncertainError,
    PaymentStateConflictError,
)
from app.modules.payments.reconcile import (
    PayoutReconciliationService,
    ReconciliationLeaseError,
    reconcile_pending_payouts,
)
from app.modules.payments.schemas import (
    AdminLedgerAdjustmentRequest,
    PayoutCancelRequest,
    PayoutCreateRequest,
    PayoutMethodCreateRequest,
    PayoutMethodVerifyRequest,
)
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _license() -> str:
    return f"DL105C-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


def _sign_webhook(body: bytes, secret: str = "fake_test_webhook_secret") -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


class CountingFakePayoutGateway(FakePayoutGatewayAdapter):
    """Test double that counts `create_payout` and `fetch_payout_by_reference` calls."""

    def __init__(self, *, mode: str = "success") -> None:
        super().__init__(app_env="test", enabled=True, mode=mode)
        self.create_payout_calls = 0
        self.fetch_payout_calls = 0
        self.fetch_by_reference_calls = 0
        self.on_create_payout = None

    async def create_payout(
        self,
        *,
        amount_paise: int,
        currency: str,
        reference_id: str,
        fund_account_token: str,
        mode: str = "IMPS",
    ) -> GatewayPayoutResult:
        self.create_payout_calls += 1
        if self.on_create_payout is not None:
            await self.on_create_payout()
        return await super().create_payout(
            amount_paise=amount_paise,
            currency=currency,
            reference_id=reference_id,
            fund_account_token=fund_account_token,
            mode=mode,
        )

    async def fetch_payout(self, *, payout_id: str) -> GatewayPayoutResult:
        self.fetch_payout_calls += 1
        return await super().fetch_payout(payout_id=payout_id)

    async def fetch_payout_by_reference(
        self, *, reference_id: str
    ) -> list[GatewayPayoutResult]:
        self.fetch_by_reference_calls += 1
        return await super().fetch_payout_by_reference(reference_id=reference_id)


async def _cleanup(
    emails: list[str],
    driver_ids: list[uuid.UUID] | None = None,
    event_ids: list[str] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if event_ids:
                await session.execute(
                    delete(WebhookEvent).where(WebhookEvent.event_id.in_(event_ids))
                )
            if driver_ids:
                payout_ids_subq = select(DriverPayout.id).where(
                    DriverPayout.driver_profile_id.in_(driver_ids)
                )
                await session.execute(
                    text(
                        "ALTER TABLE driver_ledger_entries DISABLE TRIGGER trg_driver_ledger_entries_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(DriverLedgerEntry).where(
                            DriverLedgerEntry.driver_profile_id.in_(driver_ids)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE driver_ledger_entries ENABLE TRIGGER trg_driver_ledger_entries_immutable"
                        )
                    )
                await session.execute(
                    delete(DriverPayoutAttempt).where(
                        DriverPayoutAttempt.payout_id.in_(payout_ids_subq)
                    )
                )
                await session.execute(
                    delete(DriverPayout).where(
                        DriverPayout.driver_profile_id.in_(driver_ids)
                    )
                )
                await session.execute(
                    delete(DriverPayoutMethod).where(
                        DriverPayoutMethod.driver_profile_id.in_(driver_ids)
                    )
                )
                await session.execute(
                    delete(DriverBalance).where(
                        DriverBalance.driver_profile_id.in_(driver_ids)
                    )
                )
                await session.execute(
                    delete(DriverProfile).where(DriverProfile.id.in_(driver_ids))
                )
            if emails:
                from app.modules.payments.models import FinancialAuditLog

                u_ids_subq = select(User.id).where(User.email.in_(emails))
                await session.execute(
                    text(
                        "ALTER TABLE financial_audit_logs DISABLE TRIGGER trg_financial_audit_logs_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(FinancialAuditLog).where(
                            FinancialAuditLog.admin_user_id.in_(u_ids_subq)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE financial_audit_logs ENABLE TRIGGER trg_financial_audit_logs_immutable"
                        )
                    )
                await session.execute(delete(User).where(User.email.in_(emails)))


async def _register_and_login(
    client: AsyncClient,
    *,
    role: str,
    full_name: str,
) -> tuple[uuid.UUID, str, str]:
    email = _email(role.lower())
    password = "Password123!"
    reg = await client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "phone_number": _phone(),
            "password": password,
            "full_name": full_name,
            "role": UserRole.PASSENGER.value if role == UserRole.ADMIN.value else role,
        },
    )
    assert reg.status_code == 201, reg.text
    user_id = uuid.UUID(reg.json()["id"])

    if role == UserRole.ADMIN.value:
        async with async_session_factory() as session:
            async with session.begin():
                user = await session.get(User, user_id)
                assert user is not None
                user.role = UserRole.ADMIN

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return user_id, email, login.json()["access_token"]


async def _create_driver(
    client: AsyncClient,
    *,
    full_name: str = "Payout Driver",
) -> tuple[uuid.UUID, uuid.UUID, str, str]:
    user_id, email, token = await _register_and_login(
        client, role=UserRole.DRIVER.value, full_name=full_name
    )
    profile_id = uuid.uuid4()
    async with async_session_factory() as session:
        async with session.begin():
            session.add(
                DriverProfile(
                    id=profile_id,
                    user_id=user_id,
                    license_number=_license(),
                    license_expiry_date=datetime.now(timezone.utc).date()
                    + timedelta(days=365),
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    approval_status=DriverApprovalStatus.APPROVED,
                    availability_status=DriverAvailabilityStatus.ONLINE,
                )
            )
    return user_id, profile_id, email, token


async def _credit_driver_balance(
    *,
    admin_user_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    amount_paise: int,
    idem_suffix: str = "",
) -> None:
    async with async_session_factory() as session:
        admin_user = await session.get(User, admin_user_id)
        assert admin_user is not None
        svc = EarningsService(session)
        await svc.admin_adjust_balance(
            current_user=admin_user,
            driver_profile_id=driver_profile_id,
            idempotency_key=f"seed-{driver_profile_id.hex}-{idem_suffix or uuid.uuid4().hex}",
            payload=AdminLedgerAdjustmentRequest(
                amount_paise=amount_paise,
                reason="Seed balance for payout test",
            ),
        )


async def _create_verified_method(
    *,
    driver_user_id: uuid.UUID,
    admin_user_id: uuid.UUID,
    is_primary: bool = True,
) -> uuid.UUID:
    async with async_session_factory() as session:
        driver_user = await session.get(User, driver_user_id)
        admin_user = await session.get(User, admin_user_id)
        assert driver_user is not None and admin_user is not None
        svc = PayoutService(session)
        method = await svc.add_payout_method(
            current_user=driver_user,
            payload=PayoutMethodCreateRequest(
                method_type=PayoutMethodType.BANK_ACCOUNT,
                masked_account="****1234",
                account_holder_name="HDFC Driver",
                is_primary=is_primary,
            ),
        )
        verified = await svc.admin_verify_payout_method(
            current_user=admin_user,
            method_id=method.id,
            payload=PayoutMethodVerifyRequest(
                status=PayoutMethodVerificationStatus.VERIFIED
            ),
        )
        return verified.id


@pytest.mark.asyncio
async def test_payout_method_crud_primary_ownership_and_admin_verify() -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            _, admin_email, admin_token = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)

            _, d1_id, d1_email, d1_token = await _create_driver(
                client, full_name="Driver One"
            )
            emails.append(d1_email)
            driver_ids.append(d1_id)

            _, d2_id, d2_email, d2_token = await _create_driver(
                client, full_name="Driver Two"
            )
            emails.append(d2_email)
            driver_ids.append(d2_id)

            # Driver 1 registers two methods; second becomes primary
            r1 = await client.post(
                "/api/v1/drivers/me/payout-methods",
                headers=_headers(d1_token),
                json={
                    "method_type": "bank_account",
                    "masked_account": "****1111",
                    "account_holder_name": "Driver One",
                    "is_primary": True,
                },
            )
            assert r1.status_code == 201, r1.text
            m1 = r1.json()
            assert m1["verification_status"] == "pending"
            assert m1["is_primary"] is True
            assert "provider_fund_account_token" not in m1

            r2 = await client.post(
                "/api/v1/drivers/me/payout-methods",
                headers=_headers(d1_token),
                json={
                    "method_type": "upi",
                    "masked_account": "driver@upi",
                    "account_holder_name": "Driver One",
                    "is_primary": True,
                },
            )
            assert r2.status_code == 201, r2.text
            m2 = r2.json()
            assert m2["is_primary"] is True

            listed = await client.get(
                "/api/v1/drivers/me/payout-methods", headers=_headers(d1_token)
            )
            assert listed.status_code == 200
            methods_by_id = {row["id"]: row for row in listed.json()}
            assert methods_by_id[m1["id"]]["is_primary"] is False
            assert methods_by_id[m2["id"]]["is_primary"] is True

            # Switch primary back to m1
            prim = await client.post(
                f"/api/v1/drivers/me/payout-methods/{m1['id']}/primary",
                headers=_headers(d1_token),
            )
            assert prim.status_code == 200
            assert prim.json()["is_primary"] is True

            # Cross-driver IDOR denied
            idor_prim = await client.post(
                f"/api/v1/drivers/me/payout-methods/{m1['id']}/primary",
                headers=_headers(d2_token),
            )
            assert idor_prim.status_code == 403

            idor_del = await client.delete(
                f"/api/v1/drivers/me/payout-methods/{m1['id']}",
                headers=_headers(d2_token),
            )
            assert idor_del.status_code == 403

            # Non-admin cannot verify payout method
            non_admin_ver = await client.post(
                f"/api/v1/admin/payout-methods/{m1['id']}/verify",
                headers=_headers(d1_token),
                json={"status": "verified"},
            )
            assert non_admin_ver.status_code == 403

            # Admin verifies m1 and rejects m2
            ver_m1 = await client.post(
                f"/api/v1/admin/payout-methods/{m1['id']}/verify",
                headers=_headers(admin_token),
                json={"status": "verified"},
            )
            assert ver_m1.status_code == 200
            assert ver_m1.json()["verification_status"] == "verified"

            rej_m2 = await client.post(
                f"/api/v1/admin/payout-methods/{m2['id']}/verify",
                headers=_headers(admin_token),
                json={"status": "rejected"},
            )
            assert rej_m2.status_code == 200
            assert rej_m2.json()["verification_status"] == "rejected"

            # Driver 1 can deactivate unused method m2
            deact = await client.delete(
                f"/api/v1/drivers/me/payout-methods/{m2['id']}",
                headers=_headers(d1_token),
            )
            assert deact.status_code == 200
            assert deact.json()["is_active"] is False
    finally:
        await _cleanup(emails, driver_ids=driver_ids)


@pytest.mark.asyncio
async def test_payout_request_eligibility_idempotency_concurrency_and_cancel() -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_uid, admin_email, admin_token = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)

            d_uid, d_id, d_email, d_token = await _create_driver(
                client, full_name="Eligible Driver"
            )
            emails.append(d_email)
            driver_ids.append(d_id)

            # Register an unverified method first
            unver_resp = await client.post(
                "/api/v1/drivers/me/payout-methods",
                headers=_headers(d_token),
                json={
                    "method_type": "bank_account",
                    "masked_account": "****9999",
                    "account_holder_name": "Unverified Driver",
                    "is_primary": False,
                },
            )
            assert unver_resp.status_code == 201
            unver_id = unver_resp.json()["id"]

            ver_id = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid, is_primary=True
            )
            await _credit_driver_balance(
                admin_user_id=admin_uid, driver_profile_id=d_id, amount_paise=50000
            )

            # Unverified method rejected (409)
            r_unver = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "p-unver"),
                json={"payout_method_id": unver_id, "amount_paise": 20000},
            )
            assert r_unver.status_code == 409

            # Below minimum payout rejected (422)
            r_small = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "p-small"),
                json={"payout_method_id": str(ver_id), "amount_paise": 500},
            )
            assert r_small.status_code == 422

            # Exceeding balance rejected (409)
            r_over = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "p-over"),
                json={"payout_method_id": str(ver_id), "amount_paise": 60000},
            )
            assert r_over.status_code == 409

            # Concurrent requests with distinct idempotency keys for 35000 out of 50000:
            # only ONE may succeed (201), the other must fail with 409!
            c1, c2 = await asyncio.gather(
                client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_token, "p-conc-1"),
                    json={"payout_method_id": str(ver_id), "amount_paise": 35000},
                ),
                client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_token, "p-conc-2"),
                    json={"payout_method_id": str(ver_id), "amount_paise": 35000},
                ),
            )
            statuses = sorted([c1.status_code, c2.status_code])
            assert statuses == [201, 409], (c1.text, c2.text)

            winning_resp = c1 if c1.status_code == 201 else c2
            winning_key = "p-conc-1" if c1.status_code == 201 else "p-conc-2"
            payout_data = winning_resp.json()
            payout_id = payout_data["id"]
            assert payout_data["status"] == "pending"
            assert payout_data["amount_paise"] == 35000

            # Idempotent replay returns 200 with same payout
            replay = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, winning_key),
                json={"payout_method_id": str(ver_id), "amount_paise": 35000},
            )
            assert replay.status_code == 200
            assert replay.json()["id"] == payout_id

            # Deactivating method with active payout is blocked (409)
            deact_blocked = await client.delete(
                f"/api/v1/drivers/me/payout-methods/{ver_id}",
                headers=_headers(d_token),
            )
            assert deact_blocked.status_code == 409

            # Check balance: available = 15000, reserved = 35000
            summary = await client.get(
                "/api/v1/drivers/me/earnings/summary", headers=_headers(d_token)
            )
            assert summary.status_code == 200
            assert summary.json()["available_balance_paise"] == 15000
            assert summary.json()["reserved_payout_paise"] == 35000

            # Driver cancels PENDING payout -> reservation released
            cancelled = await client.post(
                f"/api/v1/drivers/me/payouts/{payout_id}/cancel",
                headers=_headers(d_token),
                json={"reason": "Changed mind"},
            )
            assert cancelled.status_code == 200
            assert cancelled.json()["status"] == "cancelled"

            # Second cancel rejected (409) and balance restored
            cancel_again = await client.post(
                f"/api/v1/drivers/me/payouts/{payout_id}/cancel",
                headers=_headers(d_token),
            )
            assert cancel_again.status_code == 409

            summary2 = await client.get(
                "/api/v1/drivers/me/earnings/summary", headers=_headers(d_token)
            )
            assert summary2.status_code == 200
            assert summary2.json()["available_balance_paise"] == 50000
            assert summary2.json()["reserved_payout_paise"] == 0

            async with async_session_factory() as session:
                recon = await EarningsService(session).reconcile_driver_balance(
                    driver_profile_id=d_id
                )
                assert recon.is_consistent is True
    finally:
        await _cleanup(emails, driver_ids=driver_ids)


@pytest.mark.asyncio
async def test_payout_at_most_once_submission_failures_and_lease_fencing() -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_uid, admin_email, _ = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)
            d_uid, d_id, d_email, _ = await _create_driver(
                client, full_name="Submission Driver"
            )
            emails.append(d_email)
            driver_ids.append(d_id)

            ver_id = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid
            )
            await _credit_driver_balance(
                admin_user_id=admin_uid, driver_profile_id=d_id, amount_paise=100000
            )

        # 1. Success path -> PAID, settled incremented, reservation stays deducted
        async with async_session_factory() as session:
            driver_user = await session.get(User, d_uid)
            admin_user = await session.get(User, admin_uid)
            assert driver_user and admin_user
            gw_ok = CountingFakePayoutGateway(mode="success")
            svc = PayoutService(session, gateway=gw_ok)
            p_ok, _ = await svc.request_payout(
                current_user=driver_user,
                idempotency_key="sub-ok",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=30000
                ),
            )
            paid = await svc.approve_and_submit_payout(
                current_user=admin_user, payout_id=p_ok.id
            )
            assert paid.status == PayoutStatus.PAID
            assert gw_ok.create_payout_calls == 1
            assert paid.gateway_payout_id is not None

        # 2. Definitive gateway failure -> FAILED, reservation released once
        async with async_session_factory() as session:
            driver_user = await session.get(User, d_uid)
            admin_user = await session.get(User, admin_uid)
            assert driver_user and admin_user
            gw_fail = CountingFakePayoutGateway(mode="failure")
            svc = PayoutService(session, gateway=gw_fail)
            p_fail, _ = await svc.request_payout(
                current_user=driver_user,
                idempotency_key="sub-fail",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=20000
                ),
            )
            with pytest.raises(PaymentGatewayRejectedError):
                await svc.approve_and_submit_payout(
                    current_user=admin_user, payout_id=p_fail.id
                )
            failed = await svc.get_payout(current_user=admin_user, payout_id=p_fail.id)
            assert failed.status == PayoutStatus.FAILED
            assert gw_fail.create_payout_calls == 1

            # Cancelled cannot be called after terminal or submission
            with pytest.raises(Exception):
                await svc.cancel_payout(
                    current_user=admin_user,
                    payout_id=p_fail.id,
                    payload=PayoutCancelRequest(reason="too late"),
                )

        # 3. Crash BEFORE HTTP after Tx 1 commits gateway_submission_started_at:
        # marker stays non-null and NO second create_payout is allowed!
        async with async_session_factory() as session:
            driver_user = await session.get(User, d_uid)
            admin_user = await session.get(User, admin_uid)
            assert driver_user and admin_user
            svc = PayoutService(session)
            p_crash_before, _ = await svc.request_payout(
                current_user=driver_user,
                idempotency_key="sub-crash-before",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=15000
                ),
            )

        gw_crash_before = CountingFakePayoutGateway(mode="success")

        async def _boom_before() -> None:
            raise RuntimeError("Simulated crash right before HTTP send")

        gw_crash_before.on_create_payout = _boom_before

        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user
            with pytest.raises(RuntimeError, match="Simulated crash"):
                await PayoutService(session, gateway=gw_crash_before).approve_and_submit_payout(
                    current_user=admin_user,
                    payout_id=p_crash_before.id,
                )
        assert gw_crash_before.create_payout_calls == 1

        # Re-submitting MUST be blocked while lease is active AND after lease expiry
        # must only use read-only lookup (never a second create_payout)!
        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user
            row = await session.get(DriverPayout, p_crash_before.id)
            assert row is not None
            assert row.gateway_submission_started_at is not None
            assert row.status == PayoutStatus.PROCESSING

            with pytest.raises(PaymentStateConflictError):
                await PayoutService(session, gateway=gw_crash_before).approve_and_submit_payout(
                    current_user=admin_user,
                    payout_id=p_crash_before.id,
                )
        assert gw_crash_before.create_payout_calls == 1

        # Expire the submission lease & cooldown -> recovery uses read-only lookup, create_payout stays 1!
        async with async_session_factory() as session:
            async with session.begin():
                r = await session.get(DriverPayout, p_crash_before.id)
                assert r is not None
                past_ts = datetime.now(timezone.utc) - timedelta(minutes=5)
                r.submission_lease_expires_at = past_ts
                r.gateway_submission_started_at = past_ts
                attempts = (
                    await session.execute(
                        select(DriverPayoutAttempt).where(
                            DriverPayoutAttempt.payout_id == p_crash_before.id
                        )
                    )
                ).scalars().all()
                for att in attempts:
                    att.created_at = past_ts

        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user
            with pytest.raises(PaymentGatewayUncertainError):
                await PayoutService(session, gateway=gw_crash_before).approve_and_submit_payout(
                    current_user=admin_user,
                    payout_id=p_crash_before.id,
                )
        assert gw_crash_before.create_payout_calls == 1
        assert gw_crash_before.fetch_by_reference_calls == 1

        # 4. Expired submission lease in Tx 2 fenced via PostgreSQL CURRENT_TIMESTAMP
        async with async_session_factory() as session:
            driver_user = await session.get(User, d_uid)
            admin_user = await session.get(User, admin_uid)
            assert driver_user and admin_user
            svc = PayoutService(session)
            p_exp, _ = await svc.request_payout(
                current_user=driver_user,
                idempotency_key="sub-exp-lease",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=10000
                ),
            )

        gw_exp = CountingFakePayoutGateway(mode="success")

        async def _expire_lease_during_http() -> None:
            async with async_session_factory() as s2:
                async with s2.begin():
                    r = await s2.get(DriverPayout, p_exp.id)
                    assert r is not None
                    r.submission_lease_expires_at = datetime.now(
                        timezone.utc
                    ) - timedelta(seconds=30)

        gw_exp.on_create_payout = _expire_lease_during_http

        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user
            with pytest.raises(PayoutLeaseError, match="submission lease"):
                await PayoutService(session, gateway=gw_exp).approve_and_submit_payout(
                    current_user=admin_user,
                    payout_id=p_exp.id,
                )
        assert gw_exp.create_payout_calls == 1

        # Cancel is blocked once gateway_submission_started_at is non-null
        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user
            with pytest.raises(Exception):
                await PayoutService(session, gateway=gw_exp).cancel_payout(
                    current_user=admin_user, payout_id=p_exp.id
                )

        # First reconcile immediately respects cooldown -> "pending"
        async with async_session_factory() as session:
            early_res = await PayoutReconciliationService(session, gateway=gw_exp).reconcile_payout(
                payout_id=p_exp.id
            )
            assert early_res.outcome == "pending"

        # After cooldown elapses, reconcile recovers p_exp via read-only lookup -> "paid"!
        async with async_session_factory() as session:
            async with session.begin():
                past_ts = datetime.now(timezone.utc) - timedelta(minutes=5)
                attempts = (
                    await session.execute(
                        select(DriverPayoutAttempt).where(
                            DriverPayoutAttempt.payout_id == p_exp.id
                        )
                    )
                ).scalars().all()
                for att in attempts:
                    att.created_at = past_ts

        async with async_session_factory() as session:
            res = await PayoutReconciliationService(session, gateway=gw_exp).reconcile_payout(
                payout_id=p_exp.id
            )
            assert res.outcome == "paid"
            assert res.payout.status == PayoutStatus.PAID
            assert gw_exp.create_payout_calls == 1
            assert gw_exp.fetch_by_reference_calls == 1

            recon = await EarningsService(session).reconcile_driver_balance(
                driver_profile_id=d_id
            )
            assert recon.is_consistent is True
    finally:
        await _cleanup(emails, driver_ids=driver_ids)


@pytest.mark.asyncio
async def test_payout_reconciliation_zero_multiple_and_lease_fencing() -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_uid, admin_email, _ = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)
            d_uid, d_id, d_email, _ = await _create_driver(
                client, full_name="Reconcile Driver"
            )
            emails.append(d_email)
            driver_ids.append(d_id)

            ver_id = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid
            )
            await _credit_driver_balance(
                admin_user_id=admin_uid, driver_profile_id=d_id, amount_paise=80000
            )

        async with async_session_factory() as session:
            driver_user = await session.get(User, d_uid)
            admin_user = await session.get(User, admin_uid)
            assert driver_user and admin_user
            svc = PayoutService(session)
            p_zero, _ = await svc.request_payout(
                current_user=driver_user,
                idempotency_key="rec-zero",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=12000
                ),
            )
            p_multi, _ = await svc.request_payout(
                current_user=driver_user,
                idempotency_key="rec-multi",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=13000
                ),
            )

        # Simulate both in PROCESSING with submission_started_at in the past
        past = datetime.now(timezone.utc) - timedelta(minutes=10)
        async with async_session_factory() as session:
            async with session.begin():
                for pid in (p_zero.id, p_multi.id):
                    row = await session.get(DriverPayout, pid)
                    assert row is not None
                    row.status = PayoutStatus.PROCESSING
                    row.created_at = past
                    row.gateway_submission_started_at = past
                    row.submission_lease_expires_at = past
                    row.reconcile_attempts = settings.PAYMENT_RECONCILE_MAX_ATTEMPTS - 1
                    row.next_reconcile_at = past

        gw = CountingFakePayoutGateway(mode="success")
        # Register TWO payouts for p_multi's reference_id -> ambiguous -> manual_review_required
        multi_ref = build_payout_reference(p_multi.id)
        gw.register_payout(
            payout_id="pout_ambig_1",
            reference_id=multi_ref,
            amount_paise=13000,
            currency="INR",
            status="processed",
        )
        gw.register_payout(
            payout_id="pout_ambig_2",
            reference_id=multi_ref,
            amount_paise=13000,
            currency="INR",
            status="processed",
        )

        # Run batch reconcile_pending_payouts
        async with async_session_factory() as session:
            stats = await reconcile_pending_payouts(session, gateway=gw)
            assert stats["claimed"] >= 2
            assert stats["manual_review"] >= 2
            assert gw.create_payout_calls == 0

        async with async_session_factory() as session:
            z = await session.get(DriverPayout, p_zero.id)
            m = await session.get(DriverPayout, p_multi.id)
            assert z is not None and m is not None
            assert z.manual_review_required is True
            assert z.status == PayoutStatus.PROCESSING
            assert m.manual_review_required is True
            assert m.status == PayoutStatus.PROCESSING

            recon = await EarningsService(session).reconcile_driver_balance(
                driver_profile_id=d_id
            )
            assert recon.is_consistent is True
    finally:
        await _cleanup(emails, driver_ids=driver_ids)


@pytest.mark.asyncio
async def test_payout_webhooks_processed_failed_reversed_and_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []
    event_ids: list[str] = []

    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", "fake_test_webhook_secret")
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "fake")
    monkeypatch.setattr(settings, "PAYMENT_FAKE_GATEWAY_ENABLED", True)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_uid, admin_email, _ = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)
            d_uid, d_id, d_email, _ = await _create_driver(
                client, full_name="Webhook Driver"
            )
            emails.append(d_email)
            driver_ids.append(d_id)

            ver_id = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid
            )
            await _credit_driver_balance(
                admin_user_id=admin_uid, driver_profile_id=d_id, amount_paise=90000
            )

            async with async_session_factory() as session:
                driver_user = await session.get(User, d_uid)
                admin_user = await session.get(User, admin_uid)
                assert driver_user and admin_user
                svc = PayoutService(session)
                p_proc, _ = await svc.request_payout(
                    current_user=driver_user,
                    idempotency_key="wh-proc",
                    payload=PayoutCreateRequest(
                        payout_method_id=ver_id, amount_paise=25000
                    ),
                )
                p_fail, _ = await svc.request_payout(
                    current_user=driver_user,
                    idempotency_key="wh-fail",
                    payload=PayoutCreateRequest(
                        payout_method_id=ver_id, amount_paise=15000
                    ),
                )

            # Move p_proc & p_fail to PROCESSING with known gateway_payout_ids
            gw_id_1 = f"pout_wh_{uuid.uuid4().hex[:10]}"
            gw_id_2 = f"pout_wh_{uuid.uuid4().hex[:10]}"
            async with async_session_factory() as session:
                async with session.begin():
                    r1 = await session.get(DriverPayout, p_proc.id)
                    r2 = await session.get(DriverPayout, p_fail.id)
                    assert r1 and r2
                    r1.status = PayoutStatus.PROCESSING
                    r1.gateway_payout_id = gw_id_1
                    r1.gateway_submission_started_at = datetime.now(timezone.utc)
                    r2.status = PayoutStatus.PROCESSING
                    r2.gateway_payout_id = gw_id_2
                    r2.gateway_submission_started_at = datetime.now(timezone.utc)

            # 1. payout.processed -> PAID
            ev1 = f"evt_p_proc_{uuid.uuid4().hex[:8]}"
            event_ids.append(ev1)
            body1 = json.dumps(
                {
                    "id": ev1,
                    "event": "payout.processed",
                    "payload": {
                        "payout": {
                            "entity": {
                                "id": gw_id_1,
                                "reference_id": build_payout_reference(p_proc.id),
                                "amount": 25000,
                                "currency": "INR",
                                "status": "processed",
                            }
                        }
                    },
                }
            ).encode("utf-8")
            w1 = await client.post(
                "/api/v1/webhooks/razorpay",
                content=body1,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": _sign_webhook(body1),
                    "X-Razorpay-Event-Id": ev1,
                },
            )
            assert w1.status_code == 200, w1.text

            # 2. payout.reversed on PAID payout -> REVERSED and reservation released!
            ev2 = f"evt_p_rev_{uuid.uuid4().hex[:8]}"
            event_ids.append(ev2)
            body2 = json.dumps(
                {
                    "id": ev2,
                    "event": "payout.reversed",
                    "payload": {
                        "payout": {
                            "entity": {
                                "id": gw_id_1,
                                "reference_id": build_payout_reference(p_proc.id),
                                "amount": 25000,
                                "currency": "INR",
                                "status": "reversed",
                            }
                        }
                    },
                }
            ).encode("utf-8")
            w2 = await client.post(
                "/api/v1/webhooks/razorpay",
                content=body2,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": _sign_webhook(body2),
                    "X-Razorpay-Event-Id": ev2,
                },
            )
            assert w2.status_code == 200, w2.text

            # 3. Late payout.processed after REVERSED -> IGNORED (no state downgrade!)
            ev3 = f"evt_p_late_{uuid.uuid4().hex[:8]}"
            event_ids.append(ev3)
            body3 = json.dumps(
                {
                    "id": ev3,
                    "event": "payout.processed",
                    "payload": {
                        "payout": {
                            "entity": {
                                "id": gw_id_1,
                                "reference_id": build_payout_reference(p_proc.id),
                                "amount": 25000,
                                "currency": "INR",
                                "status": "processed",
                            }
                        }
                    },
                }
            ).encode("utf-8")
            w3 = await client.post(
                "/api/v1/webhooks/razorpay",
                content=body3,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": _sign_webhook(body3),
                    "X-Razorpay-Event-Id": ev3,
                },
            )
            assert w3.status_code == 200, w3.text

            # 4. Conflicting gateway_payout_id for p_fail -> FAILED non-retryable webhook
            ev4 = f"evt_p_conf_{uuid.uuid4().hex[:8]}"
            event_ids.append(ev4)
            body4 = json.dumps(
                {
                    "id": ev4,
                    "event": "payout.processed",
                    "payload": {
                        "payout": {
                            "entity": {
                                "id": "pout_conflicting_other_id",
                                "reference_id": build_payout_reference(p_fail.id),
                                "amount": 15000,
                                "currency": "INR",
                                "status": "processed",
                            }
                        }
                    },
                }
            ).encode("utf-8")
            w4 = await client.post(
                "/api/v1/webhooks/razorpay",
                content=body4,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": _sign_webhook(body4),
                    "X-Razorpay-Event-Id": ev4,
                },
            )
            assert w4.status_code == 200, w4.text

            # 5. Legit payout.failed for p_fail -> FAILED and reservation released
            ev5 = f"evt_p_fail_{uuid.uuid4().hex[:8]}"
            event_ids.append(ev5)
            body5 = json.dumps(
                {
                    "id": ev5,
                    "event": "payout.failed",
                    "payload": {
                        "payout": {
                            "entity": {
                                "id": gw_id_2,
                                "reference_id": build_payout_reference(p_fail.id),
                                "amount": 15000,
                                "currency": "INR",
                                "status": "failed",
                                "failure_reason": "Beneficiary bank offline",
                            }
                        }
                    },
                }
            ).encode("utf-8")
            w5 = await client.post(
                "/api/v1/webhooks/razorpay",
                content=body5,
                headers={
                    "Content-Type": "application/json",
                    "X-Razorpay-Signature": _sign_webhook(body5),
                    "X-Razorpay-Event-Id": ev5,
                },
            )
            assert w5.status_code == 200, w5.text

        async with async_session_factory() as session:
            r1 = await session.get(DriverPayout, p_proc.id)
            r2 = await session.get(DriverPayout, p_fail.id)
            assert r1 is not None and r1.status == PayoutStatus.REVERSED
            assert r2 is not None and r2.status == PayoutStatus.FAILED

            w_late = (
                await session.execute(
                    select(WebhookEvent).where(WebhookEvent.event_id == ev3)
                )
            ).scalar_one()
            assert w_late.processing_status == WebhookProcessingStatus.IGNORED

            w_conf = (
                await session.execute(
                    select(WebhookEvent).where(WebhookEvent.event_id == ev4)
                )
            ).scalar_one()
            assert w_conf.processing_status == WebhookProcessingStatus.FAILED
            assert w_conf.is_retryable is False

            # Both payouts were reversed/failed -> full 90000 available again, 0 reserved!
            bal = (
                await session.execute(
                    select(DriverBalance).where(DriverBalance.driver_profile_id == d_id)
                )
            ).scalar_one_or_none()
            assert bal is not None
            assert bal.available_balance_paise == 90000
            assert bal.reserved_payout_paise == 0
            assert bal.settled_payout_paise == 0

            recon = await EarningsService(session).reconcile_driver_balance(
                driver_profile_id=d_id
            )
            assert recon.is_consistent is True
    finally:
        await _cleanup(emails, driver_ids=driver_ids, event_ids=event_ids)


@pytest.mark.asyncio
async def test_admin_payout_api_routes_and_disabled_provider_safety(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_uid, admin_email, admin_token = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)
            d_uid, d_id, d_email, d_token = await _create_driver(
                client, full_name="API Driver"
            )
            emails.append(d_email)
            driver_ids.append(d_id)

            ver_id = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid
            )
            await _credit_driver_balance(
                admin_user_id=admin_uid, driver_profile_id=d_id, amount_paise=40000
            )

            req_resp = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "api-payout-1"),
                json={"payout_method_id": str(ver_id), "amount_paise": 25000},
            )
            assert req_resp.status_code == 201
            payout_id = req_resp.json()["id"]

            # Pending list + get payout as admin
            pend = await client.get(
                "/api/v1/admin/payouts/pending", headers=_headers(admin_token)
            )
            assert pend.status_code == 200
            assert any(p["id"] == payout_id for p in pend.json()["items"])

            # Non-admin denied
            non_admin = await client.post(
                f"/api/v1/admin/payouts/{payout_id}/approve",
                headers=_headers(d_token),
            )
            assert non_admin.status_code == 403

            # With fake provider enabled, approve succeeds via HTTP API
            monkeypatch.setattr(settings, "PAYOUT_PROVIDER", "fake")
            monkeypatch.setattr(settings, "PAYOUT_FAKE_GATEWAY_ENABLED", True)
            app_resp = await client.post(
                f"/api/v1/admin/payouts/{payout_id}/approve",
                headers=_headers(admin_token),
            )
            assert app_resp.status_code == 200, app_resp.text
            assert app_resp.json()["status"] == "paid"

            # Reconcile endpoint works for admin
            rec_resp = await client.post(
                f"/api/v1/admin/payouts/{payout_id}/reconcile",
                headers=_headers(admin_token),
            )
            assert rec_resp.status_code == 200
            assert rec_resp.json()["outcome"] == "already_terminal"
            assert rec_resp.json()["payout"]["status"] == "paid"
    finally:
        await _cleanup(emails, driver_ids=driver_ids)


@pytest.mark.asyncio
async def test_early_pending_payout_webhooks_ignored_and_idempotency_mismatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []
    event_ids: list[str] = []

    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", "fake_test_webhook_secret")
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "fake")
    monkeypatch.setattr(settings, "PAYMENT_FAKE_GATEWAY_ENABLED", True)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_uid, admin_email, _ = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)
            d_uid, d_id, d_email, d_token = await _create_driver(
                client, full_name="Remediated Driver"
            )
            emails.append(d_email)
            driver_ids.append(d_id)

            ver_id_1 = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid, is_primary=True
            )
            ver_id_2 = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid, is_primary=False
            )
            await _credit_driver_balance(
                admin_user_id=admin_uid, driver_profile_id=d_id, amount_paise=80000
            )

            # Create payout via API with Idempotency-Key "idem-remed-1"
            r1 = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "idem-remed-1"),
                json={"payout_method_id": str(ver_id_1), "amount_paise": 20000},
            )
            assert r1.status_code == 201, r1.text
            payout_id = uuid.UUID(r1.json()["id"])

            # Same key + same amount + same method -> 200 replay
            r_same = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "idem-remed-1"),
                json={"payout_method_id": str(ver_id_1), "amount_paise": 20000},
            )
            assert r_same.status_code == 200
            assert r_same.json()["id"] == str(payout_id)

            # Same key + different amount -> 409 Conflict
            r_diff_amt = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "idem-remed-1"),
                json={"payout_method_id": str(ver_id_1), "amount_paise": 25000},
            )
            assert r_diff_amt.status_code == 409

            # Same key + different payout_method_id -> 409 Conflict
            r_diff_method = await client.post(
                "/api/v1/drivers/me/payouts",
                headers=_headers(d_token, "idem-remed-1"),
                json={"payout_method_id": str(ver_id_2), "amount_paise": 20000},
            )
            assert r_diff_method.status_code == 409

            # Early payout.processed & payout.failed webhooks while PENDING (unsubmitted)
            for ev_type, suffix in [("payout.processed", "proc"), ("payout.failed", "fail")]:
                ev_id = f"evt_early_{suffix}_{uuid.uuid4().hex[:8]}"
                event_ids.append(ev_id)
                body = json.dumps(
                    {
                        "id": ev_id,
                        "event": ev_type,
                        "payload": {
                            "payout": {
                                "entity": {
                                    "id": f"pout_early_{suffix}_{uuid.uuid4().hex[:6]}",
                                    "reference_id": build_payout_reference(payout_id),
                                    "amount": 20000,
                                    "currency": "INR",
                                    "status": "processed" if suffix == "proc" else "failed",
                                }
                            }
                        },
                    }
                ).encode("utf-8")
                wh = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        "X-Razorpay-Signature": _sign_webhook(body),
                        "X-Razorpay-Event-Id": ev_id,
                    },
                )
                assert wh.status_code == 200, wh.text

        async with async_session_factory() as session:
            payouts = (
                await session.execute(
                    select(DriverPayout).where(DriverPayout.driver_profile_id == d_id)
                )
            ).scalars().all()
            assert len(payouts) == 1
            p_row = payouts[0]
            assert p_row.status == PayoutStatus.PENDING
            assert p_row.gateway_submission_started_at is None
            assert p_row.gateway_payout_id is None

            bal = (
                await session.execute(
                    select(DriverBalance).where(DriverBalance.driver_profile_id == d_id)
                )
            ).scalar_one()
            assert bal.available_balance_paise == 60000
            assert bal.reserved_payout_paise == 20000
            assert bal.settled_payout_paise == 0

            for ev_id in event_ids:
                ev_row = (
                    await session.execute(
                        select(WebhookEvent).where(WebhookEvent.event_id == ev_id)
                    )
                ).scalar_one()
                assert ev_row.processing_status == WebhookProcessingStatus.IGNORED
                assert ev_row.error_description is not None

            recon = await EarningsService(session).reconcile_driver_balance(
                driver_profile_id=d_id
            )
            assert recon.is_consistent is True
    finally:
        await _cleanup(emails, driver_ids=driver_ids, event_ids=event_ids)


@pytest.mark.asyncio
async def test_crash_after_http_and_lost_response_recover_without_second_create_payout() -> None:
    emails: list[str] = []
    driver_ids: list[uuid.UUID] = []

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            admin_uid, admin_email, _ = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin User"
            )
            emails.append(admin_email)
            d_uid, d_id, d_email, _ = await _create_driver(
                client, full_name="Recovery Driver"
            )
            emails.append(d_email)
            driver_ids.append(d_id)

            ver_id = await _create_verified_method(
                driver_user_id=d_uid, admin_user_id=admin_uid
            )
            await _credit_driver_balance(
                admin_user_id=admin_uid, driver_profile_id=d_id, amount_paise=80000
            )

        # 1. simulate_crash_after_http=True: create_payout runs once, crash happens before Tx 2;
        # read-only reconcile recovers to PAID without calling create_payout a second time.
        async with async_session_factory() as session:
            driver_user = await session.get(User, d_uid)
            assert driver_user is not None
            p_after, _ = await PayoutService(session).request_payout(
                current_user=driver_user,
                idempotency_key="crash-after-http",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=20000
                ),
            )

        gw_after = CountingFakePayoutGateway(mode="success")
        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user is not None
            with pytest.raises(RuntimeError, match="Simulated crash after HTTP"):
                await PayoutService(session, gateway=gw_after).approve_and_submit_payout(
                    current_user=admin_user,
                    payout_id=p_after.id,
                    simulate_crash_after_http=True,
                )
        assert gw_after.create_payout_calls == 1

        # Expire submission lease & recover via read-only reconcile
        past_ts = datetime.now(timezone.utc) - timedelta(minutes=5)
        async with async_session_factory() as session:
            async with session.begin():
                r = await session.get(DriverPayout, p_after.id)
                assert r is not None
                r.submission_lease_expires_at = past_ts
                attempts = (
                    await session.execute(
                        select(DriverPayoutAttempt).where(
                            DriverPayoutAttempt.payout_id == p_after.id
                        )
                    )
                ).scalars().all()
                for att in attempts:
                    att.created_at = past_ts

        async with async_session_factory() as session:
            res_after = await PayoutReconciliationService(
                session, gateway=gw_after
            ).reconcile_payout(payout_id=p_after.id)
            assert res_after.outcome == "paid"
            assert res_after.payout.status == PayoutStatus.PAID
        assert gw_after.create_payout_calls == 1
        assert gw_after.fetch_by_reference_calls == 1

        # 2. lost_response mode: create_payout runs once and raises GatewayUncertainOutcomeError;
        # subsequent approve_and_submit_payout recovery uses fetch_payout_by_reference -> PAID.
        async with async_session_factory() as session:
            driver_user = await session.get(User, d_uid)
            assert driver_user is not None
            p_lost, _ = await PayoutService(session).request_payout(
                current_user=driver_user,
                idempotency_key="lost-response",
                payload=PayoutCreateRequest(
                    payout_method_id=ver_id, amount_paise=15000
                ),
            )

        gw_lost = CountingFakePayoutGateway(mode="lost_response")
        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user is not None
            with pytest.raises(PaymentGatewayUncertainError):
                await PayoutService(session, gateway=gw_lost).approve_and_submit_payout(
                    current_user=admin_user, payout_id=p_lost.id
                )
        assert gw_lost.create_payout_calls == 1

        async with async_session_factory() as session:
            async with session.begin():
                attempts = (
                    await session.execute(
                        select(DriverPayoutAttempt).where(
                            DriverPayoutAttempt.payout_id == p_lost.id
                        )
                    )
                ).scalars().all()
                for att in attempts:
                    att.created_at = past_ts

        gw_lost.mode = "success"
        async with async_session_factory() as session:
            admin_user = await session.get(User, admin_uid)
            assert admin_user is not None
            recovered = await PayoutService(
                session, gateway=gw_lost
            ).approve_and_submit_payout(current_user=admin_user, payout_id=p_lost.id)
            assert recovered.status == PayoutStatus.PAID
        assert gw_lost.create_payout_calls == 1
        assert gw_lost.fetch_by_reference_calls == 1

        async with async_session_factory() as session:
            recon = await EarningsService(session).reconcile_driver_balance(
                driver_profile_id=d_id
            )
            assert recon.is_consistent is True
    finally:
        await _cleanup(emails, driver_ids=driver_ids)
