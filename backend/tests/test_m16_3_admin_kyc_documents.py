"""
RideFlow — Milestone 16.3 Tests: Admin KYC Document Review, Filtering,
Version History, Authorized Streaming Download, Self-Review Protection,
and Atomic AdminAuditLog Integration.

Uses isolated `rideflow_test` (`APP_ENV=testing`) and per-test `tmp_path` private
storage directory. Every test creates unique `@rideflow.example.com` users and
deletes them in `finally`.
"""

import asyncio
import hashlib
from pathlib import Path
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.core.config import settings
from app.database.session import async_session_factory
from app.main import app
from app.modules.admin.models import (
    AdminAuditAction,
    AdminAuditLog,
    AdminAuditTargetType,
)
from app.modules.documents.models import KycDocument, KycDocumentStatus, KycOwnerType
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import VehicleType, VehicleVerificationStatus

JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _plate() -> str:
    return f"RF-{uuid.uuid4().hex[:6].upper()}"


def _vin() -> str:
    return f"1HGCM8263{uuid.uuid4().hex[:8].upper()}"


async def _cleanup_users(emails: list[str]) -> None:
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
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "Secret123!",
    role: str = "driver",
) -> tuple[dict[str, str], str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert reg.status_code == 201, reg.text
    user_id = reg.json()["id"]
    if role == "admin":
        async with async_session_factory() as session:
            async with session.begin():
                user = (
                    await session.execute(
                        select(User).where(User.id == uuid.UUID(user_id))
                    )
                ).scalar_one()
                user.role = UserRole.ADMIN
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, user_id


async def _create_admin_user(client: AsyncClient, email: str) -> tuple[dict[str, str], str]:
    # Register as passenger then promote to ADMIN in DB (public /register blocks admin)
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "Secret123!", "role": "passenger"},
    )
    assert reg.status_code == 201, reg.text
    user_id = reg.json()["id"]
    async with async_session_factory() as session:
        async with session.begin():
            user = (
                await session.execute(
                    select(User).where(User.id == uuid.UUID(user_id))
                )
            ).scalar_one()
            user.role = UserRole.ADMIN
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "Secret123!"},
    )
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, user_id


async def _create_driver_and_vehicle(
    client: AsyncClient, headers: dict[str, str]
) -> tuple[str, str]:
    prof = await client.post(
        "/api/v1/drivers/me/profile",
        headers=headers,
        json={
            "full_name": "Admin KYC Driver",
            "phone_number": _phone(),
            "license_number": f"DL-{uuid.uuid4().hex[:8].upper()}",
            "license_state": "CA",
            "license_country": "US",
            "license_expiry_date": "2030-12-31",
            "city": "San Francisco",
            "service_area": "Downtown",
        },
    )
    assert prof.status_code == 201, prof.text
    driver_id = prof.json()["id"]

    veh = await client.post(
        "/api/v1/drivers/me/vehicles",
        headers=headers,
        json={
            "vehicle_type": VehicleType.SEDAN.value,
            "make": "Honda",
            "model": "Accord",
            "year": 2023,
            "color": "Black",
            "registration_number": _plate(),
            "vin": _vin(),
            "seating_capacity": 4,
        },
    )
    assert veh.status_code == 201, veh.text
    return driver_id, veh.json()["id"]


@pytest.mark.asyncio
async def test_admin_kyc_rbac_and_not_found(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    passenger_email = _email("p_rbac")
    driver_email = _email("d_rbac")
    admin_email = _email("a_rbac")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            p_headers, _ = await _register_and_login(client, email=passenger_email, role="passenger")
            d_headers, _ = await _register_and_login(client, email=driver_email, role="driver")
            a_headers, a_id = await _create_admin_user(client, admin_email)
            fake_id = str(uuid.uuid4())

            # Unauthenticated -> 401
            assert (await client.get("/api/v1/admin/documents")).status_code == 401

            # Passenger and Driver -> 403 on all 7 endpoints
            for hdrs in (p_headers, d_headers):
                assert (await client.get("/api/v1/admin/documents", headers=hdrs)).status_code == 403
                assert (
                    await client.get(f"/api/v1/admin/drivers/{fake_id}/documents", headers=hdrs)
                ).status_code == 403
                assert (
                    await client.get(f"/api/v1/admin/vehicles/{fake_id}/documents", headers=hdrs)
                ).status_code == 403
                assert (
                    await client.get(f"/api/v1/admin/documents/{fake_id}", headers=hdrs)
                ).status_code == 403
                assert (
                    await client.get(f"/api/v1/admin/documents/{fake_id}/download", headers=hdrs)
                ).status_code == 403
                assert (
                    await client.post(f"/api/v1/admin/documents/{fake_id}/approve", headers=hdrs)
                ).status_code == 403
                assert (
                    await client.post(
                        f"/api/v1/admin/documents/{fake_id}/reject",
                        headers=hdrs,
                        json={"reason": "Invalid document"},
                    )
                ).status_code == 403

            # Admin 404s for nonexistent IDs
            assert (
                await client.get(f"/api/v1/admin/drivers/{fake_id}/documents", headers=a_headers)
            ).status_code == 404
            assert (
                await client.get(f"/api/v1/admin/vehicles/{fake_id}/documents", headers=a_headers)
            ).status_code == 404
            assert (
                await client.get(f"/api/v1/admin/documents/{fake_id}", headers=a_headers)
            ).status_code == 404
            assert (
                await client.get(f"/api/v1/admin/documents/{fake_id}/download", headers=a_headers)
            ).status_code == 404

            # Inactive admin -> 403
            async with async_session_factory() as session:
                async with session.begin():
                    admin_user = (
                        await session.execute(select(User).where(User.id == uuid.UUID(a_id)))
                    ).scalar_one()
                    admin_user.is_active = False
            assert (
                await client.get("/api/v1/admin/documents", headers=a_headers)
            ).status_code == 403
    finally:
        await _cleanup_users([passenger_email, driver_email, admin_email])


@pytest.mark.asyncio
async def test_admin_kyc_queue_detail_history_and_download(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    driver_email = _email("d_queue")
    admin_email = _email("a_queue")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            d_headers, _ = await _register_and_login(client, email=driver_email, role="driver")
            driver_id, vehicle_id = await _create_driver_and_vehicle(client, d_headers)
            a_headers, _ = await _create_admin_user(client, admin_email)

            # Driver uploads DL v1, replaces with v2, and uploads Vehicle RC v1
            dl_v1 = await client.post(
                "/api/v1/drivers/me/documents",
                headers=d_headers,
                data={"category": "driving_license"},
                files={"file": ("dl_v1.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert dl_v1.status_code == 201
            dl_v1_id = dl_v1.json()["id"]

            dl_v2 = await client.post(
                f"/api/v1/drivers/me/documents/{dl_v1_id}/replace",
                headers=d_headers,
                files={"file": ("dl_v2.png", PNG_BYTES, "image/png")},
            )
            assert dl_v2.status_code == 201
            dl_v2_id = dl_v2.json()["id"]

            rc_v1 = await client.post(
                f"/api/v1/drivers/me/vehicles/{vehicle_id}/documents",
                headers=d_headers,
                data={"category": "registration_certificate"},
                files={"file": ("rc_v1.pdf", PDF_BYTES, "application/pdf")},
            )
            assert rc_v1.status_code == 201
            rc_v1_id = rc_v1.json()["id"]

            # Paginated global queue with filters
            q_all = await client.get(
                f"/api/v1/admin/documents?driver_profile_id={driver_id}&limit=2&offset=0",
                headers=a_headers,
            )
            assert q_all.status_code == 200
            q_data = q_all.json()
            assert q_data["total"] == 3
            assert len(q_data["items"]) == 2
            assert q_data["limit"] == 2
            assert q_data["offset"] == 0
            assert "storage_key" not in q_data["items"][0]

            # Filter by owner_type & is_current
            q_veh = await client.get(
                f"/api/v1/admin/documents?driver_profile_id={driver_id}&owner_type=vehicle&is_current=true",
                headers=a_headers,
            )
            assert q_veh.status_code == 200
            assert q_veh.json()["total"] == 1
            assert q_veh.json()["items"][0]["id"] == rc_v1_id

            # Driver & Vehicle document lists (with and without history)
            drv_curr = await client.get(
                f"/api/v1/admin/drivers/{driver_id}/documents", headers=a_headers
            )
            assert drv_curr.status_code == 200
            assert drv_curr.json()["total"] == 1
            assert drv_curr.json()["items"][0]["id"] == dl_v2_id

            drv_hist = await client.get(
                f"/api/v1/admin/drivers/{driver_id}/documents?include_history=true",
                headers=a_headers,
            )
            assert drv_hist.status_code == 200
            assert drv_hist.json()["total"] == 2
            assert [i["version"] for i in drv_hist.json()["items"]] == [2, 1]

            veh_curr = await client.get(
                f"/api/v1/admin/vehicles/{vehicle_id}/documents", headers=a_headers
            )
            assert veh_curr.status_code == 200
            assert veh_curr.json()["total"] == 1

            # Detail endpoint includes version history
            detail = await client.get(
                f"/api/v1/admin/documents/{dl_v2_id}", headers=a_headers
            )
            assert detail.status_code == 200
            detail_json = detail.json()
            assert detail_json["id"] == dl_v2_id
            assert [h["version"] for h in detail_json["history"]] == [2, 1]

            # Authorized Admin streaming download with security headers
            dl_resp = await client.get(
                f"/api/v1/admin/documents/{dl_v2_id}/download", headers=a_headers
            )
            assert dl_resp.status_code == 200
            assert dl_resp.content == PNG_BYTES
            assert dl_resp.headers.get("cache-control") == "no-store"
            assert dl_resp.headers.get("x-content-type-options") == "nosniff"
            assert 'filename="dl_v2.png"' in dl_resp.headers.get("content-disposition", "")
    finally:
        await _cleanup_users([driver_email, admin_email])


@pytest.mark.asyncio
async def test_admin_kyc_approve_reject_audit_and_concurrency(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    driver_email = _email("d_rev")
    admin_email = _email("a_rev")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            d_headers, d_user_id = await _register_and_login(client, email=driver_email, role="driver")
            driver_id, vehicle_id = await _create_driver_and_vehicle(client, d_headers)
            a_headers, a_user_id = await _create_admin_user(client, admin_email)

            # Upload DL v1, supersede with v2, and upload RC v1
            dl_v1 = await client.post(
                "/api/v1/drivers/me/documents",
                headers=d_headers,
                data={"category": "driving_license"},
                files={"file": ("dl_v1.jpg", JPEG_BYTES, "image/jpeg")},
            )
            dl_v1_id = dl_v1.json()["id"]
            dl_v2 = await client.post(
                f"/api/v1/drivers/me/documents/{dl_v1_id}/replace",
                headers=d_headers,
                files={"file": ("dl_v2.pdf", PDF_BYTES, "application/pdf")},
            )
            dl_v2_id = dl_v2.json()["id"]
            rc_v1 = await client.post(
                f"/api/v1/drivers/me/vehicles/{vehicle_id}/documents",
                headers=d_headers,
                data={"category": "registration_certificate"},
                files={"file": ("rc.pdf", PDF_BYTES, "application/pdf")},
            )
            rc_v1_id = rc_v1.json()["id"]

            # Cannot review superseded v1 -> 409 Conflict
            sup_approve = await client.post(
                f"/api/v1/admin/documents/{dl_v1_id}/approve",
                headers=a_headers,
            )
            assert sup_approve.status_code == 409
            sup_reject = await client.post(
                f"/api/v1/admin/documents/{dl_v1_id}/reject",
                headers=a_headers,
                json={"reason": "Superseded document"},
            )
            assert sup_reject.status_code == 409

            # Short rejection reason (< 5 chars) -> 422
            bad_reject = await client.post(
                f"/api/v1/admin/documents/{dl_v2_id}/reject",
                headers=a_headers,
                json={"reason": "no"},
            )
            assert bad_reject.status_code == 422

            # Reject DL v2 -> 200 + audit log
            rej_resp = await client.post(
                f"/api/v1/admin/documents/{dl_v2_id}/reject",
                headers=a_headers,
                json={"reason": "Document image is blurry and unreadable."},
            )
            assert rej_resp.status_code == 200, rej_resp.text
            rej_data = rej_resp.json()
            assert rej_data["status"] == KycDocumentStatus.REJECTED.value
            assert rej_data["rejection_reason"] == "Document image is blurry and unreadable."
            assert rej_data["reviewed_by_admin_id"] == a_user_id
            assert rej_data["reviewed_at"] is not None

            # Cannot re-approve already rejected doc -> 409
            reapprove = await client.post(
                f"/api/v1/admin/documents/{dl_v2_id}/approve",
                headers=a_headers,
            )
            assert reapprove.status_code == 409

            # Concurrent approve & reject on RC v1 -> exactly one 200, one 409
            r_app, r_rej = await asyncio.gather(
                client.post(
                    f"/api/v1/admin/documents/{rc_v1_id}/approve",
                    headers=a_headers,
                    json={"reason": "Clear RC scan"},
                ),
                client.post(
                    f"/api/v1/admin/documents/{rc_v1_id}/reject",
                    headers=a_headers,
                    json={"reason": "Concurrent reject attempt"},
                ),
            )
            assert sorted([r_app.status_code, r_rej.status_code]) == [200, 409]

            # Verify DriverProfile and Vehicle approval statuses remain untouched (independent)
            drv_detail = await client.get(
                f"/api/v1/admin/drivers/{driver_id}", headers=a_headers
            )
            assert drv_detail.status_code == 200
            assert drv_detail.json()["approval_status"] == DriverApprovalStatus.PENDING.value
            assert (
                drv_detail.json()["vehicles"][0]["verification_status"]
                == VehicleVerificationStatus.PENDING.value
            )

            # Verify AdminAuditLog entries
            async with async_session_factory() as session:
                logs = (
                    (
                        await session.execute(
                            select(AdminAuditLog)
                            .where(
                                AdminAuditLog.target_type == AdminAuditTargetType.KYC_DOCUMENT,
                                AdminAuditLog.target_driver_profile_id == uuid.UUID(driver_id),
                            )
                            .order_by(AdminAuditLog.created_at.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                assert len(logs) == 2
                assert logs[0].action == AdminAuditAction.KYC_DOCUMENT_REJECTED
                assert logs[0].target_user_id == uuid.UUID(d_user_id)
                assert logs[0].audit_metadata["kyc_document_id"] == dl_v2_id
                assert logs[1].audit_metadata["kyc_document_id"] == rc_v1_id
    finally:
        await _cleanup_users([driver_email, admin_email])


@pytest.mark.asyncio
async def test_admin_cannot_self_review_own_kyc_document(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    dual_email = _email("dual_admin_driver")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Create as driver, create profile + upload document, then promote user to ADMIN
            d_headers, dual_user_id = await _register_and_login(
                client, email=dual_email, role="driver"
            )
            driver_id, _ = await _create_driver_and_vehicle(client, d_headers)
            dl_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=d_headers,
                data={"category": "driving_license"},
                files={"file": ("self_dl.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert dl_resp.status_code == 201
            doc_id = dl_resp.json()["id"]

            async with async_session_factory() as session:
                async with session.begin():
                    user = (
                        await session.execute(
                            select(User).where(User.id == uuid.UUID(dual_user_id))
                        )
                    ).scalar_one()
                    user.role = UserRole.ADMIN

            login = await client.post(
                "/api/v1/auth/login",
                json={"email": dual_email, "password": "Secret123!"},
            )
            assert login.status_code == 200
            a_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

            # Self-approve and self-reject must both be 403 Forbidden
            self_app = await client.post(
                f"/api/v1/admin/documents/{doc_id}/approve", headers=a_headers
            )
            assert self_app.status_code == 403

            self_rej = await client.post(
                f"/api/v1/admin/documents/{doc_id}/reject",
                headers=a_headers,
                json={"reason": "Self-review should be blocked"},
            )
            assert self_rej.status_code == 403

            # Verify status unchanged & zero audit logs created
            async with async_session_factory() as session:
                doc = (
                    await session.execute(
                        select(KycDocument).where(KycDocument.id == uuid.UUID(doc_id))
                    )
                ).scalar_one()
                assert doc.status == KycDocumentStatus.PENDING_REVIEW
                logs = (
                    (
                        await session.execute(
                            select(AdminAuditLog).where(
                                AdminAuditLog.target_driver_profile_id == uuid.UUID(driver_id)
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                assert logs == []
    finally:
        await _cleanup_users([dual_email])
