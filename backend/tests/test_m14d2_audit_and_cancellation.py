"""
RideFlow — Milestone 14D.2 Focused Tests:
- FIN-001: Financial Audit Completeness across all Admin financial mutation paths,
  atomic rollback guarantees, idempotent replay safety, and DB immutability.
- FIN-004: Approved monetary policy configuration & validation bounds.
- FIN-005: Cancellation charge settlement (pay + verify + webhook, zero driver share
  credit) and Admin cancellation waiver (audit log, reconciliation false-positive
  exclusion, concurrency & ownership checks).
- FIN-008: Verification that cash-deficit drivers remain eligible for availability
  without new dispatch restrictions.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from pydantic import ValidationError
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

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
from app.modules.fares.cancellation import CancellationChargeService
import app.modules.fares.cancellation as cancellation_module
from app.modules.fares.models import TripFare
import app.modules.payments.audit as audit_module
from app.modules.payments.gateway import FakePaymentGatewayAdapter
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    DiscrepancyCode,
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
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    Refund,
    RefundAttempt,
    RefundStatus,
    WebhookEvent,
)
from app.modules.payments.reconcile import (
    ReconciliationService,
    RefundReconciliationService,
)
from app.modules.payments.reconciliation_audit import (
    FinancialReconciliationDetectionService,
)
from app.modules.payments.refunds import RefundService
from app.modules.payments.router import (
    get_payment_service,
    get_reconciliation_service,
    get_refund_reconciliation_service,
    get_refund_service,
    get_webhook_service,
)
from app.modules.payments.service import PaymentService
from app.modules.payments.webhooks import WebhookService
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
    return f"M14D2-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL14D2-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


def _sign_checkout(order_id: str, payment_id: str) -> str:
    msg = f"{order_id}|{payment_id}".encode("utf-8")
    return hmac.new(
        FakePaymentGatewayAdapter._TEST_SECRET.encode("utf-8"),
        msg,
        hashlib.sha256,
    ).hexdigest()


def _sign_webhook(
    body: bytes, secret: str = FakePaymentGatewayAdapter._TEST_WEBHOOK_SECRET
) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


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


async def _setup_trip_and_optional_payment(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    trip_status: TripStatus = TripStatus.ACCEPTED,
    ride_type: RideType = RideType.STANDARD,
    accepted_at: datetime | None = None,
    payment_method: PaymentMethod | None = None,
    payment_status: PaymentStatus = PaymentStatus.CAPTURED,
    amount_paise: int = 30000,
    gateway_order_id: str | None = None,
    gateway_payment_id: str | None = None,
) -> tuple[RideRequest, Trip, Payment | None]:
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
                ride_type=ride_type,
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
                accepted_at=accepted_at or (now - timedelta(minutes=8)),
                started_at=(
                    now - timedelta(minutes=6)
                    if trip_status in {TripStatus.IN_PROGRESS, TripStatus.COMPLETED}
                    else None
                ),
                completed_at=now if trip_status == TripStatus.COMPLETED else None,
            )
            session.add(trip)
            await session.flush()

            payment: Payment | None = None
            if payment_method is not None:
                is_online = payment_method == PaymentMethod.ONLINE_GATEWAY
                is_captured = payment_status == PaymentStatus.CAPTURED
                payment = Payment(
                    trip_id=trip.id,
                    passenger_id=passenger_id,
                    method=payment_method,
                    provider=PaymentProvider.FAKE if is_online else PaymentProvider.CASH,
                    status=payment_status,
                    amount_paise=amount_paise,
                    captured_amount_paise=amount_paise if is_captured else 0,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"pay_{uuid.uuid4().hex}",
                    gateway_order_id=(
                        gateway_order_id
                        if gateway_order_id is not None
                        else (f"order_{uuid.uuid4().hex[:14]}" if is_online else None)
                    ),
                    gateway_payment_id=(
                        gateway_payment_id
                        if gateway_payment_id is not None
                        else (
                            f"pay_{uuid.uuid4().hex[:14]}"
                            if (is_online and is_captured)
                            else None
                        )
                    ),
                    paid_at=now if is_captured else None,
                )
                session.add(payment)
                await session.flush()
            return ride, trip, payment


async def _cleanup(
    *,
    user_ids: list[uuid.UUID] | None = None,
    driver_ids: list[uuid.UUID] | None = None,
    trip_ids: list[uuid.UUID] | None = None,
    event_ids: list[str] | None = None,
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
            if trip_ids:
                pay_ids_subq = select(Payment.id).where(Payment.trip_id.in_(trip_ids))
                ref_ids_subq = select(Refund.id).where(Refund.trip_id.in_(trip_ids))
                await session.execute(
                    delete(WebhookEvent).where(
                        WebhookEvent.payment_id.in_(pay_ids_subq)
                        | WebhookEvent.refund_id.in_(ref_ids_subq)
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
                    delete(PaymentAttempt).where(
                        PaymentAttempt.payment_id.in_(pay_ids_subq)
                    )
                )
                await session.execute(delete(Payment).where(Payment.trip_id.in_(trip_ids)))
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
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
# 1. FIN-004: Approved Policy Config & Validation Bounds
# ===========================================================================
class TestMonetaryPolicyConfigFIN004:
    def test_approved_monetary_defaults_and_bounds(self) -> None:
        cfg = Settings(_env_file=None, APP_ENV="testing")
        assert cfg.DRIVER_COMMISSION_BPS == 2000
        assert cfg.FARE_CANCEL_GRACE_SECONDS == 120
        assert cfg.FARE_STANDARD_CANCEL_FEE_PAISE == 5000
        assert cfg.FARE_PREMIUM_CANCEL_FEE_PAISE == 8000
        assert cfg.FARE_XL_CANCEL_FEE_PAISE == 10000
        # Provisional payout guardrails preserved
        assert cfg.PAYOUT_MIN_AMOUNT_PAISE == 10000
        assert cfg.PAYOUT_MAX_CASH_DEFICIT_PAISE == 100000

        with pytest.raises(ValidationError):
            Settings(_env_file=None, APP_ENV="testing", FARE_CANCEL_GRACE_SECONDS=-1)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, APP_ENV="testing", FARE_CANCEL_GRACE_SECONDS=3601)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, APP_ENV="testing", FARE_STANDARD_CANCEL_FEE_PAISE=-1)
        with pytest.raises(ValidationError):
            Settings(
                _env_file=None, APP_ENV="testing", FARE_XL_CANCEL_FEE_PAISE=1_000_001
            )
        with pytest.raises(ValidationError):
            Settings(_env_file=None, APP_ENV="testing", DRIVER_COMMISSION_BPS=-1)
        with pytest.raises(ValidationError):
            Settings(_env_file=None, APP_ENV="testing", DRIVER_COMMISSION_BPS=10001)


# ===========================================================================
# 2. FIN-001: Audit Completeness, Atomicity & Immutability
# ===========================================================================
class TestFinancialAuditCompletenessFIN001:
    @pytest.mark.asyncio
    async def test_all_9_admin_mutation_paths_write_atomic_audit_logs(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d2_aud_adm", role="passenger", make_admin=True
        )
        p_tok, pax = await _setup_user(prefix="m14d2_aud_pax", role="passenger")
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d2_aud_drv")
        user_ids = [admin.id, pax.id, drv_u.id]
        driver_ids = [drv_p.id]
        trip_ids: list[uuid.UUID] = []
        run_ids: list[uuid.UUID] = []

        gw = FakePaymentGatewayAdapter()
        monkeypatch.setattr(settings, "PAYOUT_PROVIDER", "fake")
        monkeypatch.setattr(settings, "PAYOUT_FAKE_GATEWAY_ENABLED", True)

        async def _ovr_pay():
            async with async_session_factory() as s:
                yield PaymentService(s, gateway=gw)

        async def _ovr_rec_pay():
            async with async_session_factory() as s:
                yield ReconciliationService(s, gateway=gw)

        async def _ovr_ref():
            async with async_session_factory() as s:
                yield RefundService(s, gateway=gw)

        async def _ovr_rec_ref():
            async with async_session_factory() as s:
                yield RefundReconciliationService(s, gateway=gw)

        app.dependency_overrides[get_payment_service] = _ovr_pay
        app.dependency_overrides[get_reconciliation_service] = _ovr_rec_pay
        app.dependency_overrides[get_refund_service] = _ovr_ref
        app.dependency_overrides[get_refund_reconciliation_service] = _ovr_rec_ref

        try:
            # Trip 1: captured online payment for online refund + payment/refund reconcile
            _, trip_online, pay_online = await _setup_trip_and_optional_payment(
                passenger_id=pax.id,
                driver_profile_id=drv_p.id,
                trip_status=TripStatus.COMPLETED,
                payment_method=PaymentMethod.ONLINE_GATEWAY,
                payment_status=PaymentStatus.CAPTURED,
                amount_paise=40000,
            )
            assert pay_online is not None
            trip_ids.append(trip_online.id)
            gw.register_payment(
                payment_id=pay_online.gateway_payment_id or f"pay_{uuid.uuid4().hex[:12]}",
                order_id=pay_online.gateway_order_id,
                amount_paise=40000,
                status="captured",
            )

            # Trip 2: pending online payment for admin_reconcile_payment
            _, trip_pending, pay_pending = await _setup_trip_and_optional_payment(
                passenger_id=pax.id,
                driver_profile_id=drv_p.id,
                trip_status=TripStatus.COMPLETED,
                payment_method=PaymentMethod.ONLINE_GATEWAY,
                payment_status=PaymentStatus.PENDING,
                amount_paise=25000,
            )
            assert pay_pending is not None
            trip_ids.append(trip_pending.id)
            gw.register_payment(
                payment_id=f"pay_pend_{uuid.uuid4().hex[:10]}",
                order_id=pay_pending.gateway_order_id,
                amount_paise=25000,
                status="captured",
            )

            # Trip 3: captured cash payment for settle_cash_refund
            _, trip_cash, pay_cash = await _setup_trip_and_optional_payment(
                passenger_id=pax.id,
                driver_profile_id=drv_p.id,
                trip_status=TripStatus.COMPLETED,
                payment_method=PaymentMethod.CASH,
                payment_status=PaymentStatus.CAPTURED,
                amount_paise=20000,
            )
            assert pay_cash is not None
            trip_ids.append(trip_cash.id)

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. admin_adjust_balance (+ replay check)
                adj = await client.post(
                    f"/api/v1/admin/drivers/{drv_p.id}/adjustments",
                    headers=_headers(adm_tok, "m14d2-adj-1"),
                    json={"amount_paise": 50000, "reason": "Manual audit credit"},
                )
                assert adj.status_code == 201, adj.text
                adj_rep = await client.post(
                    f"/api/v1/admin/drivers/{drv_p.id}/adjustments",
                    headers=_headers(adm_tok, "m14d2-adj-1"),
                    json={"amount_paise": 50000, "reason": "Manual audit credit"},
                )
                assert adj_rep.status_code == 200

                # 2. verify_payout_method
                pm_res = await client.post(
                    "/api/v1/drivers/me/payout-methods",
                    headers=_headers(d_tok),
                    json={
                        "method_type": "upi",
                        "masked_account": "driver@okicici",
                        "account_holder_name": "Audit Driver",
                        "is_primary": True,
                    },
                )
                assert pm_res.status_code == 201, pm_res.text
                pm_id = pm_res.json()["id"]
                ver_res = await client.post(
                    f"/api/v1/admin/payout-methods/{pm_id}/verify",
                    headers=_headers(adm_tok),
                    json={"status": "verified"},
                )
                assert ver_res.status_code == 200, ver_res.text

                # Create 2 payouts for approve/reconcile vs admin cancel
                p1 = await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_tok, "m14d2-payout-1"),
                    json={"payout_method_id": pm_id, "amount_paise": 15000},
                )
                assert p1.status_code == 201, p1.text
                p1_id = p1.json()["id"]

                p2 = await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers=_headers(d_tok, "m14d2-payout-2"),
                    json={"payout_method_id": pm_id, "amount_paise": 12000},
                )
                assert p2.status_code == 201, p2.text
                p2_id = p2.json()["id"]

                # 3. approve_payout
                app_res = await client.post(
                    f"/api/v1/admin/payouts/{p1_id}/approve",
                    headers=_headers(adm_tok),
                )
                assert app_res.status_code == 200, app_res.text

                # 4. admin_cancel_payout
                can_res = await client.post(
                    f"/api/v1/admin/payouts/{p2_id}/cancel",
                    headers=_headers(adm_tok),
                    json={"reason": "Admin voiding queued payout"},
                )
                assert can_res.status_code == 200, can_res.text

                # 5. admin_reconcile_payout
                rec_p_res = await client.post(
                    f"/api/v1/admin/payouts/{p1_id}/reconcile",
                    headers=_headers(adm_tok),
                )
                assert rec_p_res.status_code == 200, rec_p_res.text

                # 6. create_online_refund
                ref_res = await client.post(
                    f"/api/v1/payments/{pay_online.id}/refunds",
                    headers=_headers(adm_tok, "m14d2-ref-1"),
                    json={"amount_paise": 10000, "reason": "Partial service adjustment"},
                )
                assert ref_res.status_code == 201, ref_res.text
                ref_id = ref_res.json()["id"]

                # 7. admin_reconcile_refund
                rec_r_res = await client.post(
                    f"/api/v1/admin/refunds/{ref_id}/reconcile",
                    headers=_headers(adm_tok),
                )
                assert rec_r_res.status_code == 200, rec_r_res.text

                # 8. settle_cash_refund
                cash_r_res = await client.post(
                    f"/api/v1/trips/{trip_cash.id}/refunds/cash",
                    headers=_headers(adm_tok, "m14d2-cash-ref-1"),
                    json={
                        "amount_paise": 5000,
                        "reason": "Cash fare overcharge refund",
                        "settlement_reference": "M14D2-CASH-1",
                    },
                )
                assert cash_r_res.status_code == 201, cash_r_res.text

                # 9. admin_reconcile_payment
                rec_pay_res = await client.post(
                    f"/api/v1/admin/payments/{pay_pending.id}/reconcile",
                    headers=_headers(adm_tok),
                )
                assert rec_pay_res.status_code == 200, rec_pay_res.text

                # Bonus path: trigger_reconciliation_run (dry_run=True emits 0, live emits 1)
                dry_run_res = await client.post(
                    "/api/v1/admin/reconciliation/runs",
                    headers=_headers(adm_tok),
                    json={"dry_run": True, "lookback_hours": 1, "batch_size": 10},
                )
                assert dry_run_res.status_code == 200, dry_run_res.text

                live_run_res = await client.post(
                    "/api/v1/admin/reconciliation/runs",
                    headers=_headers(adm_tok),
                    json={"dry_run": False, "lookback_hours": 1, "batch_size": 10},
                )
                assert live_run_res.status_code == 201, live_run_res.text
                run_ids.append(uuid.UUID(live_run_res.json()["run_id"]))

            async with async_session_factory() as s:
                logs = (
                    await s.execute(
                        select(FinancialAuditLog).where(
                            FinancialAuditLog.admin_user_id == admin.id
                        )
                    )
                ).scalars().all()
                actions = [log.action for log in logs]
                expected_actions = {
                    "admin_adjust_balance",
                    "verify_payout_method",
                    "approve_payout",
                    "admin_cancel_payout",
                    "admin_reconcile_payout",
                    "create_online_refund",
                    "admin_reconcile_refund",
                    "settle_cash_refund",
                    "admin_reconcile_payment",
                    "trigger_reconciliation_run",
                }
                assert expected_actions.issubset(set(actions)), actions
                # Idempotent replay on admin_adjust_balance wrote only 1 log
                assert actions.count("admin_adjust_balance") == 1
                # Dry-run trigger did NOT write a trigger_reconciliation_run log
                assert actions.count("trigger_reconciliation_run") == 1
                for log in logs:
                    assert log.reason and len(log.reason.strip()) >= 3
                    assert log.before_state is not None
                    assert log.after_state is not None

                # DB immutability trigger rejects UPDATE and DELETE directly
                first_id = logs[0].id
                with pytest.raises(DBAPIError):
                    await s.execute(
                        text(
                            "UPDATE financial_audit_logs SET reason = 'tampered' WHERE id = :id"
                        ),
                        {"id": first_id},
                    )
                await s.rollback()
                with pytest.raises(DBAPIError):
                    await s.execute(
                        text("DELETE FROM financial_audit_logs WHERE id = :id"),
                        {"id": first_id},
                    )
                await s.rollback()
        finally:
            app.dependency_overrides.clear()
            await _cleanup(
                user_ids=user_ids,
                driver_ids=driver_ids,
                trip_ids=trip_ids,
                run_ids=run_ids,
            )

    @pytest.mark.asyncio
    async def test_audit_log_failure_rolls_back_domain_mutation(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d2_rb_adm", role="passenger", make_admin=True
        )
        _, drv_u, drv_p = await _setup_driver(prefix="m14d2_rb_drv")

        def _boom(*args, **kwargs):
            raise RuntimeError("Simulated audit persistence failure")

        monkeypatch.setattr(audit_module, "record_financial_audit_log_in_tx", _boom)

        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                with pytest.raises(RuntimeError, match="Simulated audit"):
                    await client.post(
                        f"/api/v1/admin/drivers/{drv_p.id}/adjustments",
                        headers=_headers(adm_tok, "m14d2-rb-1"),
                        json={"amount_paise": 25000, "reason": "Should rollback cleanly"},
                    )

            async with async_session_factory() as s:
                entries = (
                    await s.execute(
                        select(DriverLedgerEntry).where(
                            DriverLedgerEntry.driver_profile_id == drv_p.id
                        )
                    )
                ).scalars().all()
                assert entries == []
                bal = await s.get(DriverBalance, drv_p.id)
                assert bal is None or bal.available_balance_paise == 0
        finally:
            await _cleanup(user_ids=[admin.id, drv_u.id], driver_ids=[drv_p.id])


# ===========================================================================
# 3. FIN-005: Cancellation Settlement, Waiver, Reconciliation & Concurrency
# ===========================================================================
class TestCancellationSettlementAndWaiverFIN005:
    @pytest.mark.asyncio
    async def test_cancellation_charge_pay_verify_and_webhook_no_driver_credit(
        self,
    ) -> None:
        p_tok, pax = await _setup_user(prefix="m14d2_cc_pax", role="passenger")
        p2_tok, other_pax = await _setup_user(prefix="m14d2_cc_other", role="passenger")
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d2_cc_drv")
        _, adm = await _setup_user(
            prefix="m14d2_cc_adm", role="passenger", make_admin=True
        )
        adm_tok_res = None
        trip_ids: list[uuid.UUID] = []
        event_ids: list[str] = []
        gw = FakePaymentGatewayAdapter()

        async def _ovr_pay():
            async with async_session_factory() as s:
                yield PaymentService(s, gateway=gw)

        async def _ovr_wh():
            async with async_session_factory() as s:
                yield WebhookService(s, gateway=gw)

        app.dependency_overrides[get_payment_service] = _ovr_pay
        app.dependency_overrides[get_webhook_service] = _ovr_wh

        try:
            now = datetime.now(timezone.utc)
            # Trip A: cancel after grace (Standard -> 5000 paise) + pay + verify
            _, trip_a, _ = await _setup_trip_and_optional_payment(
                passenger_id=pax.id,
                driver_profile_id=drv_p.id,
                trip_status=TripStatus.ACCEPTED,
                ride_type=RideType.STANDARD,
                accepted_at=now - timedelta(seconds=180),
            )
            trip_ids.append(trip_a.id)

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                c_a = await client.post(
                    f"/api/v1/trips/{trip_a.id}/cancel",
                    headers=_headers(p_tok),
                    json={"cancellation_reason": "Driver delayed"},
                )
                assert c_a.status_code == 200, c_a.text

                # Now create Trip B after Trip A's ride_request transitioned to cancelled
                _, trip_b, _ = await _setup_trip_and_optional_payment(
                    passenger_id=pax.id,
                    driver_profile_id=drv_p.id,
                    trip_status=TripStatus.ACCEPTED,
                    ride_type=RideType.PREMIUM,
                    accepted_at=now - timedelta(seconds=180),
                )
                trip_ids.append(trip_b.id)

                chg_a = await client.get(
                    f"/api/v1/trips/{trip_a.id}/cancellation-charge",
                    headers=_headers(p_tok),
                )
                assert chg_a.status_code == 200
                chg_a_body = chg_a.json()
                assert chg_a_body["fee_paise"] == 5000
                assert chg_a_body["settlement_status"] == "pending"
                assert chg_a_body["policy_snapshot"]["provisional_policy"] is False
                assert chg_a_body["policy_snapshot"]["policy_version"] == "m14d2_approved"

                # Ownership/role isolation -> 403
                for bad_tok in (p2_tok, d_tok):
                    r_forb = await client.post(
                        f"/api/v1/trips/{trip_a.id}/cancellation-charge/pay",
                        headers=_headers(bad_tok, f"forb-{uuid.uuid4().hex[:8]}"),
                    )
                    assert r_forb.status_code == 403

                # Initiate pay -> 201 + PENDING charge; replay -> 200
                pay_a = await client.post(
                    f"/api/v1/trips/{trip_a.id}/cancellation-charge/pay",
                    headers=_headers(p_tok, "m14d2-pay-a-1"),
                )
                assert pay_a.status_code == 201, pay_a.text
                pay_a_body = pay_a.json()
                assert pay_a_body["cancellation_charge"]["settlement_status"] == "pending"
                assert pay_a_body["payment"]["amount_paise"] == 5000
                order_a = pay_a_body["checkout_order_id"]
                assert order_a

                pay_a_rep = await client.post(
                    f"/api/v1/trips/{trip_a.id}/cancellation-charge/pay",
                    headers=_headers(p_tok, "m14d2-pay-a-1"),
                )
                assert pay_a_rep.status_code == 200
                assert pay_a_rep.json()["payment"]["id"] == pay_a_body["payment"]["id"]

                # Verify checkout capture -> SETTLED + payment_id linked
                gw_pay_a = f"pay_cc_{uuid.uuid4().hex[:10]}"
                gw.register_payment(
                    payment_id=gw_pay_a,
                    order_id=order_a,
                    amount_paise=5000,
                    status="captured",
                )
                ver_a = await client.post(
                    f"/api/v1/trips/{trip_a.id}/payments/verify",
                    headers=_headers(p_tok),
                    json={
                        "razorpay_order_id": order_a,
                        "razorpay_payment_id": gw_pay_a,
                        "razorpay_signature": _sign_checkout(order_a, gw_pay_a),
                    },
                )
                assert ver_a.status_code == 200, ver_a.text
                assert ver_a.json()["status"] == "captured"

                chg_a_after = await client.get(
                    f"/api/v1/trips/{trip_a.id}/cancellation-charge",
                    headers=_headers(p_tok),
                )
                assert chg_a_after.status_code == 200
                assert chg_a_after.json()["settlement_status"] == "settled"
                assert chg_a_after.json()["payment_id"] == pay_a_body["payment"]["id"]

                # Already settled -> 409 on new pay
                pay_again = await client.post(
                    f"/api/v1/trips/{trip_a.id}/cancellation-charge/pay",
                    headers=_headers(p_tok, "m14d2-pay-a-2"),
                )
                assert pay_again.status_code == 409

                # Trip B: failure (502), timeout (504), then retry + webhook settlement
                c_b = await client.post(
                    f"/api/v1/trips/{trip_b.id}/cancel",
                    headers=_headers(p_tok),
                    json={"cancellation_reason": "Plans changed"},
                )
                assert c_b.status_code == 200

                gw.mode = "failure"
                fail_b = await client.post(
                    f"/api/v1/trips/{trip_b.id}/cancellation-charge/pay",
                    headers=_headers(p_tok, "m14d2-pay-b-fail"),
                )
                assert fail_b.status_code == 502

                gw.mode = "timeout"
                to_b = await client.post(
                    f"/api/v1/trips/{trip_b.id}/cancellation-charge/pay",
                    headers=_headers(p_tok, "m14d2-pay-b-to"),
                )
                assert to_b.status_code == 504

                # Same-key recovery with gateway back online works without duplicate charge/payment
                gw.mode = "success"
                ok_b = await client.post(
                    f"/api/v1/trips/{trip_b.id}/cancellation-charge/pay",
                    headers=_headers(p_tok, "m14d2-pay-b-to"),
                )
                assert ok_b.status_code == 200, ok_b.text
                order_b = ok_b.json()["checkout_order_id"]
                pay_b_id = ok_b.json()["payment"]["id"]
                assert order_b

                # Settle Trip B via webhook payment.captured
                evt_id = f"evt_m14d2_{uuid.uuid4().hex[:10]}"
                event_ids.append(evt_id)
                wh_body = json.dumps(
                    {
                        "event": "payment.captured",
                        "payload": {
                            "payment": {
                                "entity": {
                                    "id": f"pay_wh_{uuid.uuid4().hex[:10]}",
                                    "order_id": order_b,
                                    "amount": 8000,
                                    "currency": "INR",
                                    "status": "captured",
                                    "captured": True,
                                }
                            }
                        },
                    }
                ).encode("utf-8")
                wh_res = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=wh_body,
                    headers={
                        "X-Razorpay-Signature": _sign_webhook(wh_body),
                        "X-Razorpay-Event-Id": evt_id,
                    },
                )
                assert wh_res.status_code == 200, wh_res.text
                assert wh_res.json()["processing_status"] == "processed"

                chg_b_after = await client.get(
                    f"/api/v1/trips/{trip_b.id}/cancellation-charge",
                    headers=_headers(p_tok),
                )
                assert chg_b_after.status_code == 200
                assert chg_b_after.json()["settlement_status"] == "settled"
                assert chg_b_after.json()["payment_id"] == pay_b_id

            # Confirm ZERO driver cancellation share / ledger credits were emitted
            async with async_session_factory() as s:
                ledger_rows = (
                    await s.execute(
                        select(DriverLedgerEntry).where(
                            DriverLedgerEntry.driver_profile_id == drv_p.id
                        )
                    )
                ).scalars().all()
                assert ledger_rows == []
        finally:
            app.dependency_overrides.clear()
            await _cleanup(
                user_ids=[pax.id, other_pax.id, drv_u.id, adm.id],
                driver_ids=[drv_p.id],
                trip_ids=trip_ids,
                event_ids=event_ids,
            )

    @pytest.mark.asyncio
    async def test_admin_waive_reconciliation_safety_and_pay_vs_waive_race(
        self,
    ) -> None:
        adm_tok, admin = await _setup_user(
            prefix="m14d2_wv_adm", role="passenger", make_admin=True
        )
        p_tok, pax = await _setup_user(prefix="m14d2_wv_pax", role="passenger")
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d2_wv_drv")
        trip_ids: list[uuid.UUID] = []
        run_ids: list[uuid.UUID] = []
        gw = FakePaymentGatewayAdapter()

        async def _ovr_pay():
            async with async_session_factory() as s:
                yield PaymentService(s, gateway=gw)

        app.dependency_overrides[get_payment_service] = _ovr_pay

        try:
            now = datetime.now(timezone.utc)
            _, trip_w, _ = await _setup_trip_and_optional_payment(
                passenger_id=pax.id,
                driver_profile_id=drv_p.id,
                trip_status=TripStatus.ACCEPTED,
                ride_type=RideType.XL,
                accepted_at=now - timedelta(seconds=200),
            )
            trip_ids.append(trip_w.id)

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_w.id}/cancel",
                        headers=_headers(p_tok),
                        json={"cancellation_reason": "Driver unreachable"},
                    )
                ).status_code == 200

                _, trip_race, _ = await _setup_trip_and_optional_payment(
                    passenger_id=pax.id,
                    driver_profile_id=drv_p.id,
                    trip_status=TripStatus.ACCEPTED,
                    ride_type=RideType.STANDARD,
                    accepted_at=now - timedelta(seconds=200),
                )
                trip_ids.append(trip_race.id)

                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_race.id}/cancel",
                        headers=_headers(p_tok),
                        json={"cancellation_reason": "Driver unreachable"},
                    )
                ).status_code == 200

                # Non-admin -> 403; short reason -> 422
                for bad_tok in (p_tok, d_tok):
                    r_403 = await client.post(
                        f"/api/v1/admin/trips/{trip_w.id}/cancellation-charge/waive",
                        headers=_headers(bad_tok, "m14d2-wv-403"),
                        json={"reason": "Customer service goodwill waiver"},
                    )
                    assert r_403.status_code == 403

                r_422 = await client.post(
                    f"/api/v1/admin/trips/{trip_w.id}/cancellation-charge/waive",
                    headers=_headers(adm_tok, "m14d2-wv-422"),
                    json={"reason": "short"},
                )
                assert r_422.status_code == 422

                # Admin waive happy path + idempotent replay + different-reason conflict
                wv_reason = "Verified driver GPS stall prior to cancellation"
                r_wv = await client.post(
                    f"/api/v1/admin/trips/{trip_w.id}/cancellation-charge/waive",
                    headers=_headers(adm_tok, "m14d2-wv-1"),
                    json={"reason": wv_reason},
                )
                assert r_wv.status_code == 200, r_wv.text
                assert r_wv.json()["settlement_status"] == "waived"
                assert r_wv.json()["fee_paise"] == 10000
                assert r_wv.json()["policy_snapshot"]["admin_waived"] is True

                r_wv_rep = await client.post(
                    f"/api/v1/admin/trips/{trip_w.id}/cancellation-charge/waive",
                    headers=_headers(adm_tok, "m14d2-wv-1"),
                    json={"reason": wv_reason},
                )
                assert r_wv_rep.status_code == 200

                r_wv_diff = await client.post(
                    f"/api/v1/admin/trips/{trip_w.id}/cancellation-charge/waive",
                    headers=_headers(adm_tok, "m14d2-wv-1"),
                    json={"reason": "Different reason same idempotency key"},
                )
                assert r_wv_diff.status_code == 409

                # New key after already waived -> 409; passenger pay after waived -> 409
                r_wv_again = await client.post(
                    f"/api/v1/admin/trips/{trip_w.id}/cancellation-charge/waive",
                    headers=_headers(adm_tok, "m14d2-wv-2"),
                    json={"reason": "Second attempt"},
                )
                assert r_wv_again.status_code == 409

                r_pay_waived = await client.post(
                    f"/api/v1/trips/{trip_w.id}/cancellation-charge/pay",
                    headers=_headers(p_tok, "m14d2-pay-after-waive"),
                )
                assert r_pay_waived.status_code == 409

                # Reconciliation detection must NOT report CANCELLATION_CHARGE_MISMATCH
                async with async_session_factory() as s:
                    det = FinancialReconciliationDetectionService(s)
                    report = await det.run_detection(
                        triggered_by_user_id=admin.id,
                        dry_run=False,
                        lookback_hours=1,
                        batch_size=50,
                        grace_seconds=0,
                    )
                    if report.run_id is not None:
                        run_ids.append(report.run_id)
                    mismatch_ids = [
                        f.entity_id
                        for f in report.findings
                        if f.discrepancy_code == DiscrepancyCode.CANCELLATION_CHARGE_MISMATCH
                    ]
                    assert r_wv.json()["id"] not in mismatch_ids

                # Concurrent pay vs waive race -> one succeeds (201/200), other gets 409
                res_pay, res_waive = await asyncio.gather(
                    client.post(
                        f"/api/v1/trips/{trip_race.id}/cancellation-charge/pay",
                        headers=_headers(p_tok, "m14d2-race-pay"),
                    ),
                    client.post(
                        f"/api/v1/admin/trips/{trip_race.id}/cancellation-charge/waive",
                        headers=_headers(adm_tok, "m14d2-race-waive"),
                        json={"reason": "Concurrent admin goodwill waiver"},
                    ),
                )
                assert sorted([res_pay.status_code, res_waive.status_code]) in (
                    [200, 409],
                    [201, 409],
                )
        finally:
            app.dependency_overrides.clear()
            await _cleanup(
                user_ids=[admin.id, pax.id, drv_u.id],
                driver_ids=[drv_p.id],
                trip_ids=trip_ids,
                run_ids=run_ids,
            )


# ===========================================================================
# 4. FIN-008: Cash-Deficit Driver Remains Eligible (No New Dispatch Blocker)
# ===========================================================================
class TestCashDeficitReviewFIN008:
    @pytest.mark.asyncio
    async def test_cash_deficit_does_not_block_driver_availability(self) -> None:
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d2_fin008")
        try:
            async with async_session_factory() as s:
                async with s.begin():
                    prof = await s.get(DriverProfile, drv_p.id)
                    assert prof is not None
                    prof.availability_status = DriverAvailabilityStatus.OFFLINE
                    s.add(
                        DriverBalance(
                            driver_profile_id=drv_p.id,
                            currency="INR",
                            lifetime_earned_paise=0,
                            pending_earnings_paise=0,
                            available_balance_paise=-250000,
                            reserved_payout_paise=0,
                            settled_payout_paise=0,
                        )
                    )

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                avail = await client.get(
                    "/api/v1/drivers/me/availability",
                    headers=_headers(d_tok),
                )
                assert avail.status_code == 200, avail.text
                assert avail.json()["blockers"] == []

                go_online = await client.patch(
                    "/api/v1/drivers/me/availability",
                    headers=_headers(d_tok),
                    json={"availability_status": "online"},
                )
                assert go_online.status_code == 200, go_online.text
                assert go_online.json()["availability_status"] == "online"
        finally:
            await _cleanup(user_ids=[drv_u.id], driver_ids=[drv_p.id])
