"""add_completed_to_ride_request_status

Revision ID: 5c95f8e871ca
Revises: 8b5ea463a579
Create Date: 2026-12-01 23:30:03.694098

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '5c95f8e871ca'
down_revision: Union[str, None] = '8b5ea463a579'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE ride_request_status ADD VALUE IF NOT EXISTS 'completed'")


def downgrade() -> None:
    # PostgreSQL does not support removing individual enum values via ALTER TYPE.
    pass
