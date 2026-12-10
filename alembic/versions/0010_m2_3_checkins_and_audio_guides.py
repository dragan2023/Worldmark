"""M2.3: add landmark_checkins, landmark_audio_guides and user_audio_unlocks tables.

Revision ID: 0010_m2_3_checkins_and_audio_guides
Revises: 0009_m2_1_iptype_credits_pass_cards
Create Date: 2026-12-11 00:55:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010_m2_3_checkins_and_audio_guides"
down_revision: str | None = "0009_m2_1_iptype_credits_pass_cards"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def upgrade() -> None:
    tables = _tables()

    if "landmark_checkins" not in tables:
        op.create_table(
            "landmark_checkins",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("landmark_id", sa.Integer(), sa.ForeignKey("landmarks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("latitude", sa.Float(), nullable=True),
            sa.Column("longitude", sa.Float(), nullable=True),
            sa.Column("distance_meters", sa.Float(), nullable=True),
            sa.Column("verified_onsite", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("stamp_title", sa.String(120), nullable=False),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("checked_in_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("user_id", "landmark_id", name="uq_landmark_checkins_user_landmark"),
        )
        op.create_index("ix_landmark_checkins_user_id", "landmark_checkins", ["user_id"])
        op.create_index("ix_landmark_checkins_landmark_id", "landmark_checkins", ["landmark_id"])

    if "landmark_audio_guides" not in tables:
        op.create_table(
            "landmark_audio_guides",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("landmark_id", sa.Integer(), sa.ForeignKey("landmarks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("style", sa.String(32), nullable=False, server_default="storyteller"),
            sa.Column("script_text", sa.Text(), nullable=False),
            sa.Column("audio_path", sa.String(255), nullable=True),
            sa.Column("duration_seconds", sa.Integer(), nullable=False, server_default="180"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("landmark_id", "style", name="uq_landmark_audio_guides_landmark_style"),
        )
        op.create_index("ix_landmark_audio_guides_landmark_id", "landmark_audio_guides", ["landmark_id"])

    if "user_audio_unlocks" not in tables:
        op.create_table(
            "user_audio_unlocks",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("landmark_id", sa.Integer(), sa.ForeignKey("landmarks.id", ondelete="CASCADE"), nullable=False),
            sa.Column("unlocked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("user_id", "landmark_id", name="uq_user_audio_unlocks_user_landmark"),
        )
        op.create_index("ix_user_audio_unlocks_user_id", "user_audio_unlocks", ["user_id"])
        op.create_index("ix_user_audio_unlocks_landmark_id", "user_audio_unlocks", ["landmark_id"])


def downgrade() -> None:
    tables = _tables()
    for name in ("user_audio_unlocks", "landmark_audio_guides", "landmark_checkins"):
        if name in tables:
            op.drop_table(name)
