"""
RideFlow — M15.1 Admin Passenger Governance Tests

Covers:
- API-006: GET /api/v1/admin/passengers and GET /api/v1/admin/passengers/{user_id}
- API-007: POST /api/v1/admin/passengers/{user_id}/suspend and /activate
- RBAC, passenger-only enforcement, privacy (no password/emergency/pickup PII),
  token_version JWT invalidation, refresh-token revocation, active-ride 409,
  audit-log atomicity/rollback, and concurrent mutations.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.core.security import create_access_token
from app.database.session import async_session_factory
from app.main import app
from app.modules.admin.models import AdminAuditAction, AdminAuditLog, AdminAuditTargetType
from app.modules.admin.repository import AdminRepository
from app.modules.auth.models import RefreshToken
from app.modules.rides.models import RideRequest, RideRequestStatus, RideType, make_wgs84_point
from app.modules.users.models import PassengerProfile, User, UserRole


async def _register_and_login(
    client: AsyncClient,
    *,
    email: str,
    password: str = "StrongPass123!",
    role: str = "passenger",
) -> tuple[uuid.UUID, str, str]:
    reg = await client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": password, "role": role},
    )
    assert reg.status_code == 201, reg.text
    user_id = uuid.UUID(reg.json()["id"])

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    body = login.json()
    return user_id, body["access_token"], body["refresh_token"]


async def _create_admin_and_token() -> tuple[uuid.UUID, dict[str, str]]:
    admin_id = uuid.uuid4()
    async with async_session_factory() as session:
        async with session.begin():
            admin = User(
                id=admin_id,
                email=f"m15-admin-{uuid.uuid4().hex[:8]}@example.com",
                hashed_password="argon2id$dummy$hash$for$test",
                role=UserRole.ADMIN,
                is_active=True,
                token_version=1,
            )
            session.add(admin)
    token = create_access_token(
        user_id=admin_id,
        role=UserRole.ADMIN.value,
        token_version=1,
    )
    return admin_id, {"Authorization": f"Bearer {token}"}


async def _cleanup_users(user_ids: list[uuid.UUID]) -> None:
    if not user_ids:
        return
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(
                delete(AdminAuditLog).where(
                    (AdminAuditLog.admin_user_id.in_(user_ids))
                    | (AdminAuditLog.target_user_id.in_(user_ids))
                )
            )
            await session.execute(
                delete(RideRequest).where(RideRequest.passenger_id.in_(user_ids))
            )
            await session.execute(
                delete(RefreshToken).where(RefreshToken.user_id.in_(user_ids))
            )
            await session.execute(
                delete(PassengerProfile).where(PassengerProfile.user_id.in_(user_ids))
            )
            await session.execute(delete(User).where(User.id.in_(user_ids)))


@pytest.mark.asyncio
async def test_m15_1_admin_passenger_rbac_directory_filters_and_privacy() -> None:
    created_users: list[uuid.UUID] = []
    try:
        admin_id, admin_headers = await _create_admin_and_token()
        created_users.append(admin_id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            pax1_id, pax1_tok, _ = await _register_and_login(
                client, email=f"m15-pax1-{uuid.uuid4().hex[:8]}@example.com"
            )
            pax2_id, _, _ = await _register_and_login(
                client, email=f"m15-pax2-{uuid.uuid4().hex[:8]}@example.com"
            )
            drv_id, drv_tok, _ = await _register_and_login(
                client,
                email=f"m15-drv-{uuid.uuid4().hex[:8]}@example.com",
                role="driver",
            )
            created_users.extend([pax1_id, pax2_id, drv_id])

            # Create profile with emergency contact & pickup notes on pax1 (must NOT leak to Admin)
            prof_res = await client.put(
                "/api/v1/users/me/passenger-profile",
                headers={"Authorization": f"Bearer {pax1_tok}"},
                json={
                    "full_name": "Aarav Sharma",
                    "phone_number": f"+9198{uuid.uuid4().int % 100000000:08d}",
                    "emergency_contact_name": "Secret Emergency",
                    "emergency_contact_phone": "+919999999999",
                    "default_pickup_notes": "Secret Gate Code 1234",
                },
            )
            assert prof_res.status_code in (200, 201), prof_res.text

            # RBAC: unauthenticated -> 401, passenger -> 403, driver -> 403
            r_unauth = await client.get("/api/v1/admin/passengers")
            assert r_unauth.status_code == 401
            r_pax = await client.get(
                "/api/v1/admin/passengers",
                headers={"Authorization": f"Bearer {pax1_tok}"},
            )
            assert r_pax.status_code == 403
            r_drv = await client.get(
                "/api/v1/admin/passengers",
                headers={"Authorization": f"Bearer {drv_tok}"},
            )
            assert r_drv.status_code == 403

            # Pagination bounds -> 422
            assert (
                await client.get(
                    "/api/v1/admin/passengers?limit=101", headers=admin_headers
                )
            ).status_code == 422
            assert (
                await client.get(
                    "/api/v1/admin/passengers?offset=-1", headers=admin_headers
                )
            ).status_code == 422

            # Search by profile name + has_profile=true
            r_search = await client.get(
                "/api/v1/admin/passengers?q=Aarav%20Sharma&has_profile=true",
                headers=admin_headers,
            )
            assert r_search.status_code == 200, r_search.text
            body = r_search.json()
            assert body["total"] >= 1
            ids = [row["user_id"] for row in body["items"]]
            assert str(pax1_id) in ids
            assert str(pax2_id) not in ids
            assert str(drv_id) not in ids

            # Detail endpoint + privacy check
            r_det = await client.get(
                f"/api/v1/admin/passengers/{pax1_id}", headers=admin_headers
            )
            assert r_det.status_code == 200
            det = r_det.json()
            assert det["user_id"] == str(pax1_id)
            assert det["has_profile"] is True
            assert det["profile_full_name"] == "Aarav Sharma"
            assert "hashed_password" not in det
            assert "emergency_contact_name" not in det
            assert "emergency_contact_phone" not in det
            assert "default_pickup_notes" not in det

            # Non-passenger user -> 404 on GET, 409 on suspend
            assert (
                await client.get(
                    f"/api/v1/admin/passengers/{drv_id}", headers=admin_headers
                )
            ).status_code == 404
            assert (
                await client.post(
                    f"/api/v1/admin/passengers/{drv_id}/suspend",
                    headers=admin_headers,
                    json={"reason": "Invalid target role check"},
                )
            ).status_code == 409
            assert (
                await client.post(
                    f"/api/v1/admin/passengers/{admin_id}/suspend",
                    headers=admin_headers,
                    json={"reason": "Self suspension check"},
                )
            ).status_code == 403
    finally:
        await _cleanup_users(created_users)


@pytest.mark.asyncio
async def test_m15_1_suspend_activate_revocation_concurrency_and_rollback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_users: list[uuid.UUID] = []
    try:
        admin_id, admin_headers = await _create_admin_and_token()
        created_users.append(admin_id)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            pax_id, pax_access, pax_refresh = await _register_and_login(
                client, email=f"m15-sus-{uuid.uuid4().hex[:8]}@example.com"
            )
            created_users.append(pax_id)

            # 1. Active ride blocks suspension with 409 and does NOT cancel ride
            async with async_session_factory() as session:
                async with session.begin():
                    ride = RideRequest(
                        passenger_id=pax_id,
                        pickup_latitude=12.9716,
                        pickup_longitude=77.5946,
                        pickup_location=make_wgs84_point(77.5946, 12.9716),
                        dropoff_latitude=13.1986,
                        dropoff_longitude=77.7066,
                        dropoff_location=make_wgs84_point(77.7066, 13.1986),
                        pickup_address="MG Road",
                        dropoff_address="Airport",
                        ride_type=RideType.STANDARD,
                        status=RideRequestStatus.REQUESTED,
                        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                    )
                    session.add(ride)
                    await session.flush()
                    ride_id = ride.id

            r_active_block = await client.post(
                f"/api/v1/admin/passengers/{pax_id}/suspend",
                headers=admin_headers,
                json={"reason": "Should fail while ride active"},
            )
            assert r_active_block.status_code == 409

            async with async_session_factory() as session:
                async with session.begin():
                    r_row = await session.get(RideRequest, ride_id)
                    assert r_row is not None
                    assert r_row.status == RideRequestStatus.REQUESTED
                    r_row.status = RideRequestStatus.CANCELLED
                    r_row.cancelled_at = datetime.now(timezone.utc)

            # 2. Audit failure rolls back is_active, token_version, and refresh revocation
            async def _boom(*_args, **_kwargs):
                raise RuntimeError("Simulated audit log failure")

            monkeypatch.setattr(AdminRepository, "create_audit_log", _boom)
            with pytest.raises(RuntimeError, match="Simulated audit log failure"):
                await client.post(
                    f"/api/v1/admin/passengers/{pax_id}/suspend",
                    headers=admin_headers,
                    json={"reason": "Rollback verification test"},
                )
            monkeypatch.undo()

            async with async_session_factory() as session:
                u_check = await session.get(User, pax_id)
                assert u_check is not None
                assert u_check.is_active is True
                assert u_check.token_version == 1

            # 3. Concurrent suspend calls serialize -> exactly one 200 and one 409
            r1, r2 = await asyncio.gather(
                client.post(
                    f"/api/v1/admin/passengers/{pax_id}/suspend",
                    headers=admin_headers,
                    json={"reason": "Policy violation suspension"},
                ),
                client.post(
                    f"/api/v1/admin/passengers/{pax_id}/suspend",
                    headers=admin_headers,
                    json={"reason": "Duplicate concurrent suspension"},
                ),
            )
            assert sorted([r1.status_code, r2.status_code]) == [200, 409]

            # Existing JWT is invalidated immediately and refresh token is revoked
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {pax_access}"},
                )
            ).status_code in (401, 403)
            assert (
                await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": pax_refresh},
                )
            ).status_code in (401, 403)

            # 4. Activate restores account without resetting token_version
            r_act = await client.post(
                f"/api/v1/admin/passengers/{pax_id}/activate",
                headers=admin_headers,
                json={"reason": "Appeal approved by operations"},
            )
            assert r_act.status_code == 200
            assert r_act.json()["is_active"] is True

            # Pre-suspension JWT MUST STILL FAIL (token_version stays 2)
            assert (
                await client.get(
                    "/api/v1/users/me",
                    headers={"Authorization": f"Bearer {pax_access}"},
                )
            ).status_code == 401

            # Fresh login succeeds
            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": r_act.json()["email"], "password": "StrongPass123!"},
            )
            assert r_login.status_code == 200

            # Verify both audit records exist
            async with async_session_factory() as session:
                logs = (
                    (
                        await session.execute(
                            select(AdminAuditLog)
                            .where(AdminAuditLog.target_user_id == pax_id)
                            .order_by(AdminAuditLog.created_at.asc())
                        )
                    )
                    .scalars()
                    .all()
                )
                assert [log.target_type for log in logs] == [
                    AdminAuditTargetType.PASSENGER_USER,
                    AdminAuditTargetType.PASSENGER_USER,
                ]
                assert [log.action for log in logs] == [
                    AdminAuditAction.PASSENGER_SUSPENDED,
                    AdminAuditAction.PASSENGER_ACTIVATED,
                ]
    finally:
        await _cleanup_users(created_users)
