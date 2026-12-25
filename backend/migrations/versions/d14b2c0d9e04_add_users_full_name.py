"""add_users_full_name

Revision ID: d14b2c0d9e04
Revises: c14b2c0d9e03
Create Date: 2026-12-24 21:50:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "d14b2c0d9e04"
down_revision: Union[str, None] = "c14b2c0d9e03"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "full_name",
            sa.String(length=100),
            nullable=True,
            comment="Optional user display/full name",
        ),
    )
    op.create_check_constraint(
        "users_full_name_min_length",
        "users",
        "full_name IS NULL OR char_length(btrim(full_name)) >= 2",
    )


def downgrade() -> None:
    op.drop_constraint("users_full_name_min_length", "users", type_="check")
    op.drop_column("users", "full_name")
