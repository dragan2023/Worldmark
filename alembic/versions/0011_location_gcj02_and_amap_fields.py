"""Add GCJ-02 coordinate and Amap metadata columns to locations.

Revision ID: 0011_location_gcj02_and_amap_fields
Revises: 0010_m2_3_checkins_and_audio_guides
Create Date: 2026-12-11 04:00:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011_location_gcj02_and_amap_fields"
down_revision: str | None = "0010_m2_3_checkins_and_audio_guides"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table_name: str) -> set[str]:
    return {col["name"] for col in sa.inspect(op.get_bind()).get_columns(table_name)}


def _indexes(table_name: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table_name) if idx.get("name")}


def upgrade() -> None:
    cols = _columns("locations")
    with op.batch_alter_table("locations") as batch_op:
        if "gcj02_latitude" not in cols:
            batch_op.add_column(sa.Column("gcj02_latitude", sa.Float(), nullable=True))
        if "gcj02_longitude" not in cols:
            batch_op.add_column(sa.Column("gcj02_longitude", sa.Float(), nullable=True))
        if "adcode" not in cols:
            batch_op.add_column(sa.Column("adcode", sa.String(length=12), nullable=True))
        if "amap_poi_id" not in cols:
            batch_op.add_column(sa.Column("amap_poi_id", sa.String(length=64), nullable=True))

    idxs = _indexes("locations")
    if "ix_locations_adcode" not in idxs:
        op.create_index("ix_locations_adcode", "locations", ["adcode"], unique=False)
    if "ix_locations_amap_poi_id" not in idxs:
        op.create_index("ix_locations_amap_poi_id", "locations", ["amap_poi_id"], unique=False)


def downgrade() -> None:
    idxs = _indexes("locations")
    if "ix_locations_amap_poi_id" in idxs:
        op.drop_index("ix_locations_amap_poi_id", table_name="locations")
    if "ix_locations_adcode" in idxs:
        op.drop_index("ix_locations_adcode", table_name="locations")

    cols = _columns("locations")
    with op.batch_alter_table("locations") as batch_op:
        if "amap_poi_id" in cols:
            batch_op.drop_column("amap_poi_id")
        if "adcode" in cols:
            batch_op.drop_column("adcode")
        if "gcj02_longitude" in cols:
            batch_op.drop_column("gcj02_longitude")
        if "gcj02_latitude" in cols:
            batch_op.drop_column("gcj02_latitude")
