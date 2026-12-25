"""
RideFlow — Milestone 10 Phase 4B Comprehensive Tests:
RefundService, At-Most-Once Gateway Submission, Refund Reconciliation,
Refund Webhooks, CancellationChargeService & Cash Refund APIs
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
from app.modules.payments.gateway import (
    FakePaymentGatewayAdapter,
    GatewayRefundResult,
)
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    Payment,
    PaymentAttempt,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    Refund,
    RefundAttempt,
    RefundStatus,
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.modules.payments.reconcile import (
    RefundReconciliationService,
    reconcile_pending_refunds,
)
from app.modules.payments.refunds import (
    RefundLeaseError,
    RefundService,
    build_refund_reference,
)
from app.modules.payments.schemas import CashRefundRequest, RefundCreateRequest
from app.modules.payments.service import (
    PaymentGatewayRejectedError,
    PaymentGatewayUncertainError,
    PaymentStateConflictError,
    UnauthorizedPaymentAccessError,
)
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
    return f"M10P4B-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL104B-{uuid.uuid4().hex[:8].upper()}"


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
    event_ids: list[str] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if event_ids:
                await session.execute(
                    delete(WebhookEvent).where(WebhookEvent.event_id.in_(event_ids))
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
                from sqlalchemy import text
                from app.modules.payments.models import FinancialAuditLog

                normalized = [e.strip().lower() for e in emails]
                u_ids_subq = select(User.id).where(User.email.in_(normalized))
                await session.execute(
                    text("ALTER TABLE financial_audit_logs DISABLE TRIGGER trg_financial_audit_logs_immutable")
                )
                try:
                    await session.execute(
                        delete(FinancialAuditLog).where(FinancialAuditLog.admin_user_id.in_(u_ids_subq))
                    )
                finally:
                    await session.execute(
                        text("ALTER TABLE financial_audit_logs ENABLE TRIGGER trg_financial_audit_logs_immutable")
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
                full_name="Driver M10P4B",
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


async def _setup_trip_and_payment(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    trip_status: TripStatus = TripStatus.COMPLETED,
    ride_type: RideType = RideType.STANDARD,
    accepted_at: datetime | None = None,
    payment_method: PaymentMethod | None = PaymentMethod.ONLINE_GATEWAY,
    amount_paise: int = 30000,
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
                started_at=(now - timedelta(minutes=6)) if trip_status in {TripStatus.IN_PROGRESS, TripStatus.COMPLETED} else None,
                completed_at=now if trip_status == TripStatus.COMPLETED else None,
            )
            session.add(trip)
            await session.flush()

            payment: Payment | None = None
            if payment_method is not None:
                is_online = payment_method == PaymentMethod.ONLINE_GATEWAY
                payment = Payment(
                    trip_id=trip.id,
                    passenger_id=passenger_id,
                    method=payment_method,
                    provider=PaymentProvider.FAKE if is_online else PaymentProvider.CASH,
                    status=PaymentStatus.CAPTURED,
                    amount_paise=amount_paise,
                    captured_amount_paise=amount_paise,
                    refunded_amount_paise=0,
                    currency="INR",
                    idempotency_key=f"pay_{uuid.uuid4().hex}",
                    gateway_order_id=f"order_{uuid.uuid4().hex[:14]}" if is_online else None,
                    gateway_payment_id=f"pay_{uuid.uuid4().hex[:14]}" if is_online else None,
                    paid_at=now,
                )
                session.add(payment)
                await session.flush()
            return ride, trip, payment


class CountingFakeGateway(FakePaymentGatewayAdapter):
    """Fake gateway that counts `create_refund` calls to verify at-most-once submission."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.create_refund_calls = 0

    async def create_refund(self, **kwargs) -> GatewayRefundResult:
        self.create_refund_calls += 1
        return await super().create_refund(**kwargs)


class TestRefundServiceAndAtMostOnce:
    @pytest.mark.asyncio
    async def test_partial_and_full_refunds_and_idempotency(self) -> None:
        admin_tok, admin = await _setup_user(prefix="m10p4_adm", role="passenger", make_admin=True)
        p_tok, passenger = await _setup_user(prefix="m10p4_p", role="passenger")
        _, other_passenger = await _setup_user(prefix="m10p4_other", role="passenger")
        _, _, d_prof = await _setup_driver(prefix="m10p4_d")
        _, trip, payment = await _setup_trip_and_payment(
            passenger_id=passenger.id,
            driver_profile_id=d_prof.id,
            amount_paise=30000,
        )
        assert payment is not None
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Non-admin cannot initiate refund
                forbidden = await client.post(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(p_tok, "idem-p-1"),
                    json={"amount_paise": 10000, "reason": "Unauthorized"},
                )
                assert forbidden.status_code == 403

                # Partial refund #1 (10000 of 30000)
                r1 = await client.post(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(admin_tok, "idem-r1"),
                    json={"amount_paise": 10000, "reason": "Partial adjustment"},
                )
                assert r1.status_code == 201, r1.text
                d1 = r1.json()
                assert d1["status"] == "succeeded"
                assert d1["amount_paise"] == 10000

                # Idempotent replay returns 200 and does NOT double-increment
                r1_dup = await client.post(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(admin_tok, "idem-r1"),
                    json={"amount_paise": 10000, "reason": "Partial adjustment"},
                )
                assert r1_dup.status_code == 200
                assert r1_dup.json()["id"] == d1["id"]

                # Full remaining refund (omitted amount_paise -> 20000)
                r2 = await client.post(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(admin_tok, "idem-r2"),
                    json={"reason": "Remaining refund"},
                )
                assert r2.status_code == 201, r2.text
                assert r2.json()["amount_paise"] == 20000

                # Over-refund rejected (409)
                r3 = await client.post(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(admin_tok, "idem-r3"),
                    json={"amount_paise": 1, "reason": "Too much"},
                )
                assert r3.status_code == 409

                # Ownership & IDOR checks
                g_pass = await client.get(
                    f"/api/v1/refunds/{d1['id']}",
                    headers=_headers(p_tok),
                )
                assert g_pass.status_code == 200
                other_tok, _ = await _setup_user(prefix="m10p4_o2", role="passenger")
                try:
                    g_other = await client.get(
                        f"/api/v1/refunds/{d1['id']}",
                        headers=_headers(other_tok),
                    )
                    assert g_other.status_code == 403
                    list_other = await client.get(
                        f"/api/v1/payments/{payment.id}/refunds",
                        headers=_headers(other_tok),
                    )
                    assert list_other.status_code == 403
                finally:
                    await _cleanup([other_tok if False else ""])

                list_pass = await client.get(
                    f"/api/v1/payments/{payment.id}/refunds",
                    headers=_headers(p_tok),
                )
                assert list_pass.status_code == 200
                assert list_pass.json()["total"] == 2
                assert len(list_pass.json()["items"]) == 2

            async with async_session_factory() as session:
                p_db = await session.get(Payment, payment.id)
                assert p_db is not None
                assert p_db.refunded_amount_paise == 30000
                assert p_db.status == PaymentStatus.REFUNDED
        finally:
            await _cleanup(
                [admin.email, passenger.email, other_passenger.email], [trip.id]
            )

    @pytest.mark.asyncio
    async def test_concurrent_over_refund_prevention(self) -> None:
        _, admin = await _setup_user(prefix="m10p4_cadm", role="passenger", make_admin=True)
        _, passenger = await _setup_user(prefix="m10p4_cp", role="passenger")
        _, _, d_prof = await _setup_driver(prefix="m10p4_cd")
        _, trip, payment = await _setup_trip_and_payment(
            passenger_id=passenger.id,
            driver_profile_id=d_prof.id,
            amount_paise=20000,
        )
        assert payment is not None
        try:
            async def attempt(idx: int) -> str:
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as _:
                    pass
                async with async_session_factory() as s:
                    svc = RefundService(s, gateway=CountingFakeGateway())
                    try:
                        await svc.create_online_refund(
                            current_user=admin,
                            payment_id=payment.id,
                            idempotency_key=f"conc-{idx}",
                            payload=RefundCreateRequest(
                                amount_paise=15000, reason="Concurrent test"
                            ),
                        )
                        return "ok"
                    except PaymentStateConflictError:
                        return "conflict"

            results = await asyncio.gather(attempt(1), attempt(2))
            assert sorted(results) == ["conflict", "ok"]
            async with async_session_factory() as session:
                p_db = await session.get(Payment, payment.id)
                assert p_db is not None
                assert p_db.refunded_amount_paise == 15000
                assert p_db.status == PaymentStatus.PARTIALLY_REFUNDED
        finally:
            await _cleanup([admin.email, passenger.email], [trip.id])

    @pytest.mark.asyncio
    async def test_at_most_once_marker_rejection_and_crash_recovery(self) -> None:
        _, admin = await _setup_user(prefix="m10p4_madm", role="passenger", make_admin=True)
        _, passenger = await _setup_user(prefix="m10p4_mp", role="passenger")
        _, _, d_prof = await _setup_driver(prefix="m10p4_md")
        _, trip, payment = await _setup_trip_and_payment(
            passenger_id=passenger.id,
            driver_profile_id=d_prof.id,
            amount_paise=25000,
        )
        assert payment is not None
        try:
            # 1. Rejection preserves marker and releases reservation
            gw_fail = CountingFakeGateway(mode="failure")
            async with async_session_factory() as s:
                svc = RefundService(s, gateway=gw_fail)
                with pytest.raises(PaymentGatewayRejectedError):
                    await svc.create_online_refund(
                        current_user=admin,
                        payment_id=payment.id,
                        idempotency_key="rej-1",
                        payload=RefundCreateRequest(amount_paise=10000, reason="rej"),
                    )
            assert gw_fail.create_refund_calls == 1
            async with async_session_factory() as s:
                ref_fail = (
                    await s.execute(
                        select(Refund).where(Refund.idempotency_key == "rej-1")
                    )
                ).scalar_one()
                assert ref_fail.status == RefundStatus.FAILED
                assert ref_fail.gateway_submission_started_at is not None

            # 2. Crash immediately BEFORE HTTP create_refund: marker is committed,
            # zero create_refund calls made, subsequent recovery uses read-only lookup only!
            gw_crash = CountingFakeGateway(mode="success")
            async with async_session_factory() as s:
                svc = RefundService(s, gateway=gw_crash)
                with pytest.raises(RuntimeError, match="before HTTP"):
                    await svc.create_online_refund(
                        current_user=admin,
                        payment_id=payment.id,
                        idempotency_key="crash-pre-1",
                        payload=RefundCreateRequest(amount_paise=5000, reason="crash pre"),
                        simulate_crash_before_http=True,
                    )
            assert gw_crash.create_refund_calls == 0

            # Expire creation lease and backdate attempt past cooldown; retry must NOT call create_refund
            async with async_session_factory() as s:
                async with s.begin():
                    ref_pre = (
                        await s.execute(
                            select(Refund).where(Refund.idempotency_key == "crash-pre-1")
                        )
                    ).scalar_one()
                    assert ref_pre.gateway_submission_started_at is not None
                    ref_pre.creation_lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
                    await s.execute(
                        text(
                            "UPDATE refund_attempts SET created_at = :old WHERE refund_id = :rid"
                        ),
                        {
                            "old": datetime.now(timezone.utc) - timedelta(seconds=120),
                            "rid": ref_pre.id,
                        },
                    )

            async with async_session_factory() as s:
                svc = RefundService(s, gateway=gw_crash)
                with pytest.raises(PaymentGatewayUncertainError):
                    await svc.create_online_refund(
                        current_user=admin,
                        payment_id=payment.id,
                        idempotency_key="crash-pre-1",
                        payload=RefundCreateRequest(amount_paise=5000, reason="crash pre"),
                    )
            assert gw_crash.create_refund_calls == 0

            # 3. Crash immediately AFTER HTTP create_refund (gateway succeeded, DB didn't persist)
            gw_post = CountingFakeGateway(mode="success")
            async with async_session_factory() as s:
                svc = RefundService(s, gateway=gw_post)
                with pytest.raises(RuntimeError, match="after HTTP"):
                    await svc.create_online_refund(
                        current_user=admin,
                        payment_id=payment.id,
                        idempotency_key="crash-post-1",
                        payload=RefundCreateRequest(amount_paise=7000, reason="crash post"),
                        simulate_crash_after_http=True,
                    )
            assert gw_post.create_refund_calls == 1

            async with async_session_factory() as s:
                async with s.begin():
                    ref_post = (
                        await s.execute(
                            select(Refund).where(Refund.idempotency_key == "crash-post-1")
                        )
                    ).scalar_one()
                    ref_post.creation_lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
                    await s.execute(
                        text(
                            "UPDATE refund_attempts SET created_at = :old WHERE refund_id = :rid"
                        ),
                        {
                            "old": datetime.now(timezone.utc) - timedelta(seconds=120),
                            "rid": ref_post.id,
                        },
                    )

            async with async_session_factory() as s:
                svc = RefundService(s, gateway=gw_post)
                res, created = await svc.create_online_refund(
                    current_user=admin,
                    payment_id=payment.id,
                    idempotency_key="crash-post-1",
                    payload=RefundCreateRequest(amount_paise=7000, reason="crash post"),
                )
                assert created is False
                assert res.status == RefundStatus.SUCCEEDED
                assert gw_post.create_refund_calls == 1  # NO second create_refund!
        finally:
            await _cleanup([admin.email, passenger.email], [trip.id])


class TestRefundReconciliationAndWebhooks:
    @pytest.mark.asyncio
    async def test_reconciliation_zero_one_multiple_and_lease_fencing(self) -> None:
        _, admin = await _setup_user(prefix="m10p4_radm", role="passenger", make_admin=True)
        _, passenger = await _setup_user(prefix="m10p4_rp", role="passenger")
        _, _, d_prof = await _setup_driver(prefix="m10p4_rd")
        _, trip, payment = await _setup_trip_and_payment(
            passenger_id=passenger.id,
            driver_profile_id=d_prof.id,
            amount_paise=25000,
        )
        assert payment is not None
        try:
            gw = CountingFakeGateway(mode="timeout")
            async with async_session_factory() as s:
                svc = RefundService(s, gateway=gw)
                with pytest.raises(PaymentGatewayUncertainError):
                    await svc.create_online_refund(
                        current_user=admin,
                        payment_id=payment.id,
                        idempotency_key="rec-1",
                        payload=RefundCreateRequest(amount_paise=10000, reason="rec"),
                    )

            async with async_session_factory() as s:
                ref = (
                    await s.execute(select(Refund).where(Refund.idempotency_key == "rec-1"))
                ).scalar_one()
                ref_id = ref.id

            # Backdate attempts past cooldown so reconciliation runs lookup
            async with async_session_factory() as s:
                async with s.begin():
                    await s.execute(
                        text(
                            "UPDATE refund_attempts SET created_at = :old WHERE refund_id = :rid"
                        ),
                        {
                            "old": datetime.now(timezone.utc) - timedelta(seconds=120),
                            "rid": ref_id,
                        },
                    )

            # 0 matches -> uncertain, never calls create_refund, retains reservation
            gw.mode = "success"
            async with async_session_factory() as s:
                rsvc = RefundReconciliationService(s, gateway=gw)
                r0 = await rsvc.reconcile_refund(refund_id=ref_id)
                assert r0.outcome == "uncertain"
                assert gw.create_refund_calls == 1

            # Exhaust max_attempts -> manual_review_required = True, balance stays reserved
            async with async_session_factory() as s:
                async with s.begin():
                    r_db = await s.get(Refund, ref_id)
                    assert r_db is not None
                    r_db.reconcile_attempts = settings.PAYMENT_REFUND_RECONCILE_MAX_ATTEMPTS - 1
                    await s.execute(
                        text(
                            "UPDATE refund_attempts SET created_at = :old WHERE refund_id = :rid"
                        ),
                        {
                            "old": datetime.now(timezone.utc) - timedelta(seconds=120),
                            "rid": ref_id,
                        },
                    )
            async with async_session_factory() as s:
                rsvc = RefundReconciliationService(s, gateway=gw)
                rmax = await rsvc.reconcile_refund(refund_id=ref_id)
                assert rmax.outcome == "manual_review"
                assert rmax.refund.manual_review_required is True

            # Reset manual_review and register >1 matching refunds -> manual_review
            async with async_session_factory() as s:
                async with s.begin():
                    r_db = await s.get(Refund, ref_id)
                    assert r_db is not None
                    r_db.manual_review_required = False
                    r_db.reconcile_attempts = 1
                    await s.execute(
                        text(
                            "UPDATE refund_attempts SET created_at = :old WHERE refund_id = :rid"
                        ),
                        {
                            "old": datetime.now(timezone.utc) - timedelta(seconds=120),
                            "rid": ref_id,
                        },
                    )
            gw.register_refund(
                refund_id="rfnd_dup_1",
                payment_id=payment.gateway_payment_id or "",
                amount_paise=10000,
                rideflow_refund_ref=build_refund_reference(ref_id),
            )
            gw.register_refund(
                refund_id="rfnd_dup_2",
                payment_id=payment.gateway_payment_id or "",
                amount_paise=10000,
                rideflow_refund_ref=build_refund_reference(ref_id),
            )
            async with async_session_factory() as s:
                rsvc = RefundReconciliationService(s, gateway=gw)
                rmult = await rsvc.reconcile_refund(refund_id=ref_id)
                assert rmult.outcome == "manual_review"

            # Expired reconcile lease fence test
            async with async_session_factory() as s:
                async with s.begin():
                    r_db = await s.get(Refund, ref_id)
                    assert r_db is not None
                    r_db.manual_review_required = False
                    expired_tok = uuid.uuid4()
                    r_db.reconcile_lease_token = expired_tok
                    r_db.reconcile_lease_expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
            async with async_session_factory() as s:
                rsvc = RefundReconciliationService(s, gateway=gw)
                with pytest.raises(RefundLeaseError):
                    await rsvc._reconcile_claimed_refund(
                        refund_id=ref_id, lease_token=expired_tok
                    )
        finally:
            await _cleanup([admin.email, passenger.email], [trip.id])

    @pytest.mark.asyncio
    async def test_refund_webhooks_duplicate_out_of_order_and_conflict(self) -> None:
        _, admin = await _setup_user(prefix="m10p4_wadm", role="passenger", make_admin=True)
        _, passenger = await _setup_user(prefix="m10p4_wp", role="passenger")
        _, _, d_prof = await _setup_driver(prefix="m10p4_wd")
        _, trip, payment = await _setup_trip_and_payment(
            passenger_id=passenger.id,
            driver_profile_id=d_prof.id,
            amount_paise=25000,
        )
        assert payment is not None
        event_ids: list[str] = []
        try:
            gw = CountingFakeGateway(mode="timeout")
            async with async_session_factory() as s:
                svc = RefundService(s, gateway=gw)
                with pytest.raises(PaymentGatewayUncertainError):
                    await svc.create_online_refund(
                        current_user=admin,
                        payment_id=payment.id,
                        idempotency_key="wh-ref-1",
                        payload=RefundCreateRequest(amount_paise=12000, reason="wh"),
                    )

            async with async_session_factory() as s:
                ref = (
                    await s.execute(select(Refund).where(Refund.idempotency_key == "wh-ref-1"))
                ).scalar_one()
                ref_id = ref.id

            rf_ref = build_refund_reference(ref_id)

            async def send_wh(evt_id: str, evt_type: str, rfnd_id: str) -> str:
                event_ids.append(evt_id)
                body = json.dumps(
                    {
                        "event": evt_type,
                        "payload": {
                            "refund": {
                                "entity": {
                                    "id": rfnd_id,
                                    "payment_id": payment.gateway_payment_id,
                                    "amount": 12000,
                                    "currency": "INR",
                                    "notes": {"rideflow_refund_id": rf_ref},
                                }
                            }
                        },
                    }
                ).encode("utf-8")
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    resp = await client.post(
                        "/api/v1/webhooks/razorpay",
                        content=body,
                        headers={
                            "X-Razorpay-Signature": _sign_webhook(body),
                            "X-Razorpay-Event-Id": evt_id,
                        },
                    )
                    assert resp.status_code == 200, resp.text
                    return resp.json()["processing_status"]

            # 1. refund.processed arrives before Tx 2 -> SUCCEEDED & increments once
            assert await send_wh(f"evt_{uuid.uuid4().hex[:10]}", "refund.processed", "rfnd_wh_1") == "processed"
            # 2. Duplicate refund.processed -> ignored, no double increment
            assert await send_wh(f"evt_{uuid.uuid4().hex[:10]}", "refund.processed", "rfnd_wh_1") == "ignored"
            # 3. Out-of-order refund.created -> ignored
            assert await send_wh(f"evt_{uuid.uuid4().hex[:10]}", "refund.created", "rfnd_wh_1") == "ignored"
            # 4. Conflicting gateway_refund_id -> failed (manual review)
            assert await send_wh(f"evt_{uuid.uuid4().hex[:10]}", "refund.processed", "rfnd_wh_CONFLICT") == "failed"

            async with async_session_factory() as s:
                p_db = await s.get(Payment, payment.id)
                r_db = await s.get(Refund, ref_id)
                assert p_db is not None and r_db is not None
                assert p_db.refunded_amount_paise == 12000
                assert p_db.status == PaymentStatus.PARTIALLY_REFUNDED
                assert r_db.status == RefundStatus.SUCCEEDED
                assert r_db.gateway_submission_started_at is not None
                assert r_db.creation_lease_token is None
                assert r_db.manual_review_required is True
        finally:
            await _cleanup([admin.email, passenger.email], [trip.id], event_ids)


class TestCancellationChargesAndCashRefunds:
    @pytest.mark.asyncio
    async def test_cancellation_grace_after_grace_ride_types_and_auth(self) -> None:
        p_tok, passenger = await _setup_user(prefix="m10p4_cp1", role="passenger")
        d_tok, driver_u, d_prof = await _setup_driver(prefix="m10p4_cd1")
        other_tok, other_u = await _setup_user(prefix="m10p4_co1", role="passenger")
        _, admin = await _setup_user(prefix="m10p4_ca1", role="passenger", make_admin=True)

        now = datetime.now(timezone.utc)
        trip_ids: list[uuid.UUID] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Within grace -> WAIVED
                _, t_grace, _ = await _setup_trip_and_payment(
                    passenger_id=passenger.id,
                    driver_profile_id=d_prof.id,
                    trip_status=TripStatus.ACCEPTED,
                    ride_type=RideType.STANDARD,
                    accepted_at=now - timedelta(seconds=30),
                    payment_method=None,
                )
                trip_ids.append(t_grace.id)
                c1 = await client.post(
                    f"/api/v1/trips/{t_grace.id}/cancel",
                    headers=_headers(p_tok),
                    json={"cancellation_reason": "Changed mind early"},
                )
                assert c1.status_code == 200
                g1 = await client.get(
                    f"/api/v1/trips/{t_grace.id}/cancellation-charge",
                    headers=_headers(p_tok),
                )
                assert g1.status_code == 200
                assert g1.json()["fee_paise"] == 0
                assert g1.json()["grace_period_applied"] is True
                assert g1.json()["settlement_status"] == "waived"

                # Duplicate cancel -> 409
                dup = await client.post(
                    f"/api/v1/trips/{t_grace.id}/cancel",
                    headers=_headers(p_tok),
                )
                assert dup.status_code == 409

                # 2. After grace XL -> 10000 paise PENDING
                _, t_late_xl, _ = await _setup_trip_and_payment(
                    passenger_id=passenger.id,
                    driver_profile_id=d_prof.id,
                    trip_status=TripStatus.ACCEPTED,
                    ride_type=RideType.XL,
                    accepted_at=now - timedelta(seconds=300),
                    payment_method=None,
                )
                trip_ids.append(t_late_xl.id)
                c2 = await client.post(
                    f"/api/v1/trips/{t_late_xl.id}/cancel",
                    headers=_headers(p_tok),
                    json={"cancellation_reason": "Too late"},
                )
                assert c2.status_code == 200
                g2 = await client.get(
                    f"/api/v1/trips/{t_late_xl.id}/cancellation-charge",
                    headers=_headers(d_tok),
                )
                assert g2.status_code == 200
                assert g2.json()["fee_paise"] == settings.FARE_XL_CANCEL_FEE_PAISE
                assert g2.json()["settlement_status"] == "pending"

                # Unrelated user -> 403
                g_unauth = await client.get(
                    f"/api/v1/trips/{t_late_xl.id}/cancellation-charge",
                    headers=_headers(other_tok),
                )
                assert g_unauth.status_code == 403

                # 3. Driver cancel IN_PROGRESS -> WAIVED
                _, t_drv, _ = await _setup_trip_and_payment(
                    passenger_id=passenger.id,
                    driver_profile_id=d_prof.id,
                    trip_status=TripStatus.IN_PROGRESS,
                    ride_type=RideType.PREMIUM,
                    payment_method=None,
                )
                trip_ids.append(t_drv.id)
                c3 = await client.post(
                    f"/api/v1/trips/{t_drv.id}/cancel",
                    headers=_headers(d_tok),
                    json={"cancellation_reason": "Vehicle issue"},
                )
                assert c3.status_code == 200
                g3 = await client.get(
                    f"/api/v1/trips/{t_drv.id}/cancellation-charge",
                    headers=_headers(p_tok),
                )
                assert g3.status_code == 200
                assert g3.json()["fee_paise"] == 0
                assert g3.json()["settlement_status"] == "waived"

                # 4. Cancel vs Complete race -> one 200, one 409
                _, t_race, _ = await _setup_trip_and_payment(
                    passenger_id=passenger.id,
                    driver_profile_id=d_prof.id,
                    trip_status=TripStatus.IN_PROGRESS,
                    ride_type=RideType.STANDARD,
                    payment_method=None,
                )
                trip_ids.append(t_race.id)
                async with async_session_factory() as s:
                    async with s.begin():
                        prof_db = await s.get(DriverProfile, d_prof.id)
                        assert prof_db is not None
                        prof_db.availability_status = DriverAvailabilityStatus.ON_TRIP

                r_cancel, r_complete = await asyncio.gather(
                    client.post(
                        f"/api/v1/trips/{t_race.id}/cancel",
                        headers=_headers(p_tok),
                        json={"cancellation_reason": "Race cancel"},
                    ),
                    client.post(
                        f"/api/v1/trips/{t_race.id}/complete",
                        headers=_headers(d_tok),
                    ),
                )
                assert sorted([r_cancel.status_code, r_complete.status_code]) == [200, 409]
        finally:
            await _cleanup([passenger.email, driver_u.email, other_u.email], trip_ids)

    @pytest.mark.asyncio
    async def test_cash_refund_admin_only_and_no_gateway_call(self) -> None:
        adm_tok, admin = await _setup_user(prefix="m10p4_cash_a", role="passenger", make_admin=True)
        p_tok, passenger = await _setup_user(prefix="m10p4_cash_p", role="passenger")
        d_tok, driver_u, d_prof = await _setup_driver(prefix="m10p4_cash_d")
        _, trip, payment = await _setup_trip_and_payment(
            passenger_id=passenger.id,
            driver_profile_id=d_prof.id,
            payment_method=PaymentMethod.CASH,
            amount_paise=18000,
        )
        assert payment is not None
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                for tok in (p_tok, d_tok):
                    r_forb = await client.post(
                        f"/api/v1/trips/{trip.id}/refunds/cash",
                        headers=_headers(tok, f"cash-{uuid.uuid4().hex[:6]}"),
                        json={
                            "amount_paise": 5000,
                            "reason": "Cash refund",
                            "settlement_reference": "CASH-REC-1",
                        },
                    )
                    assert r_forb.status_code == 403

                r_ok = await client.post(
                    f"/api/v1/trips/{trip.id}/refunds/cash",
                    headers=_headers(adm_tok, "cash-idem-1"),
                    json={
                        "amount_paise": 8000,
                        "reason": "Admin settled cash refund",
                        "settlement_reference": "CASH-REC-001",
                    },
                )
                assert r_ok.status_code == 201, r_ok.text
                body = r_ok.json()
                assert body["method"] == "cash"
                assert body["provider"] == "cash"
                assert body["status"] == "succeeded"
                assert body["gateway_refund_id"] is None
                assert body["settled_by_user_id"] == str(admin.id)
                assert body["settlement_reference"] == "CASH-REC-001"
        finally:
            await _cleanup([admin.email, passenger.email, driver_u.email], [trip.id])
