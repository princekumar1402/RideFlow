"""
RideFlow — Driver Payout Service & At-Most-Once Submission Orchestration
(Milestone 10, Phase 5C)

Enforces:
- Canonical lock ordering: DriverProfile -> DriverPayout -> DriverBalance -> DriverLedgerEntry
- Atomic `PAYOUT_RESERVE_DEBIT` on request and idempotent `PAYOUT_RELEASE_CREDIT` on failure/cancel/reversal
- Write-once durable submission marker `gateway_submission_started_at` committed in Tx 1
  before calling `PayoutGateway.create_payout`
- PostgreSQL `CURRENT_TIMESTAMP` lease-expiry fencing in Tx 2
- Strict driver ownership and ADMIN-only approval/verification
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
import logging
from typing import Literal
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.modules.drivers.repository import DriverRepository
from app.modules.payments.gateway import (
    GatewayRejectedError,
    GatewayUncertainOutcomeError,
)
from app.modules.payments.models import (
    DriverBalance,
    DriverLedgerEntry,
    DriverPayout,
    DriverPayoutAttempt,
    DriverPayoutMethod,
    FinancialAuditLog,
    LedgerEntryType,
    PaymentAttemptStatus,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    compute_driver_balance_snapshot,
)
from app.modules.payments.payout_gateway import (
    GatewayPayoutResult,
    PayoutGateway,
    get_payout_gateway,
)
from app.modules.payments.repository import (
    EarningsRepository,
    PaymentRepository,
    PayoutRepository,
)
from app.modules.payments.schemas import (
    DriverPayoutMethodRead,
    DriverPayoutRead,
    ManualPayoutBatchPrepareRequest,
    ManualPayoutBatchRead,
    ManualPayoutSettleRequest,
    PayoutCancelRequest,
    PayoutCreateRequest,
    PayoutMethodCreateRequest,
    PayoutMethodVerifyRequest,
)
from app.schemas.pagination import PaginatedResponse
from app.modules.payments.service import (
    PaymentError,
    PaymentGatewayRejectedError,
    PaymentGatewayUncertainError,
    PaymentNotFoundError,
    PaymentStateConflictError,
    PaymentValidationError,
    UnauthorizedPaymentAccessError,
)
from app.modules.users.models import User, UserRole

logger = logging.getLogger(__name__)


class PayoutLeaseError(PaymentError):
    """Raised when a payout submission or reconciliation lease is expired or superseded."""


def build_payout_reference(payout_id: uuid.UUID) -> str:
    """Deterministic RideFlow reference sent to external payout providers."""
    return f"rf_payout_{payout_id.hex}"


async def _append_payout_ledger_entry_and_sync_balance(
    *,
    session: AsyncSession,
    earnings_repo: EarningsRepository,
    balance: DriverBalance,
    entry: DriverLedgerEntry,
    reserved_delta: int = 0,
    settled_delta: int = 0,
) -> bool:
    """
    Append `PAYOUT_RESERVE_DEBIT` or `PAYOUT_RELEASE_CREDIT` idempotently and
    update `DriverBalance` atomically. Returns True if newly inserted.
    """
    existing = await earnings_repo.get_ledger_entry_by_idempotency(
        entry.idempotency_key
    )
    if existing is not None:
        return False
    try:
        async with session.begin_nested():
            await earnings_repo.create_ledger_entry(entry)
    except IntegrityError:
        return False

    balance.available_balance_paise += entry.amount_paise
    balance.reserved_payout_paise += reserved_delta
    balance.settled_payout_paise += settled_delta
    await session.flush()
    return True


async def apply_authoritative_payout_outcome_in_tx(
    *,
    session: AsyncSession,
    earnings_repo: EarningsRepository,
    balance: DriverBalance,
    payout: DriverPayout,
    target_status: Literal["processing", "paid", "failed", "reversed"],
    gateway_payout_id: str | None,
    amount_paise: int | None,
    currency: str | None,
    failure_reason: str | None,
    pg_now: datetime,
    invalidate_submission_lease: bool = True,
    invalidate_reconcile_lease: bool = True,
) -> tuple[
    Literal["applied", "already_terminal", "ignored_out_of_order", "conflicting"],
    str | None,
]:
    """
    Shared authoritative state-transition & ledger-settlement helper for `DriverPayout`.
    Caller MUST hold `DriverProfile -> DriverPayout -> DriverBalance (FOR UPDATE)`.
    Never resets `gateway_submission_started_at`.
    """
    if amount_paise is not None and amount_paise != payout.amount_paise:
        payout.manual_review_required = True
        return (
            "conflicting",
            f"Gateway payout amount mismatch ({amount_paise} != {payout.amount_paise}).",
        )
    if currency is not None and currency.upper() != payout.currency.upper():
        payout.manual_review_required = True
        return (
            "conflicting",
            f"Gateway payout currency mismatch ('{currency}' != '{payout.currency}').",
        )
    if (
        gateway_payout_id is not None
        and payout.gateway_payout_id is not None
        and gateway_payout_id != payout.gateway_payout_id
    ):
        payout.manual_review_required = True
        return (
            "conflicting",
            f"Conflicting gateway_payout_id ('{gateway_payout_id}' != '{payout.gateway_payout_id}').",
        )

    if payout.status in {
        PayoutStatus.FAILED,
        PayoutStatus.REVERSED,
        PayoutStatus.CANCELLED,
    }:
        return (
            "ignored_out_of_order",
            f"Payout is already terminal in '{payout.status.value}' state.",
        )

    if payout.status == PayoutStatus.PENDING or payout.gateway_submission_started_at is None:
        return (
            "ignored_out_of_order",
            f"Payout has not started external gateway submission (status='{payout.status.value}').",
        )

    if payout.status == PayoutStatus.PAID:
        if target_status == "paid":
            return "already_terminal", "Payout is already PAID."
        if target_status == "reversed":
            payout.transition_to(PayoutStatus.REVERSED)
            payout.reversed_at = pg_now
            payout.failure_reason = failure_reason or "Payout reversed by gateway."
            if invalidate_reconcile_lease:
                payout.reconcile_lease_token = None
                payout.reconcile_lease_expires_at = None
            await _append_payout_ledger_entry_and_sync_balance(
                session=session,
                earnings_repo=earnings_repo,
                balance=balance,
                entry=DriverLedgerEntry(
                    driver_profile_id=payout.driver_profile_id,
                    entry_type=LedgerEntryType.PAYOUT_RELEASE_CREDIT,
                    amount_paise=payout.amount_paise,
                    currency=payout.currency,
                    idempotency_key=f"payout_rel:payout:{payout.id}",
                    payout_id=payout.id,
                    description=f"Release credit for reversed payout {payout.id}",
                ),
                settled_delta=-payout.amount_paise,
            )
            return "applied", None
        return (
            "ignored_out_of_order",
            f"Cannot transition PAID payout to '{target_status}'.",
        )

    # payout.status in {PENDING, APPROVED, PROCESSING}
    if target_status == "processing":
        if gateway_payout_id is not None and payout.gateway_payout_id is None:
            payout.gateway_payout_id = gateway_payout_id
        if payout.status == PayoutStatus.APPROVED:
            payout.transition_to(PayoutStatus.PROCESSING)
        if invalidate_reconcile_lease:
            payout.reconcile_lease_token = None
            payout.reconcile_lease_expires_at = None
        return "applied", None

    if target_status == "paid":
        if gateway_payout_id is not None and payout.gateway_payout_id is None:
            payout.gateway_payout_id = gateway_payout_id
        if payout.status == PayoutStatus.APPROVED:
            payout.transition_to(PayoutStatus.PROCESSING)
        payout.transition_to(PayoutStatus.PAID)
        payout.paid_at = pg_now
        payout.next_reconcile_at = None
        if invalidate_submission_lease:
            payout.submission_lease_token = None
            payout.submission_lease_expires_at = None
        if invalidate_reconcile_lease:
            payout.reconcile_lease_token = None
            payout.reconcile_lease_expires_at = None
        # Reservation stays permanently deducted from available_balance_paise;
        # move reserved -> settled atomically once.
        balance.reserved_payout_paise -= payout.amount_paise
        balance.settled_payout_paise += payout.amount_paise
        await session.flush()
        return "applied", None

    # target_status in {"failed", "reversed"} from PENDING/APPROVED/PROCESSING
    if gateway_payout_id is not None and payout.gateway_payout_id is None:
        payout.gateway_payout_id = gateway_payout_id
    if target_status == "reversed":
        if payout.status == PayoutStatus.APPROVED:
            payout.transition_to(PayoutStatus.PROCESSING)
        payout.transition_to(PayoutStatus.REVERSED)
        payout.reversed_at = pg_now
    else:
        payout.transition_to(PayoutStatus.FAILED)
        payout.failed_at = pg_now
    payout.failure_reason = failure_reason
    payout.next_reconcile_at = None
    if invalidate_submission_lease:
        payout.submission_lease_token = None
        payout.submission_lease_expires_at = None
    if invalidate_reconcile_lease:
        payout.reconcile_lease_token = None
        payout.reconcile_lease_expires_at = None

    await _append_payout_ledger_entry_and_sync_balance(
        session=session,
        earnings_repo=earnings_repo,
        balance=balance,
        entry=DriverLedgerEntry(
            driver_profile_id=payout.driver_profile_id,
            entry_type=LedgerEntryType.PAYOUT_RELEASE_CREDIT,
            amount_paise=payout.amount_paise,
            currency=payout.currency,
            idempotency_key=f"payout_rel:payout:{payout.id}",
            payout_id=payout.id,
            description=f"Release reservation for {target_status} payout {payout.id}",
        ),
        reserved_delta=-payout.amount_paise,
    )
    return "applied", None


class PayoutService:
    """Orchestrates payout methods, payout reservations, approvals, and at-most-once submission."""

    def __init__(
        self,
        session: AsyncSession,
        gateway: PayoutGateway | None = None,
    ) -> None:
        self.session = session
        self._gateway = gateway
        self.driver_repo = DriverRepository(session)
        self.earnings_repo = EarningsRepository(session)
        self.payment_repo = PaymentRepository(session)
        self.payout_repo = PayoutRepository(session)

    @property
    def gateway(self) -> PayoutGateway:
        if self._gateway is None:
            self._gateway = get_payout_gateway()
        return self._gateway

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        try:
            yield
            await self.session.commit()
        except Exception:
            await self.session.rollback()
            raise

    @staticmethod
    def _validate_idempotency_key(idempotency_key: str) -> str:
        cleaned = (idempotency_key or "").strip()
        if not cleaned or len(cleaned) > 128:
            raise PaymentValidationError(
                "Idempotency-Key header is required and must be 1..128 characters."
            )
        return cleaned

    @staticmethod
    def _submission_lease_ttl() -> timedelta:
        return timedelta(
            seconds=(
                settings.PAYMENT_GATEWAY_CONNECT_TIMEOUT_SECONDS
                + settings.PAYMENT_GATEWAY_READ_TIMEOUT_SECONDS
                + 5.0
            )
        )

    # ------------------------------------------------------------------
    # Payout Methods (Driver & Admin Verification)
    # ------------------------------------------------------------------
    async def add_payout_method(
        self,
        *,
        current_user: User,
        payload: PayoutMethodCreateRequest,
    ) -> DriverPayoutMethodRead:
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError("Driver role required.")
        profile_meta = await self.driver_repo.get_by_user_id(current_user.id)
        if profile_meta is None:
            raise PaymentNotFoundError("Driver profile not found.")

        provider_val = (
            PayoutProvider.FAKE
            if (settings.PAYOUT_PROVIDER or "disabled") == "fake"
            else PayoutProvider.BANK_TRANSFER
        )
        async with self._transaction():
            profile = await self.driver_repo.get_by_id_for_update(profile_meta.id)
            assert profile is not None
            if payload.is_primary:
                await self.payout_repo.clear_primary_methods_for_driver(profile.id)

            token = (
                f"fa_fake_{uuid.uuid4().hex[:14]}"
                if provider_val == PayoutProvider.FAKE
                else None
            )
            method = DriverPayoutMethod(
                driver_profile_id=profile.id,
                method_type=payload.method_type,
                provider=provider_val,
                masked_account=payload.masked_account,
                account_holder_name=payload.account_holder_name,
                provider_fund_account_token=token,
                verification_status=PayoutMethodVerificationStatus.PENDING,
                is_primary=payload.is_primary,
                is_active=True,
            )
            await self.payout_repo.create_method(method)
            await self.session.refresh(method)
            return DriverPayoutMethodRead.model_validate(method)

    async def list_payout_methods(
        self, *, current_user: User
    ) -> list[DriverPayoutMethodRead]:
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError("Driver role required.")
        profile = await self.driver_repo.get_by_user_id(current_user.id)
        if profile is None:
            raise PaymentNotFoundError("Driver profile not found.")
        rows = await self.payout_repo.list_methods_for_driver(profile.id)
        return [DriverPayoutMethodRead.model_validate(r) for r in rows]

    async def set_primary_payout_method(
        self, *, current_user: User, method_id: uuid.UUID
    ) -> DriverPayoutMethodRead:
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError("Driver role required.")
        profile_meta = await self.driver_repo.get_by_user_id(current_user.id)
        if profile_meta is None:
            raise PaymentNotFoundError("Driver profile not found.")

        async with self._transaction():
            profile = await self.driver_repo.get_by_id_for_update(profile_meta.id)
            assert profile is not None
            method = await self.payout_repo.get_method_by_id_for_update(method_id)
            if method is None:
                raise PaymentNotFoundError("Payout method not found.")
            if method.driver_profile_id != profile.id:
                raise UnauthorizedPaymentAccessError(
                    "Not authorized to modify this payout method."
                )
            if not method.is_active:
                raise PaymentStateConflictError(
                    "Cannot set an inactive payout method as primary."
                )
            await self.payout_repo.clear_primary_methods_for_driver(profile.id)
            method.is_primary = True
            await self.session.flush()
            await self.session.refresh(method)
            return DriverPayoutMethodRead.model_validate(method)

    async def deactivate_payout_method(
        self, *, current_user: User, method_id: uuid.UUID
    ) -> DriverPayoutMethodRead:
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError("Driver role required.")
        profile_meta = await self.driver_repo.get_by_user_id(current_user.id)
        if profile_meta is None:
            raise PaymentNotFoundError("Driver profile not found.")

        async with self._transaction():
            profile = await self.driver_repo.get_by_id_for_update(profile_meta.id)
            assert profile is not None
            method = await self.payout_repo.get_method_by_id_for_update(method_id)
            if method is None:
                raise PaymentNotFoundError("Payout method not found.")
            if method.driver_profile_id != profile.id:
                raise UnauthorizedPaymentAccessError(
                    "Not authorized to deactivate this payout method."
                )
            if await self.payout_repo.has_active_payout_for_method(method.id):
                raise PaymentStateConflictError(
                    "Cannot deactivate payout method with active pending/processing payouts."
                )
            method.is_active = False
            method.is_primary = False
            await self.session.flush()
            await self.session.refresh(method)
            return DriverPayoutMethodRead.model_validate(method)

    async def admin_verify_payout_method(
        self,
        *,
        current_user: User,
        method_id: uuid.UUID,
        payload: PayoutMethodVerifyRequest,
    ) -> DriverPayoutMethodRead:
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        async with self._transaction():
            method = await self.payout_repo.get_method_by_id_for_update(method_id)
            if method is None:
                raise PaymentNotFoundError("Payout method not found.")
            if not method.is_active:
                raise PaymentStateConflictError(
                    "Cannot verify an inactive payout method."
                )
            before_state = {
                "verification_status": method.verification_status.value,
                "is_active": method.is_active,
                "driver_profile_id": str(method.driver_profile_id),
            }
            method.verification_status = payload.status
            if (
                method.provider == PayoutProvider.BANK_TRANSFER
                and payload.status == PayoutMethodVerificationStatus.VERIFIED
                and not method.provider_fund_account_token
            ):
                method.provider_fund_account_token = f"bank_manual_{method.id.hex[:14]}"
            await self.session.flush()
            from app.modules.payments.audit import record_financial_audit_log_in_tx

            await record_financial_audit_log_in_tx(
                self.session,
                admin_user_id=current_user.id,
                action="verify_payout_method",
                entity_type="driver_payout_method",
                entity_id=method.id,
                idempotency_key=f"verify_pm:{method.id}:{uuid.uuid4().hex[:16]}",
                reason=f"Admin updated payout method verification status to '{payload.status.value}'",
                before_state=before_state,
                after_state={
                    "verification_status": method.verification_status.value,
                    "is_active": method.is_active,
                },
            )
            await self.session.refresh(method)
            return DriverPayoutMethodRead.model_validate(method)

    # ------------------------------------------------------------------
    # Payout Request & Atomic Reservation
    # ------------------------------------------------------------------
    async def request_payout(
        self,
        *,
        current_user: User,
        idempotency_key: str,
        payload: PayoutCreateRequest,
    ) -> tuple[DriverPayoutRead, bool]:
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError("Driver role required.")
        idem_key = self._validate_idempotency_key(idempotency_key)
        profile_meta = await self.driver_repo.get_by_user_id(current_user.id)
        if profile_meta is None:
            raise PaymentNotFoundError("Driver profile not found.")

        async with self._transaction():
            profile = await self.driver_repo.get_by_id_for_update(profile_meta.id)
            assert profile is not None
            balance = await self.earnings_repo.get_or_create_balance_for_update(
                profile.id, currency=settings.PAYOUT_CURRENCY
            )

            existing = await self.payout_repo.get_by_driver_idempotency(
                profile.id, idem_key
            )
            if existing is not None:
                if existing.amount_paise != payload.amount_paise:
                    raise PaymentStateConflictError(
                        "Idempotency-Key reused with a different payout amount."
                    )
                if (
                    payload.payout_method_id is not None
                    and existing.payout_method_id != payload.payout_method_id
                ):
                    raise PaymentStateConflictError(
                        "Idempotency-Key reused with a different payout method."
                    )
                return DriverPayoutRead.model_validate(existing), False

            if payload.amount_paise < settings.PAYOUT_MIN_AMOUNT_PAISE:
                raise PaymentValidationError(
                    f"Minimum payout amount is {settings.PAYOUT_MIN_AMOUNT_PAISE} paise."
                )

            method: DriverPayoutMethod | None = None
            if payload.payout_method_id is not None:
                method = await self.payout_repo.get_method_by_id(
                    payload.payout_method_id
                )
            else:
                methods = await self.payout_repo.list_methods_for_driver(profile.id)
                method = next((m for m in methods if m.is_primary), None)

            if method is None:
                raise PaymentNotFoundError("Payout method not found.")
            if method.driver_profile_id != profile.id:
                raise UnauthorizedPaymentAccessError(
                    "Payout method does not belong to this driver."
                )
            if not method.is_active:
                raise PaymentStateConflictError("Payout method is inactive.")
            if method.verification_status != PayoutMethodVerificationStatus.VERIFIED:
                raise PaymentStateConflictError("Payout method is not verified.")

            entries = await self.earnings_repo.list_all_ledger_entries_for_driver(
                profile.id
            )
            payouts = await self.earnings_repo.list_payouts_for_driver(profile.id)
            snap = compute_driver_balance_snapshot(
                entries, payouts, pending_earnings_paise=balance.pending_earnings_paise
            )
            if snap.deficit_paise > 0 or snap.available_balance_paise < payload.amount_paise:
                raise PaymentStateConflictError(
                    "Insufficient available balance for requested payout."
                )

            payout = DriverPayout(
                driver_profile_id=profile.id,
                payout_method_id=method.id,
                initiated_by_user_id=current_user.id,
                provider=method.provider,
                status=PayoutStatus.PENDING,
                amount_paise=payload.amount_paise,
                currency=settings.PAYOUT_CURRENCY,
                idempotency_key=idem_key,
            )
            await self.payout_repo.create_payout(payout)
            await _append_payout_ledger_entry_and_sync_balance(
                session=self.session,
                earnings_repo=self.earnings_repo,
                balance=balance,
                entry=DriverLedgerEntry(
                    driver_profile_id=profile.id,
                    entry_type=LedgerEntryType.PAYOUT_RESERVE_DEBIT,
                    amount_paise=-payload.amount_paise,
                    currency=settings.PAYOUT_CURRENCY,
                    idempotency_key=f"payout_res:payout:{payout.id}",
                    payout_id=payout.id,
                    created_by_user_id=current_user.id,
                    description=f"Balance reservation for payout {payout.id}",
                ),
                reserved_delta=payload.amount_paise,
            )
            await self.session.refresh(payout)
            return DriverPayoutRead.model_validate(payout), True

    # ------------------------------------------------------------------
    # Admin Approval & At-Most-Once Gateway Submission
    # ------------------------------------------------------------------
    async def approve_and_submit_payout(
        self,
        *,
        current_user: User,
        payout_id: uuid.UUID,
        simulate_crash_before_http: bool = False,
        simulate_crash_after_http: bool = False,
    ) -> DriverPayoutRead:
        """
        Approve a `PENDING` payout (or recover an uncertain submission) and
        submit to `PayoutGateway` with strict at-most-once `create_payout`.
        """
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")

        payout_meta = await self.payout_repo.get_payout_by_id(payout_id)
        if payout_meta is None:
            raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")

        gw = self.gateway
        lease_token = uuid.uuid4()
        lease_ttl = self._submission_lease_ttl()
        action_mode: Literal["return", "submit_create", "recover_lookup"] = "submit_create"
        immediate_read: DriverPayoutRead | None = None
        amount_paise = 0
        currency = settings.PAYOUT_CURRENCY
        fund_token = ""
        attempt_number = 1

        # Tx 1: Lock DriverProfile -> DriverPayout -> DriverBalance, mark submission, claim lease
        async with self._transaction():
            await self.driver_repo.get_by_id_for_update(payout_meta.driver_profile_id)
            payout = await self.payout_repo.get_payout_by_id_for_update(payout_id)
            if payout is None:
                raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")
            balance = await self.earnings_repo.get_or_create_balance_for_update(
                payout.driver_profile_id, currency=payout.currency
            )
            pg_now = await self.payment_repo.get_db_now()

            if payout.status == PayoutStatus.PAID:
                immediate_read = DriverPayoutRead.model_validate(payout)
                action_mode = "return"
            elif payout.status in {
                PayoutStatus.FAILED,
                PayoutStatus.REVERSED,
                PayoutStatus.CANCELLED,
            }:
                raise PaymentStateConflictError(
                    f"Payout in '{payout.status.value}' state cannot be approved."
                )
            elif payout.gateway_submission_started_at is not None:
                # Marker already set -> NEVER call create_payout again!
                if payout.gateway_payout_id is not None:
                    immediate_read = DriverPayoutRead.model_validate(payout)
                    action_mode = "return"
                else:
                    if (
                        payout.submission_lease_token is not None
                        and payout.submission_lease_expires_at is not None
                        and payout.submission_lease_expires_at > pg_now
                    ):
                        raise PaymentStateConflictError(
                            "Payout submission/recovery is already in progress."
                        )
                    if (
                        payout.reconcile_lease_token is not None
                        and payout.reconcile_lease_expires_at is not None
                        and payout.reconcile_lease_expires_at > pg_now
                    ):
                        raise PaymentStateConflictError(
                            "Payout reconciliation is currently in progress."
                        )
                    attempts = await self.payout_repo.list_attempts_for_payout(payout.id)
                    if attempts:
                        cooldown_until = attempts[-1].created_at + timedelta(
                            seconds=settings.PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS
                        )
                        if pg_now < cooldown_until:
                            raise PaymentStateConflictError(
                                "Previous payout submission outcome is uncertain; "
                                "retry read-only lookup after cooldown."
                            )
                    attempt_number = (attempts[-1].attempt_number + 1) if attempts else 1
                    payout.submission_lease_token = lease_token
                    payout.submission_lease_expires_at = pg_now + lease_ttl
                    await self.payout_repo.create_attempt(
                        DriverPayoutAttempt(
                            payout_id=payout.id,
                            attempt_number=attempt_number,
                            status=PaymentAttemptStatus.INITIATED,
                        )
                    )
                    amount_paise = payout.amount_paise
                    currency = payout.currency
                    action_mode = "recover_lookup"
            else:
                method = await self.payout_repo.get_method_by_id(payout.payout_method_id)
                if (
                    method is None
                    or not method.is_active
                    or method.verification_status != PayoutMethodVerificationStatus.VERIFIED
                    or (
                        not method.provider_fund_account_token
                        and method.provider != PayoutProvider.BANK_TRANSFER
                    )
                ):
                    raise PaymentStateConflictError(
                        "Payout method is missing, inactive, or unverified."
                    )
                prev_status = payout.status.value
                if payout.status == PayoutStatus.PENDING:
                    payout.transition_to(PayoutStatus.APPROVED)
                    payout.approved_by_user_id = current_user.id
                    payout.approved_at = pg_now
                if payout.status == PayoutStatus.APPROVED:
                    payout.transition_to(PayoutStatus.PROCESSING)

                payout.gateway_submission_started_at = pg_now
                payout.submission_lease_token = lease_token
                payout.submission_lease_expires_at = pg_now + lease_ttl
                await self.payout_repo.create_attempt(
                    DriverPayoutAttempt(
                        payout_id=payout.id,
                        attempt_number=1,
                        status=PaymentAttemptStatus.INITIATED,
                    )
                )
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=current_user.id,
                    action="approve_payout",
                    entity_type="driver_payout",
                    entity_id=payout.id,
                    idempotency_key=f"approve_payout:{payout.id}",
                    reason="Admin approved and submitted driver payout to gateway",
                    before_state={
                        "status": prev_status,
                        "amount_paise": payout.amount_paise,
                        "approved_by_user_id": None,
                    },
                    after_state={
                        "status": payout.status.value,
                        "amount_paise": payout.amount_paise,
                        "approved_by_user_id": str(current_user.id),
                    },
                )
                from app.modules.notifications.events import emit_payout_event_in_tx

                drv_profile = await self.driver_repo.get_by_id(payout.driver_profile_id)
                if drv_profile is not None:
                    await emit_payout_event_in_tx(
                        self.session,
                        driver_user_id=drv_profile.user_id,
                        payout_id=payout.id,
                        amount_paise=payout.amount_paise,
                        currency=payout.currency,
                        event_type="payout.initiated",
                    )
                amount_paise = payout.amount_paise
                currency = payout.currency
                fund_token = (
                    method.provider_fund_account_token
                    or f"bank_manual_{method.id.hex[:14]}"
                )
                action_mode = "submit_create"

        if action_mode == "return":
            assert immediate_read is not None
            return immediate_read

        ref_id = build_payout_reference(payout_id)
        gw_result: GatewayPayoutResult | None = None
        gw_rejected: GatewayRejectedError | None = None
        gw_uncertain: GatewayUncertainOutcomeError | None = None
        lookup_empty = False
        lookup_multiple = False

        # External Gateway Phase (Zero DB Locks Held)
        if action_mode == "submit_create":
            if simulate_crash_before_http:
                raise RuntimeError("Simulated crash after Tx 1 marker commit before HTTP.")
            try:
                gw_result = await gw.create_payout(
                    amount_paise=amount_paise,
                    currency=currency,
                    reference_id=ref_id,
                    fund_account_token=fund_token,
                )
            except GatewayRejectedError as exc:
                gw_rejected = exc
            except GatewayUncertainOutcomeError as exc:
                gw_uncertain = exc
            if simulate_crash_after_http:
                raise RuntimeError("Simulated crash after HTTP create_payout before Tx 2.")
        else:
            try:
                matches = await gw.fetch_payout_by_reference(reference_id=ref_id)
                if len(matches) == 1:
                    gw_result = matches[0]
                elif len(matches) > 1:
                    lookup_multiple = True
                else:
                    lookup_empty = True
            except GatewayRejectedError as exc:
                gw_rejected = exc
            except GatewayUncertainOutcomeError as exc:
                gw_uncertain = exc

        # Tx 2: Fenced Lease Validation & Atomic Persistence
        post_tx_error: Exception | None = None
        result_read: DriverPayoutRead | None = None

        async with self._transaction():
            await self.driver_repo.get_by_id_for_update(payout_meta.driver_profile_id)
            payout = await self.payout_repo.get_payout_by_id_for_update(payout_id)
            assert payout is not None
            balance = await self.earnings_repo.get_or_create_balance_for_update(
                payout.driver_profile_id, currency=payout.currency
            )
            pg_now = await self.payment_repo.get_db_now()

            if (
                payout.submission_lease_token != lease_token
                or payout.submission_lease_expires_at is None
                or payout.submission_lease_expires_at <= pg_now
            ):
                if payout.status in {
                    PayoutStatus.PAID,
                    PayoutStatus.FAILED,
                    PayoutStatus.REVERSED,
                }:
                    result_read = DriverPayoutRead.model_validate(payout)
                else:
                    raise PayoutLeaseError(
                        "Payout submission lease expired or was superseded before commit."
                    )
            else:
                payout.submission_lease_token = None
                payout.submission_lease_expires_at = None

                if gw_result is not None:
                    target_st: Literal["processing", "paid", "failed", "reversed"] = (
                        "paid"
                        if gw_result.status == "processed"
                        else (
                            "reversed"
                            if gw_result.status == "reversed"
                            else ("failed" if gw_result.status == "failed" else "processing")
                        )
                    )
                    outcome, detail = await apply_authoritative_payout_outcome_in_tx(
                        session=self.session,
                        earnings_repo=self.earnings_repo,
                        balance=balance,
                        payout=payout,
                        target_status=target_st,
                        gateway_payout_id=gw_result.payout_id,
                        amount_paise=gw_result.amount_paise,
                        currency=gw_result.currency,
                        failure_reason=None if target_st in {"processing", "paid"} else "Gateway payout failed.",
                        pg_now=pg_now,
                    )
                    await self.payout_repo.create_attempt(
                        DriverPayoutAttempt(
                            payout_id=payout.id,
                            attempt_number=attempt_number + 1,
                            gateway_payout_id=gw_result.payout_id,
                            status=(
                                PaymentAttemptStatus.SUCCEEDED
                                if outcome in {"applied", "already_terminal"}
                                and target_st in {"processing", "paid"}
                                else PaymentAttemptStatus.FAILED
                            ),
                            error_code=None if outcome != "conflicting" else "PAYOUT_CONFLICT",
                            error_description=detail,
                            raw_response_sanitized=gw_result.sanitized_response,
                        )
                    )
                    if outcome == "conflicting":
                        from app.modules.notifications.events import (
                            emit_admin_alert_in_tx,
                        )

                        await emit_admin_alert_in_tx(
                            self.session,
                            event_type="alert.payout_manual_review",
                            idempotency_key=f"alert.payout_mr:{payout.id}",
                            context={"payout_id": str(payout.id)},
                            source_entity_type="driver_payout",
                            source_entity_id=str(payout.id),
                        )
                        post_tx_error = PaymentStateConflictError(
                            detail or "Payout conflict."
                        )
                    else:
                        if outcome == "applied" and payout.status in {
                            PayoutStatus.PAID,
                            PayoutStatus.FAILED,
                            PayoutStatus.REVERSED,
                        }:
                            from app.modules.notifications.events import (
                                emit_admin_alert_in_tx,
                                emit_payout_event_in_tx,
                            )

                            drv_p = await self.driver_repo.get_by_id(
                                payout.driver_profile_id
                            )
                            if drv_p is not None:
                                await emit_payout_event_in_tx(
                                    self.session,
                                    driver_user_id=drv_p.user_id,
                                    payout_id=payout.id,
                                    amount_paise=payout.amount_paise,
                                    currency=payout.currency,
                                    event_type=(
                                        "payout.paid"
                                        if payout.status == PayoutStatus.PAID
                                        else "payout.failed"
                                    ),
                                )
                            if payout.status in {
                                PayoutStatus.FAILED,
                                PayoutStatus.REVERSED,
                            }:
                                await emit_admin_alert_in_tx(
                                    self.session,
                                    event_type="alert.payout_failed",
                                    idempotency_key=f"alert.payout_failed:{payout.id}",
                                    context={"payout_id": str(payout.id)},
                                    source_entity_type="driver_payout",
                                    source_entity_id=str(payout.id),
                                )
                        result_read = DriverPayoutRead.model_validate(payout)
                elif gw_rejected is not None:
                    await apply_authoritative_payout_outcome_in_tx(
                        session=self.session,
                        earnings_repo=self.earnings_repo,
                        balance=balance,
                        payout=payout,
                        target_status="failed",
                        gateway_payout_id=None,
                        amount_paise=None,
                        currency=None,
                        failure_reason=gw_rejected.error_description,
                        pg_now=pg_now,
                    )
                    await self.payout_repo.create_attempt(
                        DriverPayoutAttempt(
                            payout_id=payout.id,
                            attempt_number=attempt_number + 1,
                            status=PaymentAttemptStatus.FAILED,
                            error_code=gw_rejected.error_code,
                            error_description=gw_rejected.error_description,
                            raw_response_sanitized=gw_rejected.sanitized_response,
                        )
                    )
                    from app.modules.notifications.events import (
                        emit_admin_alert_in_tx,
                        emit_payout_event_in_tx,
                    )

                    drv_rej = await self.driver_repo.get_by_id(payout.driver_profile_id)
                    if drv_rej is not None:
                        await emit_payout_event_in_tx(
                            self.session,
                            driver_user_id=drv_rej.user_id,
                            payout_id=payout.id,
                            amount_paise=payout.amount_paise,
                            currency=payout.currency,
                            event_type="payout.failed",
                        )
                    await emit_admin_alert_in_tx(
                        self.session,
                        event_type="alert.payout_failed",
                        idempotency_key=f"alert.payout_failed:{payout.id}",
                        context={"payout_id": str(payout.id)},
                        source_entity_type="driver_payout",
                        source_entity_id=str(payout.id),
                    )
                    post_tx_error = PaymentGatewayRejectedError(
                        gw_rejected.error_description
                    )
                elif lookup_multiple:
                    payout.manual_review_required = True
                    payout.next_reconcile_at = None
                    from app.modules.notifications.events import emit_admin_alert_in_tx

                    await emit_admin_alert_in_tx(
                        self.session,
                        event_type="alert.payout_manual_review",
                        idempotency_key=f"alert.payout_mr:{payout.id}",
                        context={"payout_id": str(payout.id)},
                        source_entity_type="driver_payout",
                        source_entity_id=str(payout.id),
                    )
                    await self.payout_repo.create_attempt(
                        DriverPayoutAttempt(
                            payout_id=payout.id,
                            attempt_number=attempt_number + 1,
                            status=PaymentAttemptStatus.UNCERTAIN,
                            error_code="MULTIPLE_GATEWAY_PAYOUTS",
                            error_description="Multiple gateway payouts matched deterministic reference.",
                        )
                    )
                    post_tx_error = PaymentStateConflictError(
                        "Multiple gateway payouts matched; manual review required."
                    )
                else:
                    err_code = (
                        "PAYOUT_LOOKUP_EMPTY"
                        if lookup_empty
                        else (gw_uncertain.error_code if gw_uncertain else "UNCERTAIN")
                    )
                    err_desc = (
                        "No gateway payout found yet for submitted reference; retaining reservation."
                        if lookup_empty
                        else (
                            gw_uncertain.error_description
                            if gw_uncertain
                            else "Gateway payout outcome uncertain."
                        )
                    )
                    payout.next_reconcile_at = pg_now + timedelta(
                        seconds=settings.PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS
                    )
                    await self.payout_repo.create_attempt(
                        DriverPayoutAttempt(
                            payout_id=payout.id,
                            attempt_number=attempt_number + 1,
                            status=PaymentAttemptStatus.UNCERTAIN,
                            error_code=err_code,
                            error_description=err_desc,
                            raw_response_sanitized=(
                                gw_uncertain.sanitized_response if gw_uncertain else None
                            ),
                        )
                    )
                    post_tx_error = PaymentGatewayUncertainError(err_desc)

        if post_tx_error is not None:
            raise post_tx_error
        assert result_read is not None
        return result_read

    async def cancel_payout(
        self,
        *,
        current_user: User,
        payout_id: uuid.UUID,
        payload: PayoutCancelRequest | None = None,
    ) -> DriverPayoutRead:
        payout_meta = await self.payout_repo.get_payout_by_id(payout_id)
        if payout_meta is None:
            raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")

        reason = (payload.reason if payload is not None else "Cancelled").strip()

        async with self._transaction():
            profile = await self.driver_repo.get_by_id_for_update(
                payout_meta.driver_profile_id
            )
            assert profile is not None
            payout = await self.payout_repo.get_payout_by_id_for_update(payout_id)
            assert payout is not None
            balance = await self.earnings_repo.get_or_create_balance_for_update(
                payout.driver_profile_id, currency=payout.currency
            )

            if current_user.role == UserRole.ADMIN:
                if payout.status not in {PayoutStatus.PENDING, PayoutStatus.APPROVED}:
                    raise PaymentStateConflictError(
                        f"Payout in '{payout.status.value}' state cannot be cancelled."
                    )
            elif current_user.role == UserRole.DRIVER:
                if profile.user_id != current_user.id:
                    raise UnauthorizedPaymentAccessError(
                        "Not authorized to cancel this payout."
                    )
                if payout.status != PayoutStatus.PENDING:
                    raise PaymentStateConflictError(
                        "Drivers may only cancel payouts in PENDING state."
                    )
            else:
                raise UnauthorizedPaymentAccessError("Not authorized to cancel payouts.")

            if payout.gateway_submission_started_at is not None:
                raise PaymentStateConflictError(
                    "Cannot cancel a payout after external gateway submission started."
                )

            prev_status = payout.status.value
            prev_reserved = balance.reserved_payout_paise
            payout.transition_to(PayoutStatus.CANCELLED)
            payout.failure_reason = reason
            await _append_payout_ledger_entry_and_sync_balance(
                session=self.session,
                earnings_repo=self.earnings_repo,
                balance=balance,
                entry=DriverLedgerEntry(
                    driver_profile_id=payout.driver_profile_id,
                    entry_type=LedgerEntryType.PAYOUT_RELEASE_CREDIT,
                    amount_paise=payout.amount_paise,
                    currency=payout.currency,
                    idempotency_key=f"payout_rel:payout:{payout.id}",
                    payout_id=payout.id,
                    created_by_user_id=current_user.id,
                    description=f"Release reservation for cancelled payout {payout.id}",
                ),
                reserved_delta=-payout.amount_paise,
            )
            if current_user.role == UserRole.ADMIN:
                from app.modules.payments.audit import record_financial_audit_log_in_tx

                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=current_user.id,
                    action="admin_cancel_payout",
                    entity_type="driver_payout",
                    entity_id=payout.id,
                    idempotency_key=f"cancel_payout:{payout.id}",
                    reason=reason,
                    before_state={
                        "status": prev_status,
                        "amount_paise": payout.amount_paise,
                        "reserved_payout_paise": prev_reserved,
                    },
                    after_state={
                        "status": payout.status.value,
                        "amount_paise": payout.amount_paise,
                        "reserved_payout_paise": balance.reserved_payout_paise,
                    },
                )
            await self.session.refresh(payout)
            return DriverPayoutRead.model_validate(payout)

    # ------------------------------------------------------------------
    # Queries (Driver & Admin)
    # ------------------------------------------------------------------
    async def list_driver_payouts(
        self,
        *,
        current_user: User,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[DriverPayoutRead]:
        if current_user.role != UserRole.DRIVER:
            raise UnauthorizedPaymentAccessError("Driver role required.")
        profile = await self.driver_repo.get_by_user_id(current_user.id)
        if profile is None:
            raise PaymentNotFoundError("Driver profile not found.")
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.payout_repo.list_payouts_for_driver_with_total(
            profile.id, limit=bounded_limit, offset=bounded_offset
        )
        return PaginatedResponse[DriverPayoutRead](
            items=[DriverPayoutRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def get_payout(
        self, *, current_user: User, payout_id: uuid.UUID
    ) -> DriverPayoutRead:
        payout = await self.payout_repo.get_payout_by_id(payout_id)
        if payout is None:
            raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")
        if current_user.role != UserRole.ADMIN:
            if current_user.role != UserRole.DRIVER:
                raise UnauthorizedPaymentAccessError("Not authorized to view this payout.")
            profile = await self.driver_repo.get_by_user_id(current_user.id)
            if profile is None or profile.id != payout.driver_profile_id:
                raise UnauthorizedPaymentAccessError("Not authorized to view this payout.")
        return DriverPayoutRead.model_validate(payout)

    async def admin_list_pending_payouts(
        self,
        *,
        current_user: User,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[DriverPayoutRead]:
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.payout_repo.list_pending_payouts_with_total(
            limit=bounded_limit, offset=bounded_offset
        )
        return PaginatedResponse[DriverPayoutRead](
            items=[DriverPayoutRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def admin_list_payouts(
        self,
        *,
        current_user: User,
        status: PayoutStatus | None = None,
        driver_profile_id: uuid.UUID | None = None,
        provider: PayoutProvider | None = None,
        manual_review_required: bool | None = None,
        created_from: datetime | None = None,
        created_to: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> PaginatedResponse[DriverPayoutRead]:
        """Admin-only historical listing of all `DriverPayout` records (`API-032`)."""
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        bounded_limit = max(1, min(limit, 100))
        bounded_offset = max(0, offset)
        rows, total = await self.payout_repo.list_admin_payouts_paginated(
            status=status,
            driver_profile_id=driver_profile_id,
            provider=provider,
            manual_review_required=manual_review_required,
            created_from=created_from,
            created_to=created_to,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        return PaginatedResponse[DriverPayoutRead](
            items=[DriverPayoutRead.model_validate(r) for r in rows],
            total=total,
            limit=bounded_limit,
            offset=bounded_offset,
        )

    async def admin_list_driver_payout_methods(
        self,
        *,
        current_user: User,
        driver_profile_id: uuid.UUID,
    ) -> list[DriverPayoutMethodRead]:
        """Admin-only masked listing of a driver's payout methods (`API-011`)."""
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        profile = await self.driver_repo.get_by_id(driver_profile_id)
        if profile is None:
            raise PaymentNotFoundError(
                f"Driver profile '{driver_profile_id}' not found."
            )
        rows = await self.payout_repo.list_methods_for_driver(
            profile.id, include_inactive=True
        )
        return [DriverPayoutMethodRead.model_validate(r) for r in rows]

    async def admin_prepare_manual_payout_batch(
        self,
        *,
        current_user: User,
        idempotency_key: str,
        payload: ManualPayoutBatchPrepareRequest,
    ) -> ManualPayoutBatchRead:
        """
        Prepare a manual bank-transfer payout batch (`PayoutProvider.BANK_TRANSFER`).
        Transitions eligible `PENDING` payouts to `PROCESSING` via `approve_and_submit_payout`
        without initiating live bank transfers, and records an immutable batch audit log.
        """
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        idem_key = self._validate_idempotency_key(idempotency_key)
        gw = self.gateway
        if gw.provider != PayoutProvider.BANK_TRANSFER:
            raise PaymentStateConflictError(
                "Manual payout batch preparation requires PAYOUT_PROVIDER='bank_transfer'."
            )

        scoped_key = f"manual_batch:{idem_key}"[:160]
        existing_audit = (
            await self.session.execute(
                select(FinancialAuditLog).where(
                    FinancialAuditLog.action == "prepare_manual_payout_batch",
                    FinancialAuditLog.idempotency_key == scoped_key,
                )
            )
        ).scalar_one_or_none()
        if existing_audit is not None:
            after = existing_audit.after_state or {}
            recorded_ids = [uuid.UUID(pid) for pid in (after.get("payout_ids") or [])]
            if payload.payout_ids is not None and set(payload.payout_ids) != set(
                recorded_ids
            ):
                raise PaymentStateConflictError(
                    "Idempotency-Key reused with different payout_ids for manual batch preparation."
                )
            replayed_items: list[DriverPayoutRead] = []
            for pid in recorded_ids:
                row = await self.payout_repo.get_payout_by_id(pid)
                if row is not None:
                    replayed_items.append(DriverPayoutRead.model_validate(row))
            return ManualPayoutBatchRead(
                batch_reference=str(after.get("batch_reference") or f"batch_{idem_key[:40]}"),
                provider=PayoutProvider.BANK_TRANSFER,
                payout_count=len(replayed_items),
                total_amount_paise=sum(p.amount_paise for p in replayed_items),
                items=replayed_items,
            )

        if payload.payout_ids:
            for req_pid in payload.payout_ids:
                row = await self.payout_repo.get_payout_by_id(req_pid)
                if row is None:
                    raise PaymentNotFoundError(f"Payout '{req_pid}' not found.")
                if row.provider != PayoutProvider.BANK_TRANSFER:
                    raise PaymentStateConflictError(
                        f"Payout '{req_pid}' is not a 'bank_transfer' payout."
                    )
                if row.status != PayoutStatus.PENDING:
                    raise PaymentStateConflictError(
                        f"Payout '{req_pid}' is already '{row.status.value}' and cannot be re-batched."
                    )

        candidates = await self.payout_repo.list_pending_bank_transfer_payouts(
            payout_ids=payload.payout_ids,
            limit=payload.limit,
        )
        prepared: list[DriverPayoutRead] = []
        for candidate in candidates:
            try:
                # Re-check pending status right before submitting to avoid double-batching under concurrency
                fresh = await self.payout_repo.get_payout_by_id(candidate.id)
                if fresh is None or fresh.status != PayoutStatus.PENDING:
                    continue
                prepared_item = await self.approve_and_submit_payout(
                    current_user=current_user,
                    payout_id=candidate.id,
                )
                prepared.append(prepared_item)
            except (PaymentStateConflictError, PayoutLeaseError):
                if payload.payout_ids:
                    raise
                continue

        batch_ref = f"batch_{idem_key[:40]}"
        total_amount = sum(p.amount_paise for p in prepared)
        async with self._transaction():
            from app.modules.payments.audit import record_financial_audit_log_in_tx

            existing = (
                await self.session.execute(
                    select(FinancialAuditLog).where(
                        FinancialAuditLog.action == "prepare_manual_payout_batch",
                        FinancialAuditLog.idempotency_key == scoped_key,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                await record_financial_audit_log_in_tx(
                    self.session,
                    admin_user_id=current_user.id,
                    action="prepare_manual_payout_batch",
                    entity_type="payout_batch",
                    entity_id=batch_ref,
                    idempotency_key=scoped_key,
                    reason=(
                        f"Prepared manual bank-transfer batch '{batch_ref}' "
                        f"with {len(prepared)} payout(s)"
                    ),
                    before_state={"requested_count": len(candidates)},
                    after_state={
                        "batch_reference": batch_ref,
                        "payout_count": len(prepared),
                        "total_amount_paise": total_amount,
                        "payout_ids": [str(p.id) for p in prepared],
                    },
                )

        return ManualPayoutBatchRead(
            batch_reference=batch_ref,
            provider=PayoutProvider.BANK_TRANSFER,
            payout_count=len(prepared),
            total_amount_paise=total_amount,
            items=prepared,
        )

    async def admin_settle_manual_payout(
        self,
        *,
        current_user: User,
        payout_id: uuid.UUID,
        idempotency_key: str,
        payload: ManualPayoutSettleRequest,
    ) -> tuple[DriverPayoutRead, bool]:
        """
        Admin-only idempotent recording of final manual bank-batch settlement
        (`paid`, `failed`, or `reversed`) for a `BANK_TRANSFER` payout.
        """
        if current_user.role != UserRole.ADMIN:
            raise UnauthorizedPaymentAccessError("Admin role required.")
        idem_key = self._validate_idempotency_key(idempotency_key)
        if payload.outcome == "paid" and not payload.bank_reference:
            raise PaymentValidationError(
                "bank_reference is required when settling a manual payout as 'paid'."
            )

        payout_meta = await self.payout_repo.get_payout_by_id(payout_id)
        if payout_meta is None:
            raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")

        async with self._transaction():
            await self.driver_repo.get_by_id_for_update(payout_meta.driver_profile_id)
            payout = await self.payout_repo.get_payout_by_id_for_update(payout_id)
            if payout is None:
                raise PaymentNotFoundError(f"Payout '{payout_id}' not found.")
            balance = await self.earnings_repo.get_or_create_balance_for_update(
                payout.driver_profile_id, currency=payout.currency
            )

            scoped_key = f"settle_manual:{payout.id}:{idem_key}"[:160]
            existing_audit = (
                await self.session.execute(
                    select(FinancialAuditLog).where(
                        FinancialAuditLog.action == "settle_manual_payout",
                        FinancialAuditLog.entity_id == str(payout.id),
                        FinancialAuditLog.idempotency_key == scoped_key,
                    )
                )
            ).scalar_one_or_none()
            if existing_audit is not None:
                prev_after = existing_audit.after_state or {}
                if (
                    prev_after.get("outcome") != payload.outcome
                    or prev_after.get("bank_reference") != payload.bank_reference
                    or existing_audit.reason != payload.reason
                ):
                    raise PaymentStateConflictError(
                        "Idempotency-Key reused with different manual settlement parameters."
                    )
                return DriverPayoutRead.model_validate(payout), False

            if payout.provider != PayoutProvider.BANK_TRANSFER:
                raise PaymentStateConflictError(
                    f"Manual settlement is only supported for 'bank_transfer' payouts (got '{payout.provider.value}')."
                )
            if payout.status not in {
                PayoutStatus.APPROVED,
                PayoutStatus.PROCESSING,
                PayoutStatus.PAID,
            }:
                raise PaymentStateConflictError(
                    f"Payout in '{payout.status.value}' state cannot be manually settled."
                )
            if payout.status == PayoutStatus.PAID and payload.outcome != "reversed":
                raise PaymentStateConflictError(
                    "Paid payout can only transition to 'reversed'."
                )

            pg_now = await self.payment_repo.get_db_now()
            before_state = {
                "status": payout.status.value,
                "gateway_payout_id": payout.gateway_payout_id,
                "amount_paise": payout.amount_paise,
            }
            if payload.bank_reference:
                payout.gateway_payout_id = payload.bank_reference

            outcome_kind, detail = await apply_authoritative_payout_outcome_in_tx(
                session=self.session,
                earnings_repo=self.earnings_repo,
                payout=payout,
                balance=balance,
                target_status=payload.outcome,
                gateway_payout_id=payload.bank_reference or payout.gateway_payout_id,
                amount_paise=payout.amount_paise,
                currency=payout.currency,
                failure_reason=(
                    payload.reason if payload.outcome in {"failed", "reversed"} else None
                ),
                pg_now=pg_now,
                invalidate_submission_lease=True,
                invalidate_reconcile_lease=True,
            )
            if outcome_kind == "ignored_out_of_order":
                raise PaymentStateConflictError(
                    detail or "Manual settlement rejected for current payout state."
                )

            attempts = await self.payout_repo.list_attempts_for_payout(payout.id)
            next_num = (attempts[-1].attempt_number + 1) if attempts else 1
            await self.payout_repo.create_attempt(
                DriverPayoutAttempt(
                    payout_id=payout.id,
                    attempt_number=next_num,
                    gateway_payout_id=payload.bank_reference or payout.gateway_payout_id,
                    status=(
                        PaymentAttemptStatus.SUCCEEDED
                        if payload.outcome == "paid"
                        else PaymentAttemptStatus.FAILED
                    ),
                    error_description=(
                        payload.reason if payload.outcome in {"failed", "reversed"} else None
                    ),
                    raw_response_sanitized={
                        "provider": "bank_transfer",
                        "mode": "manual_batch",
                        "outcome": payload.outcome,
                        "bank_reference": payload.bank_reference,
                    },
                )
            )

            from app.modules.payments.audit import record_financial_audit_log_in_tx

            await record_financial_audit_log_in_tx(
                self.session,
                admin_user_id=current_user.id,
                action="settle_manual_payout",
                entity_type="driver_payout",
                entity_id=payout.id,
                idempotency_key=scoped_key,
                reason=payload.reason,
                before_state=before_state,
                after_state={
                    "status": payout.status.value,
                    "outcome": payload.outcome,
                    "bank_reference": payload.bank_reference,
                    "gateway_payout_id": payout.gateway_payout_id,
                },
            )

            from app.modules.notifications.events import emit_payout_event_in_tx

            drv_profile = await self.driver_repo.get_by_id(payout.driver_profile_id)
            if drv_profile is not None:
                event_map = {
                    "paid": "payout.paid",
                    "failed": "payout.failed",
                    "reversed": "payout.reversed",
                }
                await emit_payout_event_in_tx(
                    self.session,
                    driver_user_id=drv_profile.user_id,
                    payout_id=payout.id,
                    amount_paise=payout.amount_paise,
                    currency=payout.currency,
                    event_type=event_map[payload.outcome],
                )

            await self.session.flush()
            await self.session.refresh(payout)
            return DriverPayoutRead.model_validate(payout), True
