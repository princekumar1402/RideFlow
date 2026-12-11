"""
RideFlow — Milestone 10 Phase 2 Tests:
Payment Models, State Machine, Gateway Adapters, Online Initiation, Cash & Status API
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import uuid

import httpx
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

import app.modules.auth.models  # noqa: F401
from app.core.config import Settings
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
from app.modules.fares.service import FareService
from app.modules.payments.gateway import (
    FakePaymentGatewayAdapter,
    GatewayRejectedError,
    GatewayUncertainOutcomeError,
    RazorpayGatewayAdapter,
)
from app.modules.payments.models import (
    InvalidPaymentTransitionError,
    Payment,
    PaymentAttempt,
    PaymentAttemptStatus,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
)
from app.modules.payments.service import (
    PaymentService,
    PaymentStateConflictError,
    PaymentGatewayUncertainError,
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
    return f"M10P2-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL102-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


async def _cleanup(
    emails: list[str],
    trip_ids: list[uuid.UUID] | None = None,
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if trip_ids:
                from sqlalchemy import text
                from app.modules.payments.models import DriverBalance, DriverLedgerEntry
                from app.modules.trips.models import Trip

                await session.execute(
                    text("ALTER TABLE driver_ledger_entries DISABLE TRIGGER trg_driver_ledger_entries_immutable")
                )
                try:
                    await session.execute(
                        delete(DriverLedgerEntry).where(DriverLedgerEntry.trip_id.in_(trip_ids))
                    )
                finally:
                    await session.execute(
                        text("ALTER TABLE driver_ledger_entries ENABLE TRIGGER trg_driver_ledger_entries_immutable")
                    )
                drv_ids_subq = select(Trip.driver_profile_id).where(Trip.id.in_(trip_ids))
                await session.execute(
                    delete(DriverBalance).where(DriverBalance.driver_profile_id.in_(drv_ids_subq))
                )
                pay_ids_subq = select(Payment.id).where(Payment.trip_id.in_(trip_ids))
                await session.execute(
                    delete(PaymentAttempt).where(
                        PaymentAttempt.payment_id.in_(pay_ids_subq)
                    )
                )
                await session.execute(
                    delete(Payment).where(Payment.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
            if emails:
                normalized = [e.strip().lower() for e in emails]
                await session.execute(delete(User).where(User.email.in_(normalized)))


async def _setup_user(
    *, prefix: str, role: str, make_admin: bool = False
) -> tuple[str, User]:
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
                full_name="Driver M10P2",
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


async def _setup_trip(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    status: TripStatus = TripStatus.COMPLETED,
    with_fare: bool = True,
) -> tuple[RideRequest, Trip, TripFare | None]:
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
                    if status == TripStatus.COMPLETED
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
                    if status == TripStatus.COMPLETED
                    else DispatchStatus.MATCHED
                ),
                assigned_at=now - timedelta(minutes=12),
            )
            session.add(dispatch)
            await session.flush()
            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_id,
                driver_profile_id=driver_profile_id,
                status=status,
                accepted_at=now - timedelta(minutes=11),
                started_at=now - timedelta(minutes=9),
                completed_at=now if status == TripStatus.COMPLETED else None,
            )
            session.add(trip)
            await session.flush()

            fare: TripFare | None = None
            if status == TripStatus.COMPLETED and with_fare:
                fare = await FareService(session).finalize_trip_fare(
                    trip=trip, ride=ride, finalized_at=now
                )
            return ride, trip, fare


# ===========================================================================
# 1. Models, State Machine & DB Constraints
# ===========================================================================
class TestPaymentModelsAndStateMachine:
    def test_payment_state_machine_transitions(self) -> None:
        p = Payment(
            trip_id=uuid.uuid4(),
            passenger_id=uuid.uuid4(),
            method=PaymentMethod.ONLINE_GATEWAY,
            provider=PaymentProvider.FAKE,
            status=PaymentStatus.PENDING,
            currency="INR",
            amount_paise=10000,
            captured_amount_paise=0,
            refunded_amount_paise=0,
            idempotency_key="k1",
        )
        p.transition_to(PaymentStatus.AUTHORIZED)
        assert p.status == PaymentStatus.AUTHORIZED
        p.transition_to(PaymentStatus.CAPTURED)
        assert p.status == PaymentStatus.CAPTURED
        p.transition_to(PaymentStatus.PARTIALLY_REFUNDED)
        assert p.status == PaymentStatus.PARTIALLY_REFUNDED
        p.transition_to(PaymentStatus.REFUNDED)
        assert p.status == PaymentStatus.REFUNDED

        with pytest.raises(InvalidPaymentTransitionError):
            p.transition_to(PaymentStatus.PENDING)

        p_fail = Payment(
            trip_id=uuid.uuid4(),
            passenger_id=uuid.uuid4(),
            method=PaymentMethod.ONLINE_GATEWAY,
            provider=PaymentProvider.FAKE,
            status=PaymentStatus.PENDING,
            currency="INR",
            amount_paise=10000,
            captured_amount_paise=0,
            refunded_amount_paise=0,
            idempotency_key="k2",
        )
        p_fail.transition_to(PaymentStatus.FAILED)
        with pytest.raises(InvalidPaymentTransitionError):
            p_fail.transition_to(PaymentStatus.CAPTURED)

    @pytest.mark.asyncio
    async def test_db_constraints_partial_unique_and_attempts(self) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []
        _, u_pax = await _setup_user(prefix="m10_db_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_db_drv")
        emails.extend([u_pax.email, u_drv.email])

        try:
            _, trip, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            trip_ids.append(trip.id)

            # Negative amount rejected by check constraint
            async with async_session_factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(
                            Payment(
                                trip_id=trip.id,
                                passenger_id=u_pax.id,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.FAKE,
                                status=PaymentStatus.PENDING,
                                currency="INR",
                                amount_paise=-1,
                                captured_amount_paise=0,
                                refunded_amount_paise=0,
                                idempotency_key="neg_amt",
                            )
                        )

            # Failed payment allows a subsequent active payment, but two active payments fail
            async with async_session_factory() as session:
                async with session.begin():
                    p1 = Payment(
                        trip_id=trip.id,
                        passenger_id=u_pax.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.FAILED,
                        currency="INR",
                        amount_paise=5000,
                        captured_amount_paise=0,
                        refunded_amount_paise=0,
                        idempotency_key="fail_1",
                    )
                    session.add(p1)
                    await session.flush()
                    session.add(
                        PaymentAttempt(
                            payment_id=p1.id,
                            attempt_number=1,
                            status=PaymentAttemptStatus.FAILED,
                            error_code="ERR",
                        )
                    )
                    p2 = Payment(
                        trip_id=trip.id,
                        passenger_id=u_pax.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.PENDING,
                        currency="INR",
                        amount_paise=5000,
                        captured_amount_paise=0,
                        refunded_amount_paise=0,
                        idempotency_key="active_1",
                    )
                    session.add(p2)

            # Second active payment for same trip rejected by partial unique index
            async with async_session_factory() as session:
                with pytest.raises(IntegrityError):
                    async with session.begin():
                        session.add(
                            Payment(
                                trip_id=trip.id,
                                passenger_id=u_pax.id,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.FAKE,
                                status=PaymentStatus.PENDING,
                                currency="INR",
                                amount_paise=5000,
                                captured_amount_paise=0,
                                refunded_amount_paise=0,
                                idempotency_key="active_2",
                            )
                        )
        finally:
            await _cleanup(emails, trip_ids=trip_ids)


# ===========================================================================
# 2. Gateway Adapters & Production Settings Validation
# ===========================================================================
class TestPaymentGatewayAndSettings:
    def test_production_settings_and_fake_adapter_guards(self) -> None:
        with pytest.raises(ValueError):
            Settings(
                APP_ENV="production",
                DEBUG=False,
                SECRET_KEY="a" * 32,
                DATABASE_URL="postgresql+asyncpg://u:realpass@localhost/db",
                PAYMENT_PROVIDER="fake",
                PAYMENT_FAKE_GATEWAY_ENABLED=False,
            )
        with pytest.raises(ValueError):
            Settings(
                APP_ENV="production",
                DEBUG=False,
                SECRET_KEY="a" * 32,
                DATABASE_URL="postgresql+asyncpg://u:realpass@localhost/db",
                PAYMENT_PROVIDER="razorpay",
            )
        with pytest.raises(ValueError):
            Settings(
                APP_ENV="production",
                DEBUG=False,
                SECRET_KEY="a" * 32,
                DATABASE_URL="postgresql+asyncpg://u:realpass@localhost/db",
                PAYMENT_PROVIDER="razorpay",
                PAYMENT_FAKE_GATEWAY_ENABLED=True,
                RAZORPAY_KEY_ID="rzp_live_123",
                RAZORPAY_KEY_SECRET="secret_123",
            )
        with pytest.raises(ValueError):
            Settings(RAZORPAY_BASE_URL="http://insecure.example.com")
        with pytest.raises(RuntimeError):
            FakePaymentGatewayAdapter(app_env="production", enabled=True)

    @pytest.mark.asyncio
    async def test_razorpay_adapter_http_errors_timeouts_and_signature(self) -> None:
        key_id = "rzp_test_abc"
        key_secret = "rzp_secret_xyz"

        # 1. Success
        def _ok_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "id": "order_rzp_123",
                    "amount": 12000,
                    "currency": "INR",
                    "status": "created",
                    "key_secret": "should_be_redacted",
                },
            )

        gw_ok = RazorpayGatewayAdapter(
            key_id=key_id,
            key_secret=key_secret,
            transport=httpx.MockTransport(_ok_handler),
        )
        res = await gw_ok.create_order(
            amount_paise=12000, currency="INR", receipt="rcpt_1"
        )
        assert res.order_id == "order_rzp_123"
        assert res.sanitized_response["key_secret"] == "***REDACTED***"

        # 2. 4xx deterministic rejection
        def _bad_req(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                400,
                json={"error": {"code": "BAD_REQUEST_ERROR", "description": "Invalid"}},
            )

        gw_4xx = RazorpayGatewayAdapter(
            key_id=key_id,
            key_secret=key_secret,
            transport=httpx.MockTransport(_bad_req),
        )
        with pytest.raises(GatewayRejectedError):
            await gw_4xx.create_order(
                amount_paise=12000, currency="INR", receipt="rcpt_2"
            )

        # 3. Timeout & 5xx -> GatewayUncertainOutcomeError
        def _timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        gw_to = RazorpayGatewayAdapter(
            key_id=key_id,
            key_secret=key_secret,
            transport=httpx.MockTransport(_timeout_handler),
        )
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw_to.create_order(
                amount_paise=12000, currency="INR", receipt="rcpt_3"
            )

        # 3b. 5xx, malformed JSON, fetch_order_status & find_orders_by_receipt
        gw_5xx = RazorpayGatewayAdapter(
            key_id=key_id,
            key_secret=key_secret,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(502, json={"error": {"description": "bad"}})
            ),
        )
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw_5xx.create_order(
                amount_paise=12000, currency="INR", receipt="rcpt_5xx"
            )

        gw_mal = RazorpayGatewayAdapter(
            key_id=key_id,
            key_secret=key_secret,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(200, content=b"not-json")
            ),
        )
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw_mal.create_order(
                amount_paise=12000, currency="INR", receipt="rcpt_mal"
            )

        def _lookup_handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/orders/order_rzp_123"):
                return httpx.Response(
                    200,
                    json={"id": "order_rzp_123", "amount": 12000, "status": "created"},
                )
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "order_rzp_123",
                            "amount": 12000,
                            "currency": "INR",
                            "status": "created",
                            "receipt": "rcpt_1",
                        }
                    ]
                },
            )

        gw_lookup = RazorpayGatewayAdapter(
            key_id=key_id,
            key_secret=key_secret,
            transport=httpx.MockTransport(_lookup_handler),
        )
        fetched = await gw_lookup.fetch_order_status(order_id="order_rzp_123")
        assert fetched.order_id == "order_rzp_123"
        found = await gw_lookup.find_orders_by_receipt(receipt="rcpt_1")
        assert len(found) == 1
        assert found[0].order_id == "order_rzp_123"
        assert found[0].receipt == "rcpt_1"

        # 4. HMAC-SHA256 signature verification
        sig = hmac.new(
            key_secret.encode("utf-8"),
            b"order_rzp_123|pay_rzp_456",
            hashlib.sha256,
        ).hexdigest()
        assert gw_ok.verify_checkout_signature(
            order_id="order_rzp_123", payment_id="pay_rzp_456", signature=sig
        )
        assert not gw_ok.verify_checkout_signature(
            order_id="order_rzp_123", payment_id="pay_rzp_456", signature="tampered"
        )


# ===========================================================================
# 3. Online Payment Initiation, Cash Settlement & Status API
# ===========================================================================
class TestOnlineCashAndStatusAPI:
    @pytest.mark.asyncio
    async def test_online_payment_lifecycle_idempotency_concurrency_and_failures(
        self,
    ) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m10_pay_pax", role="passenger")
        tok_opax, u_opax = await _setup_user(prefix="m10_pay_opax", role="passenger")
        tok_adm, u_adm = await _setup_user(
            prefix="m10_pay_adm", role="passenger", make_admin=True
        )
        tok_drv, u_drv, p_drv = await _setup_driver(prefix="m10_pay_drv")
        emails.extend([u_pax.email, u_opax.email, u_adm.email, u_drv.email])

        try:
            _, trip_ok, fare_ok = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            _, trip_inprog, _ = await _setup_trip(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                status=TripStatus.IN_PROGRESS,
            )
            _, trip_nofare, _ = await _setup_trip(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                with_fare=False,
            )
            _, trip_fail, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            _, trip_to, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            _, trip_conc, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            trip_ids.extend(
                [
                    trip_ok.id,
                    trip_inprog.id,
                    trip_nofare.id,
                    trip_fail.id,
                    trip_to.id,
                    trip_conc.id,
                ]
            )
            assert fare_ok is not None

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Auth & IDOR checks
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_ok.id}/payments",
                        headers={"Idempotency-Key": "k_unauth"},
                    )
                ).status_code == 401
                for bad_tok in (tok_opax, tok_drv, tok_adm):
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip_ok.id}/payments",
                            headers=_headers(bad_tok, "k_bad_actor"),
                        )
                    ).status_code == 403

                # Missing Idempotency-Key & client amount tamper -> 422
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_ok.id}/payments",
                        headers=_headers(tok_pax),
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_ok.id}/payments",
                        json={"amount_paise": 1},
                        headers=_headers(tok_pax, "k_tamper"),
                    )
                ).status_code == 422

                # In-progress & missing TripFare -> 409
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_inprog.id}/payments",
                        headers=_headers(tok_pax, "k_inprog"),
                    )
                ).status_code == 409
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_nofare.id}/payments",
                        headers=_headers(tok_pax, "k_nofare"),
                    )
                ).status_code == 409

                # Happy path -> 201 Created, server-authoritative amount
                r_init = await client.post(
                    f"/api/v1/trips/{trip_ok.id}/payments",
                    headers=_headers(tok_pax, "k_ok_1"),
                )
                assert r_init.status_code == 201, r_init.text
                body = r_init.json()
                assert body["payment"]["status"] == "pending"
                assert body["payment"]["amount_paise"] == fare_ok.total_amount_paise
                assert body["payment"]["currency"] == fare_ok.currency
                assert body["checkout_order_id"].startswith("order_fake_")
                assert body["checkout_key_id"] == FakePaymentGatewayAdapter.public_key_id
                assert "secret" not in json.dumps(body).lower()

                # Idempotent replay -> 200 OK, exact same payment & order
                r_rep = await client.post(
                    f"/api/v1/trips/{trip_ok.id}/payments",
                    headers=_headers(tok_pax, "k_ok_1"),
                )
                assert r_rep.status_code == 200
                assert r_rep.json()["payment"]["id"] == body["payment"]["id"]
                assert r_rep.json()["checkout_order_id"] == body["checkout_order_id"]

                # Different key on same Trip -> 409
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_ok.id}/payments",
                        headers=_headers(tok_pax, "k_ok_2"),
                    )
                ).status_code == 409

                # Same key on different Trip -> 409
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_fail.id}/payments",
                        headers=_headers(tok_pax, "k_ok_1"),
                    )
                ).status_code == 409

                # GET payment status matrix (passenger, assigned driver, admin = 200; others = 403)
                for good_tok in (tok_pax, tok_drv, tok_adm):
                    r_get = await client.get(
                        f"/api/v1/trips/{trip_ok.id}/payment",
                        headers=_headers(good_tok),
                    )
                    assert r_get.status_code == 200
                    assert r_get.json()["id"] == body["payment"]["id"]
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip_ok.id}/payment",
                        headers=_headers(tok_opax),
                    )
                ).status_code == 403
                # IDOR on trip with NO payment still returns 403, not 404
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip_fail.id}/payment",
                        headers=_headers(tok_opax),
                    )
                ).status_code == 403
                # Authorized viewer on trip with NO payment returns 404
                assert (
                    await client.get(
                        f"/api/v1/trips/{trip_fail.id}/payment",
                        headers=_headers(tok_pax),
                    )
                ).status_code == 404

            # Gateway deterministic failure -> Payment FAILED, retry with new key succeeds
            async with async_session_factory() as session:
                svc_fail = PaymentService(
                    session, gateway=FakePaymentGatewayAdapter(mode="failure")
                )
                with pytest.raises(Exception):
                    await svc_fail.initiate_online_payment(
                        current_user=u_pax, trip_id=trip_fail.id, idempotency_key="kf_1"
                    )
            async with async_session_factory() as session:
                p_failed = (
                    await session.execute(
                        select(Payment).where(Payment.trip_id == trip_fail.id)
                    )
                ).scalar_one()
                assert p_failed.status == PaymentStatus.FAILED
                assert p_failed.failed_at is not None

            async with async_session_factory() as session:
                res_retry, created = await PaymentService(
                    session, gateway=FakePaymentGatewayAdapter(mode="success")
                ).initiate_online_payment(
                    current_user=u_pax, trip_id=trip_fail.id, idempotency_key="kf_2"
                )
                assert created is True
                assert res_retry.payment.status == PaymentStatus.PENDING

            # Gateway timeout -> Payment stays PENDING (UNCERTAIN attempt); same key retry looks up & creates order
            async with async_session_factory() as session:
                with pytest.raises(PaymentGatewayUncertainError):
                    await PaymentService(
                        session, gateway=FakePaymentGatewayAdapter(mode="timeout")
                    ).initiate_online_payment(
                        current_user=u_pax, trip_id=trip_to.id, idempotency_key="kto_1"
                    )
            async with async_session_factory() as session:
                res_to_rep, created_to = await PaymentService(
                    session, gateway=FakePaymentGatewayAdapter(mode="success")
                ).initiate_online_payment(
                    current_user=u_pax, trip_id=trip_to.id, idempotency_key="kto_1"
                )
                assert created_to is False
                assert res_to_rep.payment.status == PaymentStatus.PENDING
                assert res_to_rep.checkout_order_id is not None
                assert res_to_rep.checkout_order_id.startswith("order_fake_")

                attempts = (
                    await session.execute(
                        select(PaymentAttempt)
                        .where(PaymentAttempt.payment_id == res_to_rep.payment.id)
                        .order_by(PaymentAttempt.attempt_number.asc())
                    )
                ).scalars().all()
                assert [a.attempt_number for a in attempts] == [1, 2, 3, 4]
                assert [a.status for a in attempts] == [
                    PaymentAttemptStatus.INITIATED,
                    PaymentAttemptStatus.UNCERTAIN,
                    PaymentAttemptStatus.INITIATED,
                    PaymentAttemptStatus.SUCCEEDED,
                ]

            # Concurrent initiation -> only 1 succeeds
            async def _conc_call(key: str):
                async with async_session_factory() as s:
                    return await PaymentService(
                        s, gateway=FakePaymentGatewayAdapter(mode="success")
                    ).initiate_online_payment(
                        current_user=u_pax, trip_id=trip_conc.id, idempotency_key=key
                    )

            results = await asyncio.gather(
                _conc_call("kc_1"), _conc_call("kc_2"), return_exceptions=True
            )
            succ = [r for r in results if not isinstance(r, Exception)]
            errs = [r for r in results if isinstance(r, PaymentStateConflictError)]
            assert len(succ) == 1
            assert len(errs) == 1
        finally:
            await _cleanup(emails, trip_ids=trip_ids)

    @pytest.mark.asyncio
    async def test_cash_settlement_auth_idempotency_and_conflicts(self) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m10_cash_pax", role="passenger")
        tok_adm, u_adm = await _setup_user(
            prefix="m10_cash_adm", role="passenger", make_admin=True
        )
        tok_drv1, u_drv1, p_drv1 = await _setup_driver(prefix="m10_cash_drv1")
        tok_drv2, u_drv2, _ = await _setup_driver(prefix="m10_cash_drv2")
        emails.extend([u_pax.email, u_adm.email, u_drv1.email, u_drv2.email])

        try:
            _, trip1, fare1 = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv1.id
            )
            _, trip2, fare2 = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv1.id
            )
            _, trip_inprog, _ = await _setup_trip(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv1.id,
                status=TripStatus.IN_PROGRESS,
            )
            trip_ids.extend([trip1.id, trip2.id, trip_inprog.id])
            assert fare1 is not None and fare2 is not None

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Passenger & unassigned driver cannot settle cash -> 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip1.id}/payments/cash",
                        headers=_headers(tok_pax),
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip1.id}/payments/cash",
                        headers=_headers(tok_drv2),
                    )
                ).status_code == 403

                # Client amount tamper -> 422; in-progress trip -> 409
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip1.id}/payments/cash",
                        json={"amount_paise": 1},
                        headers=_headers(tok_drv1),
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        f"/api/v1/trips/{trip_inprog.id}/payments/cash",
                        headers=_headers(tok_drv1),
                    )
                ).status_code == 409

                # Assigned driver settles cash -> 201 Created, CAPTURED
                r_c1 = await client.post(
                    f"/api/v1/trips/{trip1.id}/payments/cash",
                    headers=_headers(tok_drv1),
                )
                assert r_c1.status_code == 201, r_c1.text
                c1 = r_c1.json()
                assert c1["method"] == "cash"
                assert c1["provider"] == "cash"
                assert c1["status"] == "captured"
                assert c1["amount_paise"] == fare1.total_amount_paise
                assert c1["captured_amount_paise"] == fare1.total_amount_paise
                assert c1["settled_by_user_id"] == str(u_drv1.id)
                assert c1["paid_at"] is not None

                # Duplicate cash settlement -> 200 OK idempotent
                r_c1_dup = await client.post(
                    f"/api/v1/trips/{trip1.id}/payments/cash",
                    headers=_headers(tok_adm),
                )
                assert r_c1_dup.status_code == 200
                assert r_c1_dup.json()["id"] == c1["id"]
                assert r_c1_dup.json()["settled_by_user_id"] == str(u_drv1.id)

                # Admin settles trip2 -> 201 Created
                r_c2 = await client.post(
                    f"/api/v1/trips/{trip2.id}/payments/cash",
                    headers=_headers(tok_adm),
                )
                assert r_c2.status_code == 201
                assert r_c2.json()["settled_by_user_id"] == str(u_adm.id)
                assert r_c2.json()["amount_paise"] == fare2.total_amount_paise
        finally:
            await _cleanup(emails, trip_ids=trip_ids)

    @pytest.mark.asyncio
    async def test_uncertain_recovery_lost_response_multiple_orders_and_concurrency(
        self,
    ) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        _, u_pax = await _setup_user(prefix="m10_rec_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_rec_drv")
        emails.extend([u_pax.email, u_drv.email])

        try:
            _, trip_lost, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            _, trip_multi, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            _, trip_conc_rec, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            _, trip_cash_race, _ = await _setup_trip(
                passenger_id=u_pax.id, driver_profile_id=p_drv.id
            )
            trip_ids.extend(
                [trip_lost.id, trip_multi.id, trip_conc_rec.id, trip_cash_race.id]
            )

            # 1. Lost response -> same-key retry recovers exact existing order without creating a duplicate
            gw_lost = FakePaymentGatewayAdapter(mode="lost_response")
            async with async_session_factory() as session:
                with pytest.raises(PaymentGatewayUncertainError):
                    await PaymentService(session, gateway=gw_lost).initiate_online_payment(
                        current_user=u_pax, trip_id=trip_lost.id, idempotency_key="klost_1"
                    )
            assert len(gw_lost._orders) == 1
            created_order_id = next(iter(gw_lost._orders.keys()))

            # Lookup timeout -> stays PENDING, does NOT create a new order
            gw_lost.mode = "lookup_timeout"
            async with async_session_factory() as session:
                with pytest.raises(PaymentGatewayUncertainError):
                    await PaymentService(session, gateway=gw_lost).initiate_online_payment(
                        current_user=u_pax, trip_id=trip_lost.id, idempotency_key="klost_1"
                    )
            assert len(gw_lost._orders) == 1

            # Normal lookup -> recovers exact order_id
            gw_lost.mode = "success"
            async with async_session_factory() as session:
                rec_res, created_rec = await PaymentService(
                    session, gateway=gw_lost
                ).initiate_online_payment(
                    current_user=u_pax, trip_id=trip_lost.id, idempotency_key="klost_1"
                )
                assert created_rec is False
                assert rec_res.checkout_order_id == created_order_id
                assert len(gw_lost._orders) == 1

            # 2. Multiple matching orders -> stays PENDING, records MULTIPLE_GATEWAY_ORDERS, no new order
            gw_multi = FakePaymentGatewayAdapter(mode="timeout")
            async with async_session_factory() as session:
                with pytest.raises(PaymentGatewayUncertainError):
                    await PaymentService(session, gateway=gw_multi).initiate_online_payment(
                        current_user=u_pax, trip_id=trip_multi.id, idempotency_key="kmulti_1"
                    )
            gw_multi.mode = "multiple_orders"
            async with async_session_factory() as session:
                with pytest.raises(PaymentGatewayUncertainError):
                    await PaymentService(session, gateway=gw_multi).initiate_online_payment(
                        current_user=u_pax, trip_id=trip_multi.id, idempotency_key="kmulti_1"
                    )
            async with async_session_factory() as session:
                p_multi = (
                    await session.execute(
                        select(Payment).where(Payment.trip_id == trip_multi.id)
                    )
                ).scalar_one()
                assert p_multi.status == PaymentStatus.PENDING
                assert p_multi.gateway_order_id is None
                last_attempt = (
                    await session.execute(
                        select(PaymentAttempt)
                        .where(PaymentAttempt.payment_id == p_multi.id)
                        .order_by(PaymentAttempt.attempt_number.desc())
                        .limit(1)
                    )
                ).scalar_one()
                assert last_attempt.error_code == "MULTIPLE_GATEWAY_ORDERS"
            assert len(gw_multi._orders) == 0

            # 3. Concurrent same-payment recovery -> lease prevents duplicate gateway orders
            gw_conc = FakePaymentGatewayAdapter(mode="lost_response")
            async with async_session_factory() as session:
                with pytest.raises(PaymentGatewayUncertainError):
                    await PaymentService(session, gateway=gw_conc).initiate_online_payment(
                        current_user=u_pax, trip_id=trip_conc_rec.id, idempotency_key="kcrec_1"
                    )
            gw_conc.mode = "success"

            async def _slow_recover():
                async with async_session_factory() as s:
                    return await PaymentService(
                        s, gateway=gw_conc
                    ).initiate_online_payment(
                        current_user=u_pax,
                        trip_id=trip_conc_rec.id,
                        idempotency_key="kcrec_1",
                    )

            rec_results = await asyncio.gather(
                _slow_recover(), _slow_recover(), return_exceptions=True
            )
            rec_succ = [r for r in rec_results if not isinstance(r, Exception)]
            rec_errs = [r for r in rec_results if isinstance(r, PaymentStateConflictError)]
            assert len(rec_succ) >= 1
            assert len(rec_succ) + len(rec_errs) == 2
            assert len(gw_conc._orders) == 1

            # 4. Concurrent cash vs online settlement -> only 1 succeeds
            async def _online_race():
                async with async_session_factory() as s:
                    return await PaymentService(
                        s, gateway=FakePaymentGatewayAdapter(mode="success")
                    ).initiate_online_payment(
                        current_user=u_pax,
                        trip_id=trip_cash_race.id,
                        idempotency_key="krace_on",
                    )

            async def _cash_race():
                async with async_session_factory() as s:
                    return await PaymentService(s).settle_cash_payment(
                        current_user=u_drv, trip_id=trip_cash_race.id
                    )

            race_res = await asyncio.gather(
                _online_race(), _cash_race(), return_exceptions=True
            )
            race_succ = [r for r in race_res if not isinstance(r, Exception)]
            race_errs = [r for r in race_res if isinstance(r, PaymentStateConflictError)]
            assert len(race_succ) == 1
            assert len(race_errs) == 1
        finally:
            await _cleanup(emails, trip_ids=trip_ids)
