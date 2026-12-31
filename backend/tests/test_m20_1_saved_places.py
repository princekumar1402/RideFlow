"""
RideFlow — Milestone 20.1: Passenger Saved Places Backend Tests (API-009)
"""

from __future__ import annotations

import asyncio
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete

from app.core.security import create_access_token, hash_password
from app.database.session import async_session_factory
from app.main import app
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@example.com"


async def _cleanup_users(emails: list[str]) -> None:
    normalized = [e.strip().lower() for e in emails]
    async with async_session_factory() as session:
        async with session.begin():
            await session.execute(delete(User).where(User.email.in_(normalized)))


async def _create_user_with_token(email: str, role: UserRole) -> tuple[User, str]:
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


@pytest.mark.asyncio
async def test_saved_places_crud_pagination_filtering_and_cross_user_isolation() -> None:
    pax1_email = _email("m20_1_p1")
    pax2_email = _email("m20_1_p2")
    drv_email = _email("m20_1_drv")
    adm_email = _email("m20_1_adm")

    try:
        pax1, pax1_tok = await _create_user_with_token(pax1_email, UserRole.PASSENGER)
        _, pax2_tok = await _create_user_with_token(pax2_email, UserRole.PASSENGER)
        _, drv_tok = await _create_user_with_token(drv_email, UserRole.DRIVER)
        _, adm_tok = await _create_user_with_token(adm_email, UserRole.ADMIN)

        p1_headers = {"Authorization": f"Bearer {pax1_tok}"}
        p2_headers = {"Authorization": f"Bearer {pax2_tok}"}
        drv_headers = {"Authorization": f"Bearer {drv_tok}"}
        adm_headers = {"Authorization": f"Bearer {adm_tok}"}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1. Auth & RBAC checks
            assert (await client.get("/api/v1/users/me/saved-places")).status_code == 401
            assert (
                await client.get("/api/v1/users/me/saved-places", headers=drv_headers)
            ).status_code == 403
            assert (
                await client.get("/api/v1/users/me/saved-places", headers=adm_headers)
            ).status_code == 403

            # 2. Create Home, Work, and Custom places
            r_home = await client.post(
                "/api/v1/users/me/saved-places",
                headers=p1_headers,
                json={
                    "place_type": "home",
                    "label": "  Home  ",
                    "address": "  100ft Rd, Indiranagar, Bengaluru  ",
                    "landmark": "  Near Metro  ",
                    "latitude": 12.9784,
                    "longitude": 77.6408,
                },
            )
            assert r_home.status_code == 201
            home_data = r_home.json()
            assert home_data["user_id"] == str(pax1.id)
            assert home_data["label"] == "Home"
            assert home_data["address"] == "100ft Rd, Indiranagar, Bengaluru"
            assert home_data["landmark"] == "Near Metro"
            home_id = home_data["id"]

            r_work = await client.post(
                "/api/v1/users/me/saved-places",
                headers=p1_headers,
                json={
                    "place_type": "work",
                    "label": "Office",
                    "address": "ITPL Main Rd, Whitefield, Bengaluru",
                    "latitude": 12.985,
                    "longitude": 77.7366,
                },
            )
            assert r_work.status_code == 201

            r_custom = await client.post(
                "/api/v1/users/me/saved-places",
                headers=p1_headers,
                json={
                    "place_type": "custom",
                    "label": "Gym",
                    "address": "Koramangala 4th Block, Bengaluru",
                    "latitude": 12.9352,
                    "longitude": 77.6245,
                },
            )
            assert r_custom.status_code == 201

            # 3. List with pagination and place_type filter
            r_list = await client.get(
                "/api/v1/users/me/saved-places",
                params={"limit": 2, "offset": 0},
                headers=p1_headers,
            )
            assert r_list.status_code == 200
            list_body = r_list.json()
            assert list_body["total"] == 3
            assert list_body["limit"] == 2
            assert list_body["offset"] == 0
            assert len(list_body["items"]) == 2

            r_filter = await client.get(
                "/api/v1/users/me/saved-places",
                params={"place_type": "work"},
                headers=p1_headers,
            )
            assert r_filter.status_code == 200
            assert r_filter.json()["total"] == 1
            assert r_filter.json()["items"][0]["label"] == "Office"

            # 4. Retrieve & Cross-user isolation (404 for pax2)
            assert (
                await client.get(f"/api/v1/users/me/saved-places/{home_id}", headers=p1_headers)
            ).status_code == 200
            assert (
                await client.get(f"/api/v1/users/me/saved-places/{home_id}", headers=p2_headers)
            ).status_code == 404
            assert (
                await client.patch(
                    f"/api/v1/users/me/saved-places/{home_id}",
                    headers=p2_headers,
                    json={"label": "Hacked"},
                )
            ).status_code == 404
            assert (
                await client.delete(
                    f"/api/v1/users/me/saved-places/{home_id}", headers=p2_headers
                )
            ).status_code == 404

            # Passenger 2 CAN still create their own "Home"
            r_p2_home = await client.post(
                "/api/v1/users/me/saved-places",
                headers=p2_headers,
                json={
                    "place_type": "home",
                    "label": "Home",
                    "address": "MG Road, Bengaluru",
                    "latitude": 12.9756,
                    "longitude": 77.6066,
                },
            )
            assert r_p2_home.status_code == 201

            # 5. Update (PATCH) and clear optional landmark
            r_patch = await client.patch(
                f"/api/v1/users/me/saved-places/{home_id}",
                headers=p1_headers,
                json={"label": "My Home", "landmark": None},
            )
            assert r_patch.status_code == 200
            assert r_patch.json()["label"] == "My Home"
            assert r_patch.json()["landmark"] is None

            # 6. Delete (204) and subsequent 404
            r_del = await client.delete(
                f"/api/v1/users/me/saved-places/{home_id}", headers=p1_headers
            )
            assert r_del.status_code == 204
            assert (
                await client.get(f"/api/v1/users/me/saved-places/{home_id}", headers=p1_headers)
            ).status_code == 404
    finally:
        await _cleanup_users([pax1_email, pax2_email, drv_email, adm_email])


@pytest.mark.asyncio
async def test_saved_places_validation_uniqueness_and_concurrent_limit() -> None:
    pax_email = _email("m20_1_limits")
    try:
        _, tok = await _create_user_with_token(pax_email, UserRole.PASSENGER)
        headers = {"Authorization": f"Bearer {tok}"}

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1. Invalid inputs rejected with 422
            invalid_payloads = [
                {
                    "place_type": "custom",
                    "label": "   ",
                    "address": "Valid Street Address",
                    "latitude": 12.9,
                    "longitude": 77.6,
                },
                {
                    "place_type": "custom",
                    "label": "x" * 61,
                    "address": "Valid Street Address",
                    "latitude": 12.9,
                    "longitude": 77.6,
                },
                {
                    "place_type": "custom",
                    "label": "Bad Addr",
                    "address": "ab",
                    "latitude": 12.9,
                    "longitude": 77.6,
                },
                {
                    "place_type": "custom",
                    "label": "Bool Lat",
                    "address": "Valid Street Address",
                    "latitude": True,
                    "longitude": 77.6,
                },
                {
                    "place_type": "custom",
                    "label": "Out of Bounds",
                    "address": "Valid Street Address",
                    "latitude": 91.0,
                    "longitude": 77.6,
                },
                {
                    "place_type": "custom",
                    "label": "Out of Bounds Lng",
                    "address": "Valid Street Address",
                    "latitude": 12.9,
                    "longitude": -181.0,
                },
            ]
            for bad in invalid_payloads:
                res = await client.post(
                    "/api/v1/users/me/saved-places", headers=headers, json=bad
                )
                assert res.status_code == 422

            # 2. Duplicate label (case-insensitive) and Home/Work singleton conflicts (409)
            r_home = await client.post(
                "/api/v1/users/me/saved-places",
                headers=headers,
                json={
                    "place_type": "home",
                    "label": "Home",
                    "address": "Indiranagar, Bengaluru",
                    "latitude": 12.9784,
                    "longitude": 77.6408,
                },
            )
            assert r_home.status_code == 201

            r_dup_label = await client.post(
                "/api/v1/users/me/saved-places",
                headers=headers,
                json={
                    "place_type": "custom",
                    "label": "HOME",
                    "address": "Another Address",
                    "latitude": 12.97,
                    "longitude": 77.64,
                },
            )
            assert r_dup_label.status_code == 409

            r_dup_home = await client.post(
                "/api/v1/users/me/saved-places",
                headers=headers,
                json={
                    "place_type": "home",
                    "label": "Second Home",
                    "address": "Another Address",
                    "latitude": 12.97,
                    "longitude": 77.64,
                },
            )
            assert r_dup_home.status_code == 409

            # Empty PATCH rejected
            home_id = r_home.json()["id"]
            assert (
                await client.patch(
                    f"/api/v1/users/me/saved-places/{home_id}",
                    headers=headers,
                    json={},
                )
            ).status_code == 422

            # PATCH unknown field & null required fields rejected (422)
            assert (
                await client.patch(
                    f"/api/v1/users/me/saved-places/{home_id}",
                    headers=headers,
                    json={"unknown_field": "nope"},
                )
            ).status_code == 422
            for null_payload in (
                {"place_type": None},
                {"label": None},
                {"address": None},
                {"latitude": None},
                {"longitude": None},
            ):
                assert (
                    await client.patch(
                        f"/api/v1/users/me/saved-places/{home_id}",
                        headers=headers,
                        json=null_payload,
                    )
                ).status_code == 422

            # PATCH duplicate label and duplicate Home/Work conflicts (409)
            r_work = await client.post(
                "/api/v1/users/me/saved-places",
                headers=headers,
                json={
                    "place_type": "work",
                    "label": "Work",
                    "address": "ITPL Main Rd, Bengaluru",
                    "latitude": 12.985,
                    "longitude": 77.7366,
                },
            )
            assert r_work.status_code == 201
            assert (
                await client.patch(
                    f"/api/v1/users/me/saved-places/{home_id}",
                    headers=headers,
                    json={"label": "work"},
                )
            ).status_code == 409
            assert (
                await client.patch(
                    f"/api/v1/users/me/saved-places/{home_id}",
                    headers=headers,
                    json={"place_type": "work"},
                )
            ).status_code == 409

            # DELETE unknown UUID returns 404
            assert (
                await client.delete(
                    f"/api/v1/users/me/saved-places/{uuid.uuid4()}",
                    headers=headers,
                )
            ).status_code == 404

            # 3. Fill up to 19 places (2 already exist + 17 more)
            for idx in range(17):
                r_add = await client.post(
                    "/api/v1/users/me/saved-places",
                    headers=headers,
                    json={
                        "place_type": "custom",
                        "label": f"Spot {idx}",
                        "address": f"Street {idx}, Bengaluru",
                        "latitude": 12.9 + idx * 0.001,
                        "longitude": 77.6,
                    },
                )
                assert r_add.status_code == 201

            # 4. Launch 3 concurrent POSTs at 19/20 -> only 1 succeeds (201), 2 fail (422)
            concurrent_res = await asyncio.gather(
                client.post(
                    "/api/v1/users/me/saved-places",
                    headers=headers,
                    json={
                        "place_type": "custom",
                        "label": "Race A",
                        "address": "Race Street A, Bengaluru",
                        "latitude": 12.95,
                        "longitude": 77.65,
                    },
                ),
                client.post(
                    "/api/v1/users/me/saved-places",
                    headers=headers,
                    json={
                        "place_type": "custom",
                        "label": "Race B",
                        "address": "Race Street B, Bengaluru",
                        "latitude": 12.96,
                        "longitude": 77.66,
                    },
                ),
                client.post(
                    "/api/v1/users/me/saved-places",
                    headers=headers,
                    json={
                        "place_type": "custom",
                        "label": "Race C",
                        "address": "Race Street C, Bengaluru",
                        "latitude": 12.97,
                        "longitude": 77.67,
                    },
                ),
            )
            statuses = sorted(r.status_code for r in concurrent_res)
            assert statuses == [201, 422, 422]
    finally:
        await _cleanup_users([pax_email])
