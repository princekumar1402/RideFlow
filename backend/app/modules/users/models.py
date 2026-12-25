"""
RideFlow — Users Domain Models (Milestone 4 & Milestone 5 Phase 1)

Defines:
- UserRole: Role enum ('passenger', 'driver', 'admin') mapped as a PostgreSQL ENUM.
- User: Core user identity model (authentication and RBAC authority).
- PassengerProfile: Separate 1:1 passenger profile entity holding editable
  rider profile details without bloating the auth User table.
"""

from datetime import datetime
import enum
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import Boolean, CheckConstraint, DateTime, Enum, ForeignKey, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.database.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

if TYPE_CHECKING:
    from app.modules.auth.models import AuthActionToken, RefreshToken
    from app.modules.drivers.models import DriverProfile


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
    - Deleting a user cascades to `refresh_tokens` and `passenger_profiles`.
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
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        comment="UTC timestamp of most recent password reset or password change",
    )
    token_version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
        comment="Monotonic token version for immediate JWT access-token invalidation",
    )
    email_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        comment="UTC timestamp when user verified their email address; NULL if unverified",
    )
    full_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        default=None,
        comment="Optional user display/full name",
    )

    # Relationships
    refresh_tokens: Mapped[list["RefreshToken"]] = relationship(
        "RefreshToken",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    action_tokens: Mapped[list["AuthActionToken"]] = relationship(
        "AuthActionToken",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    passenger_profile: Mapped["PassengerProfile | None"] = relationship(
        "PassengerProfile",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    driver_profile: Mapped["DriverProfile | None"] = relationship(
        "DriverProfile",
        back_populates="user",
        foreign_keys="[DriverProfile.user_id]",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        # Enforce case-insensitive email uniqueness at the PostgreSQL engine level
        Index("uq_users_email_lower", func.lower(email), unique=True),
        CheckConstraint(
            "full_name IS NULL OR char_length(btrim(full_name)) >= 2",
            name="users_full_name_min_length",
        ),
    )

    @validates("full_name")
    def _normalize_full_name(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("full_name must be a string")
        cleaned = value.strip()
        if len(cleaned) < 2 or len(cleaned) > 100:
            raise ValueError("full_name must be between 2 and 100 characters.")
        return cleaned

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


class PassengerProfile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """
    Passenger-specific profile entity (1:1 with `users`).

    Keeps profile attributes separate from auth/RBAC fields on `User`.
    """

    __tablename__ = "passenger_profiles"

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
        comment="Owning User ID (1:1; cascades on user deletion)",
    )
    full_name: Mapped[str] = mapped_column(
        String(100),
        nullable=False,
        comment="Passenger display/full name",
    )
    phone_number: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="Optional unique E.164 phone number",
    )
    emergency_contact_name: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        comment="Optional emergency contact name",
    )
    emergency_contact_phone: Mapped[str | None] = mapped_column(
        String(20),
        nullable=True,
        comment="Optional emergency contact E.164 phone number",
    )
    default_pickup_notes: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
        comment="Optional default pickup instructions for drivers",
    )

    # Relationships
    user: Mapped["User"] = relationship(
        "User",
        back_populates="passenger_profile",
    )

    __table_args__ = (
        CheckConstraint(
            "char_length(btrim(full_name)) >= 2",
            name="full_name_min_length",
        ),
        Index(
            "uq_passenger_profiles_phone_number",
            phone_number,
            unique=True,
            postgresql_where=text("phone_number IS NOT NULL"),
        ),
    )

    @validates("full_name")
    def _normalize_full_name(self, _key: str, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("full_name must be a string")
        cleaned = value.strip()
        if len(cleaned) < 2 or len(cleaned) > 100:
            raise ValueError("full_name must be between 2 and 100 characters.")
        return cleaned

    @validates("phone_number", "emergency_contact_phone")
    def _normalize_phone(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Phone number must be a string")
        return value.strip()

    def __repr__(self) -> str:
        return f"<PassengerProfile id={self.id} user_id={self.user_id}>"
