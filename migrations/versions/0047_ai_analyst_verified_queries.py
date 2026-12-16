"""ai_analyst_verified_queries

Revision ID: 0047_ai_analyst_verified_queries
Revises: 0046_ops_comment_chat_ext
Create Date: 2026-12-15

Task 1012: Bổ sung bảng Verified Queries (RECON_AI_ANALYST_VERIFIED_Q) cho AI Analyst
và cột AI_SYNONYMS trên RECON_RPT_MODEL_FIELD / RECON_RPT_MODEL_MEASURE.
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0047_ai_analyst_verified_queries"
down_revision: Union[str, None] = "0046_ops_comment_chat_ext"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}

    if "RECON_AI_ANALYST_VERIFIED_Q" not in tables:
        op.create_table(
            "RECON_AI_ANALYST_VERIFIED_Q",
            sa.Column(
                "ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                primary_key=True,
                autoincrement=True,
            ),
            sa.Column(
                "MODEL_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RPT_MODEL.ID", name="fk_ai_analyst_vq_model", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("QUESTION_PATTERN", sa.String(500), nullable=False),
            sa.Column("NORMALIZED_KEY", sa.String(500), nullable=False),
            sa.Column("INTENT_JSON", sa.Text(), nullable=False),
            sa.Column("CHART_SPEC_JSON", sa.Text(), nullable=True),
            sa.Column("USE_COUNT", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_ai_analyst_vq_active"),
        )
        op.create_index("ix_ai_analyst_vq_model_act", "RECON_AI_ANALYST_VERIFIED_Q", ["MODEL_ID", "IS_ACTIVE"])

    if "RECON_RPT_MODEL_FIELD" in tables:
        fld_cols = {c["name"].upper() for c in insp.get_columns("RECON_RPT_MODEL_FIELD")}
        if "AI_SYNONYMS" not in fld_cols:
            with op.batch_alter_table("RECON_RPT_MODEL_FIELD") as batch_op:
                batch_op.add_column(sa.Column("AI_SYNONYMS", sa.String(500), nullable=True))

    if "RECON_RPT_MODEL_MEASURE" in tables:
        meas_cols = {c["name"].upper() for c in insp.get_columns("RECON_RPT_MODEL_MEASURE")}
        if "AI_SYNONYMS" not in meas_cols:
            with op.batch_alter_table("RECON_RPT_MODEL_MEASURE") as batch_op:
                batch_op.add_column(sa.Column("AI_SYNONYMS", sa.String(500), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}

    if "RECON_RPT_MODEL_MEASURE" in tables:
        meas_cols = {c["name"].upper() for c in insp.get_columns("RECON_RPT_MODEL_MEASURE")}
        if "AI_SYNONYMS" in meas_cols:
            with op.batch_alter_table("RECON_RPT_MODEL_MEASURE") as batch_op:
                batch_op.drop_column("AI_SYNONYMS")

    if "RECON_RPT_MODEL_FIELD" in tables:
        fld_cols = {c["name"].upper() for c in insp.get_columns("RECON_RPT_MODEL_FIELD")}
        if "AI_SYNONYMS" in fld_cols:
            with op.batch_alter_table("RECON_RPT_MODEL_FIELD") as batch_op:
                batch_op.drop_column("AI_SYNONYMS")

    if "RECON_AI_ANALYST_VERIFIED_Q" in tables:
        ix_names = {str(ix.get("name") or "").upper() for ix in insp.get_indexes("RECON_AI_ANALYST_VERIFIED_Q")}
        if "IX_AI_ANALYST_VQ_MODEL_ACT" in ix_names:
            op.drop_index("ix_ai_analyst_vq_model_act", table_name="RECON_AI_ANALYST_VERIFIED_Q")
        op.drop_table("RECON_AI_ANALYST_VERIFIED_Q")
