"""ai_analyst_model_cfg

Revision ID: 0043_ai_analyst_model_cfg
Revises: 0042_ai_analyst_trace
Create Date: 2026-12-11

Task 1003: Bảng cấu hình danh sách trường được phép gửi qua LLM theo từng
Semantic Model (RECON_AI_ANALYST_MODEL_CFG — Phương án B).
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0043_ai_analyst_model_cfg"
down_revision: Union[str, None] = "0042_ai_analyst_trace"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_AI_ANALYST_MODEL_CFG" not in insp.get_table_names():
        op.create_table(
            "RECON_AI_ANALYST_MODEL_CFG",
            sa.Column(
                "MODEL_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RPT_MODEL.ID", name="fk_ai_analyst_mcfg_model", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("ALLOWED_FIELD_CODES_JSON", sa.Text(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "RECON_AI_ANALYST_MODEL_CFG" in insp.get_table_names():
        op.drop_table("RECON_AI_ANALYST_MODEL_CFG")
