"""add_m14c2_trip_indexes_and_fare_quote_unique

Revision ID: e14c2a0d9e05
Revises: d14b2c0d9e04
Create Date: 2026-12-24 22:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "e14c2a0d9e05"
down_revision: Union[str, None] = "d14b2c0d9e04"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_trips_passenger_status",
        "trips",
        ["passenger_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_trips_driver_created_at",
        "trips",
        ["driver_profile_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "uq_fare_quotes_ride_request_id",
        "fare_quotes",
        ["ride_request_id"],
        unique=True,
        postgresql_where=sa.text("ride_request_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_fare_quotes_ride_request_id",
        table_name="fare_quotes",
        postgresql_where=sa.text("ride_request_id IS NOT NULL"),
    )
    op.drop_index("ix_trips_driver_created_at", table_name="trips")
    op.drop_index("ix_trips_passenger_status", table_name="trips")
