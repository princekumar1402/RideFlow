"""
RideFlow — M6–M10 Domain Event Notification Integration Helpers
(Milestone 11, Checkpoint 11F Part D)

Centralizes transactional notification enqueueing (`enqueue_in_tx` /
`enqueue_for_admins_in_tx`) for all verified M6–M10 domain events so services
use consistent event types, categories, templates, and deterministic
idempotency keys inside their originating PostgreSQL transactions.
"""

from datetime import datetime
from typing import Any
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.notifications.service import NotificationService
from app.modules.notifications.templates import format_paise
from app.modules.users.models import UserRole


async def emit_ride_requested_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    ride_id: uuid.UUID,
    ride_type: str,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=passenger_id,
        recipient_role=UserRole.PASSENGER,
        event_type="ride.requested",
        idempotency_key=f"ride.requested:{ride_id}",
        context={"ride_id": str(ride_id), "ride_type": ride_type},
        source_entity_type="ride_request",
        source_entity_id=str(ride_id),
    )


async def emit_dispatch_offer_created_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    dispatch_id: uuid.UUID,
    ride_id: uuid.UUID,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type="dispatch.offer_created",
        idempotency_key=f"dispatch.offer_created:{dispatch_id}",
        context={"dispatch_id": str(dispatch_id), "ride_id": str(ride_id)},
        source_entity_type="ride_dispatch",
        source_entity_id=str(dispatch_id),
    )


async def emit_dispatch_cancelled_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    dispatch_id: uuid.UUID,
    ride_id: uuid.UUID,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type="dispatch.cancelled",
        idempotency_key=f"dispatch.cancelled:{dispatch_id}",
        context={"dispatch_id": str(dispatch_id), "ride_id": str(ride_id)},
        source_entity_type="ride_dispatch",
        source_entity_id=str(dispatch_id),
    )


async def emit_dispatch_offer_expired_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    dispatch_id: uuid.UUID,
    ride_id: uuid.UUID,
    attempt_number: int,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type="dispatch.offer_expired",
        idempotency_key=f"dispatch.offer_expired:{dispatch_id}:{attempt_number}",
        context={
            "dispatch_id": str(dispatch_id),
            "ride_id": str(ride_id),
            "attempt_number": attempt_number,
        },
        source_entity_type="ride_dispatch",
        source_entity_id=str(dispatch_id),
    )


async def emit_dispatch_no_drivers_found_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    dispatch_id: uuid.UUID,
    ride_id: uuid.UUID,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=passenger_id,
        recipient_role=UserRole.PASSENGER,
        event_type="dispatch.no_drivers_found",
        idempotency_key=f"dispatch.no_drivers_found:{dispatch_id}",
        context={"dispatch_id": str(dispatch_id), "ride_id": str(ride_id)},
        source_entity_type="ride_dispatch",
        source_entity_id=str(dispatch_id),
    )


async def emit_driver_assigned_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    trip_id: uuid.UUID,
    ride_id: uuid.UUID,
) -> None:
    """Must be called ONLY inside `TripService.accept_trip`."""
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=passenger_id,
        recipient_role=UserRole.PASSENGER,
        event_type="ride.driver_assigned",
        idempotency_key=f"ride.driver_assigned:{trip_id}",
        context={"trip_id": str(trip_id), "ride_id": str(ride_id)},
        source_entity_type="trip",
        source_entity_id=str(trip_id),
    )


async def emit_trip_started_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    driver_user_id: uuid.UUID,
    trip_id: uuid.UUID,
) -> None:
    svc = NotificationService(session)
    ctx = {"trip_id": str(trip_id)}
    for uid, role in (
        (passenger_id, UserRole.PASSENGER),
        (driver_user_id, UserRole.DRIVER),
    ):
        await svc.enqueue_in_tx(
            recipient_user_id=uid,
            recipient_role=role,
            event_type="trip.started",
            idempotency_key=f"trip.started:{trip_id}",
            context=ctx,
            source_entity_type="trip",
            source_entity_id=str(trip_id),
        )


async def emit_trip_completed_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    driver_user_id: uuid.UUID,
    trip_id: uuid.UUID,
    total_amount_paise: int | None = None,
    currency: str = "INR",
) -> None:
    svc = NotificationService(session)
    ctx: dict[str, Any] = {
        "trip_id": str(trip_id),
        "fare_display": format_paise(total_amount_paise, currency),
    }
    if total_amount_paise is not None:
        ctx["amount_paise"] = total_amount_paise
        ctx["currency"] = currency
    for uid, role in (
        (passenger_id, UserRole.PASSENGER),
        (driver_user_id, UserRole.DRIVER),
    ):
        await svc.enqueue_in_tx(
            recipient_user_id=uid,
            recipient_role=role,
            event_type="trip.completed",
            idempotency_key=f"trip.completed:{trip_id}",
            context=ctx,
            source_entity_type="trip",
            source_entity_id=str(trip_id),
        )


async def emit_trip_cancelled_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    driver_user_id: uuid.UUID | None,
    trip_id: uuid.UUID,
    reason: str | None,
) -> None:
    svc = NotificationService(session)
    ctx = {"trip_id": str(trip_id), "reason": reason or "cancelled"}
    recipients: list[tuple[uuid.UUID, UserRole]] = [
        (passenger_id, UserRole.PASSENGER)
    ]
    if driver_user_id is not None:
        recipients.append((driver_user_id, UserRole.DRIVER))
    for uid, role in recipients:
        await svc.enqueue_in_tx(
            recipient_user_id=uid,
            recipient_role=role,
            event_type="trip.cancelled",
            idempotency_key=f"trip.cancelled:{trip_id}",
            context=ctx,
            source_entity_type="trip",
            source_entity_id=str(trip_id),
        )


async def emit_payment_outcome_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    payment_id: uuid.UUID,
    trip_id: uuid.UUID,
    amount_paise: int,
    currency: str,
    succeeded: bool,
    failure_suffix: str | None = None,
) -> None:
    event_type = "payment.succeeded" if succeeded else "payment.failed"
    idem = (
        f"payment.succeeded:{payment_id}"
        if succeeded
        else f"payment.failed:{payment_id}:{failure_suffix or 'failed'}"
    )
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=passenger_id,
        recipient_role=UserRole.PASSENGER,
        event_type=event_type,
        idempotency_key=idem,
        context={
            "payment_id": str(payment_id),
            "trip_id": str(trip_id),
            "amount_paise": amount_paise,
            "currency": currency,
            "amount_display": format_paise(amount_paise, currency),
        },
        source_entity_type="payment",
        source_entity_id=str(payment_id),
    )


async def emit_earnings_credited_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    ledger_entry_id: uuid.UUID,
    trip_id: uuid.UUID | None,
    amount_paise: int,
    currency: str,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type="earnings.credited",
        idempotency_key=f"earnings.credited:{ledger_entry_id}",
        context={
            "ledger_entry_id": str(ledger_entry_id),
            "trip_id": str(trip_id) if trip_id else None,
            "amount_paise": amount_paise,
            "currency": currency,
            "amount_display": format_paise(amount_paise, currency),
        },
        source_entity_type="driver_ledger_entry",
        source_entity_id=str(ledger_entry_id),
    )


async def emit_refund_event_in_tx(
    session: AsyncSession,
    *,
    passenger_id: uuid.UUID,
    refund_id: uuid.UUID,
    payment_id: uuid.UUID,
    amount_paise: int,
    currency: str,
    event_type: str,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=passenger_id,
        recipient_role=UserRole.PASSENGER,
        event_type=event_type,
        idempotency_key=f"{event_type}:{refund_id}",
        context={
            "refund_id": str(refund_id),
            "payment_id": str(payment_id),
            "amount_paise": amount_paise,
            "currency": currency,
            "amount_display": format_paise(amount_paise, currency),
        },
        source_entity_type="refund",
        source_entity_id=str(refund_id),
    )


async def emit_payout_event_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    payout_id: uuid.UUID,
    amount_paise: int,
    currency: str,
    event_type: str,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type=event_type,
        idempotency_key=f"{event_type}:{payout_id}",
        context={
            "payout_id": str(payout_id),
            "amount_paise": amount_paise,
            "currency": currency,
            "amount_display": format_paise(amount_paise, currency),
        },
        source_entity_type="driver_payout",
        source_entity_id=str(payout_id),
    )


async def emit_admin_alert_in_tx(
    session: AsyncSession,
    *,
    event_type: str,
    idempotency_key: str,
    context: dict[str, Any],
    source_entity_type: str,
    source_entity_id: str,
) -> None:
    await NotificationService(session).enqueue_for_admins_in_tx(
        event_type=event_type,
        idempotency_key=idempotency_key,
        context=context,
        source_entity_type=source_entity_type,
        source_entity_id=source_entity_id,
    )


async def emit_driver_kyc_decision_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    driver_profile_id: uuid.UUID,
    event_type: str,
    status: str,
    occurred_at: datetime,
    feedback: str | None = None,
) -> None:
    ctx: dict[str, Any] = {
        "driver_profile_id": str(driver_profile_id),
        "status": status,
    }
    if feedback:
        ctx["feedback"] = feedback.strip()[:300]
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type=event_type,
        idempotency_key=f"{event_type}:{driver_profile_id}:{occurred_at.isoformat()}",
        context=ctx,
        source_entity_type="driver_profile",
        source_entity_id=str(driver_profile_id),
    )


async def emit_kyc_document_decision_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    document_id: uuid.UUID,
    document_category: str,
    version: int,
    event_type: str,
    status: str,
    feedback: str | None = None,
) -> None:
    doc_label = document_category.replace("_", " ").strip() or "document"
    ctx: dict[str, Any] = {
        "document_id": str(document_id),
        "document_category": document_category,
        "document_type": doc_label,
        "status": status,
    }
    if feedback:
        ctx["feedback"] = feedback.strip()[:300]
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type=event_type,
        idempotency_key=f"{event_type}:{document_id}:v{version}",
        context=ctx,
        source_entity_type="kyc_document",
        source_entity_id=str(document_id),
    )


async def emit_vehicle_governance_in_tx(
    session: AsyncSession,
    *,
    driver_user_id: uuid.UUID,
    vehicle_id: uuid.UUID,
    event_type: str,
    status: str,
    occurred_at: datetime,
    feedback: str | None = None,
) -> None:
    ctx: dict[str, Any] = {
        "vehicle_id": str(vehicle_id),
        "status": status,
    }
    if feedback:
        ctx["feedback"] = feedback.strip()[:300]
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=driver_user_id,
        recipient_role=UserRole.DRIVER,
        event_type=event_type,
        idempotency_key=f"{event_type}:{vehicle_id}:{occurred_at.isoformat()}",
        context=ctx,
        source_entity_type="vehicle",
        source_entity_id=str(vehicle_id),
    )


async def emit_passenger_account_governance_in_tx(
    session: AsyncSession,
    *,
    passenger_user_id: uuid.UUID,
    event_type: str,
    status: str,
    occurred_at: datetime,
) -> None:
    await NotificationService(session).enqueue_in_tx(
        recipient_user_id=passenger_user_id,
        recipient_role=UserRole.PASSENGER,
        event_type=event_type,
        idempotency_key=f"{event_type}:{passenger_user_id}:{occurred_at.isoformat()}",
        context={"status": status},
        source_entity_type="user",
        source_entity_id=str(passenger_user_id),
    )
