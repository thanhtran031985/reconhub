"""ai_analyst_trace

Revision ID: 0042_ai_analyst_trace
Revises: 0041_ai_analyst
Create Date: 2026-12-11

Task 1003: Bổ sung cột TRACE_JSON vào RECON_AI_ANALYST_MSG để lưu chi tiết
các bước xử lý của AI & giải thích câu SQL tự sinh.
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0042_ai_analyst_trace"
down_revision: Union[str, None] = "0041_ai_analyst"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_AI_ANALYST_MSG" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("RECON_AI_ANALYST_MSG")}
        if "TRACE_JSON" not in cols:
            op.add_column("RECON_AI_ANALYST_MSG", sa.Column("TRACE_JSON", sa.Text(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_AI_ANALYST_MSG" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("RECON_AI_ANALYST_MSG")}
        if "TRACE_JSON" in cols:
            with op.batch_alter_table("RECON_AI_ANALYST_MSG") as batch_op:
                batch_op.drop_column("TRACE_JSON")
