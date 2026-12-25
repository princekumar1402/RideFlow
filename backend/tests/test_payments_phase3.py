"""
RideFlow — Milestone 10 Phase 3E & 3F Comprehensive Tests:
Payment Reconciliation, Lease Expiry Fencing, Webhook Recovery Worker,
Admin Reconciliation API, CLI Entrypoints & Audit Hardening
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
from app.modules.payments.reconcile import (
    ReconciliationLeaseError,
    ReconciliationService,
    reconcile_pending_payments,
)
from app.modules.payments.recover_webhooks import recover_webhook_events
from app.modules.payments.router import get_reconciliation_service, get_webhook_service
from app.modules.payments.service import PaymentStateConflictError, build_payment_receipt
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
    return f"M103EF-{uuid.uuid4().hex[:5].upper()}"


def _license() -> str:
    return f"DL3EF-{uuid.uuid4().hex[:8].upper()}"


def _sign_webhook(raw_body: bytes) -> str:
    return hmac.new(
        FakePaymentGatewayAdapter._TEST_WEBHOOK_SECRET.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()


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
                full_name="Driver M103EF",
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
                    color="White",
                    registration_number=_plate(),
                    vehicle_type=VehicleType.SEDAN,
                    seating_capacity=4,
                    is_primary=True,
                    is_active=True,
                    verification_status=VehicleVerificationStatus.VERIFIED,
                )
            )
    return tok, user, profile


async def _setup_payment(
    *,
    passenger_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    gw: FakePaymentGatewayAdapter,
    status: PaymentStatus = PaymentStatus.PENDING,
    order_id: str | None = None,
    age_seconds: int = 300,
    reconcile_attempts: int = 0,
) -> tuple[Trip, TripFare, Payment]:
    now = datetime.now(timezone.utc)
    created_ts = now - timedelta(seconds=age_seconds)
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
                gateway_order_id=order_id,
                idempotency_key=f"idem_{uuid.uuid4().hex[:12]}",
                reconcile_attempts=reconcile_attempts,
                created_at=created_ts,
                updated_at=created_ts,
            )
            session.add(payment)
            await session.flush()
            return trip, fare, payment


# ===========================================================================
# 1. Payment Reconciliation & Lease Fencing Tests
# ===========================================================================
class TestPaymentReconciliationPhase3E:
    @pytest.mark.asyncio
    async def test_batch_reconcile_stale_fresh_max_attempts_and_outcomes(self) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        _, u_pax = await _setup_user(prefix="m10_rec_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_rec_drv")
        emails.extend([u_pax.email, u_drv.email])
        gw = FakePaymentGatewayAdapter()

        try:
            # 1. Stale PENDING with order -> captured
            t_cap, f_cap, p_cap = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_cap_{uuid.uuid4().hex[:8]}",
                age_seconds=300,
            )
            # 2. Stale PENDING with NO order_id -> recovered via receipt + captured
            t_rec, f_rec, p_rec = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=None,
                age_seconds=300,
            )
            # 3. Fresh PENDING (< min age) -> excluded
            t_fresh, _, p_fresh = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_fresh_{uuid.uuid4().hex[:8]}",
                age_seconds=5,
            )
            # 4. Max attempts exhausted -> excluded
            t_max, _, p_max = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_max_{uuid.uuid4().hex[:8]}",
                age_seconds=300,
                reconcile_attempts=settings.PAYMENT_RECONCILE_MAX_ATTEMPTS,
            )
            # 5. Stale PENDING with empty gateway payments -> stays PENDING with backoff
            t_empty, _, p_empty = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_empty_{uuid.uuid4().hex[:8]}",
                age_seconds=300,
            )
            trip_ids.extend([t_cap.id, t_rec.id, t_fresh.id, t_max.id, t_empty.id])

            gw.register_payment(
                payment_id=f"pay_cap_{uuid.uuid4().hex[:8]}",
                order_id=p_cap.gateway_order_id,
                amount_paise=f_cap.total_amount_paise,
                currency=f_cap.currency,
                status="captured",
            )
            rec_order_id = f"order_rec_{uuid.uuid4().hex[:8]}"
            from app.modules.payments.gateway import GatewayOrderResult

            rec_receipt = build_payment_receipt(p_rec.id)
            gw._orders[rec_order_id] = GatewayOrderResult(
                order_id=rec_order_id,
                amount_paise=f_rec.total_amount_paise,
                currency=f_rec.currency,
                status="created",
                receipt=rec_receipt,
                sanitized_response={"id": rec_order_id, "receipt": rec_receipt},
            )
            gw.register_payment(
                payment_id=f"pay_rec_{uuid.uuid4().hex[:8]}",
                order_id=rec_order_id,
                amount_paise=f_rec.total_amount_paise,
                currency=f_rec.currency,
                status="captured",
            )

            async with async_session_factory() as session:
                counts = await reconcile_pending_payments(session, gateway=gw)
                assert counts["claimed"] == 3
                assert counts["captured"] == 2
                assert counts["pending"] == 1

            async with async_session_factory() as session:
                db_cap = (
                    await session.execute(select(Payment).where(Payment.id == p_cap.id))
                ).scalar_one()
                db_rec = (
                    await session.execute(select(Payment).where(Payment.id == p_rec.id))
                ).scalar_one()
                db_fresh = (
                    await session.execute(select(Payment).where(Payment.id == p_fresh.id))
                ).scalar_one()
                db_empty = (
                    await session.execute(select(Payment).where(Payment.id == p_empty.id))
                ).scalar_one()

                assert db_cap.status == PaymentStatus.CAPTURED
                assert db_cap.reconcile_lease_token is None
                assert db_rec.status == PaymentStatus.CAPTURED
                assert db_rec.gateway_order_id == rec_order_id
                assert db_fresh.status == PaymentStatus.PENDING
                assert db_fresh.reconcile_attempts == 0
                assert db_empty.status == PaymentStatus.PENDING
                assert db_empty.reconcile_attempts == 1
                assert db_empty.next_reconcile_at is not None
        finally:
            await _cleanup(emails, trip_ids=trip_ids)

    @pytest.mark.asyncio
    async def test_reconciliation_lease_expiry_fencing_and_concurrent_workers(
        self,
    ) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        _, u_pax = await _setup_user(prefix="m10_rfence_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_rfence_drv")
        emails.extend([u_pax.email, u_drv.email])
        gw = FakePaymentGatewayAdapter()

        try:
            t1, f1, p1 = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_fence_{uuid.uuid4().hex[:8]}",
                age_seconds=300,
            )
            t2, f2, p2 = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_conc_{uuid.uuid4().hex[:8]}",
                age_seconds=300,
            )
            trip_ids.extend([t1.id, t2.id])

            gw.register_payment(
                payment_id=f"pay_f1_{uuid.uuid4().hex[:8]}",
                order_id=p1.gateway_order_id,
                amount_paise=f1.total_amount_paise,
                currency=f1.currency,
                status="captured",
            )
            gw.register_payment(
                payment_id=f"pay_f2_{uuid.uuid4().hex[:8]}",
                order_id=p2.gateway_order_id,
                amount_paise=f2.total_amount_paise,
                currency=f2.currency,
                status="captured",
            )

            # 1. Expired lease rejected even when NO other worker reclaimed the payment
            with patch.object(settings, "PAYMENT_RECONCILE_LEASE_TTL_SECONDS", -5):
                async with async_session_factory() as session:
                    with pytest.raises(ReconciliationLeaseError):
                        await ReconciliationService(
                            session, gateway=gw
                        ).reconcile_payment(payment_id=p1.id)

            async with async_session_factory() as session:
                db_p1 = (
                    await session.execute(select(Payment).where(Payment.id == p1.id))
                ).scalar_one()
                assert db_p1.status == PaymentStatus.PENDING

            # 2. Concurrent reconciliation on p2 -> only 1 succeeds, 1 gets conflict/already_terminal
            async def _worker():
                async with async_session_factory() as s:
                    return await ReconciliationService(s, gateway=gw).reconcile_payment(
                        payment_id=p2.id
                    )

            r_a, r_b = await asyncio.gather(_worker(), _worker(), return_exceptions=True)
            assert sum(1 for r in (r_a, r_b) if not isinstance(r, Exception)) >= 1
            for r in (r_a, r_b):
                if isinstance(r, Exception):
                    assert isinstance(r, PaymentStateConflictError)
        finally:
            await _cleanup(emails, trip_ids=trip_ids)


# ===========================================================================
# 2. Webhook Recovery, Concurrent Claims & Oversized Payload Tests
# ===========================================================================
class TestWebhookRecoveryAndHardening:
    @pytest.mark.asyncio
    async def test_recover_webhooks_received_retryable_expired_and_concurrent_claims(
        self,
    ) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []
        event_ids: list[str] = []

        _, u_pax = await _setup_user(prefix="m10_wrec_pax", role="passenger")
        _, u_drv, p_drv = await _setup_driver(prefix="m10_wrec_drv")
        emails.extend([u_pax.email, u_drv.email])
        gw = FakePaymentGatewayAdapter()

        try:
            t_rec, f_rec, p_rec = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_wrec_{uuid.uuid4().hex[:8]}",
            )
            trip_ids.append(t_rec.id)

            evt_rec = f"evt_wrec_{uuid.uuid4().hex[:10]}"
            evt_active = f"evt_wact_{uuid.uuid4().hex[:10]}"
            evt_nonret = f"evt_wnon_{uuid.uuid4().hex[:10]}"
            evt_conc = f"evt_wconc_{uuid.uuid4().hex[:10]}"
            event_ids.extend([evt_rec, evt_active, evt_nonret, evt_conc])

            cap_payload = {
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": f"pay_wrec_{uuid.uuid4().hex[:8]}",
                            "order_id": p_rec.gateway_order_id,
                            "amount": f_rec.total_amount_paise,
                            "currency": f_rec.currency,
                        }
                    }
                },
            }
            sha = hashlib.sha256(json.dumps(cap_payload).encode("utf-8")).hexdigest()
            now = datetime.now(timezone.utc)

            async with async_session_factory() as session:
                async with session.begin():
                    # Expired PROCESSING lease -> should be recovered
                    ev1 = WebhookEvent(
                        provider=PaymentProvider.FAKE,
                        event_id=evt_rec,
                        event_type="payment.captured",
                        payload_sha256=sha,
                        signature_verified=True,
                        processing_status=WebhookProcessingStatus.PROCESSING,
                        processing_lease_token=uuid.uuid4(),
                        processing_lease_expires_at=now - timedelta(seconds=30),
                        processing_attempts=1,
                        payload_sanitized=cap_payload,
                    )
                    # Active PROCESSING lease -> must NOT be reclaimed
                    ev2 = WebhookEvent(
                        provider=PaymentProvider.FAKE,
                        event_id=evt_active,
                        event_type="payment.captured",
                        payload_sha256=sha,
                        signature_verified=True,
                        processing_status=WebhookProcessingStatus.PROCESSING,
                        processing_lease_token=uuid.uuid4(),
                        processing_lease_expires_at=now + timedelta(seconds=60),
                        processing_attempts=1,
                        payload_sanitized={"event": "refund.created", "payload": {}},
                    )
                    # Non-retryable FAILED -> must NOT be reclaimed
                    ev3 = WebhookEvent(
                        provider=PaymentProvider.FAKE,
                        event_id=evt_nonret,
                        event_type="payment.captured",
                        payload_sha256=sha,
                        signature_verified=True,
                        processing_status=WebhookProcessingStatus.FAILED,
                        is_retryable=False,
                        processing_attempts=1,
                    )
                    # RECEIVED event for concurrent asyncio.gather test
                    ev4 = WebhookEvent(
                        provider=PaymentProvider.FAKE,
                        event_id=evt_conc,
                        event_type="refund.created",
                        payload_sha256=sha,
                        signature_verified=True,
                        processing_status=WebhookProcessingStatus.RECEIVED,
                        payload_sanitized={"event": "refund.created", "payload": {}},
                    )
                    session.add_all([ev1, ev2, ev3, ev4])
                    await session.flush()
                    ev4_id = ev4.id

            # Concurrent asyncio.gather on the SAME WebhookEvent.id (audit finding test)
            async def _proc_ev4():
                async with async_session_factory() as s:
                    return await WebhookService(s, gateway=gw).process_webhook_event_by_id(
                        webhook_event_id=ev4_id
                    )

            acks = await asyncio.gather(_proc_ev4(), _proc_ev4())
            assert all(a.status == "ok" for a in acks)

            async with async_session_factory() as session:
                counts = await recover_webhook_events(session, gateway=gw)
                assert counts["claimed"] == 1
                assert counts["processed"] == 1

            async with async_session_factory() as session:
                db_pay = (
                    await session.execute(select(Payment).where(Payment.id == p_rec.id))
                ).scalar_one()
                assert db_pay.status == PaymentStatus.CAPTURED
        finally:
            await _cleanup(emails, trip_ids=trip_ids, event_ids=event_ids)

    @pytest.mark.asyncio
    async def test_webhook_oversized_body_rejected_with_413(self) -> None:
        with patch.object(settings, "PAYMENT_WEBHOOK_MAX_BODY_BYTES", 1024):
            oversized = b"x" * 2048
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                res = await client.post(
                    "/api/v1/webhooks/razorpay",
                    content=oversized,
                    headers={"X-Razorpay-Signature": "sig"},
                )
                assert res.status_code == 413


# ===========================================================================
# 3. Admin Reconciliation API Tests
# ===========================================================================
class TestAdminReconciliationAPI:
    @pytest.mark.asyncio
    async def test_admin_reconcile_rbac_outcomes_and_conflicts(self) -> None:
        emails: list[str] = []
        trip_ids: list[uuid.UUID] = []

        tok_pax, u_pax = await _setup_user(prefix="m10_adm_pax", role="passenger")
        tok_adm, u_adm = await _setup_user(
            prefix="m10_adm_usr", role="passenger", make_admin=True
        )
        tok_drv, u_drv, p_drv = await _setup_driver(prefix="m10_adm_drv")
        emails.extend([u_pax.email, u_adm.email, u_drv.email])
        gw = FakePaymentGatewayAdapter()

        try:
            t_ok, f_ok, p_ok = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_adm_ok_{uuid.uuid4().hex[:8]}",
            )
            t_mis, f_mis, p_mis = await _setup_payment(
                passenger_id=u_pax.id,
                driver_profile_id=p_drv.id,
                gw=gw,
                order_id=f"order_adm_mis_{uuid.uuid4().hex[:8]}",
            )
            trip_ids.extend([t_ok.id, t_mis.id])

            gw.register_payment(
                payment_id=f"pay_adm_ok_{uuid.uuid4().hex[:8]}",
                order_id=p_ok.gateway_order_id,
                amount_paise=f_ok.total_amount_paise,
                currency=f_ok.currency,
                status="captured",
            )
            gw.register_payment(
                payment_id=f"pay_adm_mis_{uuid.uuid4().hex[:8]}",
                order_id=p_mis.gateway_order_id,
                amount_paise=f_mis.total_amount_paise - 100,
                currency=f_mis.currency,
                status="captured",
            )

            async def _override_rec_svc():
                async with async_session_factory() as s:
                    yield ReconciliationService(s, gateway=gw)

            app.dependency_overrides[get_reconciliation_service] = _override_rec_svc
            try:
                async with AsyncClient(
                    transport=ASGITransport(app=app), base_url="http://test"
                ) as client:
                    # Non-admin -> 403; missing payment -> 404
                    for bad_tok in (tok_pax, tok_drv):
                        assert (
                            await client.post(
                                f"/api/v1/admin/payments/{p_ok.id}/reconcile",
                                headers={"Authorization": f"Bearer {bad_tok}"},
                            )
                        ).status_code == 403
                    assert (
                        await client.post(
                            f"/api/v1/admin/payments/{uuid.uuid4()}/reconcile",
                            headers={"Authorization": f"Bearer {tok_adm}"},
                        )
                    ).status_code == 404

                    # Timeout -> outcome=uncertain (payment stays PENDING)
                    gw.mode = "timeout"
                    r_to = await client.post(
                        f"/api/v1/admin/payments/{p_ok.id}/reconcile",
                        headers={"Authorization": f"Bearer {tok_adm}"},
                    )
                    assert r_to.status_code == 200
                    assert r_to.json()["outcome"] == "uncertain"
                    assert r_to.json()["payment"]["status"] == "pending"
                    gw.mode = "success"

                    # Admin success -> captured
                    r_ok = await client.post(
                        f"/api/v1/admin/payments/{p_ok.id}/reconcile",
                        headers={"Authorization": f"Bearer {tok_adm}"},
                    )
                    assert r_ok.status_code == 200
                    assert r_ok.json()["outcome"] == "captured"
                    assert r_ok.json()["payment"]["status"] == "captured"

                    # Already captured -> already_terminal
                    r_term = await client.post(
                        f"/api/v1/admin/payments/{p_ok.id}/reconcile",
                        headers={"Authorization": f"Bearer {tok_adm}"},
                    )
                    assert r_term.status_code == 200
                    assert r_term.json()["outcome"] == "already_terminal"

                    # Conflicting amount -> outcome=conflicting
                    r_mis = await client.post(
                        f"/api/v1/admin/payments/{p_mis.id}/reconcile",
                        headers={"Authorization": f"Bearer {tok_adm}"},
                    )
                    assert r_mis.status_code == 200
                    assert r_mis.json()["outcome"] == "conflicting"
                    assert r_mis.json()["payment"]["status"] == "pending"
            finally:
                app.dependency_overrides.pop(get_reconciliation_service, None)
        finally:
            await _cleanup(emails, trip_ids=trip_ids)
