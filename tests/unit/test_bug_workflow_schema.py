"""Unit tests Bước 1 & 2 (Task 1005) — Schema DB, Error Codes, Pydantic DTOs & Migration 0045."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import create_engine, insert, inspect, text
from sqlalchemy.dialects import oracle, sqlite
from sqlalchemy.exc import IntegrityError
from sqlalchemy.schema import CreateTable

from app.db.metadata import (
    metadata,
    recon_support_checklist,
    recon_support_collab,
    recon_support_event,
    recon_support_ext_req,
    recon_support_ticket,
    recon_user,
)
from app.schemas.errors import ErrorCode
from app.schemas.ops_incident import (
    VALID_EXT_REQ_STATUSES,
    VALID_TICKET_KINDS,
    VALID_TICKET_STATUSES,
    OpsApproverTransferDTO,
    OpsChecklistItemDTO,
    OpsExtensionRequestDTO,
    OpsExtensionReviewDTO,
    OpsSupportTicketCreateDTO,
    OpsSupportTicketFilterDTO,
    OpsTicketTransitionDTO,
)
from app.services.schema_drift import check_live_drift
from app.services.schema_inspector import TABLE_DESCRIPTIONS, domain_for_table


def test_task1005_tables_compile_sqlite_and_oracle() -> None:
    new_tables = (
        recon_support_ticket,
        recon_support_collab,
        recon_support_checklist,
        recon_support_ext_req,
        recon_support_event,
    )
    for tbl in new_tables:
        sql_sqlite = str(CreateTable(tbl).compile(dialect=sqlite.dialect()))
        sql_oracle = str(CreateTable(tbl).compile(dialect=oracle.dialect()))
        assert tbl.name in sql_sqlite
        assert tbl.name in sql_oracle
        # Oracle 12c+ max_identifier_length (128); DDL compiles cleanly on both dialects
        max_len = oracle.dialect().max_identifier_length
        for idx in tbl.indexes:
            assert idx.name and len(idx.name) <= max_len
        for ck in tbl.constraints:
            if ck.name:
                assert len(ck.name) <= max_len

    ticket_cols = {c.name for c in recon_support_ticket.columns}
    expected_ticket_cols = {
        "TICKET_KIND",
        "PARENT_TICKET_ID",
        "APPROVER_USER_ID",
        "START_DATE",
        "DUE_DATE",
        "ORIGINAL_DUE_DATE",
        "PROGRESS_PCT",
        "BLOCKED_REASON",
        "REJECT_NOTE",
        "CANCEL_REASON",
        "COMPLETED_AT",
    }
    assert expected_ticket_cols.issubset(ticket_cols)
    assert {"ix_ops_tkt_parent", "ix_ops_tkt_approver", "ix_ops_tkt_due"}.issubset(
        {i.name for i in recon_support_ticket.indexes}
    )

    assert {"TICKET_ID", "USER_ID", "ADDED_BY", "CREATED_AT"}.issubset(
        {c.name for c in recon_support_collab.columns}
    )
    assert {"TICKET_ID", "TITLE", "IS_DONE", "SORT_ORDER", "DONE_BY", "DONE_AT", "CREATED_AT"}.issubset(
        {c.name for c in recon_support_checklist.columns}
    )
    assert {
        "TICKET_ID",
        "REQUESTER_USER_ID",
        "APPROVER_USER_ID",
        "OLD_DUE_DATE",
        "REQUESTED_DUE_DATE",
        "REASON",
        "STATUS",
        "REVIEW_NOTE",
        "REVIEWED_BY",
        "REVIEWED_AT",
        "CREATED_AT",
    }.issubset({c.name for c in recon_support_ext_req.columns})
    assert {"TICKET_ID", "ACTOR_USERNAME", "EVENT_CODE", "DETAIL_JSON", "CREATED_AT"}.issubset(
        {c.name for c in recon_support_event.columns}
    )


def _seed_user(conn: Any, username: str) -> int:
    now = datetime(2026, 12, 12, 10, 0, 0)
    res = conn.execute(
        insert(recon_user).values(
            USERNAME=username,
            FULL_NAME=username,
            PASSWORD_HASH="x",
            IS_ACTIVE="Y",
            MUST_CHANGE_PW="N",
            SESSION_VERSION=1,
            CREATED_BY="system",
            CREATED_AT=now,
            UPDATED_AT=now,
        )
    )
    return int(res.inserted_primary_key[0])


def test_task1005_sqlite_check_and_unique_constraints() -> None:
    eng = create_engine("sqlite:///:memory:")
    metadata.create_all(eng)
    now = datetime(2026, 12, 12, 10, 0, 0)

    with eng.begin() as conn:
        u1 = _seed_user(conn, "u_one")
        u2 = _seed_user(conn, "u_two")

        tkt_res = conn.execute(
            insert(recon_support_ticket).values(
                TICKET_CODE="INC-1005-001",
                SOURCE="USER_REPORT",
                TICKET_KIND="BUG",
                PRIORITY="P2",
                STATUS="PENDING_APPROVAL",
                REPORTER_USERNAME="u_one",
                APPROVER_USER_ID=u2,
                START_DATE=date(2026, 12, 12),
                DUE_DATE=date(2026, 12, 15),
                ORIGINAL_DUE_DATE=date(2026, 12, 15),
                PROGRESS_PCT=50,
                TITLE="Bug mẫu",
                DESCRIPTION="Mô tả bug mẫu",
                ROW_VERSION=1,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        )
        tkt_id = int(tkt_res.inserted_primary_key[0])

        conn.execute(
            insert(recon_support_collab).values(
                TICKET_ID=tkt_id,
                USER_ID=u1,
                ADDED_BY="admin",
                CREATED_AT=now,
            )
        )
        # Duplicate collaborator violates uq_ops_collab_tkt_user
        with pytest.raises(IntegrityError):
            conn.execute(
                insert(recon_support_collab).values(
                    TICKET_ID=tkt_id,
                    USER_ID=u1,
                    ADDED_BY="admin",
                    CREATED_AT=now,
                )
            )

    # Bad CHECK bounds on fresh transactions
    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(
                insert(recon_support_ticket).values(
                    TICKET_CODE="INC-BAD-PROG",
                    SOURCE="USER_REPORT",
                    TICKET_KIND="TASK",
                    PRIORITY="P3",
                    STATUS="NEW",
                    REPORTER_USERNAME="u_one",
                    PROGRESS_PCT=120,
                    TITLE="Bad progress",
                    DESCRIPTION="Out of range",
                    ROW_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )

    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(
                insert(recon_support_ticket).values(
                    TICKET_CODE="INC-BAD-DATE",
                    SOURCE="USER_REPORT",
                    TICKET_KIND="BUG",
                    PRIORITY="P3",
                    STATUS="NEW",
                    REPORTER_USERNAME="u_one",
                    START_DATE=date(2026, 12, 20),
                    DUE_DATE=date(2026, 12, 10),
                    PROGRESS_PCT=0,
                    TITLE="Bad dates",
                    DESCRIPTION="Due before start",
                    ROW_VERSION=1,
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )

    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(
                insert(recon_support_ext_req).values(
                    TICKET_ID=1,
                    REQUESTER_USER_ID=1,
                    APPROVER_USER_ID=2,
                    OLD_DUE_DATE=date(2026, 12, 15),
                    REQUESTED_DUE_DATE=date(2026, 12, 14),
                    REASON="Xin gia hạn không hợp lệ",
                    STATUS="PENDING",
                    CREATED_AT=now,
                )
            )

    eng.dispose()


def test_task1005_error_codes_and_dtos() -> None:
    assert ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN == "OPS_SELF_APPROVAL_FORBIDDEN"
    assert ErrorCode.OPS_PARENT_CYCLE_DETECTED == "OPS_PARENT_CYCLE_DETECTED"
    assert ErrorCode.OPS_INVALID_TRANSITION == "OPS_INVALID_TRANSITION"
    assert ErrorCode.OPS_PENDING_EXTENSION_EXISTS == "OPS_PENDING_EXTENSION_EXISTS"

    assert set(VALID_TICKET_KINDS) == {"BUG", "TASK"}
    assert set(VALID_TICKET_STATUSES) == {
        "NEW",
        "TRIAGED",
        "IN_PROGRESS",
        "BLOCKED",
        "PENDING_APPROVAL",
        "FIXED",
        "VERIFIED",
        "CLOSED",
        "CANCELLED",
    }
    assert set(VALID_EXT_REQ_STATUSES) == {"PENDING", "APPROVED", "REJECTED", "VOID"}

    # Backward compatible create DTO
    legacy_dto = OpsSupportTicketCreateDTO(
        title="Lỗi cũ không truyền trường mới",
        description="Kiểm tra tương thích ngược DTO Task 1004.",
    )
    assert legacy_dto.ticket_kind == "BUG"
    assert legacy_dto.parent_ticket_id is None
    assert legacy_dto.approver_user_id is None
    assert legacy_dto.assignee_user_id is None
    assert legacy_dto.collaborator_ids == []
    assert legacy_dto.start_date is None
    assert legacy_dto.due_date is None

    # Invalid due_date < start_date
    with pytest.raises(ValidationError):
        OpsSupportTicketCreateDTO(
            title="Sai ngày hạn xử lý",
            description="Due date nhỏ hơn start date",
            start_date=date(2026, 12, 15),
            due_date=date(2026, 12, 10),
        )

    flt = OpsSupportTicketFilterDTO(ticket_kind="TASK", view_mode="MY_WORK", due_scope="OVERDUE")
    assert flt.ticket_kind == "TASK"
    assert flt.view_mode == "MY_WORK"

    chk = OpsChecklistItemDTO(ticket_id=1, title="Kiểm tra log Worker", sort_order=1)
    assert chk.is_done is False

    ext = OpsExtensionRequestDTO(
        ticket_id=1,
        requested_due_date=date(2026, 12, 20),
        reason="Chờ dữ liệu đối soát từ hệ thống nguồn",
    )
    assert ext.ticket_id == 1

    rev = OpsExtensionReviewDTO(ext_req_id=1, decision="APPROVED", review_note="Đồng ý gia hạn")
    assert rev.decision == "APPROVED"

    tr = OpsTicketTransitionDTO(
        ticket_id=1,
        to_status="BLOCKED",
        progress_pct=45,
        blocked_reason="Thiếu quyền đọc view nguồn",
        expected_row_version=2,
    )
    assert tr.progress_pct == 45

    with pytest.raises(ValidationError):
        OpsTicketTransitionDTO(
            ticket_id=1,
            to_status="IN_PROGRESS",
            progress_pct=105,
            expected_row_version=1,
        )

    tr_approver = OpsApproverTransferDTO(ticket_id=1, new_approver_user_id=5, reason="Chuyển ca")
    assert tr_approver.new_approver_user_id == 5


def test_task1005_schema_inspector_metadata_registered() -> None:
    for tbl_name in (
        "RECON_SUPPORT_COLLAB",
        "RECON_SUPPORT_CHECKLIST",
        "RECON_SUPPORT_EXT_REQ",
        "RECON_SUPPORT_EVENT",
    ):
        assert tbl_name in TABLE_DESCRIPTIONS
        domain_code, _ = domain_for_table(tbl_name)
        assert domain_code == "admin"


def test_task1005_migration_0045_roundtrip_and_zero_drift(tmp_path: Path) -> None:
    db_path = tmp_path / "bug_wf_mig.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)

    # 1. Nâng lên revision 0044 trước khi chèn dữ liệu cũ của Task 1004
    command.upgrade(cfg, "0044_ops_incidents")
    eng_pre = create_engine(db_url)
    now = datetime(2026, 12, 12, 9, 0, 0)
    with eng_pre.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO RECON_SUPPORT_TICKET
                (TICKET_CODE, SOURCE, PRIORITY, STATUS, REPORTER_USERNAME, TITLE, DESCRIPTION, ROW_VERSION, CREATED_AT, UPDATED_AT)
                VALUES
                ('INC-PRE-1', 'USER_REPORT', 'P2', 'FIXED', 'u1', 'Phiếu cũ 1', 'Mô tả 1', 1, :now, :now),
                ('INC-PRE-2', 'USER_REPORT', 'P3', 'VERIFIED', 'u1', 'Phiếu cũ 2', 'Mô tả 2', 1, :now, :now)
                """
            ),
            {"now": now},
        )
    eng_pre.dispose()

    # 2. Upgrade lên head (0045_bug_workflow_ext)
    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    insp = inspect(eng)
    tbls = set(insp.get_table_names())
    assert {
        "RECON_SUPPORT_COLLAB",
        "RECON_SUPPORT_CHECKLIST",
        "RECON_SUPPORT_EXT_REQ",
        "RECON_SUPPORT_EVENT",
    }.issubset(tbls)

    with eng.connect() as conn:
        rows = conn.execute(
            text("SELECT TICKET_CODE, TICKET_KIND, PROGRESS_PCT FROM RECON_SUPPORT_TICKET ORDER BY TICKET_CODE")
        ).fetchall()
        by_code = {str(r[0]): (str(r[1]), int(r[2])) for r in rows}
        assert by_code["INC-PRE-1"] == ("BUG", 0)
        assert by_code["INC-PRE-2"] == ("BUG", 100)

    drift = check_live_drift(eng)
    target_tables = {
        "RECON_SUPPORT_TICKET",
        "RECON_SUPPORT_COLLAB",
        "RECON_SUPPORT_CHECKLIST",
        "RECON_SUPPORT_EXT_REQ",
        "RECON_SUPPORT_EVENT",
    }
    bug_drifts = [d for d in drift["drifts"] if str(d.get("table") or "") in target_tables]
    assert bug_drifts == [], f"Schema drift sau migration 0045: {bug_drifts}"

    # Kiểm tra CheckConstraint vẫn có hiệu lực trên bảng đã migrate
    with pytest.raises(IntegrityError):
        with eng.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO RECON_SUPPORT_TICKET
                    (TICKET_CODE, SOURCE, TICKET_KIND, PRIORITY, STATUS, REPORTER_USERNAME, PROGRESS_PCT, TITLE, DESCRIPTION, ROW_VERSION, CREATED_AT, UPDATED_AT)
                    VALUES
                    ('INC-MIG-BAD', 'USER_REPORT', 'BUG', 'P2', 'NEW', 'u1', 150, 'Xấu', 'Sai progress', 1, :now, :now)
                    """
                ),
                {"now": now},
            )
    eng.dispose()

    # 3. Downgrade về 0044_ops_incidents phải sạch bảng & cột mới
    command.downgrade(cfg, "0044_ops_incidents")
    eng2 = create_engine(db_url)
    insp2 = inspect(eng2)
    tbls2 = set(insp2.get_table_names())
    assert "RECON_SUPPORT_COLLAB" not in tbls2
    assert "RECON_SUPPORT_CHECKLIST" not in tbls2
    assert "RECON_SUPPORT_EXT_REQ" not in tbls2
    assert "RECON_SUPPORT_EVENT" not in tbls2
    tkt_cols2 = {c["name"] for c in insp2.get_columns("RECON_SUPPORT_TICKET")}
    assert "TICKET_KIND" not in tkt_cols2
    assert "APPROVER_USER_ID" not in tkt_cols2
    assert "PROGRESS_PCT" not in tkt_cols2
    eng2.dispose()

    # 4. Re-upgrade lên head lần nữa
    command.upgrade(cfg, "head")
    eng3 = create_engine(db_url)
    assert "RECON_SUPPORT_EVENT" in set(inspect(eng3).get_table_names())
    eng3.dispose()
