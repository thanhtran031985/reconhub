"""dynamic_form

Revision ID: 0023_dynamic_form
Revises: 0022_report_studio_extended_charts
Create Date: 2026-12-03

Task 115 Bước 1: Tạo 3 bảng metadata cho Dynamic Form & Form Designer
(RECON_DF_ENTITY, RECON_DF_FIELD, RECON_DF_LAYOUT) tương thích SQLite & Oracle.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0023_dynamic_form"
down_revision: Union[str, None] = "0022_report_studio_extended_charts"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())

    if "RECON_DF_ENTITY" not in existing:
        op.create_table(
            "RECON_DF_ENTITY",
            sa.Column("ENTITY_CODE", sa.String(60), primary_key=True),
            sa.Column("ENTITY_NAME", sa.String(200), nullable=False),
            sa.Column("TABLE_NAME", sa.String(128), nullable=False),
            sa.Column("PK_COLUMN", sa.String(128), nullable=False),
            sa.Column("EXT_COLUMN", sa.String(128), nullable=False, server_default="EXT_ATTRS"),
            sa.Column("LIST_TITLE_FIELD", sa.String(60), nullable=True),
            sa.Column("LIST_SUBTITLE_FIELD", sa.String(60), nullable=True),
            sa.Column("MENU_CODE", sa.String(60), nullable=True),
            sa.Column("IS_ACTIVE", sa.Integer, nullable=False, server_default="1"),
            sa.Column("CREATED_BY", sa.String(64), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime, nullable=True),
            sa.Column("UPDATED_BY", sa.String(64), nullable=True),
            sa.Column("UPDATED_AT", sa.DateTime, nullable=True),
            sa.CheckConstraint("IS_ACTIVE IN (0, 1)", name="ck_recon_df_entity_active"),
        )

    if "RECON_DF_FIELD" not in existing:
        op.create_table(
            "RECON_DF_FIELD",
            sa.Column(
                "ENTITY_CODE",
                sa.String(60),
                sa.ForeignKey("RECON_DF_ENTITY.ENTITY_CODE", name="fk_recon_df_field_entity", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("FIELD_CODE", sa.String(60), primary_key=True),
            sa.Column("LABEL", sa.String(200), nullable=False),
            sa.Column("HELP_TEXT", sa.String(500), nullable=True),
            sa.Column("DATA_TYPE", sa.String(20), nullable=False),
            sa.Column("STORAGE", sa.String(10), nullable=False, server_default="EXT"),
            sa.Column("COLUMN_NAME", sa.String(128), nullable=True),
            sa.Column("REQUIRED", sa.Integer, nullable=False, server_default="0"),
            sa.Column("DEFAULT_VALUE", sa.Text, nullable=True),
            sa.Column("LOV_CODE", sa.String(60), nullable=True),
            sa.Column("LOV_BINDS_JSON", sa.Text, nullable=True),
            sa.Column("FORMAT_JSON", sa.Text, nullable=True),
            sa.Column("VALIDATION_JSON", sa.Text, nullable=True),
            sa.Column("VISIBLE_WHEN", sa.Text, nullable=True),
            sa.Column("READONLY_WHEN", sa.Text, nullable=True),
            sa.Column("READONLY", sa.Integer, nullable=False, server_default="0"),
            sa.Column("IMMUTABLE_ON_EDIT", sa.Integer, nullable=False, server_default="0"),
            sa.Column("SEARCHABLE", sa.Integer, nullable=False, server_default="0"),
            sa.Column("SHOW_IN_LIST", sa.Integer, nullable=False, server_default="0"),
            sa.Column("ROLE_RULES_JSON", sa.Text, nullable=True),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="ACTIVE"),
            sa.Column("CREATED_BY", sa.String(64), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime, nullable=True),
            sa.Column("UPDATED_BY", sa.String(64), nullable=True),
            sa.Column("UPDATED_AT", sa.DateTime, nullable=True),
            sa.CheckConstraint(
                "DATA_TYPE IN ('TEXT', 'TEXTAREA', 'NUMBER', 'DATE', 'BOOL', 'LOV', 'MULTI_LOV', 'CODE_SQL')",
                name="ck_recon_df_field_dtype",
            ),
            sa.CheckConstraint("STORAGE IN ('CORE', 'EXT')", name="ck_recon_df_field_storage"),
            sa.CheckConstraint("REQUIRED IN (0, 1)", name="ck_recon_df_field_required"),
            sa.CheckConstraint("READONLY IN (0, 1)", name="ck_recon_df_field_readonly"),
            sa.CheckConstraint("IMMUTABLE_ON_EDIT IN (0, 1)", name="ck_recon_df_field_immutable"),
            sa.CheckConstraint("SEARCHABLE IN (0, 1)", name="ck_recon_df_field_searchable"),
            sa.CheckConstraint("SHOW_IN_LIST IN (0, 1)", name="ck_recon_df_field_show_list"),
            sa.CheckConstraint("STATUS IN ('ACTIVE', 'INACTIVE')", name="ck_recon_df_field_status"),
        )

    if "RECON_DF_LAYOUT" not in existing:
        op.create_table(
            "RECON_DF_LAYOUT",
            sa.Column(
                "ENTITY_CODE",
                sa.String(60),
                sa.ForeignKey("RECON_DF_ENTITY.ENTITY_CODE", name="fk_recon_df_layout_entity", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("VERSION", sa.Integer, primary_key=True),
            sa.Column("STATUS", sa.String(20), nullable=False),
            sa.Column("LAYOUT_JSON", sa.Text, nullable=False),
            sa.Column("FIELDS_JSON", sa.Text, nullable=True),
            sa.Column("NOTE", sa.String(500), nullable=True),
            sa.Column("PUBLISHED_BY", sa.String(64), nullable=True),
            sa.Column("PUBLISHED_AT", sa.DateTime, nullable=True),
            sa.Column("UPDATED_BY", sa.String(64), nullable=True),
            sa.Column("UPDATED_AT", sa.DateTime, nullable=True),
            sa.CheckConstraint("STATUS IN ('DRAFT', 'PUBLISHED', 'ARCHIVED')", name="ck_recon_df_layout_status"),
        )
        op.create_index("ix_recon_df_layout_ent_status", "RECON_DF_LAYOUT", ["ENTITY_CODE", "STATUS"])


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "RECON_DF_LAYOUT" in existing:
        op.drop_index("ix_recon_df_layout_ent_status", table_name="RECON_DF_LAYOUT")
        op.drop_table("RECON_DF_LAYOUT")
    if "RECON_DF_FIELD" in existing:
        op.drop_table("RECON_DF_FIELD")
    if "RECON_DF_ENTITY" in existing:
        op.drop_table("RECON_DF_ENTITY")
