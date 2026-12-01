"""add_completed_to_dispatch_status

Revision ID: 8b5ea463a579
Revises: 37435943066f
Create Date: 2026-12-01 23:07:21.856937

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8b5ea463a579'
down_revision: Union[str, None] = '37435943066f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE dispatch_status ADD VALUE IF NOT EXISTS 'completed'")


def downgrade() -> None:
    # PostgreSQL does not support removing individual enum values via ALTER TYPE.
    pass
