"""
RideFlow — Admin Management Service (Milestone 5, Phase 4)

Implements:
- Driver review queue, detail, approve, reject, suspend, and reinstate
- Vehicle review queue, detail, verify, reject, suspend, and reinstate
- Append-only AdminAuditLog recording atomically in the same transaction
- Canonical DB lock hierarchy (`DriverProfile` first, then `Vehicle`)
- Availability & eligibility invariants and defense-in-depth self-review protection
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin.models import AdminAuditAction, AdminAuditTargetType
from app.modules.admin.repository import AdminRepository
from app.modules.admin.schemas import (
    AdminAuditLogListResponse,
    AdminAuditLogRead,
    AdminDriverDetail,
    AdminDriverListResponse,
    AdminDriverSummary,
    AdminDriverVehicleSummary,
    AdminOptionalReasonRequest,
    AdminReasonRequest,
    AdminVehicleDetail,
    AdminVehicleDriverSummary,
    AdminVehicleListResponse,
    AdminVehicleSummary,
)
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.users.models import User, UserRole
from app.modules.vehicles.models import Vehicle, VehicleType, VehicleVerificationStatus

logger = logging.getLogger(__name__)

_MANDATORY_DRIVER_FIELDS = (
    "full_name",
    "phone_number",
    "license_number",
    "license_country",
    "license_expiry_date",
    "city",
)


# ---------------------------------------------------------------------------
# Domain Exceptions (mapped cleanly in admin/router.py)
# ---------------------------------------------------------------------------
class AdminError(Exception):
    """Base exception for admin management operations."""


class UnauthorizedAdminRoleError(AdminError):
    """Raised when a non-admin user calls admin service operations."""


class SelfReviewForbiddenError(AdminError):
    """Defense-in-depth error preventing an admin from reviewing their own record."""


class AdminTargetNotFoundError(AdminError):
    """Raised when a target driver profile or vehicle does not exist."""


class InvalidReviewTransitionError(AdminError):
    """Raised when a requested review transition conflicts with current entity state."""


class AdminComplianceValidationError(AdminError):
    """Raised when compliance preconditions (complete profile, valid license) fail."""


# ---------------------------------------------------------------------------
# Admin Service
# ---------------------------------------------------------------------------
class AdminService:
    """Orchestrates Admin driver/vehicle review operations and immutable audit logs."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.repo = AdminRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        """Explicitly commit changes on clean exit and roll back on errors."""
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _ensure_admin(admin_user: User) -> None:
        if admin_user.role != UserRole.ADMIN or not admin_user.is_active:
            raise UnauthorizedAdminRoleError(
                "Only active admin accounts can perform administrative review operations."
            )

    @staticmethod
    def _prevent_self_review(admin_user: User, target_user_id: uuid.UUID) -> None:
        if admin_user.id == target_user_id:
            raise SelfReviewForbiddenError(
                "Administrators cannot review or modify their own driver or vehicle records."
            )

    @staticmethod
    def _validate_driver_compliance(profile: DriverProfile) -> None:
        missing = [
            field
            for field in _MANDATORY_DRIVER_FIELDS
            if getattr(profile, field) is None
        ]
        if missing:
            raise AdminComplianceValidationError(
                f"Driver profile is missing required fields: {', '.join(missing)}."
            )
        today_utc = datetime.now(timezone.utc).date()
        assert profile.license_expiry_date is not None
        if profile.license_expiry_date <= today_utc:
            raise AdminComplianceValidationError(
                "Driver license is expired. License renewal and re-review are required."
            )

    @staticmethod
    def _to_driver_summary(profile: DriverProfile, user: User) -> AdminDriverSummary:
        return AdminDriverSummary(
            id=profile.id,
            user_id=profile.user_id,
            email=user.email,
            user_is_active=user.is_active,
            full_name=profile.full_name,
            phone_number=profile.phone_number,
            city=profile.city,
            service_area=profile.service_area,
            license_country=profile.license_country,
            license_expiry_date=profile.license_expiry_date,
            onboarding_status=profile.onboarding_status,
            approval_status=profile.approval_status,
            availability_status=profile.availability_status,
            submitted_at=profile.submitted_at,
            reviewed_at=profile.reviewed_at,
            reviewed_by_admin_id=profile.reviewed_by_admin_id,
            rejection_reason=profile.rejection_reason,
            suspension_reason=profile.suspension_reason,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
        )

    @staticmethod
    def _to_driver_detail(
        profile: DriverProfile,
        user: User,
        vehicles: list[Vehicle],
    ) -> AdminDriverDetail:
        return AdminDriverDetail(
            id=profile.id,
            user_id=profile.user_id,
            email=user.email,
            user_is_active=user.is_active,
            full_name=profile.full_name,
            phone_number=profile.phone_number,
            city=profile.city,
            service_area=profile.service_area,
            license_country=profile.license_country,
            license_expiry_date=profile.license_expiry_date,
            onboarding_status=profile.onboarding_status,
            approval_status=profile.approval_status,
            availability_status=profile.availability_status,
            submitted_at=profile.submitted_at,
            reviewed_at=profile.reviewed_at,
            reviewed_by_admin_id=profile.reviewed_by_admin_id,
            rejection_reason=profile.rejection_reason,
            suspension_reason=profile.suspension_reason,
            created_at=profile.created_at,
            updated_at=profile.updated_at,
            license_number=profile.license_number,
            license_state=profile.license_state,
            vehicles=[AdminDriverVehicleSummary.model_validate(v) for v in vehicles],
        )

    @staticmethod
    def _to_vehicle_summary(
        vehicle: Vehicle,
        driver: DriverProfile,
    ) -> AdminVehicleSummary:
        return AdminVehicleSummary(
            id=vehicle.id,
            driver_profile_id=vehicle.driver_profile_id,
            driver_user_id=driver.user_id,
            driver_full_name=driver.full_name,
            driver_approval_status=driver.approval_status,
            make=vehicle.make,
            model=vehicle.model,
            year=vehicle.year,
            color=vehicle.color,
            vehicle_type=vehicle.vehicle_type,
            registration_number=vehicle.registration_number,
            vin=vehicle.vin,
            seating_capacity=vehicle.seating_capacity,
            is_primary=vehicle.is_primary,
            is_active=vehicle.is_active,
            verification_status=vehicle.verification_status,
            rejection_reason=vehicle.rejection_reason,
            suspension_reason=vehicle.suspension_reason,
            reviewed_at=vehicle.reviewed_at,
            reviewed_by_admin_id=vehicle.reviewed_by_admin_id,
            created_at=vehicle.created_at,
            updated_at=vehicle.updated_at,
        )

    @classmethod
    def _to_vehicle_detail(
        cls,
        vehicle: Vehicle,
        driver: DriverProfile,
        user: User,
    ) -> AdminVehicleDetail:
        base = cls._to_vehicle_summary(vehicle, driver)
        return AdminVehicleDetail(
            **base.model_dump(exclude={"is_eligible_for_dispatch"}),
            driver=AdminVehicleDriverSummary(
                driver_profile_id=driver.id,
                user_id=driver.user_id,
                email=user.email,
                user_is_active=user.is_active,
                full_name=driver.full_name,
                city=driver.city,
                onboarding_status=driver.onboarding_status,
                approval_status=driver.approval_status,
                availability_status=driver.availability_status,
            ),
        )

    # ------------------------------------------------------------------
    # Driver Administration
    # ------------------------------------------------------------------
    async def list_drivers(
        self,
        admin_user: User,
        *,
        approval_status: DriverApprovalStatus | None = None,
        onboarding_status: DriverOnboardingStatus | None = None,
        availability_status: DriverAvailabilityStatus | None = None,
        city: str | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminDriverListResponse:
        self._ensure_admin(admin_user)
        rows, total = await self.repo.list_drivers(
            approval_status=approval_status,
            onboarding_status=onboarding_status,
            availability_status=availability_status,
            city=city,
            q=q,
            limit=limit,
            offset=offset,
        )
        return AdminDriverListResponse(
            items=[self._to_driver_summary(p, u) for p, u in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_driver_detail(
        self,
        admin_user: User,
        driver_id: uuid.UUID,
    ) -> AdminDriverDetail:
        self._ensure_admin(admin_user)
        found = await self.repo.get_driver_detail(driver_id)
        if found is None:
            raise AdminTargetNotFoundError("Driver profile not found.")
        profile, user, vehicles = found
        return self._to_driver_detail(profile, user, vehicles)

    async def approve_driver(
        self,
        admin_user: User,
        driver_id: uuid.UUID,
        payload: AdminOptionalReasonRequest,
    ) -> AdminDriverDetail:
        """Approve a submitted pending driver application atomically with audit log."""
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            profile = await self.repo.get_driver_by_id_for_update(driver_id)
            if profile is None:
                raise AdminTargetNotFoundError("Driver profile not found.")
            self._prevent_self_review(admin_user, profile.user_id)

            if (
                profile.onboarding_status != DriverOnboardingStatus.SUBMITTED
                or profile.approval_status != DriverApprovalStatus.PENDING
            ):
                raise InvalidReviewTransitionError(
                    "Only submitted driver applications in 'pending' state can be approved."
                )

            self._validate_driver_compliance(profile)

            prev_status = profile.approval_status.value
            profile.approval_status = DriverApprovalStatus.APPROVED
            profile.onboarding_status = DriverOnboardingStatus.COMPLETED
            profile.rejection_reason = None
            profile.suspension_reason = None
            profile.reviewed_at = now
            profile.reviewed_by_admin_id = admin_user.id

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.DRIVER_PROFILE,
                target_user_id=profile.user_id,
                target_driver_profile_id=profile.id,
                target_vehicle_id=None,
                action=AdminAuditAction.DRIVER_APPROVED,
                previous_status=prev_status,
                new_status=profile.approval_status.value,
                reason=payload.reason,
                audit_metadata={
                    "onboarding_status": profile.onboarding_status.value,
                    "availability_status": profile.availability_status.value,
                },
            )
            detail = await self.repo.get_driver_detail(driver_id)
            assert detail is not None

        logger.info("Admin %s approved driver_profile_id=%s", admin_user.id, driver_id)
        return self._to_driver_detail(*detail)

    async def reject_driver(
        self,
        admin_user: User,
        driver_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminDriverDetail:
        """Reject a submitted pending driver application and enforce OFFLINE."""
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            profile = await self.repo.get_driver_by_id_for_update(driver_id)
            if profile is None:
                raise AdminTargetNotFoundError("Driver profile not found.")
            self._prevent_self_review(admin_user, profile.user_id)

            if (
                profile.onboarding_status != DriverOnboardingStatus.SUBMITTED
                or profile.approval_status != DriverApprovalStatus.PENDING
            ):
                raise InvalidReviewTransitionError(
                    "Only submitted driver applications in 'pending' state can be rejected."
                )

            prev_status = profile.approval_status.value
            forced_offline = (
                profile.availability_status == DriverAvailabilityStatus.ONLINE
            )
            profile.approval_status = DriverApprovalStatus.REJECTED
            profile.rejection_reason = payload.reason
            profile.suspension_reason = None
            profile.availability_status = DriverAvailabilityStatus.OFFLINE
            profile.reviewed_at = now
            profile.reviewed_by_admin_id = admin_user.id

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.DRIVER_PROFILE,
                target_user_id=profile.user_id,
                target_driver_profile_id=profile.id,
                target_vehicle_id=None,
                action=AdminAuditAction.DRIVER_REJECTED,
                previous_status=prev_status,
                new_status=profile.approval_status.value,
                reason=payload.reason,
                audit_metadata={"availability_forced_offline": forced_offline},
            )
            detail = await self.repo.get_driver_detail(driver_id)
            assert detail is not None

        logger.info("Admin %s rejected driver_profile_id=%s", admin_user.id, driver_id)
        return self._to_driver_detail(*detail)

    async def suspend_driver(
        self,
        admin_user: User,
        driver_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminDriverDetail:
        """Suspend a driver profile, rejecting ON_TRIP suspensions with 409."""
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            profile = await self.repo.get_driver_by_id_for_update(driver_id)
            if profile is None:
                raise AdminTargetNotFoundError("Driver profile not found.")
            self._prevent_self_review(admin_user, profile.user_id)

            if profile.approval_status == DriverApprovalStatus.SUSPENDED:
                raise InvalidReviewTransitionError("Driver is already suspended.")

            if profile.availability_status == DriverAvailabilityStatus.ON_TRIP:
                raise InvalidReviewTransitionError(
                    "Cannot suspend a driver while they are on an active trip."
                )

            prev_status = profile.approval_status.value
            forced_offline = (
                profile.availability_status == DriverAvailabilityStatus.ONLINE
            )
            profile.approval_status = DriverApprovalStatus.SUSPENDED
            profile.suspension_reason = payload.reason
            profile.availability_status = DriverAvailabilityStatus.OFFLINE
            profile.reviewed_at = now
            profile.reviewed_by_admin_id = admin_user.id

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.DRIVER_PROFILE,
                target_user_id=profile.user_id,
                target_driver_profile_id=profile.id,
                target_vehicle_id=None,
                action=AdminAuditAction.DRIVER_SUSPENDED,
                previous_status=prev_status,
                new_status=profile.approval_status.value,
                reason=payload.reason,
                audit_metadata={"availability_forced_offline": forced_offline},
            )
            detail = await self.repo.get_driver_detail(driver_id)
            assert detail is not None

        logger.info("Admin %s suspended driver_profile_id=%s", admin_user.id, driver_id)
        return self._to_driver_detail(*detail)

    async def reinstate_driver(
        self,
        admin_user: User,
        driver_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminDriverDetail:
        """
        Reinstate a suspended driver if onboarding is complete and license is unexpired.
        Blocks reinstatement with 422 if the driver's license is missing or expired.
        """
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            profile = await self.repo.get_driver_by_id_for_update(driver_id)
            if profile is None:
                raise AdminTargetNotFoundError("Driver profile not found.")
            self._prevent_self_review(admin_user, profile.user_id)

            if profile.approval_status != DriverApprovalStatus.SUSPENDED:
                raise InvalidReviewTransitionError(
                    "Only suspended drivers can be reinstated."
                )

            if profile.onboarding_status != DriverOnboardingStatus.COMPLETED:
                raise InvalidReviewTransitionError(
                    "Driver must have completed onboarding prior to reinstatement."
                )

            self._validate_driver_compliance(profile)

            prev_status = profile.approval_status.value
            profile.approval_status = DriverApprovalStatus.APPROVED
            profile.suspension_reason = None
            profile.availability_status = DriverAvailabilityStatus.OFFLINE
            profile.reviewed_at = now
            profile.reviewed_by_admin_id = admin_user.id

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.DRIVER_PROFILE,
                target_user_id=profile.user_id,
                target_driver_profile_id=profile.id,
                target_vehicle_id=None,
                action=AdminAuditAction.DRIVER_REINSTATED,
                previous_status=prev_status,
                new_status=profile.approval_status.value,
                reason=payload.reason,
                audit_metadata={"availability_status": profile.availability_status.value},
            )
            detail = await self.repo.get_driver_detail(driver_id)
            assert detail is not None

        logger.info("Admin %s reinstated driver_profile_id=%s", admin_user.id, driver_id)
        return self._to_driver_detail(*detail)

    # ------------------------------------------------------------------
    # Vehicle Administration (Canonical lock order: DriverProfile -> Vehicle)
    # ------------------------------------------------------------------
    async def list_vehicles(
        self,
        admin_user: User,
        *,
        verification_status: VehicleVerificationStatus | None = None,
        vehicle_type: VehicleType | None = None,
        is_active: bool | None = None,
        driver_profile_id: uuid.UUID | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminVehicleListResponse:
        self._ensure_admin(admin_user)
        rows, total = await self.repo.list_vehicles(
            verification_status=verification_status,
            vehicle_type=vehicle_type,
            is_active=is_active,
            driver_profile_id=driver_profile_id,
            q=q,
            limit=limit,
            offset=offset,
        )
        return AdminVehicleListResponse(
            items=[self._to_vehicle_summary(v, d) for v, d, _u in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_vehicle_detail(
        self,
        admin_user: User,
        vehicle_id: uuid.UUID,
    ) -> AdminVehicleDetail:
        self._ensure_admin(admin_user)
        found = await self.repo.get_vehicle_detail(vehicle_id)
        if found is None:
            raise AdminTargetNotFoundError("Vehicle not found.")
        return self._to_vehicle_detail(*found)

    async def _lock_driver_then_vehicle(
        self, admin_user: User, vehicle_id: uuid.UUID
    ) -> tuple[DriverProfile, Vehicle]:
        """Acquire `DriverProfile` lock strictly BEFORE `Vehicle` lock."""
        driver_profile_id = await self.repo.get_vehicle_driver_id(vehicle_id)
        if driver_profile_id is None:
            raise AdminTargetNotFoundError("Vehicle not found.")

        driver_profile = await self.repo.get_driver_by_id_for_update(driver_profile_id)
        if driver_profile is None:
            raise AdminTargetNotFoundError("Owning driver profile not found.")
        self._prevent_self_review(admin_user, driver_profile.user_id)

        vehicle = await self.repo.get_vehicle_for_update(vehicle_id)
        if vehicle is None:
            raise AdminTargetNotFoundError("Vehicle not found.")
        return driver_profile, vehicle

    async def verify_vehicle(
        self,
        admin_user: User,
        vehicle_id: uuid.UUID,
        payload: AdminOptionalReasonRequest,
    ) -> AdminVehicleDetail:
        """
        Verify a pending active vehicle independently of driver approval,
        provided the owning driver is not suspended.
        """
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            driver_profile, vehicle = await self._lock_driver_then_vehicle(
                admin_user, vehicle_id
            )

            if not vehicle.is_active:
                raise InvalidReviewTransitionError("Inactive vehicles cannot be verified.")
            if driver_profile.approval_status == DriverApprovalStatus.SUSPENDED:
                raise InvalidReviewTransitionError(
                    "Cannot verify a vehicle belonging to a suspended driver."
                )
            if vehicle.verification_status != VehicleVerificationStatus.PENDING:
                raise InvalidReviewTransitionError(
                    "Only pending vehicles can be verified."
                )

            prev_status = vehicle.verification_status.value
            vehicle.verification_status = VehicleVerificationStatus.VERIFIED
            vehicle.rejection_reason = None
            vehicle.suspension_reason = None
            vehicle.reviewed_at = now
            vehicle.reviewed_by_admin_id = admin_user.id

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.VEHICLE,
                target_user_id=driver_profile.user_id,
                target_driver_profile_id=driver_profile.id,
                target_vehicle_id=vehicle.id,
                action=AdminAuditAction.VEHICLE_VERIFIED,
                previous_status=prev_status,
                new_status=vehicle.verification_status.value,
                reason=payload.reason,
                audit_metadata={"is_primary": vehicle.is_primary},
            )
            detail = await self.repo.get_vehicle_detail(vehicle_id)
            assert detail is not None

        logger.info("Admin %s verified vehicle_id=%s", admin_user.id, vehicle_id)
        return self._to_vehicle_detail(*detail)

    async def reject_vehicle(
        self,
        admin_user: User,
        vehicle_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminVehicleDetail:
        """Reject a pending active vehicle and force ONLINE driver OFFLINE if primary."""
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            driver_profile, vehicle = await self._lock_driver_then_vehicle(
                admin_user, vehicle_id
            )

            if not vehicle.is_active:
                raise InvalidReviewTransitionError("Inactive vehicles cannot be rejected.")
            if vehicle.verification_status != VehicleVerificationStatus.PENDING:
                raise InvalidReviewTransitionError(
                    "Only pending vehicles can be rejected."
                )
            if (
                vehicle.is_primary
                and driver_profile.availability_status == DriverAvailabilityStatus.ON_TRIP
            ):
                raise InvalidReviewTransitionError(
                    "Cannot reject a driver's primary vehicle while on an active trip."
                )

            prev_status = vehicle.verification_status.value
            forced_offline = False
            vehicle.verification_status = VehicleVerificationStatus.REJECTED
            vehicle.rejection_reason = payload.reason
            vehicle.suspension_reason = None
            vehicle.reviewed_at = now
            vehicle.reviewed_by_admin_id = admin_user.id

            if (
                vehicle.is_primary
                and driver_profile.availability_status == DriverAvailabilityStatus.ONLINE
            ):
                driver_profile.availability_status = DriverAvailabilityStatus.OFFLINE
                forced_offline = True

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.VEHICLE,
                target_user_id=driver_profile.user_id,
                target_driver_profile_id=driver_profile.id,
                target_vehicle_id=vehicle.id,
                action=AdminAuditAction.VEHICLE_REJECTED,
                previous_status=prev_status,
                new_status=vehicle.verification_status.value,
                reason=payload.reason,
                audit_metadata={
                    "is_primary": vehicle.is_primary,
                    "availability_forced_offline": forced_offline,
                },
            )
            detail = await self.repo.get_vehicle_detail(vehicle_id)
            assert detail is not None

        logger.info("Admin %s rejected vehicle_id=%s", admin_user.id, vehicle_id)
        return self._to_vehicle_detail(*detail)

    async def suspend_vehicle(
        self,
        admin_user: User,
        vehicle_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminVehicleDetail:
        """
        Suspend an active vehicle. Rejects suspending a primary vehicle while ON_TRIP (409);
        forces ONLINE driver OFFLINE when suspending a primary vehicle.
        """
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            driver_profile, vehicle = await self._lock_driver_then_vehicle(
                admin_user, vehicle_id
            )

            if not vehicle.is_active:
                raise InvalidReviewTransitionError("Inactive vehicles cannot be suspended.")
            if vehicle.verification_status == VehicleVerificationStatus.SUSPENDED:
                raise InvalidReviewTransitionError("Vehicle is already suspended.")

            if (
                vehicle.is_primary
                and driver_profile.availability_status == DriverAvailabilityStatus.ON_TRIP
            ):
                raise InvalidReviewTransitionError(
                    "Cannot suspend a driver's primary vehicle while on an active trip."
                )

            prev_status = vehicle.verification_status.value
            forced_offline = False
            vehicle.verification_status = VehicleVerificationStatus.SUSPENDED
            vehicle.suspension_reason = payload.reason
            vehicle.reviewed_at = now
            vehicle.reviewed_by_admin_id = admin_user.id

            if (
                vehicle.is_primary
                and driver_profile.availability_status == DriverAvailabilityStatus.ONLINE
            ):
                driver_profile.availability_status = DriverAvailabilityStatus.OFFLINE
                forced_offline = True

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.VEHICLE,
                target_user_id=driver_profile.user_id,
                target_driver_profile_id=driver_profile.id,
                target_vehicle_id=vehicle.id,
                action=AdminAuditAction.VEHICLE_SUSPENDED,
                previous_status=prev_status,
                new_status=vehicle.verification_status.value,
                reason=payload.reason,
                audit_metadata={
                    "is_primary": vehicle.is_primary,
                    "availability_forced_offline": forced_offline,
                },
            )
            detail = await self.repo.get_vehicle_detail(vehicle_id)
            assert detail is not None

        logger.info("Admin %s suspended vehicle_id=%s", admin_user.id, vehicle_id)
        return self._to_vehicle_detail(*detail)

    async def reinstate_vehicle(
        self,
        admin_user: User,
        vehicle_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminVehicleDetail:
        """
        Reinstate a suspended vehicle strictly back to PENDING (requires explicit
        re-verification before becoming dispatch-eligible). Never sets driver ONLINE.
        """
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            driver_profile, vehicle = await self._lock_driver_then_vehicle(
                admin_user, vehicle_id
            )

            if not vehicle.is_active:
                raise InvalidReviewTransitionError(
                    "Inactive vehicles cannot be reinstated."
                )
            if vehicle.verification_status != VehicleVerificationStatus.SUSPENDED:
                raise InvalidReviewTransitionError(
                    "Only suspended vehicles can be reinstated."
                )

            prev_status = vehicle.verification_status.value
            vehicle.verification_status = VehicleVerificationStatus.PENDING
            vehicle.suspension_reason = None
            vehicle.rejection_reason = None
            vehicle.reviewed_at = now
            vehicle.reviewed_by_admin_id = admin_user.id

            await self.session.flush()
            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.VEHICLE,
                target_user_id=driver_profile.user_id,
                target_driver_profile_id=driver_profile.id,
                target_vehicle_id=vehicle.id,
                action=AdminAuditAction.VEHICLE_REINSTATED,
                previous_status=prev_status,
                new_status=vehicle.verification_status.value,
                reason=payload.reason,
                audit_metadata={"is_primary": vehicle.is_primary},
            )
            detail = await self.repo.get_vehicle_detail(vehicle_id)
            assert detail is not None

        logger.info("Admin %s reinstated vehicle_id=%s", admin_user.id, vehicle_id)
        return self._to_vehicle_detail(*detail)

    # ------------------------------------------------------------------
    # Audit Log Queries
    # ------------------------------------------------------------------
    async def list_audit_logs(
        self,
        admin_user: User,
        *,
        action: AdminAuditAction | None = None,
        target_type: AdminAuditTargetType | None = None,
        admin_user_id: uuid.UUID | None = None,
        target_driver_profile_id: uuid.UUID | None = None,
        target_vehicle_id: uuid.UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AdminAuditLogListResponse:
        self._ensure_admin(admin_user)
        rows, total = await self.repo.list_audit_logs(
            action=action,
            target_type=target_type,
            admin_user_id=admin_user_id,
            target_driver_profile_id=target_driver_profile_id,
            target_vehicle_id=target_vehicle_id,
            limit=limit,
            offset=offset,
        )
        return AdminAuditLogListResponse(
            items=[AdminAuditLogRead.model_validate(entry) for entry in rows],
            total=total,
            limit=limit,
            offset=offset,
        )
