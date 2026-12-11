"""Add amap_api_cache table for persistent Amap API response caching.

Revision ID: 0012_amap_api_cache
Revises: 0011_location_gcj02_and_amap_fields
Create Date: 2026-12-11 04:05:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_amap_api_cache"
down_revision: str | None = "0011_location_gcj02_and_amap_fields"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _indexes(table_name: str) -> set[str]:
    return {idx["name"] for idx in sa.inspect(op.get_bind()).get_indexes(table_name) if idx.get("name")}


def upgrade() -> None:
    if "amap_api_cache" not in _tables():
        op.create_table(
            "amap_api_cache",
            sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
            sa.Column("cache_key", sa.String(length=128), nullable=False),
            sa.Column("endpoint", sa.String(length=64), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )

    idxs = _indexes("amap_api_cache")
    if "ix_amap_api_cache_cache_key" not in idxs:
        op.create_index("ix_amap_api_cache_cache_key", "amap_api_cache", ["cache_key"], unique=True)
    if "ix_amap_api_cache_endpoint" not in idxs:
        op.create_index("ix_amap_api_cache_endpoint", "amap_api_cache", ["endpoint"], unique=False)
    if "ix_amap_api_cache_expires_at" not in idxs:
        op.create_index("ix_amap_api_cache_expires_at", "amap_api_cache", ["expires_at"], unique=False)


def downgrade() -> None:
    if "amap_api_cache" not in _tables():
        return
    idxs = _indexes("amap_api_cache")
    for idx_name in ("ix_amap_api_cache_expires_at", "ix_amap_api_cache_endpoint", "ix_amap_api_cache_cache_key"):
        if idx_name in idxs:
            op.drop_index(idx_name, table_name="amap_api_cache")
    op.drop_table("amap_api_cache")
