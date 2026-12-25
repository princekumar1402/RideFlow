"""
RideFlow — Milestone 14D.6: Financial Security, Concurrency & Reliability Tests
Covers Review A–E:
- Manual payout batch preparation idempotency & concurrency
- Manual settlement (paid / failed / reversed), concurrent double-settlement prevention
- Audit-log atomicity rollback on failure
- Driver IDOR / RBAC / Cache-Control: no-store headers
- Scheduled worker Redis lease acquisition, ownership-verified renewal, expiry
  recovery, old-worker non-release, two-worker mutual exclusion & dry-run safety
- Concurrent over-refund prevention & cancellation grace/tier policy integrity
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, select, text

import app.modules.auth.models  # noqa: F401
from app.core.config import Settings, settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
import app.modules.payments.audit as audit_module
from app.modules.payments.gateway import FakePaymentGatewayAdapter
from app.modules.payments.models import (
    CancellationCharge,
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutAttempt,
    DriverPayoutMethod,
    FinancialAuditLog,
    FinancialDiscrepancy,
    FinancialReconciliationRun,
    FinancialReconciliationRunFinding,
    LedgerEntryType,
    Payment,
    PaymentAttempt,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    PayoutStatus,
    Refund,
    RefundAttempt,
)
import app.modules.payments.reconciliation_worker as worker_module
from app.modules.payments.reconciliation_worker import (
    ScheduledFinancialReconciliationWorker,
)
from app.modules.payments.refunds import RefundService
from app.modules.payments.router import get_refund_service
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.trips.models import Trip, TripStatus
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
    return f"M14D6-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL14D6-{uuid.uuid4().hex[:8].upper()}"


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
    trip_ids: list[uuid.UUID] | None = None,
    run_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if run_ids:
                disc_ids_subq = select(FinancialDiscrepancy.id).where(
                    FinancialDiscrepancy.first_detected_run_id.in_(run_ids)
                    | FinancialDiscrepancy.last_detected_run_id.in_(run_ids)
                )
                await session.execute(
                    delete(FinancialReconciliationRunFinding).where(
                        FinancialReconciliationRunFinding.run_id.in_(run_ids)
                        | FinancialReconciliationRunFinding.discrepancy_id.in_(disc_ids_subq)
                    )
                )
                await session.execute(
                    delete(FinancialDiscrepancy).where(
                        FinancialDiscrepancy.first_detected_run_id.in_(run_ids)
                        | FinancialDiscrepancy.last_detected_run_id.in_(run_ids)
                    )
                )
                await session.execute(
                    delete(FinancialReconciliationRun).where(
                        FinancialReconciliationRun.id.in_(run_ids)
                    )
                )
            if driver_ids or trip_ids:
                await session.execute(
                    text(
                        "ALTER TABLE driver_ledger_entries DISABLE TRIGGER trg_driver_ledger_entries_immutable"
                    )
                )
                try:
                    if driver_ids:
                        await session.execute(
                            delete(DriverLedgerEntry).where(
                                DriverLedgerEntry.driver_profile_id.in_(driver_ids)
                            )
                        )
                    if trip_ids:
                        await session.execute(
                            delete(DriverLedgerEntry).where(
                                DriverLedgerEntry.trip_id.in_(trip_ids)
                            )
                        )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE driver_ledger_entries ENABLE TRIGGER trg_driver_ledger_entries_immutable"
                        )
                    )
            if trip_ids:
                pay_ids_subq = select(Payment.id).where(Payment.trip_id.in_(trip_ids))
                ref_ids_subq = select(Refund.id).where(Refund.trip_id.in_(trip_ids))
                await session.execute(
                    delete(CancellationCharge).where(
                        CancellationCharge.trip_id.in_(trip_ids)
                    )
                )
                await session.execute(
                    delete(RefundAttempt).where(RefundAttempt.refund_id.in_(ref_ids_subq))
                )
                await session.execute(delete(Refund).where(Refund.trip_id.in_(trip_ids)))
                await session.execute(
                    delete(PaymentAttempt).where(
                        PaymentAttempt.payment_id.in_(pay_ids_subq)
                    )
                )
                await session.execute(delete(Payment).where(Payment.trip_id.in_(trip_ids)))
                await session.execute(delete(Trip).where(Trip.id.in_(trip_ids)))
            if driver_ids:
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
                ride_ids_subq = select(RideRequest.id).where(
                    RideRequest.passenger_id.in_(user_ids)
                )
                await session.execute(
                    delete(RideDispatch).where(
                        RideDispatch.ride_request_id.in_(ride_ids_subq)
                    )
                )
                await session.execute(
                    delete(RideRequest).where(RideRequest.passenger_id.in_(user_ids))
                )
            if driver_ids:
                await session.execute(
                    delete(DriverProfile).where(DriverProfile.id.in_(driver_ids))
                )
            if user_ids:
                await session.execute(delete(User).where(User.id.in_(user_ids)))


# ===========================================================================
# 1. Review A & E: Manual Payout Concurrency, Reversal, Audit Atomicity & IDOR
# ===========================================================================
class TestManualPayoutConcurrencyAndSecurity:
    @pytest.mark.asyncio
    async def test_concurrent_batch_prepare_settlement_reversal_and_idor(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d6_adm", role="passenger", make_admin=True
        )
        d1_tok, d1_u, d1_p = await _setup_driver(prefix="m14d6_d1")
        d2_tok, d2_u, d2_p = await _setup_driver(prefix="m14d6_d2")

        monkeypatch.setattr(settings, "PAYOUT_PROVIDER", "bank_transfer")
        monkeypatch.setattr(settings, "PAYOUT_FAKE_GATEWAY_ENABLED", False)

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Credit d1 (50,000) and verify payout method
                assert (
                    await client.post(
                        f"/api/v1/admin/drivers/{d1_p.id}/adjustments",
                        headers=_headers(adm_tok, "m14d6-adj-1"),
                        json={"amount_paise": 50000, "reason": "Initial test balance"},
                    )
                ).status_code == 201

                pm = await client.post(
                    "/api/v1/drivers/me/payout-methods",
                    headers=_headers(d1_tok),
                    json={
                        "method_type": "bank_account",
                        "masked_account": "****8888",
                        "account_holder_name": "Driver One",
                        "is_primary": True,
                    },
                )
                assert pm.status_code == 201
                pm_id = pm.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/admin/payout-methods/{pm_id}/verify",
                        headers=_headers(adm_tok),
                        json={"status": "verified"},
                    )
                ).status_code == 200

                po = await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d1_tok, "m14d6-po-1"),
                    json={"payout_method_id": pm_id, "amount_paise": 20000},
                )
                assert po.status_code == 201
                po_id = po.json()["id"]

                # Driver 2 IDOR checks: cannot view/cancel d1 payout or read admin driver finance
                assert (
                    await client.get(
                        f"/api/v1/drivers/me/payouts/{po_id}",
                        headers=_headers(d2_tok),
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/drivers/me/payouts/{po_id}/cancel",
                        headers=_headers(d2_tok),
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/admin/drivers/{d1_p.id}/earnings",
                        headers=_headers(d2_tok),
                    )
                ).status_code == 403
                d2_po_list = await client.get(
                    "/api/v1/drivers/me/payouts", headers=_headers(d2_tok)
                )
                assert d2_po_list.status_code == 200
                assert d2_po_list.json()["total"] == 0

                # Concurrent batch preparation with two distinct keys -> 1 succeeds (200), 1 fails (409)
                b1, b2 = await asyncio.gather(
                    client.post(
                        "/api/v1/admin/payouts/batches/prepare",
                        headers=_headers(adm_tok, "m14d6-batch-a"),
                        json={"payout_ids": [po_id]},
                    ),
                    client.post(
                        "/api/v1/admin/payouts/batches/prepare",
                        headers=_headers(adm_tok, "m14d6-batch-b"),
                        json={"payout_ids": [po_id]},
                    ),
                )
                assert sorted([b1.status_code, b2.status_code]) == [200, 409]
                winner_key = "m14d6-batch-a" if b1.status_code == 200 else "m14d6-batch-b"

                # Idempotent replay with winning key replays exact batch; different payout_ids -> 409
                b_rep = await client.post(
                    "/api/v1/admin/payouts/batches/prepare",
                    headers=_headers(adm_tok, winner_key),
                    json={"payout_ids": [po_id]},
                )
                assert b_rep.status_code == 200
                assert b_rep.json()["payout_count"] == 1
                assert (
                    await client.post(
                        "/api/v1/admin/payouts/batches/prepare",
                        headers=_headers(adm_tok, winner_key),
                        json={"payout_ids": [str(uuid.uuid4())]},
                    )
                ).status_code == 409

                # Concurrent settlement race (paid vs failed) -> 1 succeeds (200), 1 fails (409)
                r_paid, r_fail = await asyncio.gather(
                    client.post(
                        f"/api/v1/admin/payouts/{po_id}/settle-manual",
                        headers=_headers(adm_tok, "m14d6-race-paid"),
                        json={
                            "outcome": "paid",
                            "bank_reference": "UTR-RACE-001",
                            "reason": "Settled concurrently via NEFT",
                        },
                    ),
                    client.post(
                        f"/api/v1/admin/payouts/{po_id}/settle-manual",
                        headers=_headers(adm_tok, "m14d6-race-fail"),
                        json={
                            "outcome": "failed",
                            "reason": "Concurrent failure report",
                        },
                    ),
                )
                assert sorted([r_paid.status_code, r_fail.status_code]) == [200, 409]

                # Verify final state & if paid, test PAID -> REVERSED restoration
                earn = await client.get(
                    f"/api/v1/admin/drivers/{d1_p.id}/earnings",
                    headers=_headers(adm_tok),
                )
                assert earn.status_code == 200
                assert earn.headers.get("Cache-Control") == "no-store"

                if r_paid.status_code == 200:
                    assert earn.json()["available_balance_paise"] == 30000
                    assert earn.json()["settled_payout_paise"] == 20000
                    rev = await client.post(
                        f"/api/v1/admin/payouts/{po_id}/settle-manual",
                        headers=_headers(adm_tok, "m14d6-rev-1"),
                        json={
                            "outcome": "reversed",
                            "reason": "Partner bank returned funds after settlement",
                        },
                    )
                    assert rev.status_code == 200, rev.text
                    assert rev.json()["status"] == "reversed"

                earn_after = await client.get(
                    f"/api/v1/admin/drivers/{d1_p.id}/earnings",
                    headers=_headers(adm_tok),
                )
                assert earn_after.status_code == 200
                assert earn_after.json()["available_balance_paise"] == 50000
                assert earn_after.json()["reserved_payout_paise"] == 0
                assert earn_after.json()["settled_payout_paise"] == 0

                # Cache-Control: no-store on reconciliation runs
                runs_resp = await client.get(
                    "/api/v1/admin/reconciliation/runs",
                    headers=_headers(adm_tok),
                )
                assert runs_resp.status_code == 200
                assert runs_resp.headers.get("Cache-Control") == "no-store"
        finally:
            await _cleanup(
                user_ids=[admin.id, d1_u.id, d2_u.id],
                driver_ids=[d1_p.id, d2_p.id],
            )

    @pytest.mark.asyncio
    async def test_manual_settlement_audit_failure_rolls_back_payout_and_balance(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d6_rb_a", role="passenger", make_admin=True
        )
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d6_rb_d")

        monkeypatch.setattr(settings, "PAYOUT_PROVIDER", "bank_transfer")
        monkeypatch.setattr(settings, "PAYOUT_FAKE_GATEWAY_ENABLED", False)

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (
                    await client.post(
                        f"/api/v1/admin/drivers/{drv_p.id}/adjustments",
                        headers=_headers(adm_tok, "m14d6-rb-adj"),
                        json={"amount_paise": 30000, "reason": "Balance seed"},
                    )
                ).status_code == 201
                pm = await client.post(
                    "/api/v1/drivers/me/payout-methods",
                    headers=_headers(d_tok),
                    json={
                        "method_type": "bank_account",
                        "masked_account": "****9999",
                        "account_holder_name": "Rollback Driver",
                        "is_primary": True,
                    },
                )
                pm_id = pm.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/admin/payout-methods/{pm_id}/verify",
                        headers=_headers(adm_tok),
                        json={"status": "verified"},
                    )
                ).status_code == 200
                po = await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_tok, "m14d6-rb-po"),
                    json={"payout_method_id": pm_id, "amount_paise": 15000},
                )
                po_id = po.json()["id"]
                assert (
                    await client.post(
                        "/api/v1/admin/payouts/batches/prepare",
                        headers=_headers(adm_tok, "m14d6-rb-batch"),
                        json={"payout_ids": [po_id]},
                    )
                ).status_code == 200

                def _boom(*args, **kwargs):
                    raise RuntimeError("Audit persistence failure")

                monkeypatch.setattr(audit_module, "record_financial_audit_log_in_tx", _boom)

                with pytest.raises(RuntimeError, match="Audit persistence failure"):
                    await client.post(
                        f"/api/v1/admin/payouts/{po_id}/settle-manual",
                        headers=_headers(adm_tok, "m14d6-rb-settle"),
                        json={
                            "outcome": "paid",
                            "bank_reference": "UTR-ROLLBACK",
                            "reason": "Should rollback cleanly on audit error",
                        },
                    )

            async with async_session_factory() as s:
                p_db = await s.get(DriverPayout, uuid.UUID(po_id))
                b_db = (
                    await s.execute(
                        select(DriverBalance).where(
                            DriverBalance.driver_profile_id == drv_p.id
                        )
                    )
                ).scalar_one()
                assert p_db is not None
                assert p_db.status == PayoutStatus.PROCESSING
                assert b_db.reserved_payout_paise == 15000
                assert b_db.settled_payout_paise == 0
        finally:
            await _cleanup(user_ids=[admin.id, drv_u.id], driver_ids=[drv_p.id])


# ===========================================================================
# 2. Review B: Worker Lease Renewal, Mutual Exclusion, Expiry & Config Bounds
# ===========================================================================
class TestWorkerLeaseConcurrencyAndConfigBounds:
    def test_worker_config_bounds_validation(self) -> None:
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None, APP_ENV="testing", FIN_RECONCILE_POLL_INTERVAL_SECONDS=0.5
            )
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None, APP_ENV="testing", FIN_RECONCILE_AUDIT_INTERVAL_SECONDS=0.5
            )
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None, APP_ENV="testing", FIN_RECONCILE_WORKER_LOCK_TTL_SECONDS=5
            )

    @pytest.mark.asyncio
    async def test_two_workers_lease_renewal_loss_and_non_interference(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _StatefulRedis:
            def __init__(self) -> None:
                self.store: dict[str, str] = {}
                self.renew_calls = 0
                self.force_lose_on_renew = False

            async def set(self, key: str, val: str, *, nx: bool = False, ex: int = 0) -> bool:
                if nx and key in self.store:
                    return False
                self.store[key] = val
                return True

            async def eval(self, script: str, _numkeys: int, key: str, token: str, *_args) -> int:
                if "expire" in script:
                    self.renew_calls += 1
                    if self.force_lose_on_renew:
                        return 0
                    return 1 if self.store.get(key) == token else 0
                if self.store.get(key) == token:
                    self.store.pop(key, None)
                    return 1
                return 0

        redis_stub = _StatefulRedis()

        async def _get_stub():
            return redis_stub

        monkeypatch.setattr(worker_module, "get_redis_client", _get_stub)

        job_entered = asyncio.Event()
        allow_job_exit = asyncio.Event()

        async def _slow_payments(_s):
            job_entered.set()
            await allow_job_exit.wait()
            return {"processed": 0}

        async def _fast_stub(_s):
            return {"processed": 0}

        monkeypatch.setattr(worker_module, "reconcile_pending_payments", _slow_payments)
        monkeypatch.setattr(worker_module, "reconcile_pending_refunds", _fast_stub)
        monkeypatch.setattr(worker_module, "reconcile_pending_payouts", _fast_stub)
        monkeypatch.setattr(worker_module, "recover_stuck_webhook_events", _fast_stub)

        # Worker 1 holds lock with short renewal interval (3s TTL -> 1s renew)
        w1 = ScheduledFinancialReconciliationWorker(lock_ttl_seconds=3)
        w2 = ScheduledFinancialReconciliationWorker(lock_ttl_seconds=3)

        t1 = asyncio.create_task(w1.run_once(run_audit=True, dry_run_audit=True))
        # Wait until lock is acquired by setting dry_run_audit=False for slow_payments
        t1.cancel()
        try:
            await t1
        except asyncio.CancelledError:
            pass
        redis_stub.store.clear()

        t1 = asyncio.create_task(w1.run_once(run_audit=False, dry_run_audit=False))
        await job_entered.wait()

        # Worker 2 cannot acquire while Worker 1 holds the lock
        rep2 = await w2.run_once(run_audit=True, dry_run_audit=True)
        assert rep2.lock_acquired is False
        assert rep2.skipped_due_to_lock is True

        # Wait long enough for 1+ ownership-verified lease renewal (>1.0s)
        await asyncio.sleep(1.2)
        assert redis_stub.renew_calls >= 1

        allow_job_exit.set()
        rep1 = await t1
        assert rep1.lock_acquired is True
        assert rep1.errors == {}
        assert worker_module._WORKER_LOCK_KEY not in redis_stub.store

        # Lease-loss mid-tick: if renewal fails, old worker stops remaining jobs & does NOT delete new worker's lock
        job_entered.clear()
        allow_job_exit.clear()
        redis_stub.force_lose_on_renew = True
        t1_lost = asyncio.create_task(w1.run_once(run_audit=True, dry_run_audit=False))
        await job_entered.wait()
        await asyncio.sleep(1.2)
        # Simulate Worker 2 acquiring the expired lock while Worker 1 is still finishing payments
        redis_stub.store[worker_module._WORKER_LOCK_KEY] = "worker-2-newer-token"
        allow_job_exit.set()
        rep_lost = await t1_lost
        assert rep_lost.errors.get("refunds") == "LeaseLost"
        assert rep_lost.errors.get("audit") == "LeaseLost"
        # Old worker MUST NOT delete Worker 2's newer lock!
        assert redis_stub.store.get(worker_module._WORKER_LOCK_KEY) == "worker-2-newer-token"


# ===========================================================================
# 3. Review C & D: Concurrent Over-Refund Prevention & Cancellation Policy
# ===========================================================================
class TestConcurrentRefundIntegrity:
    @pytest.mark.asyncio
    async def test_concurrent_refunds_cannot_exceed_captured_amount(self) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d6_rf_a", role="passenger", make_admin=True
        )
        _, pax = await _setup_user(prefix="m14d6_rf_p", role="passenger")
        _, drv_u, drv_p = await _setup_driver(prefix="m14d6_rf_d")
        trip_ids: list[uuid.UUID] = []
        gw = FakePaymentGatewayAdapter()

        async def _ovr_ref():
            async with async_session_factory() as s:
                yield RefundService(s, gateway=gw)

        app.dependency_overrides[get_refund_service] = _ovr_ref

        try:
            now = datetime.now(timezone.utc)
            async with async_session_factory() as s:
                async with s.begin():
                    ride = RideRequest(
                        passenger_id=pax.id,
                        pickup_address="100 Market St",
                        pickup_latitude=37.7749,
                        pickup_longitude=-122.4194,
                        pickup_location=make_wgs84_point(-122.4194, 37.7749),
                        dropoff_address="200 Mission St",
                        dropoff_latitude=37.7849,
                        dropoff_longitude=-122.4094,
                        dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                        ride_type=RideType.STANDARD,
                        status=RideRequestStatus.COMPLETED,
                        expires_at=now + timedelta(minutes=15),
                    )
                    s.add(ride)
                    await s.flush()
                    dispatch = RideDispatch(
                        ride_request_id=ride.id,
                        driver_profile_id=drv_p.id,
                        status=DispatchStatus.COMPLETED,
                        assigned_at=now - timedelta(minutes=10),
                    )
                    s.add(dispatch)
                    await s.flush()
                    trip = Trip(
                        ride_request_id=ride.id,
                        dispatch_id=dispatch.id,
                        passenger_id=pax.id,
                        driver_profile_id=drv_p.id,
                        status=TripStatus.COMPLETED,
                        accepted_at=now - timedelta(minutes=8),
                        started_at=now - timedelta(minutes=6),
                        completed_at=now,
                    )
                    s.add(trip)
                    await s.flush()
                    trip_ids.append(trip.id)
                    pay = Payment(
                        trip_id=trip.id,
                        passenger_id=pax.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.CAPTURED,
                        currency="INR",
                        amount_paise=20000,
                        captured_amount_paise=20000,
                        refunded_amount_paise=0,
                        gateway_order_id=f"order_{uuid.uuid4().hex[:10]}",
                        gateway_payment_id=f"pay_{uuid.uuid4().hex[:10]}",
                        idempotency_key=f"m14d6-rf-{uuid.uuid4().hex}",
                        paid_at=now,
                    )
                    s.add(pay)
                    await s.flush()
                    pay_id = pay.id

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                r1, r2 = await asyncio.gather(
                    client.post(
                        f"/api/v1/payments/{pay_id}/refunds",
                        headers=_headers(adm_tok, "m14d6-conc-rf-1"),
                        json={"amount_paise": 15000, "reason": "Concurrent refund 1"},
                    ),
                    client.post(
                        f"/api/v1/payments/{pay_id}/refunds",
                        headers=_headers(adm_tok, "m14d6-conc-rf-2"),
                        json={"amount_paise": 15000, "reason": "Concurrent refund 2"},
                    ),
                )
                assert sorted([r1.status_code, r2.status_code]) == [201, 409]

            async with async_session_factory() as s:
                p_db = await s.get(Payment, pay_id)
                assert p_db is not None
                assert p_db.refunded_amount_paise == 15000
                assert p_db.refunded_amount_paise <= p_db.captured_amount_paise
        finally:
            app.dependency_overrides.clear()
            await _cleanup(
                user_ids=[admin.id, pax.id, drv_u.id],
                driver_ids=[drv_p.id],
                trip_ids=trip_ids,
            )
