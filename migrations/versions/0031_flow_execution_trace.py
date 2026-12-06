"""flow_execution_trace

Revision ID: 0031_flow_execution_trace
Revises: 0030_api_connector_session_token
Create Date: 2026-12-06

Bổ sung siêu dữ liệu thực thi & phân trang trên RECON_INGEST_BATCH và tạo bảng
RECON_FLOW_REQUEST_LOG lưu chi tiết từng request phân trang (tương thích SQLite & Oracle).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db.metadata import JsonText

revision: str = "0031_flow_execution_trace"
down_revision: Union[str, None] = "0030_api_connector_session_token"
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
    existing_tables = set(insp.get_table_names())

    if "RECON_INGEST_BATCH" in existing_tables:
        existing_cols = {col["name"].upper() for col in insp.get_columns("RECON_INGEST_BATCH")}
        needed_cols = {
            "REQUEST_META_JSON",
            "PAGES_FETCHED",
            "TOTAL_PAGES_HINT",
            "TOTAL_RECORDS_HINT",
        }
        if not (needed_cols <= existing_cols):
            with op.batch_alter_table("RECON_INGEST_BATCH") as batch_op:
                if "REQUEST_META_JSON" not in existing_cols:
                    batch_op.add_column(sa.Column("REQUEST_META_JSON", JsonText(), nullable=True))
                if "PAGES_FETCHED" not in existing_cols:
                    batch_op.add_column(sa.Column("PAGES_FETCHED", sa.Integer(), nullable=True))
                if "TOTAL_PAGES_HINT" not in existing_cols:
                    batch_op.add_column(sa.Column("TOTAL_PAGES_HINT", sa.Integer(), nullable=True))
                if "TOTAL_RECORDS_HINT" not in existing_cols:
                    batch_op.add_column(sa.Column("TOTAL_RECORDS_HINT", sa.Integer(), nullable=True))

    if "RECON_FLOW_REQUEST_LOG" not in existing_tables:
        op.create_table(
            "RECON_FLOW_REQUEST_LOG",
            _id_column(),
            sa.Column(
                "BATCH_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_INGEST_BATCH.ID", ondelete="CASCADE", name="fk_recon_flow_req_batch"),
                nullable=False,
            ),
            sa.Column("SEQ_NO", sa.Integer(), nullable=False),
            sa.Column("PAGE_LABEL", sa.String(100), nullable=False),
            sa.Column("HTTP_METHOD", sa.String(10), nullable=False),
            sa.Column("REQUEST_URL", sa.String(1000), nullable=False),
            sa.Column("REQUEST_BODY_JSON", sa.Text(), nullable=True),
            sa.Column("HTTP_STATUS", sa.Integer(), nullable=True),
            sa.Column("ATTEMPT_COUNT", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("ROWS_RETURNED", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("ELAPSED_MS", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("STOP_REASON", sa.String(200), nullable=True),
            sa.Column("ERROR_MESSAGE", sa.String(1000), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("EXT_ATTRS", sa.Text(), nullable=True),
        )
        op.create_index("ix_recon_flow_req_batch_seq", "RECON_FLOW_REQUEST_LOG", ["BATCH_ID", "SEQ_NO"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if "RECON_FLOW_REQUEST_LOG" in existing_tables:
        existing_idx = {ix["name"] for ix in insp.get_indexes("RECON_FLOW_REQUEST_LOG")}
        if "ix_recon_flow_req_batch_seq" in existing_idx:
            op.drop_index("ix_recon_flow_req_batch_seq", table_name="RECON_FLOW_REQUEST_LOG")
        op.drop_table("RECON_FLOW_REQUEST_LOG")

    if "RECON_INGEST_BATCH" in existing_tables:
        existing_cols = {col["name"].upper() for col in insp.get_columns("RECON_INGEST_BATCH")}
        drop_targets = [
            col_name
            for col_name in (
                "TOTAL_RECORDS_HINT",
                "TOTAL_PAGES_HINT",
                "PAGES_FETCHED",
                "REQUEST_META_JSON",
            )
            if col_name in existing_cols
        ]
        if drop_targets:
            with op.batch_alter_table("RECON_INGEST_BATCH") as batch_op:
                for col_name in drop_targets:
                    batch_op.drop_column(col_name)
