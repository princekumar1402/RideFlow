"""add_trip_messages_chat

Revision ID: d18b1a0d9e10
Revises: c16a1b0d9e09
Create Date: 2026-12-30 15:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "d18b1a0d9e10"
down_revision: Union[str, None] = "c16a1b0d9e09"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "trips",
        sa.Column(
            "chat_next_seq",
            sa.BigInteger(),
            server_default=sa.text("1"),
            nullable=False,
            comment="Monotonic per-trip chat sequence allocator (locked via Trip FOR UPDATE)",
        ),
    )
    op.create_check_constraint(
        "trip_chat_next_seq_pos",
        "trips",
        "chat_next_seq >= 1",
    )

    user_role_enum = postgresql.ENUM(
        "passenger",
        "driver",
        "admin",
        name="user_role",
        create_type=False,
    )

    op.create_table(
        "trip_messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "trip_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            comment="Owning Trip ID",
        ),
        sa.Column(
            "sender_user_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            comment="Author User ID (passenger or assigned driver user)",
        ),
        sa.Column(
            "sender_role",
            user_role_enum,
            nullable=False,
            comment="Participant role at send time ('passenger' or 'driver')",
        ),
        sa.Column(
            "body",
            sa.Text(),
            nullable=False,
            comment="Plain-text chat body (1-500 chars, non-whitespace)",
        ),
        sa.Column(
            "client_message_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
            comment="Optional client-generated idempotency UUID",
        ),
        sa.Column(
            "seq",
            sa.BigInteger(),
            nullable=False,
            comment="Monotonic per-trip 1-based message sequence number",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
            comment="UTC timestamp when the message was persisted",
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="UTC retention expiry timestamp computed from trip completion/cancellation",
        ),
        sa.ForeignKeyConstraint(["trip_id"], ["trips.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sender_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("trip_id", "seq", name="uq_trip_messages_trip_seq"),
        sa.CheckConstraint(
            "sender_role IN ('passenger', 'driver')",
            name="trip_message_sender_role_valid",
        ),
        sa.CheckConstraint(
            "char_length(btrim(body)) >= 1 AND char_length(body) <= 500",
            name="trip_message_body_len",
        ),
        sa.CheckConstraint("seq >= 1", name="trip_message_seq_pos"),
    )
    op.create_index(
        "ix_trip_messages_sender_user_id",
        "trip_messages",
        ["sender_user_id"],
        unique=False,
    )
    op.create_index(
        "ix_trip_messages_trip_seq",
        "trip_messages",
        ["trip_id", "seq"],
        unique=False,
    )
    op.create_index(
        "uq_trip_messages_idempotency",
        "trip_messages",
        ["trip_id", "sender_user_id", "client_message_id"],
        unique=True,
        postgresql_where=sa.text("client_message_id IS NOT NULL"),
    )
    op.create_index(
        "ix_trip_messages_expires_at",
        "trip_messages",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("expires_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_trip_messages_expires_at", table_name="trip_messages")
    op.drop_index("uq_trip_messages_idempotency", table_name="trip_messages")
    op.drop_index("ix_trip_messages_trip_seq", table_name="trip_messages")
    op.drop_index("ix_trip_messages_sender_user_id", table_name="trip_messages")
    op.drop_table("trip_messages")
    op.drop_constraint("trip_chat_next_seq_pos", "trips", type_="check")
    op.drop_column("trips", "chat_next_seq")
