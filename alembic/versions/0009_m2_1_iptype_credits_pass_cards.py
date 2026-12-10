"""M2.1: expand IPType to 7 categories and add credits, pass cards (山河行帖) and redeem codes.

Revision ID: 0009_m2_1_iptype_credits_pass_cards
Revises: 0008_user_schema_alignment
Create Date: 2026-12-11 00:45:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009_m2_1_iptype_credits_pass_cards"
down_revision: str | None = "0008_user_schema_alignment"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_IP_TYPES = ("literature", "game", "screen")
_NEW_IP_TYPES = ("literature", "game", "screen", "anime", "history", "music", "folklore")


def _tables() -> set[str]:
    return set(sa.inspect(op.get_bind()).get_table_names())


def _alter_iptype_enum(table_name: str, *, nullable: bool, target_values: tuple[str, ...]) -> None:
    new_enum = sa.Enum(*target_values, name="iptype", native_enum=False, create_constraint=True)
    with op.batch_alter_table(table_name, recreate="auto") as batch_op:
        batch_op.alter_column(
            "ip_type",
            existing_type=sa.String(length=20),
            type_=new_enum,
            existing_nullable=nullable,
            nullable=nullable,
        )


def upgrade() -> None:
    tables = _tables()

    if "ip_works" in tables:
        _alter_iptype_enum("ip_works", nullable=False, target_values=_NEW_IP_TYPES)
    if "itineraries" in tables:
        _alter_iptype_enum("itineraries", nullable=True, target_values=_NEW_IP_TYPES)

    if "user_credit_wallets" not in tables:
        op.create_table(
            "user_credit_wallets",
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("balance", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_earned", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("total_spent", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("balance >= 0", name="ck_user_credit_wallets_balance_nonneg"),
        )

    if "credit_transactions" not in tables:
        op.create_table(
            "credit_transactions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("delta", sa.Integer(), nullable=False),
            sa.Column("balance_after", sa.Integer(), nullable=False),
            sa.Column("reason", sa.String(40), nullable=False),
            sa.Column("ref_type", sa.String(40), nullable=True),
            sa.Column("ref_id", sa.String(120), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_credit_transactions_user_id", "credit_transactions", ["user_id"])
        op.create_index("ix_credit_transactions_reason", "credit_transactions", ["reason"])

    if "user_pass_cards" not in tables:
        op.create_table(
            "user_pass_cards",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("card_name", sa.String(64), nullable=False, server_default="山河行帖"),
            sa.Column("pro_days", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("credits_amount", sa.Integer(), nullable=False, server_default="30"),
            sa.Column("source_type", sa.String(40), nullable=False),
            sa.Column("source_ref", sa.String(120), nullable=False),
            sa.Column("status", sa.String(20), nullable=False, server_default="available"),
            sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("user_id", "source_type", "source_ref", name="uq_user_pass_cards_source"),
        )
        op.create_index("ix_user_pass_cards_user_id", "user_pass_cards", ["user_id"])
        op.create_index("ix_user_pass_cards_status", "user_pass_cards", ["status"])

    if "redeem_codes" not in tables:
        op.create_table(
            "redeem_codes",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code", sa.String(32), nullable=False, unique=True),
            sa.Column("kind", sa.String(24), nullable=False, server_default="pass_cards"),
            sa.Column("credits_amount", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("pro_days", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("pass_cards_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_uses", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_redeem_codes_code", "redeem_codes", ["code"], unique=True)

    if "redeem_code_claims" not in tables:
        op.create_table(
            "redeem_code_claims",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("code_id", sa.Integer(), sa.ForeignKey("redeem_codes.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("claimed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("code_id", "user_id", name="uq_redeem_code_claims_code_user"),
        )
        op.create_index("ix_redeem_code_claims_user_id", "redeem_code_claims", ["user_id"])


def downgrade() -> None:
    tables = _tables()
    for name in ("redeem_code_claims", "redeem_codes", "user_pass_cards", "credit_transactions", "user_credit_wallets"):
        if name in tables:
            op.drop_table(name)
    if "itineraries" in tables:
        _alter_iptype_enum("itineraries", nullable=True, target_values=_OLD_IP_TYPES)
    if "ip_works" in tables:
        _alter_iptype_enum("ip_works", nullable=False, target_values=_OLD_IP_TYPES)
