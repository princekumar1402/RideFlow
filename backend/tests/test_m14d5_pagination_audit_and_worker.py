"""
RideFlow — Milestone 14D.5 Focused Tests:
- FIN-006: Coordinated PaginatedResponse[T] envelope across all 7 financial list endpoints
- API-045: created_from / created_to UTC date filters & 422 validation on audit logs
- FIN-007: ScheduledFinancialReconciliationWorker execution, Redis lock concurrency,
  sub-job error isolation, and dry-run/disabled safety
"""

from datetime import date, datetime, timedelta, timezone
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
    FinancialDiscrepancy,
    FinancialReconciliationRun,
    FinancialReconciliationRunFinding,
    Payment,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    ReconciliationRunType,
    Refund,
    RefundStatus,
)
import app.modules.payments.reconciliation_worker as worker_module
from app.modules.payments.reconciliation_worker import (
    ScheduledFinancialReconciliationWorker,
    run_worker_loop,
)
from app.modules.dispatch.models import DispatchStatus, RideDispatch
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
    return f"M14D5-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL14D5-{uuid.uuid4().hex[:8].upper()}"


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
                await session.execute(delete(Refund).where(Refund.trip_id.in_(trip_ids)))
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
# 1. FIN-006 & API-045: 7 Pagination Envelopes + Audit Date Filters
# ===========================================================================
class TestPaginationCutoverAndAuditDateFilters:
    @pytest.mark.asyncio
    async def test_all_7_endpoints_return_paginated_envelope_and_audit_date_filters(
        self,
    ) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d5_adm", role="passenger", make_admin=True
        )
        p_tok, pax = await _setup_user(prefix="m14d5_pax", role="passenger")
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d5_drv")
        trip_ids: list[uuid.UUID] = []
        run_ids: list[uuid.UUID] = []

        try:
            now = datetime.now(timezone.utc)
            async with async_session_factory() as s:
                async with s.begin():
                    ride = RideRequest(
                        passenger_id=pax.id,
                        pickup_address="100 Main St",
                        pickup_latitude=37.7749,
                        pickup_longitude=-122.4194,
                        pickup_location=make_wgs84_point(-122.4194, 37.7749),
                        dropoff_address="200 Market St",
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

                    payment = Payment(
                        trip_id=trip.id,
                        passenger_id=pax.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.CAPTURED,
                        currency="INR",
                        amount_paise=30000,
                        captured_amount_paise=30000,
                        refunded_amount_paise=10000,
                        idempotency_key=f"m14d5-pay-{uuid.uuid4().hex}",
                        paid_at=now,
                    )
                    s.add(payment)
                    await s.flush()

                    # 2 refunds on payment
                    for idx in range(2):
                        s.add(
                            Refund(
                                payment_id=payment.id,
                                trip_id=trip.id,
                                passenger_id=pax.id,
                                initiated_by_user_id=admin.id,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.FAKE,
                                status=RefundStatus.SUCCEEDED,
                                amount_paise=5000,
                                currency="INR",
                                reason=f"Refund #{idx + 1}",
                                idempotency_key=f"m14d5-ref-{idx}-{uuid.uuid4().hex}",
                                processed_at=now,
                            )
                        )

                    # 2 audit logs with distinct UTC timestamps
                    s.add(
                        FinancialAuditLog(
                            admin_user_id=admin.id,
                            action="admin_adjust_balance",
                            entity_type="driver_balance",
                            entity_id=str(drv_p.id),
                            idempotency_key=f"m14d5-aud-old-{uuid.uuid4().hex}",
                            reason="Historical audit entry",
                            before_state={"a": 1},
                            after_state={"a": 2},
                            created_at=now - timedelta(days=3),
                        )
                    )
                    s.add(
                        FinancialAuditLog(
                            admin_user_id=admin.id,
                            action="approve_payout",
                            entity_type="driver_payout",
                            entity_id=str(uuid.uuid4()),
                            idempotency_key=f"m14d5-aud-new-{uuid.uuid4().hex}",
                            reason="Recent audit entry",
                            before_state={"b": 1},
                            after_state={"b": 2},
                            created_at=now - timedelta(minutes=5),
                        )
                    )

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Seed 2 ledger adjustments + 1 verified payout method + 2 pending payouts
                for i in range(2):
                    assert (
                        await client.post(
                            f"/api/v1/admin/drivers/{drv_p.id}/adjustments",
                            headers=_headers(adm_tok, f"m14d5-adj-{i}"),
                            json={"amount_paise": 25000, "reason": f"Credit #{i}"},
                        )
                    ).status_code == 201

                pm = await client.post(
                    "/api/v1/drivers/me/payout-methods",
                    headers=_headers(d_tok),
                    json={
                        "method_type": "upi",
                        "masked_account": "m14d5@upi",
                        "account_holder_name": "Driver M14D5",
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

                for i in range(2):
                    assert (
                        await client.post(
                            "/api/v1/drivers/me/payouts",
                            headers=_headers(d_tok, f"m14d5-po-{i}"),
                            json={"payout_method_id": pm_id, "amount_paise": 12000},
                        )
                    ).status_code == 201

                # Seed 1 persisted reconciliation run
                run_res = await client.post(
                    "/api/v1/admin/reconciliation/runs",
                    headers=_headers(adm_tok),
                    json={"dry_run": False, "lookback_hours": 1, "batch_size": 20},
                )
                assert run_res.status_code == 201
                run_ids.append(uuid.UUID(run_res.json()["run_id"]))

                # Verify all 7 endpoints return {items, total, limit, offset}
                checks = [
                    (f"/api/v1/payments/{payment.id}/refunds?limit=1&offset=0", p_tok, 2, 1),
                    ("/api/v1/drivers/me/earnings/ledger?limit=2&offset=0", d_tok, 4, 2),
                    ("/api/v1/drivers/me/payouts?limit=1&offset=1", d_tok, 2, 1),
                    ("/api/v1/admin/payouts/pending?limit=1&offset=0", adm_tok, None, 1),
                    ("/api/v1/admin/reconciliation/runs?limit=1&offset=0", adm_tok, None, 1),
                    ("/api/v1/admin/reconciliation/discrepancies?limit=5&offset=0", adm_tok, None, None),
                    (f"/api/v1/admin/reconciliation/audit-logs?admin_user_id={admin.id}&limit=2&offset=0", adm_tok, 6, 2),
                ]
                for url, tok, expected_total, expected_len in checks:
                    resp = await client.get(url, headers=_headers(tok))
                    assert resp.status_code == 200, f"{url}: {resp.text}"
                    body = resp.json()
                    assert set(body.keys()) == {"items", "total", "limit", "offset"}
                    if expected_total is not None:
                        assert body["total"] == expected_total, f"{url}: {body}"
                    if expected_len is not None:
                        assert len(body["items"]) == expected_len, f"{url}: {body}"

                # Invalid pagination bounds -> 422
                assert (
                    await client.get(
                        "/api/v1/drivers/me/payouts?limit=101",
                        headers=_headers(d_tok),
                    )
                ).status_code == 422
                assert (
                    await client.get(
                        "/api/v1/drivers/me/payouts?offset=-1",
                        headers=_headers(d_tok),
                    )
                ).status_code == 422

                # API-045: Date range validation (422 when created_from > created_to)
                bad_range = await client.get(
                    "/api/v1/admin/reconciliation/audit-logs",
                    headers=_headers(adm_tok),
                    params={
                        "created_from": now.isoformat(),
                        "created_to": (now - timedelta(hours=1)).isoformat(),
                    },
                )
                assert bad_range.status_code == 422

                # API-045: UTC date filters + combined action/entity_type filter
                old_only = await client.get(
                    "/api/v1/admin/reconciliation/audit-logs",
                    headers=_headers(adm_tok),
                    params={
                        "admin_user_id": str(admin.id),
                        "action": "admin_adjust_balance",
                        "created_from": (now - timedelta(days=4)).isoformat(),
                        "created_to": (now - timedelta(days=2)).isoformat(),
                    },
                )
                assert old_only.status_code == 200, old_only.text
                assert old_only.json()["total"] == 1
                assert old_only.json()["items"][0]["reason"] == "Historical audit entry"
        finally:
            await _cleanup(
                user_ids=[admin.id, pax.id, drv_u.id],
                driver_ids=[drv_p.id],
                trip_ids=trip_ids,
                run_ids=run_ids,
            )


# ===========================================================================
# 2. FIN-007: Scheduled Reconciliation Worker Tests
# ===========================================================================
class TestScheduledFinancialReconciliationWorkerFIN007:
    @pytest.mark.asyncio
    async def test_worker_tick_dry_run_redis_lock_and_error_isolation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        class _FakeRedisLock:
            def __init__(self) -> None:
                self.store: dict[str, str] = {}

            async def set(self, key: str, val: str, *, nx: bool = False, ex: int = 0) -> bool:
                if nx and key in self.store:
                    return False
                self.store[key] = val
                return True

            async def eval(self, _script: str, _numkeys: int, key: str, token: str) -> int:
                if self.store.get(key) == token:
                    self.store.pop(key, None)
                    return 1
                return 0

        fake_redis = _FakeRedisLock()

        async def _get_fake_redis():
            return fake_redis

        monkeypatch.setattr(worker_module, "get_redis_client", _get_fake_redis)

        # 1. Dry-run tick executes read-only audit detection cleanly
        w1 = ScheduledFinancialReconciliationWorker()
        dry_rep = await w1.run_once(run_audit=True, dry_run_audit=True)
        assert dry_rep.lock_acquired is True
        assert dry_rep.skipped_due_to_lock is False
        assert dry_rep.errors == {}
        assert dry_rep.audit["status"] == "completed"
        assert dry_rep.audit["run_id"] is None

        # 2. Held Redis lock prevents duplicate concurrent worker execution
        await fake_redis.set(worker_module._WORKER_LOCK_KEY, "other-worker", nx=True, ex=60)
        skipped_rep = await w1.run_once(run_audit=True, dry_run_audit=True)
        assert skipped_rep.lock_acquired is False
        assert skipped_rep.skipped_due_to_lock is True
        fake_redis.store.clear()

        # 3. Sub-job failure isolation: failing payments job does not stop refunds/payouts/webhooks/audit
        async def _boom_payments(_session):
            raise RuntimeError("Simulated gateway outage")

        async def _ok_stub(_session):
            return {"processed": 0}

        monkeypatch.setattr(worker_module, "reconcile_pending_payments", _boom_payments)
        monkeypatch.setattr(worker_module, "reconcile_pending_refunds", _ok_stub)
        monkeypatch.setattr(worker_module, "reconcile_pending_payouts", _ok_stub)
        monkeypatch.setattr(worker_module, "recover_stuck_webhook_events", _ok_stub)

        w2 = ScheduledFinancialReconciliationWorker()
        iso_rep = await w2.run_once(run_audit=True, dry_run_audit=False)
        assert iso_rep.errors == {"payments": "RuntimeError"}
        assert iso_rep.audit["status"] == "completed"
        run_id_str = iso_rep.audit["run_id"]
        assert run_id_str is not None

        # Verify persisted run has run_type=scheduled
        async with async_session_factory() as s:
            run_row = await s.get(FinancialReconciliationRun, uuid.UUID(run_id_str))
            assert run_row is not None
            assert run_row.run_type == ReconciliationRunType.SCHEDULED

        await _cleanup(run_ids=[uuid.UUID(run_id_str)])

        # 4. Disabled flag exits run_worker_loop cleanly
        monkeypatch.setattr(settings, "FIN_RECONCILE_WORKER_ENABLED", False)
        rc = await run_worker_loop(poll_interval_seconds=1.0, once=True)
        assert rc == 0
