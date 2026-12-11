"""
RideFlow — Milestone 10 Phase 5A Tests:
Provisional Settings, Ledger/Balance/Payout Models, DB Immutability Trigger,
Balance Accounting Helper, Payout State Machine & FakePayoutGatewayAdapter
"""

from datetime import date, datetime, timedelta, timezone
import uuid

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

import app.modules.auth.models  # noqa: F401
from app.core.config import Settings
from app.database.session import async_session_factory
from app.modules.drivers.models import (
    DriverApprovalStatus,
    DriverAvailabilityStatus,
    DriverOnboardingStatus,
    DriverProfile,
)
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
    InvalidPayoutTransitionError,
    LedgerEntryType,
    PaymentAttemptStatus,
    PayoutMethodType,
    PayoutMethodVerificationStatus,
    PayoutProvider,
    PayoutStatus,
    VALID_PAYOUT_TRANSITIONS,
    can_transition_payout,
    compute_driver_balance_snapshot,
    validate_payout_transition,
)
from app.modules.payments.payout_gateway import (
    FakePayoutGatewayAdapter,
    GatewayPayoutResult,
    PayoutGateway,
    get_payout_gateway,
)
from app.modules.users.models import User, UserRole


def _email(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}@rideflow.example.com"


def _phone() -> str:
    num = int(uuid.uuid4().int % 9_000_000_000) + 1_000_000_000
    return f"+1{num}"


def _license() -> str:
    return f"DL105A-{uuid.uuid4().hex[:8].upper()}"


async def _create_driver_fixture(prefix: str) -> tuple[User, DriverProfile, str]:
    email = _email(prefix)
    async with async_session_factory() as session:
        async with session.begin():
            user = User(
                email=email,
                hashed_password="not-used-in-unit-fixture",
                role=UserRole.DRIVER,
                is_active=True,
            )
            session.add(user)
            await session.flush()

            profile = DriverProfile(
                user_id=user.id,
                full_name="Driver M10P5A",
                phone_number=_phone(),
                license_number=_license(),
                license_state="CA",
                license_country="US",
                license_expiry_date=date.today() + timedelta(days=365),
                city="San Francisco",
                onboarding_status=DriverOnboardingStatus.COMPLETED,
                approval_status=DriverApprovalStatus.APPROVED,
                availability_status=DriverAvailabilityStatus.ONLINE,
            )
            session.add(profile)
            await session.flush()
            return user, profile, email


async def _cleanup_drivers(emails: list[str], driver_ids: list[uuid.UUID]) -> None:
    async with async_session_factory() as session:
        async with session.begin():
            if driver_ids:
                # Note: driver_ledger_entries has DB trigger preventing DELETE in normal ops;
                # test cleanup disables only the test rows via session_replication_role?
                # No — test only inserts ledger entries when testing immutability or uses
                # dedicated cleanup if needed. Actually, test_ledger_immutability_trigger
                # uses a dedicated transaction/rollback or disables trigger? Let's keep
                # ledger rows clean by rolling back or not leaving RESTRICT blockers if
                # User is deleted; wait: DriverLedgerEntry has FK driver_profile_id RESTRICT!
                # So in tests that commit DriverLedgerEntry, we either keep the test driver
                # or temporarily disable trigger inside the test's own cleanup?
                # Wait: we don't want to disable triggers in app code, only in test cleanup
                # if needed — OR even better: test DB trigger inside a SAVEPOINT / rolled-back
                # transaction so no committed DriverLedgerEntry blocks User cleanup!
                payout_ids_subq = select(DriverPayout.id).where(
                    DriverPayout.driver_profile_id.in_(driver_ids)
                )
                await session.execute(
                    delete(DriverPayoutAttempt).where(
                        DriverPayoutAttempt.payout_id.in_(payout_ids_subq)
                    )
                )
                await session.execute(
                    delete(DriverPayout).where(
                        DriverPayout.driver_profile_id.in_(driver_ids)
                    )
                )
                await session.execute(
                    delete(DriverPayoutMethod).where(
                        DriverPayoutMethod.driver_profile_id.in_(driver_ids)
                    )
                )
                await session.execute(
                    delete(DriverBalance).where(
                        DriverBalance.driver_profile_id.in_(driver_ids)
                    )
                )
            if emails:
                normalized = [e.strip().lower() for e in emails]
                await session.execute(delete(User).where(User.email.in_(normalized)))


class TestPhase5ASettings:
    def test_phase5a_defaults_bounds_and_prod_restrictions(self) -> None:
        s = Settings()
        assert s.DRIVER_COMMISSION_BPS == 2000
        assert s.PAYOUT_CURRENCY == "INR"
        assert s.PAYOUT_MIN_AMOUNT_PAISE == 10000
        assert s.PAYOUT_MAX_CASH_DEFICIT_PAISE == 100000
        assert s.PAYOUT_REQUIRE_ADMIN_APPROVAL is True
        assert s.PAYOUT_PROVIDER == "fake"
        assert s.PAYOUT_FAKE_GATEWAY_ENABLED is True

        for bad_kw in (
            {"DRIVER_COMMISSION_BPS": -1},
            {"DRIVER_COMMISSION_BPS": 10001},
            {"PAYOUT_CURRENCY": "IN"},
            {"PAYOUT_MIN_AMOUNT_PAISE": 0},
            {"PAYOUT_MAX_CASH_DEFICIT_PAISE": -1},
            {"PAYOUT_PROVIDER": "unknown"},
            {"PAYOUT_RECONCILE_MIN_AGE_SECONDS": -1},
            {"PAYOUT_RECONCILE_UNCERTAIN_COOLDOWN_SECONDS": 0},
            {"PAYOUT_RECONCILE_MAX_ATTEMPTS": 0},
            {"PAYOUT_RECONCILE_BATCH_SIZE": 0},
            {"PAYOUT_RECONCILE_LEASE_TTL_SECONDS": 0},
        ):
            with pytest.raises(ValueError):
                Settings(**bad_kw)

        prod_base = {
            "APP_ENV": "production",
            "DEBUG": False,
            "SECRET_KEY": "a" * 32,
            "DATABASE_URL": "postgresql+asyncpg://u:realpass@localhost/db",
            "PAYMENT_PROVIDER": "razorpay",
            "RAZORPAY_KEY_ID": "rzp_live_123",
            "RAZORPAY_KEY_SECRET": "rzp_live_sec",
            "RAZORPAY_WEBHOOK_SECRET": "whsec_live",
        }
        with pytest.raises(ValueError, match="PAYOUT_FAKE_GATEWAY_ENABLED"):
            Settings(**prod_base, PAYOUT_FAKE_GATEWAY_ENABLED=True, PAYOUT_PROVIDER="bank_transfer")
        with pytest.raises(ValueError, match="PAYOUT_PROVIDER"):
            Settings(**prod_base, PAYOUT_PROVIDER="fake")

        ok_prod = Settings(**prod_base)
        assert ok_prod.PAYOUT_PROVIDER == "disabled"
        assert ok_prod.PAYOUT_FAKE_GATEWAY_ENABLED is False


class TestPayoutStateMachineAndBalanceAccounting:
    def test_payout_state_machine_transitions(self) -> None:
        assert can_transition_payout(PayoutStatus.PENDING, PayoutStatus.APPROVED)
        assert can_transition_payout(PayoutStatus.PENDING, PayoutStatus.CANCELLED)
        assert can_transition_payout(PayoutStatus.APPROVED, PayoutStatus.PROCESSING)
        assert can_transition_payout(PayoutStatus.PROCESSING, PayoutStatus.PAID)
        assert can_transition_payout(PayoutStatus.PROCESSING, PayoutStatus.FAILED)
        assert can_transition_payout(PayoutStatus.PAID, PayoutStatus.REVERSED)
        assert not can_transition_payout(PayoutStatus.FAILED, PayoutStatus.PAID)
        assert not can_transition_payout(PayoutStatus.REVERSED, PayoutStatus.PAID)
        assert not can_transition_payout(PayoutStatus.CANCELLED, PayoutStatus.APPROVED)
        assert VALID_PAYOUT_TRANSITIONS[PayoutStatus.REVERSED] == frozenset()

        p = DriverPayout(
            driver_profile_id=uuid.uuid4(),
            payout_method_id=uuid.uuid4(),
            initiated_by_user_id=uuid.uuid4(),
            provider=PayoutProvider.FAKE,
            status=PayoutStatus.PENDING,
            amount_paise=15000,
            currency="INR",
            idempotency_key="pout-sm-1",
        )
        p.transition_to(PayoutStatus.APPROVED)
        p.transition_to(PayoutStatus.PROCESSING)
        p.transition_to(PayoutStatus.PAID)
        p.transition_to(PayoutStatus.REVERSED)
        assert p.status == PayoutStatus.REVERSED

        with pytest.raises(InvalidPayoutTransitionError):
            validate_payout_transition(PayoutStatus.REVERSED, PayoutStatus.PAID)
        with pytest.raises(InvalidPayoutTransitionError):
            p.transition_to(PayoutStatus.APPROVED)

    def test_balance_accounting_rules_and_deficit(self) -> None:
        d_id = uuid.uuid4()
        m_id = uuid.uuid4()
        u_id = uuid.uuid4()

        def mk_entry(etype: LedgerEntryType, amt: int, key: str) -> DriverLedgerEntry:
            return DriverLedgerEntry(
                driver_profile_id=d_id,
                entry_type=etype,
                amount_paise=amt,
                currency="INR",
                idempotency_key=key,
                description=etype.value,
            )

        def mk_payout(st: PayoutStatus, amt: int, key: str) -> DriverPayout:
            return DriverPayout(
                driver_profile_id=d_id,
                payout_method_id=m_id,
                initiated_by_user_id=u_id,
                provider=PayoutProvider.FAKE,
                status=st,
                amount_paise=amt,
                currency="INR",
                idempotency_key=key,
            )

        # 1. Earn 50000, cash commission -5000, reserve 20000 (PROCESSING)
        entries = [
            mk_entry(LedgerEntryType.TRIP_EARNING_CREDIT, 50000, "e1"),
            mk_entry(LedgerEntryType.CASH_COMMISSION_DEBIT, -5000, "e2"),
            mk_entry(LedgerEntryType.PAYOUT_RESERVE_DEBIT, -20000, "p1-res"),
        ]
        payouts = [mk_payout(PayoutStatus.PROCESSING, 20000, "p1")]
        snap = compute_driver_balance_snapshot(entries, payouts)
        assert snap.lifetime_earned_paise == 45000
        assert snap.available_balance_paise == 25000  # Not double-counted!
        assert snap.reserved_payout_paise == 20000
        assert snap.settled_payout_paise == 0
        assert snap.deficit_paise == 0

        # 2. Payout becomes PAID -> reservation stays deducted, settled=20000, reserved=0
        payouts[0].status = PayoutStatus.PAID
        snap_paid = compute_driver_balance_snapshot(entries, payouts)
        assert snap_paid.available_balance_paise == 25000
        assert snap_paid.reserved_payout_paise == 0
        assert snap_paid.settled_payout_paise == 20000

        # 3. Refund reversal after payout (-30000) -> negative available (-5000) & deficit=5000
        entries.append(mk_entry(LedgerEntryType.REFUND_REVERSAL_DEBIT, -30000, "r1"))
        snap_def = compute_driver_balance_snapshot(entries, payouts)
        assert snap_def.available_balance_paise == -5000
        assert snap_def.deficit_paise == 5000


class TestPhase5ADBModelsAndImmutability:
    @pytest.mark.asyncio
    async def test_models_constraints_cross_driver_method_and_ledger_trigger(self) -> None:
        u1, d1, e1 = await _create_driver_fixture("m10p5a_d1")
        u2, d2, e2 = await _create_driver_fixture("m10p5a_d2")
        try:
            async with async_session_factory() as session:
                async with session.begin():
                    bal = DriverBalance(
                        driver_profile_id=d1.id,
                        currency="INR",
                        lifetime_earned_paise=10000,
                        available_balance_paise=10000,
                    )
                    pm1 = DriverPayoutMethod(
                        driver_profile_id=d1.id,
                        method_type=PayoutMethodType.BANK_ACCOUNT,
                        provider=PayoutProvider.FAKE,
                        masked_account="****1234",
                        account_holder_name="Driver One",
                        provider_fund_account_token="fa_tok_1",
                        verification_status=PayoutMethodVerificationStatus.VERIFIED,
                        is_primary=True,
                        is_active=True,
                    )
                    session.add_all([bal, pm1])
                    await session.flush()

                    pout = DriverPayout(
                        driver_profile_id=d1.id,
                        payout_method_id=pm1.id,
                        initiated_by_user_id=u1.id,
                        provider=PayoutProvider.FAKE,
                        status=PayoutStatus.PENDING,
                        amount_paise=10000,
                        currency="INR",
                        idempotency_key="pout-idem-1",
                        gateway_payout_id="pout_gw_1",
                    )
                    session.add(pout)
                    await session.flush()

                    att = DriverPayoutAttempt(
                        payout_id=pout.id,
                        attempt_number=1,
                        status=PaymentAttemptStatus.INITIATED,
                    )
                    session.add(att)
                    await session.flush()

            # Cross-driver payout method must fail composite FK fk_driver_payouts_method_owner
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            DriverPayout(
                                driver_profile_id=d2.id,
                                payout_method_id=pm1.id,
                                initiated_by_user_id=u2.id,
                                provider=PayoutProvider.FAKE,
                                status=PayoutStatus.PENDING,
                                amount_paise=10000,
                                currency="INR",
                                idempotency_key="pout-cross",
                            )
                        )

            # Duplicate (driver_profile_id, idempotency_key) must fail
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            DriverPayout(
                                driver_profile_id=d1.id,
                                payout_method_id=pm1.id,
                                initiated_by_user_id=u1.id,
                                provider=PayoutProvider.FAKE,
                                status=PayoutStatus.PENDING,
                                amount_paise=10000,
                                currency="INR",
                                idempotency_key="pout-idem-1",
                            )
                        )

            # Duplicate active primary payout method for d1 must fail
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        session.add(
                            DriverPayoutMethod(
                                driver_profile_id=d1.id,
                                method_type=PayoutMethodType.UPI,
                                provider=PayoutProvider.FAKE,
                                masked_account="d***@upi",
                                account_holder_name="Driver One",
                                is_primary=True,
                                is_active=True,
                            )
                        )

            # ON DELETE RESTRICT blocks deleting DriverProfile while DriverBalance/Payout exist
            with pytest.raises(IntegrityError):
                async with async_session_factory() as session:
                    async with session.begin():
                        await session.execute(
                            delete(DriverProfile).where(DriverProfile.id == d1.id)
                        )

            # Test DriverLedgerEntry DB-level append-only trigger (UPDATE & DELETE blocked)
            # Run inside a rolled-back transaction so test driver remains cleanable afterwards.
            async with async_session_factory() as session:
                entry_id = uuid.uuid4()
                await session.execute(
                    text(
                        "INSERT INTO driver_ledger_entries "
                        "(id, driver_profile_id, entry_type, amount_paise, currency, idempotency_key, description) "
                        "VALUES (:id, :dpid, 'trip_earning_credit', 5000, 'INR', :idem, 'test')"
                    ),
                    {"id": entry_id, "dpid": d1.id, "idem": f"trig_{entry_id.hex}"},
                )
                with pytest.raises(DBAPIError, match="append-only and immutable"):
                    await session.execute(
                        text(
                            "UPDATE driver_ledger_entries SET amount_paise = 9999 WHERE id = :id"
                        ),
                        {"id": entry_id},
                    )
                await session.rollback()

            async with async_session_factory() as session:
                entry_id2 = uuid.uuid4()
                await session.execute(
                    text(
                        "INSERT INTO driver_ledger_entries "
                        "(id, driver_profile_id, entry_type, amount_paise, currency, idempotency_key, description) "
                        "VALUES (:id, :dpid, 'trip_earning_credit', 5000, 'INR', :idem, 'test2')"
                    ),
                    {"id": entry_id2, "dpid": d1.id, "idem": f"trig2_{entry_id2.hex}"},
                )
                with pytest.raises(DBAPIError, match="append-only and immutable"):
                    await session.execute(
                        text("DELETE FROM driver_ledger_entries WHERE id = :id"),
                        {"id": entry_id2},
                    )
                await session.rollback()
        finally:
            await _cleanup_drivers([e1, e2], [d1.id, d2.id])


class TestFakePayoutGatewayAdapter:
    @pytest.mark.asyncio
    async def test_fake_payout_gateway_modes_and_prod_guard(self) -> None:
        with pytest.raises(RuntimeError):
            FakePayoutGatewayAdapter(app_env="production", enabled=True)
        with pytest.raises(RuntimeError):
            FakePayoutGatewayAdapter(app_env="staging", enabled=True)
        with pytest.raises(RuntimeError):
            FakePayoutGatewayAdapter(app_env="development", enabled=False)

        gw: PayoutGateway = get_payout_gateway(Settings(PAYOUT_PROVIDER="fake"))
        assert isinstance(gw, FakePayoutGatewayAdapter)

        # success
        res = await gw.create_payout(
            amount_paise=12000,
            currency="INR",
            reference_id="rf_payout_1",
            fund_account_token="fa_1",
        )
        assert isinstance(res, GatewayPayoutResult)
        assert res.status == "processed"
        fetched = await gw.fetch_payout(payout_id=res.payout_id)
        assert fetched.payout_id == res.payout_id

        # lost_response -> registered for lookup, raises uncertain
        gw.mode = "lost_response"
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.create_payout(
                amount_paise=15000,
                currency="INR",
                reference_id="rf_payout_lost",
                fund_account_token="fa_1",
            )
        gw.mode = "success"
        found = await gw.fetch_payout_by_reference(reference_id="rf_payout_lost")
        assert len(found) == 1
        assert found[0].amount_paise == 15000

        # failure / timeout / malformed / reversed
        gw.mode = "failure"
        with pytest.raises(GatewayRejectedError):
            await gw.create_payout(
                amount_paise=1000,
                currency="INR",
                reference_id="rf_fail",
                fund_account_token="fa_1",
            )

        gw.mode = "timeout"
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.create_payout(
                amount_paise=1000,
                currency="INR",
                reference_id="rf_to",
                fund_account_token="fa_1",
            )

        gw.mode = "malformed"
        with pytest.raises(GatewayUncertainOutcomeError):
            await gw.fetch_payout_by_reference(reference_id="rf_mal")

        gw.mode = "reversed"
        rev = await gw.create_payout(
            amount_paise=1000,
            currency="INR",
            reference_id="rf_rev",
            fund_account_token="fa_1",
        )
        assert rev.status == "reversed"
