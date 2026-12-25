"""add_users_token_version

Revision ID: b14b2c0d9e02
Revises: a14b2c0d9e01
Create Date: 2026-12-24 19:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "b14b2c0d9e02"
down_revision: Union[str, None] = "a14b2c0d9e01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "token_version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
            comment="Monotonic token version for immediate JWT access-token invalidation",
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "token_version")
