"""
RideFlow — Milestone 21.1: Settlement Batch & Ride-Wise Earnings Tests
Uses isolated `rideflow_test` (`APP_ENV=testing`).
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.fares.models import TripFare
from app.modules.payments.gateway import GatewayRejectedError, GatewayUncertainOutcomeError
from app.modules.payments.models import (
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutAttempt,
    DriverPayoutMethod,
    FinancialAuditLog,
    LedgerEntryType,
    Payment,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    SettlementBatch,
    SettlementBatchItem,
)
from app.modules.payments.payout_gateway import FakePayoutGatewayAdapter, GatewayPayoutResult
from app.modules.payments.router import get_settlement_service
from app.modules.payments.settlements import SettlementService
from app.modules.rides.models import RideRequest, RideRequestStatus, RideType
from app.modules.trips.models import Trip, TripStatus
from app.modules.users.models import User, UserRole
from app.modules.dispatch.models import DispatchStatus, RideDispatch


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            user_ids = list(
                (
                    await session.execute(
                        select(User.id).where(User.email.in_(normalized))
                    )
                )
                .scalars()
                .all()
            )
            if not user_ids:
                return
            dp_ids = list(
                (
                    await session.execute(
                        select(DriverProfile.id).where(
                            DriverProfile.user_id.in_(user_ids)
                        )
                    )
                )
                .scalars()
                .all()
            )
            if dp_ids:
                await session.execute(
                    delete(SettlementBatchItem).where(
                        SettlementBatchItem.driver_profile_id.in_(dp_ids)
                    )
                )
                await session.execute(
                    delete(SettlementBatch).where(
                        SettlementBatch.created_by_user_id.in_(user_ids)
                    )
                )
                await session.execute(
                    delete(FinancialAuditLog).where(
                        FinancialAuditLog.admin_user_id.in_(user_ids)
                    )
                )
                payout_ids = list(
                    (
                        await session.execute(
                            select(DriverPayout.id).where(
                                DriverPayout.driver_profile_id.in_(dp_ids)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                if payout_ids:
                    await session.execute(
                        delete(DriverPayoutAttempt).where(
                            DriverPayoutAttempt.payout_id.in_(payout_ids)
                        )
                    )
                await session.execute(
                    delete(DriverLedgerEntry).where(
                        DriverLedgerEntry.driver_profile_id.in_(dp_ids)
                    )
                )
                await session.execute(
                    delete(DriverPayout).where(
                        DriverPayout.driver_profile_id.in_(dp_ids)
                    )
                )
                await session.execute(
                    delete(DriverPayoutMethod).where(
                        DriverPayoutMethod.driver_profile_id.in_(dp_ids)
                    )
                )
                await session.execute(
                    delete(DriverBalance).where(
                        DriverBalance.driver_profile_id.in_(dp_ids)
                    )
                )
            trip_ids = list(
                (
                    await session.execute(
                        select(Trip.id).where(
                            (Trip.passenger_id.in_(user_ids))
                            | (Trip.driver_profile_id.in_(dp_ids))
                        )
                    )
                )
                .scalars()
                .all()
            )
            if trip_ids:
                await session.execute(
                    delete(Payment).where(Payment.trip_id.in_(trip_ids))
                )
                await session.execute(
                    delete(TripFare).where(TripFare.trip_id.in_(trip_ids))
                )
                await session.execute(delete(Trip).where(Trip.id.in_(trip_ids)))
            if dp_ids:
                await session.execute(
                    delete(RideDispatch).where(
                        RideDispatch.driver_profile_id.in_(dp_ids)
                    )
                )
            await session.execute(
                delete(RideRequest).where(RideRequest.passenger_id.in_(user_ids))
            )
            if dp_ids:
                await session.execute(
                    delete(DriverProfile).where(DriverProfile.id.in_(dp_ids))
                )
            await session.execute(delete(User).where(User.id.in_(user_ids)))


async def _create_user(email: str, role: UserRole) -> tuple[User, str]:
    async with async_session_factory() as session:
        async with session.begin():
            user = User(
                email=email,
                hashed_password=hash_password("valid-pass-8"),
                role=role,
                is_active=True,
            )
            session.add(user)
            await session.flush()
            token = create_access_token(
                user_id=user.id,
                role=role,
                token_version=user.token_version,
            )
            return user, token


async def _create_driver_with_balance(
    *,
    email: str,
    available_paise: int,
    verified_method: bool = True,
    has_method: bool = True,
    provider: PayoutProvider = PayoutProvider.FAKE,
) -> tuple[User, str, DriverProfile, DriverPayoutMethod | None]:
    user, token = await _create_user(email, UserRole.DRIVER)
    async with async_session_factory() as session:
        async with session.begin():
            dp = DriverProfile(
                user_id=user.id,
                full_name=f"Driver {email[:8]}",
                phone_number=f"+9198{uuid.uuid4().int % 100000000:08d}",
                license_number=f"KA01{uuid.uuid4().hex[:8].upper()}",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=DriverAvailabilityStatus.OFFLINE,
            )
            session.add(dp)
            await session.flush()

            method: DriverPayoutMethod | None = None
            if has_method:
                method = DriverPayoutMethod(
                    driver_profile_id=dp.id,
                    provider=provider,
                    method_type=PayoutMethodType.BANK_ACCOUNT,
                    verification_status=(
                        PayoutMethodVerificationStatus.VERIFIED
                        if verified_method
                        else PayoutMethodVerificationStatus.PENDING
                    ),
                    is_primary=True,
                    is_active=True,
                    account_holder_name="Test Driver",
                    masked_account="****4321",
                    provider_fund_account_token=f"fa_test_{uuid.uuid4().hex[:10]}",
                )
                session.add(method)
                await session.flush()

            bal = DriverBalance(
                driver_profile_id=dp.id,
                currency="INR",
                available_balance_paise=available_paise,
                lifetime_earned_paise=max(0, available_paise),
            )
            session.add(bal)
            if available_paise != 0:
                entry = DriverLedgerEntry(
                    driver_profile_id=dp.id,
                    entry_type=(
                        LedgerEntryType.TRIP_EARNING_CREDIT
                        if available_paise > 0
                        else LedgerEntryType.REFUND_REVERSAL_DEBIT
                    ),
                    amount_paise=available_paise,
                    currency="INR",
                    idempotency_key=f"seed:{dp.id}:{uuid.uuid4().hex[:8]}",
                    description="Seeded test balance",
                )
                session.add(entry)
            await session.flush()
            return user, token, dp, method


@pytest.mark.asyncio
async def test_settlement_batch_eligibility_idempotency_explicit_payouts_and_concurrency() -> None:
    run_id = uuid.uuid4().hex[:8]
    admin_email = _email("m21_adm")
    drv_ok_email = _email("m21_ok")
    drv_low_email = _email("m21_low")
    drv_neg_email = _email("m21_neg")
    drv_unv_email = _email("m21_unv")
    drv_exp_email = _email("m21_exp")
    pax_email = _email("m21_pax")

    try:
        _, adm_tok = await _create_user(admin_email, UserRole.ADMIN)
        _, pax_tok = await _create_user(pax_email, UserRole.PASSENGER)
        _, drv_ok_tok, dp_ok, _ = await _create_driver_with_balance(
            email=drv_ok_email, available_paise=25000
        )
        _, _, dp_low, _ = await _create_driver_with_balance(
            email=drv_low_email, available_paise=5000
        )
        _, _, dp_neg, _ = await _create_driver_with_balance(
            email=drv_neg_email, available_paise=-15000
        )
        _, _, dp_unv, _ = await _create_driver_with_balance(
            email=drv_unv_email, available_paise=30000, verified_method=False
        )
        _, drv_exp_tok, dp_exp, method_exp = await _create_driver_with_balance(
            email=drv_exp_email, available_paise=40000
        )

        adm_headers = {"Authorization": f"Bearer {adm_tok}"}
        pax_headers = {"Authorization": f"Bearer {pax_tok}"}
        drv_headers = {"Authorization": f"Bearer {drv_ok_tok}"}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1. Auth & RBAC enforcement
            assert (await client.get("/api/v1/admin/settlements/batches")).status_code == 401
            assert (
                await client.get("/api/v1/admin/settlements/batches", headers=pax_headers)
            ).status_code == 403
            assert (
                await client.get("/api/v1/admin/settlements/batches", headers=drv_headers)
            ).status_code == 403

            # 2. Eligible-driver sweep excludes low (<10000), negative, and unverified drivers
            r_batch = await client.post(
                "/api/v1/admin/settlements/batches",
                headers={**adm_headers, "Idempotency-Key": f"batch-sweep-{run_id}"},
                json={
                    "driver_profile_ids": [
                        str(dp_ok.id),
                        str(dp_low.id),
                        str(dp_neg.id),
                        str(dp_unv.id),
                    ],
                    "notes": "M21 sweep",
                },
            )
            assert r_batch.status_code == 201
            b_data = r_batch.json()
            assert b_data["status"] == "completed"
            assert b_data["total_payouts_count"] == 1
            assert b_data["succeeded_count"] == 1
            assert b_data["failed_count"] == 0
            assert b_data["total_amount_paise"] == 25000
            assert len(b_data["items"]) == 1
            assert b_data["items"][0]["driver_profile_id"] == str(dp_ok.id)
            assert b_data["items"][0]["item_status"] == "paid"

            # 3. Duplicate Idempotency-Key replays existing batch (200 OK)
            r_replay = await client.post(
                "/api/v1/admin/settlements/batches",
                headers={**adm_headers, "Idempotency-Key": f"batch-sweep-{run_id}"},
                json={"driver_profile_ids": [str(dp_ok.id)]},
            )
            assert r_replay.status_code == 200
            assert r_replay.json()["id"] == b_data["id"]

            # List and detail endpoints
            r_list = await client.get(
                "/api/v1/admin/settlements/batches",
                params={"status": "completed"},
                headers=adm_headers,
            )
            assert r_list.status_code == 200
            assert any(item["id"] == b_data["id"] for item in r_list.json()["items"])

            r_detail = await client.get(
                f"/api/v1/admin/settlements/batches/{b_data['id']}",
                headers=adm_headers,
            )
            assert r_detail.status_code == 200
            assert r_detail.json()["batch_reference"] == b_data["batch_reference"]

            # 4. Explicit payout_ids + duplicate assignment rejection + concurrent batch creation
            assert method_exp is not None
            r_req = await client.post(
                "/api/v1/drivers/me/payouts",
                headers={
                    "Authorization": f"Bearer {drv_exp_tok}",
                    "Idempotency-Key": "drv-exp-payout-1",
                },
                json={"amount_paise": 20000, "payout_method_id": str(method_exp.id)},
            )
            assert r_req.status_code == 201
            exp_payout_id = r_req.json()["id"]

            # Launch 2 concurrent batch creations for the same explicit payout_id
            c1, c2 = await asyncio.gather(
                client.post(
                    "/api/v1/admin/settlements/batches",
                    headers={**adm_headers, "Idempotency-Key": f"conc-1-{uuid.uuid4().hex[:6]}"},
                    json={"payout_ids": [exp_payout_id]},
                ),
                client.post(
                    "/api/v1/admin/settlements/batches",
                    headers={**adm_headers, "Idempotency-Key": f"conc-2-{uuid.uuid4().hex[:6]}"},
                    json={"payout_ids": [exp_payout_id]},
                ),
            )
            assert sorted([c1.status_code, c2.status_code]) == [201, 409]

            # Re-using Idempotency-Key with different payout_ids -> 409
            winning_batch = c1 if c1.status_code == 201 else c2
            winning_key = winning_batch.request.headers["Idempotency-Key"]
            r_mismatch = await client.post(
                "/api/v1/admin/settlements/batches",
                headers={**adm_headers, "Idempotency-Key": winning_key},
                json={"payout_ids": [str(uuid.uuid4())]},
            )
            assert r_mismatch.status_code == 409
    finally:
        pass


@pytest.mark.asyncio
async def test_partial_batch_failure_timeout_recovery_retry_and_ride_earnings() -> None:
    run_id = uuid.uuid4().hex[:8]
    admin_email = _email("m21_adm2")
    drv1_email = _email("m21_d1")
    drv2_email = _email("m21_d2")
    pax_email = _email("m21_p2")

    class _ControllableGateway(FakePayoutGatewayAdapter):
        def __init__(self) -> None:
            super().__init__(mode="success", app_env="testing", enabled=True)
            self.calls_by_ref: dict[str, int] = {}
            self.fail_refs: set[str] = set()
            self.timeout_once_refs: set[str] = set()

        async def create_payout(
            self,
            *,
            amount_paise: int,
            currency: str,
            reference_id: str,
            fund_account_token: str,
            mode: str = "IMPS",
        ) -> GatewayPayoutResult:
            self.calls_by_ref[reference_id] = self.calls_by_ref.get(reference_id, 0) + 1
            if reference_id in self.timeout_once_refs:
                self.timeout_once_refs.remove(reference_id)
                # Register on gateway (simulating lost response after gateway accepted)
                self.register_payout(
                    payout_id=f"pout_rec_{reference_id[-8:]}",
                    reference_id=reference_id,
                    amount_paise=amount_paise,
                    currency=currency,
                    status="processed",
                )
                raise GatewayUncertainOutcomeError(
                    "Simulated timeout with Bearer secret_token_123"
                )
            if reference_id in self.fail_refs:
                raise GatewayRejectedError("Simulated bank rejection")
            return await super().create_payout(
                amount_paise=amount_paise,
                currency=currency,
                reference_id=reference_id,
                fund_account_token=fund_account_token,
                mode=mode,
            )

    gateway = _ControllableGateway()

    try:
        _, adm_tok = await _create_user(admin_email, UserRole.ADMIN)
        pax, pax_tok = await _create_user(pax_email, UserRole.PASSENGER)
        _, d1_tok, dp1, m1 = await _create_driver_with_balance(
            email=drv1_email, available_paise=30000
        )
        _, d2_tok, dp2, m2 = await _create_driver_with_balance(
            email=drv2_email, available_paise=20000
        )
        assert m1 is not None and m2 is not None

        # Create explicit payouts so we know exact reference_ids for timeout & failure injection
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            p1 = (
                await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers={"Authorization": f"Bearer {d1_tok}", "Idempotency-Key": "p1-req"},
                    json={"amount_paise": 30000, "payout_method_id": str(m1.id)},
                )
            ).json()["id"]
            p2 = (
                await client.post(
                    "/api/v1/drivers/me/payouts",
                    headers={"Authorization": f"Bearer {d2_tok}", "Idempotency-Key": "p2-req"},
                    json={"amount_paise": 20000, "payout_method_id": str(m2.id)},
                )
            ).json()["id"]

            ref_p2 = f"rf_payout_{uuid.UUID(p2).hex}"
            gateway.fail_refs.add(ref_p2)

            async def _override_settlement_service():
                async with async_session_factory() as s:
                    yield SettlementService(s, gateway=gateway)

            app.dependency_overrides[get_settlement_service] = _override_settlement_service
            try:
                adm_headers = {"Authorization": f"Bearer {adm_tok}"}
                r_partial = await client.post(
                    "/api/v1/admin/settlements/batches",
                    headers={**adm_headers, "Idempotency-Key": f"partial-batch-{run_id}"},
                    json={"payout_ids": [p1, p2]},
                )
                assert r_partial.status_code == 201
                partial = r_partial.json()
                assert partial["status"] == "partially_failed"
                assert partial["succeeded_count"] == 1
                assert partial["failed_count"] == 1

                # Driver 2 balance was released back to 20000
                r_sum2 = await client.get(
                    "/api/v1/drivers/me/earnings/summary",
                    headers={"Authorization": f"Bearer {d2_tok}"},
                )
                assert r_sum2.status_code == 200
                assert r_sum2.json()["available_balance_paise"] == 20000

                # Retry failed item (p2 succeeds now, p1 is PAID and NOT retried)
                gateway.fail_refs.clear()
                r_retry = await client.post(
                    f"/api/v1/admin/settlements/batches/{partial['id']}/retry-failed",
                    headers={**adm_headers, "Idempotency-Key": f"retry-1-{run_id}"},
                )
                assert r_retry.status_code == 200
                retried = r_retry.json()
                assert retried["status"] == "completed"
                assert retried["succeeded_count"] == 2
                assert retried["failed_count"] == 0
                assert gateway.calls_by_ref[f"rf_payout_{uuid.UUID(p1).hex}"] == 1

                # Calling retry-failed again when no failed items exist -> 409
                r_retry_none = await client.post(
                    f"/api/v1/admin/settlements/batches/{partial['id']}/retry-failed",
                    headers={**adm_headers, "Idempotency-Key": f"retry-2-{run_id}"},
                )
                assert r_retry_none.status_code == 409

                # Test timeout / lost_response + recovery retry without duplicate create_payout
                # Seed a new earning for Driver 1 and create a payout that times out once
                async with async_session_factory() as s:
                    async with s.begin():
                        s.add(
                            DriverLedgerEntry(
                                driver_profile_id=dp1.id,
                                entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                                amount_paise=15000,
                                currency="INR",
                                idempotency_key=f"seed-t:{uuid.uuid4().hex}",
                                description="Extra ride earning",
                            )
                        )
                        bal1 = (
                            await s.execute(
                                select(DriverBalance).where(
                                    DriverBalance.driver_profile_id == dp1.id
                                )
                            )
                        ).scalar_one()
                        bal1.available_balance_paise += 15000

                p3 = (
                    await client.post(
                        "/api/v1/drivers/me/payouts",
                        headers={"Authorization": f"Bearer {d1_tok}", "Idempotency-Key": "p3-req"},
                        json={"amount_paise": 15000, "payout_method_id": str(m1.id)},
                    )
                ).json()["id"]
                ref_p3 = f"rf_payout_{uuid.UUID(p3).hex}"
                gateway.timeout_once_refs.add(ref_p3)

                r_to = await client.post(
                    "/api/v1/admin/settlements/batches",
                    headers={**adm_headers, "Idempotency-Key": f"timeout-batch-{run_id}"},
                    json={"payout_ids": [p3]},
                )
                assert r_to.status_code == 201
                to_data = r_to.json()
                assert to_data["status"] == "failed"
                assert "Bearer" not in (to_data["items"][0]["error_message"] or "")
                assert "[REDACTED]" in (to_data["items"][0]["error_message"] or "")

                # Expire submission lease & uncertain cooldown (simulating elapsed TTL + cooldown)
                async with async_session_factory() as s:
                    async with s.begin():
                        p3_row = (
                            await s.execute(
                                select(DriverPayout).where(
                                    DriverPayout.id == uuid.UUID(p3)
                                )
                            )
                        ).scalar_one()
                        p3_row.submission_lease_expires_at = datetime.now(
                            timezone.utc
                        ) - timedelta(minutes=5)
                        attempt_rows = (
                            await s.execute(
                                select(DriverPayoutAttempt).where(
                                    DriverPayoutAttempt.payout_id == uuid.UUID(p3)
                                )
                            )
                        ).scalars().all()
                        for att in attempt_rows:
                            att.created_at = datetime.now(timezone.utc) - timedelta(
                                minutes=5
                            )

                # Retry recovers via fetch_payout_by_reference; create_payout called only ONCE
                r_rec = await client.post(
                    f"/api/v1/admin/settlements/batches/{to_data['id']}/retry-failed",
                    headers={**adm_headers, "Idempotency-Key": f"retry-timeout-{run_id}"},
                )
                assert r_rec.status_code == 200
                assert r_rec.json()["status"] == "completed"
                assert gateway.calls_by_ref[ref_p3] == 1
            finally:
                app.dependency_overrides.pop(get_settlement_service, None)

            # Ride-wise earnings API + refund adjustment + RBAC/ownership isolation
            now = datetime.now(timezone.utc)
            async with async_session_factory() as s:
                async with s.begin():
                    rr = RideRequest(
                        passenger_id=pax.id,
                        pickup_address="Indiranagar",
                        pickup_latitude=12.9784,
                        pickup_longitude=77.6408,
                        dropoff_address="MG Road",
                        dropoff_latitude=12.9756,
                        dropoff_longitude=77.6066,
                        ride_type=RideType.STANDARD,
                        passenger_count=1,
                        status=RideRequestStatus.COMPLETED,
                        requested_at=now - timedelta(minutes=20),
                        expires_at=now + timedelta(minutes=10),
                    )
                    s.add(rr)
                    await s.flush()
                    disp = RideDispatch(
                        ride_request_id=rr.id,
                        driver_profile_id=dp1.id,
                        status=DispatchStatus.COMPLETED,
                    )
                    s.add(disp)
                    await s.flush()
                    trip = Trip(
                        ride_request_id=rr.id,
                        dispatch_id=disp.id,
                        passenger_id=pax.id,
                        driver_profile_id=dp1.id,
                        status=TripStatus.COMPLETED,
                        completed_at=now,
                    )
                    s.add(trip)
                    await s.flush()
                    s.add(
                        TripFare(
                            trip_id=trip.id,
                            ride_type=RideType.STANDARD,
                            currency="INR",
                            distance_source="pickup_dropoff_fallback",
                            waypoint_count=0,
                            actual_distance_meters=5200.0,
                            actual_duration_seconds=900,
                            base_fare_paise=5000,
                            distance_fare_paise=15000,
                            time_fare_paise=5000,
                            platform_fee_paise=2000,
                            cancellation_fee_paise=0,
                            total_amount_paise=27000,
                            surge_multiplier="1.00",
                            pricing_snapshot={"source": "test"},
                            finalized_at=now,
                        )
                    )
                    pay = Payment(
                        trip_id=trip.id,
                        passenger_id=pax.id,
                        method=PaymentMethod.ONLINE_GATEWAY,
                        provider=PaymentProvider.FAKE,
                        status=PaymentStatus.PARTIALLY_REFUNDED,
                        amount_paise=27000,
                        captured_amount_paise=27000,
                        refunded_amount_paise=5000,
                        currency="INR",
                        idempotency_key=f"pay:{trip.id}",
                    )
                    s.add(pay)
                    await s.flush()
                    s.add(
                        DriverLedgerEntry(
                            driver_profile_id=dp1.id,
                            entry_type=LedgerEntryType.TRIP_EARNING_CREDIT,
                            amount_paise=20000,
                            currency="INR",
                            idempotency_key=f"earning:trip:{trip.id}",
                            trip_id=trip.id,
                            payment_id=pay.id,
                            description="Trip earning",
                            calculation_snapshot={
                                "commission_bps": 2000,
                                "commission_paise": 5000,
                                "gross_fare_paise": 27000,
                                "platform_fee_paise": 2000,
                            },
                        )
                    )
                    s.add(
                        DriverLedgerEntry(
                            driver_profile_id=dp1.id,
                            entry_type=LedgerEntryType.REFUND_REVERSAL_DEBIT,
                            amount_paise=-3704,
                            currency="INR",
                            idempotency_key=f"refund_rev:{trip.id}",
                            trip_id=trip.id,
                            payment_id=pay.id,
                            description="Partial refund reversal",
                        )
                    )
                    t_id = trip.id

            # RBAC: passenger & admin rejected on driver ride-wise earnings
            assert (
                await client.get(
                    "/api/v1/drivers/me/earnings/trips",
                    headers={"Authorization": f"Bearer {pax_tok}"},
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/drivers/me/earnings/trips",
                    headers={"Authorization": f"Bearer {adm_tok}"},
                )
            ).status_code == 403

            # Driver 2 cannot see Driver 1's trip
            r_d2_trips = await client.get(
                "/api/v1/drivers/me/earnings/trips",
                headers={"Authorization": f"Bearer {d2_tok}"},
            )
            assert r_d2_trips.status_code == 200
            assert r_d2_trips.json()["total"] == 0

            # Driver 1 sees exact breakdown with refund adjustment separated
            r_d1_trips = await client.get(
                "/api/v1/drivers/me/earnings/trips",
                headers={"Authorization": f"Bearer {d1_tok}"},
            )
            assert r_d1_trips.status_code == 200
            t_item = r_d1_trips.json()["items"][0]
            assert t_item["trip_id"] == str(t_id)
            assert t_item["gross_fare_paise"] == 27000
            assert t_item["platform_fee_paise"] == 2000
            assert t_item["commission_bps"] == 2000
            assert t_item["commission_paise"] == 5000
            assert t_item["original_net_earning_paise"] == 20000
            assert t_item["adjustments_paise"] == -3704
            assert t_item["net_driver_earning_paise"] == 16296
            assert t_item["has_adjustments"] is True
            assert t_item["payment_status"] == "partially_refunded"
    finally:
        pass


@pytest.mark.asyncio
async def test_concurrent_batch_retry_and_authoritative_payment_selection_with_filters() -> None:
    run_id = uuid.uuid4().hex[:8]
    admin_email = _email("m21_adm3")
    drv_email = _email("m21_d3")
    pax_email = _email("m21_p3")

    class _FailOnceGateway(FakePayoutGatewayAdapter):
        def __init__(self) -> None:
            super().__init__(mode="success", app_env="testing", enabled=True)
            self.fail_refs: set[str] = set()

        async def create_payout(
            self,
            *,
            amount_paise: int,
            currency: str,
            reference_id: str,
            fund_account_token: str,
            mode: str = "IMPS",
        ) -> GatewayPayoutResult:
            if reference_id in self.fail_refs:
                raise GatewayRejectedError("Initial failure for concurrent retry test")
            return await super().create_payout(
                amount_paise=amount_paise,
                currency=currency,
                reference_id=reference_id,
                fund_account_token=fund_account_token,
                mode=mode,
            )

    gateway = _FailOnceGateway()

    _, adm_tok = await _create_user(admin_email, UserRole.ADMIN)
    pax, _ = await _create_user(pax_email, UserRole.PASSENGER)
    # Give driver 60000 paise total: 20000 payout + 40000 remaining (>= 2x retry amount)
    _, d_tok, dp, method = await _create_driver_with_balance(
        email=drv_email, available_paise=60000
    )
    assert method is not None

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as client:
        payout_id = (
            await client.post(
                "/api/v1/drivers/me/payouts",
                headers={
                    "Authorization": f"Bearer {d_tok}",
                    "Idempotency-Key": f"conc-retry-req-{run_id}",
                },
                json={"amount_paise": 20000, "payout_method_id": str(method.id)},
            )
        ).json()["id"]

        gateway.fail_refs.add(f"rf_payout_{uuid.UUID(payout_id).hex}")

        async def _override_settlement_service():
            async with async_session_factory() as s:
                yield SettlementService(s, gateway=gateway)

        app.dependency_overrides[get_settlement_service] = _override_settlement_service
        try:
            adm_headers = {"Authorization": f"Bearer {adm_tok}"}
            r_batch = await client.post(
                "/api/v1/admin/settlements/batches",
                headers={**adm_headers, "Idempotency-Key": f"conc-retry-b-{run_id}"},
                json={"payout_ids": [payout_id]},
            )
            assert r_batch.status_code == 201
            batch_id = r_batch.json()["id"]
            assert r_batch.json()["status"] == "failed"

            # Clear failure and launch 2 concurrent retry-failed calls with different keys
            gateway.fail_refs.clear()
            res1, res2 = await asyncio.gather(
                client.post(
                    f"/api/v1/admin/settlements/batches/{batch_id}/retry-failed",
                    headers={**adm_headers, "Idempotency-Key": f"r-k1-{run_id}"},
                ),
                client.post(
                    f"/api/v1/admin/settlements/batches/{batch_id}/retry-failed",
                    headers={**adm_headers, "Idempotency-Key": f"r-k2-{run_id}"},
                ),
            )
            statuses = sorted([res1.status_code, res2.status_code])
            assert statuses == [200, 409]
            winner = res1 if res1.status_code == 200 else res2
            assert winner.json()["status"] == "completed"
            assert winner.json()["succeeded_count"] == 1
            winning_payout_id = winner.json()["items"][0]["payout_id"]

            # Verify only 1 new retry payout + original failed payout exist (2 total, no orphan)
            async with async_session_factory() as s:
                all_payouts = list(
                    (
                        await s.execute(
                            select(DriverPayout).where(
                                DriverPayout.driver_profile_id == dp.id
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(all_payouts) == 2
                paid_payouts = [p for p in all_payouts if p.status == PayoutStatus.PAID]
                assert len(paid_payouts) == 1
                assert str(paid_payouts[0].id) == winning_payout_id

            # Driver balance reflects exactly one 20000 payout (60000 - 20000 = 40000)
            r_sum = await client.get(
                "/api/v1/drivers/me/earnings/summary",
                headers={"Authorization": f"Bearer {d_tok}"},
            )
            assert r_sum.status_code == 200
            assert r_sum.json()["available_balance_paise"] == 40000
            assert r_sum.json()["settled_payout_paise"] == 20000
        finally:
            app.dependency_overrides.pop(get_settlement_service, None)

        # B & C: Authoritative Payment selection (failed + captured) + date filters + pagination
        now = datetime.now(timezone.utc)
        older = now - timedelta(days=10)
        async with async_session_factory() as s:
            async with s.begin():
                for idx, comp_at in enumerate([now, older]):
                    rr = RideRequest(
                        passenger_id=pax.id,
                        pickup_address=f"Pickup {idx}",
                        pickup_latitude=12.9784,
                        pickup_longitude=77.6408,
                        dropoff_address=f"Dropoff {idx}",
                        dropoff_latitude=12.9756,
                        dropoff_longitude=77.6066,
                        ride_type=RideType.STANDARD,
                        passenger_count=1,
                        status=RideRequestStatus.COMPLETED,
                        requested_at=comp_at - timedelta(minutes=20),
                        expires_at=comp_at + timedelta(minutes=10),
                    )
                    s.add(rr)
                    await s.flush()
                    disp = RideDispatch(
                        ride_request_id=rr.id,
                        driver_profile_id=dp.id,
                        status=DispatchStatus.COMPLETED,
                    )
                    s.add(disp)
                    await s.flush()
                    trip = Trip(
                        ride_request_id=rr.id,
                        dispatch_id=disp.id,
                        passenger_id=pax.id,
                        driver_profile_id=dp.id,
                        status=TripStatus.COMPLETED,
                        completed_at=comp_at,
                    )
                    s.add(trip)
                    await s.flush()
                    s.add(
                        TripFare(
                            trip_id=trip.id,
                            ride_type=RideType.STANDARD,
                            currency="INR",
                            distance_source="pickup_dropoff_fallback",
                            waypoint_count=0,
                            actual_distance_meters=4000.0,
                            actual_duration_seconds=600,
                            base_fare_paise=5000,
                            distance_fare_paise=10000,
                            time_fare_paise=3000,
                            platform_fee_paise=2000,
                            cancellation_fee_paise=0,
                            total_amount_paise=20000,
                            surge_multiplier="1.00",
                            pricing_snapshot={"source": "test"},
                            finalized_at=comp_at,
                        )
                    )
                    if idx == 0:
                        # Earlier failed payment + later captured payment on same trip
                        s.add(
                            Payment(
                                trip_id=trip.id,
                                passenger_id=pax.id,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.FAKE,
                                status=PaymentStatus.FAILED,
                                amount_paise=20000,
                                captured_amount_paise=0,
                                refunded_amount_paise=0,
                                currency="INR",
                                idempotency_key=f"pay-fail:{trip.id}",
                                created_at=comp_at - timedelta(minutes=5),
                            )
                        )
                        s.add(
                            Payment(
                                trip_id=trip.id,
                                passenger_id=pax.id,
                                method=PaymentMethod.ONLINE_GATEWAY,
                                provider=PaymentProvider.FAKE,
                                status=PaymentStatus.CAPTURED,
                                amount_paise=20000,
                                captured_amount_paise=20000,
                                refunded_amount_paise=0,
                                currency="INR",
                                idempotency_key=f"pay-cap:{trip.id}",
                                created_at=comp_at - timedelta(minutes=1),
                            )
                        )
                        recent_trip_id = trip.id

        # Pagination: total=2, limit=1 returns recent trip first with captured payment
        r_page1 = await client.get(
            "/api/v1/drivers/me/earnings/trips",
            params={"limit": 1, "offset": 0},
            headers={"Authorization": f"Bearer {d_tok}"},
        )
        assert r_page1.status_code == 200
        assert r_page1.json()["total"] == 2
        assert len(r_page1.json()["items"]) == 1
        assert r_page1.json()["items"][0]["trip_id"] == str(recent_trip_id)
        assert r_page1.json()["items"][0]["payment_status"] == "captured"

        # Date filter: only today's IST date excludes the 10-day-old trip
        today_ist = (now + timedelta(hours=5, minutes=30)).date().isoformat()
        r_filtered = await client.get(
            "/api/v1/drivers/me/earnings/trips",
            params={"date_from": today_ist, "date_to": today_ist},
            headers={"Authorization": f"Bearer {d_tok}"},
        )
        assert r_filtered.status_code == 200
        assert r_filtered.json()["total"] == 1
        assert r_filtered.json()["items"][0]["trip_id"] == str(recent_trip_id)
