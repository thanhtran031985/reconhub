"""Add EXT_ATTRS column to 8 CAU_HINH tables for Dynamic Form (DFF).

Revision ID: 0025_cau_hinh_ext_attrs
Revises: 0024_shared_lov_ext_attrs
Create Date: 2026-12-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0025_cau_hinh_ext_attrs"
down_revision = "0024_shared_lov_ext_attrs"
branch_labels = None
depends_on = None


def _has_col(inspector: sa.Inspector, table_name: str, col_name: str) -> bool:
    return col_name.upper() in {c["name"].upper() for c in inspector.get_columns(table_name)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not _has_col(inspector, "RECON_DATA_SOURCE", "EXT_ATTRS"):
        op.add_column("RECON_DATA_SOURCE", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))
    if not _has_col(inspector, "RECON_TEMPLATE", "EXT_ATTRS"):
        op.add_column("RECON_TEMPLATE", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))
    if not _has_col(inspector, "RECON_BATCH_DEF", "EXT_ATTRS"):
        op.add_column("RECON_BATCH_DEF", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))
    if not _has_col(inspector, "RECON_LOOKUP_TYPE", "EXT_ATTRS"):
        op.add_column("RECON_LOOKUP_TYPE", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))
    if not _has_col(inspector, "RECON_LOOKUP_CODE", "EXT_ATTRS"):
        op.add_column("RECON_LOOKUP_CODE", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))
    if not _has_col(inspector, "RECON_REPORT", "EXT_ATTRS"):
        op.add_column("RECON_REPORT", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))
    if not _has_col(inspector, "RECON_MAIL_TEMPLATE", "EXT_ATTRS"):
        op.add_column("RECON_MAIL_TEMPLATE", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))
    if not _has_col(inspector, "RECON_RPT_MODEL", "EXT_ATTRS"):
        op.add_column("RECON_RPT_MODEL", sa.Column("EXT_ATTRS", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for tbl in (
        "RECON_RPT_MODEL",
        "RECON_MAIL_TEMPLATE",
        "RECON_REPORT",
        "RECON_LOOKUP_CODE",
        "RECON_LOOKUP_TYPE",
        "RECON_BATCH_DEF",
        "RECON_TEMPLATE",
        "RECON_DATA_SOURCE",
    ):
        if _has_col(inspector, tbl, "EXT_ATTRS"):
            with op.batch_alter_table(tbl) as batch_op:
                batch_op.drop_column("EXT_ATTRS")
