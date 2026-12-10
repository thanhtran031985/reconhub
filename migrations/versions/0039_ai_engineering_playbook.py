"""ai_engineering_playbook

Revision ID: 0039_ai_engineering_playbook
Revises: 0038_approval_sla_delegation
Create Date: 2026-12-10

Task 999: AI Engineering Playbook & Screen Knowledge Base.
Tạo 3 bảng RECON_KB_PROJECT, RECON_KB_ITEM, RECON_KB_ITEM_REVISION.
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0039_ai_engineering_playbook"
down_revision: Union[str, None] = "0038_approval_sla_delegation"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id_column() -> sa.Column[int]:
    return sa.Column(
        "ID",
        sa.BigInteger().with_variant(sa.Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    # 1. Bảng RECON_KB_PROJECT
    if "RECON_KB_PROJECT" not in existing:
        op.create_table(
            "RECON_KB_PROJECT",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("TECH_STACK_SUMMARY", sa.String(300), nullable=True),
            sa.Column("DESCRIPTION", sa.String(1000), nullable=True),
            sa.Column("IS_SYSTEM", sa.String(1), nullable=False, server_default="N"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("CODE", name="uq_recon_kb_proj_code"),
            sa.CheckConstraint("IS_SYSTEM IN ('Y', 'N')", name="ck_kb_proj_sys"),
        )

    # 2. Bảng RECON_KB_ITEM
    if "RECON_KB_ITEM" not in existing:
        op.create_table(
            "RECON_KB_ITEM",
            _id_column(),
            sa.Column("CODE", sa.String(80), nullable=False),
            sa.Column(
                "PROJECT_CODE",
                sa.String(60),
                sa.ForeignKey("RECON_KB_PROJECT.CODE", name="fk_kb_item_project"),
                nullable=False,
                server_default="GLOBAL",
            ),
            sa.Column("TITLE", sa.String(240), nullable=False),
            sa.Column("CATEGORY", sa.String(40), nullable=False),
            sa.Column("SCOPE_TIER", sa.String(30), nullable=False),
            sa.Column("STACK_PACK_CODE", sa.String(60), nullable=True),
            sa.Column("ARCHETYPE_CODE", sa.String(60), nullable=True),
            sa.Column("SUMMARY", sa.String(500), nullable=True),
            sa.Column("CONTENT_MD", sa.Text(), nullable=False),
            sa.Column("PROMPT_CORE_MD", sa.Text(), nullable=True),
            sa.Column("BUSINESS_PITFALLS_JSON", sa.Text(), nullable=True),
            sa.Column("TECH_PITFALLS_JSON", sa.Text(), nullable=True),
            sa.Column("META_JSON", sa.Text(), nullable=True),
            sa.Column("SOURCE_REF", sa.String(300), nullable=True),
            sa.Column("ITEM_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=True),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=True),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("PROJECT_CODE", "CODE", name="uq_kb_item_proj_code"),
            sa.CheckConstraint(
                "CATEGORY IN ('ARCHITECTURE', 'PRD_SPEC_ADR', 'DESIGN_SYSTEM', 'PROMPT_TEMPLATE', "
                "'AGENT_RULE', 'AGENT_SKILL', 'LESSON_LEARNED', 'QUALITY_GATE', 'SCREEN_BLUEPRINT')",
                name="ck_kb_item_cat",
            ),
            sa.CheckConstraint(
                "SCOPE_TIER IN ('UNIVERSAL', 'STACK_PACK', 'PROJECT_LOCAL')",
                name="ck_kb_item_tier",
            ),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_kb_item_active"),
        )
        op.create_index("ix_kb_item_cat_tier", "RECON_KB_ITEM", ["CATEGORY", "SCOPE_TIER"])
        op.create_index("ix_kb_item_proj_active", "RECON_KB_ITEM", ["PROJECT_CODE", "IS_ACTIVE"])

    # 3. Bảng RECON_KB_ITEM_REVISION
    if "RECON_KB_ITEM_REVISION" not in existing:
        op.create_table(
            "RECON_KB_ITEM_REVISION",
            _id_column(),
            sa.Column(
                "ITEM_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_KB_ITEM.ID", name="fk_kb_rev_item", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("ITEM_VERSION", sa.Integer(), nullable=False),
            sa.Column("SNAPSHOT_JSON", sa.Text(), nullable=False),
            sa.Column("CHANGE_NOTE", sa.String(500), nullable=True),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_kb_rev_item_ver", "RECON_KB_ITEM_REVISION", ["ITEM_ID", "ITEM_VERSION"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "RECON_KB_ITEM_REVISION" in existing:
        op.drop_table("RECON_KB_ITEM_REVISION")
    if "RECON_KB_ITEM" in existing:
        op.drop_table("RECON_KB_ITEM")
    if "RECON_KB_PROJECT" in existing:
        op.drop_table("RECON_KB_PROJECT")
