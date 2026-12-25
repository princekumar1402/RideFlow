"""add_users_email_verified_at

Revision ID: c14b2c0d9e03
Revises: b14b2c0d9e02
Create Date: 2026-12-24 21:38:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "c14b2c0d9e03"
down_revision: Union[str, None] = "b14b2c0d9e02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "email_verified_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="UTC timestamp when user verified their email address; NULL if unverified",
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "email_verified_at")
