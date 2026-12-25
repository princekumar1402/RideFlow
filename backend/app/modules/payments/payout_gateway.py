"""
RideFlow — Payout Gateway Abstraction & Deterministic Fake Adapter
(Milestone 10, Phase 5A)

Separate from `PaymentGateway` (`payments/gateway.py`).
Supports at-most-once payout submission and read-only recovery via
deterministic `reference_id = f"rf_payout_{payout.id.hex}"`.
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol
import uuid

from app.core.config import Settings, settings
from app.modules.payments.gateway import (
    GatewayRejectedError,
    GatewayUncertainOutcomeError,
    sanitize_gateway_payload,
)
from app.modules.payments.models import PayoutProvider

PayoutSimulationMode = Literal[
    "success",
    "failure",
    "timeout",
    "lost_response",
    "malformed",
    "reversed",
]


@dataclass(frozen=True)
class GatewayPayoutResult:
    """Normalized response for a single external payout entity."""

    payout_id: str
    reference_id: str
    amount_paise: int
    currency: str
    status: str
    sanitized_response: dict[str, Any]


class PayoutGateway(Protocol):
    """Provider-neutral interface for driver payout execution and lookup."""

    provider: PayoutProvider

    async def create_payout(
        self,
        *,
        amount_paise: int,
        currency: str,
        reference_id: str,
        fund_account_token: str,
        mode: str = "IMPS",
    ) -> GatewayPayoutResult:
        """Submit a payout to the external payout provider."""
        ...

    async def fetch_payout(
        self,
        *,
        payout_id: str,
    ) -> GatewayPayoutResult:
        """Fetch a single payout by provider payout ID."""
        ...

    async def fetch_payout_by_reference(
        self,
        *,
        reference_id: str,
    ) -> list[GatewayPayoutResult]:
        """Look up payouts matching RideFlow's deterministic `reference_id`."""
        ...


class FakePayoutGatewayAdapter:
    """
    Deterministic offline payout gateway adapter for local development and tests.
    Never performs real network calls and refuses to initialize in production/staging.
    """

    provider = PayoutProvider.FAKE

    def __init__(
        self,
        *,
        mode: PayoutSimulationMode = "success",
        app_env: str | None = None,
        enabled: bool | None = None,
    ) -> None:
        env = (app_env if app_env is not None else settings.APP_ENV).lower()
        is_enabled = (
            enabled if enabled is not None else settings.PAYOUT_FAKE_GATEWAY_ENABLED
        )
        if env in {"production", "staging"} or not is_enabled:
            raise RuntimeError(
                "FakePayoutGatewayAdapter is disabled in production/staging or by configuration."
            )
        self.mode: PayoutSimulationMode = mode
        self._payouts: dict[str, GatewayPayoutResult] = {}
        self._by_reference: dict[str, list[str]] = {}

    def register_payout(
        self,
        *,
        payout_id: str,
        reference_id: str,
        amount_paise: int,
        currency: str = "INR",
        status: str = "processed",
    ) -> GatewayPayoutResult:
        """Deterministically register a fake payout for test/dev lookups."""
        norm_status = status.strip().lower()
        norm_currency = currency.strip().upper()
        sanitized = sanitize_gateway_payload(
            {
                "id": payout_id,
                "entity": "payout",
                "reference_id": reference_id,
                "amount": amount_paise,
                "currency": norm_currency,
                "status": norm_status,
            }
        ) or {}
        res = GatewayPayoutResult(
            payout_id=payout_id,
            reference_id=reference_id,
            amount_paise=amount_paise,
            currency=norm_currency,
            status=norm_status,
            sanitized_response=sanitized,
        )
        self._payouts[payout_id] = res
        self._by_reference.setdefault(reference_id, []).append(payout_id)
        return res

    async def create_payout(
        self,
        *,
        amount_paise: int,
        currency: str,
        reference_id: str,
        fund_account_token: str,
        mode: str = "IMPS",
    ) -> GatewayPayoutResult:
        if self.mode == "failure":
            raise GatewayRejectedError(
                "Simulated fake payout gateway rejection.",
                error_code="FAKE_PAYOUT_REJECTED",
                sanitized_response={"error": {"code": "FAKE_PAYOUT_REJECTED"}},
            )
        if self.mode == "timeout":
            raise GatewayUncertainOutcomeError(
                "Simulated fake payout gateway timeout.",
                error_code="FAKE_PAYOUT_TIMEOUT",
            )
        if self.mode == "malformed":
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake payout gateway response.",
                error_code="MALFORMED_RESPONSE",
                sanitized_response={"unexpected": "payout_payload"},
            )

        payout_id = f"pout_fake_{uuid.uuid4().hex[:14]}"
        status_val = "reversed" if self.mode == "reversed" else "processed"
        res = self.register_payout(
            payout_id=payout_id,
            reference_id=reference_id,
            amount_paise=amount_paise,
            currency=currency,
            status=status_val,
        )
        if self.mode == "lost_response":
            raise GatewayUncertainOutcomeError(
                "Simulated lost response after fake gateway created payout.",
                error_code="FAKE_PAYOUT_LOST_RESPONSE",
            )
        return res

    async def fetch_payout(
        self,
        *,
        payout_id: str,
    ) -> GatewayPayoutResult:
        if self.mode == "timeout":
            raise GatewayUncertainOutcomeError(
                "Simulated fake payout timeout while fetching payout.",
                error_code="FAKE_PAYOUT_TIMEOUT",
            )
        if self.mode == "malformed":
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake payout response.",
                error_code="MALFORMED_RESPONSE",
            )
        res = self._payouts.get(payout_id)
        if res is None:
            raise GatewayRejectedError(
                f"Fake payout '{payout_id}' not found.",
                error_code="PAYOUT_NOT_FOUND",
            )
        return res

    async def fetch_payout_by_reference(
        self,
        *,
        reference_id: str,
    ) -> list[GatewayPayoutResult]:
        if self.mode == "timeout":
            raise GatewayUncertainOutcomeError(
                "Simulated fake payout timeout while looking up reference.",
                error_code="FAKE_PAYOUT_LOOKUP_TIMEOUT",
            )
        if self.mode == "malformed":
            raise GatewayUncertainOutcomeError(
                "Simulated malformed fake payout lookup response.",
                error_code="MALFORMED_LOOKUP_RESPONSE",
            )
        ids = self._by_reference.get(reference_id, [])
        return [self._payouts[pid] for pid in ids if pid in self._payouts]


class ManualBankTransferPayoutGatewayAdapter:
    """
    Manual bank-batch payout provider (`PayoutProvider.BANK_TRANSFER`).

    Prepares payouts for offline bank-batch settlement (`status="processing"`)
    without initiating any live bank transfer or external network call.
    Final settlement (`paid`, `failed`, or `reversed`) is recorded explicitly
    by an Admin via the manual settlement workflow.
    """

    provider = PayoutProvider.BANK_TRANSFER

    async def create_payout(
        self,
        *,
        amount_paise: int,
        currency: str,
        reference_id: str,
        fund_account_token: str,
        mode: str = "NEFT",
    ) -> GatewayPayoutResult:
        batch_payout_id = f"mbatch_{reference_id}"
        return GatewayPayoutResult(
            payout_id=batch_payout_id,
            reference_id=reference_id,
            amount_paise=amount_paise,
            currency=currency.strip().upper(),
            status="processing",
            sanitized_response={
                "provider": "bank_transfer",
                "mode": "manual_batch",
                "transfer_mode": mode,
                "reference_id": reference_id,
                "payout_id": batch_payout_id,
                "status": "processing",
            },
        )

    async def fetch_payout(
        self,
        *,
        payout_id: str,
    ) -> GatewayPayoutResult:
        ref = payout_id.removeprefix("mbatch_")
        return GatewayPayoutResult(
            payout_id=payout_id,
            reference_id=ref,
            amount_paise=0,
            currency=settings.PAYOUT_CURRENCY,
            status="processing",
            sanitized_response={
                "provider": "bank_transfer",
                "mode": "manual_batch",
                "payout_id": payout_id,
                "reference_id": ref,
                "status": "processing",
            },
        )

    async def fetch_payout_by_reference(
        self,
        *,
        reference_id: str,
    ) -> list[GatewayPayoutResult]:
        batch_payout_id = f"mbatch_{reference_id}"
        return [
            GatewayPayoutResult(
                payout_id=batch_payout_id,
                reference_id=reference_id,
                amount_paise=0,
                currency=settings.PAYOUT_CURRENCY,
                status="processing",
                sanitized_response={
                    "provider": "bank_transfer",
                    "mode": "manual_batch",
                    "payout_id": batch_payout_id,
                    "reference_id": reference_id,
                    "status": "processing",
                },
            )
        ]


def get_payout_gateway(settings_obj: Settings = settings) -> PayoutGateway:
    """Construct the configured `PayoutGateway` adapter from application `Settings`."""
    provider = (settings_obj.PAYOUT_PROVIDER or "disabled").strip().lower()
    if provider == "fake":
        return FakePayoutGatewayAdapter(
            app_env=settings_obj.APP_ENV,
            enabled=settings_obj.PAYOUT_FAKE_GATEWAY_ENABLED,
        )
    if provider == "bank_transfer":
        return ManualBankTransferPayoutGatewayAdapter()
    if provider == "disabled":
        raise RuntimeError(
            "Payout execution is disabled until a production payout provider is configured and approved."
        )
    raise NotImplementedError(
        f"Real payout provider '{provider}' is not integrated yet."
    )
