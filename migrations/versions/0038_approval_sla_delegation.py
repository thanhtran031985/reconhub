"""approval_sla_delegation

Revision ID: 0038_approval_sla_delegation
Revises: 0037_approval_workflow_core
Create Date: 2026-12-10

Task 133: Hệ thống Quy trình phê duyệt nhiều cấp GĐ2 — SLA, Escalation,
Ủy quyền (RECON_APPROVAL_DELEGATION), Duyệt hàng loạt và tích hợp RECON_ISSUE.
Tương thích SQLite batch mode và Oracle (DB-002).
"""

from __future__ import annotations

from typing import Any, Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0038_approval_sla_delegation"
down_revision: Union[str, None] = "0037_approval_workflow_core"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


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

    # 1. Bảng mới RECON_APPROVAL_DELEGATION
    if "RECON_APPROVAL_DELEGATION" not in existing:
        op.create_table(
            "RECON_APPROVAL_DELEGATION",
            _id_column(),
            sa.Column(
                "FROM_USER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_app_del_from_user"),
                nullable=False,
            ),
            sa.Column(
                "TO_USER_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_USER.ID", name="fk_app_del_to_user"),
                nullable=False,
            ),
            sa.Column("ENTITY_TYPE", sa.String(40), nullable=False, server_default="*"),
            sa.Column(
                "POLICY_ID",
                sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                sa.ForeignKey("RECON_APPROVAL_POLICY.ID", name="fk_app_del_policy", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("VALID_FROM", sa.DateTime(), nullable=False),
            sa.Column("VALID_TO", sa.DateTime(), nullable=False),
            sa.Column("REASON", sa.String(500), nullable=True),
            sa.Column("IS_ACTIVE", sa.String(1), nullable=False, server_default="Y"),
            sa.Column("CREATED_BY", sa.String(60), nullable=False),
            sa.Column("CREATED_AT", sa.DateTime(), nullable=False),
            sa.Column("UPDATED_BY", sa.String(60), nullable=True),
            sa.Column("UPDATED_AT", sa.DateTime(), nullable=True),
            sa.Column("ROW_VERSION", sa.Integer(), nullable=False, server_default="1"),
            sa.CheckConstraint("IS_ACTIVE IN ('Y', 'N')", name="ck_app_del_active"),
        )
        op.create_index(
            "ix_app_del_from_active",
            "RECON_APPROVAL_DELEGATION",
            ["FROM_USER_ID", "IS_ACTIVE", "VALID_FROM", "VALID_TO"],
        )
        op.create_index(
            "ix_app_del_to_active",
            "RECON_APPROVAL_DELEGATION",
            ["TO_USER_ID", "IS_ACTIVE"],
        )

    # 2. Cột SLA, Bulk & Escalation trên RECON_APPROVAL_POLICY_STEP
    if "RECON_APPROVAL_POLICY_STEP" in existing:
        step_cols = {c["name"] for c in insp.get_columns("RECON_APPROVAL_POLICY_STEP")}
        step_new = {
            "ALLOW_BULK",
            "SLA_HOURS",
            "SLA_CALENDAR_MODE",
            "REMIND_BEFORE_MINUTES",
            "NOTIFY_CHANNELS_JSON",
            "ESCALATION_ACTION",
            "ESCALATE_TO_TYPE",
            "ESCALATE_TO_REFS_JSON",
        }
        if not step_new.issubset(step_cols):
            with op.batch_alter_table("RECON_APPROVAL_POLICY_STEP") as batch_op:
                if "ALLOW_BULK" not in step_cols:
                    batch_op.add_column(
                        sa.Column("ALLOW_BULK", sa.String(1), nullable=False, server_default="N")
                    )
                    batch_op.create_check_constraint("ck_app_step_bulk", "ALLOW_BULK IN ('Y', 'N')")
                if "SLA_HOURS" not in step_cols:
                    batch_op.add_column(sa.Column("SLA_HOURS", sa.Integer(), nullable=True))
                if "SLA_CALENDAR_MODE" not in step_cols:
                    batch_op.add_column(
                        sa.Column(
                            "SLA_CALENDAR_MODE",
                            sa.String(20),
                            nullable=False,
                            server_default="WALL_CLOCK",
                        )
                    )
                    batch_op.create_check_constraint(
                        "ck_app_step_sla_cal",
                        "SLA_CALENDAR_MODE IN ('WALL_CLOCK', 'BUSINESS_HOURS')",
                    )
                if "REMIND_BEFORE_MINUTES" not in step_cols:
                    batch_op.add_column(sa.Column("REMIND_BEFORE_MINUTES", sa.Integer(), nullable=True))
                if "NOTIFY_CHANNELS_JSON" not in step_cols:
                    batch_op.add_column(sa.Column("NOTIFY_CHANNELS_JSON", sa.Text(), nullable=True))
                if "ESCALATION_ACTION" not in step_cols:
                    batch_op.add_column(
                        sa.Column(
                            "ESCALATION_ACTION",
                            sa.String(30),
                            nullable=False,
                            server_default="NONE",
                        )
                    )
                    batch_op.create_check_constraint(
                        "ck_app_step_esc_act",
                        "ESCALATION_ACTION IN ('NONE', 'WARN_ONLY', 'ESCALATE_TO', 'AUTO_SKIP_IF_CLEAN')",
                    )
                if "ESCALATE_TO_TYPE" not in step_cols:
                    batch_op.add_column(sa.Column("ESCALATE_TO_TYPE", sa.String(20), nullable=True))
                if "ESCALATE_TO_REFS_JSON" not in step_cols:
                    batch_op.add_column(sa.Column("ESCALATE_TO_REFS_JSON", sa.Text(), nullable=True))

    # 3. Cột SLA, Escalation, Bulk & Delegation trên RECON_APPROVAL_STEP_TASK
    if "RECON_APPROVAL_STEP_TASK" in existing:
        task_cols = {c["name"] for c in insp.get_columns("RECON_APPROVAL_STEP_TASK")}
        task_idxs = {ix["name"] for ix in insp.get_indexes("RECON_APPROVAL_STEP_TASK") if ix.get("name")}
        task_new = {
            "QUORUM_REQUIRED",
            "ALLOW_BULK",
            "DUE_AT",
            "REMINDED_AT",
            "ESCALATED_AT",
            "ESCALATED_TO_JSON",
            "DELEGATED_FROM_USER_ID",
        }
        if not task_new.issubset(task_cols) or "ix_app_task_status_due" not in task_idxs:
            with op.batch_alter_table("RECON_APPROVAL_STEP_TASK") as batch_op:
                if "QUORUM_REQUIRED" not in task_cols:
                    batch_op.add_column(sa.Column("QUORUM_REQUIRED", sa.Integer(), nullable=True))
                if "ALLOW_BULK" not in task_cols:
                    batch_op.add_column(
                        sa.Column("ALLOW_BULK", sa.String(1), nullable=False, server_default="N")
                    )
                if "DUE_AT" not in task_cols:
                    batch_op.add_column(sa.Column("DUE_AT", sa.DateTime(), nullable=True))
                if "REMINDED_AT" not in task_cols:
                    batch_op.add_column(sa.Column("REMINDED_AT", sa.DateTime(), nullable=True))
                if "ESCALATED_AT" not in task_cols:
                    batch_op.add_column(sa.Column("ESCALATED_AT", sa.DateTime(), nullable=True))
                if "ESCALATED_TO_JSON" not in task_cols:
                    batch_op.add_column(sa.Column("ESCALATED_TO_JSON", sa.Text(), nullable=True))
                if "DELEGATED_FROM_USER_ID" not in task_cols:
                    batch_op.add_column(
                        sa.Column(
                            "DELEGATED_FROM_USER_ID",
                            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                            nullable=True,
                        )
                    )
                    batch_op.create_foreign_key(
                        "fk_app_task_del_from",
                        "RECON_USER",
                        ["DELEGATED_FROM_USER_ID"],
                        ["ID"],
                    )
                if "ix_app_task_status_due" not in task_idxs:
                    batch_op.create_index("ix_app_task_status_due", ["STATUS", "DUE_AT"])

    # 4. Cột trạng thái phê duyệt trên RECON_ISSUE
    if "RECON_ISSUE" in existing:
        issue_cols = {c["name"] for c in insp.get_columns("RECON_ISSUE")}
        issue_idxs = {ix["name"] for ix in insp.get_indexes("RECON_ISSUE") if ix.get("name")}
        if "APPROVAL_INSTANCE_ID" not in issue_cols or "APPROVAL_STATE" not in issue_cols:
            with op.batch_alter_table("RECON_ISSUE") as batch_op:
                if "APPROVAL_INSTANCE_ID" not in issue_cols:
                    batch_op.add_column(
                        sa.Column(
                            "APPROVAL_INSTANCE_ID",
                            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
                            nullable=True,
                        )
                    )
                    batch_op.create_foreign_key(
                        "fk_recon_issue_app_inst",
                        "RECON_APPROVAL_INSTANCE",
                        ["APPROVAL_INSTANCE_ID"],
                        ["ID"],
                        ondelete="SET NULL",
                    )
                if "APPROVAL_STATE" not in issue_cols:
                    batch_op.add_column(
                        sa.Column(
                            "APPROVAL_STATE",
                            sa.String(20),
                            nullable=False,
                            server_default="NONE",
                        )
                    )
                    batch_op.create_check_constraint(
                        "ck_recon_issue_app_state",
                        "APPROVAL_STATE IN ('NONE', 'IN_PROGRESS', 'SENT_BACK', 'APPROVED', 'REJECTED')",
                    )
                if "ix_recon_issue_app_state" not in issue_idxs:
                    batch_op.create_index("ix_recon_issue_app_state", ["APPROVAL_STATE"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    # 1. Gỡ cột trên RECON_ISSUE
    if "RECON_ISSUE" in existing:
        issue_cols = {c["name"] for c in insp.get_columns("RECON_ISSUE")}
        issue_fks = list(insp.get_foreign_keys("RECON_ISSUE"))
        issue_idxs = {ix["name"] for ix in insp.get_indexes("RECON_ISSUE") if ix.get("name")}
        issue_cks = {ck["name"] for ck in insp.get_check_constraints("RECON_ISSUE") if ck.get("name")}
        if "APPROVAL_INSTANCE_ID" in issue_cols or "APPROVAL_STATE" in issue_cols:
            with op.batch_alter_table("RECON_ISSUE") as batch_op:
                if "ix_recon_issue_app_state" in issue_idxs:
                    batch_op.drop_index("ix_recon_issue_app_state")
                _drop_matching_check_constraints(batch_op, "RECON_ISSUE", issue_cks, ("app_state",))
                _drop_matching_fk(batch_op, issue_fks, "fk_recon_issue_app_inst")
                if "APPROVAL_STATE" in issue_cols:
                    batch_op.drop_column("APPROVAL_STATE")
                if "APPROVAL_INSTANCE_ID" in issue_cols:
                    batch_op.drop_column("APPROVAL_INSTANCE_ID")

    # 2. Gỡ cột trên RECON_APPROVAL_STEP_TASK
    if "RECON_APPROVAL_STEP_TASK" in existing:
        task_cols = {c["name"] for c in insp.get_columns("RECON_APPROVAL_STEP_TASK")}
        task_fks = list(insp.get_foreign_keys("RECON_APPROVAL_STEP_TASK"))
        task_idxs = {ix["name"] for ix in insp.get_indexes("RECON_APPROVAL_STEP_TASK") if ix.get("name")}
        task_drop_cols = (
            "DELEGATED_FROM_USER_ID",
            "ESCALATED_TO_JSON",
            "ESCALATED_AT",
            "REMINDED_AT",
            "DUE_AT",
            "ALLOW_BULK",
            "QUORUM_REQUIRED",
        )
        if any(c in task_cols for c in task_drop_cols) or "ix_app_task_status_due" in task_idxs:
            with op.batch_alter_table("RECON_APPROVAL_STEP_TASK") as batch_op:
                if "ix_app_task_status_due" in task_idxs:
                    batch_op.drop_index("ix_app_task_status_due")
                _drop_matching_fk(batch_op, task_fks, "fk_app_task_del_from")
                for col_name in task_drop_cols:
                    if col_name in task_cols:
                        batch_op.drop_column(col_name)

    # 3. Gỡ cột trên RECON_APPROVAL_POLICY_STEP
    if "RECON_APPROVAL_POLICY_STEP" in existing:
        step_cols = {c["name"] for c in insp.get_columns("RECON_APPROVAL_POLICY_STEP")}
        step_cks = {ck["name"] for ck in insp.get_check_constraints("RECON_APPROVAL_POLICY_STEP") if ck.get("name")}
        step_drop_cols = (
            "ESCALATE_TO_REFS_JSON",
            "ESCALATE_TO_TYPE",
            "ESCALATION_ACTION",
            "NOTIFY_CHANNELS_JSON",
            "REMIND_BEFORE_MINUTES",
            "SLA_CALENDAR_MODE",
            "SLA_HOURS",
            "ALLOW_BULK",
        )
        if any(c in step_cols for c in step_drop_cols):
            with op.batch_alter_table("RECON_APPROVAL_POLICY_STEP") as batch_op:
                _drop_matching_check_constraints(
                    batch_op,
                    "RECON_APPROVAL_POLICY_STEP",
                    step_cks,
                    ("step_bulk", "step_sla_cal", "step_esc_act"),
                )
                for col_name in step_drop_cols:
                    if col_name in step_cols:
                        batch_op.drop_column(col_name)

    # 4. Xóa bảng RECON_APPROVAL_DELEGATION
    if "RECON_APPROVAL_DELEGATION" in existing:
        op.drop_table("RECON_APPROVAL_DELEGATION")
