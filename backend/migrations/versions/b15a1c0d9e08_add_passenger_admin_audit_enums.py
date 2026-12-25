"""add_passenger_admin_audit_enums

Revision ID: b15a1c0d9e08
Revises: a14c3b0d9e07
Create Date: 2026-12-25 23:28:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "b15a1c0d9e08"
down_revision: Union[str, None] = "a14c3b0d9e07"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE admin_audit_target_type ADD VALUE IF NOT EXISTS 'passenger_user'"
        )
        op.execute(
            "ALTER TYPE admin_audit_action ADD VALUE IF NOT EXISTS 'passenger_suspended'"
        )
        op.execute(
            "ALTER TYPE admin_audit_action ADD VALUE IF NOT EXISTS 'passenger_activated'"
        )


def downgrade() -> None:
    # PostgreSQL does not support removing individual enum values via ALTER TYPE,
    # and existing admin_audit_logs rows may reference these values.
    pass
