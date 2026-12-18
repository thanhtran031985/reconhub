"""ai_analyst_sample_questions

Revision ID: 0050_ai_analyst_sample_questions
Revises: 0049_inbound_data_api
Create Date: 2026-12-18

Bổ sung cột SAMPLE_QUESTIONS_JSON vào RECON_AI_ANALYST_MODEL_CFG để cấu hình
câu hỏi mẫu gợi ý theo từng Semantic Model trên /ai-analyst.
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0050_ai_analyst_sample_questions"
down_revision: str | None = "0049_inbound_data_api"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}
    if "RECON_AI_ANALYST_MODEL_CFG" in tables:
        cols = {c["name"].upper() for c in insp.get_columns("RECON_AI_ANALYST_MODEL_CFG")}
        if "SAMPLE_QUESTIONS_JSON" not in cols:
            with op.batch_alter_table("RECON_AI_ANALYST_MODEL_CFG", schema=None) as batch_op:
                batch_op.add_column(sa.Column("SAMPLE_QUESTIONS_JSON", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = {str(t).upper() for t in insp.get_table_names()}
    if "RECON_AI_ANALYST_MODEL_CFG" in tables:
        cols = {c["name"].upper() for c in insp.get_columns("RECON_AI_ANALYST_MODEL_CFG")}
        if "SAMPLE_QUESTIONS_JSON" in cols:
            with op.batch_alter_table("RECON_AI_ANALYST_MODEL_CFG", schema=None) as batch_op:
                batch_op.drop_column("SAMPLE_QUESTIONS_JSON")
