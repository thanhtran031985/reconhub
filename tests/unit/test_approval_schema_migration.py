"""Unit tests Bước 1 — Schema DB RECON_APPROVAL_*, Migration 0037–0038 và DTOs."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.dialects import oracle, sqlite
from sqlalchemy.schema import CreateTable

from app.db.metadata import (
    recon_approval_delegation,
    recon_approval_instance,
    recon_approval_policy,
    recon_approval_policy_step,
    recon_approval_step_task,
    recon_issue,
    recon_ocr_doc,
)
from app.schemas.approval import (
    ISSUE_SYSTEM_RULE_FIELDS,
    VALID_DELEGATION_ENTITY_TYPES,
    VALID_ESCALATION_ACTIONS,
    VALID_NOTIFY_CHANNELS,
    VALID_SLA_CALENDAR_MODES,
    ApprovalActionDTO,
    ApprovalAdminReassignDTO,
    ApprovalBulkApproveDTO,
    ApprovalDelegationSaveDTO,
    ApprovalDryRunRequestDTO,
    ApprovalPolicySaveDTO,
    ApprovalPolicyStepDTO,
    ApprovalStepDTO,
    ConditionGroupDTO,
    ConditionLeafDTO,
)
from app.schemas.errors import ErrorCode
from app.services.schema_drift import check_live_drift


def test_approval_tables_compile_sqlite_and_oracle() -> None:
    tables = [
        recon_approval_policy,
        recon_approval_policy_step,
        recon_approval_instance,
        recon_approval_step_task,
        recon_approval_delegation,
        recon_ocr_doc,
        recon_issue,
    ]
    for tbl in tables:
        ddl_sqlite = str(CreateTable(tbl).compile(dialect=sqlite.dialect()))
        ddl_oracle = str(CreateTable(tbl).compile(dialect=oracle.dialect()))
        assert tbl.name in ddl_sqlite
        assert tbl.name in ddl_oracle

    ocr_cols = {c.name for c in recon_ocr_doc.columns}
    assert "APPROVAL_INSTANCE_ID" in ocr_cols
    assert "APPROVAL_STATE" in ocr_cols

    issue_cols = {c.name for c in recon_issue.columns}
    assert {"APPROVAL_INSTANCE_ID", "APPROVAL_STATE"}.issubset(issue_cols)

    step_cols = {c.name for c in recon_approval_policy_step.columns}
    assert {
        "ALLOW_BULK",
        "SLA_HOURS",
        "SLA_CALENDAR_MODE",
        "REMIND_BEFORE_MINUTES",
        "NOTIFY_CHANNELS_JSON",
        "ESCALATION_ACTION",
        "ESCALATE_TO_TYPE",
        "ESCALATE_TO_REFS_JSON",
    }.issubset(step_cols)

    task_cols = {c.name for c in recon_approval_step_task.columns}
    assert {
        "QUORUM_REQUIRED",
        "ALLOW_BULK",
        "DUE_AT",
        "REMINDED_AT",
        "ESCALATED_AT",
        "ESCALATED_TO_JSON",
        "DELEGATED_FROM_USER_ID",
    }.issubset(task_cols)

    del_cols = {c.name for c in recon_approval_delegation.columns}
    assert {
        "ID",
        "FROM_USER_ID",
        "TO_USER_ID",
        "ENTITY_TYPE",
        "POLICY_ID",
        "VALID_FROM",
        "VALID_TO",
        "REASON",
        "IS_ACTIVE",
        "CREATED_BY",
        "CREATED_AT",
        "UPDATED_BY",
        "UPDATED_AT",
        "ROW_VERSION",
    }.issubset(del_cols)


def test_approval_error_codes_present() -> None:
    required = [
        "APPROVAL_POLICY_NOT_FOUND",
        "APPROVAL_POLICY_DUPLICATE",
        "APPROVAL_POLICY_INVALID",
        "APPROVAL_POLICY_IN_USE",
        "APPROVAL_INSTANCE_NOT_FOUND",
        "APPROVAL_DOC_LOCKED",
        "APPROVAL_INVALID_STATE",
        "APPROVAL_NOT_ASSIGNED",
        "APPROVAL_MAKER_CHECKER_VIOLATION",
        "APPROVAL_COMMENT_REQUIRED",
        "APPROVAL_SNAPSHOT_MISMATCH",
        "APPROVAL_DELEGATION_NOT_FOUND",
        "APPROVAL_DELEGATION_CONFLICT",
        "APPROVAL_BULK_NOT_ALLOWED",
        "APPROVAL_SLA_CONFIG_INVALID",
    ]
    for name in required:
        assert hasattr(ErrorCode, name), f"Thiếu ErrorCode.{name}"


def test_approval_phase2_constants_and_issue_fields() -> None:
    assert VALID_SLA_CALENDAR_MODES == ("WALL_CLOCK", "BUSINESS_HOURS")
    assert VALID_ESCALATION_ACTIONS == ("NONE", "WARN_ONLY", "ESCALATE_TO", "AUTO_SKIP_IF_CLEAN")
    assert VALID_NOTIFY_CHANNELS == ("IN_APP", "EMAIL", "CHAT")
    assert VALID_DELEGATION_ENTITY_TYPES == ("*", "OCR_DOC", "ISSUE")
    assert ApprovalStepDTO is ApprovalPolicyStepDTO

    keys = [f["key"] for f in ISSUE_SYSTEM_RULE_FIELDS]
    assert keys == [
        "status",
        "reason_code",
        "template_code",
        "profile_code",
        "abs_diff_amount",
        "diff_amount",
        "has_assignee",
        "note_length",
    ]
    for field in ISSUE_SYSTEM_RULE_FIELDS:
        label = str(field["label"])
        assert label.strip()
        assert "VD:" not in label
        assert "!" not in label


def test_approval_dtos_validation() -> None:
    dto = ApprovalPolicySaveDTO(
        code="wf_invoice_2step",
        name="Quy trình duyệt hóa đơn 2 cấp",
        entity_type="OCR_DOC",
        priority=10,
        trigger_mode="MANUAL_SUBMIT",
        maker_checker_mode="STRICT_FOUR_EYES",
        condition_rules=ConditionGroupDTO(
            logic="ALL",
            rules=[ConditionLeafDTO(field="total_amount", op="GTE", value="10000000")],
        ),
        steps=[
            ApprovalPolicyStepDTO(
                step_no=1,
                step_name="Kiểm soát chứng từ",
                approver_type="ROLE",
                approver_refs=["TEMPLATE_OWNER"],
                approval_mode="ANY_ONE",
                send_back_target="SUBMITTER",
            ),
            ApprovalPolicyStepDTO(
                step_no=2,
                step_name="Kế toán trưởng",
                approver_type="USERS",
                approver_refs=["admin"],
                approval_mode="ALL",
                send_back_target="PREVIOUS_STEP",
                skip_condition=ConditionGroupDTO(
                    logic="ALL",
                    rules=[ConditionLeafDTO(field="total_amount", op="LT", value="50000000")],
                ),
            ),
        ],
    )
    assert dto.code == "WF_INVOICE_2STEP"
    assert len(dto.steps) == 2

    # Phải chặn bước trùng step_no
    with pytest.raises(ValidationError):
        ApprovalPolicySaveDTO(
            code="WF_DUP_STEP",
            name="Trùng bước",
            steps=[
                ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", approver_type="ROLE", approver_refs=["ADMIN"]),
                ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1B", approver_type="ROLE", approver_refs=["ADMIN"]),
            ],
        )

    # Phải chặn toán tử không nằm trong whitelist
    with pytest.raises(ValidationError):
        ConditionLeafDTO(field="total_amount", op="EVAL", value="1")  # type: ignore[arg-type]

    # Action DTO + DryRun DTO hợp lệ
    act = ApprovalActionDTO(action="SEND_BACK", comment="Sai mã số thuế")
    assert act.action == "SEND_BACK"
    dr = ApprovalDryRunRequestDTO(doc_id=None, sample_payload={"total_amount": "65000000"})
    assert dr.sample_payload["total_amount"] == "65000000"


def test_approval_phase2_dtos_validation() -> None:
    # Step DTO với cấu hình SLA + Escalate hợp lệ
    step = ApprovalPolicyStepDTO(
        step_no=1,
        step_name="Kiểm soát chứng từ",
        approver_type="ROLE",
        approver_refs=["TEMPLATE_OWNER"],
        allow_bulk=True,
        sla_hours=8,
        sla_calendar_mode="BUSINESS_HOURS",
        remind_before_minutes=60,
        notify_channels=["in_app", "EMAIL", "IN_APP"],
        escalation_action="ESCALATE_TO",
        escalate_to_type="ROLE",
        escalate_to_refs=["ADMIN"],
    )
    assert step.allow_bulk is True
    assert step.notify_channels == ["IN_APP", "EMAIL"]
    assert step.escalate_to_refs == ["ADMIN"]

    # SLA vượt trần 720h hoặc < 1h
    with pytest.raises(ValidationError):
        ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", sla_hours=0)
    with pytest.raises(ValidationError):
        ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", sla_hours=721)

    # Nhắc trước hạn < 5 phút hoặc >= sla_hours * 60
    with pytest.raises(ValidationError):
        ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", sla_hours=2, remind_before_minutes=4)
    with pytest.raises(ValidationError):
        ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", sla_hours=2, remind_before_minutes=120)

    # Kênh thông báo ngoài whitelist
    with pytest.raises(ValidationError):
        ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", notify_channels=["SMS"])

    # ESCALATE_TO thiếu loại hoặc danh sách người nhận
    with pytest.raises(ValidationError):
        ApprovalPolicyStepDTO(step_no=1, step_name="Cấp 1", escalation_action="ESCALATE_TO")
    with pytest.raises(ValidationError):
        ApprovalPolicyStepDTO(
            step_no=1,
            step_name="Cấp 1",
            escalation_action="ESCALATE_TO",
            escalate_to_type="USERS",
            escalate_to_refs=[],
        )

    # ApprovalDelegationSaveDTO hợp lệ và lỗi biên
    dlg = ApprovalDelegationSaveDTO(
        from_user_id=1,
        to_user_id=2,
        entity_type="ocr_doc",
        valid_from="2026-12-10T08:00:00",
        valid_to="2026-12-15T17:30:00",
        reason="  Nghỉ phép năm  ",
    )
    assert dlg.entity_type == "OCR_DOC"
    assert dlg.reason == "Nghỉ phép năm"

    with pytest.raises(ValidationError):
        ApprovalDelegationSaveDTO(
            to_user_id=2,
            entity_type="INVALID",
            valid_from="2026-12-10T08:00:00",
            valid_to="2026-12-15T17:30:00",
        )
    with pytest.raises(ValidationError):
        ApprovalDelegationSaveDTO(
            to_user_id=2,
            entity_type="*",
            valid_from="2026-12-15T17:30:00",
            valid_to="2026-12-10T08:00:00",
        )

    # ApprovalBulkApproveDTO
    bulk = ApprovalBulkApproveDTO(entity_type="issue", entity_ids=[10, 11, 10], comment="  Duyệt nhanh  ")
    assert bulk.entity_type == "ISSUE"
    assert bulk.entity_ids == [10, 11]
    assert bulk.comment == "Duyệt nhanh"

    with pytest.raises(ValidationError):
        ApprovalBulkApproveDTO(entity_type="OCR_DOC", entity_ids=[])
    with pytest.raises(ValidationError):
        ApprovalBulkApproveDTO(entity_type="OCR_DOC", entity_ids=list(range(1, 202)))

    # ApprovalAdminReassignDTO
    reassign = ApprovalAdminReassignDTO(
        instance_id=5,
        step_no=2,
        target_type="USERS",
        target_refs=["admin", "  admin  "],
        reason="  Người duyệt nghỉ đột xuất  ",
    )
    assert reassign.target_refs == ["admin"]
    assert reassign.reason == "Người duyệt nghỉ đột xuất"

    with pytest.raises(ValidationError):
        ApprovalAdminReassignDTO(
            instance_id=5,
            step_no=2,
            target_type="ROLE",
            target_refs=["ADMIN"],
            reason="  ab  ",
        )


def test_alembic_0037_upgrade_and_downgrade(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "approval_mig.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)

    command.upgrade(cfg, "head")
    eng = create_engine(url)
    insp = inspect(eng)
    tables = set(insp.get_table_names())
    assert {
        "RECON_APPROVAL_POLICY",
        "RECON_APPROVAL_POLICY_STEP",
        "RECON_APPROVAL_INSTANCE",
        "RECON_APPROVAL_STEP_TASK",
    }.issubset(tables)

    ocr_cols = {c["name"] for c in insp.get_columns("RECON_OCR_DOC")}
    assert "APPROVAL_INSTANCE_ID" in ocr_cols
    assert "APPROVAL_STATE" in ocr_cols

    # Kiểm tra seed mẫu nháp IS_ACTIVE='N' cho INVOICE
    with eng.connect() as conn:
        row = conn.execute(
            text("SELECT CODE, IS_ACTIVE, ENTITY_TYPE FROM RECON_APPROVAL_POLICY WHERE CODE = 'WF_OCR_INVOICE_2STEP'")
        ).mappings().first()
        assert row is not None
        assert row["IS_ACTIVE"] == "N"
        assert row["ENTITY_TYPE"] == "OCR_DOC"
        step_cnt = conn.execute(
            text(
                "SELECT COUNT(*) FROM RECON_APPROVAL_POLICY_STEP s "
                "JOIN RECON_APPROVAL_POLICY p ON p.ID = s.POLICY_ID "
                "WHERE p.CODE = 'WF_OCR_INVOICE_2STEP'"
            )
        ).scalar_one()
        assert int(step_cnt) == 2

    # Downgrade về 0036 phải gỡ sạch 4 bảng và 2 cột
    command.downgrade(cfg, "0036_internal_chat_core")
    insp_after = inspect(eng)
    tables_after = set(insp_after.get_table_names())
    assert "RECON_APPROVAL_POLICY" not in tables_after
    assert "RECON_APPROVAL_STEP_TASK" not in tables_after
    assert "RECON_APPROVAL_DELEGATION" not in tables_after
    ocr_cols_after = {c["name"] for c in insp_after.get_columns("RECON_OCR_DOC")}
    assert "APPROVAL_INSTANCE_ID" not in ocr_cols_after
    assert "APPROVAL_STATE" not in ocr_cols_after
    eng.dispose()


def test_alembic_0038_upgrade_downgrade_upgrade_and_zero_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "approval_0038_mig.db"
    url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", url)

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", url)

    # 1. Upgrade lên head (0038)
    command.upgrade(cfg, "head")
    eng = create_engine(url)
    try:
        insp = inspect(eng)
        assert "RECON_APPROVAL_DELEGATION" in set(insp.get_table_names())

        step_cols = {c["name"] for c in insp.get_columns("RECON_APPROVAL_POLICY_STEP")}
        assert {
            "ALLOW_BULK",
            "SLA_HOURS",
            "SLA_CALENDAR_MODE",
            "REMIND_BEFORE_MINUTES",
            "NOTIFY_CHANNELS_JSON",
            "ESCALATION_ACTION",
            "ESCALATE_TO_TYPE",
            "ESCALATE_TO_REFS_JSON",
        }.issubset(step_cols)

        task_cols = {c["name"] for c in insp.get_columns("RECON_APPROVAL_STEP_TASK")}
        assert {
            "QUORUM_REQUIRED",
            "ALLOW_BULK",
            "DUE_AT",
            "REMINDED_AT",
            "ESCALATED_AT",
            "ESCALATED_TO_JSON",
            "DELEGATED_FROM_USER_ID",
        }.issubset(task_cols)
        task_idxs = {ix["name"] for ix in insp.get_indexes("RECON_APPROVAL_STEP_TASK")}
        assert "ix_app_task_status_due" in task_idxs

        issue_cols = {c["name"] for c in insp.get_columns("RECON_ISSUE")}
        assert {"APPROVAL_INSTANCE_ID", "APPROVAL_STATE"}.issubset(issue_cols)
        issue_idxs = {ix["name"] for ix in insp.get_indexes("RECON_ISSUE")}
        assert "ix_recon_issue_app_state" in issue_idxs

        # Kiểm tra không có drift trên các bảng liên quan phê duyệt & issue giữa migration 0038 và metadata.py
        checked_tables = {
            "RECON_APPROVAL_POLICY",
            "RECON_APPROVAL_POLICY_STEP",
            "RECON_APPROVAL_INSTANCE",
            "RECON_APPROVAL_STEP_TASK",
            "RECON_APPROVAL_DELEGATION",
            "RECON_ISSUE",
            "RECON_OCR_DOC",
        }
        drift = check_live_drift(eng)
        relevant_drifts = [d for d in drift["drifts"] if d["table"] in checked_tables]
        assert relevant_drifts == [], f"Drift sau migration 0038: {relevant_drifts}"

        # 2. Downgrade về 0037 phải gỡ sạch bảng & cột mới
        command.downgrade(cfg, "0037_approval_workflow_core")
        insp_down = inspect(eng)
        assert "RECON_APPROVAL_DELEGATION" not in set(insp_down.get_table_names())
        step_cols_down = {c["name"] for c in insp_down.get_columns("RECON_APPROVAL_POLICY_STEP")}
        assert "ALLOW_BULK" not in step_cols_down
        assert "SLA_HOURS" not in step_cols_down
        assert "ESCALATION_ACTION" not in step_cols_down
        task_cols_down = {c["name"] for c in insp_down.get_columns("RECON_APPROVAL_STEP_TASK")}
        assert "DUE_AT" not in task_cols_down
        assert "DELEGATED_FROM_USER_ID" not in task_cols_down
        issue_cols_down = {c["name"] for c in insp_down.get_columns("RECON_ISSUE")}
        assert "APPROVAL_INSTANCE_ID" not in issue_cols_down
        assert "APPROVAL_STATE" not in issue_cols_down

        # 3. Upgrade lại lên head (DB-002: full upgrade -> downgrade -> upgrade)
        command.upgrade(cfg, "head")
        drift_reup = check_live_drift(eng)
        relevant_drifts_reup = [d for d in drift_reup["drifts"] if d["table"] in checked_tables]
        assert relevant_drifts_reup == [], f"Drift sau re-upgrade 0038: {relevant_drifts_reup}"
    finally:
        eng.dispose()
