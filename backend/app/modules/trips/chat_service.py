"""
RideFlow — Trip Chat Service (Milestone 18B.1 / API-039)

Implements:
- Strict participant-only authorization (trip passenger or assigned driver)
- Transaction-safe per-trip monotonic `seq` allocation via `Trip FOR UPDATE`
- Idempotent `client_message_id` retries
- Post-commit Redis Pub/Sub broadcast (`trip:chat:{trip_id}`)
- Authorized administrative audit lookup (explicitly gated by `require_admin`)
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import publish_trip_chat_event
from app.modules.drivers.repository import DriverRepository
from app.modules.trips.chat_repository import TripChatRepository
from app.modules.trips.models import Trip, TripMessage, TripStatus
from app.modules.trips.repository import TripRepository
from app.modules.trips.schemas import (
    TripMessageCreate,
    TripMessageListResponse,
    TripMessageRead,
)
from app.modules.trips.service import (
    InvalidTripStateTransitionError,
    TripNotFoundError,
    UnauthorizedTripAccessError,
)
from app.modules.users.models import User, UserRole

logger = logging.getLogger(__name__)

_ACTIVE_CHAT_SEND_STATUSES = frozenset(
    {TripStatus.ACCEPTED, TripStatus.IN_PROGRESS}
)


def _display_name_for_message(msg: TripMessage) -> str | None:
    sender = msg.sender
    if sender is None:
        return None
    if msg.sender_role == UserRole.PASSENGER and sender.passenger_profile is not None:
        return sender.passenger_profile.full_name
    if msg.sender_role == UserRole.DRIVER and sender.driver_profile is not None:
        return sender.driver_profile.full_name
    return None


def _to_message_read(msg: TripMessage) -> TripMessageRead:
    return TripMessageRead(
        id=msg.id,
        trip_id=msg.trip_id,
        sender_user_id=msg.sender_user_id,
        sender_role=msg.sender_role.value,
        sender_display_name=_display_name_for_message(msg),
        body=msg.body,
        client_message_id=msg.client_message_id,
        seq=msg.seq,
        created_at=msg.created_at,
    )


class TripChatService:
    """Service layer for persistent, real-time passenger-driver trip chat."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.trip_repo = TripRepository(session)
        self.driver_repo = DriverRepository(session)
        self.chat_repo = TripChatRepository(session)

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        if self.session.in_transaction():
            try:
                yield
                await self.session.commit()
            except Exception:
                await self.session.rollback()
                raise
        else:
            async with self.session.begin():
                yield

    async def _resolve_participant_role(
        self,
        *,
        current_user: User,
        trip: Trip,
    ) -> UserRole:
        """
        Verify `current_user` is an active participant (`passenger` or assigned
        `driver`) on `trip`. Raises `UnauthorizedTripAccessError` otherwise.
        """
        if not current_user.is_active:
            raise UnauthorizedTripAccessError("Inactive accounts cannot access trip chat.")

        if current_user.role == UserRole.PASSENGER and trip.passenger_id == current_user.id:
            return UserRole.PASSENGER

        if current_user.role == UserRole.DRIVER:
            driver_profile = await self.driver_repo.get_by_id(trip.driver_profile_id)
            if driver_profile is not None and driver_profile.user_id == current_user.id:
                return UserRole.DRIVER

        raise UnauthorizedTripAccessError(
            "You are not a participant of this trip."
        )

    async def list_messages(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        after_seq: int | None = None,
        limit: int = 50,
    ) -> TripMessageListResponse:
        """Return cursor-paginated chat history for an authorized trip participant."""
        trip = await self.trip_repo.get_by_id(trip_id)
        if trip is None:
            raise TripNotFoundError("Trip not found.")

        await self._resolve_participant_role(current_user=current_user, trip=trip)

        items, latest_seq, has_more = await self.chat_repo.list_messages_for_trip(
            trip_id=trip_id,
            after_seq=after_seq,
            limit=limit,
        )
        return TripMessageListResponse(
            trip_id=trip_id,
            items=[_to_message_read(item) for item in items],
            limit=limit,
            after_seq=after_seq,
            latest_seq=latest_seq,
            has_more=has_more,
        )

    async def send_message(
        self,
        *,
        current_user: User,
        trip_id: uuid.UUID,
        payload: TripMessageCreate,
    ) -> tuple[TripMessageRead, bool]:
        """
        Persist a plain-text message inside a locked Trip transaction and publish
        to Redis Pub/Sub only after commit succeeds.

        Returns `(message_read, created_new)`.
        """
        async with self._transaction():
            trip = await self.trip_repo.get_by_id_for_update(trip_id)
            if trip is None:
                raise TripNotFoundError("Trip not found.")

            sender_role = await self._resolve_participant_role(
                current_user=current_user,
                trip=trip,
            )

            if trip.status not in _ACTIVE_CHAT_SEND_STATUSES:
                raise InvalidTripStateTransitionError(
                    f"Cannot send chat messages while trip is '{trip.status.value}'."
                )

            if payload.client_message_id is not None:
                existing = await self.chat_repo.get_by_idempotency(
                    trip_id=trip.id,
                    sender_user_id=current_user.id,
                    client_message_id=payload.client_message_id,
                )
                if existing is not None:
                    return _to_message_read(existing), False

            seq = int(trip.chat_next_seq)
            trip.chat_next_seq = seq + 1

            created = await self.chat_repo.create_message(
                trip_id=trip.id,
                sender_user_id=current_user.id,
                sender_role=sender_role,
                body=payload.body,
                seq=seq,
                client_message_id=payload.client_message_id,
                expires_at=None,
            )
            msg_read = _to_message_read(created)

        # Publish to Redis Pub/Sub strictly AFTER DB commit succeeds
        await publish_trip_chat_event(
            trip_id,
            {
                "type": "chat_message",
                "trip_id": str(trip_id),
                "message": msg_read.model_dump(mode="json"),
            },
        )
        return msg_read, True

    async def admin_audit_trip_messages(
        self,
        *,
        current_admin: User,
        trip_id: uuid.UUID,
        after_seq: int | None = None,
        limit: int = 100,
    ) -> TripMessageListResponse:
        """
        Authorized administrative audit reader (intended strictly for future
        admin-audited dispute/safety workflows; never exposed without `require_admin`).
        """
        if not current_admin.is_active or current_admin.role != UserRole.ADMIN:
            raise UnauthorizedTripAccessError("Active administrator privileges required.")

        trip = await self.trip_repo.get_by_id(trip_id)
        if trip is None:
            raise TripNotFoundError("Trip not found.")

        items, latest_seq, has_more = await self.chat_repo.list_messages_for_trip(
            trip_id=trip_id,
            after_seq=after_seq,
            limit=limit,
        )
        return TripMessageListResponse(
            trip_id=trip_id,
            items=[_to_message_read(item) for item in items],
            limit=limit,
            after_seq=after_seq,
            latest_seq=latest_seq,
            has_more=has_more,
        )
