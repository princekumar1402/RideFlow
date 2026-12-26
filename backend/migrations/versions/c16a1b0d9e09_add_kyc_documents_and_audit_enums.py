"""add_kyc_documents_and_audit_enums

Revision ID: c16a1b0d9e09
Revises: b15a1c0d9e08
Create Date: 2026-12-26 15:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "c16a1b0d9e09"
down_revision: Union[str, None] = "b15a1c0d9e08"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint(
        "uq_vehicles_id_driver_profile",
        "vehicles",
        ["id", "driver_profile_id"],
    )

    kyc_owner_type = postgresql.ENUM(
        "driver",
        "vehicle",
        name="kyc_owner_type",
        create_type=False,
    )
    kyc_document_status = postgresql.ENUM(
        "pending_review",
        "approved",
        "rejected",
        "superseded",
        name="kyc_document_status",
        create_type=False,
    )
    kyc_owner_type.create(op.get_bind(), checkfirst=True)
    kyc_document_status.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "kyc_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_type", kyc_owner_type, nullable=False),
        sa.Column("driver_profile_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("vehicle_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("document_category", sa.String(length=64), nullable=False),
        sa.Column(
            "version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "is_current",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column("replaces_document_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "storage_provider",
            sa.String(length=32),
            server_default=sa.text("'local'"),
            nullable=False,
        ),
        sa.Column("storage_key", sa.String(length=512), nullable=False),
        sa.Column("original_filename", sa.String(length=255), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("file_size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            kyc_document_status,
            server_default=sa.text("'pending_review'"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.Date(), nullable=True),
        sa.Column("rejection_reason", sa.String(length=500), nullable=True),
        sa.Column("reviewed_by_admin_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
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
            "(owner_type = 'driver' AND vehicle_id IS NULL) "
            "OR (owner_type = 'vehicle' AND vehicle_id IS NOT NULL)",
            name="ck_kyc_documents_owner_vehicle_match",
        ),
        sa.CheckConstraint("version >= 1", name="ck_kyc_documents_version_pos"),
        sa.CheckConstraint("file_size_bytes > 0", name="ck_kyc_documents_size_pos"),
        sa.CheckConstraint(
            "char_length(sha256_checksum) = 64",
            name="ck_kyc_documents_sha256_len",
        ),
        sa.ForeignKeyConstraint(
            ["driver_profile_id"],
            ["driver_profiles.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["replaces_document_id"],
            ["kyc_documents.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_admin_id"],
            ["users.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["vehicle_id", "driver_profile_id"],
            ["vehicles.id", "vehicles.driver_profile_id"],
            ondelete="CASCADE",
            name="fk_kyc_documents_vehicle_owner",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kyc_documents")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_kyc_documents_storage_key")),
    )
    op.create_index(
        op.f("ix_kyc_documents_document_category"),
        "kyc_documents",
        ["document_category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_kyc_documents_driver_profile_id"),
        "kyc_documents",
        ["driver_profile_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_kyc_documents_is_current"),
        "kyc_documents",
        ["is_current"],
        unique=False,
    )
    op.create_index(
        op.f("ix_kyc_documents_owner_type"),
        "kyc_documents",
        ["owner_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_kyc_documents_status"),
        "kyc_documents",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_kyc_documents_vehicle_id"),
        "kyc_documents",
        ["vehicle_id"],
        unique=False,
    )
    op.create_index(
        "uq_kyc_docs_current_driver_cat",
        "kyc_documents",
        ["driver_profile_id", "document_category"],
        unique=True,
        postgresql_where=sa.text("owner_type = 'driver' AND is_current = true"),
    )
    op.create_index(
        "uq_kyc_docs_current_vehicle_cat",
        "kyc_documents",
        ["vehicle_id", "document_category"],
        unique=True,
        postgresql_where=sa.text("owner_type = 'vehicle' AND is_current = true"),
    )

    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE admin_audit_target_type ADD VALUE IF NOT EXISTS 'kyc_document'"
        )
        op.execute(
            "ALTER TYPE admin_audit_action ADD VALUE IF NOT EXISTS 'kyc_document_approved'"
        )
        op.execute(
            "ALTER TYPE admin_audit_action ADD VALUE IF NOT EXISTS 'kyc_document_rejected'"
        )


def downgrade() -> None:
    op.drop_index("uq_kyc_docs_current_vehicle_cat", table_name="kyc_documents")
    op.drop_index("uq_kyc_docs_current_driver_cat", table_name="kyc_documents")
    op.drop_index(op.f("ix_kyc_documents_vehicle_id"), table_name="kyc_documents")
    op.drop_index(op.f("ix_kyc_documents_status"), table_name="kyc_documents")
    op.drop_index(op.f("ix_kyc_documents_owner_type"), table_name="kyc_documents")
    op.drop_index(op.f("ix_kyc_documents_is_current"), table_name="kyc_documents")
    op.drop_index(op.f("ix_kyc_documents_driver_profile_id"), table_name="kyc_documents")
    op.drop_index(op.f("ix_kyc_documents_document_category"), table_name="kyc_documents")
    op.drop_table("kyc_documents")

    postgresql.ENUM(name="kyc_document_status").drop(op.get_bind(), checkfirst=True)
    postgresql.ENUM(name="kyc_owner_type").drop(op.get_bind(), checkfirst=True)

    op.drop_constraint(
        "uq_vehicles_id_driver_profile",
        "vehicles",
        type_="unique",
    )
    # PostgreSQL does not support removing individual enum values via ALTER TYPE
    # on admin_audit_target_type / admin_audit_action; those additions remain no-op on downgrade.
