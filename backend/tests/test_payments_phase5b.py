"""
RideFlow — Milestone 10 Phase 5B Comprehensive Tests:
EarningsService, Commission Calculation, Online/Cash Accounting,
Refund Reversals, Atomic DriverBalance Updates, Admin Adjustments & Driver APIs
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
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
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
from app.modules.payments.earnings import EarningsService, calculate_trip_earning
from app.modules.payments.models import (
    CancellationCharge,
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutAttempt,
    DriverPayoutMethod,
    LedgerEntryType,
    Payment,
    PaymentAttempt,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    Refund,
    RefundAttempt,
    RefundStatus,
    WebhookEvent,
)
from app.modules.payments.refunds import RefundService, build_refund_reference
from app.modules.payments.schemas import RefundCreateRequest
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
    return f"M10P5B-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL105B-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


def _sign_webhook(body: bytes, secret: str = "fake_test_webhook_secret") -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


async def _cleanup(
    emails: list[str],
    trip_ids: list[uuid.UUID] | None = None,
    driver_ids: list[uuid.UUID] | None = None,
    event_ids: list[str] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if event_ids:
                await session.execute(
                    delete(WebhookEvent).where(WebhookEvent.event_id.in_(event_ids))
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
                payout_ids = select(DriverPayout.id).where(
                    DriverPayout.driver_profile_id.in_(driver_ids)
                )
                await session.execute(
                    delete(DriverPayoutAttempt).where(
                        DriverPayoutAttempt.payout_id.in_(payout_ids)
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
            if trip_ids:
                pay_ids_subq = select(Payment.id).where(Payment.trip_id.in_(trip_ids))
                ref_ids_subq = select(Refund.id).where(Refund.trip_id.in_(trip_ids))
                await session.execute(
                    delete(WebhookEvent).where(
                        (WebhookEvent.payment_id.in_(pay_ids_subq))
                        | (WebhookEvent.refund_id.in_(ref_ids_subq))
                    )
                )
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
                    delete(PaymentAttempt).where(PaymentAttempt.payment_id.in_(pay_ids_subq))
                )
                await session.execute(delete(Payment).where(Payment.trip_id.in_(trip_ids)))
                await session.execute(delete(TripFare).where(TripFare.trip_id.in_(trip_ids)))
                await session.execute(delete(Trip).where(Trip.id.in_(trip_ids)))
            if emails:
                from app.modules.payments.models import FinancialAuditLog

                normalized = [e.strip().lower() for e in emails]
                u_ids_subq = select(User.id).where(User.email.in_(normalized))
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
                await session.execute(delete(User).where(User.email.in_(normalized)))


async def _setup_user(*, prefix: str, role: str, make_admin: bool = False) -> tuple[str, User]:
    email = _email(prefix)
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        reg = await client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": "secret123", "role": role},
        )
        assert reg.status_code == 201, reg.text
        if make_admin:
            async with async_session_factory() as session:
                async with session.begin():
                    u = (
                        await session.execute(select(User).where(User.email == email))
                    ).scalar_one()
                    u.role = UserRole.ADMIN
        login = await client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "secret123"},
        )
        assert login.status_code == 200, login.text
        async with async_session_factory() as session:
            u = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
        return login.json()["access_token"], u


async def _setup_driver(*, prefix: str) -> tuple[str, User, DriverProfile]:
    tok, user = await _setup_user(prefix=prefix, role="driver")
    async with async_session_factory() as session:
        async with session.begin():
            profile = DriverProfile(
                user_id=user.id,
                full_name="Driver M10P5B",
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


async def _setup_trip_fare_payment(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    trip_status: TripStatus = TripStatus.COMPLETED,
    with_fare: bool = True,
    total_paise: int = 22000,
    platform_fee_paise: int = 2000,
    payment_method: PaymentMethod | None = PaymentMethod.ONLINE_GATEWAY,
    payment_status: PaymentStatus = PaymentStatus.CAPTURED,
    captured_paise: int | None = None,
) -> tuple[Trip, TripFare | None, Payment | None]:
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        async with session.begin():
            ride = RideRequest(
                passenger_id=passenger_id,
                pickup_address="100 Market St, San Francisco, CA",
                pickup_latitude=37.7749,
                pickup_longitude=-122.4194,
                pickup_location=make_wgs84_point(-122.4194, 37.7749),
                dropoff_address="200 Mission St, San Francisco, CA",
                dropoff_latitude=37.7849,
                dropoff_longitude=-122.4094,
                dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                ride_type=RideType.STANDARD,
                status=(
                    RideRequestStatus.COMPLETED
                    if trip_status == TripStatus.COMPLETED
                    else RideRequestStatus.REQUESTED
                ),
                expires_at=now + timedelta(minutes=15),
            )
            session.add(ride)
            await session.flush()

            dispatch = RideDispatch(
                ride_request_id=ride.id,
                driver_profile_id=driver_profile_id,
                status=(
                    DispatchStatus.COMPLETED
                    if trip_status == TripStatus.COMPLETED
                    else DispatchStatus.MATCHED
                ),
                assigned_at=now - timedelta(minutes=10),
            )
            session.add(dispatch)
            await session.flush()

            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_id,
                driver_profile_id=driver_profile_id,
                status=trip_status,
                accepted_at=now - timedelta(minutes=8),
                started_at=now - timedelta(minutes=6),
                completed_at=now if trip_status == TripStatus.COMPLETED else None,
            )
            session.add(trip)
            await session.flush()

            fare: TripFare | None = None
            if with_fare:
                fare = TripFare(
                    trip_id=trip.id,
                    ride_type=RideType.STANDARD,
                    currency="INR",
                    distance_source="pickup_dropoff_fallback",
                    waypoint_count=0,
                    actual_distance_meters=5000.0,
                    actual_duration_seconds=600,
                    base_fare_paise=4000,
                    distance_fare_paise=14000,
                    time_fare_paise=2000,
                    platform_fee_paise=platform_fee_paise,
                    cancellation_fee_paise=0,
                    total_amount_paise=total_paise,
                    surge_multiplier=1.00,
                    pricing_snapshot={"provisional": True},
                    finalized_at=now,
                )
                session.add(fare)
                await session.flush()

            payment: Payment | None = None
            if payment_method is not None:
                is_online = payment_method == PaymentMethod.ONLINE_GATEWAY
                cap = (
                    captured_paise
                    if captured_paise is not None
                    else (total_paise if payment_status == PaymentStatus.CAPTURED else 0)
                )
                payment = Payment(
                    trip_id=trip.id,
                    passenger_id=passenger_id,
                    method=payment_method,
                    provider=PaymentProvider.FAKE if is_online else PaymentProvider.CASH,
                    status=payment_status,
                    amount_paise=total_paise,
                    captured_amount_paise=cap,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"pay_{uuid.uuid4().hex}",
                    gateway_order_id=f"order_{uuid.uuid4().hex[:14]}" if is_online else None,
                    gateway_payment_id=f"pay_{uuid.uuid4().hex[:14]}" if is_online else None,
                    paid_at=now if payment_status == PaymentStatus.CAPTURED else None,
                )
                session.add(payment)
                await session.flush()

            return trip, fare, payment


class TestCommissionCalculations:
    def test_rounding_and_validation(self) -> None:
        # 22000 gross - 2000 platform_fee = 20000 commissionable; 20% = 4000; net = 16000
        c1 = calculate_trip_earning(
            gross_fare_paise=22000, platform_fee_paise=2000, commission_bps=2000
        )
        assert c1.commission_paise == 4000
        assert c1.total_platform_take_paise == 6000
        assert c1.driver_net_earning_paise == 16000

        # ROUND_HALF_UP check: commissionable = 1003, bps = 1500 (15%) -> 150.45 -> 150;
        # commissionable = 1005, bps = 1500 -> 150.75 -> 151;
        # commissionable = 1005, bps = 2500 -> 251.25 -> 251;
        # commissionable = 10, bps = 2500 -> 2.5 -> ROUND_HALF_UP -> 3
        c_half = calculate_trip_earning(
            gross_fare_paise=10, platform_fee_paise=0, commission_bps=2500
        )
        assert c_half.commission_paise == 3
        assert c_half.driver_net_earning_paise == 7

        with pytest.raises(ValueError):
            calculate_trip_earning(
                gross_fare_paise=1000, platform_fee_paise=2000, commission_bps=2000
            )


class TestEarningsEligibilityConcurrencyAndCash:
    @pytest.mark.asyncio
    async def test_eligibility_mismatches_and_concurrent_idempotency(self) -> None:
        _, passenger = await _setup_user(prefix="m10p5b_p1", role="passenger")
        _, drv_u, d_prof = await _setup_driver(prefix="m10p5b_d1")
        trip_ids: list[uuid.UUID] = []
        try:
            # 1. Incomplete trip -> ineligible
            t_inc, _, _ = await _setup_trip_fare_payment(
                passenger_id=passenger.id,
                driver_profile_id=d_prof.id,
                trip_status=TripStatus.IN_PROGRESS,
                with_fare=False,
                payment_method=None,
            )
            trip_ids.append(t_inc.id)
            async with async_session_factory() as s:
                async with s.begin():
                    st, ent = await EarningsService(s).record_trip_earning_in_tx(
                        trip_id=t_inc.id
                    )
                    assert st == "ineligible_trip_state"
                    assert ent is None

            # 2. Completed without payment -> missing_payment
            t_nopay, _, _ = await _setup_trip_fare_payment(
                passenger_id=passenger.id,
                driver_profile_id=d_prof.id,
                trip_status=TripStatus.COMPLETED,
                payment_method=None,
            )
            trip_ids.append(t_nopay.id)
            async with async_session_factory() as s:
                async with s.begin():
                    st, _ = await EarningsService(s).record_trip_earning_in_tx(
                        trip_id=t_nopay.id
                    )
                    assert st == "missing_payment"

            # 3. Amount mismatch -> amount_mismatch (no earning created)
            t_mis, _, _ = await _setup_trip_fare_payment(
                passenger_id=passenger.id,
                driver_profile_id=d_prof.id,
                total_paise=22000,
                captured_paise=19000,
            )
            trip_ids.append(t_mis.id)
            async with async_session_factory() as s:
                async with s.begin():
                    st, _ = await EarningsService(s).record_trip_earning_in_tx(
                        trip_id=t_mis.id
                    )
                    assert st == "amount_mismatch"

            # 4. Valid trip + concurrent asyncio.gather -> exactly ONE earning
            t_ok, _, _ = await _setup_trip_fare_payment(
                passenger_id=passenger.id,
                driver_profile_id=d_prof.id,
                total_paise=22000,
                platform_fee_paise=2000,
            )
            trip_ids.append(t_ok.id)

            async def run_earn() -> str:
                async with async_session_factory() as s:
                    async with s.begin():
                        svc = EarningsService(s)
                        await svc.driver_repo.get_by_id_for_update(d_prof.id)
                        st, _ = await svc.record_trip_earning_in_tx(trip_id=t_ok.id)
                        return st

            res = await asyncio.gather(run_earn(), run_earn(), run_earn())
            assert res.count("recorded") == 1
            assert res.count("already_recorded") == 2

            async with async_session_factory() as s:
                rec = await EarningsService(s).reconcile_driver_balance(
                    driver_profile_id=d_prof.id
                )
                assert rec.is_consistent is True
                assert rec.materialized.available_balance_paise == 16000
                assert rec.materialized.lifetime_earned_paise == 16000
        finally:
            await _cleanup([passenger.email, drv_u.email], trip_ids, [d_prof.id])

    @pytest.mark.asyncio
    async def test_capture_before_completion_and_cash_deficit_accounting(self) -> None:
        p_tok, passenger = await _setup_user(prefix="m10p5b_p2", role="passenger")
        d_tok, drv_u, d_prof = await _setup_driver(prefix="m10p5b_d2")
        trip_ids: list[uuid.UUID] = []
        try:
            # 1. Payment captured BEFORE completion -> complete_trip records earning
            # Use identical pickup/dropoff (0m) so FareService finalizes to FARE_STANDARD_MIN_FARE_PAISE (6000)
            expected_min_total = (
                settings.FARE_STANDARD_MIN_FARE_PAISE + settings.FARE_PLATFORM_FEE_PAISE
            )
            t_pre, _, p_pre = await _setup_trip_fare_payment(
                passenger_id=passenger.id,
                driver_profile_id=d_prof.id,
                trip_status=TripStatus.IN_PROGRESS,
                with_fare=False,
                total_paise=expected_min_total,
                payment_method=PaymentMethod.ONLINE_GATEWAY,
                payment_status=PaymentStatus.CAPTURED,
                captured_paise=expected_min_total,
            )
            trip_ids.append(t_pre.id)
            async with async_session_factory() as s:
                async with s.begin():
                    prof = await s.get(DriverProfile, d_prof.id)
                    assert prof is not None
                    prof.availability_status = DriverAvailabilityStatus.ON_TRIP
                    ride_db = await s.get(RideRequest, t_pre.ride_request_id)
                    assert ride_db is not None
                    ride_db.dropoff_latitude = 37.774901
                    ride_db.dropoff_longitude = -122.4194
                    ride_db.dropoff_location = make_wgs84_point(-122.4194, 37.774901)
                    trip_db = await s.get(Trip, t_pre.id)
                    assert trip_db is not None
                    trip_db.started_at = datetime.now(timezone.utc)

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                comp = await client.post(
                    f"/api/v1/trips/{t_pre.id}/complete",
                    headers=_headers(d_tok),
                )
                assert comp.status_code == 200, comp.text

                # Verify driver summary & ledger APIs
                sum_r = await client.get(
                    "/api/v1/drivers/me/earnings/summary",
                    headers=_headers(d_tok),
                )
                assert sum_r.status_code == 200
                assert sum_r.json()["available_balance_paise"] > 0

                # Passenger gets 403
                p_forb = await client.get(
                    "/api/v1/drivers/me/earnings/summary",
                    headers=_headers(p_tok),
                )
                assert p_forb.status_code == 403

            # 2. Cash trip settlement -> debits platform fee + commission (CASH_COMMISSION_DEBIT)
            t_cash, _, _ = await _setup_trip_fare_payment(
                passenger_id=passenger.id,
                driver_profile_id=d_prof.id,
                trip_status=TripStatus.COMPLETED,
                with_fare=True,
                total_paise=102000,
                platform_fee_paise=2000,
                payment_method=None,
            )
            trip_ids.append(t_cash.id)
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                c_res = await client.post(
                    f"/api/v1/trips/{t_cash.id}/payments/cash",
                    headers=_headers(d_tok, "cash-earn-1"),
                    json={"method": "cash"},
                )
                assert c_res.status_code == 201, c_res.text

                # Cash debit = -(2000 + 20% of 100000) = -22000;
                # Check ledger contains CASH_COMMISSION_DEBIT and deficit if negative
                led = await client.get(
                    "/api/v1/drivers/me/earnings/ledger",
                    headers=_headers(d_tok),
                )
                assert led.status_code == 200
                types = [e["entry_type"] for e in led.json()["items"]]
                assert "trip_earning_credit" in types
                assert "cash_commission_debit" in types

            async with async_session_factory() as s:
                rec = await EarningsService(s).reconcile_driver_balance(
                    driver_profile_id=d_prof.id
                )
                assert rec.is_consistent is True
                assert rec.materialized.deficit_paise > 0
                assert rec.materialized.available_balance_paise < 0
        finally:
            await _cleanup([passenger.email, drv_u.email], trip_ids, [d_prof.id])


class TestRefundReversalsAndAdminAdjustments:
    @pytest.mark.asyncio
    async def test_partial_full_refund_reversals_and_post_payout_deficit(self) -> None:
        adm_tok, admin = await _setup_user(prefix="m10p5b_adm", role="passenger", make_admin=True)
        _, passenger = await _setup_user(prefix="m10p5b_p3", role="passenger")
        d_tok, drv_u, d_prof = await _setup_driver(prefix="m10p5b_d3")
        trip_ids: list[uuid.UUID] = []
        event_ids: list[str] = []
        try:
            trip, _, payment = await _setup_trip_fare_payment(
                passenger_id=passenger.id,
                driver_profile_id=d_prof.id,
                total_paise=22000,
                platform_fee_paise=2000,
            )
            trip_ids.append(trip.id)
            assert payment is not None

            # Record original earning (16000)
            async with async_session_factory() as s:
                async with s.begin():
                    svc = EarningsService(s)
                    await svc.driver_repo.get_by_id_for_update(d_prof.id)
                    st, _ = await svc.record_trip_earning_in_tx(trip_id=trip.id)
                    assert st == "recorded"

            # Simulate driver already paid out 16000 (available -> 0) via admin adjustment
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                adj = await client.post(
                    f"/api/v1/admin/drivers/{d_prof.id}/adjustments",
                    headers=_headers(adm_tok, "adj-payout-sim"),
                    json={"amount_paise": -16000, "reason": "Simulated payout"},
                )
                assert adj.status_code == 201

                # Idempotent replay returns 200
                adj_dup = await client.post(
                    f"/api/v1/admin/drivers/{d_prof.id}/adjustments",
                    headers=_headers(adm_tok, "adj-payout-sim"),
                    json={"amount_paise": -16000, "reason": "Simulated payout"},
                )
                assert adj_dup.status_code == 200

                # Non-admin 403, zero amount 422
                adj_forb = await client.post(
                    f"/api/v1/admin/drivers/{d_prof.id}/adjustments",
                    headers=_headers(d_tok, "adj-forb"),
                    json={"amount_paise": 500, "reason": "Not admin"},
                )
                assert adj_forb.status_code == 403
                adj_zero = await client.post(
                    f"/api/v1/admin/drivers/{d_prof.id}/adjustments",
                    headers=_headers(adm_tok, "adj-zero"),
                    json={"amount_paise": 0, "reason": "Zero"},
                )
                assert adj_zero.status_code == 422

                # Partial refund 1 (11000 of 22000 -> 50% -> -8000)
                r1 = await client.post(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(adm_tok, "ref-p5b-1"),
                    json={"amount_paise": 11000, "reason": "Half refund"},
                )
                assert r1.status_code == 201, r1.text

                # Full remaining refund (11000 -> remainder -8000; cumulative == 16000)
                r2 = await client.post(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(adm_tok, "ref-p5b-2"),
                    json={"reason": "Remaining half"},
                )
                assert r2.status_code == 201, r2.text

                # Duplicate refund webhook must not double-reverse
                evt_id = f"evt_p5b_{uuid.uuid4().hex[:10]}"
                event_ids.append(evt_id)
                wh_body = json.dumps(
                    {
                        "event": "refund.processed",
                        "payload": {
                            "refund": {
                                "entity": {
                                    "id": r2.json()["gateway_refund_id"],
                                    "payment_id": payment.gateway_payment_id,
                                    "amount": 11000,
                                    "currency": "INR",
                                    "notes": {
                                        "rideflow_refund_id": build_refund_reference(
                                            uuid.UUID(r2.json()["id"])
                                        )
                                    },
                                }
                            }
                        },
                    }
                ).encode("utf-8")
                wh = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=wh_body,
                    headers={
                        "X-Razorpay-Signature": _sign_webhook(wh_body),
                        "X-Razorpay-Event-Id": evt_id,
                    },
                )
                assert wh.status_code == 200
                assert wh.json()["processing_status"] == "ignored"

                sum_r = await client.get(
                    "/api/v1/drivers/me/earnings/summary",
                    headers=_headers(d_tok),
                )
                assert sum_r.status_code == 200
                assert sum_r.json()["available_balance_paise"] == -16000
                assert sum_r.json()["deficit_paise"] == 16000

            async with async_session_factory() as s:
                rec = await EarningsService(s).reconcile_driver_balance(
                    driver_profile_id=d_prof.id
                )
                assert rec.is_consistent is True
                rev_total = await EarningsService(
                    s
                ).earnings_repo.sum_refund_adjustments_for_payment(payment.id)
                assert rev_total == 16000
        finally:
            await _cleanup(
                [admin.email, passenger.email, drv_u.email],
                trip_ids,
                [d_prof.id],
                event_ids,
            )
