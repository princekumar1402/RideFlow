"""
RideFlow — M15.3 Admin Platform Analytics & General Audit Enhancements Tests

Covers:
- API-044: GET /api/v1/admin/analytics/summary
- API-045: GET /api/v1/admin/audit-logs (created_from, created_to, target_user_id, ordering)
- RBAC (401/403/200), lookback_hours bounds, exact counts & paise sums,
  cumulative vs windowed semantics, PII absence, UTC date normalization,
  422 on inverted dates, M15.1 passenger audit filtering, and regression check
  that GET /api/v1/admin/reconciliation/audit-logs remains untouched.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.core.security import create_access_token
from app.database.session import async_session_factory
from app.main import app
from app.modules.admin.models import (
    AdminAuditAction,
    AdminAuditLog,
    AdminAuditTargetType,
)
from app.modules.dispatch.models import DispatchStatus, RideDispatch
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.payments.models import (
    DiscrepancyCode,
    DiscrepancySeverity,
    DiscrepancyStatus,
    DriverPayout,
    DriverPayoutMethod,
    FinancialAuditLog,
    FinancialDiscrepancy,
    FinancialReconciliationRun,
    Payment,
    PaymentMethod,
    PaymentProvider,
    PaymentStatus,
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    ReconciliationRunStatus,
    ReconciliationRunType,
    Refund,
    RefundStatus,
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


def _auth_header(user_id: uuid.UUID, role: UserRole) -> dict[str, str]:
    token = create_access_token(
        user_id=user_id,
        role=role.value,
        token_version=1,
    )
    return {"Authorization": f"Bearer {token}"}


def _collect_keys(payload: object) -> set[str]:
    keys: set[str] = set()
    if isinstance(payload, dict):
        for k, v in payload.items():
            keys.add(str(k))
            keys.update(_collect_keys(v))
    elif isinstance(payload, list):
        for item in payload:
            keys.update(_collect_keys(item))
    return keys


@pytest.mark.asyncio
async def test_m15_3_analytics_summary_rbac_validation_accuracy_and_privacy() -> None:
    now = datetime.now(timezone.utc)
    tag = uuid.uuid4().hex[:8]
    admin_id = uuid.uuid4()
    pax_active_id = uuid.uuid4()
    pax_suspended_id = uuid.uuid4()
    drv_user_id = uuid.uuid4()
    drv_profile_id = uuid.uuid4()
    vehicle_id = uuid.uuid4()

    ride_recent_id = uuid.uuid4()
    ride_old_id = uuid.uuid4()
    dispatch_id = uuid.uuid4()
    trip_recent_id = uuid.uuid4()
    payment_id = uuid.uuid4()
    refund_id = uuid.uuid4()
    payout_method_id = uuid.uuid4()
    payout_pending_id = uuid.uuid4()
    payout_paid_id = uuid.uuid4()
    recon_run_id = uuid.uuid4()
    discrepancy_id = uuid.uuid4()

    try:
        async with async_session_factory() as session:
            async with session.begin():
                session.add_all(
                    [
                        User(
                            id=admin_id,
                            email=f"m153-admin-{tag}@example.com",
                            hashed_password="argon2id$dummy$hash$for$test",
                            role=UserRole.ADMIN,
                            is_active=True,
                            token_version=1,
                        ),
                        User(
                            id=pax_active_id,
                            email=f"m153-p1-{tag}@example.com",
                            hashed_password="argon2id$dummy$hash$for$test",
                            role=UserRole.PASSENGER,
                            is_active=True,
                            token_version=1,
                        ),
                        User(
                            id=pax_suspended_id,
                            email=f"m153-p2-{tag}@example.com",
                            hashed_password="argon2id$dummy$hash$for$test",
                            role=UserRole.PASSENGER,
                            is_active=False,
                            token_version=1,
                        ),
                        User(
                            id=drv_user_id,
                            email=f"m153-d1-{tag}@example.com",
                            hashed_password="argon2id$dummy$hash$for$test",
                            role=UserRole.DRIVER,
                            is_active=True,
                            token_version=1,
                        ),
                    ]
                )

        admin_headers = _auth_header(admin_id, UserRole.ADMIN)
        pax_headers = _auth_header(pax_active_id, UserRole.PASSENGER)
        drv_headers = _auth_header(drv_user_id, UserRole.DRIVER)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # RBAC & lookback validation
            assert (await client.get("/api/v1/admin/analytics/summary")).status_code == 401
            assert (
                await client.get(
                    "/api/v1/admin/analytics/summary", headers=pax_headers
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/admin/analytics/summary", headers=drv_headers
                )
            ).status_code == 403
            assert (
                await client.get(
                    "/api/v1/admin/analytics/summary?lookback_hours=0",
                    headers=admin_headers,
                )
            ).status_code == 422
            assert (
                await client.get(
                    "/api/v1/admin/analytics/summary?lookback_hours=721",
                    headers=admin_headers,
                )
            ).status_code == 422

            # Snapshot baseline before seeding operational/financial records
            before_res = await client.get(
                "/api/v1/admin/analytics/summary?lookback_hours=24",
                headers=admin_headers,
            )
            assert before_res.status_code == 200, before_res.text
            before = before_res.json()

            # Seed operational + financial records
            async with async_session_factory() as session:
                async with session.begin():
                    session.add(
                        DriverProfile(
                            id=drv_profile_id,
                            user_id=drv_user_id,
                            full_name=f"Driver {tag}",
                            phone_number=f"+919904{uuid.uuid4().int % 1000000:06d}",
                            license_number=f"DL153-{tag.upper()}",
                            city="Bengaluru",
                            approval_status=DriverApprovalStatus.APPROVED,
                            onboarding_status=DriverOnboardingStatus.COMPLETED,
                            availability_status=DriverAvailabilityStatus.ONLINE,
                        )
                    )
                    await session.flush()

                    session.add(
                        Vehicle(
                            id=vehicle_id,
                            driver_profile_id=drv_profile_id,
                            vehicle_type=VehicleType.SEDAN,
                            make="Hyundai",
                            model="Aura",
                            year=2023,
                            color="White",
                            registration_number=f"KA01M153{tag[:4].upper()}",
                            seating_capacity=4,
                            verification_status=VehicleVerificationStatus.VERIFIED,
                            is_active=True,
                        )
                    )
                    await session.flush()

                    t_recent = now - timedelta(hours=2)
                    t_old = now - timedelta(hours=72)

                    session.add_all(
                        [
                            RideRequest(
                                id=ride_recent_id,
                                passenger_id=pax_active_id,
                                pickup_address="MG Road",
                                dropoff_address="Airport",
                                pickup_latitude=12.97,
                                pickup_longitude=77.60,
                                dropoff_latitude=13.19,
                                dropoff_longitude=77.70,
                                pickup_location=make_wgs84_point(12.97, 77.60),
                                dropoff_location=make_wgs84_point(13.19, 77.70),
                                ride_type=RideType.STANDARD,
                                passenger_count=1,
                                status=RideRequestStatus.COMPLETED,
                                requested_at=t_recent,
                                expires_at=t_recent + timedelta(minutes=15),
                                created_at=t_recent,
                            ),
                            RideRequest(
                                id=ride_old_id,
                                passenger_id=pax_suspended_id,
                                pickup_address="HSR",
                                dropoff_address="BTM",
                                pickup_latitude=12.91,
                                pickup_longitude=77.64,
                                dropoff_latitude=12.91,
                                dropoff_longitude=77.61,
                                pickup_location=make_wgs84_point(12.91, 77.64),
                                dropoff_location=make_wgs84_point(12.91, 77.61),
                                ride_type=RideType.XL,
                                passenger_count=3,
                                status=RideRequestStatus.CANCELLED,
                                requested_at=t_old,
                                expires_at=t_old + timedelta(minutes=15),
                                cancelled_at=t_old + timedelta(minutes=2),
                                created_at=t_old,
                            ),
                        ]
                    )
                    await session.flush()

                    session.add(
                        RideDispatch(
                            id=dispatch_id,
                            ride_request_id=ride_recent_id,
                            driver_profile_id=drv_profile_id,
                            status=DispatchStatus.COMPLETED,
                            candidate_distance=1.2,
                            created_at=t_recent,
                        )
                    )
                    await session.flush()

                    session.add(
                        Trip(
                            id=trip_recent_id,
                            ride_request_id=ride_recent_id,
                            dispatch_id=dispatch_id,
                            passenger_id=pax_active_id,
                            driver_profile_id=drv_profile_id,
                            status=TripStatus.COMPLETED,
                            accepted_at=t_recent,
                            started_at=t_recent,
                            completed_at=t_recent + timedelta(minutes=20),
                            created_at=t_recent,
                        )
                    )
                    await session.flush()

                    session.add(
                        Payment(
                            id=payment_id,
                            trip_id=trip_recent_id,
                            passenger_id=pax_active_id,
                            method=PaymentMethod.ONLINE_GATEWAY,
                            provider=PaymentProvider.FAKE,
                            status=PaymentStatus.PARTIALLY_REFUNDED,
                            currency="INR",
                            amount_paise=45000,
                            captured_amount_paise=45000,
                            refunded_amount_paise=10000,
                            idempotency_key=f"m153-pay-{tag}",
                            created_at=t_recent,
                        )
                    )
                    await session.flush()

                    session.add(
                        Refund(
                            id=refund_id,
                            payment_id=payment_id,
                            trip_id=trip_recent_id,
                            passenger_id=pax_active_id,
                            initiated_by_user_id=admin_id,
                            method=PaymentMethod.ONLINE_GATEWAY,
                            provider=PaymentProvider.FAKE,
                            status=RefundStatus.SUCCEEDED,
                            amount_paise=10000,
                            currency="INR",
                            reason="Partial refund test",
                            idempotency_key=f"m153-ref-{tag}",
                        )
                    )

                    session.add(
                        DriverPayoutMethod(
                            id=payout_method_id,
                            driver_profile_id=drv_profile_id,
                            method_type=PayoutMethodType.UPI,
                            provider=PayoutProvider.BANK_TRANSFER,
                            masked_account="m153@upi",
                            account_holder_name=f"Driver {tag}",
                            is_primary=True,
                            verification_status=PayoutMethodVerificationStatus.VERIFIED,
                        )
                    )
                    await session.flush()

                    session.add_all(
                        [
                            DriverPayout(
                                id=payout_pending_id,
                                driver_profile_id=drv_profile_id,
                                payout_method_id=payout_method_id,
                                initiated_by_user_id=drv_user_id,
                                provider=PayoutProvider.BANK_TRANSFER,
                                status=PayoutStatus.PENDING,
                                currency="INR",
                                amount_paise=15000,
                                idempotency_key=f"m153-po-1-{tag}",
                            ),
                            DriverPayout(
                                id=payout_paid_id,
                                driver_profile_id=drv_profile_id,
                                payout_method_id=payout_method_id,
                                initiated_by_user_id=drv_user_id,
                                provider=PayoutProvider.BANK_TRANSFER,
                                status=PayoutStatus.PAID,
                                currency="INR",
                                amount_paise=20000,
                                idempotency_key=f"m153-po-2-{tag}",
                            ),
                        ]
                    )

                    session.add(
                        FinancialReconciliationRun(
                            id=recon_run_id,
                            run_type=ReconciliationRunType.MANUAL,
                            status=ReconciliationRunStatus.COMPLETED,
                            lookback_hours=24,
                            batch_size=20,
                            started_at=now,
                        )
                    )
                    await session.flush()

                    session.add(
                        FinancialDiscrepancy(
                            id=discrepancy_id,
                            discrepancy_code=DiscrepancyCode.PAYMENT_FARE_AMOUNT_MISMATCH,
                            severity=DiscrepancySeverity.MEDIUM,
                            status=DiscrepancyStatus.OPEN,
                            entity_type="payment",
                            entity_id=str(payment_id),
                            dedupe_key=f"m153-disc-{tag}",
                            first_detected_run_id=recon_run_id,
                            last_detected_run_id=recon_run_id,
                            currency="INR",
                            expected_amount_paise=45000,
                            actual_amount_paise=45000,
                            details_sanitized={"source": "m153_test"},
                        )
                    )

            after_24_res = await client.get(
                "/api/v1/admin/analytics/summary?lookback_hours=24",
                headers=admin_headers,
            )
            assert after_24_res.status_code == 200, after_24_res.text
            after_24 = after_24_res.json()

            assert after_24["lookback_hours"] == 24
            assert "generated_at" in after_24

            # Strict PII absence check
            all_keys = _collect_keys(after_24)
            assert {
                "email",
                "phone",
                "phone_number",
                "hashed_password",
                "pickup_address",
                "dropoff_address",
            }.isdisjoint(all_keys)

            # Exact deltas vs baseline
            assert after_24["drivers"]["total_drivers"] - before["drivers"]["total_drivers"] == 1
            assert after_24["drivers"]["approved_drivers"] - before["drivers"]["approved_drivers"] == 1
            assert after_24["drivers"]["online_drivers"] - before["drivers"]["online_drivers"] == 1

            assert after_24["vehicles"]["total_vehicles"] - before["vehicles"]["total_vehicles"] == 1
            assert after_24["vehicles"]["verified_vehicles"] - before["vehicles"]["verified_vehicles"] == 1
            assert after_24["vehicles"]["active_vehicles"] - before["vehicles"]["active_vehicles"] == 1

            assert after_24["rides"]["total_rides"] - before["rides"]["total_rides"] == 2
            assert after_24["rides"]["completed_rides"] - before["rides"]["completed_rides"] == 1
            assert after_24["rides"]["cancelled_rides"] - before["rides"]["cancelled_rides"] == 1
            # Only ride_recent_id falls within 24h window
            assert after_24["rides"]["window_rides"] - before["rides"]["window_rides"] == 1

            assert after_24["trips"]["total_trips"] - before["trips"]["total_trips"] == 1
            assert after_24["trips"]["completed_trips"] - before["trips"]["completed_trips"] == 1
            assert after_24["trips"]["window_trips"] - before["trips"]["window_trips"] == 1
            assert (
                after_24["trips"]["window_completed_trips"]
                - before["trips"]["window_completed_trips"]
                == 1
            )

            assert after_24["dispatches"]["total_dispatches"] - before["dispatches"]["total_dispatches"] == 1
            assert after_24["dispatches"]["completed_dispatches"] - before["dispatches"]["completed_dispatches"] == 1

            assert after_24["payments"]["total_payments"] - before["payments"]["total_payments"] == 1
            assert after_24["payments"]["captured_payments"] - before["payments"]["captured_payments"] == 1
            assert (
                after_24["payments"]["total_captured_paise"]
                - before["payments"]["total_captured_paise"]
                == 45000
            )
            assert (
                after_24["payments"]["window_captured_paise"]
                - before["payments"]["window_captured_paise"]
                == 45000
            )

            assert after_24["refunds"]["total_refunds"] - before["refunds"]["total_refunds"] == 1
            assert after_24["refunds"]["succeeded_refunds"] - before["refunds"]["succeeded_refunds"] == 1
            assert (
                after_24["refunds"]["total_refunded_paise"]
                - before["refunds"]["total_refunded_paise"]
                == 10000
            )

            assert after_24["payouts"]["total_payouts"] - before["payouts"]["total_payouts"] == 2
            assert after_24["payouts"]["pending_payouts"] - before["payouts"]["pending_payouts"] == 1
            assert after_24["payouts"]["paid_payouts"] - before["payouts"]["paid_payouts"] == 1
            assert (
                after_24["payouts"]["pending_payout_paise"]
                - before["payouts"]["pending_payout_paise"]
                == 15000
            )
            assert (
                after_24["payouts"]["paid_payout_paise"]
                - before["payouts"]["paid_payout_paise"]
                == 20000
            )

            assert (
                after_24["reconciliation"]["open_discrepancies"]
                - before["reconciliation"]["open_discrepancies"]
                == 1
            )

            # Expanding lookback to 168h (7d) captures the 72h-old ride too
            after_7d_res = await client.get(
                "/api/v1/admin/analytics/summary?lookback_hours=168",
                headers=admin_headers,
            )
            assert after_7d_res.status_code == 200
            after_7d = after_7d_res.json()
            assert after_7d["rides"]["window_rides"] >= after_24["rides"]["window_rides"] + 1
    finally:
        async with async_session_factory() as session:
            async with session.begin():
                await session.execute(
                    delete(FinancialDiscrepancy).where(
                        FinancialDiscrepancy.id == discrepancy_id
                    )
                )
                await session.execute(
                    delete(FinancialReconciliationRun).where(
                        FinancialReconciliationRun.id == recon_run_id
                    )
                )
                await session.execute(
                    delete(DriverPayout).where(
                        DriverPayout.id.in_([payout_pending_id, payout_paid_id])
                    )
                )
                await session.execute(
                    delete(DriverPayoutMethod).where(
                        DriverPayoutMethod.id == payout_method_id
                    )
                )
                await session.execute(delete(Refund).where(Refund.id == refund_id))
                await session.execute(delete(Payment).where(Payment.id == payment_id))
                await session.execute(delete(Trip).where(Trip.id == trip_recent_id))
                await session.execute(
                    delete(RideDispatch).where(RideDispatch.id == dispatch_id)
                )
                await session.execute(
                    delete(RideRequest).where(
                        RideRequest.id.in_([ride_recent_id, ride_old_id])
                    )
                )
                await session.execute(delete(Vehicle).where(Vehicle.id == vehicle_id))
                await session.execute(
                    delete(DriverProfile).where(DriverProfile.id == drv_profile_id)
                )
                await session.execute(
                    delete(User).where(
                        User.id.in_(
                            [admin_id, pax_active_id, pax_suspended_id, drv_user_id]
                        )
                    )
                )


@pytest.mark.asyncio
async def test_m15_3_general_audit_date_and_target_user_filters_and_recon_regression() -> None:
    now = datetime.now(timezone.utc)
    tag = uuid.uuid4().hex[:8]
    admin_id = uuid.uuid4()
    pax_id = uuid.uuid4()

    # Deterministic tie-breaking on identical timestamps via id DESC
    same_ts = now - timedelta(hours=1)
    id_low, id_high = sorted([uuid.uuid4(), uuid.uuid4()], key=str)
    id_old = uuid.uuid4()
    fin_audit_id = uuid.uuid4()

    try:
        async with async_session_factory() as session:
            async with session.begin():
                session.add_all(
                    [
                        User(
                            id=admin_id,
                            email=f"m153-aud-admin-{tag}@example.com",
                            hashed_password="argon2id$dummy$hash$for$test",
                            role=UserRole.ADMIN,
                            is_active=True,
                            token_version=1,
                        ),
                        User(
                            id=pax_id,
                            email=f"m153-aud-pax-{tag}@example.com",
                            hashed_password="argon2id$dummy$hash$for$test",
                            role=UserRole.PASSENGER,
                            is_active=True,
                            token_version=1,
                        ),
                    ]
                )
                await session.flush()

                session.add_all(
                    [
                        AdminAuditLog(
                            id=id_old,
                            admin_user_id=admin_id,
                            target_type=AdminAuditTargetType.PASSENGER_USER,
                            target_user_id=pax_id,
                            action=AdminAuditAction.PASSENGER_SUSPENDED,
                            previous_status="active",
                            new_status="suspended",
                            reason="Old suspension",
                            created_at=now - timedelta(days=5),
                        ),
                        AdminAuditLog(
                            id=id_low,
                            admin_user_id=admin_id,
                            target_type=AdminAuditTargetType.PASSENGER_USER,
                            target_user_id=pax_id,
                            action=AdminAuditAction.PASSENGER_ACTIVATED,
                            previous_status="suspended",
                            new_status="active",
                            reason="Tie A",
                            created_at=same_ts,
                        ),
                        AdminAuditLog(
                            id=id_high,
                            admin_user_id=admin_id,
                            target_type=AdminAuditTargetType.PASSENGER_USER,
                            target_user_id=pax_id,
                            action=AdminAuditAction.PASSENGER_SUSPENDED,
                            previous_status="active",
                            new_status="suspended",
                            reason="Tie B",
                            created_at=same_ts,
                        ),
                        FinancialAuditLog(
                            id=fin_audit_id,
                            admin_user_id=admin_id,
                            action="admin_adjust_balance",
                            entity_type="driver_balance",
                            entity_id=str(uuid.uuid4()),
                            idempotency_key=f"m153-fin-{tag}",
                            reason="Financial regression check",
                            before_state={"x": 1},
                            after_state={"x": 2},
                            created_at=same_ts,
                        ),
                    ]
                )

        admin_headers = _auth_header(admin_id, UserRole.ADMIN)
        pax_headers = _auth_header(pax_id, UserRole.PASSENGER)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # RBAC
            assert (await client.get("/api/v1/admin/audit-logs")).status_code == 401
            assert (
                await client.get("/api/v1/admin/audit-logs", headers=pax_headers)
            ).status_code == 403

            # Inverted date range -> 422
            inv = await client.get(
                "/api/v1/admin/audit-logs",
                params={
                    "created_from": "2026-06-10T00:00:00Z",
                    "created_to": "2026-06-01T00:00:00Z",
                },
                headers=admin_headers,
            )
            assert inv.status_code == 422

            # target_type=passenger_user + target_user_id + deterministic ordering
            res_all = await client.get(
                "/api/v1/admin/audit-logs",
                params={
                    "target_type": "passenger_user",
                    "target_user_id": str(pax_id),
                    "limit": 10,
                    "offset": 0,
                },
                headers=admin_headers,
            )
            assert res_all.status_code == 200, res_all.text
            body_all = res_all.json()
            assert body_all["total"] == 3
            assert [item["id"] for item in body_all["items"]] == [
                str(id_high),
                str(id_low),
                str(id_old),
            ]

            # created_from only (naive UTC string)
            naive_from = (now - timedelta(days=1)).replace(tzinfo=None).isoformat()
            res_from = await client.get(
                "/api/v1/admin/audit-logs",
                params={"target_user_id": str(pax_id), "created_from": naive_from},
                headers=admin_headers,
            )
            assert res_from.status_code == 200
            assert res_from.json()["total"] == 2

            # created_to only (offset-aware +05:30 converted to UTC)
            ist = timezone(timedelta(hours=5, minutes=30))
            to_ist = (now - timedelta(days=3)).astimezone(ist).isoformat()
            res_to = await client.get(
                "/api/v1/admin/audit-logs",
                params={"target_user_id": str(pax_id), "created_to": to_ist},
                headers=admin_headers,
            )
            assert res_to.status_code == 200
            assert res_to.json()["total"] == 1
            assert res_to.json()["items"][0]["id"] == str(id_old)

            # Both created_from & created_to + existing action filter + pagination
            res_both = await client.get(
                "/api/v1/admin/audit-logs",
                params={
                    "admin_user_id": str(admin_id),
                    "action": "passenger_suspended",
                    "created_from": (same_ts - timedelta(minutes=5)).isoformat(),
                    "created_to": (same_ts + timedelta(minutes=5)).isoformat(),
                    "limit": 1,
                    "offset": 0,
                },
                headers=admin_headers,
            )
            assert res_both.status_code == 200
            assert res_both.json()["total"] == 1
            assert res_both.json()["items"][0]["id"] == str(id_high)

            # Financial reconciliation audit endpoint remains intact
            fin_res = await client.get(
                "/api/v1/admin/reconciliation/audit-logs",
                params={
                    "admin_user_id": str(admin_id),
                    "created_from": (same_ts - timedelta(minutes=5)).isoformat(),
                    "created_to": (same_ts + timedelta(minutes=5)).isoformat(),
                },
                headers=admin_headers,
            )
            assert fin_res.status_code == 200, fin_res.text
            assert fin_res.json()["total"] == 1
            assert fin_res.json()["items"][0]["id"] == str(fin_audit_id)
    finally:
        async with async_session_factory() as session:
            async with session.begin():
                # financial_audit_logs is append-only (trigger-enforced);
                # deleting User sets admin_user_id = NULL via ON DELETE SET NULL.
                await session.execute(
                    delete(AdminAuditLog).where(
                        AdminAuditLog.id.in_([id_old, id_low, id_high])
                    )
                )
                await session.execute(delete(User).where(User.id == pax_id))
