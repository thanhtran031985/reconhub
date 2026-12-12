"""ops_incidents

Revision ID: 0044_ops_incidents
Revises: 0043_ai_analyst_model_cfg
Create Date: 2026-12-12

Task 1004: Trung tâm Nhật ký chạy AI, Giám sát lỗi Hệ thống & Phiếu báo lỗi chia Team.
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0044_ops_incidents"
down_revision: Union[str, None] = "0043_ai_analyst_model_cfg"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _id_column() -> sa.Column[int]:
    return sa.Column(
        "ID",
        sa.BigInteger().with_variant(sa.Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )


def _seed_ops_support_team(bind: sa.engine.Connection) -> None:
    lt_tbl = sa.table(
        "RECON_LOOKUP_TYPE",
        sa.column("LOOKUP_TYPE", sa.String),
        sa.column("TYPE_NAME", sa.String),
        sa.column("DESCRIPTION", sa.String),
        sa.column("IS_SYSTEM", sa.String),
        sa.column("IS_ACTIVE", sa.String),
    )
    lc_tbl = sa.table(
        "RECON_LOOKUP_CODE",
        sa.column("LOOKUP_TYPE", sa.String),
        sa.column("LOOKUP_CODE", sa.String),
        sa.column("MEANING", sa.String),
        sa.column("DISPLAY_ORDER", sa.Integer),
        sa.column("COLOR_BADGE", sa.String),
        sa.column("ICON_NAME", sa.String),
        sa.column("IS_DEFAULT", sa.String),
        sa.column("IS_SYSTEM", sa.String),
        sa.column("IS_ACTIVE", sa.String),
    )
    exists_type = bind.execute(
        sa.select(lt_tbl.c.LOOKUP_TYPE).where(lt_tbl.c.LOOKUP_TYPE == "OPS_SUPPORT_TEAM")
    ).scalar()
    if not exists_type:
        bind.execute(
            lt_tbl.insert().values(
                LOOKUP_TYPE="OPS_SUPPORT_TEAM",
                TYPE_NAME="Nhóm xử lý sự cố (Team)",
                DESCRIPTION="Danh mục team phụ trách xử lý lỗi hệ thống và user báo lỗi",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
            )
        )
    teams = [
        ("UI", "UI / Giao diện", 1, "blue", "lucide:layout", "N"),
        ("BACKEND", "Backend / Nghiệp vụ", 2, "indigo", "lucide:server", "Y"),
        ("AI", "AI / Ollama", 3, "purple", "lucide:sparkles", "N"),
        ("DATA", "Dữ liệu / Oracle", 4, "teal", "lucide:database", "N"),
        ("INFRA", "Hệ thống / Hạ tầng", 5, "orange", "lucide:cpu", "N"),
    ]
    for code, meaning, order, color, icon, is_def in teams:
        exists_c = bind.execute(
            sa.select(lc_tbl.c.LOOKUP_CODE).where(
                lc_tbl.c.LOOKUP_TYPE == "OPS_SUPPORT_TEAM",
                lc_tbl.c.LOOKUP_CODE == code,
            )
        ).scalar()
        if not exists_c:
            bind.execute(
                lc_tbl.insert().values(
                    LOOKUP_TYPE="OPS_SUPPORT_TEAM",
                    LOOKUP_CODE=code,
                    MEANING=meaning,
                    DISPLAY_ORDER=order,
                    COLOR_BADGE=color,
                    ICON_NAME=icon,
                    IS_DEFAULT=is_def,
                    IS_SYSTEM="Y",
                    IS_ACTIVE="Y",
                )
            )


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "RECON_SYS_EVENT_LOG" not in existing:
        op.create_table(
            "RECON_SYS_EVENT_LOG",
            _id_column(),
            sa.Column("EVENT_TYPE", sa.String(30), nullable=False),
            sa.Column("REQUEST_ID", sa.String(32), nullable=True),
            sa.Column("ERROR_CODE", sa.String(64), nullable=True),
            sa.Column("ERROR_FINGERPRINT", sa.String(64), nullable=False),
            sa.Column("OCCURRENCE_COUNT", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("PAGE_PATH", sa.String(200), nullable=True),
            sa.Column("USER_NAME", sa.String(60), nullable=True),
            sa.Column("SUMMARY", sa.String(500), nullable=False),
            sa.Column("QUESTION_TEXT", sa.Text(), nullable=True),
            sa.Column("ANSWER_TEXT", sa.Text(), nullable=True),
            sa.Column("DURATION_MS", sa.Integer(), nullable=True),
            sa.Column("TRACE_JSON", sa.Text(), nullable=True),
            sa.Column("STACKTRACE_MASKED", sa.Text(), nullable=True),
            sa.Column(
                "AI_MSG_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_AI_ANALYST_MSG.ID", name="fk_ops_evt_ai_msg", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("FIRST_SEEN_AT", sa.DateTime(), nullable=False),
            sa.Column("LAST_SEEN_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint(
                "EVENT_TYPE IN ('AI_RUN', 'SERVICE_ERROR', 'UI_CLIENT_ERROR', 'WORKER_ERROR')",
                name="ck_ops_evt_type",
            ),
        )
        op.create_index("ix_ops_evt_req_id", "RECON_SYS_EVENT_LOG", ["REQUEST_ID"])
        op.create_index("ix_ops_evt_fp_seen", "RECON_SYS_EVENT_LOG", ["ERROR_FINGERPRINT", "LAST_SEEN_AT"])
        op.create_index("ix_ops_evt_type_seen", "RECON_SYS_EVENT_LOG", ["EVENT_TYPE", "LAST_SEEN_AT"])

    if "RECON_SUPPORT_TICKET" not in existing:
        op.create_table(
            "RECON_SUPPORT_TICKET",
            _id_column(),
            sa.Column("TICKET_CODE", sa.String(30), nullable=False),
            sa.Column("SOURCE", sa.String(20), nullable=False),
            sa.Column(
                "LINKED_EVENT_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_SYS_EVENT_LOG.ID", name="fk_ops_tkt_event", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("REQUEST_ID", sa.String(32), nullable=True),
            sa.Column("PAGE_PATH", sa.String(200), nullable=True),
            sa.Column("BROWSER_INFO", sa.String(300), nullable=True),
            sa.Column("TEAM_CODE", sa.String(50), nullable=True),
            sa.Column("PRIORITY", sa.String(10), nullable=False, server_default="P3"),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="NEW"),
            sa.Column("REPORTER_USERNAME", sa.String(60), nullable=False),
            sa.Column(
                "ASSIGNEE_USER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_ops_tkt_assignee", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("TITLE", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.Text(), nullable=False),
            sa.Column("ROOT_CAUSE", sa.Text(), nullable=True),
            sa.Column("FIX_GUIDE", sa.Text(), nullable=True),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("TICKET_CODE", name="uq_ops_tkt_code"),
            sa.CheckConstraint("SOURCE IN ('USER_REPORT', 'FROM_EVENT_LOG')", name="ck_ops_tkt_source"),
            sa.CheckConstraint("PRIORITY IN ('P1', 'P2', 'P3', 'P4')", name="ck_ops_tkt_prio"),
            sa.CheckConstraint(
                "STATUS IN ('NEW', 'TRIAGED', 'IN_PROGRESS', 'FIXED', 'VERIFIED', 'CLOSED')",
                name="ck_ops_tkt_status",
            ),
        )
        op.create_index("ix_ops_tkt_status_prio", "RECON_SUPPORT_TICKET", ["STATUS", "PRIORITY"])
        op.create_index("ix_ops_tkt_reporter", "RECON_SUPPORT_TICKET", ["REPORTER_USERNAME", "UPDATED_AT"])

    if "RECON_SUPPORT_COMMENT" not in existing:
        op.create_table(
            "RECON_SUPPORT_COMMENT",
            _id_column(),
            sa.Column(
                "TICKET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_cmt_tkt", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("AUTHOR_USERNAME", sa.String(60), nullable=False),
            sa.Column("BODY", sa.Text(), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_ops_cmt_tkt_at", "RECON_SUPPORT_COMMENT", ["TICKET_ID", "CREATED_AT"])

    if "RECON_SUPPORT_ATTACHMENT" not in existing:
        op.create_table(
            "RECON_SUPPORT_ATTACHMENT",
            _id_column(),
            sa.Column(
                "TICKET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_att_tkt", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("FILE_NAME", sa.String(255), nullable=False),
            sa.Column("MIME_TYPE", sa.String(80), nullable=False),
            sa.Column("SIZE_BYTES", sa.Integer(), nullable=False),
            sa.Column("STORAGE_PATH", sa.String(500), nullable=False),
            sa.Column("UPLOADED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_ops_att_tkt", "RECON_SUPPORT_ATTACHMENT", ["TICKET_ID"])

    if "RECON_LOOKUP_TYPE" in existing and "RECON_LOOKUP_CODE" in existing:
        _seed_ops_support_team(bind)


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "RECON_SUPPORT_ATTACHMENT" in existing:
        idxs = {idx["name"] for idx in insp.get_indexes("RECON_SUPPORT_ATTACHMENT")}
        if "ix_ops_att_tkt" in idxs:
            op.drop_index("ix_ops_att_tkt", table_name="RECON_SUPPORT_ATTACHMENT")
        op.drop_table("RECON_SUPPORT_ATTACHMENT")

    if "RECON_SUPPORT_COMMENT" in existing:
        idxs = {idx["name"] for idx in insp.get_indexes("RECON_SUPPORT_COMMENT")}
        if "ix_ops_cmt_tkt_at" in idxs:
            op.drop_index("ix_ops_cmt_tkt_at", table_name="RECON_SUPPORT_COMMENT")
        op.drop_table("RECON_SUPPORT_COMMENT")

    if "RECON_SUPPORT_TICKET" in existing:
        idxs = {idx["name"] for idx in insp.get_indexes("RECON_SUPPORT_TICKET")}
        for ix_name in ("ix_ops_tkt_status_prio", "ix_ops_tkt_reporter"):
            if ix_name in idxs:
                op.drop_index(ix_name, table_name="RECON_SUPPORT_TICKET")
        op.drop_table("RECON_SUPPORT_TICKET")

    if "RECON_SYS_EVENT_LOG" in existing:
        idxs = {idx["name"] for idx in insp.get_indexes("RECON_SYS_EVENT_LOG")}
        for ix_name in ("ix_ops_evt_req_id", "ix_ops_evt_fp_seen", "ix_ops_evt_type_seen"):
            if ix_name in idxs:
                op.drop_index(ix_name, table_name="RECON_SYS_EVENT_LOG")
        op.drop_table("RECON_SYS_EVENT_LOG")
