"""add settlement_batches and settlement_batch_items tables

Revision ID: h21a1b0d9e14
Revises: g20a1b0d9e13
Create Date: 2027-01-01 14:55:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "h21a1b0d9e14"
down_revision: Union[str, Sequence[str], None] = "g20a1b0d9e13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    settlement_batch_status_enum = postgresql.ENUM(
        "created",
        "processing",
        "completed",
        "partially_failed",
        "failed",
        name="settlement_batch_status",
        create_type=False,
    )
    settlement_batch_status_enum.create(op.get_bind(), checkfirst=True)

    settlement_batch_item_status_enum = postgresql.ENUM(
        "pending",
        "processing",
        "paid",
        "failed",
        "skipped",
        name="settlement_batch_item_status",
        create_type=False,
    )
    settlement_batch_item_status_enum.create(op.get_bind(), checkfirst=True)

    payout_provider_enum = postgresql.ENUM(
        "fake",
        "bank_transfer",
        name="payout_provider",
        create_type=False,
    )

    op.create_table(
        "settlement_batches",
        sa.Column("batch_reference", sa.String(length=64), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("provider", payout_provider_enum, nullable=False),
        sa.Column(
            "status",
            settlement_batch_status_enum,
            server_default=sa.text("'created'"),
            nullable=False,
        ),
        sa.Column(
            "total_payouts_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "succeeded_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "failed_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "total_amount_paise",
            sa.BigInteger(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "currency",
            sa.String(length=3),
            server_default=sa.text("'INR'"),
            nullable=False,
        ),
        sa.Column(
            "created_by_user_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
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
            "char_length(currency) = 3",
            name=op.f("ck_settlement_batches_currency_len"),
        ),
        sa.CheckConstraint(
            "total_payouts_count >= 0",
            name=op.f("ck_settlement_batches_total_payouts_non_negative"),
        ),
        sa.CheckConstraint(
            "succeeded_count >= 0",
            name=op.f("ck_settlement_batches_succeeded_non_negative"),
        ),
        sa.CheckConstraint(
            "failed_count >= 0",
            name=op.f("ck_settlement_batches_failed_non_negative"),
        ),
        sa.CheckConstraint(
            "total_amount_paise >= 0",
            name=op.f("ck_settlement_batches_total_amount_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_settlement_batches_created_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settlement_batches")),
        sa.UniqueConstraint(
            "idempotency_key",
            name=op.f("uq_settlement_batches_idempotency_key"),
        ),
    )
    op.create_index(
        op.f("ix_settlement_batches_batch_reference"),
        "settlement_batches",
        ["batch_reference"],
        unique=True,
    )
    op.create_index(
        op.f("ix_settlement_batches_created_by_user_id"),
        "settlement_batches",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_settlement_batches_status"),
        "settlement_batches",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_settlement_batches_status_created_at",
        "settlement_batches",
        ["status", "created_at"],
        unique=False,
    )

    op.create_table(
        "settlement_batch_items",
        sa.Column("batch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payout_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("driver_profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column(
            "item_status",
            settlement_batch_item_status_enum,
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("error_message", sa.String(length=500), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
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
            "amount_paise > 0",
            name=op.f("ck_settlement_batch_items_amount_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["settlement_batches.id"],
            name=op.f("fk_settlement_batch_items_batch_id_settlement_batches"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["driver_profile_id"],
            ["driver_profiles.id"],
            name=op.f("fk_settlement_batch_items_driver_profile_id_driver_profiles"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payout_id"],
            ["driver_payouts.id"],
            name=op.f("fk_settlement_batch_items_payout_id_driver_payouts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_settlement_batch_items")),
        sa.UniqueConstraint(
            "payout_id",
            name=op.f("uq_settlement_batch_items_payout_id"),
        ),
    )
    op.create_index(
        op.f("ix_settlement_batch_items_batch_id"),
        "settlement_batch_items",
        ["batch_id"],
        unique=False,
    )
    op.create_index(
        "ix_settlement_batch_items_batch_status",
        "settlement_batch_items",
        ["batch_id", "item_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_settlement_batch_items_driver_profile_id"),
        "settlement_batch_items",
        ["driver_profile_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_settlement_batch_items_item_status"),
        "settlement_batch_items",
        ["item_status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_settlement_batch_items_item_status"),
        table_name="settlement_batch_items",
    )
    op.drop_index(
        op.f("ix_settlement_batch_items_driver_profile_id"),
        table_name="settlement_batch_items",
    )
    op.drop_index(
        "ix_settlement_batch_items_batch_status",
        table_name="settlement_batch_items",
    )
    op.drop_index(
        op.f("ix_settlement_batch_items_batch_id"),
        table_name="settlement_batch_items",
    )
    op.drop_table("settlement_batch_items")

    op.drop_index(
        "ix_settlement_batches_status_created_at",
        table_name="settlement_batches",
    )
    op.drop_index(
        op.f("ix_settlement_batches_status"),
        table_name="settlement_batches",
    )
    op.drop_index(
        op.f("ix_settlement_batches_created_by_user_id"),
        table_name="settlement_batches",
    )
    op.drop_index(
        op.f("ix_settlement_batches_batch_reference"),
        table_name="settlement_batches",
    )
    op.drop_table("settlement_batches")

    postgresql.ENUM(name="settlement_batch_item_status").drop(
        op.get_bind(), checkfirst=True
    )
    postgresql.ENUM(name="settlement_batch_status").drop(
        op.get_bind(), checkfirst=True
    )
