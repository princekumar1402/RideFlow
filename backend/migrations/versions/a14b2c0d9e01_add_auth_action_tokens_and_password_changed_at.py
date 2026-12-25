"""add_auth_action_tokens_and_password_changed_at

Revision ID: a14b2c0d9e01
Revises: 90ed1dd9a922
Create Date: 2026-12-24 19:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a14b2c0d9e01"
down_revision: Union[str, None] = "90ed1dd9a922"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "password_changed_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="UTC timestamp of most recent password reset or password change",
        ),
    )

    auth_token_purpose = postgresql.ENUM(
        "password_reset",
        "email_verification",
        name="auth_token_purpose",
        create_type=False,
    )
    auth_token_purpose.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "auth_action_tokens",
        sa.Column("user_id", sa.UUID(), nullable=False, comment="Owner user ID; cascades on user deletion"),
        sa.Column(
            "purpose",
            auth_token_purpose,
            nullable=False,
            comment="Token purpose: password_reset or email_verification",
        ),
        sa.Column(
            "token_hash",
            sa.String(length=64),
            nullable=False,
            comment="SHA-256 hex digest of the opaque action token",
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="UTC expiration timestamp for the token",
        ),
        sa.Column(
            "used_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="UTC timestamp when token was consumed; NULL means unused",
        ),
        sa.Column("id", sa.UUID(), nullable=False),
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
            "token_hash ~ '^[0-9a-f]{64}$'",
            name=op.f("ck_auth_action_tokens_auth_action_token_hash_sha256_hex"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_auth_action_tokens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_auth_action_tokens")),
    )
    op.create_index(
        op.f("ix_auth_action_tokens_expires_at"),
        "auth_action_tokens",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_auth_action_tokens_token_hash"),
        "auth_action_tokens",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        op.f("ix_auth_action_tokens_user_id"),
        "auth_action_tokens",
        ["user_id"],
        unique=False,
    )
    op.create_index(
        "ix_auth_action_tokens_user_purpose_used",
        "auth_action_tokens",
        ["user_id", "purpose", "used_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_auth_action_tokens_user_purpose_used",
        table_name="auth_action_tokens",
    )
    op.drop_index(
        op.f("ix_auth_action_tokens_user_id"),
        table_name="auth_action_tokens",
    )
    op.drop_index(
        op.f("ix_auth_action_tokens_token_hash"),
        table_name="auth_action_tokens",
    )
    op.drop_index(
        op.f("ix_auth_action_tokens_expires_at"),
        table_name="auth_action_tokens",
    )
    op.drop_table("auth_action_tokens")

    auth_token_purpose = postgresql.ENUM(
        "password_reset",
        "email_verification",
        name="auth_token_purpose",
        create_type=False,
    )
    auth_token_purpose.drop(op.get_bind(), checkfirst=True)

    op.drop_column("users", "password_changed_at")
