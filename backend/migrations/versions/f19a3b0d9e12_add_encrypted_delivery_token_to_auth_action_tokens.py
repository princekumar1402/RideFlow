"""add encrypted_delivery_token to auth_action_tokens

Revision ID: f19a3b0d9e12
Revises: e18b4a0d9e11
Create Date: 2026-12-30 22:20:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "f19a3b0d9e12"
down_revision: Union[str, Sequence[str], None] = "e18b4a0d9e11"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "auth_action_tokens",
        sa.Column(
            "encrypted_delivery_token",
            sa.Text(),
            nullable=True,
            comment="Fernet-encrypted raw token cleared after email delivery or consumption",
        ),
    )


def downgrade() -> None:
    op.drop_column("auth_action_tokens", "encrypted_delivery_token")
