"""approval_workflow_core

Revision ID: 0037_approval_workflow_core
Revises: 0036_internal_chat_core
Create Date: 2026-12-10

Task 132: Hệ thống Quy trình phê duyệt nhiều cấp GĐ1 — 4 bảng dùng chung đa phân hệ:
- RECON_APPROVAL_POLICY
- RECON_APPROVAL_POLICY_STEP
- RECON_APPROVAL_INSTANCE
- RECON_APPROVAL_STEP_TASK
Và bổ sung 2 cột APPROVAL_INSTANCE_ID, APPROVAL_STATE trên RECON_OCR_DOC.
Tương thích SQLite batch mode và Oracle.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.db.metadata import JsonText

revision: str = "0037_approval_workflow_core"
down_revision: Union[str, None] = "0036_internal_chat_core"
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

    if "RECON_APPROVAL_POLICY" not in existing:
        op.create_table(
            "RECON_APPROVAL_POLICY",
            _id_column(),
            sa.Column("CODE", sa.String(60), nullable=False),
            sa.Column("NAME", sa.String(200), nullable=False),
            sa.Column("DESCRIPTION", sa.String(1000), nullable=True),
            sa.Column("ENTITY_TYPE", sa.String(40), nullable=False, server_default="OCR_DOC"),
            sa.Column("SCOPE_FILTER_JSON", JsonText(), nullable=True),
            sa.Column("TRIGGER_MODE", sa.String(30), nullable=False, server_default="MANUAL_SUBMIT"),
            sa.Column("CONDITION_RULES_JSON", JsonText(), nullable=True),
            sa.Column("PRIORITY", sa.Integer(), nullable=False, server_default="100"),
            sa.Column("MAKER_CHECKER_MODE", sa.String(30), nullable=False, server_default="NO_SELF_APPROVE"),
            sa.Column("REQUIRE_COMMENT_ON_OVERRIDE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("POST_ACTION_JSON", JsonText(), nullable=True),
            sa.Column("POLICY_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="N"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.UniqueConstraint("CODE", name="uq_recon_approval_policy_code"),
            sa.CheckConstraint(
                "ENTITY_TYPE IN ('OCR_DOC', 'ISSUE', 'TEMPLATE', 'DATASET_BATCH')",
                name="ck_recon_approval_policy_entity",
            ),
            sa.CheckConstraint(
                "TRIGGER_MODE IN ('MANUAL_SUBMIT', 'AUTO_ON_CLEAN_OCR')",
                name="ck_recon_approval_policy_trigger",
            ),
            sa.CheckConstraint(
                "MAKER_CHECKER_MODE IN ('NONE', 'NO_SELF_APPROVE', 'STRICT_FOUR_EYES')",
                name="ck_recon_approval_policy_mc",
            ),
            sa.CheckConstraint(
                "REQUIRE_COMMENT_ON_OVERRIDE IN ('Y', 'N')",
                name="ck_recon_approval_policy_comment_yn",
            ),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_recon_approval_policy_active"),
        )
        op.create_index(
            "ix_recon_approval_policy_entity_prio",
            "RECON_APPROVAL_POLICY",
            ["ENTITY_TYPE", "IS_ACTIVE", "PRIORITY"],
        )

    if "RECON_APPROVAL_POLICY_STEP" not in existing:
        op.create_table(
            "RECON_APPROVAL_POLICY_STEP",
            _id_column(),
            sa.Column(
                "POLICY_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_APPROVAL_POLICY.ID", ondelete="CASCADE", name="fk_recon_approval_step_policy"),
                nullable=False,
            ),
            sa.Column("STEP_NO", sa.Integer(), nullable=False),
            sa.Column("STEP_NAME", sa.String(160), nullable=False),
            sa.Column("APPROVER_TYPE", sa.String(20), nullable=False, server_default="ROLE"),
            sa.Column("APPROVER_REFS_JSON", JsonText(), nullable=True),
            sa.Column("APPROVAL_MODE", sa.String(20), nullable=False, server_default="ANY_ONE"),
            sa.Column("QUORUM_COUNT", sa.Integer(), nullable=True),
            sa.Column("SKIP_CONDITION_JSON", JsonText(), nullable=True),
            sa.Column("SEND_BACK_TARGET", sa.String(20), nullable=False, server_default="SUBMITTER"),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("POLICY_ID", "STEP_NO", name="uq_recon_approval_step_policy_no"),
            sa.CheckConstraint("APPROVER_TYPE IN ('ROLE', 'USERS')", name="ck_recon_approval_step_type"),
            sa.CheckConstraint("APPROVAL_MODE IN ('ANY_ONE', 'ALL', 'QUORUM')", name="ck_recon_approval_step_mode"),
            sa.CheckConstraint(
                "SEND_BACK_TARGET IN ('SUBMITTER', 'PREVIOUS_STEP')",
                name="ck_recon_approval_step_sendback",
            ),
        )
        op.create_index("ix_recon_approval_step_policy", "RECON_APPROVAL_POLICY_STEP", ["POLICY_ID", "STEP_NO"])

    if "RECON_APPROVAL_INSTANCE" not in existing:
        op.create_table(
            "RECON_APPROVAL_INSTANCE",
            _id_column(),
            sa.Column("ENTITY_TYPE", sa.String(40), nullable=False),
            sa.Column("ENTITY_ID", sa.BigInteger().with_variant(sa.Integer, "sqlite"), nullable=False),
            sa.Column(
                "POLICY_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_APPROVAL_POLICY.ID", name="fk_recon_approval_inst_policy"),
                nullable=False,
            ),
            sa.Column("POLICY_CODE", sa.String(60), nullable=False),
            sa.Column("POLICY_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("POLICY_SNAPSHOT_JSON", JsonText(), nullable=True),
            sa.Column("ROUND_NO", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("CURRENT_STEP_NO", sa.Integer(), nullable=True),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="IN_PROGRESS"),
            sa.Column("SNAPSHOT_SHA256", sa.String(64), nullable=False),
            sa.Column("SUBMITTED_BY", sa.String(60), nullable=False),
            sa.Column("SUBMITTED_AT", sa.DateTime(), nullable=False),
            sa.Column("COMPLETED_BY", sa.String(60), nullable=True),
            sa.Column("COMPLETED_AT", sa.DateTime(), nullable=True),
            sa.Column("FINAL_NOTE", sa.String(1000), nullable=True),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.CheckConstraint(
                "STATUS IN ('IN_PROGRESS', 'SENT_BACK', 'APPROVED', 'REJECTED', 'CANCELLED')",
                name="ck_recon_approval_inst_status",
            ),
        )
        op.create_index("ix_recon_approval_inst_entity", "RECON_APPROVAL_INSTANCE", ["ENTITY_TYPE", "ENTITY_ID"])
        op.create_index("ix_recon_approval_inst_policy", "RECON_APPROVAL_INSTANCE", ["POLICY_ID"])
        op.create_index("ix_recon_approval_inst_status", "RECON_APPROVAL_INSTANCE", ["STATUS", "SUBMITTED_AT"])

    if "RECON_APPROVAL_STEP_TASK" not in existing:
        op.create_table(
            "RECON_APPROVAL_STEP_TASK",
            _id_column(),
            sa.Column(
                "INSTANCE_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_APPROVAL_INSTANCE.ID", ondelete="CASCADE", name="fk_recon_approval_task_inst"),
                nullable=False,
            ),
            sa.Column("ROUND_NO", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("STEP_NO", sa.Integer(), nullable=False),
            sa.Column("STEP_NAME", sa.String(160), nullable=False),
            sa.Column("ASSIGNED_TYPE", sa.String(20), nullable=False, server_default="ROLE"),
            sa.Column("ASSIGNED_REFS_JSON", JsonText(), nullable=True),
            sa.Column("APPROVAL_MODE", sa.String(20), nullable=False, server_default="ANY_ONE"),
            sa.Column("STATUS", sa.String(20), nullable=False, server_default="WAITING"),
            sa.Column("SKIP_REASON", sa.String(500), nullable=True),
            sa.Column("APPROVALS_JSON", JsonText(), nullable=True),
            sa.Column("ACTED_BY", sa.String(60), nullable=True),
            sa.Column("ACTED_AT", sa.DateTime(), nullable=True),
            sa.Column("COMMENT_TEXT", sa.String(1000), nullable=True),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.CheckConstraint(
                "STATUS IN ('WAITING', 'PENDING', 'APPROVED', 'SKIPPED', 'SENT_BACK', 'REJECTED', 'CANCELLED')",
                name="ck_recon_approval_task_status",
            ),
        )
        op.create_index(
            "ix_recon_approval_task_inst_round",
            "RECON_APPROVAL_STEP_TASK",
            ["INSTANCE_ID", "ROUND_NO", "STEP_NO"],
        )
        op.create_index("ix_recon_approval_task_status", "RECON_APPROVAL_STEP_TASK", ["STATUS"])

    if "RECON_OCR_DOC" in existing:
        ocr_cols = {c["name"] for c in insp.get_columns("RECON_OCR_DOC")}
        if "APPROVAL_INSTANCE_ID" not in ocr_cols or "APPROVAL_STATE" not in ocr_cols:
            with op.batch_alter_table("RECON_OCR_DOC") as batch_op:
                if "APPROVAL_INSTANCE_ID" not in ocr_cols:
                    batch_op.add_column(
                        sa.Column(
                            "APPROVAL_INSTANCE_ID",
                            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                            nullable=True,
                        )
                    )
                    batch_op.create_foreign_key(
                        "fk_recon_ocr_doc_approval_inst",
                        "RECON_APPROVAL_INSTANCE",
                        ["APPROVAL_INSTANCE_ID"],
                        ["ID"],
                    )
                if "APPROVAL_STATE" not in ocr_cols:
                    batch_op.add_column(
                        sa.Column(
                            "APPROVAL_STATE",
                            sa.String(20),
                            nullable=False,
                            server_default="NONE",
                        )
                    )
                    batch_op.create_check_constraint(
                        "ck_recon_ocr_doc_approval_state",
                        "APPROVAL_STATE IN ('NONE', 'IN_PROGRESS', 'SENT_BACK', 'APPROVED', 'REJECTED')",
                    )
                    batch_op.create_index("ix_recon_ocr_doc_approval_state", ["APPROVAL_STATE"])

    # Seed sẵn 1 quy trình mẫu ở trạng thái Nháp (IS_ACTIVE='N') cho INVOICE (2 cấp)
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    policy_exists = bind.execute(
        sa.text("SELECT ID FROM RECON_APPROVAL_POLICY WHERE CODE = :code"),
        {"code": "WF_OCR_INVOICE_2STEP"},
    ).first()
    if policy_exists is None:
        bind.execute(
            sa.text(
                "INSERT INTO RECON_APPROVAL_POLICY ("
                "CODE, NAME, DESCRIPTION, ENTITY_TYPE, SCOPE_FILTER_JSON, TRIGGER_MODE, "
                "CONDITION_RULES_JSON, PRIORITY, MAKER_CHECKER_MODE, REQUIRE_COMMENT_ON_OVERRIDE, "
                "POST_ACTION_JSON, POLICY_VERSION, IS_ACTIVE, CREATED_BY, CREATED_AT, UPDATED_BY, UPDATED_AT, ROW_VERSION"
                ") VALUES ("
                ":code, :name, :desc, 'OCR_DOC', :scope, 'MANUAL_SUBMIT', "
                ":cond, 10, 'NO_SELF_APPROVE', 'Y', :post_action, 1, 'N', 'system', :now, 'system', :now, 1"
                ")"
            ),
            {
                "code": "WF_OCR_INVOICE_2STEP",
                "name": "Quy trình duyệt Hóa đơn 2 cấp (Mẫu tham khảo)",
                "desc": "Cấp 1 Kiểm soát chứng từ; Cấp 2 Kế toán trưởng tự chạy với hóa đơn >= 50.000.000 hoặc có cảnh báo hậu kiểm.",
                "scope": json.dumps({"doc_type_codes": ["INVOICE"], "source_channels": []}, ensure_ascii=False),
                "cond": json.dumps({"logic": "ALL", "rules": []}, ensure_ascii=False),
                "post_action": json.dumps({"emit_webhook": True, "auto_push_dataset": False}, ensure_ascii=False),
                "now": now,
            },
        )
        row = bind.execute(
            sa.text("SELECT ID FROM RECON_APPROVAL_POLICY WHERE CODE = :code"),
            {"code": "WF_OCR_INVOICE_2STEP"},
        ).first()
        policy_id = int(row[0]) if row else None

        if policy_id:
            bind.execute(
                sa.text(
                    "INSERT INTO RECON_APPROVAL_POLICY_STEP ("
                    "POLICY_ID, STEP_NO, STEP_NAME, APPROVER_TYPE, APPROVER_REFS_JSON, "
                    "APPROVAL_MODE, QUORUM_COUNT, SKIP_CONDITION_JSON, SEND_BACK_TARGET, CREATED_AT, UPDATED_AT"
                    ") VALUES ("
                    ":pid, 1, :s1_name, 'ROLE', :s1_refs, 'ANY_ONE', NULL, NULL, 'SUBMITTER', :now, :now"
                    ")"
                ),
                {
                    "pid": int(policy_id),
                    "s1_name": "Kiểm soát chứng từ",
                    "s1_refs": json.dumps(["TEMPLATE_OWNER"], ensure_ascii=False),
                    "now": now,
                },
            )
            bind.execute(
                sa.text(
                    "INSERT INTO RECON_APPROVAL_POLICY_STEP ("
                    "POLICY_ID, STEP_NO, STEP_NAME, APPROVER_TYPE, APPROVER_REFS_JSON, "
                    "APPROVAL_MODE, QUORUM_COUNT, SKIP_CONDITION_JSON, SEND_BACK_TARGET, CREATED_AT, UPDATED_AT"
                    ") VALUES ("
                    ":pid, 2, :s2_name, 'ROLE', :s2_refs, 'ANY_ONE', NULL, :s2_skip, 'PREVIOUS_STEP', :now, :now"
                    ")"
                ),
                {
                    "pid": int(policy_id),
                    "s2_name": "Kế toán trưởng phê duyệt",
                    "s2_refs": json.dumps(["ADMIN"], ensure_ascii=False),
                    "s2_skip": json.dumps(
                        {
                            "logic": "ALL",
                            "rules": [
                                {"field": "total_amount", "op": "LT", "value": "50000000"},
                                {"field": "has_validation_warning", "op": "EQ", "value": False},
                            ],
                        },
                        ensure_ascii=False,
                    ),
                    "now": now,
                },
            )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "RECON_OCR_DOC" in existing:
        ocr_cols = {c["name"] for c in insp.get_columns("RECON_OCR_DOC")}
        ocr_fks = {fk["name"] for fk in insp.get_foreign_keys("RECON_OCR_DOC") if fk.get("name")}
        ocr_idxs = {ix["name"] for ix in insp.get_indexes("RECON_OCR_DOC") if ix.get("name")}
        ocr_cks = {ck["name"] for ck in insp.get_check_constraints("RECON_OCR_DOC") if ck.get("name")}
        if "APPROVAL_INSTANCE_ID" in ocr_cols or "APPROVAL_STATE" in ocr_cols:
            with op.batch_alter_table("RECON_OCR_DOC") as batch_op:
                if "ix_recon_ocr_doc_approval_state" in ocr_idxs:
                    batch_op.drop_index("ix_recon_ocr_doc_approval_state")
                for ck_name in list(ocr_cks):
                    if "approval_state" in ck_name.lower():
                        logical_name = ck_name
                        prefix = "ck_RECON_OCR_DOC_"
                        if logical_name.startswith(prefix):
                            logical_name = logical_name[len(prefix):]
                        batch_op.drop_constraint(logical_name, type_="check")
                if "fk_recon_ocr_doc_approval_inst" in ocr_fks:
                    batch_op.drop_constraint("fk_recon_ocr_doc_approval_inst", type_="foreignkey")
                if "APPROVAL_STATE" in ocr_cols:
                    batch_op.drop_column("APPROVAL_STATE")
                if "APPROVAL_INSTANCE_ID" in ocr_cols:
                    batch_op.drop_column("APPROVAL_INSTANCE_ID")

    for tbl in (
        "RECON_APPROVAL_STEP_TASK",
        "RECON_APPROVAL_INSTANCE",
        "RECON_APPROVAL_POLICY_STEP",
        "RECON_APPROVAL_POLICY",
    ):
        if tbl in existing:
            op.drop_table(tbl)
