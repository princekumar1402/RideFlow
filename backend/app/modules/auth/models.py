"""
RideFlow — Authentication Domain Models (Milestone 4, Phase 2)

Defines:
- RefreshToken: Stateful refresh-token persistence model supporting atomic
  token rotation, family-wide revocation, expiration tracking, and lineage
  auditing via `replaced_by_id`.
"""

from datetime import datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.users.models import User


class RefreshToken(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Persistent refresh-token record.

    Security & lifecycle notes:
    - Never stores raw refresh tokens; stores only the 64-char SHA-256 hex hash.
    - `family_id` groups rotated tokens belonging to a single login session so
      reuse detection or logout can atomically revoke the entire token family.
    - `revoked_at` replaces a simple boolean to provide forensic audit timing.
    - `replaced_by_id` optionally records the successor token created on rotation.
    - Deleting the parent User cascades (`ON DELETE CASCADE`) to remove all
      associated refresh tokens at the database level.
    """

    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
        comment="Owner user ID; cascades on user deletion",
    )
    token_hash: Mapped[str] = mapped_column(
        String(64),
        unique=True,
        index=True,
        nullable=False,
        comment="SHA-256 hex digest of the opaque refresh token",
    )
    family_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
        index=True,
        comment="Session family UUID for rotation and reuse revocation",
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True,
        comment="UTC expiration timestamp for the refresh token",
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        comment="UTC timestamp when token was revoked; NULL means active",
    )
    replaced_by_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("refresh_tokens.id", ondelete="SET NULL"),
        nullable=True,
        default=None,
        comment="Optional ID of the successor token issued during rotation",
    )

    # Relationships
    user: Mapped["User"] = relationship(
        "User",
        back_populates="refresh_tokens",
    )
    replaced_by: Mapped["RefreshToken | None"] = relationship(
        "RefreshToken",
        remote_side="RefreshToken.id",
        foreign_keys=[replaced_by_id],
        uselist=False,
    )

    __table_args__ = (
        # Ensure stored token_hash is always a 64-character SHA-256 hex string
        CheckConstraint(
            "token_hash ~ '^[0-9a-f]{64}$'",
            name="token_hash_sha256_hex",
        ),
        # Prevent invalid self-referential replacement cycles
        CheckConstraint(
            "replaced_by_id IS NULL OR replaced_by_id <> id",
            name="not_self_replaced",
        ),
        # Speed up active-family queries during rotation/logout
        Index("ix_refresh_tokens_family_revoked", "family_id", "revoked_at"),
    )

    def __repr__(self) -> str:
        # Never expose token_hash in logs or repr
        status = "revoked" if self.revoked_at is not None else "active"
        return (
            f"<RefreshToken id={self.id} user_id={self.user_id} "
            f"family_id={self.family_id} status={status}>"
        )
