"""
RideFlow — Milestone 10 Phase 6B Comprehensive Tests:
Admin Reconciliation APIs, Discrepancy Inspection, Safe Resolution Workflows,
Idempotency & Parameter Mismatch, Atomic FinancialAuditLog, Separation of Duties,
and CLI --dry-run / Failure Handling.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import json
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError

import app.modules.auth.models  # noqa: F401
from app.database.session import async_session_factory
from app.main import app
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
from app.modules.payments.earnings import EarningsService
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    DiscrepancyCode,
    DiscrepancyStatus,
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutMethod,
    FinancialAuditLog,
    FinancialDiscrepancy,
    FinancialReconciliationRun,
    FinancialReconciliationRunFinding,
    LedgerEntryType,
    Payment,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    Refund,
    RefundStatus,
)
from app.modules.payments.reconcile import main as reconcile_cli_main
import app.modules.payments.reconcile as reconcile_module
from app.modules.rides.models import (
    RideRequest,
    RideRequestStatus,
    RideType,
    make_wgs84_point,
)
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _license() -> str:
    return f"DL106B-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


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


async def _cleanup(
    *,
    run_ids: list[uuid.UUID] | None = None,
    user_ids: list[uuid.UUID] | None = None,
    driver_ids: list[uuid.UUID] | None = None,
    trip_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if run_ids:
                disc_ids_subq = select(FinancialDiscrepancy.id).where(
                    FinancialDiscrepancy.first_detected_run_id.in_(run_ids)
                    | FinancialDiscrepancy.last_detected_run_id.in_(run_ids)
                )
                await session.execute(
                    text(
                        "ALTER TABLE financial_audit_logs DISABLE TRIGGER trg_financial_audit_logs_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(FinancialAuditLog).where(
                            FinancialAuditLog.discrepancy_id.in_(disc_ids_subq)
                        )
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE financial_audit_logs ENABLE TRIGGER trg_financial_audit_logs_immutable"
                        )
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
            if driver_ids:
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
            if trip_ids:
                await session.execute(
                    delete(CancellationCharge).where(
                        CancellationCharge.trip_id.in_(trip_ids)
                    )
                )
                await session.execute(
                    delete(Refund).where(Refund.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(Payment).where(Payment.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
                await session.execute(delete(Trip).where(Trip.id.in_(trip_ids)))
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


def _make_ride(passenger_id: uuid.UUID) -> RideRequest:
    return RideRequest(
        passenger_id=passenger_id,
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
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
    )


@pytest.mark.asyncio
async def test_admin_reconciliation_rbac_and_inspection_apis() -> None:
    user_ids: list[uuid.UUID] = []
    driver_ids: list[uuid.UUID] = []
    trip_ids: list[uuid.UUID] = []
    run_ids: list[uuid.UUID] = []
    past_ts = datetime.now(timezone.utc) - timedelta(minutes=20)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            pass_uid, _, pass_tok = await _register_and_login(
                client, role=UserRole.PASSENGER.value, full_name="Pass 6B"
            )
            drv_uid, _, drv_tok = await _register_and_login(
                client, role=UserRole.DRIVER.value, full_name="Drv 6B"
            )
            adm_uid, _, adm_tok = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin 6B"
            )
            user_ids.extend([pass_uid, drv_uid, adm_uid])

            # Seed one completed trip missing payment
            async with async_session_factory() as session:
                async with session.begin():
                    prof = DriverProfile(
                        user_id=drv_uid,
                        license_number=_license(),
                        license_expiry_date=datetime.now(timezone.utc).date()
                        + timedelta(days=365),
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    session.add(prof)
                    await session.flush()
                    driver_ids.append(prof.id)

                    r = _make_ride(pass_uid)
                    session.add(r)
                    await session.flush()
                    d = RideDispatch(
                        ride_request_id=r.id,
                        driver_profile_id=prof.id,
                        status=DispatchStatus.COMPLETED,
                    )
                    session.add(d)
                    await session.flush()
                    t = Trip(
                        ride_request_id=r.id,
                        dispatch_id=d.id,
                        passenger_id=pass_uid,
                        driver_profile_id=prof.id,
                        status=TripStatus.COMPLETED,
                        completed_at=past_ts,
                    )
                    session.add(t)
                    await session.flush()
                    trip_ids.append(t.id)

            # Unauthenticated -> 401; Passenger & Driver -> 403
            assert (await client.post("/api/v1/admin/reconciliation/runs")).status_code == 401
            assert (
                await client.post(
                    "/api/v1/admin/reconciliation/runs", headers=_headers(pass_tok)
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/admin/reconciliation/discrepancies",
                    headers=_headers(drv_tok),
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/admin/reconciliation/audit-logs",
                    headers=_headers(drv_tok),
                )
            ).status_code == 403

            # Dry-run -> 200, run_id=None, zero DB writes
            async with async_session_factory() as session:
                before_runs = (
                    await session.execute(select(func.count(FinancialReconciliationRun.id)))
                ).scalar_one()

            dry = await client.post(
                "/api/v1/admin/reconciliation/runs",
                headers=_headers(adm_tok),
                json={"dry_run": True, "lookback_hours": 24, "batch_size": 100},
            )
            assert dry.status_code == 200, dry.text
            assert dry.json()["dry_run"] is True
            assert dry.json()["run_id"] is None

            async with async_session_factory() as session:
                after_runs = (
                    await session.execute(select(func.count(FinancialReconciliationRun.id)))
                ).scalar_one()
                assert after_runs == before_runs

            # Persisted run -> 201
            persisted = await client.post(
                "/api/v1/admin/reconciliation/runs",
                headers=_headers(adm_tok),
                json={"dry_run": False, "lookback_hours": 24, "batch_size": 100},
            )
            assert persisted.status_code == 201, persisted.text
            run_id = uuid.UUID(persisted.json()["run_id"])
            run_ids.append(run_id)

            # List & detail runs
            runs_list = await client.get(
                "/api/v1/admin/reconciliation/runs?run_status=completed&run_type=manual&limit=10",
                headers=_headers(adm_tok),
            )
            assert runs_list.status_code == 200
            assert any(row["id"] == str(run_id) for row in runs_list.json()["items"])

            run_det = await client.get(
                f"/api/v1/admin/reconciliation/runs/{run_id}",
                headers=_headers(adm_tok),
            )
            assert run_det.status_code == 200
            assert len(run_det.json()["findings"]) >= 1

            # List & detail discrepancies
            discs = await client.get(
                "/api/v1/admin/reconciliation/discrepancies?disc_status=open&discrepancy_code=completed_trip_missing_payment",
                headers=_headers(adm_tok),
            )
            assert discs.status_code == 200
            matching = [d for d in discs.json()["items"] if d["entity_id"] == str(t.id)]
            assert len(matching) == 1
            disc_id = matching[0]["id"]

            disc_det = await client.get(
                f"/api/v1/admin/reconciliation/discrepancies/{disc_id}",
                headers=_headers(adm_tok),
            )
            assert disc_det.status_code == 200
            assert len(disc_det.json()["observations"]) == 1
    finally:
        await _cleanup(
            run_ids=run_ids,
            user_ids=user_ids,
            driver_ids=driver_ids,
            trip_ids=trip_ids,
        )


@pytest.mark.asyncio
async def test_resolution_repairs_confirm_dismiss_idempotency_and_audit() -> None:
    user_ids: list[uuid.UUID] = []
    driver_ids: list[uuid.UUID] = []
    trip_ids: list[uuid.UUID] = []
    run_ids: list[uuid.UUID] = []
    past_ts = datetime.now(timezone.utc) - timedelta(minutes=20)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            pass_uid, _, _ = await _register_and_login(
                client, role=UserRole.PASSENGER.value, full_name="Pass Res"
            )
            drv_uid, _, _ = await _register_and_login(
                client, role=UserRole.DRIVER.value, full_name="Drv Res"
            )
            adm_uid, _, adm_tok = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Adm Res"
            )
            user_ids.extend([pass_uid, drv_uid, adm_uid])

            async with async_session_factory() as session:
                async with session.begin():
                    prof = DriverProfile(
                        user_id=drv_uid,
                        license_number=_license(),
                        license_expiry_date=datetime.now(timezone.utc).date()
                        + timedelta(days=365),
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    session.add(prof)
                    await session.flush()
                    driver_ids.append(prof.id)

                    r1, r2, r3 = (
                        _make_ride(pass_uid),
                        _make_ride(pass_uid),
                        _make_ride(pass_uid),
                    )
                    session.add_all([r1, r2, r3])
                    await session.flush()
                    d1, d2, d3 = (
                        RideDispatch(
                            ride_request_id=r1.id,
                            driver_profile_id=prof.id,
                            status=DispatchStatus.COMPLETED,
                        ),
                        RideDispatch(
                            ride_request_id=r2.id,
                            driver_profile_id=prof.id,
                            status=DispatchStatus.COMPLETED,
                        ),
                        RideDispatch(
                            ride_request_id=r3.id,
                            driver_profile_id=prof.id,
                            status=DispatchStatus.COMPLETED,
                        ),
                    )
                    session.add_all([d1, d2, d3])
                    await session.flush()
                    t_earn = Trip(
                        ride_request_id=r1.id,
                        dispatch_id=d1.id,
                        passenger_id=pass_uid,
                        driver_profile_id=prof.id,
                        status=TripStatus.COMPLETED,
                        completed_at=past_ts,
                    )
                    t_rev = Trip(
                        ride_request_id=r2.id,
                        dispatch_id=d2.id,
                        passenger_id=pass_uid,
                        driver_profile_id=prof.id,
                        status=TripStatus.COMPLETED,
                        completed_at=past_ts,
                    )
                    t_miss_pay = Trip(
                        ride_request_id=r3.id,
                        dispatch_id=d3.id,
                        passenger_id=pass_uid,
                        driver_profile_id=prof.id,
                        status=TripStatus.COMPLETED,
                        completed_at=past_ts,
                    )
                    session.add_all([t_earn, t_rev, t_miss_pay])
                    await session.flush()
                    trip_ids.extend([t_earn.id, t_rev.id, t_miss_pay.id])

                    for tr in (t_earn, t_rev):
                        session.add(
                            TripFare(
                                trip_id=tr.id,
                                ride_type=RideType.STANDARD,
                                currency="INR",
                                distance_source="pickup_dropoff_fallback",
                                waypoint_count=0,
                                actual_distance_meters=5000.0,
                                actual_duration_seconds=600,
                                base_fare_paise=4000,
                                distance_fare_paise=14500,
                                time_fare_paise=0,
                                platform_fee_paise=1500,
                                cancellation_fee_paise=0,
                                total_amount_paise=20000,
                                surge_multiplier="1.00",
                                pricing_snapshot={"source": "test_phase6b"},
                                finalized_at=past_ts,
                            )
                        )
                        session.add(
                            CancellationCharge(
                                trip_id=tr.id,
                                passenger_id=pass_uid,
                                cancelled_by_user_id=pass_uid,
                                cancelled_by_role=UserRole.PASSENGER,
                                trip_status_at_cancel=TripStatus.COMPLETED,
                                ride_type=RideType.STANDARD,
                                fee_paise=0,
                                currency="INR",
                                settlement_status=CancellationSettlementStatus.WAIVED,
                                policy_snapshot={"waived": True},
                            )
                        )
                    session.add(
                        CancellationCharge(
                            trip_id=t_miss_pay.id,
                            passenger_id=pass_uid,
                            cancelled_by_user_id=pass_uid,
                            cancelled_by_role=UserRole.PASSENGER,
                            trip_status_at_cancel=TripStatus.COMPLETED,
                            ride_type=RideType.STANDARD,
                            fee_paise=0,
                            currency="INR",
                            settlement_status=CancellationSettlementStatus.WAIVED,
                            policy_snapshot={"waived": True},
                        )
                    )

                    p_earn = Payment(
                        trip_id=t_earn.id,
                        passenger_id=pass_uid,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.CAPTURED,
                        amount_paise=20000,
                        captured_amount_paise=20000,
                        refunded_amount_paise=0,
                        currency="INR",
                        idempotency_key=f"idem-pearn-{uuid.uuid4().hex}",
                        updated_at=past_ts,
                    )
                    p_rev = Payment(
                        trip_id=t_rev.id,
                        passenger_id=pass_uid,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.PARTIALLY_REFUNDED,
                        amount_paise=20000,
                        captured_amount_paise=20000,
                        refunded_amount_paise=10000,
                        currency="INR",
                        idempotency_key=f"idem-prev-{uuid.uuid4().hex}",
                        updated_at=past_ts,
                    )
                    session.add_all([p_earn, p_rev])
                    await session.flush()

                    # Original earning for t_rev + balanced DriverBalance
                    session.add(
                        DriverLedgerEntry(
                            driver_profile_id=prof.id,
                            entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                            amount_paise=14800,
                            currency="INR",
                            idempotency_key=f"earning:trip:{t_rev.id}",
                            trip_id=t_rev.id,
                            payment_id=p_rev.id,
                            calculation_snapshot={"gross_fare_paise": 20000, "driver_net_earning_paise": 14800},
                            description="Original earning",
                        )
                    )
                    session.add(
                        DriverBalance(
                            driver_profile_id=prof.id,
                            currency="INR",
                            lifetime_earned_paise=14800,
                            pending_earnings_paise=0,
                            available_balance_paise=14800,
                            reserved_payout_paise=0,
                            settled_payout_paise=0,
                        )
                    )
                    ref_rev = Refund(
                        payment_id=p_rev.id,
                        trip_id=t_rev.id,
                        passenger_id=pass_uid,
                        initiated_by_user_id=pass_uid,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=RefundStatus.SUCCEEDED,
                        amount_paise=10000,
                        currency="INR",
                        reason="Missing reversal test",
                        idempotency_key=f"idem-refrev-{uuid.uuid4().hex}",
                        updated_at=past_ts,
                    )
                    session.add(ref_rev)

            # Trigger persisted detection run
            run_resp = await client.post(
                "/api/v1/admin/reconciliation/runs",
                headers=_headers(adm_tok),
                json={"dry_run": False, "lookback_hours": 24, "batch_size": 100},
            )
            assert run_resp.status_code == 201
            run_ids.append(uuid.UUID(run_resp.json()["run_id"]))

            discs = (
                await client.get(
                    "/api/v1/admin/reconciliation/discrepancies?disc_status=open",
                    headers=_headers(adm_tok),
                )
            ).json()["items"]
            earn_disc = next(
                d
                for d in discs
                if d["discrepancy_code"] == "missing_trip_earning_entry"
                and d["entity_id"] == str(t_earn.id)
            )
            rev_disc = next(
                d
                for d in discs
                if d["discrepancy_code"] == "missing_refund_reversal_entry"
                and d["entity_id"] == str(ref_rev.id)
            )
            miss_pay_disc = next(
                d
                for d in discs
                if d["discrepancy_code"] == "completed_trip_missing_payment"
                and d["entity_id"] == str(t_miss_pay.id)
            )

            # Invalid reason (< 10 chars) -> 422
            bad_reason = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{earn_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-bad-1"),
                json={"action": "repair_missing_earning", "reason": "too short"},
            )
            assert bad_reason.status_code == 422

            # 1. Repair missing earning
            rep_earn = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{earn_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-earn-1"),
                json={
                    "action": "repair_missing_earning",
                    "reason": "Repairing missing online trip earning entry",
                },
            )
            assert rep_earn.status_code == 200, rep_earn.text
            assert rep_earn.json()["status"] == "resolved"

            # Idempotent replay -> 200
            rep_earn_replay = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{earn_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-earn-1"),
                json={
                    "action": "repair_missing_earning",
                    "reason": "Repairing missing online trip earning entry",
                },
            )
            assert rep_earn_replay.status_code == 200

            # Idempotency parameter mismatch -> 409
            rep_earn_mismatch = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{earn_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-earn-1"),
                json={
                    "action": "dismiss",
                    "reason": "Repairing missing online trip earning entry",
                },
            )
            assert rep_earn_mismatch.status_code == 409

            # Stale discrepancy with new key -> 409
            rep_earn_stale = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{earn_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-earn-2"),
                json={
                    "action": "repair_missing_earning",
                    "reason": "Duplicate repair attempt",
                },
            )
            assert rep_earn_stale.status_code == 409

            # 2. Repair missing refund reversal
            rep_rev = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{rev_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-rev-1"),
                json={
                    "action": "repair_missing_reversal",
                    "reason": "Repairing missing refund reversal debit entry",
                },
            )
            assert rep_rev.status_code == 200, rep_rev.text
            assert rep_rev.json()["status"] == "resolved"

            # 3. confirm_resolved fails (409) while condition still exists AND creates NO audit log!
            conf_fail = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{miss_pay_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-conf-fail"),
                json={
                    "action": "confirm_resolved",
                    "reason": "Attempting premature confirmation",
                },
            )
            assert conf_fail.status_code == 409

            # 4. Dismiss without financial changes
            dism = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{miss_pay_disc['id']}/resolve",
                headers=_headers(adm_tok, "res-dism-1"),
                json={
                    "action": "dismiss",
                    "reason": "Dismissed after offline manual settlement verification",
                },
            )
            assert dism.status_code == 200, dism.text
            assert dism.json()["status"] == "dismissed"

            # Audit logs query & balance consistency check
            logs = await client.get(
                f"/api/v1/admin/reconciliation/audit-logs?admin_user_id={adm_uid}",
                headers=_headers(adm_tok),
            )
            assert logs.status_code == 200
            all_logs = logs.json()["items"]
            assert logs.json()["total"] == 4
            assert len(all_logs) == 4
            assert sum(1 for r in all_logs if r["action"] == "trigger_reconciliation_run") == 1
            assert sum(1 for r in all_logs if r["action"] == "resolve_discrepancy") == 3
            assert all(
                row["entity_id"] != str(miss_pay_disc["id"]) or row["after_state"]["status"] == "dismissed"
                for row in all_logs
            )

            async with async_session_factory() as session:
                recon = await EarningsService(session).reconcile_driver_balance(
                    driver_profile_id=prof.id
                )
                assert recon.is_consistent is True

                # Audit log DB immutability verified directly
                log_id = uuid.UUID(logs.json()["items"][0]["id"])
                with pytest.raises(DBAPIError, match="append-only"):
                    await session.execute(
                        update(FinancialAuditLog)
                        .where(FinancialAuditLog.id == log_id)
                        .values(reason="Tampered audit reason")
                    )
    finally:
        await _cleanup(
            run_ids=run_ids,
            user_ids=user_ids,
            driver_ids=driver_ids,
            trip_ids=trip_ids,
        )


@pytest.mark.asyncio
async def test_separation_of_duties_on_payout_and_adjustment_drift() -> None:
    user_ids: list[uuid.UUID] = []
    driver_ids: list[uuid.UUID] = []
    run_ids: list[uuid.UUID] = []
    past_ts = datetime.now(timezone.utc) - timedelta(minutes=20)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            drv_uid, _, _ = await _register_and_login(
                client, role=UserRole.DRIVER.value, full_name="Drv SoD"
            )
            adm_a_uid, _, adm_a_tok = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin A"
            )
            adm_b_uid, _, adm_b_tok = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Admin B"
            )
            user_ids.extend([drv_uid, adm_a_uid, adm_b_uid])

            async with async_session_factory() as session:
                async with session.begin():
                    prof = DriverProfile(
                        user_id=drv_uid,
                        license_number=_license(),
                        license_expiry_date=datetime.now(timezone.utc).date()
                        + timedelta(days=365),
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    session.add(prof)
                    await session.flush()
                    driver_ids.append(prof.id)

                    method = DriverPayoutMethod(
                        driver_profile_id=prof.id,
                        method_type=PayoutMethodType.BANK_ACCOUNT,
                        provider=PayoutProvider.FAKE,
                        masked_account="****8888",
                        account_holder_name="Drv SoD",
                        provider_fund_account_token="fa_fake_sod",
                        verification_status=PayoutMethodVerificationStatus.VERIFIED,
                        is_primary=True,
                        is_active=True,
                    )
                    session.add(method)
                    await session.flush()

                    # Payout approved by Admin A with manual_review_required=True
                    po = DriverPayout(
                        driver_profile_id=prof.id,
                        payout_method_id=method.id,
                        initiated_by_user_id=drv_uid,
                        approved_by_user_id=adm_a_uid,
                        provider=PayoutProvider.FAKE,
                        status=PayoutStatus.PROCESSING,
                        amount_paise=15000,
                        currency="INR",
                        idempotency_key=f"po-sod-{uuid.uuid4().hex}",
                        manual_review_required=True,
                        updated_at=past_ts,
                    )
                    session.add(po)
                    await session.flush()

                    # Admin A also created an ADMIN_ADJUSTMENT + drifted DriverBalance
                    session.add(
                        DriverLedgerEntry(
                            driver_profile_id=prof.id,
                            entry_type=LedgerEntryType.ADMIN_ADJUSTMENT,
                            amount_paise=50000,
                            currency="INR",
                            idempotency_key=f"adj-sod-{uuid.uuid4().hex}",
                            created_by_user_id=adm_a_uid,
                            description="Admin A adjustment",
                        )
                    )
                    session.add(
                        DriverBalance(
                            driver_profile_id=prof.id,
                            currency="INR",
                            lifetime_earned_paise=50000,
                            pending_earnings_paise=0,
                            available_balance_paise=99999,
                            reserved_payout_paise=15000,
                            settled_payout_paise=0,
                            updated_at=past_ts,
                        )
                    )

            run_resp = await client.post(
                "/api/v1/admin/reconciliation/runs",
                headers=_headers(adm_b_tok),
                json={"dry_run": False, "lookback_hours": 24, "batch_size": 100},
            )
            assert run_resp.status_code == 201
            run_ids.append(uuid.UUID(run_resp.json()["run_id"]))

            discs = (
                await client.get(
                    "/api/v1/admin/reconciliation/discrepancies?disc_status=open",
                    headers=_headers(adm_b_tok),
                )
            ).json()["items"]
            po_disc = next(d for d in discs if d["entity_id"] == str(po.id))
            bal_disc = next(
                d
                for d in discs
                if d["discrepancy_code"] == "driver_balance_drift"
                and d["entity_id"] == str(prof.id)
            )

            # Admin A blocked by separation of duties (403) on both
            assert (
                await client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{po_disc['id']}/resolve",
                    headers=_headers(adm_a_tok, "sod-po-a"),
                    json={"action": "dismiss", "reason": "Self-resolving approved payout"},
                )
            ).status_code == 403
            assert (
                await client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{bal_disc['id']}/resolve",
                    headers=_headers(adm_a_tok, "sod-bal-a"),
                    json={"action": "dismiss", "reason": "Self-resolving adjustment drift"},
                )
            ).status_code == 403

            # Admin B succeeds (200)
            assert (
                await client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{po_disc['id']}/resolve",
                    headers=_headers(adm_b_tok, "sod-po-b"),
                    json={"action": "dismiss", "reason": "Independent admin B review completed"},
                )
            ).status_code == 200
            assert (
                await client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{bal_disc['id']}/resolve",
                    headers=_headers(adm_b_tok, "sod-bal-b"),
                    json={"action": "dismiss", "reason": "Independent admin B drift review"},
                )
            ).status_code == 200
    finally:
        await _cleanup(run_ids=run_ids, user_ids=user_ids, driver_ids=driver_ids)


def test_reconcile_cli_dry_run_and_failure(
    capsys: pytest.CaptureFixture[str],
) -> None:
    capsys.readouterr()
    rc_ok = reconcile_cli_main(
        ["--dry-run", "--lookback-hours", "24", "--batch-size", "50"]
    )
    out_ok = capsys.readouterr().out.strip().splitlines()[-1]
    parsed_ok = json.loads(out_ok)
    assert rc_ok == 0
    assert parsed_ok["dry_run"] is True
    assert parsed_ok["audit"]["run_id"] is None

    rc_fail = reconcile_cli_main(["--dry-run", "--batch-size", "0"])
    out_fail = capsys.readouterr().out.strip().splitlines()[-1]
    parsed_fail = json.loads(out_fail)
    assert rc_fail == 1
    assert parsed_fail["status"] == "failed"


@pytest.mark.asyncio
async def test_concurrent_same_key_and_different_key_resolution_and_positive_confirm_resolved() -> None:
    user_ids: list[uuid.UUID] = []
    driver_ids: list[uuid.UUID] = []
    trip_ids: list[uuid.UUID] = []
    run_ids: list[uuid.UUID] = []
    past_ts = datetime.now(timezone.utc) - timedelta(minutes=20)

    try:
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            pass_uid, _, _ = await _register_and_login(
                client, role=UserRole.PASSENGER.value, full_name="Pass Conc"
            )
            drv_uid, _, _ = await _register_and_login(
                client, role=UserRole.DRIVER.value, full_name="Drv Conc"
            )
            adm_uid, _, adm_tok = await _register_and_login(
                client, role=UserRole.ADMIN.value, full_name="Adm Conc"
            )
            user_ids.extend([pass_uid, drv_uid, adm_uid])

            async with async_session_factory() as session:
                async with session.begin():
                    prof = DriverProfile(
                        user_id=drv_uid,
                        license_number=_license(),
                        license_expiry_date=datetime.now(timezone.utc).date()
                        + timedelta(days=365),
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    session.add(prof)
                    await session.flush()
                    driver_ids.append(prof.id)

                    r1, r2, r3 = (
                        _make_ride(pass_uid),
                        _make_ride(pass_uid),
                        _make_ride(pass_uid),
                    )
                    session.add_all([r1, r2, r3])
                    await session.flush()
                    d1, d2, d3 = (
                        RideDispatch(
                            ride_request_id=r1.id,
                            driver_profile_id=prof.id,
                            status=DispatchStatus.COMPLETED,
                        ),
                        RideDispatch(
                            ride_request_id=r2.id,
                            driver_profile_id=prof.id,
                            status=DispatchStatus.COMPLETED,
                        ),
                        RideDispatch(
                            ride_request_id=r3.id,
                            driver_profile_id=prof.id,
                            status=DispatchStatus.COMPLETED,
                        ),
                    )
                    session.add_all([d1, d2, d3])
                    await session.flush()
                    t_same = Trip(
                        ride_request_id=r1.id,
                        dispatch_id=d1.id,
                        passenger_id=pass_uid,
                        driver_profile_id=prof.id,
                        status=TripStatus.COMPLETED,
                        completed_at=past_ts,
                    )
                    t_diff = Trip(
                        ride_request_id=r2.id,
                        dispatch_id=d2.id,
                        passenger_id=pass_uid,
                        driver_profile_id=prof.id,
                        status=TripStatus.COMPLETED,
                        completed_at=past_ts,
                    )
                    t_conf = Trip(
                        ride_request_id=r3.id,
                        dispatch_id=d3.id,
                        passenger_id=pass_uid,
                        driver_profile_id=prof.id,
                        status=TripStatus.COMPLETED,
                        completed_at=past_ts,
                    )
                    session.add_all([t_same, t_diff, t_conf])
                    await session.flush()
                    trip_ids.extend([t_same.id, t_diff.id, t_conf.id])

                    for tr in (t_same, t_diff, t_conf):
                        session.add(
                            TripFare(
                                trip_id=tr.id,
                                ride_type=RideType.STANDARD,
                                currency="INR",
                                distance_source="pickup_dropoff_fallback",
                                waypoint_count=0,
                                actual_distance_meters=5000.0,
                                actual_duration_seconds=600,
                                base_fare_paise=4000,
                                distance_fare_paise=14500,
                                time_fare_paise=0,
                                platform_fee_paise=1500,
                                cancellation_fee_paise=0,
                                total_amount_paise=20000,
                                surge_multiplier="1.00",
                                pricing_snapshot={"source": "test_phase6b_conc"},
                                finalized_at=past_ts,
                            )
                        )
                        session.add(
                            CancellationCharge(
                                trip_id=tr.id,
                                passenger_id=pass_uid,
                                cancelled_by_user_id=pass_uid,
                                cancelled_by_role=UserRole.PASSENGER,
                                trip_status_at_cancel=TripStatus.COMPLETED,
                                ride_type=RideType.STANDARD,
                                fee_paise=0,
                                currency="INR",
                                settlement_status=CancellationSettlementStatus.WAIVED,
                                policy_snapshot={"waived": True},
                            )
                        )

                    for tr, prefix in ((t_same, "same"), (t_diff, "diff")):
                        session.add(
                            Payment(
                                trip_id=tr.id,
                                passenger_id=pass_uid,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.FAKE,
                                status=PaymentStatus.CAPTURED,
                                amount_paise=20000,
                                captured_amount_paise=20000,
                                refunded_amount_paise=0,
                                currency="INR",
                                idempotency_key=f"idem-{prefix}-{uuid.uuid4().hex}",
                                updated_at=past_ts,
                            )
                        )

            run_resp = await client.post(
                "/api/v1/admin/reconciliation/runs",
                headers=_headers(adm_tok),
                json={"dry_run": False, "lookback_hours": 24, "batch_size": 100},
            )
            assert run_resp.status_code == 201
            run_ids.append(uuid.UUID(run_resp.json()["run_id"]))

            discs = (
                await client.get(
                    "/api/v1/admin/reconciliation/discrepancies?disc_status=open",
                    headers=_headers(adm_tok),
                )
            ).json()["items"]
            disc_same = next(
                d
                for d in discs
                if d["discrepancy_code"] == "missing_trip_earning_entry"
                and d["entity_id"] == str(t_same.id)
            )
            disc_diff = next(
                d
                for d in discs
                if d["discrepancy_code"] == "missing_trip_earning_entry"
                and d["entity_id"] == str(t_diff.id)
            )
            disc_conf = next(
                d
                for d in discs
                if d["discrepancy_code"] == "completed_trip_missing_payment"
                and d["entity_id"] == str(t_conf.id)
            )

            # Test A — Concurrent same-key resolution: BOTH return 200 with resolved state!
            same_a, same_b = await asyncio.gather(
                client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{disc_same['id']}/resolve",
                    headers=_headers(adm_tok, "conc-same-key"),
                    json={
                        "action": "repair_missing_earning",
                        "reason": "Concurrent same-key earning repair test",
                    },
                ),
                client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{disc_same['id']}/resolve",
                    headers=_headers(adm_tok, "conc-same-key"),
                    json={
                        "action": "repair_missing_earning",
                        "reason": "Concurrent same-key earning repair test",
                    },
                ),
            )
            assert same_a.status_code == 200, same_a.text
            assert same_b.status_code == 200, same_b.text
            assert same_a.json()["status"] == "resolved"
            assert same_b.json()["status"] == "resolved"

            # Test B — Concurrent different-key resolution: exactly ONE 200 and ONE 409!
            diff_a, diff_b = await asyncio.gather(
                client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{disc_diff['id']}/resolve",
                    headers=_headers(adm_tok, "conc-diff-key-1"),
                    json={
                        "action": "repair_missing_earning",
                        "reason": "Concurrent different-key repair test 1",
                    },
                ),
                client.post(
                    f"/api/v1/admin/reconciliation/discrepancies/{disc_diff['id']}/resolve",
                    headers=_headers(adm_tok, "conc-diff-key-2"),
                    json={
                        "action": "repair_missing_earning",
                        "reason": "Concurrent different-key repair test 2",
                    },
                ),
            )
            assert sorted([diff_a.status_code, diff_b.status_code]) == [200, 409]

            # Test C — Positive confirm_resolved after fixing underlying missing payment
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        Payment(
                            trip_id=t_conf.id,
                            passenger_id=pass_uid,
                            method=PaymentMethod.CASH,
                            provider=PaymentProvider.CASH,
                            status=PaymentStatus.CAPTURED,
                            amount_paise=20000,
                            captured_amount_paise=20000,
                            refunded_amount_paise=0,
                            currency="INR",
                            idempotency_key=f"idem-conf-fixed-{uuid.uuid4().hex}",
                            updated_at=past_ts,
                        )
                    )

            conf_ok = await client.post(
                f"/api/v1/admin/reconciliation/discrepancies/{disc_conf['id']}/resolve",
                headers=_headers(adm_tok, "conf-ok-1"),
                json={
                    "action": "confirm_resolved",
                    "reason": "Verified payment record now exists in database",
                },
            )
            assert conf_ok.status_code == 200, conf_ok.text
            assert conf_ok.json()["status"] == "resolved"

        async with async_session_factory() as session:
            # Verify exactly 1 ledger entry each for t_same and t_diff, and 0 for t_conf
            for tr, expected_count in ((t_same, 1), (t_diff, 1), (t_conf, 0)):
                cnt = (
                    await session.execute(
                        select(func.count(DriverLedgerEntry.id)).where(
                            DriverLedgerEntry.trip_id == tr.id
                        )
                    )
                ).scalar_one()
                assert cnt == expected_count

            # Verify exactly 1 FinancialAuditLog per discrepancy
            for d_id in (disc_same["id"], disc_diff["id"], disc_conf["id"]):
                audit_cnt = (
                    await session.execute(
                        select(func.count(FinancialAuditLog.id)).where(
                            FinancialAuditLog.entity_id == str(d_id)
                        )
                    )
                ).scalar_one()
                assert audit_cnt == 1

            recon = await EarningsService(session).reconcile_driver_balance(
                driver_profile_id=prof.id
            )
            assert recon.is_consistent is True
    finally:
        await _cleanup(
            run_ids=run_ids,
            user_ids=user_ids,
            driver_ids=driver_ids,
            trip_ids=trip_ids,
        )


def test_reconcile_cli_audit_only_persists_run_without_gateway_workers(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def _fail_if_called(*_args, **_kwargs):  # pragma: no cover
        raise AssertionError("Gateway worker must not be called in --audit-only mode")

    monkeypatch.setattr(reconcile_module, "reconcile_pending_payments", _fail_if_called)
    monkeypatch.setattr(reconcile_module, "reconcile_pending_refunds", _fail_if_called)
    monkeypatch.setattr(reconcile_module, "reconcile_pending_payouts", _fail_if_called)

    created_run_id: uuid.UUID | None = None
    try:
        capsys.readouterr()
        rc = reconcile_cli_main(
            ["--audit-only", "--lookback-hours", "1", "--batch-size", "25"]
        )
        out = capsys.readouterr().out.strip().splitlines()[-1]
        parsed = json.loads(out)
        assert rc == 0
        assert parsed["audit_only"] is True
        assert parsed["dry_run"] is False
        assert "payments" not in parsed
        assert "refunds" not in parsed
        assert "payouts" not in parsed
        assert parsed["audit"]["run_id"] is not None
        assert parsed["audit"]["status"] == "completed"
        created_run_id = uuid.UUID(parsed["audit"]["run_id"])
    finally:
        if created_run_id is not None:
            asyncio.run(_cleanup(run_ids=[created_run_id]))
