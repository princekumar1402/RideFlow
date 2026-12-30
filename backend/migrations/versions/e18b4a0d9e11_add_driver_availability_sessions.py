"""add_driver_availability_sessions

Revision ID: e18b4a0d9e11
Revises: d18b1a0d9e10
Create Date: 2026-12-30 18:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "e18b4a0d9e11"
down_revision: Union[str, None] = "d18b1a0d9e10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    availability_status_enum = postgresql.ENUM(
        "offline",
        "online",
        "on_trip",
        name="driver_availability_status",
        create_type=False,
    )

    op.create_table(
        "driver_availability_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "driver_profile_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            comment="Owning DriverProfile ID",
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="UTC timestamp when driver entered active availability",
        ),
        sa.Column(
            "ended_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="UTC timestamp when driver returned offline (NULL while active)",
        ),
        sa.Column(
            "start_status",
            availability_status_enum,
            nullable=False,
            comment="Availability status at session open ('online' or 'on_trip')",
        ),
        sa.Column(
            "end_status",
            availability_status_enum,
            nullable=True,
            comment="Availability status at session close ('offline')",
        ),
        sa.Column(
            "end_reason",
            sa.String(length=64),
            nullable=True,
            comment="Reason the session closed (e.g. driver_offline, user_deactivated)",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["driver_profile_id"], ["driver_profiles.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "start_status IN ('online', 'on_trip')",
            name="availability_session_start_active",
        ),
        sa.CheckConstraint(
            "ended_at IS NULL OR ended_at >= started_at",
            name="availability_session_end_after_start",
        ),
    )
    op.create_index(
        "uq_driver_open_availability_session",
        "driver_availability_sessions",
        ["driver_profile_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_index(
        "ix_driver_availability_sessions_driver_started",
        "driver_availability_sessions",
        ["driver_profile_id", sa.text("started_at DESC")],
        unique=False,
    )
    op.create_index(
        "ix_driver_availability_sessions_driver_ended",
        "driver_availability_sessions",
        ["driver_profile_id", "ended_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_driver_availability_sessions_driver_ended",
        table_name="driver_availability_sessions",
    )
    op.drop_index(
        "ix_driver_availability_sessions_driver_started",
        table_name="driver_availability_sessions",
    )
    op.drop_index(
        "uq_driver_open_availability_session",
        table_name="driver_availability_sessions",
    )
    op.drop_table("driver_availability_sessions")
