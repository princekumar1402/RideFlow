"""
RideFlow — Milestone 16.2 Tests: Driver & Vehicle KYC Document Upload, Versioning,
Private Storage, Validation, IDOR Isolation, and Streaming Download.

Uses isolated `rideflow_test` (`APP_ENV=testing`) and per-test `tmp_path` private
storage directory. Every test creates unique `@rideflow.example.com` users and
deletes them in `finally` (cascading to driver_profiles, vehicles, kyc_documents).
"""

import hashlib
from pathlib import Path
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.redis import get_redis_client
from app.database.session import async_session_factory
from app.main import app
from app.modules.documents.models import KycDocument, KycDocumentStatus, KycOwnerType
from app.modules.documents.service import KycDocumentService
from app.modules.users.models import User
from app.modules.vehicles.models import VehicleType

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
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "Secret123!",
    role: str = "driver",
) -> dict[str, str]:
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
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def _create_driver_profile(client: AsyncClient, headers: dict[str, str]) -> str:
    resp = await client.post(
        "/api/v1/drivers/me/profile",
        headers=headers,
        json={
            "full_name": "KYC Test Driver",
            "phone_number": _phone(),
            "license_number": f"DL-{uuid.uuid4().hex[:8].upper()}",
            "license_state": "CA",
            "license_country": "US",
            "license_expiry_date": "2030-12-31",
            "city": "San Francisco",
            "service_area": "Downtown",
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


async def _create_vehicle(client: AsyncClient, headers: dict[str, str]) -> str:
    resp = await client.post(
        "/api/v1/drivers/me/vehicles",
        headers=headers,
        json={
            "vehicle_type": VehicleType.SEDAN.value,
            "make": "Toyota",
            "model": "Camry",
            "year": 2023,
            "color": "Silver",
            "registration_number": _plate(),
            "vin": _vin(),
            "seating_capacity": 4,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


@pytest.mark.asyncio
async def test_kyc_documents_rbac_guards(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    passenger_email = _email("passenger")
    driver_email = _email("driver_noprofile")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthenticated -> 401
            unauth = await client.get("/api/v1/drivers/me/documents")
            assert unauth.status_code == 401

            # Passenger -> 403
            p_headers = await _register_and_login(client, email=passenger_email, role="passenger")
            p_list = await client.get("/api/v1/drivers/me/documents", headers=p_headers)
            assert p_list.status_code == 403

            p_upload = await client.post(
                "/api/v1/drivers/me/documents",
                headers=p_headers,
                data={"category": "driving_license"},
                files={"file": ("license.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert p_upload.status_code == 403

            # Driver without profile -> 404
            d_headers = await _register_and_login(client, email=driver_email, role="driver")
            d_list = await client.get("/api/v1/drivers/me/documents", headers=d_headers)
            assert d_list.status_code == 404
    finally:
        await _cleanup_users([passenger_email, driver_email])


@pytest.mark.asyncio
async def test_driver_upload_validation_and_sanitization(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    driver_email = _email("driver_val")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = await _register_and_login(client, email=driver_email, role="driver")
            await _create_driver_profile(client, headers)

            # Disabled category -> 422
            disabled_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "identity_document"},
                files={"file": ("id.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert disabled_resp.status_code == 422

            # Wrong owner-scope category -> 422
            wrong_scope_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "registration_certificate"},
                files={"file": ("rc.pdf", PDF_BYTES, "application/pdf")},
            )
            assert wrong_scope_resp.status_code == 422

            # Empty file -> 422
            empty_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "driving_license"},
                files={"file": ("empty.pdf", b"", "application/pdf")},
            )
            assert empty_resp.status_code == 422

            # Magic-byte spoofing (HTML disguised as JPEG) -> 422
            spoof_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "driving_license"},
                files={"file": ("fake.jpg", b"<html><script>alert(1)</script></html>", "image/jpeg")},
            )
            assert spoof_resp.status_code == 422

            # Oversized upload (> 5 MB or configured limit) -> 413
            monkeypatch.setattr(settings, "KYC_MAX_FILE_SIZE_BYTES", 32)
            big_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "driving_license"},
                files={"file": ("big.pdf", PDF_BYTES + b"A" * 64, "application/pdf")},
            )
            assert big_resp.status_code == 413

            # Restore normal size limit and upload with path-traversal filename
            monkeypatch.setattr(settings, "KYC_MAX_FILE_SIZE_BYTES", 5 * 1024 * 1024)
            ok_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "driving_license", "expires_at": "2030-12-31"},
                files={"file": ("../../evil/..\\license.pdf", PDF_BYTES, "image/octet-stream")},
            )
            assert ok_resp.status_code == 201, ok_resp.text
            assert ok_resp.headers.get("cache-control") == "no-store"
            body = ok_resp.json()
            assert "storage_key" not in body
            assert "storage_provider" not in body
            assert body["owner_type"] == KycOwnerType.DRIVER.value
            assert body["document_category"] == "driving_license"
            assert body["version"] == 1
            assert body["is_current"] is True
            assert body["status"] == KycDocumentStatus.PENDING_REVIEW.value
            assert body["content_type"] == "application/pdf"
            assert body["original_filename"] == "license.pdf"
            assert body["file_size_bytes"] == len(PDF_BYTES)
            assert body["sha256_checksum"] == hashlib.sha256(PDF_BYTES).hexdigest()
            assert body["expires_at"] == "2030-12-31"

            # Verify stored file exists on disk in tmp_path and matches raw bytes
            stored_files = [p for p in tmp_path.rglob("*") if p.is_file()]
            assert len(stored_files) == 1
            assert stored_files[0].read_bytes() == PDF_BYTES
    finally:
        await _cleanup_users([driver_email])


@pytest.mark.asyncio
async def test_driver_duplicate_conflict_replacement_versioning_and_download(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    driver_email = _email("driver_ver")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = await _register_and_login(client, email=driver_email, role="driver")
            await _create_driver_profile(client, headers)

            # First upload (JPEG)
            v1_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "driving_license"},
                files={"file": ("dl_front.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert v1_resp.status_code == 201, v1_resp.text
            v1_id = v1_resp.json()["id"]

            # Duplicate active upload -> 409 Conflict
            dup_resp = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "driving_license"},
                files={"file": ("dl_front_2.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert dup_resp.status_code == 409

            # Replace v1 with v2 (PNG)
            v2_resp = await client.post(
                f"/api/v1/drivers/me/documents/{v1_id}/replace",
                headers=headers,
                data={"expires_at": "2031-06-30"},
                files={"file": ("dl_v2.png", PNG_BYTES, "image/png")},
            )
            assert v2_resp.status_code == 201, v2_resp.text
            v2_data = v2_resp.json()
            assert v2_data["version"] == 2
            assert v2_data["is_current"] is True
            assert v2_data["replaces_document_id"] == v1_id
            assert v2_data["content_type"] == "image/png"
            assert v2_data["status"] == KycDocumentStatus.PENDING_REVIEW.value

            # Replacing already-superseded v1 -> 409 Conflict
            stale_replace = await client.post(
                f"/api/v1/drivers/me/documents/{v1_id}/replace",
                headers=headers,
                files={"file": ("dl_v3.png", PNG_BYTES, "image/png")},
            )
            assert stale_replace.status_code == 409

            # List current only
            list_curr = await client.get("/api/v1/drivers/me/documents", headers=headers)
            assert list_curr.status_code == 200
            assert list_curr.json()["total"] == 1
            assert list_curr.json()["items"][0]["id"] == v2_data["id"]

            # List with history
            list_hist = await client.get(
                "/api/v1/drivers/me/documents?include_history=true",
                headers=headers,
            )
            assert list_hist.status_code == 200
            hist_items = list_hist.json()["items"]
            assert list_hist.json()["total"] == 2
            assert hist_items[0]["version"] == 2
            assert hist_items[1]["version"] == 1
            assert hist_items[1]["is_current"] is False
            assert hist_items[1]["status"] == KycDocumentStatus.SUPERSEDED.value

            # Authorized download of v2
            dl_resp = await client.get(
                f"/api/v1/drivers/me/documents/{v2_data['id']}/download",
                headers=headers,
            )
            assert dl_resp.status_code == 200
            assert dl_resp.content == PNG_BYTES
            assert dl_resp.headers["content-type"].startswith("image/png")
            assert dl_resp.headers.get("x-content-type-options") == "nosniff"
            assert dl_resp.headers.get("cache-control") == "no-store"
            assert 'filename="dl_v2.png"' in dl_resp.headers.get("content-disposition", "")
    finally:
        await _cleanup_users([driver_email])


@pytest.mark.asyncio
async def test_vehicle_documents_and_idor_isolation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    driver_a_email = _email("driver_a")
    driver_b_email = _email("driver_b")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers_a = await _register_and_login(client, email=driver_a_email, role="driver")
            driver_a_id = await _create_driver_profile(client, headers_a)
            vehicle_a_id = await _create_vehicle(client, headers_a)

            headers_b = await _register_and_login(client, email=driver_b_email, role="driver")
            driver_b_id = await _create_driver_profile(client, headers_b)

            # Driver A uploads RC for Vehicle A
            rc_v1 = await client.post(
                f"/api/v1/drivers/me/vehicles/{vehicle_a_id}/documents",
                headers=headers_a,
                data={"category": "registration_certificate"},
                files={"file": ("rc_a.pdf", PDF_BYTES, "application/pdf")},
            )
            assert rc_v1.status_code == 201, rc_v1.text
            rc_v1_id = rc_v1.json()["id"]
            assert rc_v1.json()["owner_type"] == KycOwnerType.VEHICLE.value
            assert rc_v1.json()["vehicle_id"] == vehicle_a_id

            # Driver A lists Vehicle A documents
            list_a = await client.get(
                f"/api/v1/drivers/me/vehicles/{vehicle_a_id}/documents",
                headers=headers_a,
            )
            assert list_a.status_code == 200
            assert list_a.json()["total"] == 1

            # Driver A replaces Vehicle A RC
            rc_v2 = await client.post(
                f"/api/v1/drivers/me/vehicles/{vehicle_a_id}/documents/{rc_v1_id}/replace",
                headers=headers_a,
                files={"file": ("rc_a_v2.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert rc_v2.status_code == 201, rc_v2.text
            rc_v2_id = rc_v2.json()["id"]
            assert rc_v2.json()["version"] == 2

            # Driver B IDOR attempts -> all 404
            b_upload = await client.post(
                f"/api/v1/drivers/me/vehicles/{vehicle_a_id}/documents",
                headers=headers_b,
                data={"category": "registration_certificate"},
                files={"file": ("hijack.pdf", PDF_BYTES, "application/pdf")},
            )
            assert b_upload.status_code == 404

            b_list = await client.get(
                f"/api/v1/drivers/me/vehicles/{vehicle_a_id}/documents",
                headers=headers_b,
            )
            assert b_list.status_code == 404

            b_replace = await client.post(
                f"/api/v1/drivers/me/vehicles/{vehicle_a_id}/documents/{rc_v2_id}/replace",
                headers=headers_b,
                files={"file": ("hijack_replace.pdf", PDF_BYTES, "application/pdf")},
            )
            assert b_replace.status_code == 404

            b_download = await client.get(
                f"/api/v1/drivers/me/documents/{rc_v2_id}/download",
                headers=headers_b,
            )
            assert b_download.status_code == 404

            # DB composite FK guard prevents cross-driver vehicle document insertion
            async with async_session_factory() as session:
                bad_doc = KycDocument(
                    owner_type=KycOwnerType.VEHICLE,
                    driver_profile_id=uuid.UUID(driver_b_id),
                    vehicle_id=uuid.UUID(vehicle_a_id),
                    document_category="registration_certificate",
                    version=1,
                    is_current=True,
                    storage_provider="local",
                    storage_key=f"kyc/vehicle/{vehicle_a_id}/registration_certificate/{uuid.uuid4().hex}.pdf",
                    original_filename="bad.pdf",
                    content_type="application/pdf",
                    file_size_bytes=len(PDF_BYTES),
                    sha256_checksum=hashlib.sha256(PDF_BYTES).hexdigest(),
                    status=KycDocumentStatus.PENDING_REVIEW,
                )
                session.add(bad_doc)
                with pytest.raises(IntegrityError):
                    await session.flush()
                await session.rollback()
            assert driver_a_id != driver_b_id
    finally:
        await _cleanup_users([driver_a_email, driver_b_email])


@pytest.mark.asyncio
async def test_storage_cleanup_on_db_failure_and_rate_limit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(settings, "KYC_LOCAL_STORAGE_DIR", str(tmp_path))
    driver_email = _email("driver_cleanup")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            headers = await _register_and_login(client, email=driver_email, role="driver")
            await _create_driver_profile(client, headers)

            # Simulate DB create failure after put_object -> orphan file must be deleted
            async def _boom(*args, **kwargs):
                raise RuntimeError("simulated DB failure")

            with monkeypatch.context() as m:
                m.setattr(
                    "app.modules.documents.repository.KycDocumentRepository.create_document",
                    _boom,
                )
                with pytest.raises(RuntimeError, match="simulated DB failure"):
                    await client.post(
                        "/api/v1/drivers/me/documents",
                        headers=headers,
                        data={"category": "driving_license"},
                        files={"file": ("dl.pdf", PDF_BYTES, "application/pdf")},
                    )
            leftover = [p for p in tmp_path.rglob("*") if p.is_file()]
            assert leftover == []

            # Verify DB has 0 rows for this driver
            async with async_session_factory() as session:
                rows = (await session.execute(select(KycDocument))).scalars().all()
                assert all(r.original_filename != "dl.pdf" for r in rows)

        # Verify upload rate limiter returns 429 when limit exceeded
        monkeypatch.setattr(settings, "RATE_LIMIT_ENABLED", True)
        monkeypatch.setattr(settings, "RATE_LIMIT_KYC_UPLOAD_LIMIT", 1)
        monkeypatch.setattr(settings, "RATE_LIMIT_KYC_UPLOAD_WINDOW_SECONDS", 60)
        redis = await get_redis_client()
        if redis is not None:
            keys = await redis.keys("ratelimit:kyc_upload:*")
            if keys:
                await redis.delete(*keys)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # First request hits rate limiter (allowed) and fails at validation (422)
            r1 = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "identity_document"},
                files={"file": ("id.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert r1.status_code == 422
            # Second request exceeds limit -> 429
            r2 = await client.post(
                "/api/v1/drivers/me/documents",
                headers=headers,
                data={"category": "identity_document"},
                files={"file": ("id.jpg", JPEG_BYTES, "image/jpeg")},
            )
            assert r2.status_code == 429
    finally:
        await _cleanup_users([driver_email])
