"""approval_notif_log

Revision ID: 0040_approval_notif_log
Revises: 0039_ai_engineering_playbook
Create Date: 2026-12-11

Task 1002: Nhật ký gửi thông báo phê duyệt đa kênh (RECON_APPROVAL_NOTIF_LOG).
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0040_approval_notif_log"
down_revision: Union[str, None] = "0039_ai_engineering_playbook"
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

    if "RECON_APPROVAL_NOTIF_LOG" not in existing:
        op.create_table(
            "RECON_APPROVAL_NOTIF_LOG",
            _id_column(),
            sa.Column(
                "INSTANCE_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_APPROVAL_INSTANCE.ID", name="fk_app_notif_log_inst", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("ROUND_NO", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("STEP_NO", sa.Integer(), nullable=True),
            sa.Column("EVENT_TYPE", sa.String(60), nullable=False),
            sa.Column("CHANNEL", sa.String(20), nullable=False),
            sa.Column("RECIPIENT", sa.String(120), nullable=False),
            sa.Column("STATUS", sa.String(20), nullable=False),
            sa.Column("ERROR_DETAIL", sa.String(500), nullable=True),
            sa.Column("SENT_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint("CHANNEL IN ('IN_APP', 'EMAIL', 'CHAT')", name="ck_app_notif_log_chan"),
            sa.CheckConstraint("STATUS IN ('SENT', 'FAILED', 'SKIPPED')", name="ck_app_notif_log_stat"),
        )
        op.create_index("ix_app_notif_log_inst_sent", "RECON_APPROVAL_NOTIF_LOG", ["INSTANCE_ID", "SENT_AT"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "RECON_APPROVAL_NOTIF_LOG" in existing:
        existing_indexes = {idx["name"] for idx in insp.get_indexes("RECON_APPROVAL_NOTIF_LOG")}
        if "ix_app_notif_log_inst_sent" in existing_indexes:
            op.drop_index("ix_app_notif_log_inst_sent", table_name="RECON_APPROVAL_NOTIF_LOG")
        op.drop_table("RECON_APPROVAL_NOTIF_LOG")
