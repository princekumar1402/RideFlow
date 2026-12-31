"""
RideFlow — Refresh Token Repository (Milestone 4, Phase 3)

Encapsulates async SQLAlchemy data access for `RefreshToken` records,
including row-level locking (`SELECT ... FOR UPDATE`) for atomic rotation.
"""

from datetime import datetime
import uuid

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.auth.models import AuthActionToken, AuthTokenPurpose, RefreshToken


class RefreshTokenRepository:
    """Data-access layer for RefreshToken entities."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        token_hash: str,
        family_id: uuid.UUID,
        expires_at: datetime,
    ) -> RefreshToken:
        """Persist a hashed refresh token record within the active transaction."""
        token = RefreshToken(
            user_id=user_id,
            token_hash=token_hash,
            family_id=family_id,
            expires_at=expires_at,
        )
        self.session.add(token)
        await self.session.flush()
        return token

    async def get_by_hash(self, token_hash: str) -> RefreshToken | None:
        """Fetch a refresh token by its SHA-256 hash without locking."""
        stmt = select(RefreshToken).where(RefreshToken.token_hash == token_hash)
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_by_hash_for_update(self, token_hash: str) -> RefreshToken | None:
        """
        Fetch a refresh token by SHA-256 hash while acquiring a PostgreSQL
        row-level exclusive lock (`SELECT ... FOR UPDATE`) for atomic rotation.
        """
        stmt = (
            select(RefreshToken)
            .where(RefreshToken.token_hash == token_hash)
            .with_for_update()
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def revoke_family(
        self,
        family_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> int:
        """
        Atomically revoke all active tokens belonging to `family_id`.
        Returns the count of newly revoked token rows.
        """
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.family_id == family_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        result = await self.session.execute(stmt)
        return result.rowcount or 0

    async def revoke_all_for_user(
        self,
        user_id: uuid.UUID,
        *,
        revoked_at: datetime,
    ) -> int:
        """
        Atomically revoke all active refresh tokens belonging to `user_id`.
        Does not affect tokens belonging to any other user.
        """
        stmt = (
            update(RefreshToken)
            .where(
                RefreshToken.user_id == user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=revoked_at)
        )
        result = await self.session.execute(stmt)
        return result.rowcount or 0


class AuthActionTokenRepository:
    """Data-access layer for single-use AuthActionToken records."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def create(
        self,
        *,
        user_id: uuid.UUID,
        purpose: AuthTokenPurpose,
        token_hash: str,
        expires_at: datetime,
        encrypted_delivery_token: str | None = None,
    ) -> AuthActionToken:
        token = AuthActionToken(
            user_id=user_id,
            purpose=purpose,
            token_hash=token_hash,
            expires_at=expires_at,
            encrypted_delivery_token=encrypted_delivery_token,
        )
        self.session.add(token)
        await self.session.flush()
        return token

    async def invalidate_unused_for_user(
        self,
        user_id: uuid.UUID,
        purpose: AuthTokenPurpose,
        *,
        used_at: datetime,
    ) -> int:
        """Mark all prior unused tokens of `purpose` for `user_id` as consumed and scrub ciphertext."""
        stmt = (
            update(AuthActionToken)
            .where(
                AuthActionToken.user_id == user_id,
                AuthActionToken.purpose == purpose,
                AuthActionToken.used_at.is_(None),
            )
            .values(used_at=used_at, encrypted_delivery_token=None)
        )
        result = await self.session.execute(stmt)
        return result.rowcount or 0

    async def clear_delivery_token(self, token_id: uuid.UUID) -> None:
        """Scrub ephemeral encrypted delivery ciphertext once delivery completes or terminates."""
        stmt = (
            update(AuthActionToken)
            .where(
                AuthActionToken.id == token_id,
                AuthActionToken.encrypted_delivery_token.is_not(None),
            )
            .values(encrypted_delivery_token=None)
        )
        await self.session.execute(stmt)

    async def get_by_hash_for_update(
        self, token_hash: str
    ) -> AuthActionToken | None:
        """Fetch an AuthActionToken with `SELECT ... FOR UPDATE` for atomic consumption."""
        stmt = (
            select(AuthActionToken)
            .where(AuthActionToken.token_hash == token_hash)
            .with_for_update()
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_latest_unused_for_user(
        self,
        user_id: uuid.UUID,
        purpose: AuthTokenPurpose,
        *,
        now: datetime,
    ) -> AuthActionToken | None:
        """Fetch the most recent unused, unexpired token of `purpose` for `user_id`."""
        stmt = (
            select(AuthActionToken)
            .where(
                AuthActionToken.user_id == user_id,
                AuthActionToken.purpose == purpose,
                AuthActionToken.used_at.is_(None),
                AuthActionToken.expires_at > now,
            )
            .order_by(AuthActionToken.created_at.desc())
            .limit(1)
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()
