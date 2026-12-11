"""
RideFlow — Milestone 10 Phase 4A Tests:
Refund Settings, Models, Constraints, State Machine, Durable Submission Marker & Gateway Refund Extensions
"""

from datetime import date, datetime, timedelta, timezone
import hashlib
import uuid

import httpx
import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

import app.modules.auth.models  # noqa: F401
from app.core.config import Settings
from app.database.session import async_session_factory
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
    GatewayRejectedError,
    GatewayRefundResult,
    GatewayUncertainOutcomeError,
    PaymentGateway,
    RazorpayGatewayAdapter,
)
from app.modules.payments.models import (
    CancellationCharge,
    CancellationSettlementStatus,
    InvalidRefundTransitionError,
    Payment,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    Refund,
    RefundAttempt,
    RefundStatus,
    VALID_REFUND_TRANSITIONS,
    WebhookEvent,
    WebhookProcessingStatus,
    can_transition_refund,
    validate_refund_transition,
)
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
    return f"M10P4-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL104-{uuid.uuid4().hex[:8].upper()}"


async def _cleanup(emails: list[str], trip_ids: list[uuid.UUID] | None = None) -> None:
    async with async_session_factory() as session:
        async with session.begin():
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
                await session.execute(
                    delete(Refund).where(Refund.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(Payment).where(Payment.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(Trip).where(Trip.id.in_(trip_ids))
                )
            if emails:
                normalized = [e.strip().lower() for e in emails]
                await session.execute(delete(User).where(User.email.in_(normalized)))


async def _create_payment_fixture(
    *, prefix: str = "m10p4a"
) -> tuple[User, User, Trip, Payment, list[str]]:
    p_email = _email(f"{prefix}_p")
    d_email = _email(f"{prefix}_d")
    async with async_session_factory() as session:
        async with session.begin():
            passenger = User(
                email=p_email,
                hashed_password="not-used-in-unit-fixture",
                role=UserRole.PASSENGER,
                is_active=True,
            )
            driver_user = User(
                email=d_email,
                hashed_password="not-used-in-unit-fixture",
                role=UserRole.DRIVER,
                is_active=True,
            )
            session.add_all([passenger, driver_user])
            await session.flush()

            driver_profile = DriverProfile(
                user_id=driver_user.id,
                full_name="Driver M10P4A",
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
            session.add(driver_profile)
            await session.flush()

            vehicle = Vehicle(
                driver_profile_id=driver_profile.id,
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
            await session.flush()

            now = datetime.now(timezone.utc)
            ride_req = RideRequest(
                passenger_id=passenger.id,
                pickup_address="100 Market St, San Francisco, CA",
                pickup_latitude=37.7749,
                pickup_longitude=-122.4194,
                pickup_location=make_wgs84_point(-122.4194, 37.7749),
                dropoff_address="200 Mission St, San Francisco, CA",
                dropoff_latitude=37.7849,
                dropoff_longitude=-122.4094,
                dropoff_location=make_wgs84_point(-122.4094, 37.7849),
                ride_type=RideType.STANDARD,
                status=RideRequestStatus.COMPLETED,
                expires_at=now + timedelta(minutes=15),
            )
            session.add(ride_req)
            await session.flush()

            dispatch = RideDispatch(
                ride_request_id=ride_req.id,
                driver_profile_id=driver_profile.id,
                status=DispatchStatus.COMPLETED,
                assigned_at=now - timedelta(minutes=12),
            )
            session.add(dispatch)
            await session.flush()

            trip = Trip(
                ride_request_id=ride_req.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger.id,
                driver_profile_id=driver_profile.id,
                status=TripStatus.COMPLETED,
                accepted_at=now - timedelta(minutes=11),
                started_at=now - timedelta(minutes=9),
                completed_at=now,
            )
            session.add(trip)
            await session.flush()

            payment = Payment(
                trip_id=trip.id,
                passenger_id=passenger.id,
                method=PaymentMethod.ONLINE_GATEWAY,
                provider=PaymentProvider.RAZORPAY,
                status=PaymentStatus.CAPTURED,
                amount_paise=25000,
                refunded_amount_paise=0,
                currency="INR",
                idempotency_key=f"pay_{uuid.uuid4().hex}",
                gateway_order_id=f"order_{uuid.uuid4().hex[:14]}",
                gateway_payment_id=f"pay_{uuid.uuid4().hex[:14]}",
            )
            session.add(payment)
            await session.flush()

            return passenger, driver_user, trip, payment, [p_email, d_email]


class TestPhase4ASettings:
    def test_phase4a_defaults_and_bounds_validation(self) -> None:
        s = Settings()
        assert s.PAYMENT_REFUND_MIN_AGE_SECONDS == 60
        assert s.PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS == 60
        assert s.PAYMENT_REFUND_RECONCILE_MAX_ATTEMPTS == 10
        assert s.PAYMENT_REFUND_RECONCILE_BATCH_SIZE == 50
        assert s.PAYMENT_REFUND_RECONCILE_LEASE_TTL_SECONDS == 60
        assert s.FARE_CANCEL_GRACE_SECONDS == 120
        assert s.FARE_STANDARD_CANCEL_FEE_PAISE == 5000
        assert s.FARE_PREMIUM_CANCEL_FEE_PAISE == 8000
        assert s.FARE_XL_CANCEL_FEE_PAISE == 10000

        for bad_kw in (
            {"PAYMENT_REFUND_MIN_AGE_SECONDS": -1},
            {"PAYMENT_REFUND_UNCERTAIN_COOLDOWN_SECONDS": -1},
            {"PAYMENT_REFUND_RECONCILE_MAX_ATTEMPTS": 0},
            {"PAYMENT_REFUND_RECONCILE_BATCH_SIZE": 0},
            {"PAYMENT_REFUND_RECONCILE_LEASE_TTL_SECONDS": 0},
            {"FARE_CANCEL_GRACE_SECONDS": -1},
            {"FARE_STANDARD_CANCEL_FEE_PAISE": -1},
            {"FARE_PREMIUM_CANCEL_FEE_PAISE": -1},
            {"FARE_XL_CANCEL_FEE_PAISE": -1},
        ):
            with pytest.raises(ValueError):
                Settings(**bad_kw)


class TestRefundStateMachine:
    def test_valid_and_invalid_transitions(self) -> None:
        assert can_transition_refund(RefundStatus.PENDING, RefundStatus.PROCESSING)
        assert can_transition_refund(RefundStatus.PENDING, RefundStatus.SUCCEEDED)
        assert can_transition_refund(RefundStatus.PENDING, RefundStatus.FAILED)
        assert can_transition_refund(RefundStatus.PENDING, RefundStatus.CANCELLED)
        assert can_transition_refund(RefundStatus.PROCESSING, RefundStatus.SUCCEEDED)
        assert can_transition_refund(RefundStatus.PROCESSING, RefundStatus.FAILED)
        assert not can_transition_refund(RefundStatus.SUCCEEDED, RefundStatus.FAILED)
        assert not can_transition_refund(RefundStatus.FAILED, RefundStatus.SUCCEEDED)
        assert not can_transition_refund(RefundStatus.CANCELLED, RefundStatus.PROCESSING)

        assert VALID_REFUND_TRANSITIONS[RefundStatus.SUCCEEDED] == frozenset()

        refund = Refund(
            payment_id=uuid.uuid4(),
            trip_id=uuid.uuid4(),
            passenger_id=uuid.uuid4(),
            initiated_by_user_id=uuid.uuid4(),
            method=PaymentMethod.ONLINE_GATEWAY,
            provider=PaymentProvider.RAZORPAY,
            status=RefundStatus.PENDING,
            amount_paise=10000,
            currency="INR",
            reason="Passenger requested refund",
            idempotency_key="idem-sm-1",
        )
        refund.transition_to(RefundStatus.PROCESSING)
        assert refund.status == RefundStatus.PROCESSING
        refund.transition_to(RefundStatus.SUCCEEDED)
        assert refund.status == RefundStatus.SUCCEEDED

        with pytest.raises(InvalidRefundTransitionError):
            validate_refund_transition(RefundStatus.SUCCEEDED, RefundStatus.FAILED)
        with pytest.raises(InvalidRefundTransitionError):
            refund.transition_to(RefundStatus.CANCELLED)


class TestPhase4AModelsAndConstraints:
    @pytest.mark.asyncio
    async def test_refund_attempt_cancellation_charge_and_webhook_fk(self) -> None:
        passenger, _, trip, payment, emails = await _create_payment_fixture(
            prefix="m10p4a_model"
        )
        try:
            async with async_session_factory() as session:
                async with session.begin():
                    refund = Refund(
                        payment_id=payment.id,
                        trip_id=trip.id,
                        passenger_id=passenger.id,
                        initiated_by_user_id=passenger.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.RAZORPAY,
                        status=RefundStatus.PENDING,
                        amount_paise=15000,
                        currency="INR",
                        reason="Driver cancelled after pickup",
                        idempotency_key="refund-idem-1",
                    )
                    session.add(refund)
                    await session.flush()

                    attempt = RefundAttempt(
                        refund_id=refund.id,
                        attempt_number=1,
                        gateway_refund_id=None,
                        status=PaymentAttemptStatus.INITIATED,
                    )
                    session.add(attempt)

                    charge = CancellationCharge(
                        trip_id=trip.id,
                        passenger_id=passenger.id,
                        cancelled_by_user_id=passenger.id,
                        cancelled_by_role=UserRole.PASSENGER,
                        trip_status_at_cancel=TripStatus.ACCEPTED,
                        ride_type=RideType.STANDARD,
                        fee_paise=5000,
                        currency="INR",
                        grace_period_applied=False,
                        policy_snapshot={"grace_seconds": 120, "fee_paise": 5000},
                        settlement_status=CancellationSettlementStatus.DEDUCTED_FROM_REFUND,
                        payment_id=payment.id,
                    )
                    session.add(charge)

                    payload_bytes = b'{"event":"refund.processed"}'
                    wh = WebhookEvent(
                        provider=PaymentProvider.RAZORPAY,
                        event_id=f"evt_{uuid.uuid4().hex[:12]}",
                        event_type="refund.processed",
                        payload_sha256=hashlib.sha256(payload_bytes).hexdigest(),
                        signature_verified=True,
                        processing_status=WebhookProcessingStatus.RECEIVED,
                        payment_id=payment.id,
                        refund_id=refund.id,
                        payload_sanitized={"event": "refund.processed"},
                    )
                    session.add(wh)
                    await session.flush()
                    assert refund.id is not None
                    assert attempt.id is not None
                    assert charge.id is not None
                    assert wh.refund_id == refund.id

            # Duplicate (initiated_by_user_id, idempotency_key) must fail
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            Refund(
                                payment_id=payment.id,
                                trip_id=trip.id,
                                passenger_id=passenger.id,
                                initiated_by_user_id=passenger.id,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.RAZORPAY,
                                status=RefundStatus.PENDING,
                                amount_paise=1000,
                                currency="INR",
                                reason="dup",
                                idempotency_key="refund-idem-1",
                            )
                        )

            # Refund amount <= 0 must fail CHECK constraint
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            Refund(
                                payment_id=payment.id,
                                trip_id=trip.id,
                                passenger_id=passenger.id,
                                initiated_by_user_id=passenger.id,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.RAZORPAY,
                                status=RefundStatus.PENDING,
                                amount_paise=0,
                                currency="INR",
                                reason="zero",
                                idempotency_key="refund-idem-zero",
                            )
                        )

            # Duplicate CancellationCharge per trip must fail
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            CancellationCharge(
                                trip_id=trip.id,
                                passenger_id=passenger.id,
                                cancelled_by_user_id=passenger.id,
                                cancelled_by_role=UserRole.PASSENGER,
                                trip_status_at_cancel=TripStatus.ACCEPTED,
                                ride_type=RideType.STANDARD,
                                fee_paise=0,
                                currency="INR",
                                grace_period_applied=True,
                                settlement_status=CancellationSettlementStatus.WAIVED,
                            )
                        )

            # ON DELETE RESTRICT prevents deleting Payment while Refund exists
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        await session.execute(
                            delete(Payment).where(Payment.id == payment.id)
                        )
        finally:
            await _cleanup(emails, [trip.id])

    @pytest.mark.asyncio
    async def test_durable_submission_marker_and_lease_fencing(self) -> None:
        passenger, _, trip, payment, emails = await _create_payment_fixture(
            prefix="m10p4a_lease"
        )
        try:
            lease_a = uuid.uuid4()
            reconcile_lease = uuid.uuid4()

            # Tx 1 commits gateway_submission_started_at and creation_lease_* BEFORE any HTTP call
            async with async_session_factory() as session:
                async with session.begin():
                    now = datetime.now(timezone.utc)
                    refund = Refund(
                        payment_id=payment.id,
                        trip_id=trip.id,
                        passenger_id=passenger.id,
                        initiated_by_user_id=passenger.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.RAZORPAY,
                        status=RefundStatus.PROCESSING,
                        amount_paise=10000,
                        currency="INR",
                        reason="test lease",
                        idempotency_key="refund-lease-1",
                        gateway_submission_started_at=now,
                        creation_lease_token=lease_a,
                        creation_lease_expires_at=now - timedelta(seconds=5),
                        reconcile_lease_token=reconcile_lease,
                        reconcile_lease_expires_at=now + timedelta(seconds=60),
                    )
                    session.add(refund)
                    await session.flush()
                    refund_id = refund.id

            # Verify expired creation lease fails PostgreSQL CURRENT_TIMESTAMP fencing,
            # while reconcile_lease and gateway_submission_started_at stay intact and independent.
            async with async_session_factory() as session:
                row = (
                    await session.execute(
                        text(
                            "SELECT "
                            "  (creation_lease_token = :tok AND creation_lease_expires_at > CURRENT_TIMESTAMP) AS creation_valid, "
                            "  (reconcile_lease_token = :rtok AND reconcile_lease_expires_at > CURRENT_TIMESTAMP) AS reconcile_valid, "
                            "  gateway_submission_started_at IS NOT NULL AS submission_marked "
                            "FROM refunds WHERE id = :rid"
                        ),
                        {"tok": lease_a, "rtok": reconcile_lease, "rid": refund_id},
                    )
                ).one()
                assert row.creation_valid is False
                assert row.reconcile_valid is True
                assert row.submission_marked is True
        finally:
            await _cleanup(emails, [trip.id])


class TestFakeAndRazorpayRefundGateways:
    @pytest.mark.asyncio
    async def test_fake_gateway_refund_protocol_and_modes(self) -> None:
        gw: PaymentGateway = FakePaymentGatewayAdapter()
        assert callable(gw.create_refund)
        assert callable(gw.fetch_refund)
        assert callable(gw.fetch_payment_refunds)

        res = await gw.create_refund(
            payment_id="pay_fake_1",
            amount_paise=12000,
            notes={"rideflow_refund_id": "rf_ref_abc123"},
        )
        assert isinstance(res, GatewayRefundResult)
        assert res.payment_id == "pay_fake_1"
        assert res.amount_paise == 12000
        assert res.currency == "INR"
        assert res.status == "processed"
        assert res.rideflow_refund_ref == "rf_ref_abc123"

        fetched = await gw.fetch_refund(
            payment_id="pay_fake_1", refund_id=res.refund_id
        )
        assert fetched.refund_id == res.refund_id
        all_refunds = await gw.fetch_payment_refunds(payment_id="pay_fake_1")
        assert len(all_refunds) == 1

        # lost_response: refund is created on gateway side, but create_refund raises uncertain
        gw.mode = "lost_response"
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.create_refund(
                payment_id="pay_fake_2",
                amount_paise=5000,
                notes={"rideflow_refund_id": "rf_ref_lost"},
            )
        gw.mode = "success"
        recovered = await gw.fetch_payment_refunds(payment_id="pay_fake_2")
        assert len(recovered) == 1
        assert recovered[0].rideflow_refund_ref == "rf_ref_lost"

        # lookup_timeout
        gw.mode = "lookup_timeout"
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_payment_refunds(payment_id="pay_fake_2")

        # failure
        gw.mode = "failure"
        with pytest.raises(GatewayRejectedError):
            await gw.create_refund(payment_id="pay_fake_3", amount_paise=1000)

    @pytest.mark.asyncio
    async def test_razorpay_adapter_create_fetch_and_pagination(self) -> None:
        calls: list[tuple[str, str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, str(request.url)))
            if request.method == "POST" and request.url.path == "/v1/payments/pay_1/refund":
                return httpx.Response(
                    200,
                    json={
                        "id": "rfnd_1",
                        "payment_id": "pay_1",
                        "amount": 10000,
                        "currency": "INR",
                        "status": "processed",
                        "notes": {"rideflow_refund_id": "rf_ref_111"},
                        "secret": "must_be_redacted",
                    },
                )
            if request.method == "GET" and request.url.path == "/v1/payments/pay_1/refunds/rfnd_1":
                return httpx.Response(
                    200,
                    json={
                        "id": "rfnd_1",
                        "payment_id": "pay_1",
                        "amount": 10000,
                        "currency": "INR",
                        "status": "processed",
                        "notes": {"rideflow_refund_id": "rf_ref_111"},
                    },
                )
            if request.method == "GET" and request.url.path == "/v1/payments/pay_1/refunds":
                skip = int(request.url.params.get("skip", "0"))
                if skip == 0:
                    items = [
                        {
                            "id": f"rfnd_{i}",
                            "payment_id": "pay_1",
                            "amount": 100,
                            "currency": "INR",
                            "status": "processed",
                            "notes": {},
                        }
                        for i in range(100)
                    ]
                    return httpx.Response(200, json={"items": items})
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": "rfnd_100",
                                "payment_id": "pay_1",
                                "amount": 100,
                                "currency": "INR",
                                "status": "pending",
                                "notes": {"rideflow_refund_id": "rf_ref_100"},
                            }
                        ]
                    },
                )
            return httpx.Response(400, json={"error": {"code": "BAD_REQUEST_ERROR", "description": "bad"}})

        adapter = RazorpayGatewayAdapter(
            key_id="rzp_test_id",
            key_secret="rzp_test_secret_never_log",
            transport=httpx.MockTransport(handler),
        )
        created = await adapter.create_refund(
            payment_id="pay_1",
            amount_paise=10000,
            notes={"rideflow_refund_id": "rf_ref_111"},
        )
        assert created.refund_id == "rfnd_1"
        assert created.rideflow_refund_ref == "rf_ref_111"
        assert created.sanitized_response["secret"] == "***REDACTED***"

        fetched = await adapter.fetch_refund(payment_id="pay_1", refund_id="rfnd_1")
        assert fetched.status == "processed"

        all_items = await adapter.fetch_payment_refunds(payment_id="pay_1")
        assert len(all_items) == 101
        assert all_items[-1].rideflow_refund_ref == "rf_ref_100"

    @pytest.mark.asyncio
    async def test_razorpay_adapter_error_classification(self) -> None:
        def handler_400(_: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400,
                json={"error": {"code": "BAD_REQUEST_ERROR", "description": "Invalid amount"}},
            )

        def handler_503(_: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="Service Unavailable")

        def handler_timeout(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=req)

        a400 = RazorpayGatewayAdapter(
            key_id="id", key_secret="sec", transport=httpx.MockTransport(handler_400)
        )
        with pytest.raises(GatewayRejectedError):
            await a400.create_refund(payment_id="pay_1", amount_paise=1000)

        a503 = RazorpayGatewayAdapter(
            key_id="id", key_secret="sec", transport=httpx.MockTransport(handler_503)
        )
        with pytest.raises(GatewayUncertainOutcomeError):
            await a503.create_refund(payment_id="pay_1", amount_paise=1000)

        atime = RazorpayGatewayAdapter(
            key_id="id", key_secret="sec", transport=httpx.MockTransport(handler_timeout)
        )
        with pytest.raises(GatewayUncertainOutcomeError):
            await atime.fetch_payment_refunds(payment_id="pay_1")
