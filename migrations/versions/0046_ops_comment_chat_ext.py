"""ops_comment_chat_ext

Revision ID: 0046_ops_comment_chat_ext
Revises: 0045_bug_workflow_ext
Create Date: 2026-12-12

Task 1011: Mở rộng bảng RECON_SUPPORT_COMMENT hỗ trợ reply trích dẫn
(REPLY_TO_COMMENT_ID), đính kèm ảnh/file (ATTACHMENT_ID) và xóa mềm (IS_DELETED).
Tương thích SQLite batch mode và Oracle.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0046_ops_comment_chat_ext"
down_revision: Union[str, None] = "0045_bug_workflow_ext"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_cols = {c["name"] for c in insp.get_columns("RECON_SUPPORT_COMMENT")}
    with op.batch_alter_table("RECON_SUPPORT_COMMENT") as batch_op:
        if "REPLY_TO_COMMENT_ID" not in existing_cols:
            batch_op.add_column(
                sa.Column("REPLY_TO_COMMENT_ID", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=True)
            )
        if "ATTACHMENT_ID" not in existing_cols:
            batch_op.add_column(
                sa.Column("ATTACHMENT_ID", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=True)
            )
        if "IS_DELETED" not in existing_cols:
            batch_op.add_column(
                sa.Column("IS_DELETED", sa.String(1), nullable=False, server_default="N")
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_cols = {c["name"] for c in insp.get_columns("RECON_SUPPORT_COMMENT")}
    with op.batch_alter_table("RECON_SUPPORT_COMMENT") as batch_op:
        for col in ("IS_DELETED", "ATTACHMENT_ID", "REPLY_TO_COMMENT_ID"):
            if col in existing_cols:
                batch_op.drop_column(col)
