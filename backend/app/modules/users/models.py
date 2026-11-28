"""
RideFlow — Users Domain Models (Milestone 4, Phase 2)

Defines:
- UserRole: Role enum ('passenger', 'driver', 'admin') mapped as a PostgreSQL ENUM.
- User: Core user identity model with UUID primary key, case-insensitive unique
  email normalization, Argon2id password hash storage, role, active flag,
  and UTC timestamps.
"""

import enum
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Enum, Index, String, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.auth.models import RefreshToken


class UserRole(str, enum.Enum):
    """
    Authorized user roles across the RideFlow platform.
    Values are persisted as lowercase strings in PostgreSQL enum `user_role`.
    """

    PASSENGER = "passenger"
    DRIVER = "driver"
    ADMIN = "admin"


class User(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Core user account entity.

    Security & integrity notes:
    - Emails are normalized (`strip().lower()`) on assignment and protected by
      a case-insensitive functional unique index (`uq_users_email_lower`).
    - Only Argon2id password hashes are stored (`hashed_password`).
    - Deleting a user cascades to their `refresh_tokens` records at the DB level.
    """

    __tablename__ = "users"

    email: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Normalized lowercase user email address",
    )
    hashed_password: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        comment="Argon2id password hash; plaintext passwords are never stored",
    )
    role: Mapped[UserRole] = mapped_column(
        Enum(
            UserRole,
            name="user_role",
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
            native_enum=True,
        ),
        default=UserRole.PASSENGER,
        server_default=text("'passenger'"),
        nullable=False,
        index=True,
        comment="Authoritative user role for RBAC",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
        comment="Account active status; inactive accounts cannot authenticate",
    )

    # Relationships
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        "RefreshToken",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # Enforce case-insensitive email uniqueness at the PostgreSQL engine level
        Index("uq_users_email_lower", func.lower(email), unique=True),
    )

    @validates("email")
    def _normalize_email(self, _key: str, value: str) -> str:
        """Consistently strip whitespace and lowercase email addresses."""
        if not isinstance(value, str):
            raise ValueError("Email must be a string")
        normalized = value.strip().lower()
        if not normalized:
            raise ValueError("Email cannot be empty")
        return normalized

    def __repr__(self) -> str:
        # Never include hashed_password in __repr__
        return (
            f"<User id={self.id} email={self.email!r} "
            f"role={self.role.value} is_active={self.is_active}>"
        )
