"""add_dispatch_offer_expiry_and_attempts

Revision ID: f14c3a0d9e06
Revises: e14c2a0d9e05
Create Date: 2026-12-24 23:55:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f14c3a0d9e06"
down_revision: Union[str, None] = "e14c2a0d9e05"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

dispatch_attempt_outcome_enum = postgresql.ENUM(
    "offered",
    "declined",
    "expired",
    "accepted",
    "cancelled",
    name="dispatch_attempt_outcome",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    dispatch_attempt_outcome_enum.create(bind, checkfirst=True)

    op.add_column(
        "ride_dispatches",
        sa.Column(
            "offer_expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="UTC timestamp when current matched driver offer expires",
        ),
    )
    op.create_index(
        "ix_ride_dispatches_matched_offer_expires_at",
        "ride_dispatches",
        ["offer_expires_at"],
        unique=False,
        postgresql_where=sa.text("status = 'matched' AND offer_expires_at IS NOT NULL"),
    )

    op.create_table(
        "ride_dispatch_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ride_request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dispatch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("driver_profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt_number", sa.SmallInteger(), nullable=False),
        sa.Column(
            "outcome",
            dispatch_attempt_outcome_enum,
            server_default=sa.text("'offered'"),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("offered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("responded_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint(
            "attempt_number >= 1 AND attempt_number <= 5",
            name=op.f("ck_ride_dispatch_attempts_attempt_number_range"),
        ),
        sa.ForeignKeyConstraint(
            ["dispatch_id"],
            ["ride_dispatches.id"],
            name=op.f("fk_ride_dispatch_attempts_dispatch_id_ride_dispatches"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["driver_profile_id"],
            ["driver_profiles.id"],
            name=op.f("fk_ride_dispatch_attempts_driver_profile_id_driver_profiles"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["ride_request_id"],
            ["ride_requests.id"],
            name=op.f("fk_ride_dispatch_attempts_ride_request_id_ride_requests"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ride_dispatch_attempts")),
        sa.UniqueConstraint(
            "ride_request_id",
            "attempt_number",
            name="uq_ride_dispatch_attempts_ride_attempt_num",
        ),
        sa.UniqueConstraint(
            "ride_request_id",
            "driver_profile_id",
            name="uq_ride_dispatch_attempts_ride_driver",
        ),
    )
    op.create_index(
        "ix_ride_dispatch_attempts_dispatch_outcome",
        "ride_dispatch_attempts",
        ["dispatch_id", "outcome"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ride_dispatch_attempts_dispatch_outcome",
        table_name="ride_dispatch_attempts",
    )
    op.drop_table("ride_dispatch_attempts")
    op.drop_index(
        "ix_ride_dispatches_matched_offer_expires_at",
        table_name="ride_dispatches",
        postgresql_where=sa.text("status = 'matched' AND offer_expires_at IS NOT NULL"),
    )
    op.drop_column("ride_dispatches", "offer_expires_at")
    dispatch_attempt_outcome_enum.drop(op.get_bind(), checkfirst=True)
