"""
RideFlow — Milestone 14D.4 Focused Tests:
- Manual Bank-Batch Payout Provider (`ManualBankTransferPayoutGatewayAdapter`)
- Manual Batch Preparation (`POST /api/v1/admin/payouts/batches/prepare`)
- Manual Payout Settlement (`POST /api/v1/admin/payouts/{id}/settle-manual`)
- API-032: `GET /api/v1/admin/payouts`
- API-011: `GET /api/v1/admin/drivers/{driver_profile_id}/payout-methods`
- API-012: `GET /api/v1/admin/drivers/{driver_profile_id}/earnings` & `/ledger`
"""

from datetime import date, timedelta
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, text

import app.modules.auth.models  # noqa: F401
from app.core.config import Settings, settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.payments.models import (
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutAttempt,
    DriverPayoutMethod,
    FinancialAuditLog,
    PayoutProvider,
)
from app.modules.payments.payout_gateway import (
    ManualBankTransferPayoutGatewayAdapter,
    get_payout_gateway,
)
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import (
    Vehicle,
    VehicleType,
    VehicleVerificationStatus,
)


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _plate() -> str:
    return f"M14D4-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL14D4-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


async def _setup_user(
    *, prefix: str, role: str, make_admin: bool = False
) -> tuple[str, User]:
    email = _email(prefix)
    password = "Password123!"
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        reg = await client.post(
            "/api/v1/auth/register",
            json={
                "email": email,
                "phone_number": _phone(),
                "password": password,
                "full_name": f"User {prefix}",
                "role": UserRole.PASSENGER.value if make_admin else role,
            },
        )
        assert reg.status_code == 201, reg.text
        user_id = uuid.UUID(reg.json()["id"])
        if make_admin:
            async with async_session_factory() as session:
                async with session.begin():
                    u = await session.get(User, user_id)
                    assert u is not None
                    u.role = UserRole.ADMIN
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        assert login.status_code == 200, login.text
        async with async_session_factory() as session:
            u = await session.get(User, user_id)
            assert u is not None
        return login.json()["access_token"], u


async def _setup_driver(*, prefix: str) -> tuple[str, User, DriverProfile]:
    tok, user = await _setup_user(prefix=prefix, role="driver")
    async with async_session_factory() as session:
        async with session.begin():
            profile = DriverProfile(
                user_id=user.id,
                full_name=f"Driver {prefix}",
                phone_number=_phone(),
                license_number=_license(),
                license_state="CA",
                license_country="US",
                license_expiry_date=date.today() + timedelta(days=365),
                city="San Francisco",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=DriverAvailabilityStatus.ONLINE,
            )
            session.add(profile)
            await session.flush()
            vehicle = Vehicle(
                driver_profile_id=profile.id,
                make="Toyota",
                model="Camry",
                year=2023,
                color="Silver",
                registration_number=_plate(),
                vehicle_type=VehicleType.SEDAN,
                seating_capacity=4,
                is_primary=True,
                is_active=True,
                verification_status=VehicleVerificationStatus.VERIFIED,
            )
            session.add(vehicle)
    return tok, user, profile


async def _cleanup(
    *,
    user_ids: list[uuid.UUID] | None = None,
    driver_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if driver_ids:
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
                payout_ids_subq = select(DriverPayout.id).where(
                    DriverPayout.driver_profile_id.in_(driver_ids)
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
            if user_ids:
                await session.execute(
                    text(
                        "ALTER TABLE financial_audit_logs DISABLE TRIGGER trg_financial_audit_logs_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(FinancialAuditLog).where(
                            FinancialAuditLog.admin_user_id.in_(user_ids)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE financial_audit_logs ENABLE TRIGGER trg_financial_audit_logs_immutable"
                        )
                    )
            if driver_ids:
                await session.execute(
                    delete(DriverProfile).where(DriverProfile.id.in_(driver_ids))
                )
            if user_ids:
                await session.execute(delete(User).where(User.id.in_(user_ids)))


# ===========================================================================
# 1. Payout Gateway Resolution
# ===========================================================================
class TestPayoutGatewayResolution:
    def test_bank_transfer_gateway_resolves_and_disabled_or_unknown_reject(self) -> None:
        cfg_bank = Settings(_env_file=None, APP_ENV="testing", PAYOUT_PROVIDER="bank_transfer")
        gw = get_payout_gateway(cfg_bank)
        assert isinstance(gw, ManualBankTransferPayoutGatewayAdapter)
        assert gw.provider == PayoutProvider.BANK_TRANSFER

        cfg_disabled = Settings(_env_file=None, APP_ENV="testing", PAYOUT_PROVIDER="disabled")
        with pytest.raises(RuntimeError, match="disabled"):
            get_payout_gateway(cfg_disabled)

        # Future RazorpayX slot remains unimplemented until explicitly integrated
        cfg_dummy = Settings(_env_file=None, APP_ENV="testing", PAYOUT_PROVIDER="bank_transfer")
        object.__setattr__(cfg_dummy, "PAYOUT_PROVIDER", "razorpayx")
        with pytest.raises(NotImplementedError):
            get_payout_gateway(cfg_dummy)


# ===========================================================================
# 2. Manual Bank-Batch Payout Lifecycle & Driver Finance APIs
# ===========================================================================
class TestManualPayoutsAndDriverFinanceAPIs:
    @pytest.mark.asyncio
    async def test_manual_batch_settle_and_admin_driver_finance_endpoints(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d4_adm", role="passenger", make_admin=True
        )
        p_tok, pax = await _setup_user(prefix="m14d4_pax", role="passenger")
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d4_drv")

        monkeypatch.setattr(settings, "PAYOUT_PROVIDER", "bank_transfer")
        monkeypatch.setattr(settings, "PAYOUT_FAKE_GATEWAY_ENABLED", False)

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Credit driver balance via Admin adjustment (50,000 paise)
                adj = await client.post(
                    f"/api/v1/admin/drivers/{drv_p.id}/adjustments",
                    headers=_headers(adm_tok, "m14d4-adj-1"),
                    json={"amount_paise": 50000, "reason": "Driver onboarding incentive"},
                )
                assert adj.status_code == 201, adj.text

                # 2. Register and verify bank_account payout method (provider=bank_transfer)
                pm_res = await client.post(
                    "/api/v1/drivers/me/payout-methods",
                    headers=_headers(d_tok),
                    json={
                        "method_type": "bank_account",
                        "masked_account": "****4321",
                        "account_holder_name": "Driver M14D4",
                        "is_primary": True,
                    },
                )
                assert pm_res.status_code == 201, pm_res.text
                pm_id = pm_res.json()["id"]
                assert pm_res.json()["provider"] == "bank_transfer"
                assert "provider_fund_account_token" not in pm_res.json()

                ver_res = await client.post(
                    f"/api/v1/admin/payout-methods/{pm_id}/verify",
                    headers=_headers(adm_tok),
                    json={"status": "verified"},
                )
                assert ver_res.status_code == 200, ver_res.text

                # API-011: Admin reads masked payout methods; non-admin 403; unknown driver 404
                for bad_tok in (d_tok, p_tok):
                    assert (
                        await client.get(
                            f"/api/v1/admin/drivers/{drv_p.id}/payout-methods",
                            headers=_headers(bad_tok),
                        )
                    ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/admin/drivers/{uuid.uuid4()}/payout-methods",
                        headers=_headers(adm_tok),
                    )
                ).status_code == 404
                adm_pms = await client.get(
                    f"/api/v1/admin/drivers/{drv_p.id}/payout-methods",
                    headers=_headers(adm_tok),
                )
                assert adm_pms.status_code == 200, adm_pms.text
                assert len(adm_pms.json()) == 1
                assert adm_pms.json()[0]["masked_account"] == "****4321"
                assert "provider_fund_account_token" not in adm_pms.json()[0]

                # 3. Driver requests two payouts (20,000 + 15,000 paise); 25,000 second exceeds remaining 15,000 -> 409
                po1 = await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_tok, "m14d4-po-1"),
                    json={"payout_method_id": pm_id, "amount_paise": 20000},
                )
                assert po1.status_code == 201, po1.text
                po1_id = po1.json()["id"]
                assert po1.json()["provider"] == "bank_transfer"

                po2 = await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_tok, "m14d4-po-2"),
                    json={"payout_method_id": pm_id, "amount_paise": 15000},
                )
                assert po2.status_code == 201, po2.text
                po2_id = po2.json()["id"]

                po_over = await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_tok, "m14d4-po-over"),
                    json={"payout_method_id": pm_id, "amount_paise": 25000},
                )
                assert po_over.status_code == 409

                # 4. Prepare manual bank-transfer batch -> both move PENDING -> PROCESSING (never PAID)
                batch_res = await client.post(
                    "/api/v1/admin/payouts/batches/prepare",
                    headers=_headers(adm_tok, "m14d4-batch-001"),
                    json={"payout_ids": [po1_id, po2_id]},
                )
                assert batch_res.status_code == 200, batch_res.text
                batch_body = batch_res.json()
                assert batch_body["provider"] == "bank_transfer"
                assert batch_body["payout_count"] == 2
                assert batch_body["total_amount_paise"] == 35000
                assert all(item["status"] == "processing" for item in batch_body["items"])
                assert all(
                    (item["gateway_payout_id"] or "").startswith("mbatch_")
                    for item in batch_body["items"]
                )

                # Reconcile while processing stays "processing" cleanly
                rec_proc = await client.post(
                    f"/api/v1/admin/payouts/{po1_id}/reconcile",
                    headers=_headers(adm_tok),
                )
                assert rec_proc.status_code == 200
                assert rec_proc.json()["outcome"] == "processing"

                # 5. Manual settlement validation & happy path (po1 -> PAID, po2 -> FAILED)
                # Missing bank_reference for paid -> 422; short reason -> 422; non-admin -> 403
                assert (
                    await client.post(
                        f"/api/v1/admin/payouts/{po1_id}/settle-manual",
                        headers=_headers(d_tok, "m14d4-settle-403"),
                        json={
                            "outcome": "paid",
                            "bank_reference": "UTR-9999",
                            "reason": "Unauthorized settle attempt",
                        },
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/admin/payouts/{po1_id}/settle-manual",
                        headers=_headers(adm_tok, "m14d4-settle-422-ref"),
                        json={
                            "outcome": "paid",
                            "reason": "Valid reason without bank reference",
                        },
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        f"/api/v1/admin/payouts/{po1_id}/settle-manual",
                        headers=_headers(adm_tok, "m14d4-settle-422-rsn"),
                        json={
                            "outcome": "paid",
                            "bank_reference": "UTR-1234",
                            "reason": "short",
                        },
                    )
                ).status_code == 422

                settle1_payload = {
                    "outcome": "paid",
                    "bank_reference": "UTR-2026-M14D4-001",
                    "reason": "Settled via NEFT batch transfer #2026-01",
                }
                s1 = await client.post(
                    f"/api/v1/admin/payouts/{po1_id}/settle-manual",
                    headers=_headers(adm_tok, "m14d4-settle-1"),
                    json=settle1_payload,
                )
                assert s1.status_code == 200, s1.text
                assert s1.json()["status"] == "paid"
                assert s1.json()["gateway_payout_id"] == "UTR-2026-M14D4-001"

                # Idempotent replay succeeds without double-settling; mismatched key -> 409
                s1_rep = await client.post(
                    f"/api/v1/admin/payouts/{po1_id}/settle-manual",
                    headers=_headers(adm_tok, "m14d4-settle-1"),
                    json=settle1_payload,
                )
                assert s1_rep.status_code == 200
                s1_conflict = await client.post(
                    f"/api/v1/admin/payouts/{po1_id}/settle-manual",
                    headers=_headers(adm_tok, "m14d4-settle-1"),
                    json={
                        "outcome": "paid",
                        "bank_reference": "UTR-OTHER",
                        "reason": "Settled via NEFT batch transfer #2026-01",
                    },
                )
                assert s1_conflict.status_code == 409

                # Settle po2 as failed -> releases reserved balance back to driver
                s2 = await client.post(
                    f"/api/v1/admin/payouts/{po2_id}/settle-manual",
                    headers=_headers(adm_tok, "m14d4-settle-2"),
                    json={
                        "outcome": "failed",
                        "reason": "Beneficiary IFSC rejected by partner bank",
                    },
                )
                assert s2.status_code == 200, s2.text
                assert s2.json()["status"] == "failed"

                # 6. API-032: Admin historical payout list with filters & pagination
                assert (
                    await client.get(
                        "/api/v1/admin/payouts", headers=_headers(d_tok)
                    )
                ).status_code == 403
                all_po = await client.get(
                    "/api/v1/admin/payouts",
                    headers=_headers(adm_tok),
                    params={"driver_profile_id": str(drv_p.id), "provider": "bank_transfer"},
                )
                assert all_po.status_code == 200, all_po.text
                assert all_po.json()["total"] == 2

                paid_only = await client.get(
                    "/api/v1/admin/payouts",
                    headers=_headers(adm_tok),
                    params={"driver_profile_id": str(drv_p.id), "status": "paid"},
                )
                assert paid_only.status_code == 200
                assert paid_only.json()["total"] == 1
                assert paid_only.json()["items"][0]["id"] == po1_id

                # 7. API-012: Admin driver earnings & paginated ledger
                assert (
                    await client.get(
                        f"/api/v1/admin/drivers/{drv_p.id}/earnings",
                        headers=_headers(d_tok),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/admin/drivers/{uuid.uuid4()}/earnings",
                        headers=_headers(adm_tok),
                    )
                ).status_code == 404

                earn = await client.get(
                    f"/api/v1/admin/drivers/{drv_p.id}/earnings",
                    headers=_headers(adm_tok),
                )
                assert earn.status_code == 200, earn.text
                # 50,000 credited - 20,000 paid - 15,000 reserved + 15,000 released = 30,000 available
                assert earn.json()["available_balance_paise"] == 30000
                assert earn.json()["reserved_payout_paise"] == 0
                assert earn.json()["settled_payout_paise"] == 20000

                led = await client.get(
                    f"/api/v1/admin/drivers/{drv_p.id}/ledger",
                    headers=_headers(adm_tok),
                    params={"limit": 2, "offset": 0},
                )
                assert led.status_code == 200, led.text
                # 1 adjustment + 2 reserve debits + 1 release credit = 4 entries
                assert led.json()["total"] == 4
                assert len(led.json()["items"]) == 2

            # 8. Confirm audit logs recorded for batch prep and manual settlements
            async with async_session_factory() as s:
                actions = list(
                    (
                        await s.execute(
                            select(FinancialAuditLog.action).where(
                                FinancialAuditLog.admin_user_id == admin.id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert "prepare_manual_payout_batch" in actions
                assert actions.count("settle_manual_payout") == 2
        finally:
            await _cleanup(user_ids=[admin.id, pax.id, drv_u.id], driver_ids=[drv_p.id])
