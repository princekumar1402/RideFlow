"""add_driver_locations_telemetry_check_constraints

Revision ID: 03c22accf5e3
Revises: 93e7b79c9f5e
Create Date: 2026-12-02 22:34:23.557886

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '03c22accf5e3'
down_revision: Union[str, None] = '93e7b79c9f5e'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_driver_locations_accuracy_positive",
        "driver_locations",
        "accuracy_meters IS NULL OR accuracy_meters > 0.0",
    )
    op.create_check_constraint(
        "ck_driver_locations_speed_non_negative",
        "driver_locations",
        "speed_mps IS NULL OR speed_mps >= 0.0",
    )
    op.create_check_constraint(
        "ck_driver_locations_heading_range",
        "driver_locations",
        "heading_deg IS NULL OR (heading_deg >= 0.0 AND heading_deg < 360.0)",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_driver_locations_heading_range",
        "driver_locations",
        type_="check",
    )
    op.drop_constraint(
        "ck_driver_locations_speed_non_negative",
        "driver_locations",
        type_="check",
    )
    op.drop_constraint(
        "ck_driver_locations_accuracy_positive",
        "driver_locations",
        type_="check",
    )
