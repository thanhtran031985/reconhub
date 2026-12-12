"""bug_workflow_ext

Revision ID: 0045_bug_workflow_ext
Revises: 0044_ops_incidents
Create Date: 2026-12-12

Task 1005: Mở rộng schema luồng Bug & Giao việc — Approver/Maker-Checker,
Collaborators (RECON_SUPPORT_COLLAB), Sub-task 1 cấp (PARENT_TICKET_ID),
Checklist (RECON_SUPPORT_CHECKLIST), Gia hạn Deadline (RECON_SUPPORT_EXT_REQ)
và Nhật ký dòng thời gian (RECON_SUPPORT_EVENT).
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0045_bug_workflow_ext"
down_revision: Union[str, None] = "0044_ops_incidents"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_NEW_TICKET_STATUS_EXPR = (
    "STATUS IN ('NEW', 'TRIAGED', 'IN_PROGRESS', 'BLOCKED', "
    "'PENDING_APPROVAL', 'FIXED', 'VERIFIED', 'CLOSED', 'CANCELLED')"
)
_OLD_TICKET_STATUS_EXPR = "STATUS IN ('NEW', 'TRIAGED', 'IN_PROGRESS', 'FIXED', 'VERIFIED', 'CLOSED')"


def _id_column() -> sa.Column[int]:
    return sa.Column(
        "ID",
        sa.BigInteger().with_variant(sa.Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )


def _drop_matching_check_constraints(
    batch_op: Any,
    table_name: str,
    existing_cks: set[str],
    tokens: tuple[str, ...],
) -> None:
    prefix = f"ck_{table_name}_"
    for ck_name in sorted(existing_cks):
        lower = ck_name.lower()
        if any(tok in lower for tok in tokens):
            logical_name = ck_name[len(prefix) :] if ck_name.startswith(prefix) else ck_name
            batch_op.drop_constraint(logical_name, type_="check")


def _drop_matching_fk(batch_op: Any, existing_fks: list[dict[str, Any]], expected_name: str) -> None:
    target = expected_name.lower()
    for fk in existing_fks:
        fk_name = fk.get("name")
        if fk_name and str(fk_name).lower() == target:
            batch_op.drop_constraint(str(fk_name), type_="foreignkey")
            return


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    # 1. Mở rộng bảng RECON_SUPPORT_TICKET (dùng double-quote cho schema_inspector)
    if "RECON_SUPPORT_TICKET" in existing:
        existing_cols = {str(c["name"]) for c in insp.get_columns("RECON_SUPPORT_TICKET")}
        existing_cks = {str(c.get("name") or "") for c in insp.get_check_constraints("RECON_SUPPORT_TICKET")}
        existing_fks = insp.get_foreign_keys("RECON_SUPPORT_TICKET")
        existing_fk_names = {str(fk.get("name") or "").lower() for fk in existing_fks}
        existing_idx = {str(ix.get("name") or "") for ix in insp.get_indexes("RECON_SUPPORT_TICKET")}

        with op.batch_alter_table("RECON_SUPPORT_TICKET") as batch_op:
            if "TICKET_KIND" not in existing_cols:
                batch_op.add_column(
                    sa.Column("TICKET_KIND", sa.String(20), nullable=False, server_default="BUG")
                )
            if "PARENT_TICKET_ID" not in existing_cols:
                batch_op.add_column(
                    sa.Column("PARENT_TICKET_ID", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=True)
                )
            if "APPROVER_USER_ID" not in existing_cols:
                batch_op.add_column(
                    sa.Column("APPROVER_USER_ID", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=True)
                )
            if "START_DATE" not in existing_cols:
                batch_op.add_column(sa.Column("START_DATE", sa.Date(), nullable=True))
            if "DUE_DATE" not in existing_cols:
                batch_op.add_column(sa.Column("DUE_DATE", sa.Date(), nullable=True))
            if "ORIGINAL_DUE_DATE" not in existing_cols:
                batch_op.add_column(sa.Column("ORIGINAL_DUE_DATE", sa.Date(), nullable=True))
            if "PROGRESS_PCT" not in existing_cols:
                batch_op.add_column(
                    sa.Column("PROGRESS_PCT", sa.Integer(), nullable=False, server_default="0")
                )
            if "BLOCKED_REASON" not in existing_cols:
                batch_op.add_column(sa.Column("BLOCKED_REASON", sa.Text(), nullable=True))
            if "REJECT_NOTE" not in existing_cols:
                batch_op.add_column(sa.Column("REJECT_NOTE", sa.Text(), nullable=True))
            if "CANCEL_REASON" not in existing_cols:
                batch_op.add_column(sa.Column("CANCEL_REASON", sa.Text(), nullable=True))
            if "COMPLETED_AT" not in existing_cols:
                batch_op.add_column(sa.Column("COMPLETED_AT", sa.DateTime(), nullable=True))

            _drop_matching_check_constraints(batch_op, "RECON_SUPPORT_TICKET", existing_cks, ("tkt_status",))
            batch_op.create_check_constraint("ck_ops_tkt_status", _NEW_TICKET_STATUS_EXPR)

            if not any("tkt_kind" in c.lower() for c in existing_cks):
                batch_op.create_check_constraint("ck_ops_tkt_kind", "TICKET_KIND IN ('BUG', 'TASK')")
            if not any("tkt_parent_self" in c.lower() for c in existing_cks):
                batch_op.create_check_constraint(
                    "ck_ops_tkt_parent_self", "PARENT_TICKET_ID IS NULL OR PARENT_TICKET_ID <> ID"
                )
            if not any("tkt_dates" in c.lower() for c in existing_cks):
                batch_op.create_check_constraint(
                    "ck_ops_tkt_dates", "DUE_DATE IS NULL OR START_DATE IS NULL OR DUE_DATE >= START_DATE"
                )
            if not any("tkt_prog" in c.lower() for c in existing_cks):
                batch_op.create_check_constraint("ck_ops_tkt_prog", "PROGRESS_PCT >= 0 AND PROGRESS_PCT <= 100")

            if "fk_ops_tkt_parent" not in existing_fk_names:
                batch_op.create_foreign_key(
                    "fk_ops_tkt_parent",
                    "RECON_SUPPORT_TICKET",
                    ["PARENT_TICKET_ID"],
                    ["ID"],
                    ondelete="SET NULL",
                )
            if "fk_ops_tkt_approver" not in existing_fk_names:
                batch_op.create_foreign_key(
                    "fk_ops_tkt_approver",
                    "RECON_USER",
                    ["APPROVER_USER_ID"],
                    ["ID"],
                    ondelete="SET NULL",
                )

            if "ix_ops_tkt_parent" not in existing_idx:
                batch_op.create_index("ix_ops_tkt_parent", ["PARENT_TICKET_ID"])
            if "ix_ops_tkt_approver" not in existing_idx:
                batch_op.create_index("ix_ops_tkt_approver", ["APPROVER_USER_ID"])
            if "ix_ops_tkt_due" not in existing_idx:
                batch_op.create_index("ix_ops_tkt_due", ["DUE_DATE"])

        # Backfill PROGRESS_PCT = 100 cho các phiếu đã VERIFIED/CLOSED từ Task 1004
        bind.execute(
            sa.text(
                "UPDATE RECON_SUPPORT_TICKET SET PROGRESS_PCT = 100 "
                "WHERE STATUS IN ('VERIFIED', 'CLOSED') AND PROGRESS_PCT = 0"
            )
        )

    # 2. Bảng RECON_SUPPORT_COLLAB
    if "RECON_SUPPORT_COLLAB" not in existing:
        op.create_table(
            "RECON_SUPPORT_COLLAB",
            _id_column(),
            sa.Column(
                "TICKET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_clb_tkt", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "USER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_ops_clb_usr", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("ADDED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("TICKET_ID", "USER_ID", name="uq_ops_collab_tkt_user"),
        )
        op.create_index("ix_ops_clb_usr", "RECON_SUPPORT_COLLAB", ["USER_ID"])

    # 3. Bảng RECON_SUPPORT_CHECKLIST
    if "RECON_SUPPORT_CHECKLIST" not in existing:
        op.create_table(
            "RECON_SUPPORT_CHECKLIST",
            _id_column(),
            sa.Column(
                "TICKET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_chk_tkt", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("TITLE", sa.String(300), nullable=False),
            sa.Column("IS_DONE", sa.String(1), nullable=False, server_default="N"),
            sa.Column("SORT_ORDER", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("DONE_BY", sa.String(60), nullable=True),
            sa.Column("DONE_AT", sa.DateTime(), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint("IS_DONE IN ('Y', 'N')", name="ck_ops_chk_done"),
        )
        op.create_index("ix_ops_chk_tkt", "RECON_SUPPORT_CHECKLIST", ["TICKET_ID"])

    # 4. Bảng RECON_SUPPORT_EXT_REQ
    if "RECON_SUPPORT_EXT_REQ" not in existing:
        op.create_table(
            "RECON_SUPPORT_EXT_REQ",
            _id_column(),
            sa.Column(
                "TICKET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_ext_tkt", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "REQUESTER_USER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_ops_ext_req_u"),
                nullable=False,
            ),
            sa.Column(
                "APPROVER_USER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_ops_ext_app_u"),
                nullable=False,
            ),
            sa.Column("OLD_DUE_DATE", sa.Date(), nullable=False),
            sa.Column("REQUESTED_DUE_DATE", sa.Date(), nullable=False),
            sa.Column("REASON", sa.Text(), nullable=False),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="PENDING"),
            sa.Column("REVIEW_NOTE", sa.Text(), nullable=True),
            sa.Column("REVIEWED_BY", sa.String(60), nullable=True),
            sa.Column("REVIEWED_AT", sa.DateTime(), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint("REQUESTED_DUE_DATE > OLD_DUE_DATE", name="ck_ops_ext_dates"),
            sa.CheckConstraint("STATUS IN ('PENDING', 'APPROVED', 'REJECTED', 'VOID')", name="ck_ops_ext_status"),
        )
        op.create_index("ix_ops_ext_tkt_st", "RECON_SUPPORT_EXT_REQ", ["TICKET_ID", "STATUS"])

    # 5. Bảng RECON_SUPPORT_EVENT
    if "RECON_SUPPORT_EVENT" not in existing:
        op.create_table(
            "RECON_SUPPORT_EVENT",
            _id_column(),
            sa.Column(
                "TICKET_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_SUPPORT_TICKET.ID", name="fk_ops_evt_tkt", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("ACTOR_USERNAME", sa.String(60), nullable=False),
            sa.Column("EVENT_CODE", sa.String(50), nullable=False),
            sa.Column("DETAIL_JSON", sa.Text(), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_ops_evt_tkt_at", "RECON_SUPPORT_EVENT", ["TICKET_ID", "CREATED_AT"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    for tbl_name in (
        "RECON_SUPPORT_EVENT",
        "RECON_SUPPORT_EXT_REQ",
        "RECON_SUPPORT_CHECKLIST",
        "RECON_SUPPORT_COLLAB",
    ):
        if tbl_name in existing:
            op.drop_table(tbl_name)

    if "RECON_SUPPORT_TICKET" in existing:
        # Quy về tập trạng thái Task 1004 trước khi khôi phục CHECK constraint cũ
        bind.execute(
            sa.text(
                "UPDATE RECON_SUPPORT_TICKET SET STATUS = 'IN_PROGRESS' "
                "WHERE STATUS IN ('BLOCKED', 'PENDING_APPROVAL')"
            )
        )
        bind.execute(
            sa.text("UPDATE RECON_SUPPORT_TICKET SET STATUS = 'CLOSED' WHERE STATUS = 'CANCELLED'")
        )

        existing_cols = {str(c["name"]) for c in insp.get_columns("RECON_SUPPORT_TICKET")}
        existing_cks = {str(c.get("name") or "") for c in insp.get_check_constraints("RECON_SUPPORT_TICKET")}
        existing_fks = insp.get_foreign_keys("RECON_SUPPORT_TICKET")
        existing_idx = {str(ix.get("name") or "") for ix in insp.get_indexes("RECON_SUPPORT_TICKET")}

        with op.batch_alter_table("RECON_SUPPORT_TICKET") as batch_op:
            # DB-002: Xóa index -> check constraint -> FK trước khi drop_column
            for ix_name in ("ix_ops_tkt_due", "ix_ops_tkt_approver", "ix_ops_tkt_parent"):
                if ix_name in existing_idx:
                    batch_op.drop_index(ix_name)

            _drop_matching_check_constraints(
                batch_op,
                "RECON_SUPPORT_TICKET",
                existing_cks,
                ("tkt_status", "tkt_kind", "tkt_parent_self", "tkt_dates", "tkt_prog"),
            )
            batch_op.create_check_constraint("ck_ops_tkt_status", _OLD_TICKET_STATUS_EXPR)

            _drop_matching_fk(batch_op, existing_fks, "fk_ops_tkt_approver")
            _drop_matching_fk(batch_op, existing_fks, "fk_ops_tkt_parent")

            for col_name in (
                "COMPLETED_AT",
                "CANCEL_REASON",
                "REJECT_NOTE",
                "BLOCKED_REASON",
                "PROGRESS_PCT",
                "ORIGINAL_DUE_DATE",
                "DUE_DATE",
                "START_DATE",
                "APPROVER_USER_ID",
                "PARENT_TICKET_ID",
                "TICKET_KIND",
            ):
                if col_name in existing_cols:
                    batch_op.drop_column(col_name)
