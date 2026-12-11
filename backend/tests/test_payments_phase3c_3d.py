"""
RideFlow — Milestone 10 Phase 3C & 3D Tests:
Payment Verification & Razorpay Webhook Ingestion / Lease-Fenced Processing
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
from unittest.mock import patch
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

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
from app.modules.fares.service import FareService
from app.modules.payments.gateway import FakePaymentGatewayAdapter
from app.modules.payments.models import (
    Payment,
    PaymentAttempt,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    WebhookEvent,
    WebhookProcessingStatus,
)
from app.modules.payments.router import get_payment_service, get_webhook_service
from app.modules.payments.service import PaymentService, PaymentStateConflictError
from app.modules.payments.webhooks import WebhookLeaseError, WebhookService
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
    return f"M103CD-{uuid.uuid4().hex[:5].upper()}"


def _license() -> str:
    return f"DL3CD-{uuid.uuid4().hex[:8].upper()}"


def _sign_checkout(order_id: str, payment_id: str) -> str:
    return hmac.new(
        FakePaymentGatewayAdapter._TEST_SECRET.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _sign_webhook(raw_body: bytes, secret: str | None = None) -> str:
    sec = secret if secret is not None else FakePaymentGatewayAdapter._TEST_WEBHOOK_SECRET
    return hmac.new(sec.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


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
                    delete(WebhookEvent).where(WebhookEvent.payment_id.in_(pay_ids_subq))
                )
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
                full_name="Driver M103CD",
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
            session.add(
                Vehicle(
                    driver_profile_id=profile.id,
                    make="Toyota",
                    model="Prius",
                    year=2023,
                    color="Blue",
                    registration_number=_plate(),
                    vehicle_type=VehicleType.SEDAN,
                    seating_capacity=4,
                    is_primary=True,
                    is_active=True,
                    verification_status=VehicleVerificationStatus.VERIFIED,
                )
            )
    return tok, user, profile


async def _setup_completed_trip_with_payment(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    gw: FakePaymentGatewayAdapter,
    order_id: str | None = None,
    status: PaymentStatus = PaymentStatus.PENDING,
    with_reconcile_lease: bool = False,
) -> tuple[Trip, TripFare, Payment]:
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
                status=RideRequestStatus.COMPLETED,
                expires_at=now + timedelta(minutes=15),
            )
            session.add(ride)
            await session.flush()
            dispatch = RideDispatch(
                ride_request_id=ride.id,
                driver_profile_id=driver_profile_id,
                status=DispatchStatus.COMPLETED,
                assigned_at=now - timedelta(minutes=12),
            )
            session.add(dispatch)
            await session.flush()
            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_id,
                driver_profile_id=driver_profile_id,
                status=TripStatus.COMPLETED,
                accepted_at=now - timedelta(minutes=11),
                started_at=now - timedelta(minutes=9),
                completed_at=now,
            )
            session.add(trip)
            await session.flush()
            fare = await FareService(session).finalize_trip_fare(
                trip=trip, ride=ride, finalized_at=now
            )
            ord_id = order_id or f"order_fake_{uuid.uuid4().hex[:12]}"
            payment = Payment(
                trip_id=trip.id,
                passenger_id=passenger_id,
                method=PaymentMethod.ONLINE_GATEWAY,
                provider=gw.provider,
                status=status,
                currency=fare.currency,
                amount_paise=fare.total_amount_paise,
                captured_amount_paise=(
                    fare.total_amount_paise if status == PaymentStatus.CAPTURED else 0
                ),
                refunded_amount_paise=0,
                gateway_order_id=ord_id,
                idempotency_key=f"idem_{uuid.uuid4().hex[:12]}",
                reconcile_lease_token=uuid.uuid4() if with_reconcile_lease else None,
                reconcile_lease_expires_at=(
                    now + timedelta(seconds=60) if with_reconcile_lease else None
                ),
                next_reconcile_at=now + timedelta(minutes=2) if with_reconcile_lease else None,
            )
            session.add(payment)
            await session.flush()
            return trip, fare, payment


# ===========================================================================
# 1. Phase 3C — Payment Verification Tests
# ===========================================================================
class TestPaymentVerificationPhase3C:
    @pytest.mark.asyncio
    async def test_verify_payment_auth_tamper_mismatches_and_capture(self) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m10_ver_pax", role="passenger")
        tok_opax, u_opax = await _setup_user(prefix="m10_ver_opax", role="passenger")
        tok_drv, u_drv, p_drv = await _setup_driver(prefix="m10_ver_drv")
        emails.extend([u_pax.email, u_opax.email, u_drv.email])

        gw = FakePaymentGatewayAdapter()
        try:
            trip, fare, payment = await _setup_completed_trip_with_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                with_reconcile_lease=True,
            )
            trip_ids.append(trip.id)
            assert payment.gateway_order_id is not None

            pay_id_ok = f"pay_fake_{uuid.uuid4().hex[:10]}"
            gw.register_payment(
                payment_id=pay_id_ok,
                order_id=payment.gateway_order_id,
                amount_paise=fare.total_amount_paise,
                currency=fare.currency,
                status="captured",
            )
            sig_ok = _sign_checkout(payment.gateway_order_id, pay_id_ok)

            # Override dependency so FastAPI endpoint uses the seeded FakePaymentGatewayAdapter
            async def _override_pay_svc():
                async with async_session_factory() as s:
                    yield PaymentService(s, gateway=gw)

            app.dependency_overrides[get_payment_service] = _override_pay_svc
            try:
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    req_body = {
                        "razorpay_order_id": payment.gateway_order_id,
                        "razorpay_payment_id": pay_id_ok,
                        "razorpay_signature": sig_ok,
                    }

                    # Unauthorized passenger & driver -> 403; missing trip -> 404
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json=req_body,
                            headers={"Authorization": f"Bearer {tok_opax}"},
                        )
                    ).status_code == 403
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json=req_body,
                            headers={"Authorization": f"Bearer {tok_drv}"},
                        )
                    ).status_code == 403
                    assert (
                        await client.post(
                            f"/api/v1/trips/{uuid.uuid4()}/payments/verify",
                            json=req_body,
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 404

                    # Client-supplied amount/status rejected -> 422
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json={**req_body, "amount_paise": 1},
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 422

                    # Invalid checkout signature -> 422
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json={**req_body, "razorpay_signature": "bad_sig"},
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 422

                    # Order ID mismatch -> 409
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json={
                                "razorpay_order_id": "order_wrong",
                                "razorpay_payment_id": pay_id_ok,
                                "razorpay_signature": _sign_checkout("order_wrong", pay_id_ok),
                            },
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 409

                    # Amount mismatch on gateway -> 409 (does NOT capture)
                    pay_bad_amt = f"pay_amt_{uuid.uuid4().hex[:8]}"
                    gw.register_payment(
                        payment_id=pay_bad_amt,
                        order_id=payment.gateway_order_id,
                        amount_paise=fare.total_amount_paise - 100,
                        currency=fare.currency,
                        status="captured",
                    )
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json={
                                "razorpay_order_id": payment.gateway_order_id,
                                "razorpay_payment_id": pay_bad_amt,
                                "razorpay_signature": _sign_checkout(
                                    payment.gateway_order_id, pay_bad_amt
                                ),
                            },
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 409

                    # Currency mismatch on gateway -> 409
                    pay_bad_cur = f"pay_cur_{uuid.uuid4().hex[:8]}"
                    gw.register_payment(
                        payment_id=pay_bad_cur,
                        order_id=payment.gateway_order_id,
                        amount_paise=fare.total_amount_paise,
                        currency="USD",
                        status="captured",
                    )
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json={
                                "razorpay_order_id": payment.gateway_order_id,
                                "razorpay_payment_id": pay_bad_cur,
                                "razorpay_signature": _sign_checkout(
                                    payment.gateway_order_id, pay_bad_cur
                                ),
                            },
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 409

                    # Gateway timeout -> 504 (payment stays PENDING)
                    gw.mode = "timeout"
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json=req_body,
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 504
                    gw.mode = "success"

                    # Valid verification -> 200 CAPTURED + clears reconciliation lease
                    r_ok = await client.post(
                        f"/api/v1/trips/{trip.id}/payments/verify",
                        json=req_body,
                        headers={"Authorization": f"Bearer {tok_pax}"},
                    )
                    assert r_ok.status_code == 200, r_ok.text
                    assert r_ok.json()["status"] == "captured"
                    assert r_ok.json()["captured_amount_paise"] == fare.total_amount_paise
                    assert r_ok.json()["gateway_payment_id"] == pay_id_ok

                    # Duplicate verification -> 200 idempotent
                    r_dup = await client.post(
                        f"/api/v1/trips/{trip.id}/payments/verify",
                        json=req_body,
                        headers={"Authorization": f"Bearer {tok_pax}"},
                    )
                    assert r_dup.status_code == 200
                    assert r_dup.json()["id"] == r_ok.json()["id"]

                    # Conflicting payment_id on already-CAPTURED payment -> 409
                    assert (
                        await client.post(
                            f"/api/v1/trips/{trip.id}/payments/verify",
                            json={
                                "razorpay_order_id": payment.gateway_order_id,
                                "razorpay_payment_id": "pay_other_conflict",
                                "razorpay_signature": _sign_checkout(
                                    payment.gateway_order_id, "pay_other_conflict"
                                ),
                            },
                            headers={"Authorization": f"Bearer {tok_pax}"},
                        )
                    ).status_code == 409
            finally:
                app.dependency_overrides.pop(get_payment_service, None)

            async with async_session_factory() as session:
                db_pay = (
                    await session.execute(select(Payment).where(Payment.id == payment.id))
                ).scalar_one()
                assert db_pay.reconcile_lease_token is None
                assert db_pay.reconcile_lease_expires_at is None
                assert db_pay.next_reconcile_at is None
        finally:
            await _cleanup(emails, trip_ids=trip_ids)

    @pytest.mark.asyncio
    async def test_concurrent_verify_and_webhook_capture_race(self) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        _, u_pax = await _setup_user(prefix="m10_race_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_race_drv")
        emails.extend([u_pax.email, u_drv.email])

        gw = FakePaymentGatewayAdapter()
        try:
            trip, fare, payment = await _setup_completed_trip_with_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                with_reconcile_lease=True,
            )
            trip_ids.append(trip.id)
            assert payment.gateway_order_id is not None

            pay_id = f"pay_race_{uuid.uuid4().hex[:10]}"
            gw.register_payment(
                payment_id=pay_id,
                order_id=payment.gateway_order_id,
                amount_paise=fare.total_amount_paise,
                currency=fare.currency,
                status="captured",
            )
            from app.modules.payments.schemas import PaymentVerifyRequest

            verify_req = PaymentVerifyRequest(
                razorpay_order_id=payment.gateway_order_id,
                razorpay_payment_id=pay_id,
                razorpay_signature=_sign_checkout(payment.gateway_order_id, pay_id),
            )
            wh_payload = json.dumps(
                {
                    "event": "payment.captured",
                    "created_at": 1700000000,
                    "payload": {
                        "payment": {
                            "entity": {
                                "id": pay_id,
                                "order_id": payment.gateway_order_id,
                                "amount": fare.total_amount_paise,
                                "currency": fare.currency,
                                "status": "captured",
                            }
                        }
                    },
                }
            ).encode("utf-8")
            wh_sig = _sign_webhook(wh_payload)
            ev_id = f"evt_race_{uuid.uuid4().hex[:10]}"

            async def _do_verify():
                async with async_session_factory() as s:
                    return await PaymentService(s, gateway=gw).verify_online_payment(
                        current_user=u_pax, trip_id=trip.id, payload=verify_req
                    )

            async def _do_webhook():
                async with async_session_factory() as s:
                    return await WebhookService(s, gateway=gw).handle_razorpay_webhook(
                        raw_body=wh_payload, signature=wh_sig, header_event_id=ev_id
                    )

            r_ver, r_wh = await asyncio.gather(
                _do_verify(), _do_webhook(), return_exceptions=True
            )
            assert not isinstance(r_ver, Exception) or isinstance(
                r_ver, PaymentStateConflictError
            )
            assert not isinstance(r_wh, Exception)

            async with async_session_factory() as session:
                db_pay = (
                    await session.execute(select(Payment).where(Payment.id == payment.id))
                ).scalar_one()
                assert db_pay.status == PaymentStatus.CAPTURED
                assert db_pay.captured_amount_paise == fare.total_amount_paise
                assert db_pay.gateway_payment_id == pay_id
                assert db_pay.reconcile_lease_token is None
        finally:
            await _cleanup(emails, trip_ids=trip_ids)


# ===========================================================================
# 2. Phase 3D — Razorpay Webhook Tests
# ===========================================================================
class TestWebhookProcessingPhase3D:
    @pytest.mark.asyncio
    async def test_webhook_signatures_ingestion_idempotency_and_out_of_order(
        self,
    ) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []
        event_ids: list[str] = []

        _, u_pax = await _setup_user(prefix="m10_wh_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_wh_drv")
        emails.extend([u_pax.email, u_drv.email])

        gw = FakePaymentGatewayAdapter()
        try:
            trip, fare, payment = await _setup_completed_trip_with_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                with_reconcile_lease=True,
            )
            trip_ids.append(trip.id)
            assert payment.gateway_order_id is not None

            pay_id = f"pay_wh_{uuid.uuid4().hex[:10]}"
            evt_cap = f"evt_cap_{uuid.uuid4().hex[:10]}"
            evt_auth = f"evt_auth_{uuid.uuid4().hex[:10]}"
            evt_unk = f"evt_unk_{uuid.uuid4().hex[:10]}"
            evt_unmatch = f"evt_unm_{uuid.uuid4().hex[:10]}"
            event_ids.extend([evt_cap, evt_auth, evt_unk, evt_unmatch])

            async def _override_wh_svc():
                async with async_session_factory() as s:
                    yield WebhookService(s, gateway=gw)

            app.dependency_overrides[get_webhook_service] = _override_wh_svc
            try:
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    cap_body = json.dumps(
                        {
                            "event": "payment.captured",
                            "payload": {
                                "payment": {
                                    "entity": {
                                        "id": pay_id,
                                        "order_id": payment.gateway_order_id,
                                        "amount": fare.total_amount_paise,
                                        "currency": fare.currency,
                                    }
                                }
                            },
                        }
                    ).encode("utf-8")
                    cap_sig = _sign_webhook(cap_body)

                    # Invalid / missing / tampered signatures -> 401
                    assert (
                        await client.post(
                            "/api/v1/webhooks/razorpay",
                            content=cap_body,
                            headers={"X-Razorpay-Signature": "bad"},
                        )
                    ).status_code == 401
                    assert (
                        await client.post("/api/v1/webhooks/razorpay", content=cap_body)
                    ).status_code == 401
                    assert (
                        await client.post(
                            "/api/v1/webhooks/razorpay",
                            content=cap_body + b" ",
                            headers={"X-Razorpay-Signature": cap_sig},
                        )
                    ).status_code == 401

                    # Missing webhook secret -> 401
                    gw_no_sec = FakePaymentGatewayAdapter(webhook_secret="")
                    app.dependency_overrides[get_webhook_service] = (
                        lambda: WebhookService(None, gateway=gw_no_sec)  # type: ignore[arg-type]
                    )
                    assert (
                        await client.post(
                            "/api/v1/webhooks/razorpay",
                            content=cap_body,
                            headers={"X-Razorpay-Signature": cap_sig},
                        )
                    ).status_code == 401
                    app.dependency_overrides[get_webhook_service] = _override_wh_svc

                    # Invalid JSON -> 400
                    bad_json = b"{not-json"
                    assert (
                        await client.post(
                            "/api/v1/webhooks/razorpay",
                            content=bad_json,
                            headers={"X-Razorpay-Signature": _sign_webhook(bad_json)},
                        )
                    ).status_code == 400

                    # Valid payment.captured -> 200 PROCESSED
                    r_cap = await client.post(
                        "/api/v1/webhooks/razorpay",
                        content=cap_body,
                        headers={
                            "X-Razorpay-Signature": cap_sig,
                            "X-Razorpay-Event-Id": evt_cap,
                        },
                    )
                    assert r_cap.status_code == 200, r_cap.text
                    assert r_cap.json()["processing_status"] == "processed"

                    # Duplicate event_id -> 200 idempotent
                    r_dup = await client.post(
                        "/api/v1/webhooks/razorpay",
                        content=cap_body,
                        headers={
                            "X-Razorpay-Signature": cap_sig,
                            "X-Razorpay-Event-Id": evt_cap,
                        },
                    )
                    assert r_dup.status_code == 200

                    # Same event_id with different payload hash -> 409
                    alt_body = cap_body.replace(b"payment.captured", b"order.paid")
                    assert (
                        await client.post(
                            "/api/v1/webhooks/razorpay",
                            content=alt_body,
                            headers={
                                "X-Razorpay-Signature": _sign_webhook(alt_body),
                                "X-Razorpay-Event-Id": evt_cap,
                            },
                        )
                    ).status_code == 409

                    # Out-of-order payment.authorized after CAPTURED -> 200 IGNORED (never downgrades)
                    auth_body = json.dumps(
                        {
                            "event": "payment.authorized",
                            "payload": {
                                "payment": {
                                    "entity": {
                                        "id": pay_id,
                                        "order_id": payment.gateway_order_id,
                                        "amount": fare.total_amount_paise,
                                        "currency": fare.currency,
                                    }
                                }
                            },
                        }
                    ).encode("utf-8")
                    r_auth = await client.post(
                        "/api/v1/webhooks/razorpay",
                        content=auth_body,
                        headers={
                            "X-Razorpay-Signature": _sign_webhook(auth_body),
                            "X-Razorpay-Event-Id": evt_auth,
                        },
                    )
                    assert r_auth.status_code == 200
                    assert r_auth.json()["processing_status"] == "ignored"

                    # Unknown event type & unmatched payment -> 200 IGNORED
                    unk_body = json.dumps({"event": "settlement.processed", "payload": {}}).encode("utf-8")
                    r_unk = await client.post(
                        "/api/v1/webhooks/razorpay",
                        content=unk_body,
                        headers={
                            "X-Razorpay-Signature": _sign_webhook(unk_body),
                            "X-Razorpay-Event-Id": evt_unk,
                        },
                    )
                    assert r_unk.status_code == 200
                    assert r_unk.json()["processing_status"] == "ignored"

                    unm_body = json.dumps(
                        {
                            "event": "payment.captured",
                            "payload": {
                                "payment": {
                                    "entity": {
                                        "id": "pay_unknown_999",
                                        "order_id": "order_unknown_999",
                                        "amount": 5000,
                                        "currency": "INR",
                                    }
                                }
                            },
                        }
                    ).encode("utf-8")
                    r_unm = await client.post(
                        "/api/v1/webhooks/razorpay",
                        content=unm_body,
                        headers={
                            "X-Razorpay-Signature": _sign_webhook(unm_body),
                            "X-Razorpay-Event-Id": evt_unmatch,
                        },
                    )
                    assert r_unm.status_code == 200
                    assert r_unm.json()["processing_status"] == "ignored"
            finally:
                app.dependency_overrides.pop(get_webhook_service, None)

            async with async_session_factory() as session:
                db_pay = (
                    await session.execute(select(Payment).where(Payment.id == payment.id))
                ).scalar_one()
                assert db_pay.status == PaymentStatus.CAPTURED
                assert db_pay.reconcile_lease_token is None
        finally:
            await _cleanup(emails, trip_ids=trip_ids, event_ids=event_ids)

    @pytest.mark.asyncio
    async def test_webhook_lease_expiry_fencing_max_attempts_and_terminal_conflicts(
        self,
    ) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []
        event_ids: list[str] = []

        _, u_pax = await _setup_user(prefix="m10_lease_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_lease_drv")
        emails.extend([u_pax.email, u_drv.email])
        gw = FakePaymentGatewayAdapter()

        try:
            trip_fail, fare_fail, pay_fail = await _setup_completed_trip_with_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                status=PaymentStatus.FAILED,
            )
            trip_ids.append(trip_fail.id)

            # 1. Expired lease rejected even when no other worker reclaimed the event
            evt_exp = f"evt_exp_{uuid.uuid4().hex[:10]}"
            evt_max = f"evt_max_{uuid.uuid4().hex[:10]}"
            evt_term = f"evt_term_{uuid.uuid4().hex[:10]}"
            event_ids.extend([evt_exp, evt_max, evt_term])

            sha = hashlib.sha256(b"{}").hexdigest()
            async with async_session_factory() as session:
                async with session.begin():
                    ev_exp = WebhookEvent(
                        provider=PaymentProvider.FAKE,
                        event_id=evt_exp,
                        event_type="payment.captured",
                        payload_sha256=sha,
                        signature_verified=True,
                        processing_status=WebhookProcessingStatus.RECEIVED,
                        payload_sanitized={"event": "refund.created", "payload": {}},
                    )
                    ev_max = WebhookEvent(
                        provider=PaymentProvider.FAKE,
                        event_id=evt_max,
                        event_type="payment.captured",
                        payload_sha256=sha,
                        signature_verified=True,
                        processing_status=WebhookProcessingStatus.RECEIVED,
                        processing_attempts=settings.PAYMENT_WEBHOOK_MAX_ATTEMPTS,
                    )
                    session.add_all([ev_exp, ev_max])
                    await session.flush()
                    ev_exp_id = ev_exp.id
                    ev_max_id = ev_max.id

            # Force expired lease during Tx 3 by patching PAYMENT_WEBHOOK_LEASE_TTL_SECONDS to -5
            with patch.object(settings, "PAYMENT_WEBHOOK_LEASE_TTL_SECONDS", -5):
                async with async_session_factory() as session:
                    with pytest.raises(WebhookLeaseError):
                        await WebhookService(session, gateway=gw).process_webhook_event_by_id(
                            webhook_event_id=ev_exp_id,
                            parsed_payload={"event": "refund.created", "payload": {}},
                        )

            # Max attempts exhausted -> FAILED, is_retryable=False
            async with async_session_factory() as session:
                ack_max = await WebhookService(
                    session, gateway=gw
                ).process_webhook_event_by_id(webhook_event_id=ev_max_id)
                assert ack_max.processing_status == "failed"
            async with async_session_factory() as session:
                db_max = (
                    await session.execute(
                        select(WebhookEvent).where(WebhookEvent.id == ev_max_id)
                    )
                ).scalar_one()
                assert db_max.is_retryable is False

            # Late capture on terminal FAILED payment -> preserved FAILED, WebhookEvent non-retryable FAILED
            late_body = json.dumps(
                {
                    "event": "payment.captured",
                    "payload": {
                        "payment": {
                            "entity": {
                                "id": "pay_late_cap",
                                "order_id": pay_fail.gateway_order_id,
                                "amount": fare_fail.total_amount_paise,
                                "currency": fare_fail.currency,
                            }
                        }
                    },
                }
            ).encode("utf-8")
            async with async_session_factory() as session:
                ack_term = await WebhookService(
                    session, gateway=gw
                ).handle_razorpay_webhook(
                    raw_body=late_body,
                    signature=_sign_webhook(late_body),
                    header_event_id=evt_term,
                )
                assert ack_term.processing_status == "failed"

            async with async_session_factory() as session:
                db_pay_fail = (
                    await session.execute(select(Payment).where(Payment.id == pay_fail.id))
                ).scalar_one()
                assert db_pay_fail.status == PaymentStatus.FAILED
                db_ev_term = (
                    await session.execute(
                        select(WebhookEvent).where(WebhookEvent.event_id == evt_term)
                    )
                ).scalar_one()
                assert db_ev_term.is_retryable is False
        finally:
            await _cleanup(emails, trip_ids=trip_ids, event_ids=event_ids)
