"""
RideFlow — Milestone 14D.3 Focused Tests:
- API-025: GET /api/v1/payments (passenger payment history)
- API-026: GET /api/v1/refunds (passenger refund history)
- API-029: GET /api/v1/payments/{payment_id} (direct payment lookup)
- API-043: GET /api/v1/admin/payments & GET /api/v1/admin/refunds (global admin lists)
- FIN-003: Razorpay Test-Mode adapter + webhook verification via httpx.MockTransport
"""

from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import uuid

import httpx
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, text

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
from app.modules.fares.service import FareService
from app.modules.payments.gateway import RazorpayGatewayAdapter
from app.modules.payments.models import (
    CancellationCharge,
    DriverBalance,
    DriverLedgerEntry,
    FinancialAuditLog,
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
from app.modules.payments.refunds import RefundService
from app.modules.payments.router import (
    get_payment_service,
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
    return f"M14D3-{uuid.uuid4().hex[:6].upper()}"


def _license() -> str:
    return f"DL14D3-{uuid.uuid4().hex[:8].upper()}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


def _sign_hmac(secret: str, payload: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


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


async def _create_completed_trip(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    with_fare: bool = True,
) -> Trip:
    now = datetime.now(timezone.utc)
    async with async_session_factory() as session:
        async with session.begin():
            ride = RideRequest(
                passenger_id=passenger_id,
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
            session.add(ride)
            await session.flush()

            dispatch = RideDispatch(
                ride_request_id=ride.id,
                driver_profile_id=driver_profile_id,
                status=DispatchStatus.COMPLETED,
                assigned_at=now - timedelta(minutes=10),
            )
            session.add(dispatch)
            await session.flush()

            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=dispatch.id,
                passenger_id=passenger_id,
                driver_profile_id=driver_profile_id,
                status=TripStatus.COMPLETED,
                accepted_at=now - timedelta(minutes=8),
                started_at=now - timedelta(minutes=6),
                completed_at=now,
            )
            session.add(trip)
            await session.flush()
            if with_fare:
                await FareService(session).finalize_trip_fare(
                    trip=trip, ride=ride, finalized_at=now
                )
            return trip


async def _cleanup(
    *,
    user_ids: list[uuid.UUID] | None = None,
    driver_ids: list[uuid.UUID] | None = None,
    trip_ids: list[uuid.UUID] | None = None,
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
# 1. API-025, API-026, API-029, API-043: History, Direct Lookup & Admin Lists
# ===========================================================================
class TestPaymentAndRefundHistoryAPIs:
    @pytest.mark.asyncio
    async def test_passenger_history_direct_lookup_and_admin_global_lists(self) -> None:
        p1_tok, p1 = await _setup_user(prefix="m14d3_p1", role="passenger")
        p2_tok, p2 = await _setup_user(prefix="m14d3_p2", role="passenger")
        d_tok, drv_u, drv_p = await _setup_driver(prefix="m14d3_d")
        adm_tok, admin = await _setup_user(
            prefix="m14d3_adm", role="passenger", make_admin=True
        )
        trip_ids: list[uuid.UUID] = []

        try:
            t1 = await _create_completed_trip(
                passenger_id=p1.id, driver_profile_id=drv_p.id, with_fare=False
            )
            t2 = await _create_completed_trip(
                passenger_id=p1.id, driver_profile_id=drv_p.id, with_fare=False
            )
            t3 = await _create_completed_trip(
                passenger_id=p2.id, driver_profile_id=drv_p.id, with_fare=False
            )
            trip_ids.extend([t1.id, t2.id, t3.id])

            now = datetime.now(timezone.utc)
            async with async_session_factory() as s:
                async with s.begin():
                    pay1 = Payment(
                        trip_id=t1.id,
                        passenger_id=p1.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.RAZORPAY,
                        status=PaymentStatus.CAPTURED,
                        currency="INR",
                        amount_paise=25000,
                        captured_amount_paise=25000,
                        refunded_amount_paise=5000,
                        gateway_order_id="order_p1_1",
                        gateway_payment_id="pay_p1_1",
                        idempotency_key=f"m14d3-pay1-{uuid.uuid4().hex}",
                        paid_at=now - timedelta(hours=2),
                        created_at=now - timedelta(hours=2),
                        updated_at=now - timedelta(hours=2),
                    )
                    pay2 = Payment(
                        trip_id=t2.id,
                        passenger_id=p1.id,
                        method=PaymentMethod.CASH,
                        provider=PaymentProvider.CASH,
                        status=PaymentStatus.FAILED,
                        currency="INR",
                        amount_paise=15000,
                        captured_amount_paise=0,
                        refunded_amount_paise=0,
                        idempotency_key=f"m14d3-pay2-{uuid.uuid4().hex}",
                        failed_at=now - timedelta(hours=1),
                        created_at=now - timedelta(hours=1),
                        updated_at=now - timedelta(hours=1),
                    )
                    pay3 = Payment(
                        trip_id=t3.id,
                        passenger_id=p2.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.CAPTURED,
                        currency="INR",
                        amount_paise=42000,
                        captured_amount_paise=42000,
                        refunded_amount_paise=10000,
                        gateway_order_id="order_p2_1",
                        gateway_payment_id="pay_p2_1",
                        idempotency_key=f"m14d3-pay3-{uuid.uuid4().hex}",
                        paid_at=now,
                        created_at=now,
                        updated_at=now,
                    )
                    s.add_all([pay1, pay2, pay3])
                    await s.flush()

                    ref1 = Refund(
                        payment_id=pay1.id,
                        trip_id=t1.id,
                        passenger_id=p1.id,
                        initiated_by_user_id=admin.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.RAZORPAY,
                        status=RefundStatus.SUCCEEDED,
                        amount_paise=5000,
                        currency="INR",
                        reason="Route detour goodwill refund",
                        gateway_refund_id="rfnd_p1_1",
                        manual_review_required=False,
                        idempotency_key=f"m14d3-ref1-{uuid.uuid4().hex}",
                        processed_at=now - timedelta(minutes=30),
                        created_at=now - timedelta(minutes=30),
                        updated_at=now - timedelta(minutes=30),
                    )
                    ref2 = Refund(
                        payment_id=pay3.id,
                        trip_id=t3.id,
                        passenger_id=p2.id,
                        initiated_by_user_id=admin.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=RefundStatus.FAILED,
                        amount_paise=10000,
                        currency="INR",
                        reason="Overcharge adjustment",
                        manual_review_required=True,
                        idempotency_key=f"m14d3-ref2-{uuid.uuid4().hex}",
                        failed_at=now - timedelta(minutes=10),
                        created_at=now - timedelta(minutes=10),
                        updated_at=now - timedelta(minutes=10),
                    )
                    s.add_all([ref1, ref2])
                    await s.flush()

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # Auth checks
                assert (await client.get("/api/v1/payments")).status_code == 401
                assert (await client.get("/api/v1/refunds")).status_code == 401
                assert (
                    await client.get("/api/v1/payments", headers=_headers(d_tok))
                ).status_code == 403
                assert (
                    await client.get("/api/v1/refunds", headers=_headers(adm_tok))
                ).status_code == 403

                # API-025: Passenger 1 payment history (scoped + ordered newest-first + filters)
                p1_list = await client.get(
                    "/api/v1/payments", headers=_headers(p1_tok)
                )
                assert p1_list.status_code == 200, p1_list.text
                p1_body = p1_list.json()
                assert p1_body["total"] == 2
                assert [item["id"] for item in p1_body["items"]] == [
                    str(pay2.id),
                    str(pay1.id),
                ]
                assert "gateway_raw_response" not in p1_body["items"][0]

                p1_cap = await client.get(
                    "/api/v1/payments",
                    headers=_headers(p1_tok),
                    params={"status": "captured", "limit": 1, "offset": 0},
                )
                assert p1_cap.status_code == 200
                assert p1_cap.json()["total"] == 1
                assert p1_cap.json()["items"][0]["id"] == str(pay1.id)
                assert p1_cap.json()["items"][0]["amount_paise"] == 25000

                # API-029: Direct payment lookup ownership & non-leakage
                assert (
                    await client.get(
                        f"/api/v1/payments/{pay1.id}", headers=_headers(p1_tok)
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        f"/api/v1/payments/{pay3.id}", headers=_headers(p1_tok)
                    )
                ).status_code == 404
                assert (
                    await client.get(
                        f"/api/v1/payments/{uuid.uuid4()}", headers=_headers(p1_tok)
                    )
                ).status_code == 404
                assert (
                    await client.get(
                        f"/api/v1/payments/{pay1.id}", headers=_headers(d_tok)
                    )
                ).status_code == 403
                assert (
                    await client.get(
                        f"/api/v1/payments/{pay3.id}", headers=_headers(adm_tok)
                    )
                ).status_code == 200

                # API-026: Passenger 1 refund history
                r1_list = await client.get(
                    "/api/v1/refunds", headers=_headers(p1_tok)
                )
                assert r1_list.status_code == 200, r1_list.text
                r1_body = r1_list.json()
                assert r1_body["total"] == 1
                assert r1_body["items"][0]["id"] == str(ref1.id)
                assert r1_body["items"][0]["amount_paise"] == 5000
                assert "creation_lease_token" not in r1_body["items"][0]

                # API-043: Admin global payment & refund lists + RBAC + filters
                for non_adm in (p1_tok, d_tok):
                    assert (
                        await client.get(
                            "/api/v1/admin/payments", headers=_headers(non_adm)
                        )
                    ).status_code == 403
                    assert (
                        await client.get(
                            "/api/v1/admin/refunds", headers=_headers(non_adm)
                        )
                    ).status_code == 403

                adm_pay = await client.get(
                    "/api/v1/admin/payments",
                    headers=_headers(adm_tok),
                    params={"provider": "razorpay", "passenger_id": str(p1.id)},
                )
                assert adm_pay.status_code == 200, adm_pay.text
                assert adm_pay.json()["total"] >= 1
                assert any(
                    item["id"] == str(pay1.id) for item in adm_pay.json()["items"]
                )

                adm_ref = await client.get(
                    "/api/v1/admin/refunds",
                    headers=_headers(adm_tok),
                    params={"manual_review_required": "true"},
                )
                assert adm_ref.status_code == 200, adm_ref.text
                assert adm_ref.json()["total"] >= 1
                assert any(
                    item["id"] == str(ref2.id) for item in adm_ref.json()["items"]
                )
        finally:
            await _cleanup(
                user_ids=[p1.id, p2.id, drv_u.id, admin.id],
                driver_ids=[drv_p.id],
                trip_ids=trip_ids,
            )


# ===========================================================================
# 2. FIN-003: Razorpay Test-Mode Verification (MockTransport)
# ===========================================================================
class TestRazorpayTestModeVerificationFIN003:
    @pytest.mark.asyncio
    async def test_razorpay_order_verify_fetch_refund_and_webhook_replay(self) -> None:
        p_tok, pax = await _setup_user(prefix="m14d3_rzp_p", role="passenger")
        _, drv_u, drv_p = await _setup_driver(prefix="m14d3_rzp_d")
        adm_tok, admin = await _setup_user(
            prefix="m14d3_rzp_a", role="passenger", make_admin=True
        )
        trip_ids: list[uuid.UUID] = []
        event_ids: list[str] = []

        key_id = "rzp_test_m14d3_key"
        key_secret = "rzp_test_m14d3_secret"
        wh_secret = "rzp_test_m14d3_wh_secret"
        created_order_id = f"order_rzp_{uuid.uuid4().hex[:10]}"
        gw_payment_id = f"pay_rzp_{uuid.uuid4().hex[:10]}"
        gw_refund_id = f"rfnd_rzp_{uuid.uuid4().hex[:10]}"
        expected_amount: dict[str, int] = {"value": 0}
        calls: list[tuple[str, str]] = []

        def _mock_handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.url.path))
            if request.method == "POST" and request.url.path == "/v1/orders":
                body = json.loads(request.content.decode("utf-8"))
                expected_amount["value"] = body["amount"]
                return httpx.Response(
                    200,
                    json={
                        "id": created_order_id,
                        "entity": "order",
                        "amount": body["amount"],
                        "currency": body["currency"],
                        "status": "created",
                    },
                )
            if (
                request.method == "GET"
                and request.url.path == f"/v1/payments/{gw_payment_id}"
            ):
                return httpx.Response(
                    200,
                    json={
                        "id": gw_payment_id,
                        "entity": "payment",
                        "order_id": created_order_id,
                        "amount": expected_amount["value"],
                        "currency": "INR",
                        "status": "captured",
                        "captured": True,
                    },
                )
            if (
                request.method == "POST"
                and request.url.path == f"/v1/payments/{gw_payment_id}/refund"
            ):
                body = json.loads(request.content.decode("utf-8"))
                return httpx.Response(
                    200,
                    json={
                        "id": gw_refund_id,
                        "entity": "refund",
                        "payment_id": gw_payment_id,
                        "amount": body["amount"],
                        "currency": "INR",
                        "status": "processed",
                    },
                )
            return httpx.Response(404, json={"error": {"description": "not mocked"}})

        adapter = RazorpayGatewayAdapter(
            key_id=key_id,
            key_secret=key_secret,
            webhook_secret=wh_secret,
            transport=httpx.MockTransport(_mock_handler),
        )

        async def _ovr_pay():
            async with async_session_factory() as s:
                yield PaymentService(s, gateway=adapter)

        async def _ovr_ref():
            async with async_session_factory() as s:
                yield RefundService(s, gateway=adapter)

        async def _ovr_wh():
            async with async_session_factory() as s:
                yield WebhookService(s, gateway=adapter)

        app.dependency_overrides[get_payment_service] = _ovr_pay
        app.dependency_overrides[get_refund_service] = _ovr_ref
        app.dependency_overrides[get_webhook_service] = _ovr_wh

        try:
            trip = await _create_completed_trip(
                passenger_id=pax.id, driver_profile_id=drv_p.id, with_fare=True
            )
            trip_ids.append(trip.id)

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                # 1. Test-mode order creation
                init_res = await client.post(
                    f"/api/v1/trips/{trip.id}/payments",
                    headers=_headers(p_tok, "m14d3-rzp-init"),
                    json={"method": "online_gateway"},
                )
                assert init_res.status_code == 201, init_res.text
                init_body = init_res.json()
                assert init_body["checkout_key_id"] == key_id
                assert init_body["checkout_order_id"] == created_order_id
                payment_id = init_body["payment"]["id"]
                amount_paise = init_body["payment"]["amount_paise"]

                # 2. Checkout signature rejection on tampered signature
                bad_ver = await client.post(
                    f"/api/v1/trips/{trip.id}/payments/verify",
                    headers=_headers(p_tok),
                    json={
                        "razorpay_order_id": created_order_id,
                        "razorpay_payment_id": gw_payment_id,
                        "razorpay_signature": "tampered",
                    },
                )
                assert bad_ver.status_code == 422

                # 3. Valid checkout signature + authoritative fetch -> CAPTURED
                valid_sig = _sign_hmac(
                    key_secret, f"{created_order_id}|{gw_payment_id}".encode("utf-8")
                )
                ok_ver = await client.post(
                    f"/api/v1/trips/{trip.id}/payments/verify",
                    headers=_headers(p_tok),
                    json={
                        "razorpay_order_id": created_order_id,
                        "razorpay_payment_id": gw_payment_id,
                        "razorpay_signature": valid_sig,
                    },
                )
                assert ok_ver.status_code == 200, ok_ver.text
                assert ok_ver.json()["status"] == "captured"
                assert ok_ver.json()["provider"] == "razorpay"

                # 4. Refund creation via Razorpay adapter
                ref_res = await client.post(
                    f"/api/v1/payments/{payment_id}/refunds",
                    headers=_headers(adm_tok, "m14d3-rzp-ref"),
                    json={"amount_paise": amount_paise // 2, "reason": "Test mode refund"},
                )
                assert ref_res.status_code == 201, ref_res.text
                assert ref_res.json()["status"] == "succeeded"
                assert ref_res.json()["gateway_refund_id"] == gw_refund_id

                # 5. Webhook raw-body HMAC verification, duplicate idempotency & 409 conflict
                evt_id = f"evt_m14d3_{uuid.uuid4().hex[:10]}"
                event_ids.append(evt_id)
                wh_payload = json.dumps(
                    {
                        "event": "payment.captured",
                        "payload": {
                            "payment": {
                                "entity": {
                                    "id": gw_payment_id,
                                    "order_id": created_order_id,
                                    "amount": amount_paise,
                                    "currency": "INR",
                                    "status": "captured",
                                    "captured": True,
                                }
                            }
                        },
                    }
                ).encode("utf-8")

                bad_wh = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=wh_payload,
                    headers={
                        "X-Razorpay-Signature": "bad_sig",
                        "X-Razorpay-Event-Id": evt_id,
                    },
                )
                assert bad_wh.status_code == 401

                ok_wh = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=wh_payload,
                    headers={
                        "X-Razorpay-Signature": _sign_hmac(wh_secret, wh_payload),
                        "X-Razorpay-Event-Id": evt_id,
                    },
                )
                assert ok_wh.status_code == 200, ok_wh.text
                assert ok_wh.json()["processing_status"] == "ignored"

                dup_wh = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=wh_payload,
                    headers={
                        "X-Razorpay-Signature": _sign_hmac(wh_secret, wh_payload),
                        "X-Razorpay-Event-Id": evt_id,
                    },
                )
                assert dup_wh.status_code == 200
                assert dup_wh.json()["processing_status"] == "ignored"

                conflict_payload = json.dumps(
                    {
                        "event": "payment.captured",
                        "payload": {"tampered": True},
                    }
                ).encode("utf-8")
                conflict_wh = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=conflict_payload,
                    headers={
                        "X-Razorpay-Signature": _sign_hmac(wh_secret, conflict_payload),
                        "X-Razorpay-Event-Id": evt_id,
                    },
                )
                assert conflict_wh.status_code == 409

            assert ("POST", "/v1/orders") in calls
            assert ("GET", f"/v1/payments/{gw_payment_id}") in calls
            assert ("POST", f"/v1/payments/{gw_payment_id}/refund") in calls
        finally:
            app.dependency_overrides.clear()
            await _cleanup(
                user_ids=[pax.id, drv_u.id, admin.id],
                driver_ids=[drv_p.id],
                trip_ids=trip_ids,
                event_ids=event_ids,
            )
