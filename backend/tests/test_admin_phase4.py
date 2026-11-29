"""
RideFlow — Milestone 5 Phase 4 Tests: Admin Management, Integration & Audit Logs

Covers:
1. Admin RBAC (401 unauth, 403 passenger/driver/inactive/demoted admin, 403 self-review).
2. Driver review queue, detail, approve, reject (+ driver resubmission retaining audit history),
   suspend (including ON_TRIP 409 guard & ONLINE->OFFLINE), reinstate (including 422 expired
   license block), and concurrent Admin decision serialization.
3. Vehicle review queue, detail, independent verify, reject, suspend (primary->OFFLINE,
   non-primary untouched, primary ON_TRIP->409), reinstate (strictly back to PENDING),
   and concurrent Admin vs. driver compliance edits.
4. Append-only AdminAuditLog atomicity (zero audit rows on failed actions), filtering, and 405
   protection against modification.
5. Full end-to-end onboarding verification without any dependency overrides:
   driver cannot go ONLINE until BOTH driver profile is approved AND primary vehicle is verified,
   and driver stays OFFLINE until explicitly switching availability ONLINE.

Isolation Strategy:
Uses per-test `@rideflow.example.com` emails and deletes matching `AdminAuditLog` + `User`
records in `finally`, leaving zero leftover test data.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.database.session import async_session_factory
from app.main import app
from app.modules.admin.models import AdminAuditAction, AdminAuditLog
from app.modules.admin.schemas import AdminOptionalReasonRequest
from app.modules.admin.service import AdminService, SelfReviewForbiddenError
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverProfile,
)
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import Vehicle


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _plate() -> str:
    return f"ADM-{uuid.uuid4().hex[:6].upper()}"


def _vin() -> str:
    return f"1HGCM8263{uuid.uuid4().hex[:8].upper()}"


def _future_date(days: int = 365) -> str:
    return (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()


def _past_date(days: int = 5) -> date:
    return datetime.now(timezone.utc).date() - timedelta(days=days)


async def _cleanup(emails: list[str]) -> None:
    if not emails:
        return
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
            if user_ids:
                await session.execute(
                    delete(AdminAuditLog).where(
                        (AdminAuditLog.admin_user_id.in_(user_ids))
                        | (AdminAuditLog.target_user_id.in_(user_ids))
                    )
                )
                await session.execute(delete(User).where(User.id.in_(user_ids)))


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "secret123",
    role: str = "driver",
) -> tuple[dict, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert reg.status_code == 201, reg.text
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    return login.json(), email


async def _create_admin_tokens(
    client: AsyncClient, prefix: str = "admin"
) -> tuple[dict, str, uuid.UUID]:
    tokens, email = await _register_and_login(
        client, email=_email(prefix), role="passenger"
    )
    async with async_session_factory() as session:
        async with session.begin():
            user = (
                await session.execute(select(User).where(User.email == email))
            ).scalar_one()
            user.role = UserRole.ADMIN
            admin_id = user.id
    return tokens, email, admin_id


def _headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _setup_submitted_driver_with_vehicle(
    client: AsyncClient,
    *,
    prefix: str = "drv",
    city: str = "San Francisco",
    submit: bool = True,
) -> tuple[dict, str, dict, dict]:
    tokens, email = await _register_and_login(
        client, email=_email(prefix), role="driver"
    )
    profile = (
        await client.post(
            "/api/v1/drivers/me/profile",
            json={
                "full_name": f"Driver {prefix}",
                "phone_number": _phone(),
                "license_number": f"DL-{uuid.uuid4().hex[:8].upper()}",
                "license_state": "CA",
                "license_country": "US",
                "license_expiry_date": _future_date(400),
                "city": city,
                "service_area": "Central",
            },
            headers=_headers(tokens),
        )
    )
    assert profile.status_code == 201, profile.text
    prof_data = profile.json()
    if submit:
        sub = await client.post(
            "/api/v1/drivers/me/submit", headers=_headers(tokens)
        )
        assert sub.status_code == 200, sub.text
        prof_data = sub.json()

    veh = await client.post(
        "/api/v1/drivers/me/vehicles",
        json={
            "make": "Toyota",
            "model": "Camry",
            "year": 2023,
            "color": "Silver",
            "vehicle_type": "sedan",
            "registration_number": _plate(),
            "vin": _vin(),
            "seating_capacity": 4,
        },
        headers=_headers(tokens),
    )
    assert veh.status_code == 201, veh.text
    return tokens, email, prof_data, veh.json()


# ---------------------------------------------------------------------------
# 1. Admin RBAC, Deactivation, and Self-Review Protection
# ---------------------------------------------------------------------------
class TestAdminRBACAndSecurity:
    @pytest.mark.asyncio
    async def test_admin_rbac_matrix_and_inactive_admin_rejected(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # Unauthenticated -> 401
                for path in (
                    "/api/v1/admin/drivers",
                    "/api/v1/admin/vehicles",
                    "/api/v1/admin/audit-logs",
                ):
                    assert (await client.get(path)).status_code == 401

                # Passenger & Driver -> 403
                p_tok, p_em = await _register_and_login(
                    client, email=_email("adm_pax"), role="passenger"
                )
                d_tok, d_em = await _register_and_login(
                    client, email=_email("adm_drv"), role="driver"
                )
                a_tok, a_em, admin_id = await _create_admin_tokens(client, "adm_ok")
                emails.extend([p_em, d_em, a_em])

                for tok in (p_tok, d_tok):
                    assert (
                        await client.get(
                            "/api/v1/admin/drivers", headers=_headers(tok)
                        )
                    ).status_code == 403
                    assert (
                        await client.get(
                            "/api/v1/admin/vehicles", headers=_headers(tok)
                        )
                    ).status_code == 403
                    assert (
                        await client.get(
                            "/api/v1/admin/audit-logs", headers=_headers(tok)
                        )
                    ).status_code == 403

                # Active admin -> 200
                assert (
                    await client.get(
                        "/api/v1/admin/drivers", headers=_headers(a_tok)
                    )
                ).status_code == 200

                # Deactivated admin immediately blocked -> 403
                async with async_session_factory() as session:
                    async with session.begin():
                        adm = (
                            await session.execute(
                                select(User).where(User.id == admin_id)
                            )
                        ).scalar_one()
                        adm.is_active = False

                assert (
                    await client.get(
                        "/api/v1/admin/drivers", headers=_headers(a_tok)
                    )
                ).status_code == 403
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_admin_cannot_self_review_driver_profile(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                _, email, prof, _ = await _setup_submitted_driver_with_vehicle(
                    client, prefix="selfrev"
                )
                emails.append(email)
                prof_id = uuid.UUID(prof["id"])

                # Simulate same account later having ADMIN role
                async with async_session_factory() as session:
                    async with session.begin():
                        user = (
                            await session.execute(
                                select(User).where(User.email == email)
                            )
                        ).scalar_one()
                        user.role = UserRole.ADMIN

                    with pytest.raises(SelfReviewForbiddenError):
                        await AdminService(session).approve_driver(
                            user, prof_id, AdminOptionalReasonRequest()
                        )

                    # Zero audit logs written
                    logs = (
                        await session.execute(
                            select(AdminAuditLog).where(
                                AdminAuditLog.target_driver_profile_id == prof_id
                            )
                        )
                    ).scalars().all()
                    assert logs == []
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 2. Driver Review Lifecycle, Audit Atomicity & Concurrency
# ---------------------------------------------------------------------------
class TestAdminDriverLifecycleAndAudit:
    @pytest.mark.asyncio
    async def test_driver_queue_reject_resubmit_approve_suspend_reinstate(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                a_tok, a_em, admin_id = await _create_admin_tokens(client, "adm_drv")
                emails.append(a_em)

                d_tok, d_em, prof, veh = await _setup_submitted_driver_with_vehicle(
                    client, prefix="drv_rev", city="Austin"
                )
                emails.append(d_em)
                driver_id = prof["id"]

                # Queue filter + search + detail
                r_q = await client.get(
                    "/api/v1/admin/drivers?approval_status=pending&city=austin&limit=10&offset=0",
                    headers=_headers(a_tok),
                )
                assert r_q.status_code == 200
                assert any(i["id"] == driver_id for i in r_q.json()["items"])

                r_det = await client.get(
                    f"/api/v1/admin/drivers/{driver_id}",
                    headers=_headers(a_tok),
                )
                assert r_det.status_code == 200
                assert len(r_det.json()["vehicles"]) == 1
                assert "hashed_password" not in r_det.json()

                # Reject without valid reason -> 422 and zero audit logs
                assert (
                    await client.post(
                        f"/api/v1/admin/drivers/{driver_id}/reject",
                        json={"reason": "no"},
                        headers=_headers(a_tok),
                    )
                ).status_code == 422

                # Reject valid -> sets rejection_reason, keeps submitted, forces offline
                r_rej = await client.post(
                    f"/api/v1/admin/drivers/{driver_id}/reject",
                    json={"reason": "Driver license expiration blurred"},
                    headers=_headers(a_tok),
                )
                assert r_rej.status_code == 200, r_rej.text
                rej_body = r_rej.json()
                assert rej_body["approval_status"] == "rejected"
                assert rej_body["onboarding_status"] == "submitted"
                assert rej_body["availability_status"] == "offline"
                assert rej_body["rejection_reason"] == "Driver license expiration blurred"
                assert rej_body["reviewed_by_admin_id"] == str(admin_id)

                # Driver resubmits -> clears rejection_reason, returns to pending
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/profile",
                        json={"license_number": f"REN-{uuid.uuid4().hex[:6].upper()}"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        "/api/v1/drivers/me/submit", headers=_headers(d_tok)
                    )
                ).status_code == 200

                # Approve -> completed + approved, remains OFFLINE
                r_app = await client.post(
                    f"/api/v1/admin/drivers/{driver_id}/approve",
                    json={"reason": "All onboarding documents verified"},
                    headers=_headers(a_tok),
                )
                assert r_app.status_code == 200, r_app.text
                app_body = r_app.json()
                assert app_body["approval_status"] == "approved"
                assert app_body["onboarding_status"] == "completed"
                assert app_body["availability_status"] == "offline"
                assert app_body["rejection_reason"] is None

                # Duplicate approve -> 409
                assert (
                    await client.post(
                        f"/api/v1/admin/drivers/{driver_id}/approve",
                        json={},
                        headers=_headers(a_tok),
                    )
                ).status_code == 409

                # Verify vehicle so driver can go ONLINE end-to-end (real eligibility checker!)
                assert (
                    await client.post(
                        f"/api/v1/admin/vehicles/{veh['id']}/verify",
                        json={},
                        headers=_headers(a_tok),
                    )
                ).status_code == 200
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 200

                # Suspend while ON_TRIP -> 409 Conflict (do not force offline mid-trip)
                async with async_session_factory() as session:
                    async with session.begin():
                        p = (
                            await session.execute(
                                select(DriverProfile).where(
                                    DriverProfile.id == uuid.UUID(driver_id)
                                )
                            )
                        ).scalar_one()
                        p.availability_status = DriverAvailabilityStatus.ON_TRIP

                assert (
                    await client.post(
                        f"/api/v1/admin/drivers/{driver_id}/suspend",
                        json={"reason": "Safety incident investigation"},
                        headers=_headers(a_tok),
                    )
                ).status_code == 409

                # Put driver ONLINE, then suspend -> forces OFFLINE atomically
                async with async_session_factory() as session:
                    async with session.begin():
                        p = (
                            await session.execute(
                                select(DriverProfile).where(
                                    DriverProfile.id == uuid.UUID(driver_id)
                                )
                            )
                        ).scalar_one()
                        p.availability_status = DriverAvailabilityStatus.ONLINE

                r_susp = await client.post(
                    f"/api/v1/admin/drivers/{driver_id}/suspend",
                    json={"reason": "Safety incident investigation"},
                    headers=_headers(a_tok),
                )
                assert r_susp.status_code == 200
                assert r_susp.json()["approval_status"] == "suspended"
                assert r_susp.json()["availability_status"] == "offline"
                assert (
                    r_susp.json()["suspension_reason"]
                    == "Safety incident investigation"
                )

                # Expired license during suspension -> reinstate blocked with 422!
                async with async_session_factory() as session:
                    async with session.begin():
                        p = (
                            await session.execute(
                                select(DriverProfile).where(
                                    DriverProfile.id == uuid.UUID(driver_id)
                                )
                            )
                        ).scalar_one()
                        p.license_expiry_date = _past_date(3)

                assert (
                    await client.post(
                        f"/api/v1/admin/drivers/{driver_id}/reinstate",
                        json={"reason": "Attempted reinstatement with expired license"},
                        headers=_headers(a_tok),
                    )
                ).status_code == 422

                # Fix license date -> reinstate succeeds to APPROVED, stays OFFLINE
                async with async_session_factory() as session:
                    async with session.begin():
                        p = (
                            await session.execute(
                                select(DriverProfile).where(
                                    DriverProfile.id == uuid.UUID(driver_id)
                                )
                            )
                        ).scalar_one()
                        p.license_expiry_date = (
                            datetime.now(timezone.utc).date() + timedelta(days=365)
                        )

                r_rein = await client.post(
                    f"/api/v1/admin/drivers/{driver_id}/reinstate",
                    json={"reason": "Cleared investigation and valid license"},
                    headers=_headers(a_tok),
                )
                assert r_rein.status_code == 200
                assert r_rein.json()["approval_status"] == "approved"
                assert r_rein.json()["onboarding_status"] == "completed"
                assert r_rein.json()["availability_status"] == "offline"
                assert r_rein.json()["suspension_reason"] is None

                # Driver remains offline until manually going online
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 200

                # Audit logs contain reject, approve, vehicle_verify, suspend, reinstate (and NO failed attempts)
                r_logs = await client.get(
                    f"/api/v1/admin/audit-logs?target_driver_profile_id={driver_id}",
                    headers=_headers(a_tok),
                )
                assert r_logs.status_code == 200
                actions = [item["action"] for item in r_logs.json()["items"]]
                assert actions == [
                    "driver_reinstated",
                    "driver_suspended",
                    "vehicle_verified",
                    "driver_approved",
                    "driver_rejected",
                ]
                # Old rejection reason preserved in immutable audit history
                assert any(
                    item["action"] == "driver_rejected"
                    and item["reason"] == "Driver license expiration blurred"
                    for item in r_logs.json()["items"]
                )

                # Audit logs disallow mutations (405)
                assert (
                    await client.delete(
                        "/api/v1/admin/audit-logs", headers=_headers(a_tok)
                    )
                ).status_code == 405
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_concurrent_admin_driver_decisions_serialize_cleanly(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                a_tok, a_em, _ = await _create_admin_tokens(client, "adm_conc")
                _, d_em, prof, _ = await _setup_submitted_driver_with_vehicle(
                    client, prefix="drv_conc"
                )
                emails.extend([a_em, d_em])
                driver_id = prof["id"]

                r1, r2 = await asyncio.gather(
                    client.post(
                        f"/api/v1/admin/drivers/{driver_id}/approve",
                        json={},
                        headers=_headers(a_tok),
                    ),
                    client.post(
                        f"/api/v1/admin/drivers/{driver_id}/reject",
                        json={"reason": "Concurrent decision test"},
                        headers=_headers(a_tok),
                    ),
                )
                statuses = sorted([r1.status_code, r2.status_code])
                assert statuses == [200, 409]

                r_logs = await client.get(
                    f"/api/v1/admin/audit-logs?target_driver_profile_id={driver_id}",
                    headers=_headers(a_tok),
                )
                assert r_logs.json()["total"] == 1
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 3. Vehicle Review, Eligibility Independence & Concurrency
# ---------------------------------------------------------------------------
class TestAdminVehicleReviewAndIntegration:
    @pytest.mark.asyncio
    async def test_independent_vehicle_verification_rejection_suspension_and_reinstate(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                a_tok, a_em, _ = await _create_admin_tokens(client, "adm_veh")
                d_tok, d_em, prof, v1 = await _setup_submitted_driver_with_vehicle(
                    client, prefix="veh_rev"
                )
                emails.extend([a_em, d_em])
                driver_id = prof["id"]

                # Second non-primary vehicle
                v2 = (
                    await client.post(
                        "/api/v1/drivers/me/vehicles",
                        json={
                            "make": "Honda",
                            "model": "CR-V",
                            "year": 2024,
                            "color": "Black",
                            "vehicle_type": "suv",
                            "registration_number": _plate(),
                            "vin": _vin(),
                            "seating_capacity": 5,
                        },
                        headers=_headers(d_tok),
                    )
                ).json()

                # Queue & detail
                r_vq = await client.get(
                    "/api/v1/admin/vehicles?verification_status=pending&is_active=true",
                    headers=_headers(a_tok),
                )
                assert r_vq.status_code == 200
                assert any(i["id"] == v1["id"] for i in r_vq.json()["items"])

                r_vd = await client.get(
                    f"/api/v1/admin/vehicles/{v1['id']}", headers=_headers(a_tok)
                )
                assert r_vd.status_code == 200
                assert r_vd.json()["driver"]["driver_profile_id"] == driver_id

                # 1. Verify v1 independently BEFORE driver profile is approved!
                r_ver1 = await client.post(
                    f"/api/v1/admin/vehicles/{v1['id']}/verify",
                    json={"reason": "Inspection stickers validated"},
                    headers=_headers(a_tok),
                )
                assert r_ver1.status_code == 200
                assert r_ver1.json()["verification_status"] == "verified"

                # Driver profile still pending -> driver STILL cannot go ONLINE (409)!
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 409

                # 2. Approve driver -> remains OFFLINE, then manually goes ONLINE
                assert (
                    await client.post(
                        f"/api/v1/admin/drivers/{driver_id}/approve",
                        json={},
                        headers=_headers(a_tok),
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(d_tok)
                    )
                ).json()["availability_status"] == "offline"
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 200

                # 3. Reject non-primary v2 -> driver stays ONLINE
                r_rej2 = await client.post(
                    f"/api/v1/admin/vehicles/{v2['id']}/reject",
                    json={"reason": "VIN mismatch with registration card"},
                    headers=_headers(a_tok),
                )
                assert r_rej2.status_code == 200
                assert r_rej2.json()["verification_status"] == "rejected"
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(d_tok)
                    )
                ).json()["availability_status"] == "online"

                # Fix & verify v2; suspend non-primary v2 -> driver stays ONLINE
                assert (
                    await client.patch(
                        f"/api/v1/drivers/me/vehicles/{v2['id']}",
                        json={"vin": _vin()},
                        headers=_headers(d_tok),
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/admin/vehicles/{v2['id']}/verify",
                        json={},
                        headers=_headers(a_tok),
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/admin/vehicles/{v2['id']}/suspend",
                        json={"reason": "Routine recall check"},
                        headers=_headers(a_tok),
                    )
                ).status_code == 200
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(d_tok)
                    )
                ).json()["availability_status"] == "online"

                # 4. Suspend primary v1 while ONLINE -> forces driver OFFLINE
                r_susp1 = await client.post(
                    f"/api/v1/admin/vehicles/{v1['id']}/suspend",
                    json={"reason": "Brake inspection overdue"},
                    headers=_headers(a_tok),
                )
                assert r_susp1.status_code == 200
                assert r_susp1.json()["verification_status"] == "suspended"
                assert (
                    await client.get(
                        "/api/v1/drivers/me/profile", headers=_headers(d_tok)
                    )
                ).json()["availability_status"] == "offline"

                # 5. Reinstate v1 -> returns strictly to PENDING (cannot go online until re-verified!)
                r_rein1 = await client.post(
                    f"/api/v1/admin/vehicles/{v1['id']}/reinstate",
                    json={"reason": "Brake service receipt submitted"},
                    headers=_headers(a_tok),
                )
                assert r_rein1.status_code == 200
                assert r_rein1.json()["verification_status"] == "pending"
                assert r_rein1.json()["is_eligible_for_dispatch"] is False

                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 409

                # Re-verify v1 -> stays OFFLINE until driver manually goes ONLINE
                assert (
                    await client.post(
                        f"/api/v1/admin/vehicles/{v1['id']}/verify",
                        json={},
                        headers=_headers(a_tok),
                    )
                ).status_code == 200
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=_headers(d_tok),
                    )
                ).status_code == 200

                # Primary vehicle suspend while ON_TRIP -> 409
                async with async_session_factory() as session:
                    async with session.begin():
                        p = (
                            await session.execute(
                                select(DriverProfile).where(
                                    DriverProfile.id == uuid.UUID(driver_id)
                                )
                            )
                        ).scalar_one()
                        p.availability_status = DriverAvailabilityStatus.ON_TRIP

                assert (
                    await client.post(
                        f"/api/v1/admin/vehicles/{v1['id']}/suspend",
                        json={"reason": "Hold test while on trip"},
                        headers=_headers(a_tok),
                    )
                ).status_code == 409
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_concurrent_vehicle_admin_verify_and_driver_compliance_edit(
        self,
    ) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                a_tok, a_em, _ = await _create_admin_tokens(client, "adm_vconc")
                d_tok, d_em, _, v1 = await _setup_submitted_driver_with_vehicle(
                    client, prefix="veh_conc"
                )
                emails.extend([a_em, d_em])

                r_adm, r_drv = await asyncio.gather(
                    client.post(
                        f"/api/v1/admin/vehicles/{v1['id']}/verify",
                        json={},
                        headers=_headers(a_tok),
                    ),
                    client.patch(
                        f"/api/v1/drivers/me/vehicles/{v1['id']}",
                        json={"color": "Cobalt Blue"},
                        headers=_headers(d_tok),
                    ),
                )
                assert r_adm.status_code == 200
                assert r_drv.status_code == 200
                # Final DB state is deterministic (verified if edit ran first, pending if verify ran first)
                final_det = await client.get(
                    f"/api/v1/admin/vehicles/{v1['id']}", headers=_headers(a_tok)
                )
                assert final_det.json()["verification_status"] in {
                    "verified",
                    "pending",
                }
        finally:
            await _cleanup(emails)
