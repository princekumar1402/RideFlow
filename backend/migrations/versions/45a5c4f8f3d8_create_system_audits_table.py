"""create_system_audits_table

Revision ID: 45a5c4f8f3d8
Revises: 
Create Date: 2026-11-28 21:48:04.890197

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '45a5c4f8f3d8'
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Create the foundational system_audits integration table
    op.create_table(
        'system_audits',
        sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('event_name', sa.String(length=100), nullable=False, comment='Name or category of the system event'),
        sa.Column('status', sa.String(length=50), nullable=False, comment='Event outcome status (e.g. initialised, healthy, verified)'),
        sa.Column('details', sa.String(length=255), nullable=True, comment='Optional human-readable event details'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_system_audits')),
    )
    op.create_index(
        op.f('ix_system_audits_event_name'),
        'system_audits',
        ['event_name'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_system_audits_event_name'), table_name='system_audits')
    op.drop_table('system_audits')
