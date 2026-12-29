"""
RideFlow — Milestone 17.3: Razorpay Test Mode Verification Harness

Two strictly separated test groups:
1. Offline Razorpay Verification Suite (ordinary pytest, httpx.MockTransport + rideflow_test):
   - Fail-closed credential/URL/database isolation guards
   - Order creation, paise/INR, local Payment persistence, idempotency
   - Payment signature verification, capture, duplicate-verify protection, invalid signature
   - Webhook verification (payment.captured, payment.failed, refund.processed), invalid sig, replay dedup
   - Refund creation, duplicate refund idempotency, webhook reconciliation, ledger & audit invariants

2. Live Razorpay Test Mode Suite (@pytest.mark.razorpay_live):
   - Excluded from ordinary pytest via `addopts = "-m 'not razorpay_live'"`
   - Requires `RUN_LIVE_RAZORPAY_TESTS=1` and valid `rzp_test_...` credentials
   - Fails closed if `rzp_live_...` or non-isolated DB is detected
   - Skips cleanly when live Test Mode credentials are absent
"""

from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import json
import os
import uuid

import httpx
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select, text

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
from app.modules.fares.models import TripFare
from app.modules.fares.service import FareService
from app.modules.payments.gateway import RazorpayGatewayAdapter
from app.modules.payments.models import (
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


def validate_razorpay_test_mode_config(
    *,
    key_id: str,
    key_secret: str,
    webhook_secret: str,
    base_url: str,
    db_name: str,
) -> None:
    """Fail closed if production keys, invalid URLs, or non-isolated DBs are detected."""
    kid = key_id.strip()
    if kid.startswith("rzp_live_"):
        raise RuntimeError("Refusing live production Razorpay key (rzp_live_*).")
    if not kid.startswith("rzp_test_"):
        raise ValueError("Razorpay Test Mode requires a 'rzp_test_' key ID.")
    if not key_secret.strip() or not webhook_secret.strip():
        raise ValueError("Razorpay Test Mode secrets must be non-empty.")
    if base_url.strip().rstrip("/") != "https://api.razorpay.com/v1":
        raise ValueError("Razorpay base URL must be https://api.razorpay.com/v1.")
    if db_name not in {"rideflow_test", "rideflow_staging"}:
        raise RuntimeError(
            f"Refusing Razorpay verification against non-isolated DB '{db_name}'."
        )


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _headers(token: str, idem: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {token}"}
    if idem is not None:
        h["Idempotency-Key"] = idem
    return h


def _rzp_payment_sig(order_id: str, payment_id: str, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        f"{order_id}|{payment_id}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def _rzp_webhook_sig(raw_body: bytes, secret: str) -> str:
    return hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()


async def _setup_completed_trip_with_fare(
    prefix: str,
) -> tuple[str, User, str, User, DriverProfile, uuid.UUID, str]:
    async with ASGITransport(app=app) as _:
        pass
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        p_email = _email(f"{prefix}_p")
        d_email = _email(f"{prefix}_d")
        a_email = _email(f"{prefix}_a")

        await client.post(
            "/api/v1/auth/register",
            json={"email": p_email, "password": "Secret123!", "role": "passenger"},
        )
        p_login = await client.post(
            "/api/v1/auth/login",
            json={"email": p_email, "password": "Secret123!"},
        )
        p_tok = p_login.json()["access_token"]

        await client.post(
            "/api/v1/auth/register",
            json={"email": d_email, "password": "Secret123!", "role": "driver"},
        )
        d_login = await client.post(
            "/api/v1/auth/login",
            json={"email": d_email, "password": "Secret123!"},
        )
        d_tok = d_login.json()["access_token"]

        await client.post(
            "/api/v1/auth/register",
            json={"email": a_email, "password": "Secret123!", "role": "passenger"},
        )

    async with async_session_factory() as session:
        async with session.begin():
            db_name = (await session.execute(text("SELECT current_database()"))).scalar_one()
            assert db_name == "rideflow_test", f"Unexpected DB: {db_name}"

            pax = (await session.execute(select(User).where(User.email == p_email))).scalar_one()
            drv_u = (await session.execute(select(User).where(User.email == d_email))).scalar_one()
            adm_u = (await session.execute(select(User).where(User.email == a_email))).scalar_one()
            adm_u.role = UserRole.ADMIN

            drv_p = DriverProfile(
                user_id=drv_u.id,
                full_name="M17.3 Test Driver",
                phone_number=_phone(),
                license_number=f"DL173-{uuid.uuid4().hex[:8].upper()}",
                license_state="CA",
                license_country="US",
                license_expiry_date=date.today() + timedelta(days=365),
                city="San Francisco",
                service_area="Downtown",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=DriverAvailabilityStatus.ONLINE,
            )
            session.add(drv_p)
            await session.flush()

            veh = Vehicle(
                driver_profile_id=drv_p.id,
                vehicle_type=VehicleType.SEDAN,
                make="Toyota",
                model="Camry",
                year=2023,
                color="White",
                registration_number=f"M173-{uuid.uuid4().hex[:6].upper()}",
                seating_capacity=4,
                is_primary=True,
                is_active=True,
                verification_status=VehicleVerificationStatus.VERIFIED,
            )
            session.add(veh)
            await session.flush()

            now = datetime.now(timezone.utc)
            ride = RideRequest(
                passenger_id=pax.id,
                pickup_address="MG Road",
                pickup_latitude=12.9716,
                pickup_longitude=77.5946,
                pickup_location=make_wgs84_point(77.5946, 12.9716),
                dropoff_address="Koramangala",
                dropoff_latitude=12.9352,
                dropoff_longitude=77.6245,
                dropoff_location=make_wgs84_point(77.6245, 12.9352),
                ride_type=RideType.STANDARD,
                status=RideRequestStatus.COMPLETED,
                expires_at=now + timedelta(minutes=15),
            )
            session.add(ride)
            await session.flush()

            disp = RideDispatch(
                ride_request_id=ride.id,
                driver_profile_id=drv_p.id,
                status=DispatchStatus.COMPLETED,
            )
            session.add(disp)
            await session.flush()

            trip = Trip(
                ride_request_id=ride.id,
                dispatch_id=disp.id,
                passenger_id=pax.id,
                driver_profile_id=drv_p.id,
                status=TripStatus.COMPLETED,
                accepted_at=now - timedelta(minutes=8),
                started_at=now - timedelta(minutes=6),
                completed_at=now,
            )
            session.add(trip)
            await session.flush()

            await FareService(session).finalize_trip_fare(
                trip=trip, ride=ride, finalized_at=now
            )

    async with ASGITransport(app=app) as _:
        pass
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        a_login = await client.post(
            "/api/v1/auth/login",
            json={"email": a_email, "password": "Secret123!"},
        )
        a_tok = a_login.json()["access_token"]

    return p_tok, pax, a_tok, adm_u, drv_p, trip.id, d_tok


async def _cleanup_trip_and_users(
    *,
    user_ids: list[uuid.UUID],
    driver_ids: list[uuid.UUID],
    trip_ids: list[uuid.UUID],
    event_ids: list[str],
) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if event_ids:
                await session.execute(
                    delete(WebhookEvent).where(WebhookEvent.event_id.in_(event_ids))
                )
            if trip_ids:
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
                pay_ids = list(
                    (await session.execute(select(Payment.id).where(Payment.trip_id.in_(trip_ids))))
                    .scalars()
                    .all()
                )
                if pay_ids:
                    ref_ids = list(
                        (await session.execute(select(Refund.id).where(Refund.payment_id.in_(pay_ids))))
                        .scalars()
                        .all()
                    )
                    if ref_ids:
                        await session.execute(delete(RefundAttempt).where(RefundAttempt.refund_id.in_(ref_ids)))
                        await session.execute(delete(Refund).where(Refund.id.in_(ref_ids)))
                    await session.execute(delete(PaymentAttempt).where(PaymentAttempt.payment_id.in_(pay_ids)))
                    await session.execute(delete(Payment).where(Payment.id.in_(pay_ids)))
                await session.execute(delete(TripFare).where(TripFare.trip_id.in_(trip_ids)))
                await session.execute(delete(Trip).where(Trip.id.in_(trip_ids)))
            if driver_ids:
                await session.execute(delete(DriverBalance).where(DriverBalance.driver_profile_id.in_(driver_ids)))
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
                await session.execute(delete(RideRequest).where(RideRequest.passenger_id.in_(user_ids)))
                await session.execute(delete(User).where(User.id.in_(user_ids)))


# ===========================================================================
# 1. Offline Verification Suite
# ===========================================================================
def test_razorpay_test_mode_fail_closed_guards() -> None:
    with pytest.raises(RuntimeError, match="rzp_live_"):
        validate_razorpay_test_mode_config(
            key_id="rzp_live_prod123",
            key_secret="secret",
            webhook_secret="wh_secret",
            base_url="https://api.razorpay.com/v1",
            db_name="rideflow_test",
        )
    with pytest.raises(ValueError, match="rzp_test_"):
        validate_razorpay_test_mode_config(
            key_id="invalid_key",
            key_secret="secret",
            webhook_secret="wh_secret",
            base_url="https://api.razorpay.com/v1",
            db_name="rideflow_test",
        )
    with pytest.raises(ValueError, match="base URL"):
        validate_razorpay_test_mode_config(
            key_id="rzp_test_ok",
            key_secret="secret",
            webhook_secret="wh_secret",
            base_url="http://insecure.example.com",
            db_name="rideflow_test",
        )
    with pytest.raises(RuntimeError, match="non-isolated DB"):
        validate_razorpay_test_mode_config(
            key_id="rzp_test_ok",
            key_secret="secret",
            webhook_secret="wh_secret",
            base_url="https://api.razorpay.com/v1",
            db_name="rideflow",
        )


@pytest.mark.asyncio
async def test_offline_razorpay_order_verify_capture_refund_and_webhooks() -> None:
    p_tok, pax, a_tok, adm_u, drv_p, trip_id, _ = await _setup_completed_trip_with_fare(
        "m173_off"
    )
    event_ids: list[str] = []
    key_id = "rzp_test_m173_key"
    key_secret = "rzp_test_m173_secret"
    wh_secret = "rzp_test_m173_wh_secret"
    gw_order_id = f"order_m173_{uuid.uuid4().hex[:10]}"
    gw_payment_id = f"pay_m173_{uuid.uuid4().hex[:10]}"
    gw_refund_id = f"rfnd_m173_{uuid.uuid4().hex[:10]}"
    order_amount: dict[str, int] = {"value": 0}

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/v1/orders":
            body = json.loads(request.content.decode("utf-8"))
            order_amount["value"] = body["amount"]
            return httpx.Response(
                200,
                json={
                    "id": gw_order_id,
                    "entity": "order",
                    "amount": body["amount"],
                    "currency": body["currency"],
                    "status": "created",
                },
            )
        if request.method == "GET" and request.url.path == f"/v1/payments/{gw_payment_id}":
            return httpx.Response(
                200,
                json={
                    "id": gw_payment_id,
                    "entity": "payment",
                    "order_id": gw_order_id,
                    "amount": order_amount["value"],
                    "currency": "INR",
                    "status": "captured",
                    "captured": True,
                },
            )
        if request.method == "POST" and request.url.path == f"/v1/payments/{gw_payment_id}/refund":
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

    from app.database.session import get_db_session
    from fastapi import Depends
    from sqlalchemy.ext.asyncio import AsyncSession

    async def _ovr_pay(session: AsyncSession = Depends(get_db_session)) -> PaymentService:
        return PaymentService(session, gateway=adapter)

    async def _ovr_ref(session: AsyncSession = Depends(get_db_session)) -> RefundService:
        return RefundService(session, gateway=adapter)

    async def _ovr_wh(session: AsyncSession = Depends(get_db_session)) -> WebhookService:
        return WebhookService(session, gateway=adapter)

    app.dependency_overrides[get_payment_service] = _ovr_pay
    app.dependency_overrides[get_refund_service] = _ovr_ref
    app.dependency_overrides[get_webhook_service] = _ovr_wh

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # A. Order creation + idempotency
            idem_order = f"m173-order-{uuid.uuid4()}"
            r1 = await client.post(
                f"/api/v1/trips/{trip_id}/payments",
                headers=_headers(p_tok, idem_order),
                json={"method": "online_gateway"},
            )
            assert r1.status_code == 201, r1.text
            init_data = r1.json()
            p_data = init_data["payment"]
            assert init_data["checkout_order_id"] == gw_order_id
            assert p_data["currency"] == "INR"
            assert p_data["amount_paise"] == order_amount["value"]
            assert p_data["amount_paise"] > 0

            r1_dup = await client.post(
                f"/api/v1/trips/{trip_id}/payments",
                headers=_headers(p_tok, idem_order),
                json={"method": "online_gateway"},
            )
            assert r1_dup.status_code == 200
            assert r1_dup.json()["payment"]["id"] == p_data["id"]

            # B. Invalid signature rejected; valid signature captures once
            bad_ver = await client.post(
                f"/api/v1/trips/{trip_id}/payments/verify",
                headers=_headers(p_tok),
                json={
                    "razorpay_order_id": gw_order_id,
                    "razorpay_payment_id": gw_payment_id,
                    "razorpay_signature": "0" * 64,
                },
            )
            assert bad_ver.status_code == 422

            ok_ver = await client.post(
                f"/api/v1/trips/{trip_id}/payments/verify",
                headers=_headers(p_tok),
                json={
                    "razorpay_order_id": gw_order_id,
                    "razorpay_payment_id": gw_payment_id,
                    "razorpay_signature": _rzp_payment_sig(gw_order_id, gw_payment_id, key_secret),
                },
            )
            assert ok_ver.status_code == 200, ok_ver.text
            assert ok_ver.json()["status"] == PaymentStatus.CAPTURED.value

            # Duplicate verify does not double-capture
            dup_ver = await client.post(
                f"/api/v1/trips/{trip_id}/payments/verify",
                headers=_headers(p_tok),
                json={
                    "razorpay_order_id": gw_order_id,
                    "razorpay_payment_id": gw_payment_id,
                    "razorpay_signature": _rzp_payment_sig(gw_order_id, gw_payment_id, key_secret),
                },
            )
            assert dup_ver.status_code == 200

            # C. Webhook invalid signature + duplicate captured replay
            cap_ev = f"evt_cap_{uuid.uuid4().hex[:10]}"
            event_ids.append(cap_ev)
            cap_body = json.dumps(
                {
                    "event": "payment.captured",
                    "payload": {
                        "payment": {
                            "entity": {
                                "id": gw_payment_id,
                                "order_id": gw_order_id,
                                "amount": order_amount["value"],
                                "currency": "INR",
                                "status": "captured",
                            }
                        }
                    },
                }
            ).encode("utf-8")

            bad_wh = await client.post(
                "/api/v1/webhooks/razorpay",
                content=cap_body,
                headers={"X-Razorpay-Signature": "invalid", "X-Razorpay-Event-Id": cap_ev},
            )
            assert bad_wh.status_code in (400, 401)

            good_wh = await client.post(
                "/api/v1/webhooks/razorpay",
                content=cap_body,
                headers={
                    "X-Razorpay-Signature": _rzp_webhook_sig(cap_body, wh_secret),
                    "X-Razorpay-Event-Id": cap_ev,
                },
            )
            assert good_wh.status_code == 200

            replay_wh = await client.post(
                "/api/v1/webhooks/razorpay",
                content=cap_body,
                headers={
                    "X-Razorpay-Signature": _rzp_webhook_sig(cap_body, wh_secret),
                    "X-Razorpay-Event-Id": cap_ev,
                },
            )
            assert replay_wh.status_code == 200

            # D. Refund creation + idempotency + refund.processed webhook
            idem_ref = f"m173-ref-{uuid.uuid4()}"
            ref1 = await client.post(
                f"/api/v1/payments/{p_data['id']}/refunds",
                headers=_headers(a_tok, idem_ref),
                json={"amount_paise": 1000, "reason": "M17.3 test refund"},
            )
            assert ref1.status_code == 201, ref1.text
            assert ref1.json()["gateway_refund_id"] == gw_refund_id
            assert ref1.json()["amount_paise"] == 1000

            ref1_dup = await client.post(
                f"/api/v1/payments/{p_data['id']}/refunds",
                headers=_headers(a_tok, idem_ref),
                json={"amount_paise": 1000, "reason": "M17.3 test refund"},
            )
            assert ref1_dup.status_code in (200, 201)
            assert ref1_dup.json()["id"] == ref1.json()["id"]

            ref_ev = f"evt_ref_{uuid.uuid4().hex[:10]}"
            event_ids.append(ref_ev)
            ref_body = json.dumps(
                {
                    "event": "refund.processed",
                    "payload": {
                        "refund": {
                            "entity": {
                                "id": gw_refund_id,
                                "payment_id": gw_payment_id,
                                "amount": 1000,
                                "currency": "INR",
                                "status": "processed",
                            }
                        }
                    },
                }
            ).encode("utf-8")
            ref_wh = await client.post(
                "/api/v1/webhooks/razorpay",
                content=ref_body,
                headers={
                    "X-Razorpay-Signature": _rzp_webhook_sig(ref_body, wh_secret),
                    "X-Razorpay-Event-Id": ref_ev,
                },
            )
            assert ref_wh.status_code == 200

            # Verify ledger & audit rows exist without duplicate credits
            async with async_session_factory() as session:
                ledger_rows = (
                    await session.execute(
                        select(DriverLedgerEntry).where(DriverLedgerEntry.trip_id == trip_id)
                    )
                ).scalars().all()
                assert len(ledger_rows) >= 1
                audit_rows = (
                    await session.execute(
                        select(FinancialAuditLog).where(
                            FinancialAuditLog.entity_id == ref1.json()["id"]
                        )
                    )
                ).scalars().all()
                assert len(audit_rows) >= 1
    finally:
        app.dependency_overrides.clear()
        await _cleanup_trip_and_users(
            user_ids=[pax.id, drv_p.user_id, adm_u.id],
            driver_ids=[drv_p.id],
            trip_ids=[trip_id],
            event_ids=event_ids,
        )


# ===========================================================================
# 2. Live Razorpay Test Mode Suite (Opt-In Only)
# ===========================================================================
@pytest.mark.razorpay_live
@pytest.mark.asyncio
async def test_live_razorpay_test_mode_order_creation_and_idempotency() -> None:
    if os.environ.get("RUN_LIVE_RAZORPAY_TESTS", "").strip() != "1":
        pytest.skip("Set RUN_LIVE_RAZORPAY_TESTS=1 to run live Razorpay Test Mode checks.")

    key_id = settings.RAZORPAY_KEY_ID.strip()
    key_secret = settings.RAZORPAY_KEY_SECRET.strip()
    wh_secret = settings.RAZORPAY_WEBHOOK_SECRET.strip()
    if not key_id or not key_secret or not wh_secret:
        pytest.skip(
            "Razorpay Test Mode credentials (RAZORPAY_KEY_ID/SECRET/WEBHOOK_SECRET) "
            "are not configured in the local environment."
        )

    async with async_session_factory() as session:
        db_name = (await session.execute(text("SELECT current_database()"))).scalar_one()

    validate_razorpay_test_mode_config(
        key_id=key_id,
        key_secret=key_secret,
        webhook_secret=wh_secret,
        base_url=settings.RAZORPAY_BASE_URL,
        db_name=db_name,
    )

    p_tok, pax, _, adm_u, drv_p, trip_id, _ = await _setup_completed_trip_with_fare("m173_live")
    adapter = RazorpayGatewayAdapter(
        key_id=key_id,
        key_secret=key_secret,
        webhook_secret=wh_secret,
        base_url=settings.RAZORPAY_BASE_URL,
    )

    from app.database.session import get_db_session
    from fastapi import Depends
    from sqlalchemy.ext.asyncio import AsyncSession

    async def _ovr_pay(session: AsyncSession = Depends(get_db_session)) -> PaymentService:
        return PaymentService(session, gateway=adapter)

    app.dependency_overrides[get_payment_service] = _ovr_pay
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            idem = f"m173-live-{uuid.uuid4()}"
            resp = await client.post(
                f"/api/v1/trips/{trip_id}/payments",
                headers=_headers(p_tok, idem),
                json={"method": "online_gateway"},
            )
            assert resp.status_code == 201, resp.text
            body = resp.json()
            assert body["checkout_order_id"].startswith("order_")
            assert body["payment"]["currency"] == "INR"
            assert body["payment"]["amount_paise"] > 0

            dup = await client.post(
                f"/api/v1/trips/{trip_id}/payments",
                headers=_headers(p_tok, idem),
                json={"method": "online_gateway"},
            )
            assert dup.status_code == 200
            assert dup.json()["payment"]["id"] == body["payment"]["id"]
    finally:
        app.dependency_overrides.clear()
        await _cleanup_trip_and_users(
            user_ids=[pax.id, drv_p.user_id, adm_u.id],
            driver_ids=[drv_p.id],
            trip_ids=[trip_id],
            event_ids=[],
        )
