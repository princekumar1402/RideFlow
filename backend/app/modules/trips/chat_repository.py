"""
RideFlow — Trip Chat Repository (Milestone 18B.1 / API-039)

Persistence-only access layer for `TripMessage`:
- Idempotent lookup by `(trip_id, sender_user_id, client_message_id)`
- Deterministic cursor-paginated history ordered by `seq ASC`
- Terminal retention `expires_at` stamping and bounded retention purge
"""

from datetime import datetime
import uuid

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.modules.trips.models import Trip, TripMessage, TripStatus
from app.modules.users.models import User, UserRole


class TripChatRepository:
    """Data-access layer for persistent in-trip chat messages."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_idempotency(
        self,
        *,
        trip_id: uuid.UUID,
        sender_user_id: uuid.UUID,
        client_message_id: uuid.UUID,
    ) -> TripMessage | None:
        """Fetch an existing message matching `(trip_id, sender_user_id, client_message_id)`."""
        stmt = (
            select(TripMessage)
            .options(
                selectinload(TripMessage.sender).selectinload(User.passenger_profile),
                selectinload(TripMessage.sender).selectinload(User.driver_profile),
            )
            .where(
                TripMessage.trip_id == trip_id,
                TripMessage.sender_user_id == sender_user_id,
                TripMessage.client_message_id == client_message_id,
            )
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one_or_none()

    async def create_message(
        self,
        *,
        trip_id: uuid.UUID,
        sender_user_id: uuid.UUID,
        sender_role: UserRole,
        body: str,
        seq: int,
        client_message_id: uuid.UUID | None = None,
        expires_at: datetime | None = None,
    ) -> TripMessage:
        """Insert and flush a new `TripMessage`."""
        msg = TripMessage(
            trip_id=trip_id,
            sender_user_id=sender_user_id,
            sender_role=sender_role,
            body=body,
            client_message_id=client_message_id,
            seq=seq,
            expires_at=expires_at,
        )
        self.session.add(msg)
        await self.session.flush()
        stmt = (
            select(TripMessage)
            .options(
                selectinload(TripMessage.sender).selectinload(User.passenger_profile),
                selectinload(TripMessage.sender).selectinload(User.driver_profile),
            )
            .where(TripMessage.id == msg.id)
            .execution_options(populate_existing=True)
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def list_messages_for_trip(
        self,
        *,
        trip_id: uuid.UUID,
        after_seq: int | None = None,
        limit: int = 50,
    ) -> tuple[list[TripMessage], int, bool]:
        """
        Return `(items, latest_seq, has_more)` ordered deterministically by `seq ASC`.
        `after_seq` returns messages strictly after `after_seq` (`seq > after_seq`).
        """
        latest_stmt = select(func.coalesce(func.max(TripMessage.seq), 0)).where(
            TripMessage.trip_id == trip_id
        )
        latest_seq = int((await self.session.execute(latest_stmt)).scalar_one() or 0)

        stmt = (
            select(TripMessage)
            .options(
                selectinload(TripMessage.sender).selectinload(User.passenger_profile),
                selectinload(TripMessage.sender).selectinload(User.driver_profile),
            )
            .where(TripMessage.trip_id == trip_id)
        )
        if after_seq is not None:
            stmt = stmt.where(TripMessage.seq > after_seq)
        stmt = stmt.order_by(TripMessage.seq.asc()).limit(limit + 1)

        rows = list((await self.session.execute(stmt)).scalars().all())
        has_more = len(rows) > limit
        items = rows[:limit]
        return items, latest_seq, has_more

    async def set_expiration_for_trip(
        self,
        *,
        trip_id: uuid.UUID,
        expires_at: datetime,
    ) -> int:
        """Stamp `expires_at` on all messages belonging to a newly terminal Trip."""
        stmt = (
            update(TripMessage)
            .where(TripMessage.trip_id == trip_id)
            .values(expires_at=expires_at)
        )
        result = await self.session.execute(stmt)
        return int(result.rowcount or 0)

    async def count_expired_messages(self, *, cutoff: datetime) -> int:
        """Count chat messages whose terminal trip completed/cancelled at or before `cutoff`."""
        stmt = (
            select(func.count(TripMessage.id))
            .select_from(TripMessage)
            .join(Trip, Trip.id == TripMessage.trip_id)
            .where(
                Trip.status.in_([TripStatus.COMPLETED, TripStatus.CANCELLED]),
                func.coalesce(Trip.completed_at, Trip.cancelled_at) <= cutoff,
            )
        )
        return int((await self.session.execute(stmt)).scalar_one() or 0)

    async def purge_expired_messages(
        self,
        *,
        cutoff: datetime,
        batch_size: int = 1000,
    ) -> int:
        """
        Idempotently delete a bounded batch of `TripMessage` rows whose terminal
        Trip completed/cancelled at or before `cutoff`. Active trips are never purged.
        """
        eligible_ids_stmt = (
            select(TripMessage.id)
            .join(Trip, Trip.id == TripMessage.trip_id)
            .where(
                Trip.status.in_([TripStatus.COMPLETED, TripStatus.CANCELLED]),
                func.coalesce(Trip.completed_at, Trip.cancelled_at) <= cutoff,
            )
            .order_by(TripMessage.created_at.asc(), TripMessage.id.asc())
            .limit(batch_size)
        )
        ids = list((await self.session.execute(eligible_ids_stmt)).scalars().all())
        if not ids:
            return 0

        del_stmt = delete(TripMessage).where(TripMessage.id.in_(ids))
        result = await self.session.execute(del_stmt)
        return int(result.rowcount or 0)
