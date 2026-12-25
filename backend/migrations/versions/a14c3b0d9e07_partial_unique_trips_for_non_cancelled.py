"""partial_unique_trips_for_non_cancelled

Revision ID: a14c3b0d9e07
Revises: f14c3a0d9e06
Create Date: 2026-12-25 00:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "a14c3b0d9e07"
down_revision: Union[str, None] = "f14c3a0d9e06"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("uq_trips_dispatch_id", "trips", type_="unique")
    op.drop_constraint("uq_trips_ride_request_id", "trips", type_="unique")
    op.create_index(
        "uq_trips_ride_request_id_active",
        "trips",
        ["ride_request_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
    op.create_index(
        "uq_trips_dispatch_id_active",
        "trips",
        ["dispatch_id"],
        unique=True,
        postgresql_where=sa.text("status <> 'cancelled'"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    dup_ride = bind.execute(
        sa.text(
            "SELECT ride_request_id FROM trips GROUP BY ride_request_id HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    dup_dispatch = bind.execute(
        sa.text(
            "SELECT dispatch_id FROM trips GROUP BY dispatch_id HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    if dup_ride is not None or dup_dispatch is not None:
        raise RuntimeError(
            "Cannot downgrade a14c3b0d9e07: multiple Trip rows exist for the same "
            "ride_request_id or dispatch_id (e.g., historical cancelled trips). "
            "Manual data reconciliation is required before restoring unconditional unique constraints."
        )

    op.drop_index(
        "uq_trips_dispatch_id_active",
        table_name="trips",
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
    op.drop_index(
        "uq_trips_ride_request_id_active",
        table_name="trips",
        postgresql_where=sa.text("status <> 'cancelled'"),
    )
    op.create_unique_constraint("uq_trips_ride_request_id", "trips", ["ride_request_id"])
    op.create_unique_constraint("uq_trips_dispatch_id", "trips", ["dispatch_id"])
