"""add saved_places table

Revision ID: g20a1b0d9e13
Revises: f19a3b0d9e12
Create Date: 2026-12-31 17:25:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "g20a1b0d9e13"
down_revision: Union[str, Sequence[str], None] = "f19a3b0d9e12"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    saved_place_type_enum = postgresql.ENUM(
        "home",
        "work",
        "custom",
        name="saved_place_type",
        create_type=False,
    )
    saved_place_type_enum.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "saved_places",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
            comment="Owning passenger User ID; cascades on user deletion",
        ),
        sa.Column(
            "place_type",
            saved_place_type_enum,
            nullable=False,
            comment="Saved place category: home, work, or custom",
        ),
        sa.Column(
            "label",
            sa.String(length=60),
            nullable=False,
            comment="Display label (1-60 chars), unique case-insensitively per user",
        ),
        sa.Column(
            "address",
            sa.String(length=255),
            nullable=False,
            comment="Formatted street/area address (3-255 chars)",
        ),
        sa.Column(
            "landmark",
            sa.String(length=120),
            nullable=True,
            comment="Optional nearby landmark (up to 120 chars)",
        ),
        sa.Column(
            "latitude",
            sa.Float(),
            nullable=False,
            comment="WGS84 latitude in [-90, 90]",
        ),
        sa.Column(
            "longitude",
            sa.Float(),
            nullable=False,
            comment="WGS84 longitude in [-180, 180]",
        ),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(btrim(label)) BETWEEN 1 AND 60",
            name="ck_saved_places_label_len",
        ),
        sa.CheckConstraint(
            "length(btrim(address)) BETWEEN 3 AND 255",
            name="ck_saved_places_address_len",
        ),
        sa.CheckConstraint(
            "latitude >= -90.0 AND latitude <= 90.0",
            name="ck_saved_places_latitude_range",
        ),
        sa.CheckConstraint(
            "longitude >= -180.0 AND longitude <= 180.0",
            name="ck_saved_places_longitude_range",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_saved_places_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_places")),
    )
    op.create_index(
        "ix_saved_places_user_id_updated_at",
        "saved_places",
        ["user_id", "updated_at"],
        unique=False,
    )
    op.create_index(
        "uq_saved_places_user_label_lower",
        "saved_places",
        ["user_id", sa.text("lower(label)")],
        unique=True,
    )
    op.create_index(
        "uq_saved_places_user_home_work",
        "saved_places",
        ["user_id", "place_type"],
        unique=True,
        postgresql_where=sa.text("place_type IN ('home', 'work')"),
    )


def downgrade() -> None:
    op.drop_index("uq_saved_places_user_home_work", table_name="saved_places")
    op.drop_index("uq_saved_places_user_label_lower", table_name="saved_places")
    op.drop_index("ix_saved_places_user_id_updated_at", table_name="saved_places")
    op.drop_table("saved_places")
    postgresql.ENUM(name="saved_place_type").drop(op.get_bind(), checkfirst=True)
