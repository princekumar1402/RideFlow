"""
RideFlow — Milestone 5 Phase 2 Tests: Driver Profiles, Onboarding & Availability

Covers:
1. DriverProfile draft creation, retrieval, partial PATCH updates, validation,
   uniqueness (phone + normalized license identity), RBAC, and cascade delete.
2. Application submission, incomplete/expired guards, rejected resubmission,
   and license compliance resets (vs. non-license edits).
3. Availability state & blockers, fail-closed Phase 2 vehicle gate (production
   dependency stays strict 409), test-only eligibility override in availability
   tests, ON_TRIP restrictions, concurrency serialization (`SELECT FOR UPDATE`),
   and deactivation forcing driver OFFLINE + revoking refresh tokens.

Isolation Strategy:
Every test generates unique `@rideflow.example.com` emails and deletes those
exact users in a `finally` block (cascading to `driver_profiles` and
`refresh_tokens`), leaving zero leftover test data in PostgreSQL.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
import uuid

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.database.session import async_session_factory
from app.main import app
from app.modules.auth.models import RefreshToken
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.router import get_vehicle_eligibility_checker
from app.modules.users.models import User, UserRole


class _EligibleVehicleTestStub:
    """Test-only stub used exclusively in availability-transition test cases."""

    async def has_eligible_vehicle(self, driver_id: uuid.UUID) -> bool:
        return True


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    # Deterministic-length valid E.164 number unique per call
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _future_date(days: int = 365) -> str:
    return (datetime.now(timezone.utc).date() + timedelta(days=days)).isoformat()


def _past_date(days: int = 10) -> date:
    return datetime.now(timezone.utc).date() - timedelta(days=days)


async def _cleanup(emails: list[str]) -> None:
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


def _auth_headers(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


async def _promote_user_role(email: str, role: UserRole) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            res = await session.execute(select(User).where(User.email == email))
            user = res.scalar_one()
            user.role = role


async def _update_driver_state_in_db(
    email: str,
    *,
    onboarding_status: DriverOnboardingStatus | None = None,
    approval_status: DriverApprovalStatus | None = None,
    availability_status: DriverAvailabilityStatus | None = None,
    rejection_reason: str | None = None,
    license_expiry_date: date | None = None,
    is_active: bool | None = None,
) -> DriverProfile:
    async with async_session_factory() as session:
        async with session.begin():
            res = await session.execute(select(User).where(User.email == email))
            user = res.scalar_one()
            if is_active is not None:
                user.is_active = is_active
            prof_res = await session.execute(
                select(DriverProfile).where(DriverProfile.user_id == user.id)
            )
            profile = prof_res.scalar_one()
            if onboarding_status is not None:
                profile.onboarding_status = onboarding_status
            if approval_status is not None:
                profile.approval_status = approval_status
            if availability_status is not None:
                profile.availability_status = availability_status
            if rejection_reason is not None:
                profile.rejection_reason = rejection_reason
            if license_expiry_date is not None:
                profile.license_expiry_date = license_expiry_date
            await session.flush()
            await session.refresh(profile)
            return profile


def _complete_profile_payload(
    *,
    phone: str | None = None,
    license_number: str | None = None,
    license_country: str = "US",
    license_state: str | None = "CA",
) -> dict:
    return {
        "full_name": "Alex Mercer",
        "phone_number": phone or _phone(),
        "license_number": license_number or f"DL-{uuid.uuid4().hex[:8].upper()}",
        "license_state": license_state,
        "license_country": license_country,
        "license_expiry_date": _future_date(400),
        "city": "San Francisco",
        "service_area": "Downtown & SoMa",
    }


# ---------------------------------------------------------------------------
# 1. Profile CRUD, Validation, Uniqueness, RBAC & Cascade Delete
# ---------------------------------------------------------------------------
class TestDriverProfileCRUDAndValidation:
    @pytest.mark.asyncio
    async def test_create_empty_draft_get_patch_and_clear_optional_fields(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("drv_draft")
                )
                emails.append(email)
                headers = _auth_headers(tokens)

                # GET before creating -> 404
                res_missing = await client.get(
                    "/api/v1/drivers/me/profile", headers=headers
                )
                assert res_missing.status_code == 404

                # Empty draft creation -> 201
                res_create = await client.post(
                    "/api/v1/drivers/me/profile", json={}, headers=headers
                )
                assert res_create.status_code == 201, res_create.text
                body = res_create.json()
                assert body["onboarding_status"] == "incomplete"
                assert body["approval_status"] == "pending"
                assert body["availability_status"] == "offline"
                assert body["full_name"] is None
                assert body["submitted_at"] is None
                assert body["rejection_reason"] is None

                # Duplicate POST -> 409
                res_dup = await client.post(
                    "/api/v1/drivers/me/profile", json={}, headers=headers
                )
                assert res_dup.status_code == 409

                # GET returns profile -> 200
                res_get = await client.get(
                    "/api/v1/drivers/me/profile", headers=headers
                )
                assert res_get.status_code == 200
                assert res_get.json()["id"] == body["id"]

                # Partial PATCH updates & normalizes fields while preserving omitted ones
                phone = _phone()
                lic_raw = f"  dl-{uuid.uuid4().hex[:6]}  "
                res_patch1 = await client.patch(
                    "/api/v1/drivers/me/profile",
                    json={
                        "full_name": "  Jane Doe  ",
                        "phone_number": phone,
                        "license_number": lic_raw,
                        "license_state": " ca ",
                        "license_country": "us",
                        "license_expiry_date": _future_date(300),
                        "city": "Austin",
                        "service_area": "North Loop",
                    },
                    headers=headers,
                )
                assert res_patch1.status_code == 200, res_patch1.text
                patched = res_patch1.json()
                assert patched["full_name"] == "Jane Doe"
                assert patched["phone_number"] == phone
                assert patched["license_number"] == lic_raw.strip().upper()
                assert patched["license_state"] == "CA"
                assert patched["license_country"] == "US"
                assert patched["city"] == "Austin"
                assert patched["service_area"] == "North Loop"

                # Clearing optional fields with None/blank preserves mandatory fields
                res_patch2 = await client.patch(
                    "/api/v1/drivers/me/profile",
                    json={"license_state": None, "service_area": "   "},
                    headers=headers,
                )
                assert res_patch2.status_code == 200, res_patch2.text
                cleared = res_patch2.json()
                assert cleared["license_state"] is None
                assert cleared["service_area"] is None
                assert cleared["full_name"] == "Jane Doe"
                assert cleared["phone_number"] == phone
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_validation_rejects_bad_inputs_nulls_and_extra_fields(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("drv_val")
                )
                emails.append(email)
                headers = _auth_headers(tokens)

                # Invalid create payloads
                bad_creates = [
                    {"full_name": "A"},
                    {"phone_number": "14155551234"},
                    {"license_country": "USA"},
                    {"license_number": "12"},
                    {"license_expiry_date": datetime.now(timezone.utc).date().isoformat()},
                    {"unexpected_field": "evil"},
                    {"approval_status": "approved"},
                ]
                for payload in bad_creates:
                    r = await client.post(
                        "/api/v1/drivers/me/profile", json=payload, headers=headers
                    )
                    assert r.status_code == 422, f"Expected 422 for {payload}, got {r.text}"

                # Create clean draft
                r_ok = await client.post(
                    "/api/v1/drivers/me/profile",
                    json=_complete_profile_payload(),
                    headers=headers,
                )
                assert r_ok.status_code == 201

                # Nulling mandatory fields on PATCH -> 422
                for mandatory in (
                    "full_name",
                    "phone_number",
                    "license_number",
                    "license_country",
                    "license_expiry_date",
                    "city",
                ):
                    r_null = await client.patch(
                        "/api/v1/drivers/me/profile",
                        json={mandatory: None},
                        headers=headers,
                    )
                    assert r_null.status_code == 422, f"{mandatory}=None should fail"
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_duplicate_phone_and_normalized_license_conflicts(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                t1, e1 = await _register_and_login(client, email=_email("drv_dup1"))
                t2, e2 = await _register_and_login(client, email=_email("drv_dup2"))
                emails.extend([e1, e2])

                shared_phone = _phone()
                shared_lic = f"LIC-{uuid.uuid4().hex[:6].upper()}"

                r1 = await client.post(
                    "/api/v1/drivers/me/profile",
                    json=_complete_profile_payload(
                        phone=shared_phone,
                        license_number=shared_lic,
                        license_country="US",
                        license_state="NY",
                    ),
                    headers=_auth_headers(t1),
                )
                assert r1.status_code == 201

                # Second driver with same phone -> 409
                r2_phone = await client.post(
                    "/api/v1/drivers/me/profile",
                    json={"phone_number": shared_phone},
                    headers=_auth_headers(t2),
                )
                assert r2_phone.status_code == 409

                # Second driver with case/whitespace variant of license -> 409
                r2_lic = await client.post(
                    "/api/v1/drivers/me/profile",
                    json={
                        "license_country": "us",
                        "license_state": "  ny ",
                        "license_number": f"  {shared_lic.lower()}  ",
                    },
                    headers=_auth_headers(t2),
                )
                assert r2_lic.status_code == 409

                # Creating empty draft for driver 2 and PATCHing duplicate license -> 409
                r2_draft = await client.post(
                    "/api/v1/drivers/me/profile", json={}, headers=_auth_headers(t2)
                )
                assert r2_draft.status_code == 201

                r2_patch = await client.patch(
                    "/api/v1/drivers/me/profile",
                    json={
                        "license_country": "us",
                        "license_state": "ny",
                        "license_number": shared_lic.lower(),
                    },
                    headers=_auth_headers(t2),
                )
                assert r2_patch.status_code == 409
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_rbac_enforcement_and_cascade_user_deletion(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                # Unauthenticated -> 401
                for method, path in (
                    ("POST", "/api/v1/drivers/me/profile"),
                    ("GET", "/api/v1/drivers/me/profile"),
                    ("PATCH", "/api/v1/drivers/me/profile"),
                    ("POST", "/api/v1/drivers/me/submit"),
                    ("GET", "/api/v1/drivers/me/availability"),
                    ("PATCH", "/api/v1/drivers/me/availability"),
                ):
                    r = await client.request(method, path)
                    assert r.status_code == 401

                # Passenger -> 403 on all driver routes
                p_tokens, p_email = await _register_and_login(
                    client, email=_email("pax_forbid"), role="passenger"
                )
                emails.append(p_email)
                for method, path, payload in (
                    ("POST", "/api/v1/drivers/me/profile", {}),
                    ("GET", "/api/v1/drivers/me/profile", None),
                    ("PATCH", "/api/v1/drivers/me/profile", {"city": "NYC"}),
                    ("POST", "/api/v1/drivers/me/submit", None),
                    ("GET", "/api/v1/drivers/me/availability", None),
                    ("PATCH", "/api/v1/drivers/me/availability", {"availability_status": "offline"}),
                ):
                    r = await client.request(
                        method, path, json=payload, headers=_auth_headers(p_tokens)
                    )
                    assert r.status_code == 403

                # Admin -> 403 on driver-only routes
                a_tokens, a_email = await _register_and_login(
                    client, email=_email("adm_forbid"), role="passenger"
                )
                emails.append(a_email)
                await _promote_user_role(a_email, UserRole.ADMIN)
                r_adm = await client.get(
                    "/api/v1/drivers/me/profile", headers=_auth_headers(a_tokens)
                )
                assert r_adm.status_code == 403

                # Driver creation + DB cascade delete verification
                d_tokens, d_email = await _register_and_login(
                    client, email=_email("drv_cascade"), role="driver"
                )
                emails.append(d_email)
                r_drv = await client.post(
                    "/api/v1/drivers/me/profile",
                    json=_complete_profile_payload(),
                    headers=_auth_headers(d_tokens),
                )
                assert r_drv.status_code == 201
                profile_id = uuid.UUID(r_drv.json()["id"])

                await _cleanup([d_email])
                emails.remove(d_email)

                async with async_session_factory() as session:
                    found = (
                        await session.execute(
                            select(DriverProfile).where(DriverProfile.id == profile_id)
                        )
                    ).scalar_one_or_none()
                    assert found is None
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 2. Application Submission, Resubmission & License Compliance Resets
# ---------------------------------------------------------------------------
class TestDriverSubmissionAndCompliance:
    @pytest.mark.asyncio
    async def test_submission_validation_and_resubmission_after_rejection(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("drv_sub")
                )
                emails.append(email)
                headers = _auth_headers(tokens)

                # Incomplete draft -> submit fails with 422
                r_draft = await client.post(
                    "/api/v1/drivers/me/profile",
                    json={"full_name": "Sam Driver"},
                    headers=headers,
                )
                assert r_draft.status_code == 201

                r_inc = await client.post("/api/v1/drivers/me/submit", headers=headers)
                assert r_inc.status_code == 422

                # Complete fields via PATCH
                complete = _complete_profile_payload()
                complete.pop("full_name")
                r_patch = await client.patch(
                    "/api/v1/drivers/me/profile", json=complete, headers=headers
                )
                assert r_patch.status_code == 200

                # Simulate expired license directly in DB -> submit returns 422
                await _update_driver_state_in_db(
                    email, license_expiry_date=_past_date(5)
                )
                r_exp = await client.post("/api/v1/drivers/me/submit", headers=headers)
                assert r_exp.status_code == 422

                # Fix expiry date via PATCH -> submit succeeds with 200
                r_fix = await client.patch(
                    "/api/v1/drivers/me/profile",
                    json={"license_expiry_date": _future_date(500)},
                    headers=headers,
                )
                assert r_fix.status_code == 200

                r_sub = await client.post("/api/v1/drivers/me/submit", headers=headers)
                assert r_sub.status_code == 200, r_sub.text
                sub_body = r_sub.json()
                assert sub_body["onboarding_status"] == "submitted"
                assert sub_body["approval_status"] == "pending"
                assert sub_body["availability_status"] == "offline"
                assert sub_body["submitted_at"] is not None
                assert sub_body["rejection_reason"] is None

                # Duplicate submission while submitted + pending -> 409
                r_dup_sub = await client.post(
                    "/api/v1/drivers/me/submit", headers=headers
                )
                assert r_dup_sub.status_code == 409

                # Suspended driver cannot submit -> 409
                await _update_driver_state_in_db(
                    email, approval_status=DriverApprovalStatus.SUSPENDED
                )
                r_susp = await client.post(
                    "/api/v1/drivers/me/submit", headers=headers
                )
                assert r_susp.status_code == 409

                # Approved driver cannot resubmit -> 409
                await _update_driver_state_in_db(
                    email,
                    approval_status=DriverApprovalStatus.APPROVED,
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                )
                r_app = await client.post(
                    "/api/v1/drivers/me/submit", headers=headers
                )
                assert r_app.status_code == 409

                # Rejected application can be patched and resubmitted -> clears rejection_reason
                await _update_driver_state_in_db(
                    email,
                    approval_status=DriverApprovalStatus.REJECTED,
                    onboarding_status=DriverOnboardingStatus.SUBMITTED,
                    rejection_reason="License photo blurry",
                )
                r_repatch = await client.patch(
                    "/api/v1/drivers/me/profile",
                    json={"license_number": f"NEW-{uuid.uuid4().hex[:6].upper()}"},
                    headers=headers,
                )
                assert r_repatch.status_code == 200

                r_resub = await client.post(
                    "/api/v1/drivers/me/submit", headers=headers
                )
                assert r_resub.status_code == 200, r_resub.text
                resub = r_resub.json()
                assert resub["approval_status"] == "pending"
                assert resub["onboarding_status"] == "submitted"
                assert resub["rejection_reason"] is None
                assert resub["submitted_at"] is not None
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_compliance_reset_on_license_change_vs_non_license_edit(self) -> None:
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("drv_comp")
                )
                emails.append(email)
                headers = _auth_headers(tokens)

                r_create = await client.post(
                    "/api/v1/drivers/me/profile",
                    json=_complete_profile_payload(),
                    headers=headers,
                )
                assert r_create.status_code == 201
                assert (
                    await client.post("/api/v1/drivers/me/submit", headers=headers)
                ).status_code == 200

                # Promote to approved + completed + online in DB
                await _update_driver_state_in_db(
                    email,
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    approval_status=DriverApprovalStatus.APPROVED,
                    availability_status=DriverAvailabilityStatus.ONLINE,
                )

                # Non-license edit preserves approved, completed, and online
                r_non_lic = await client.patch(
                    "/api/v1/drivers/me/profile",
                    json={"city": "Seattle", "service_area": "Capitol Hill"},
                    headers=headers,
                )
                assert r_non_lic.status_code == 200, r_non_lic.text
                non_lic = r_non_lic.json()
                assert non_lic["approval_status"] == "approved"
                assert non_lic["onboarding_status"] == "completed"
                assert non_lic["availability_status"] == "online"
                assert non_lic["city"] == "Seattle"

                # Changing license field triggers compliance reset & forces offline
                for field, value in (
                    ("license_number", f"RST-{uuid.uuid4().hex[:6].upper()}"),
                    ("license_expiry_date", _future_date(700)),
                    ("license_country", "CA"),
                    ("license_state", "ON"),
                ):
                    await _update_driver_state_in_db(
                        email,
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=DriverApprovalStatus.APPROVED,
                        availability_status=DriverAvailabilityStatus.ONLINE,
                    )
                    r_reset = await client.patch(
                        "/api/v1/drivers/me/profile",
                        json={field: value},
                        headers=headers,
                    )
                    assert r_reset.status_code == 200, r_reset.text
                    reset_body = r_reset.json()
                    assert reset_body["approval_status"] == "pending"
                    assert reset_body["onboarding_status"] == "submitted"
                    assert reset_body["availability_status"] == "offline"
                    assert reset_body["submitted_at"] is not None
        finally:
            await _cleanup(emails)


# ---------------------------------------------------------------------------
# 3. Operational Availability, Fail-Closed Vehicle Gate, Concurrency & Deactivation
# ---------------------------------------------------------------------------
class TestDriverAvailabilityAndDeactivation:
    @pytest.mark.asyncio
    async def test_phase2_production_fail_closed_vehicle_gate(self) -> None:
        """Production VehicleEligibilityChecker must always block going online in Phase 2."""
        emails: list[str] = []
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("drv_failclosed")
                )
                emails.append(email)
                headers = _auth_headers(tokens)

                assert (
                    await client.post(
                        "/api/v1/drivers/me/profile",
                        json=_complete_profile_payload(),
                        headers=headers,
                    )
                ).status_code == 201
                assert (
                    await client.post("/api/v1/drivers/me/submit", headers=headers)
                ).status_code == 200

                # Even when approved + completed + active + valid future license:
                await _update_driver_state_in_db(
                    email,
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    approval_status=DriverApprovalStatus.APPROVED,
                )

                r_avail = await client.get(
                    "/api/v1/drivers/me/availability", headers=headers
                )
                assert r_avail.status_code == 200
                avail_body = r_avail.json()
                assert avail_body["availability_status"] == "offline"
                assert avail_body["can_go_online"] is False
                assert any(
                    "vehicle" in blocker.lower() for blocker in avail_body["blockers"]
                )

                # Must fail closed with 409 when attempting to go online
                r_online = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=headers,
                )
                assert r_online.status_code == 409
                assert "vehicle" in r_online.json()["detail"].lower()
        finally:
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_availability_transitions_guards_and_concurrency(self) -> None:
        emails: list[str] = []
        app.dependency_overrides[get_vehicle_eligibility_checker] = (
            lambda: _EligibleVehicleTestStub()
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("drv_avail")
                )
                emails.append(email)
                headers = _auth_headers(tokens)

                assert (
                    await client.post(
                        "/api/v1/drivers/me/profile",
                        json=_complete_profile_payload(),
                        headers=headers,
                    )
                ).status_code == 201

                # Incomplete/pending blocked -> 409
                r_blocked_inc = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=headers,
                )
                assert r_blocked_inc.status_code == 409

                # Direct ON_TRIP transition forbidden -> 422
                r_ontrip_req = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "on_trip"},
                    headers=headers,
                )
                assert r_ontrip_req.status_code == 422

                # Blocked statuses (rejected, suspended, expired license)
                for bad_approval in (
                    DriverApprovalStatus.REJECTED,
                    DriverApprovalStatus.SUSPENDED,
                ):
                    await _update_driver_state_in_db(
                        email,
                        onboarding_status=DriverOnboardingStatus.COMPLETED,
                        approval_status=bad_approval,
                    )
                    r_bad = await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=headers,
                    )
                    assert r_bad.status_code == 409

                await _update_driver_state_in_db(
                    email,
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    approval_status=DriverApprovalStatus.APPROVED,
                    license_expiry_date=_past_date(1),
                )
                assert (
                    await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=headers,
                    )
                ).status_code == 409

                # Valid eligible driver can go ONLINE and back OFFLINE idempotently
                await _update_driver_state_in_db(
                    email,
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    approval_status=DriverApprovalStatus.APPROVED,
                    license_expiry_date=datetime.now(timezone.utc).date()
                    + timedelta(days=365),
                )
                r_ready = await client.get(
                    "/api/v1/drivers/me/availability", headers=headers
                )
                assert r_ready.status_code == 200
                assert r_ready.json()["can_go_online"] is True
                assert r_ready.json()["blockers"] == []

                # OFFLINE -> ONLINE -> ONLINE (idempotent) -> OFFLINE -> OFFLINE (idempotent)
                for target in ("online", "online", "offline", "offline"):
                    r_t = await client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": target},
                        headers=headers,
                    )
                    assert r_t.status_code == 200, r_t.text
                    assert r_t.json()["availability_status"] == target

                # ON_TRIP driver cannot change availability -> 409
                await _update_driver_state_in_db(
                    email, availability_status=DriverAvailabilityStatus.ON_TRIP
                )
                r_while_trip = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "offline"},
                    headers=headers,
                )
                assert r_while_trip.status_code == 409

                # Concurrent availability transitions serialize cleanly via FOR UPDATE
                await _update_driver_state_in_db(
                    email, availability_status=DriverAvailabilityStatus.OFFLINE
                )
                r1, r2 = await asyncio.gather(
                    client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=headers,
                    ),
                    client.patch(
                        "/api/v1/drivers/me/availability",
                        json={"availability_status": "online"},
                        headers=headers,
                    ),
                )
                assert r1.status_code == 200
                assert r2.status_code == 200
                assert r1.json()["availability_status"] == "online"
                assert r2.json()["availability_status"] == "online"
        finally:
            app.dependency_overrides.clear()
            await _cleanup(emails)

    @pytest.mark.asyncio
    async def test_deactivation_forces_driver_offline_and_revokes_tokens(self) -> None:
        emails: list[str] = []
        app.dependency_overrides[get_vehicle_eligibility_checker] = (
            lambda: _EligibleVehicleTestStub()
        )
        try:
            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://testserver"
            ) as client:
                tokens, email = await _register_and_login(
                    client, email=_email("drv_deact")
                )
                emails.append(email)
                headers = _auth_headers(tokens)

                assert (
                    await client.post(
                        "/api/v1/drivers/me/profile",
                        json=_complete_profile_payload(),
                        headers=headers,
                    )
                ).status_code == 201
                assert (
                    await client.post("/api/v1/drivers/me/submit", headers=headers)
                ).status_code == 200
                await _update_driver_state_in_db(
                    email,
                    onboarding_status=DriverOnboardingStatus.COMPLETED,
                    approval_status=DriverApprovalStatus.APPROVED,
                )
                r_on = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=headers,
                )
                assert r_on.status_code == 200
                assert r_on.json()["availability_status"] == "online"

                # Deactivate account
                r_deact = await client.post(
                    "/api/v1/users/me/deactivate",
                    json={"confirm": True},
                    headers=headers,
                )
                assert r_deact.status_code == 200, r_deact.text

                # Inactive driver blocked by get_current_user -> 403
                r_after = await client.patch(
                    "/api/v1/drivers/me/availability",
                    json={"availability_status": "online"},
                    headers=headers,
                )
                assert r_after.status_code == 403

                # Refresh token fails -> 401
                r_ref = await client.post(
                    "/api/v1/auth/refresh",
                    json={"refresh_token": tokens["refresh_token"]},
                )
                assert r_ref.status_code == 401

                # Verify DB state directly: is_active=False, tokens revoked, availability=offline
                async with async_session_factory() as session:
                    user = (
                        await session.execute(select(User).where(User.email == email))
                    ).scalar_one()
                    assert user.is_active is False

                    profile = (
                        await session.execute(
                            select(DriverProfile).where(DriverProfile.user_id == user.id)
                        )
                    ).scalar_one()
                    assert (
                        profile.availability_status == DriverAvailabilityStatus.OFFLINE
                    )

                    active_tokens = (
                        await session.execute(
                            select(RefreshToken).where(
                                RefreshToken.user_id == user.id,
                                RefreshToken.revoked_at.is_(None),
                            )
                        )
                    ).scalars().all()
                    assert active_tokens == []

                # Passenger self-deactivation remains intact
                p_tokens, p_email = await _register_and_login(
                    client, email=_email("pax_deact"), role="passenger"
                )
                emails.append(p_email)
                r_pax = await client.post(
                    "/api/v1/users/me/deactivate",
                    json={"confirm": True},
                    headers=_auth_headers(p_tokens),
                )
                assert r_pax.status_code == 200
        finally:
            app.dependency_overrides.clear()
            await _cleanup(emails)
