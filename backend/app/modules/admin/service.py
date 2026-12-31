"""
RideFlow — Admin Management Service (Milestone 5, Phase 4)

Implements:
- Driver review queue, detail, approve, reject, suspend, and reinstate
- Vehicle review queue, detail, verify, reject, suspend, and reinstate
- Append-only AdminAuditLog recording atomically in the same transaction
- Canonical DB lock hierarchy (`DriverProfile` first, then `Vehicle`)
- Availability & eligibility invariants and defense-in-depth self-review protection
"""

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.admin.models import AdminAuditAction, AdminAuditTargetType
from app.modules.admin.repository import AdminRepository
from app.modules.admin.schemas import (
    AdminAnalyticsDispatchesSummary,
    AdminAnalyticsDriversSummary,
    AdminAnalyticsPassengersSummary,
    AdminAnalyticsPaymentsSummary,
    AdminAnalyticsPayoutsSummary,
    AdminAnalyticsReconciliationSummary,
    AdminAnalyticsRefundsSummary,
    AdminAnalyticsRidesSummary,
    AdminAnalyticsSummaryResponse,
    AdminAnalyticsTripsSummary,
    AdminAnalyticsVehiclesSummary,
    AdminAuditLogListResponse,
    AdminAuditLogRead,
    AdminDispatchListResponse,
    AdminDispatchSummary,
    AdminDriverDetail,
    AdminDriverListResponse,
    AdminDriverSummary,
    AdminDriverVehicleSummary,
    AdminKycDocumentDetail,
    AdminKycDocumentListResponse,
    AdminOptionalReasonRequest,
    AdminPassengerDetail,
    AdminPassengerListResponse,
    AdminPassengerSummary,
    AdminReasonRequest,
    AdminRideListResponse,
    AdminRideSummary,
    AdminTripListResponse,
    AdminTripSummary,
    AdminVehicleDetail,
    AdminVehicleDriverSummary,
    AdminVehicleListResponse,
    AdminVehicleSummary,
)
from app.modules.auth.repository import RefreshTokenRepository
from app.modules.dispatch.models import DispatchStatus
from app.modules.documents.models import KycDocument, KycDocumentStatus, KycOwnerType
from app.modules.documents.schemas import KycDocumentListResponse, KycDocumentRead
from app.modules.documents.storage import DocumentStorageError, get_document_storage
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
from app.modules.drivers.sessions import sync_availability_session_in_tx
from app.modules.notifications.events import (
    emit_driver_kyc_decision_in_tx,
    emit_kyc_document_decision_in_tx,
    emit_passenger_account_governance_in_tx,
    emit_vehicle_governance_in_tx,
)
from app.modules.rides.models import RideRequestStatus, RideType
from app.modules.trips.models import TripStatus
from app.modules.users.models import PassengerProfile, User, UserRole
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
            await emit_driver_kyc_decision_in_tx(
                self.session,
                driver_user_id=profile.user_id,
                driver_profile_id=profile.id,
                event_type="driver.kyc_approved",
                status=profile.approval_status.value,
                occurred_at=now,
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
            previous_availability = profile.availability_status
            forced_offline = (
                profile.availability_status == DriverAvailabilityStatus.ONLINE
            )
            profile.approval_status = DriverApprovalStatus.REJECTED
            profile.rejection_reason = payload.reason
            profile.suspension_reason = None
            profile.availability_status = DriverAvailabilityStatus.OFFLINE
            await sync_availability_session_in_tx(
                self.session,
                driver_profile=profile,
                previous_status=previous_availability,
                new_status=DriverAvailabilityStatus.OFFLINE,
                at=now,
                end_reason="admin_driver_rejected",
            )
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
            await emit_driver_kyc_decision_in_tx(
                self.session,
                driver_user_id=profile.user_id,
                driver_profile_id=profile.id,
                event_type="driver.kyc_rejected",
                status=profile.approval_status.value,
                occurred_at=now,
                feedback=payload.reason,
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
            previous_availability = profile.availability_status
            forced_offline = (
                profile.availability_status == DriverAvailabilityStatus.ONLINE
            )
            profile.approval_status = DriverApprovalStatus.SUSPENDED
            profile.suspension_reason = payload.reason
            profile.availability_status = DriverAvailabilityStatus.OFFLINE
            await sync_availability_session_in_tx(
                self.session,
                driver_profile=profile,
                previous_status=previous_availability,
                new_status=DriverAvailabilityStatus.OFFLINE,
                at=now,
                end_reason="admin_driver_suspended",
            )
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
            await emit_driver_kyc_decision_in_tx(
                self.session,
                driver_user_id=profile.user_id,
                driver_profile_id=profile.id,
                event_type="driver.suspended",
                status=profile.approval_status.value,
                occurred_at=now,
                feedback=payload.reason,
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
            previous_availability = profile.availability_status
            profile.approval_status = DriverApprovalStatus.APPROVED
            profile.suspension_reason = None
            profile.availability_status = DriverAvailabilityStatus.OFFLINE
            await sync_availability_session_in_tx(
                self.session,
                driver_profile=profile,
                previous_status=previous_availability,
                new_status=DriverAvailabilityStatus.OFFLINE,
                at=now,
                end_reason="admin_driver_reinstated",
            )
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
            await emit_driver_kyc_decision_in_tx(
                self.session,
                driver_user_id=profile.user_id,
                driver_profile_id=profile.id,
                event_type="driver.reinstated",
                status=profile.approval_status.value,
                occurred_at=now,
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
            await emit_vehicle_governance_in_tx(
                self.session,
                driver_user_id=driver_profile.user_id,
                vehicle_id=vehicle.id,
                event_type="vehicle.verified",
                status=vehicle.verification_status.value,
                occurred_at=now,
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
                await sync_availability_session_in_tx(
                    self.session,
                    driver_profile=driver_profile,
                    previous_status=DriverAvailabilityStatus.ONLINE,
                    new_status=DriverAvailabilityStatus.OFFLINE,
                    at=now,
                    end_reason="admin_vehicle_rejected",
                )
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
            await emit_vehicle_governance_in_tx(
                self.session,
                driver_user_id=driver_profile.user_id,
                vehicle_id=vehicle.id,
                event_type="vehicle.rejected",
                status=vehicle.verification_status.value,
                occurred_at=now,
                feedback=payload.reason,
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
                await sync_availability_session_in_tx(
                    self.session,
                    driver_profile=driver_profile,
                    previous_status=DriverAvailabilityStatus.ONLINE,
                    new_status=DriverAvailabilityStatus.OFFLINE,
                    at=now,
                    end_reason="admin_vehicle_suspended",
                )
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
            await emit_vehicle_governance_in_tx(
                self.session,
                driver_user_id=driver_profile.user_id,
                vehicle_id=vehicle.id,
                event_type="vehicle.suspended",
                status=vehicle.verification_status.value,
                occurred_at=now,
                feedback=payload.reason,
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
            await emit_vehicle_governance_in_tx(
                self.session,
                driver_user_id=driver_profile.user_id,
                vehicle_id=vehicle.id,
                event_type="vehicle.reinstated",
                status=vehicle.verification_status.value,
                occurred_at=now,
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
        target_user_id: uuid.UUID | None = None,
        target_driver_profile_id: uuid.UUID | None = None,
        target_vehicle_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> AdminAuditLogListResponse:
        self._ensure_admin(admin_user)
        normalized_from = self._normalize_utc(created_from)
        normalized_to = self._normalize_utc(created_to)
        self._validate_date_range(normalized_from, normalized_to)
        rows, total = await self.repo.list_audit_logs(
            action=action,
            target_type=target_type,
            admin_user_id=admin_user_id,
            target_user_id=target_user_id,
            target_driver_profile_id=target_driver_profile_id,
            target_vehicle_id=target_vehicle_id,
            created_from=normalized_from,
            created_to=normalized_to,
            limit=limit,
            offset=offset,
        )
        return AdminAuditLogListResponse(
            items=[AdminAuditLogRead.model_validate(entry) for entry in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_analytics_summary(
        self,
        admin_user: User,
        *,
        lookback_hours: int = 24,
    ) -> AdminAnalyticsSummaryResponse:
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=lookback_hours)
        agg = await self.repo.get_platform_analytics_summary(cutoff=cutoff)
        return AdminAnalyticsSummaryResponse(
            lookback_hours=lookback_hours,
            generated_at=now,
            passengers=AdminAnalyticsPassengersSummary(**agg["passengers"]),
            drivers=AdminAnalyticsDriversSummary(**agg["drivers"]),
            vehicles=AdminAnalyticsVehiclesSummary(**agg["vehicles"]),
            rides=AdminAnalyticsRidesSummary(**agg["rides"]),
            trips=AdminAnalyticsTripsSummary(**agg["trips"]),
            dispatches=AdminAnalyticsDispatchesSummary(**agg["dispatches"]),
            payments=AdminAnalyticsPaymentsSummary(**agg["payments"]),
            refunds=AdminAnalyticsRefundsSummary(**agg["refunds"]),
            payouts=AdminAnalyticsPayoutsSummary(**agg["payouts"]),
            reconciliation=AdminAnalyticsReconciliationSummary(
                **agg["reconciliation"]
            ),
        )

    # ------------------------------------------------------------------
    # Passenger Administration (M15.1)
    # ------------------------------------------------------------------
    @staticmethod
    def _to_passenger_summary(
        user: User,
        profile: PassengerProfile | None,
        ride_count: int,
    ) -> AdminPassengerSummary:
        return AdminPassengerSummary(
            user_id=user.id,
            email=user.email,
            user_full_name=user.full_name,
            is_active=user.is_active,
            email_verified_at=user.email_verified_at,
            has_profile=profile is not None,
            passenger_profile_id=profile.id if profile is not None else None,
            profile_full_name=profile.full_name if profile is not None else None,
            phone_number=profile.phone_number if profile is not None else None,
            ride_count=ride_count,
            created_at=user.created_at,
            updated_at=user.updated_at,
        )

    @classmethod
    def _to_passenger_detail(
        cls,
        user: User,
        profile: PassengerProfile | None,
        ride_count: int,
        completed_trips_count: int,
        active_ride_id: uuid.UUID | None,
    ) -> AdminPassengerDetail:
        base = cls._to_passenger_summary(user, profile, ride_count)
        return AdminPassengerDetail(
            **base.model_dump(),
            completed_trips_count=completed_trips_count,
            active_ride_id=active_ride_id,
        )

    async def list_passengers(
        self,
        admin_user: User,
        *,
        is_active: bool | None = None,
        has_profile: bool | None = None,
        q: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminPassengerListResponse:
        self._ensure_admin(admin_user)
        rows, total = await self.repo.list_passengers(
            is_active=is_active,
            has_profile=has_profile,
            q=q,
            limit=limit,
            offset=offset,
        )
        return AdminPassengerListResponse(
            items=[self._to_passenger_summary(u, p, rc) for u, p, rc in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def get_passenger_detail(
        self,
        admin_user: User,
        user_id: uuid.UUID,
    ) -> AdminPassengerDetail:
        self._ensure_admin(admin_user)
        detail = await self.repo.get_passenger_detail(user_id)
        if detail is None:
            raise AdminTargetNotFoundError("Passenger account not found.")
        return self._to_passenger_detail(*detail)

    async def suspend_passenger(
        self,
        admin_user: User,
        user_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminPassengerDetail:
        """Suspend a passenger account atomically, revoking JWTs and refresh tokens."""
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            user = await self.repo.get_user_by_id_for_update(user_id)
            if user is None:
                raise AdminTargetNotFoundError("Passenger account not found.")
            self._prevent_self_review(admin_user, user.id)

            if user.role != UserRole.PASSENGER:
                raise InvalidReviewTransitionError(
                    "Only passenger accounts can be suspended via passenger controls."
                )
            if not user.is_active:
                raise InvalidReviewTransitionError("Passenger account is already suspended.")

            if await self.repo.has_active_passenger_lifecycle(user.id):
                raise InvalidReviewTransitionError(
                    "Cannot suspend a passenger with an active ride, dispatch, or trip."
                )

            user.is_active = False
            user.token_version += 1
            revoked_tokens = await RefreshTokenRepository(
                self.session
            ).revoke_all_for_user(user.id, revoked_at=now)
            await self.session.flush()

            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.PASSENGER_USER,
                target_user_id=user.id,
                target_driver_profile_id=None,
                target_vehicle_id=None,
                action=AdminAuditAction.PASSENGER_SUSPENDED,
                previous_status="active",
                new_status="suspended",
                reason=payload.reason,
                audit_metadata={"revoked_refresh_tokens": revoked_tokens},
            )
            await emit_passenger_account_governance_in_tx(
                self.session,
                passenger_user_id=user.id,
                event_type="passenger.suspended",
                status="suspended",
                occurred_at=now,
            )
            detail = await self.repo.get_passenger_detail(user.id)
            assert detail is not None

        logger.info("Admin %s suspended passenger_user_id=%s", admin_user.id, user_id)
        return self._to_passenger_detail(*detail)

    async def activate_passenger(
        self,
        admin_user: User,
        user_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> AdminPassengerDetail:
        """Reactivate a suspended passenger account without resetting token_version."""
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            user = await self.repo.get_user_by_id_for_update(user_id)
            if user is None:
                raise AdminTargetNotFoundError("Passenger account not found.")

            if user.role != UserRole.PASSENGER:
                raise InvalidReviewTransitionError(
                    "Only passenger accounts can be activated via passenger controls."
                )
            if user.is_active:
                raise InvalidReviewTransitionError("Passenger account is already active.")

            user.is_active = True
            await self.session.flush()

            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.PASSENGER_USER,
                target_user_id=user.id,
                target_driver_profile_id=None,
                target_vehicle_id=None,
                action=AdminAuditAction.PASSENGER_ACTIVATED,
                previous_status="suspended",
                new_status="active",
                reason=payload.reason,
                audit_metadata={"token_version": user.token_version},
            )
            await emit_passenger_account_governance_in_tx(
                self.session,
                passenger_user_id=user.id,
                event_type="passenger.reactivated",
                status="active",
                occurred_at=now,
            )
            detail = await self.repo.get_passenger_detail(user.id)
            assert detail is not None

        logger.info("Admin %s activated passenger_user_id=%s", admin_user.id, user_id)
        return self._to_passenger_detail(*detail)

    # ------------------------------------------------------------------
    # Global Operational Lists (M15.2 — Read-Only)
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_utc(value: datetime | None) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _validate_date_range(
        created_from: datetime | None,
        created_to: datetime | None,
    ) -> None:
        if (
            created_from is not None
            and created_to is not None
            and created_from > created_to
        ):
            raise AdminComplianceValidationError(
                "created_from must be less than or equal to created_to."
            )

    async def list_rides(
        self,
        admin_user: User,
        *,
        status: RideRequestStatus | None = None,
        ride_type: RideType | None = None,
        passenger_id: uuid.UUID | None = None,
        q: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminRideListResponse:
        self._ensure_admin(admin_user)
        self._validate_date_range(created_from, created_to)
        rows, total = await self.repo.list_rides(
            status=status,
            ride_type=ride_type,
            passenger_id=passenger_id,
            q=q,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
        return AdminRideListResponse(
            items=[
                AdminRideSummary(
                    id=ride.id,
                    passenger_id=ride.passenger_id,
                    passenger_display_name=passenger_name,
                    pickup_address=ride.pickup_address,
                    dropoff_address=ride.dropoff_address,
                    ride_type=ride.ride_type,
                    passenger_count=ride.passenger_count,
                    status=ride.status,
                    requested_at=ride.requested_at,
                    expires_at=ride.expires_at,
                    created_at=ride.created_at,
                    trip_id=trip_id,
                    dispatch_id=dispatch_id,
                )
                for ride, passenger_name, trip_id, dispatch_id in rows
            ],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_trips(
        self,
        admin_user: User,
        *,
        status: TripStatus | None = None,
        passenger_id: uuid.UUID | None = None,
        driver_profile_id: uuid.UUID | None = None,
        q: str | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminTripListResponse:
        self._ensure_admin(admin_user)
        self._validate_date_range(created_from, created_to)
        rows, total = await self.repo.list_trips(
            status=status,
            passenger_id=passenger_id,
            driver_profile_id=driver_profile_id,
            q=q,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
        return AdminTripListResponse(
            items=[
                AdminTripSummary(
                    id=trip.id,
                    ride_request_id=trip.ride_request_id,
                    dispatch_id=trip.dispatch_id,
                    passenger_id=trip.passenger_id,
                    driver_profile_id=trip.driver_profile_id,
                    passenger_display_name=passenger_name,
                    driver_display_name=driver_name,
                    pickup_address=pickup_address,
                    dropoff_address=dropoff_address,
                    status=trip.status,
                    total_amount_paise=total_amount_paise,
                    accepted_at=trip.accepted_at,
                    started_at=trip.started_at,
                    completed_at=trip.completed_at,
                    cancelled_at=trip.cancelled_at,
                    created_at=trip.created_at,
                )
                for (
                    trip,
                    passenger_name,
                    driver_name,
                    pickup_address,
                    dropoff_address,
                    total_amount_paise,
                ) in rows
            ],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_dispatches(
        self,
        admin_user: User,
        *,
        status: DispatchStatus | None = None,
        ride_request_id: uuid.UUID | None = None,
        driver_profile_id: uuid.UUID | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminDispatchListResponse:
        self._ensure_admin(admin_user)
        self._validate_date_range(created_from, created_to)
        rows, total = await self.repo.list_dispatches(
            status=status,
            ride_request_id=ride_request_id,
            driver_profile_id=driver_profile_id,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            offset=offset,
        )
        return AdminDispatchListResponse(
            items=[
                AdminDispatchSummary(
                    id=dispatch.id,
                    ride_request_id=dispatch.ride_request_id,
                    driver_profile_id=dispatch.driver_profile_id,
                    driver_display_name=driver_name,
                    status=dispatch.status,
                    candidate_distance=dispatch.candidate_distance,
                    attempt_count=attempt_count,
                    latest_attempt_number=latest_attempt_number,
                    assigned_at=dispatch.assigned_at,
                    offer_expires_at=dispatch.offer_expires_at,
                    cancelled_at=dispatch.cancelled_at,
                    created_at=dispatch.created_at,
                )
                for (
                    dispatch,
                    driver_name,
                    attempt_count,
                    latest_attempt_number,
                ) in rows
            ],
            total=total,
            limit=limit,
            offset=offset,
        )

    # ------------------------------------------------------------------
    # KYC Document Administration (Milestone 16.3)
    # ------------------------------------------------------------------
    async def list_kyc_documents(
        self,
        admin_user: User,
        *,
        owner_type: KycOwnerType | None = None,
        status: KycDocumentStatus | None = None,
        category: str | None = None,
        driver_profile_id: uuid.UUID | None = None,
        vehicle_id: uuid.UUID | None = None,
        is_current: bool | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> AdminKycDocumentListResponse:
        self._ensure_admin(admin_user)
        items, total = await self.repo.list_kyc_documents(
            owner_type=owner_type,
            status=status,
            category=category,
            driver_profile_id=driver_profile_id,
            vehicle_id=vehicle_id,
            is_current=is_current,
            limit=limit,
            offset=offset,
        )
        return AdminKycDocumentListResponse(
            items=[KycDocumentRead.model_validate(item) for item in items],
            total=total,
            limit=limit,
            offset=offset,
        )

    async def list_driver_kyc_documents(
        self,
        admin_user: User,
        driver_id: uuid.UUID,
        *,
        include_history: bool = False,
    ) -> KycDocumentListResponse:
        self._ensure_admin(admin_user)
        profile = await self.repo.get_driver_profile_by_id(driver_id)
        if profile is None:
            raise AdminTargetNotFoundError("Driver profile not found.")
        docs = await self.repo.list_driver_kyc_documents(
            profile.id, include_history=include_history
        )
        return KycDocumentListResponse(
            items=[KycDocumentRead.model_validate(d) for d in docs],
            total=len(docs),
        )

    async def list_vehicle_kyc_documents(
        self,
        admin_user: User,
        vehicle_id: uuid.UUID,
        *,
        include_history: bool = False,
    ) -> KycDocumentListResponse:
        self._ensure_admin(admin_user)
        vehicle = await self.repo.get_vehicle_by_id(vehicle_id)
        if vehicle is None:
            raise AdminTargetNotFoundError("Vehicle not found.")
        docs = await self.repo.list_vehicle_kyc_documents(
            vehicle.id, include_history=include_history
        )
        return KycDocumentListResponse(
            items=[KycDocumentRead.model_validate(d) for d in docs],
            total=len(docs),
        )

    async def get_kyc_document_detail(
        self,
        admin_user: User,
        document_id: uuid.UUID,
    ) -> AdminKycDocumentDetail:
        self._ensure_admin(admin_user)
        doc = await self.repo.get_kyc_document_by_id(document_id)
        if doc is None:
            raise AdminTargetNotFoundError("KYC document not found.")
        history = await self.repo.list_kyc_document_history(doc)
        base = KycDocumentRead.model_validate(doc)
        return AdminKycDocumentDetail(
            **base.model_dump(),
            history=[KycDocumentRead.model_validate(h) for h in history],
        )

    async def open_kyc_document_stream(
        self,
        admin_user: User,
        document_id: uuid.UUID,
    ) -> tuple[KycDocument, Iterator[bytes]]:
        self._ensure_admin(admin_user)
        doc = await self.repo.get_kyc_document_by_id(document_id)
        if doc is None:
            raise AdminTargetNotFoundError("KYC document not found.")
        try:
            stream = get_document_storage().open_stream(doc.storage_key)
        except DocumentStorageError as exc:
            raise AdminTargetNotFoundError("Stored document file not found.") from exc
        return doc, stream

    async def approve_kyc_document(
        self,
        admin_user: User,
        document_id: uuid.UUID,
        payload: AdminOptionalReasonRequest | None = None,
    ) -> KycDocumentRead:
        self._ensure_admin(admin_user)
        reason = payload.reason if payload else None

        async with self._transaction():
            doc = await self.repo.get_kyc_document_by_id_for_update(document_id)
            if doc is None:
                raise AdminTargetNotFoundError("KYC document not found.")
            profile = await self.repo.get_driver_profile_by_id(doc.driver_profile_id)
            if profile is None:
                raise AdminTargetNotFoundError("Owning driver profile not found.")
            self._prevent_self_review(admin_user, profile.user_id)

            if not doc.is_current or doc.status != KycDocumentStatus.PENDING_REVIEW:
                raise InvalidReviewTransitionError(
                    f"Cannot approve document in status '{doc.status.value}' "
                    f"(is_current={doc.is_current})."
                )

            previous_status = doc.status.value
            doc.status = KycDocumentStatus.APPROVED
            doc.rejection_reason = None
            doc.reviewed_by_admin_id = admin_user.id
            doc.reviewed_at = datetime.now(timezone.utc)
            await self.session.flush()

            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.KYC_DOCUMENT,
                target_user_id=profile.user_id,
                target_driver_profile_id=doc.driver_profile_id,
                target_vehicle_id=doc.vehicle_id,
                action=AdminAuditAction.KYC_DOCUMENT_APPROVED,
                previous_status=previous_status,
                new_status=doc.status.value,
                reason=reason,
                audit_metadata={
                    "kyc_document_id": str(doc.id),
                    "owner_type": doc.owner_type.value,
                    "document_category": doc.document_category,
                    "version": doc.version,
                },
            )
            await emit_kyc_document_decision_in_tx(
                self.session,
                driver_user_id=profile.user_id,
                document_id=doc.id,
                document_category=doc.document_category,
                version=doc.version,
                event_type="kyc.document_approved",
                status=doc.status.value,
            )
            await self.session.refresh(doc)

        return KycDocumentRead.model_validate(doc)

    async def reject_kyc_document(
        self,
        admin_user: User,
        document_id: uuid.UUID,
        payload: AdminReasonRequest,
    ) -> KycDocumentRead:
        self._ensure_admin(admin_user)
        now = datetime.now(timezone.utc)

        async with self._transaction():
            doc = await self.repo.get_kyc_document_by_id_for_update(document_id)
            if doc is None:
                raise AdminTargetNotFoundError("KYC document not found.")
            profile = await self.repo.get_driver_profile_by_id(doc.driver_profile_id)
            if profile is None:
                raise AdminTargetNotFoundError("Owning driver profile not found.")
            self._prevent_self_review(admin_user, profile.user_id)

            if not doc.is_current or doc.status != KycDocumentStatus.PENDING_REVIEW:
                raise InvalidReviewTransitionError(
                    f"Cannot reject document in status '{doc.status.value}' "
                    f"(is_current={doc.is_current})."
                )

            previous_status = doc.status.value
            doc.status = KycDocumentStatus.REJECTED
            doc.rejection_reason = payload.reason
            doc.reviewed_by_admin_id = admin_user.id
            doc.reviewed_at = datetime.now(timezone.utc)
            await self.session.flush()

            await self.repo.create_audit_log(
                admin_user_id=admin_user.id,
                target_type=AdminAuditTargetType.KYC_DOCUMENT,
                target_user_id=profile.user_id,
                target_driver_profile_id=doc.driver_profile_id,
                target_vehicle_id=doc.vehicle_id,
                action=AdminAuditAction.KYC_DOCUMENT_REJECTED,
                previous_status=previous_status,
                new_status=doc.status.value,
                reason=payload.reason,
                audit_metadata={
                    "kyc_document_id": str(doc.id),
                    "owner_type": doc.owner_type.value,
                    "document_category": doc.document_category,
                    "version": doc.version,
                },
            )
            await emit_kyc_document_decision_in_tx(
                self.session,
                driver_user_id=profile.user_id,
                document_id=doc.id,
                document_category=doc.document_category,
                version=doc.version,
                event_type="kyc.document_rejected",
                status=doc.status.value,
                feedback=payload.reason,
            )
            await self.session.refresh(doc)

        return KycDocumentRead.model_validate(doc)
