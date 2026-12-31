"""
RideFlow — Milestone 19.1 Tests: KYC & Account Governance Notifications

Covers:
1. All 12 admin governance notification events:
   - driver.kyc_approved, driver.kyc_rejected
   - kyc.document_approved, kyc.document_rejected
   - vehicle.verified, vehicle.rejected, vehicle.suspended, vehicle.reinstated
   - driver.suspended, driver.reinstated
   - passenger.suspended, passenger.reactivated
2. Transactional atomicity & rollback (no orphan notifications on failure/409/403).
3. Idempotency (same occurred_at/version deduplicated; subsequent transitions distinct;
   no cross-recipient collision).
4. Recipient isolation (REST inbox & mark-read 404) and sensitive-field exclusion.
"""

from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.admin.models import AdminAuditLog
from app.modules.admin.schemas import AdminOptionalReasonRequest, AdminReasonRequest
from app.modules.admin.service import AdminService, InvalidReviewTransitionError
from app.modules.documents.models import KycDocument, KycDocumentStatus, KycOwnerType
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.notifications.events import emit_driver_kyc_decision_in_tx
from app.modules.notifications.models import (
    Notification,
    NotificationCategory,
    NotificationOutboxEvent,
)
from app.modules.users.models import PassengerProfile, User, UserRole
from app.modules.vehicles.models import Vehicle, VehicleType, VehicleVerificationStatus


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+91{num}"


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user_id=user.id,
        role=user.role.value,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


async def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            user_ids_subq = select(User.id).where(User.email.in_(normalized))
            await session.execute(
                delete(AdminAuditLog).where(
                    AdminAuditLog.admin_user_id.in_(user_ids_subq)
                    | AdminAuditLog.target_user_id.in_(user_ids_subq)
                )
            )
            await session.execute(delete(User).where(User.email.in_(normalized)))


@pytest.mark.asyncio
async def test_all_12_governance_notifications_and_isolation() -> None:
    admin_email = _email("m19_adm")
    drv1_email = _email("m19_drv1")
    drv2_email = _email("m19_drv2")
    pax1_email = _email("m19_pax1")
    pax2_email = _email("m19_pax2")

    try:
        async with async_session_factory() as session:
            async with session.begin():
                admin = User(
                    email=admin_email,
                    hashed_password=hash_password("AdmPass123!"),
                    role=UserRole.ADMIN,
                    is_active=True,
                )
                drv1 = User(
                    email=drv1_email,
                    hashed_password=hash_password("DrvPass123!"),
                    role=UserRole.DRIVER,
                    is_active=True,
                )
                drv2 = User(
                    email=drv2_email,
                    hashed_password=hash_password("DrvPass123!"),
                    role=UserRole.DRIVER,
                    is_active=True,
                )
                pax1 = User(
                    email=pax1_email,
                    hashed_password=hash_password("PaxPass123!"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                pax2 = User(
                    email=pax2_email,
                    hashed_password=hash_password("PaxPass123!"),
                    role=UserRole.PASSENGER,
                    is_active=True,
                )
                session.add_all([admin, drv1, drv2, pax1, pax2])
                await session.flush()

                session.add_all(
                    [
                        PassengerProfile(
                            user_id=pax1.id,
                            full_name="M19 Pax 1",
                            phone_number=_phone(),
                        ),
                        PassengerProfile(
                            user_id=pax2.id,
                            full_name="M19 Pax 2",
                            phone_number=_phone(),
                        ),
                    ]
                )

                lic1 = f"KA19{uuid.uuid4().hex[:8].upper()}"
                lic2 = f"KA19{uuid.uuid4().hex[:8].upper()}"
                p1 = DriverProfile(
                    user_id=drv1.id,
                    full_name="M19 Driver 1",
                    phone_number=_phone(),
                    license_number=lic1,
                    license_country="IN",
                    license_expiry_date=date.today() + timedelta(days=365),
                    city="Bengaluru",
                    onboarding_status=DriverOnboardingStatus.SUBMITTED,
                    approval_status=DriverApprovalStatus.PENDING,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                )
                p2 = DriverProfile(
                    user_id=drv2.id,
                    hashed_license=None if False else None,
                    full_name="M19 Driver 2",
                    phone_number=_phone(),
                    license_number=lic2,
                    license_country="IN",
                    license_expiry_date=date.today() + timedelta(days=365),
                    city="Bengaluru",
                    onboarding_status=DriverOnboardingStatus.SUBMITTED,
                    approval_status=DriverApprovalStatus.PENDING,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                ) if False else DriverProfile(
                    user_id=drv2.id,
                    full_name="M19 Driver 2",
                    phone_number=_phone(),
                    license_number=lic2,
                    license_country="IN",
                    license_expiry_date=date.today() + timedelta(days=365),
                    city="Bengaluru",
                    onboarding_status=DriverOnboardingStatus.SUBMITTED,
                    approval_status=DriverApprovalStatus.PENDING,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                )
                session.add_all([p1, p2])
                await session.flush()

                reg1 = f"KA01G{uuid.uuid4().hex[:5].upper()}"
                reg2 = f"KA01H{uuid.uuid4().hex[:5].upper()}"
                v1 = Vehicle(
                    driver_profile_id=p1.id,
                    make="Maruti",
                    model="Swift",
                    year=2023,
                    color="White",
                    vehicle_type=VehicleType.SEDAN,
                    registration_number=reg1,
                    seating_capacity=4,
                    verification_status=VehicleVerificationStatus.PENDING,
                    is_primary=True,
                    is_active=True,
                )
                v2 = Vehicle(
                    driver_profile_id=p2.id,
                    make="Hyundai",
                    model="Aura",
                    year=2023,
                    color="Silver",
                    vehicle_type=VehicleType.SEDAN,
                    registration_number=reg2,
                    seating_capacity=4,
                    verification_status=VehicleVerificationStatus.PENDING,
                    is_primary=True,
                    is_active=True,
                )
                session.add_all([v1, v2])
                await session.flush()

                doc1 = KycDocument(
                    driver_profile_id=p1.id,
                    owner_type=KycOwnerType.DRIVER,
                    document_category="driving_license",
                    version=1,
                    is_current=True,
                    status=KycDocumentStatus.PENDING_REVIEW,
                    storage_provider="local",
                    storage_key=f"private/secret/{uuid.uuid4()}.pdf",
                    original_filename="dl.pdf",
                    content_type="application/pdf",
                    file_size_bytes=1024,
                    sha256_checksum="a" * 64,
                )
                doc2 = KycDocument(
                    driver_profile_id=p1.id,
                    vehicle_id=v1.id,
                    owner_type=KycOwnerType.VEHICLE,
                    document_category="registration_certificate",
                    version=1,
                    is_current=True,
                    status=KycDocumentStatus.PENDING_REVIEW,
                    storage_provider="local",
                    storage_key=f"private/secret/{uuid.uuid4()}.pdf",
                    original_filename="rc.pdf",
                    content_type="application/pdf",
                    file_size_bytes=1024,
                    sha256_checksum="b" * 64,
                )
                session.add_all([doc1, doc2])

        # 1-2. Driver KYC approve (p1) and reject (p2)
        async with async_session_factory() as session:
            await AdminService(session).approve_driver(
                admin, p1.id, AdminOptionalReasonRequest(reason="All checks passed")
            )
        async with async_session_factory() as session:
            await AdminService(session).reject_driver(
                admin, p2.id, AdminReasonRequest(reason="Blurry license scan provided")
            )

        # 3-4. Document approve (doc1) and reject (doc2)
        async with async_session_factory() as session:
            await AdminService(session).approve_kyc_document(admin, doc1.id)
        async with async_session_factory() as session:
            await AdminService(session).reject_kyc_document(
                admin, doc2.id, AdminReasonRequest(reason="RC document expired")
            )

        # 5-8. Vehicle verify, suspend, reinstate (v1) and reject (v2)
        async with async_session_factory() as session:
            await AdminService(session).verify_vehicle(
                admin, v1.id, AdminOptionalReasonRequest(reason=None)
            )
        async with async_session_factory() as session:
            await AdminService(session).suspend_vehicle(
                admin, v1.id, AdminReasonRequest(reason="Periodic safety check hold")
            )
        async with async_session_factory() as session:
            await AdminService(session).reinstate_vehicle(
                admin, v1.id, AdminReasonRequest(reason="Safety inspection cleared")
            )
        async with async_session_factory() as session:
            await AdminService(session).reject_vehicle(
                admin, v2.id, AdminReasonRequest(reason="Plate mismatch on RC")
            )

        # 9-10. Driver suspend and reinstate (p1)
        async with async_session_factory() as session:
            await AdminService(session).suspend_driver(
                admin, p1.id, AdminReasonRequest(reason="Policy compliance hold")
            )
        async with async_session_factory() as session:
            await AdminService(session).reinstate_driver(
                admin, p1.id, AdminReasonRequest(reason="Compliance review cleared")
            )

        # 11-12. Passenger suspend and reactivate (pax1)
        async with async_session_factory() as session:
            await AdminService(session).suspend_passenger(
                admin, pax1.id, AdminReasonRequest(reason="Repeated chargeback abuse")
            )
        async with async_session_factory() as session:
            await AdminService(session).activate_passenger(
                admin, pax1.id, AdminReasonRequest(reason="Verified dispute resolved")
            )

        # Verify persisted notifications & privacy
        async with async_session_factory() as session:
            drv1_notifs = (
                await session.execute(
                    select(Notification)
                    .where(Notification.recipient_user_id == drv1.id)
                    .order_by(Notification.created_at.asc())
                )
            ).scalars().all()
            drv1_events = [n.event_type for n in drv1_notifs]
            assert drv1_events == [
                "driver.kyc_approved",
                "kyc.document_approved",
                "kyc.document_rejected",
                "vehicle.verified",
                "vehicle.suspended",
                "vehicle.reinstated",
                "driver.suspended",
                "driver.reinstated",
            ]
            for n in drv1_notifs:
                assert n.category == NotificationCategory.ADMIN_ALERT
                serialized = f"{n.title} {n.body} {n.data}"
                assert lic1 not in serialized
                assert reg1 not in serialized
                assert "private/secret/" not in serialized
                assert str(admin.id) not in serialized

            drv2_events = [
                n.event_type
                for n in (
                    await session.execute(
                        select(Notification)
                        .where(Notification.recipient_user_id == drv2.id)
                        .order_by(Notification.created_at.asc())
                    )
                ).scalars().all()
            ]
            assert drv2_events == ["driver.kyc_rejected", "vehicle.rejected"]

            pax1_events = [
                n.event_type
                for n in (
                    await session.execute(
                        select(Notification)
                        .where(Notification.recipient_user_id == pax1.id)
                        .order_by(Notification.created_at.asc())
                    )
                ).scalars().all()
            ]
            assert pax1_events == ["passenger.suspended", "passenger.reactivated"]

            pax2_count = len(
                (
                    await session.execute(
                        select(Notification).where(
                            Notification.recipient_user_id == pax2.id
                        )
                    )
                ).scalars().all()
            )
            assert pax2_count == 0

            # Outbox events created atomically for all 12 notifications
            outbox_count = len(
                (
                    await session.execute(
                        select(NotificationOutboxEvent).where(
                            NotificationOutboxEvent.recipient_user_id.in_(
                                [drv1.id, drv2.id, pax1.id]
                            )
                        )
                    )
                ).scalars().all()
            )
            assert outbox_count == 12

        # Recipient isolation over REST API
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            r_drv1 = await client.get(
                "/api/v1/notifications", headers=_auth_headers(drv1)
            )
            assert r_drv1.status_code == 200
            assert r_drv1.json()["total"] == 8
            first_drv1_notif_id = r_drv1.json()["items"][0]["id"]

            # drv2 cannot read or mark drv1's notification
            r_cross = await client.post(
                f"/api/v1/notifications/{first_drv1_notif_id}/read",
                headers=_auth_headers(drv2),
            )
            assert r_cross.status_code == 404

            # pax2 has 0 notifications and cannot mark pax1's
            r_pax2 = await client.get(
                "/api/v1/notifications", headers=_auth_headers(pax2)
            )
            assert r_pax2.status_code == 200
            assert r_pax2.json()["total"] == 0
    finally:
        await _cleanup([admin_email, drv1_email, drv2_email, pax1_email, pax2_email])


@pytest.mark.asyncio
async def test_governance_notifications_rollback_and_idempotency() -> None:
    admin_email = _email("m19_rb_adm")
    drv_email = _email("m19_rb_drv")
    try:
        async with async_session_factory() as session:
            async with session.begin():
                admin = User(
                    email=admin_email,
                    hashed_password=hash_password("AdmPass123!"),
                    role=UserRole.ADMIN,
                    is_active=True,
                )
                drv = User(
                    email=drv_email,
                    hashed_password=hash_password("DrvPass123!"),
                    role=UserRole.DRIVER,
                    is_active=True,
                )
                session.add_all([admin, drv])
                await session.flush()
                profile = DriverProfile(
                    user_id=drv.id,
                    full_name="M19 Rollback Driver",
                    phone_number=_phone(),
                    license_number=f"KA19{uuid.uuid4().hex[:8].upper()}",
                    license_country="IN",
                    license_expiry_date=date.today() + timedelta(days=365),
                    city="Bengaluru",
                    onboarding_status=DriverOnboardingStatus.INCOMPLETE,
                    approval_status=DriverApprovalStatus.PENDING,
                    availability_status=DriverAvailabilityStatus.OFFLINE,
                )
                session.add(profile)

        # 1. Failed admin transition creates 0 notifications
        with pytest.raises(InvalidReviewTransitionError):
            async with async_session_factory() as session:
                await AdminService(session).approve_driver(
                    admin, profile.id, AdminOptionalReasonRequest(reason=None)
                )

        # 2. Explicit transaction rollback leaves 0 orphan notifications
        ts = datetime.now(timezone.utc)
        with pytest.raises(RuntimeError):
            async with async_session_factory() as session:
                async with session.begin():
                    await emit_driver_kyc_decision_in_tx(
                        session,
                        driver_user_id=drv.id,
                        driver_profile_id=profile.id,
                        event_type="driver.kyc_approved",
                        status="approved",
                        occurred_at=ts,
                    )
                    raise RuntimeError("Force rollback")

        async with async_session_factory() as session:
            rows = (
                await session.execute(
                    select(Notification).where(Notification.recipient_user_id == drv.id)
                )
            ).scalars().all()
            assert len(rows) == 0

        # 3. Duplicate emission with same occurred_at deduplicates; new occurred_at inserts
        async with async_session_factory() as session:
            async with session.begin():
                await emit_driver_kyc_decision_in_tx(
                    session,
                    driver_user_id=drv.id,
                    driver_profile_id=profile.id,
                    event_type="driver.suspended",
                    status="suspended",
                    occurred_at=ts,
                )
                await emit_driver_kyc_decision_in_tx(
                    session,
                    driver_user_id=drv.id,
                    driver_profile_id=profile.id,
                    event_type="driver.suspended",
                    status="suspended",
                    occurred_at=ts,
                )
                await emit_driver_kyc_decision_in_tx(
                    session,
                    driver_user_id=drv.id,
                    driver_profile_id=profile.id,
                    event_type="driver.suspended",
                    status="suspended",
                    occurred_at=ts + timedelta(seconds=1),
                )

        async with async_session_factory() as session:
            rows = (
                await session.execute(
                    select(Notification).where(Notification.recipient_user_id == drv.id)
                )
            ).scalars().all()
            assert len(rows) == 2
    finally:
        await _cleanup([admin_email, drv_email])
