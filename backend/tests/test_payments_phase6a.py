"""
RideFlow — Milestone 10 Phase 6A Comprehensive Tests:
FinancialReconciliationRun, FinancialDiscrepancy, FinancialReconciliationRunFinding,
FinancialAuditLog Immutability Trigger, Bounded Detection Engine (all 9 codes),
Zero-Write Dry-Run, Concurrent Deduplication, and Run Failure Handling.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

import app.modules.auth.models  # noqa: F401
from app.core.config import settings
from app.database.session import async_session_factory
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    DiscrepancyCode,
    DiscrepancySeverity,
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
    ReconciliationRunStatus,
    ReconciliationRunType,
    Refund,
    RefundStatus,
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.modules.payments.reconciliation_audit import (
    FinancialReconciliationDetectionService,
)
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
    return f"DL106A-{uuid.uuid4().hex[:8].upper()}"


async def _cleanup(
    *,
    run_ids: list[uuid.UUID] | None = None,
    user_ids: list[uuid.UUID] | None = None,
    driver_ids: list[uuid.UUID] | None = None,
    trip_ids: list[uuid.UUID] | None = None,
    event_ids: list[uuid.UUID] | None = None,
    audit_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if audit_ids:
                await session.execute(
                    text(
                        "ALTER TABLE financial_audit_logs DISABLE TRIGGER trg_financial_audit_logs_immutable"
                    )
                )
                try:
                    await session.execute(
                        delete(FinancialAuditLog).where(FinancialAuditLog.id.in_(audit_ids))
                    )
                finally:
                    await session.execute(
                        text(
                            "ALTER TABLE financial_audit_logs ENABLE TRIGGER trg_financial_audit_logs_immutable"
                        )
                    )
            if run_ids:
                disc_ids = select(FinancialDiscrepancy.id).where(
                    FinancialDiscrepancy.first_detected_run_id.in_(run_ids)
                    | FinancialDiscrepancy.last_detected_run_id.in_(run_ids)
                )
                await session.execute(
                    delete(FinancialReconciliationRunFinding).where(
                        FinancialReconciliationRunFinding.run_id.in_(run_ids)
                        | FinancialReconciliationRunFinding.discrepancy_id.in_(disc_ids)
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
            if event_ids:
                await session.execute(
                    delete(WebhookEvent).where(WebhookEvent.id.in_(event_ids))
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
                await session.execute(delete(User).where(User.id.in_(user_ids)))


async def _seed_user_and_driver(session) -> tuple[User, User, DriverProfile]:
    admin_or_pass = User(
        email=_email("pass6a"),
        hashed_password="not_used_in_direct_seed",
        role=UserRole.PASSENGER,
    )
    driver_user = User(
        email=_email("drv6a"),
        hashed_password="not_used_in_direct_seed",
        role=UserRole.DRIVER,
    )
    session.add_all([admin_or_pass, driver_user])
    await session.flush()

    profile = DriverProfile(
        user_id=driver_user.id,
        license_number=_license(),
        license_expiry_date=datetime.now(timezone.utc).date() + timedelta(days=365),
        onboarding_status=DriverOnboardingStatus.COMPLETED,
        approval_status=DriverApprovalStatus.APPROVED,
        availability_status=DriverAvailabilityStatus.ONLINE,
    )
    session.add(profile)
    await session.flush()
    return admin_or_pass, driver_user, profile


def _make_ride(passenger_id: uuid.UUID, status: RideRequestStatus) -> RideRequest:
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
        status=status,
        cancelled_at=(
            datetime.now(timezone.utc)
            if status == RideRequestStatus.CANCELLED
            else None
        ),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
    )


@pytest.mark.asyncio
async def test_phase6a_models_partial_unique_index_and_audit_immutability() -> None:
    user_ids: list[uuid.UUID] = []
    run_ids: list[uuid.UUID] = []
    audit_ids: list[uuid.UUID] = []

    try:
        async with async_session_factory() as session:
            async with session.begin():
                admin = User(
                    email=_email("admin6a"),
                    hashed_password="hash",
                    role=UserRole.ADMIN,
                )
                session.add(admin)
                await session.flush()
                user_ids.append(admin.id)

                run1 = FinancialReconciliationRun(
                    run_type=ReconciliationRunType.MANUAL,
                    status=ReconciliationRunStatus.COMPLETED,
                    triggered_by_user_id=admin.id,
                    lookback_hours=24,
                    batch_size=100,
                )
                session.add(run1)
                await session.flush()
                run_ids.append(run1.id)

                dedupe = f"test_partial_unique:{uuid.uuid4().hex}"
                d1 = FinancialDiscrepancy(
                    discrepancy_code=DiscrepancyCode.DRIVER_BALANCE_DRIFT,
                    severity=DiscrepancySeverity.CRITICAL,
                    status=DiscrepancyStatus.OPEN,
                    entity_type="driver_balance",
                    entity_id=str(uuid.uuid4()),
                    dedupe_key=dedupe,
                    first_detected_run_id=run1.id,
                    last_detected_run_id=run1.id,
                    details_sanitized={"note": "first"},
                )
                session.add(d1)
                await session.flush()

                # Second OPEN discrepancy with same dedupe_key violates partial unique index
                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        d2 = FinancialDiscrepancy(
                            discrepancy_code=DiscrepancyCode.DRIVER_BALANCE_DRIFT,
                            severity=DiscrepancySeverity.CRITICAL,
                            status=DiscrepancyStatus.OPEN,
                            entity_type="driver_balance",
                            entity_id=d1.entity_id,
                            dedupe_key=dedupe,
                            first_detected_run_id=run1.id,
                            last_detected_run_id=run1.id,
                            details_sanitized={"note": "dup"},
                        )
                        session.add(d2)
                        await session.flush()

                # Resolving d1 allows a new OPEN recurrence with the same dedupe_key
                d1.status = DiscrepancyStatus.RESOLVED
                d1.resolved_by_user_id = admin.id
                d1.resolution_reason = "Verified and resolved in test"
                d1.resolved_at = datetime.now(timezone.utc)
                await session.flush()

                d3 = FinancialDiscrepancy(
                    discrepancy_code=DiscrepancyCode.DRIVER_BALANCE_DRIFT,
                    severity=DiscrepancySeverity.CRITICAL,
                    status=DiscrepancyStatus.OPEN,
                    entity_type="driver_balance",
                    entity_id=d1.entity_id,
                    dedupe_key=dedupe,
                    first_detected_run_id=run1.id,
                    last_detected_run_id=run1.id,
                    details_sanitized={"note": "recurrence"},
                )
                session.add(d3)
                await session.flush()

                # FinancialAuditLog reason length check + immutability trigger
                with pytest.raises(IntegrityError):
                    async with session.begin_nested():
                        bad_log = FinancialAuditLog(
                            admin_user_id=admin.id,
                            action="resolve",
                            entity_type="discrepancy",
                            entity_id=str(d1.id),
                            idempotency_key="k1",
                            reason="short",
                        )
                        session.add(bad_log)
                        await session.flush()

                good_log = FinancialAuditLog(
                    admin_user_id=admin.id,
                    action="resolve",
                    entity_type="discrepancy",
                    entity_id=str(d1.id),
                    discrepancy_id=d1.id,
                    idempotency_key="k-valid-1",
                    reason="Valid administrative audit reason",
                )
                session.add(good_log)
                await session.flush()
                audit_ids.append(good_log.id)

                with pytest.raises(DBAPIError, match="append-only"):
                    async with session.begin_nested():
                        await session.execute(
                            update(FinancialAuditLog)
                            .where(FinancialAuditLog.id == good_log.id)
                            .values(reason="Tampered reason text")
                        )

                with pytest.raises(DBAPIError, match="append-only"):
                    async with session.begin_nested():
                        await session.execute(
                            delete(FinancialAuditLog).where(
                                FinancialAuditLog.id == good_log.id
                            )
                        )
    finally:
        await _cleanup(run_ids=run_ids, user_ids=user_ids, audit_ids=audit_ids)


@pytest.mark.asyncio
async def test_detection_engine_all_9_codes_exclusions_dry_run_and_concurrency() -> None:
    user_ids: list[uuid.UUID] = []
    driver_ids: list[uuid.UUID] = []
    trip_ids: list[uuid.UUID] = []
    event_ids: list[uuid.UUID] = []
    run_ids: list[uuid.UUID] = []

    past_ts = datetime.now(timezone.utc) - timedelta(minutes=20)
    fresh_ts = datetime.now(timezone.utc) - timedelta(seconds=10)

    try:
        async with async_session_factory() as session:
            async with session.begin():
                passenger, driver_user, profile = await _seed_user_and_driver(session)
                user_ids.extend([passenger.id, driver_user.id])
                driver_ids.append(profile.id)

                # 1. COMPLETED_TRIP_MISSING_PAYMENT (past grace) vs fresh trip (excluded!)
                r_miss = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                r_fresh = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                r_mismatch = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                r_no_earn = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                r_rev = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                r_cancel = _make_ride(passenger.id, RideRequestStatus.CANCELLED)
                session.add_all([r_miss, r_fresh, r_mismatch, r_no_earn, r_rev, r_cancel])
                await session.flush()

                d_miss = RideDispatch(
                    ride_request_id=r_miss.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                d_fresh = RideDispatch(
                    ride_request_id=r_fresh.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                d_mismatch = RideDispatch(
                    ride_request_id=r_mismatch.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                d_no_earn = RideDispatch(
                    ride_request_id=r_no_earn.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                d_rev = RideDispatch(
                    ride_request_id=r_rev.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                d_cancel = RideDispatch(
                    ride_request_id=r_cancel.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.CANCELLED,
                )
                session.add_all([d_miss, d_fresh, d_mismatch, d_no_earn, d_rev, d_cancel])
                await session.flush()

                t_miss = Trip(
                    ride_request_id=r_miss.id,
                    dispatch_id=d_miss.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=past_ts,
                )
                t_fresh = Trip(
                    ride_request_id=r_fresh.id,
                    dispatch_id=d_fresh.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=fresh_ts,
                )
                t_mismatch = Trip(
                    ride_request_id=r_mismatch.id,
                    dispatch_id=d_mismatch.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=past_ts,
                )
                t_no_earn = Trip(
                    ride_request_id=r_no_earn.id,
                    dispatch_id=d_no_earn.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=past_ts,
                )
                t_rev = Trip(
                    ride_request_id=r_rev.id,
                    dispatch_id=d_rev.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=past_ts,
                )
                t_cancel = Trip(
                    ride_request_id=r_cancel.id,
                    dispatch_id=d_cancel.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.CANCELLED,
                    cancelled_at=past_ts,
                )
                session.add_all([t_miss, t_fresh, t_mismatch, t_no_earn, t_rev, t_cancel])
                await session.flush()
                trip_ids.extend(
                    [t_miss.id, t_fresh.id, t_mismatch.id, t_no_earn.id, t_rev.id, t_cancel.id]
                )

                # TripFares
                for tr, amt in [
                    (t_miss, 15000),
                    (t_mismatch, 20000),
                    (t_no_earn, 25000),
                    (t_rev, 30000),
                ]:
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
                            distance_fare_paise=amt - 5500,
                            time_fare_paise=0,
                            platform_fee_paise=1500,
                            cancellation_fee_paise=0,
                            total_amount_paise=amt,
                            surge_multiplier="1.00",
                            pricing_snapshot={"source": "test_phase6a"},
                            finalized_at=past_ts,
                        )
                    )

                # 2. PAYMENT_FARE_AMOUNT_MISMATCH + 3. REFUND_TOTAL_EXCEEDS_CAPTURED
                p_mismatch = Payment(
                    trip_id=t_mismatch.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=PaymentStatus.CAPTURED,
                    amount_paise=18000,  # != 20000 TripFare
                    captured_amount_paise=18000,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"idem-mm-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                # 4. MISSING_TRIP_EARNING_ENTRY
                p_no_earn = Payment(
                    trip_id=t_no_earn.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=PaymentStatus.CAPTURED,
                    amount_paise=25000,
                    captured_amount_paise=25000,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"idem-ne-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                # 5. MISSING_REFUND_REVERSAL_ENTRY (earning exists, refund succeeded, reversal missing)
                p_rev = Payment(
                    trip_id=t_rev.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=PaymentStatus.PARTIALLY_REFUNDED,
                    amount_paise=30000,
                    captured_amount_paise=30000,
                    refunded_amount_paise=10000,
                    currency="INR",
                    idempotency_key=f"idem-rv-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                session.add_all([p_mismatch, p_no_earn, p_rev])
                await session.flush()

                # Ledger entry for t_rev so MISSING_REFUND_REVERSAL_ENTRY triggers cleanly
                session.add(
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                        amount_paise=22800,
                        currency="INR",
                        idempotency_key=f"earn:trip:{t_rev.id}",
                        trip_id=t_rev.id,
                        payment_id=p_rev.id,
                        description="Trip earning for t_rev",
                    )
                )

                # Refund exceeding p_mismatch captured amount (3. REFUND_TOTAL_EXCEEDS_CAPTURED)
                ref_over = Refund(
                    payment_id=p_mismatch.id,
                    trip_id=t_mismatch.id,
                    passenger_id=passenger.id,
                    initiated_by_user_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=RefundStatus.PROCESSING,
                    amount_paise=19000,  # > 18000 captured!
                    currency="INR",
                    reason="Test over-refund 6A",
                    idempotency_key=f"idem-ref-over-{uuid.uuid4().hex}",
                    manual_review_required=True,  # Also triggers 7. STUCK_MANUAL_REVIEW_ITEM
                    updated_at=past_ts,
                )
                # Succeeded refund on p_rev without REFUND_REVERSAL_DEBIT (5. MISSING_REFUND_REVERSAL_ENTRY)
                ref_no_rev = Refund(
                    payment_id=p_rev.id,
                    trip_id=t_rev.id,
                    passenger_id=passenger.id,
                    initiated_by_user_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=RefundStatus.SUCCEEDED,
                    amount_paise=10000,
                    currency="INR",
                    reason="Test missing reversal 6A",
                    idempotency_key=f"idem-ref-norev-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                session.add_all([ref_over, ref_no_rev])

                # 6. DRIVER_BALANCE_DRIFT (materialized 99999 != ledger 22800)
                session.add(
                    DriverBalance(
                        driver_profile_id=profile.id,
                        currency="INR",
                        lifetime_earned_paise=22800,
                        pending_earnings_paise=0,
                        available_balance_paise=99999,
                        reserved_payout_paise=0,
                        settled_payout_paise=0,
                    )
                )

                # 8. EXHAUSTED_WEBHOOK_EVENT
                ev = WebhookEvent(
                    provider=PaymentProvider.RAZORPAY,
                    event_id=f"evt_exh_{uuid.uuid4().hex[:8]}",
                    event_type="payment.captured",
                    payload_sha256="a" * 64,
                    signature_verified=True,
                    processing_status=WebhookProcessingStatus.FAILED,
                    is_retryable=False,
                    processing_attempts=3,
                    created_at=past_ts,
                )
                session.add(ev)
                await session.flush()
                event_ids.append(ev.id)
                # 9. CANCELLATION_CHARGE_MISMATCH: t_cancel has no CancellationCharge!

        # 1) Dry-Run: must detect all 9 codes and perform ZERO database writes!
        async with async_session_factory() as session:
            before_runs = (
                await session.execute(select(func.count(FinancialReconciliationRun.id)))
            ).scalar_one()
            before_discs = (
                await session.execute(select(func.count(FinancialDiscrepancy.id)))
            ).scalar_one()
            dry_report = await FinancialReconciliationDetectionService(
                session
            ).run_detection(dry_run=True, lookback_hours=24, batch_size=200, grace_seconds=300)

            assert dry_report.dry_run is True
            assert dry_report.run_id is None
            found_codes = {f.discrepancy_code for f in dry_report.findings}
            assert found_codes == set(DiscrepancyCode)
            # Fresh trip t_fresh must NOT be flagged!
            flagged_trips = {
                f.entity_id
                for f in dry_report.findings
                if f.discrepancy_code == DiscrepancyCode.COMPLETED_TRIP_MISSING_PAYMENT
            }
            assert str(t_miss.id) in flagged_trips
            assert str(t_fresh.id) not in flagged_trips

            after_runs = (
                await session.execute(select(func.count(FinancialReconciliationRun.id)))
            ).scalar_one()
            after_discs = (
                await session.execute(select(func.count(FinancialDiscrepancy.id)))
            ).scalar_one()
            assert after_runs == before_runs
            assert after_discs == before_discs

        # 2) Concurrent non-dry-run sweeps: deduplicate OPEN discrepancies & link both runs
        async def _run_sweep() -> uuid.UUID:
            async with async_session_factory() as s:
                rep = await FinancialReconciliationDetectionService(s).run_detection(
                    run_type=ReconciliationRunType.MANUAL,
                    dry_run=False,
                    lookback_hours=24,
                    batch_size=200,
                    grace_seconds=300,
                )
                assert rep.run_id is not None
                return rep.run_id

        r_id_1, r_id_2 = await asyncio.gather(_run_sweep(), _run_sweep())
        run_ids.extend([r_id_1, r_id_2])

        async with async_session_factory() as session:
            disc_rows = (
                await session.execute(
                    select(FinancialDiscrepancy).where(
                        FinancialDiscrepancy.first_detected_run_id.in_(run_ids)
                        | FinancialDiscrepancy.last_detected_run_id.in_(run_ids)
                    )
                )
            ).scalars().all()
            assert len(disc_rows) == 9
            assert all(d.occurrence_count == 2 for d in disc_rows)

            links_1 = (
                await session.execute(
                    select(func.count(FinancialReconciliationRunFinding.id)).where(
                        FinancialReconciliationRunFinding.run_id == r_id_1
                    )
                )
            ).scalar_one()
            links_2 = (
                await session.execute(
                    select(func.count(FinancialReconciliationRunFinding.id)).where(
                        FinancialReconciliationRunFinding.run_id == r_id_2
                    )
                )
            ).scalar_one()
            assert links_1 == 9
            assert links_2 == 9

            # Verify detection did NOT mutate DriverBalance or manual_review_required
            bal = (
                await session.execute(
                    select(DriverBalance).where(DriverBalance.driver_profile_id == profile.id)
                )
            ).scalar_one()
            assert bal.available_balance_paise == 99999
            ref_mm = await session.get(Refund, ref_over.id)
            assert ref_mm is not None and ref_mm.manual_review_required is True

        # 3) Run failure handling marks run FAILED cleanly
        async with async_session_factory() as session:
            with pytest.raises(RuntimeError, match="Simulated reconciliation detection failure"):
                await FinancialReconciliationDetectionService(session).run_detection(
                    run_type=ReconciliationRunType.CLI,
                    dry_run=False,
                    simulate_failure=True,
                )
            failed_run = (
                await session.execute(
                    select(FinancialReconciliationRun)
                    .where(
                        FinancialReconciliationRun.status == ReconciliationRunStatus.FAILED
                    )
                    .order_by(FinancialReconciliationRun.started_at.desc())
                    .limit(1)
                )
            ).scalar_one()
            run_ids.append(failed_run.id)
            assert failed_run.error_description is not None
    finally:
        await _cleanup(
            run_ids=run_ids,
            user_ids=user_ids,
            driver_ids=driver_ids,
            trip_ids=trip_ids,
            event_ids=event_ids,
        )


@pytest.mark.asyncio
async def test_captured_amount_reconciliation_and_cash_accounting_boundaries() -> None:
    user_ids: list[uuid.UUID] = []
    driver_ids: list[uuid.UUID] = []
    trip_ids: list[uuid.UUID] = []
    past_ts = datetime.now(timezone.utc) - timedelta(minutes=20)

    try:
        async with async_session_factory() as session:
            async with session.begin():
                passenger, driver_user, profile = await _seed_user_and_driver(session)
                user_ids.extend([passenger.id, driver_user.id])
                driver_ids.append(profile.id)

                r_cap = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                r_cash_miss = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                r_cash_ref = _make_ride(passenger.id, RideRequestStatus.COMPLETED)
                session.add_all([r_cap, r_cash_miss, r_cash_ref])
                await session.flush()

                d_cap = RideDispatch(
                    ride_request_id=r_cap.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                d_cash_miss = RideDispatch(
                    ride_request_id=r_cash_miss.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                d_cash_ref = RideDispatch(
                    ride_request_id=r_cash_ref.id,
                    driver_profile_id=profile.id,
                    status=DispatchStatus.COMPLETED,
                )
                session.add_all([d_cap, d_cash_miss, d_cash_ref])
                await session.flush()

                t_cap = Trip(
                    ride_request_id=r_cap.id,
                    dispatch_id=d_cap.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=past_ts,
                )
                t_cash_miss = Trip(
                    ride_request_id=r_cash_miss.id,
                    dispatch_id=d_cash_miss.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=past_ts,
                )
                t_cash_ref = Trip(
                    ride_request_id=r_cash_ref.id,
                    dispatch_id=d_cash_ref.id,
                    passenger_id=passenger.id,
                    driver_profile_id=profile.id,
                    status=TripStatus.COMPLETED,
                    completed_at=past_ts,
                )
                session.add_all([t_cap, t_cash_miss, t_cash_ref])
                await session.flush()
                trip_ids.extend([t_cap.id, t_cash_miss.id, t_cash_ref.id])

                for tr in (t_cap, t_cash_miss, t_cash_ref):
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
                            pricing_snapshot={"source": "test_phase6a_remed"},
                            finalized_at=past_ts,
                        )
                    )
                    session.add(
                        CancellationCharge(
                            trip_id=tr.id,
                            passenger_id=passenger.id,
                            cancelled_by_user_id=passenger.id,
                            cancelled_by_role=UserRole.PASSENGER,
                            trip_status_at_cancel=TripStatus.COMPLETED,
                            ride_type=RideType.STANDARD,
                            fee_paise=0,
                            currency="INR",
                            settlement_status=CancellationSettlementStatus.WAIVED,
                            policy_snapshot={"waived": True},
                        )
                    )

                # F-M10P6A-01: amount_paise matches fare (20000), but captured_amount_paise is 15000!
                p_cap = Payment(
                    trip_id=t_cap.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=PaymentStatus.CAPTURED,
                    amount_paise=20000,
                    captured_amount_paise=15000,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"idem-cap-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                # Cash payment missing CASH_COMMISSION_DEBIT
                p_cash_miss = Payment(
                    trip_id=t_cash_miss.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.CASH,
                    provider=PaymentProvider.CASH,
                    status=PaymentStatus.CAPTURED,
                    amount_paise=20000,
                    captured_amount_paise=20000,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"idem-cm-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                # Cash payment WITH commission debit + SUCCEEDED cash refund (must NOT trigger MISSING_REFUND_REVERSAL_ENTRY)
                p_cash_ref = Payment(
                    trip_id=t_cash_ref.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.CASH,
                    provider=PaymentProvider.CASH,
                    status=PaymentStatus.PARTIALLY_REFUNDED,
                    amount_paise=20000,
                    captured_amount_paise=20000,
                    refunded_amount_paise=5000,
                    currency="INR",
                    idempotency_key=f"idem-cr-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                session.add_all([p_cap, p_cash_miss, p_cash_ref])
                await session.flush()

                # Refund 18000 <= amount_paise (20000), but > captured_amount_paise (15000)!
                ref_over_cap = Refund(
                    payment_id=p_cap.id,
                    trip_id=t_cap.id,
                    passenger_id=passenger.id,
                    initiated_by_user_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=RefundStatus.PROCESSING,
                    amount_paise=18000,
                    currency="INR",
                    reason="Over captured check",
                    idempotency_key=f"idem-roc-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                # Cash refund SUCCEEDED
                ref_cash = Refund(
                    payment_id=p_cash_ref.id,
                    trip_id=t_cash_ref.id,
                    passenger_id=passenger.id,
                    initiated_by_user_id=passenger.id,
                    method=PaymentMethod.CASH,
                    provider=PaymentProvider.CASH,
                    status=RefundStatus.SUCCEEDED,
                    amount_paise=5000,
                    currency="INR",
                    reason="Cash refund",
                    idempotency_key=f"idem-rcash-{uuid.uuid4().hex}",
                    updated_at=past_ts,
                )
                session.add_all([ref_over_cap, ref_cash])

                # Commission debit for t_cash_ref only (not t_cash_miss)
                session.add(
                    DriverLedgerEntry(
                        driver_profile_id=profile.id,
                        entry_type=LedgerEntryType.CASH_COMMISSION_DEBIT,
                        amount_paise=-4000,
                        currency="INR",
                        idempotency_key=f"comm:trip:{t_cash_ref.id}",
                        trip_id=t_cash_ref.id,
                        payment_id=p_cash_ref.id,
                        description="Cash commission debit",
                    )
                )

        async with async_session_factory() as session:
            rep = await FinancialReconciliationDetectionService(session).run_detection(
                dry_run=True, lookback_hours=24, batch_size=200, grace_seconds=300
            )
            mm_ids = {
                f.entity_id
                for f in rep.findings
                if f.discrepancy_code == DiscrepancyCode.PAYMENT_FARE_AMOUNT_MISMATCH
            }
            assert str(p_cap.id) in mm_ids

            ov_ids = {
                f.entity_id
                for f in rep.findings
                if f.discrepancy_code == DiscrepancyCode.REFUND_TOTAL_EXCEEDS_CAPTURED
            }
            assert str(p_cap.id) in ov_ids

            miss_earn_trips = {
                f.entity_id
                for f in rep.findings
                if f.discrepancy_code == DiscrepancyCode.MISSING_TRIP_EARNING_ENTRY
            }
            assert str(t_cash_miss.id) in miss_earn_trips
            assert str(t_cash_ref.id) not in miss_earn_trips

            miss_rev_refs = {
                f.entity_id
                for f in rep.findings
                if f.discrepancy_code == DiscrepancyCode.MISSING_REFUND_REVERSAL_ENTRY
            }
            assert str(ref_cash.id) not in miss_rev_refs
    finally:
        await _cleanup(user_ids=user_ids, driver_ids=driver_ids, trip_ids=trip_ids)


@pytest.mark.asyncio
async def test_payout_balances_bounds_and_stuck_payment_payout_detection() -> None:
    user_ids: list[uuid.UUID] = []
    driver_ids: list[uuid.UUID] = []
    trip_ids: list[uuid.UUID] = []
    now = datetime.now(timezone.utc)
    recent_ts = now - timedelta(minutes=15)
    old_ts = now - timedelta(hours=5)

    try:
        async with async_session_factory() as session:
            async with session.begin():
                passenger, driver_user, profile = await _seed_user_and_driver(session)
                user_ids.extend([passenger.id, driver_user.id])
                driver_ids.append(profile.id)

                method = DriverPayoutMethod(
                    driver_profile_id=profile.id,
                    method_type=PayoutMethodType.BANK_ACCOUNT,
                    provider=PayoutProvider.FAKE,
                    masked_account="****4321",
                    account_holder_name="Driver 6A",
                    provider_fund_account_token="fa_fake_6a",
                    verification_status=PayoutMethodVerificationStatus.VERIFIED,
                    is_primary=True,
                    is_active=True,
                )
                session.add(method)
                await session.flush()

                # Credit 100000, reserve 20000 (PENDING), settle 30000 (PAID), plus stuck payout 10000 (PROCESSING, manual_review=True)
                p_pending = DriverPayout(
                    driver_profile_id=profile.id,
                    payout_method_id=method.id,
                    initiated_by_user_id=driver_user.id,
                    provider=PayoutProvider.FAKE,
                    status=PayoutStatus.PENDING,
                    amount_paise=20000,
                    currency="INR",
                    idempotency_key=f"po-pend-{uuid.uuid4().hex}",
                    manual_review_required=False,
                    updated_at=recent_ts,
                )
                p_paid = DriverPayout(
                    driver_profile_id=profile.id,
                    payout_method_id=method.id,
                    initiated_by_user_id=driver_user.id,
                    provider=PayoutProvider.FAKE,
                    status=PayoutStatus.PAID,
                    amount_paise=30000,
                    currency="INR",
                    idempotency_key=f"po-paid-{uuid.uuid4().hex}",
                    manual_review_required=False,
                    updated_at=recent_ts,
                )
                p_stuck = DriverPayout(
                    driver_profile_id=profile.id,
                    payout_method_id=method.id,
                    initiated_by_user_id=driver_user.id,
                    provider=PayoutProvider.FAKE,
                    status=PayoutStatus.PROCESSING,
                    amount_paise=10000,
                    currency="INR",
                    idempotency_key=f"po-stuck-{uuid.uuid4().hex}",
                    manual_review_required=True,
                    updated_at=recent_ts,
                )
                session.add_all([p_pending, p_paid, p_stuck])
                await session.flush()

                # Ledger entries matching: +100000 earned, -20000 reserved (p_pending), -30000 reserved (p_paid), -10000 reserved (p_stuck) => net 40000
                session.add_all(
                    [
                        DriverLedgerEntry(
                            driver_profile_id=profile.id,
                            entry_type=LedgerEntryType.ADMIN_ADJUSTMENT,
                            amount_paise=100000,
                            currency="INR",
                            idempotency_key=f"adj-6a-{uuid.uuid4().hex}",
                            created_by_user_id=driver_user.id,
                            description="Seed 6A",
                        ),
                        DriverLedgerEntry(
                            driver_profile_id=profile.id,
                            entry_type=LedgerEntryType.PAYOUT_RESERVE_DEBIT,
                            amount_paise=-20000,
                            currency="INR",
                            idempotency_key=f"payout_res:payout:{p_pending.id}",
                            payout_id=p_pending.id,
                            description="Reserve pending",
                        ),
                        DriverLedgerEntry(
                            driver_profile_id=profile.id,
                            entry_type=LedgerEntryType.PAYOUT_RESERVE_DEBIT,
                            amount_paise=-30000,
                            currency="INR",
                            idempotency_key=f"payout_res:payout:{p_paid.id}",
                            payout_id=p_paid.id,
                            description="Reserve paid",
                        ),
                        DriverLedgerEntry(
                            driver_profile_id=profile.id,
                            entry_type=LedgerEntryType.PAYOUT_RESERVE_DEBIT,
                            amount_paise=-10000,
                            currency="INR",
                            idempotency_key=f"payout_res:payout:{p_stuck.id}",
                            payout_id=p_stuck.id,
                            description="Reserve stuck",
                        ),
                    ]
                )
                session.add(
                    DriverBalance(
                        driver_profile_id=profile.id,
                        currency="INR",
                        lifetime_earned_paise=100000,
                        pending_earnings_paise=0,
                        available_balance_paise=40000,
                        reserved_payout_paise=30000,  # p_pending + p_stuck
                        settled_payout_paise=30000,  # p_paid
                        updated_at=recent_ts,
                    )
                )

                # Stuck Payment (reconcile_attempts >= max) vs normal Payment (attempts=1) vs old Payment (outside 1h lookback)
                r1, r2, r3 = (
                    _make_ride(passenger.id, RideRequestStatus.COMPLETED),
                    _make_ride(passenger.id, RideRequestStatus.COMPLETED),
                    _make_ride(passenger.id, RideRequestStatus.COMPLETED),
                )
                session.add_all([r1, r2, r3])
                await session.flush()
                d1, d2, d3 = (
                    RideDispatch(
                        ride_request_id=r1.id,
                        driver_profile_id=profile.id,
                        status=DispatchStatus.COMPLETED,
                    ),
                    RideDispatch(
                        ride_request_id=r2.id,
                        driver_profile_id=profile.id,
                        status=DispatchStatus.COMPLETED,
                    ),
                    RideDispatch(
                        ride_request_id=r3.id,
                        driver_profile_id=profile.id,
                        status=DispatchStatus.COMPLETED,
                    ),
                )
                session.add_all([d1, d2, d3])
                await session.flush()
                t1, t2, t3 = (
                    Trip(
                        ride_request_id=r1.id,
                        dispatch_id=d1.id,
                        passenger_id=passenger.id,
                        driver_profile_id=profile.id,
                        status=TripStatus.COMPLETED,
                        completed_at=recent_ts,
                    ),
                    Trip(
                        ride_request_id=r2.id,
                        dispatch_id=d2.id,
                        passenger_id=passenger.id,
                        driver_profile_id=profile.id,
                        status=TripStatus.COMPLETED,
                        completed_at=recent_ts,
                    ),
                    Trip(
                        ride_request_id=r3.id,
                        dispatch_id=d3.id,
                        passenger_id=passenger.id,
                        driver_profile_id=profile.id,
                        status=TripStatus.COMPLETED,
                        completed_at=old_ts,
                    ),
                )
                session.add_all([t1, t2, t3])
                await session.flush()
                trip_ids.extend([t1.id, t2.id, t3.id])

                pay_stuck = Payment(
                    trip_id=t1.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=PaymentStatus.PENDING,
                    amount_paise=12000,
                    captured_amount_paise=0,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"idem-pst-{uuid.uuid4().hex}",
                    reconcile_attempts=settings.PAYMENT_RECONCILE_MAX_ATTEMPTS,
                    updated_at=recent_ts,
                )
                pay_normal = Payment(
                    trip_id=t2.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=PaymentStatus.PENDING,
                    amount_paise=12000,
                    captured_amount_paise=0,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"idem-pnorm-{uuid.uuid4().hex}",
                    reconcile_attempts=1,
                    updated_at=recent_ts,
                )
                pay_old_stuck = Payment(
                    trip_id=t3.id,
                    passenger_id=passenger.id,
                    method=PaymentMethod.ONLINE_GATEWAY,
                    provider=PaymentProvider.FAKE,
                    status=PaymentStatus.PENDING,
                    amount_paise=12000,
                    captured_amount_paise=0,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"idem-pold-{uuid.uuid4().hex}",
                    reconcile_attempts=settings.PAYMENT_RECONCILE_MAX_ATTEMPTS,
                    updated_at=old_ts,
                )
                session.add_all([pay_stuck, pay_normal, pay_old_stuck])

        async with async_session_factory() as session:
            svc = FinancialReconciliationDetectionService(session)

            # Bounds validation
            with pytest.raises(ValueError, match="lookback_hours"):
                await svc.run_detection(dry_run=True, lookback_hours=0)
            with pytest.raises(ValueError, match="batch_size"):
                await svc.run_detection(dry_run=True, batch_size=0)
            with pytest.raises(ValueError, match="batch_size"):
                await svc.run_detection(dry_run=True, batch_size=1001)

            # 1h lookback detects recent pay_stuck & p_stuck, excludes pay_old_stuck, and NO DRIVER_BALANCE_DRIFT!
            rep = await svc.run_detection(
                dry_run=True, lookback_hours=1, batch_size=50, grace_seconds=300
            )
            drift_ids = {
                f.entity_id
                for f in rep.findings
                if f.discrepancy_code == DiscrepancyCode.DRIVER_BALANCE_DRIFT
            }
            assert str(profile.id) not in drift_ids

            stuck_ids = {
                f.entity_id
                for f in rep.findings
                if f.discrepancy_code == DiscrepancyCode.STUCK_MANUAL_REVIEW_ITEM
            }
            assert str(pay_stuck.id) in stuck_ids
            assert str(p_stuck.id) in stuck_ids
            assert str(pay_normal.id) not in stuck_ids
            assert str(p_pending.id) not in stuck_ids
            assert str(p_paid.id) not in stuck_ids
            assert str(pay_old_stuck.id) not in stuck_ids

            # batch_size=1 bounds per-detector query to <= 1 item
            rep_bounded = await svc.run_detection(
                dry_run=True, lookback_hours=24, batch_size=1, grace_seconds=300
            )
            missing_pay_count = sum(
                1
                for f in rep_bounded.findings
                if f.discrepancy_code == DiscrepancyCode.COMPLETED_TRIP_MISSING_PAYMENT
            )
            assert missing_pay_count <= 1
    finally:
        await _cleanup(user_ids=user_ids, driver_ids=driver_ids, trip_ids=trip_ids)
