"""Unit tests Bước 1 — Schema DB 4 bảng RECON_APPROVAL_*, Migration 0037 và DTOs."""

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
    recon_approval_instance,
    recon_approval_policy,
    recon_approval_policy_step,
    recon_approval_step_task,
    recon_ocr_doc,
)
from app.schemas.approval import (
    ApprovalActionDTO,
    ApprovalDryRunRequestDTO,
    ApprovalPolicySaveDTO,
    ApprovalPolicyStepDTO,
    ConditionGroupDTO,
    ConditionLeafDTO,
)
from app.schemas.errors import ErrorCode


def test_approval_tables_compile_sqlite_and_oracle() -> None:
    tables = [
        recon_approval_policy,
        recon_approval_policy_step,
        recon_approval_instance,
        recon_approval_step_task,
        recon_ocr_doc,
    ]
    for tbl in tables:
        ddl_sqlite = str(CreateTable(tbl).compile(dialect=sqlite.dialect()))
        ddl_oracle = str(CreateTable(tbl).compile(dialect=oracle.dialect()))
        assert tbl.name in ddl_sqlite
        assert tbl.name in ddl_oracle

    ocr_cols = {c.name for c in recon_ocr_doc.columns}
    assert "APPROVAL_INSTANCE_ID" in ocr_cols
    assert "APPROVAL_STATE" in ocr_cols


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
    ]
    for name in required:
        assert hasattr(ErrorCode, name), f"Thiếu ErrorCode.{name}"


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
    ocr_cols_after = {c["name"] for c in insp_after.get_columns("RECON_OCR_DOC")}
    assert "APPROVAL_INSTANCE_ID" not in ocr_cols_after
    assert "APPROVAL_STATE" not in ocr_cols_after
    eng.dispose()
