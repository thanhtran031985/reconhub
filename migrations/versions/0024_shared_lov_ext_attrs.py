"""Add EXT_ATTRS column to RECON_RPT_SHARED_LOV.

Revision ID: 0024_shared_lov_ext_attrs
Revises: 0023_dynamic_form
Create Date: 2026-12-04
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0024_shared_lov_ext_attrs"
down_revision = "0023_dynamic_form"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("RECON_RPT_SHARED_LOV")}
    if "EXT_ATTRS" not in cols:
        with op.batch_alter_table("RECON_RPT_SHARED_LOV") as batch_op:
            batch_op.add_column(sa.Column("EXT_ATTRS", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    cols = {c["name"] for c in inspector.get_columns("RECON_RPT_SHARED_LOV")}
    if "EXT_ATTRS" in cols:
        with op.batch_alter_table("RECON_RPT_SHARED_LOV") as batch_op:
            batch_op.drop_column("EXT_ATTRS")
