"""ai_analyst

Revision ID: 0041_ai_analyst
Revises: 0040_approval_notif_log
Create Date: 2026-12-11

Task 1003: Bảng lưu phiên & lịch sử hỏi đáp AI Report Analyst
(RECON_AI_ANALYST_SESSION, RECON_AI_ANALYST_MSG).
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0041_ai_analyst"
down_revision: Union[str, None] = "0040_approval_notif_log"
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

    if "RECON_AI_ANALYST_SESSION" not in existing:
        op.create_table(
            "RECON_AI_ANALYST_SESSION",
            _id_column(),
            sa.Column("TITLE", sa.String(200), nullable=False),
            sa.Column(
                "MODEL_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RPT_MODEL.ID", name="fk_ai_analyst_sess_model", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "MODEL_VERSION_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_RPT_MODEL_VER.ID", name="fk_ai_analyst_sess_ver", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("OLLAMA_MODEL", sa.String(120), nullable=False),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_ai_analyst_sess_owner_upd", "RECON_AI_ANALYST_SESSION", ["CREATED_BY", "UPDATED_AT"])

    if "RECON_AI_ANALYST_MSG" not in existing:
        op.create_table(
            "RECON_AI_ANALYST_MSG",
            _id_column(),
            sa.Column(
                "SESSION_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_AI_ANALYST_SESSION.ID", name="fk_ai_analyst_msg_sess", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("ROLE", sa.String(20), nullable=False),
            sa.Column("CONTENT", sa.Text(), nullable=False),
            sa.Column("INTENT_JSON", sa.Text(), nullable=True),
            sa.Column("CHART_SPEC_JSON", sa.Text(), nullable=True),
            sa.Column("COMPILED_SQL", sa.Text(), nullable=True),
            sa.Column("BINDS_JSON", sa.Text(), nullable=True),
            sa.Column("ROW_COUNT", sa.Integer(), nullable=True),
            sa.Column("DURATION_MS", sa.Integer(), nullable=True),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="OK"),
            sa.Column("ERROR_CODE", sa.String(60), nullable=True),
            sa.Column("ERROR_MESSAGE", sa.String(500), nullable=True),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint("ROLE IN ('USER', 'ASSISTANT')", name="ck_ai_analyst_msg_role"),
            sa.CheckConstraint("STATUS IN ('OK', 'ERROR', 'RUNNING')", name="ck_ai_analyst_msg_status"),
        )
        op.create_index("ix_ai_analyst_msg_sess_at", "RECON_AI_ANALYST_MSG", ["SESSION_ID", "CREATED_AT"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "RECON_AI_ANALYST_MSG" in existing:
        existing_indexes = {idx["name"] for idx in insp.get_indexes("RECON_AI_ANALYST_MSG")}
        if "ix_ai_analyst_msg_sess_at" in existing_indexes:
            op.drop_index("ix_ai_analyst_msg_sess_at", table_name="RECON_AI_ANALYST_MSG")
        op.drop_table("RECON_AI_ANALYST_MSG")

    if "RECON_AI_ANALYST_SESSION" in existing:
        existing_indexes = {idx["name"] for idx in insp.get_indexes("RECON_AI_ANALYST_SESSION")}
        if "ix_ai_analyst_sess_owner_upd" in existing_indexes:
            op.drop_index("ix_ai_analyst_sess_owner_upd", table_name="RECON_AI_ANALYST_SESSION")
        op.drop_table("RECON_AI_ANALYST_SESSION")
