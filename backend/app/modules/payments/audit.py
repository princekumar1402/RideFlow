"""
RideFlow — Shared Append-Only Financial Audit Log Helper (M14D.2 / FIN-001)

Provides a single transactional helper for recording immutable `FinancialAuditLog`
entries across all administrative financial mutations. Failures propagate so the
caller's database transaction rolls back atomically.
"""

from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.payments.gateway import sanitize_gateway_payload
from app.modules.payments.models import FinancialAuditLog


def normalize_audit_reason(*, action: str, reason: str | None) -> str:
    """
    Normalize `reason` to satisfy `FinancialAuditLog` CheckConstraint
    `char_length(btrim(reason)) >= 10` and `String(500)`.
    """
    cleaned = (reason or "").strip()
    if len(cleaned) < 10:
        suffix = f": {cleaned}" if cleaned else ""
        cleaned = f"Admin action {action}{suffix}"
    if len(cleaned) < 10:
        cleaned = cleaned.ljust(10, ".")
    return cleaned[:500]


async def record_financial_audit_log_in_tx(
    session: AsyncSession,
    *,
    admin_user_id: uuid.UUID,
    action: str,
    entity_type: str,
    entity_id: str | uuid.UUID,
    idempotency_key: str,
    reason: str | None,
    before_state: dict[str, Any] | None = None,
    after_state: dict[str, Any] | None = None,
    discrepancy_id: uuid.UUID | None = None,
) -> tuple[bool, FinancialAuditLog]:
    """
    Insert an append-only `FinancialAuditLog` row inside the caller's active
    transaction.

    Checks `(action, entity_id, idempotency_key)` first so idempotent replays
    never collide on `uq_fin_audit_logs_action_entity_idem`. Any insertion error
    raises directly so the caller's financial mutation rolls back atomically.
    """
    entity_id_str = str(entity_id)[:64]
    bounded_action = action[:64]
    bounded_entity_type = entity_type[:64]
    bounded_idem = idempotency_key[:160]

    existing = (
        await session.execute(
            select(FinancialAuditLog).where(
                FinancialAuditLog.action == bounded_action,
                FinancialAuditLog.entity_id == entity_id_str,
                FinancialAuditLog.idempotency_key == bounded_idem,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return False, existing

    entry = FinancialAuditLog(
        admin_user_id=admin_user_id,
        action=bounded_action,
        entity_type=bounded_entity_type,
        entity_id=entity_id_str,
        discrepancy_id=discrepancy_id,
        idempotency_key=bounded_idem,
        reason=normalize_audit_reason(action=bounded_action, reason=reason),
        before_state=sanitize_gateway_payload(before_state)
        if before_state is not None
        else None,
        after_state=sanitize_gateway_payload(after_state)
        if after_state is not None
        else None,
    )
    session.add(entry)
    await session.flush()
    return True, entry
