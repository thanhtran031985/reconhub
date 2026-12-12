"""Unit tests Bước 1 — Schema DB RECON_SYS_EVENT_LOG & RECON_SUPPORT_*, Migration 0044, DTOs và Menu."""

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
    recon_support_attachment,
    recon_support_comment,
    recon_support_ticket,
    recon_sys_event_log,
)
from app.schemas.ops_incident import (
    VALID_EVENT_TYPES,
    VALID_TICKET_PRIORITIES,
    VALID_TICKET_SOURCES,
    VALID_TICKET_STATUSES,
    OpsClientErrorDTO,
    OpsSupportTicketCreateDTO,
    OpsTicketCommentDTO,
    OpsTicketTriageDTO,
)
from app.services.schema_drift import check_live_drift
from app.ui.menus import MENU_BY_CODE, ROLE_MENUS_SEED


def test_ops_incident_tables_compile_sqlite_and_oracle() -> None:
    for tbl in (
        recon_sys_event_log,
        recon_support_ticket,
        recon_support_comment,
        recon_support_attachment,
    ):
        ddl_sqlite = str(CreateTable(tbl).compile(dialect=sqlite.dialect()))
        ddl_oracle = str(CreateTable(tbl).compile(dialect=oracle.dialect()))
        assert tbl.name in ddl_sqlite
        assert tbl.name in ddl_oracle

    evt_cols = {c.name for c in recon_sys_event_log.columns}
    assert {
        "ID",
        "EVENT_TYPE",
        "REQUEST_ID",
        "ERROR_FINGERPRINT",
        "OCCURRENCE_COUNT",
        "PAGE_PATH",
        "USER_NAME",
        "SUMMARY",
        "QUESTION_TEXT",
        "ANSWER_TEXT",
        "DURATION_MS",
        "TRACE_JSON",
        "STACKTRACE_MASKED",
        "AI_MSG_ID",
        "FIRST_SEEN_AT",
        "LAST_SEEN_AT",
    }.issubset(evt_cols)

    tkt_cols = {c.name for c in recon_support_ticket.columns}
    assert {
        "ID",
        "TICKET_CODE",
        "SOURCE",
        "LINKED_EVENT_ID",
        "REQUEST_ID",
        "PAGE_PATH",
        "BROWSER_INFO",
        "TEAM_CODE",
        "PRIORITY",
        "STATUS",
        "REPORTER_USERNAME",
        "ASSIGNEE_USER_ID",
        "TITLE",
        "DESCRIPTION",
        "ROOT_CAUSE",
        "FIX_GUIDE",
        "ROW_VERSION",
    }.issubset(tkt_cols)


def test_ops_incident_migration_roundtrip_and_zero_drift(tmp_path: Path) -> None:
    db_path = tmp_path / "ops_incidents_mig.db"
    db_url = f"sqlite:///{db_path.as_posix()}"

    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")
    eng = create_engine(db_url)
    insp = inspect(eng)
    tbls = set(insp.get_table_names())
    assert {
        "RECON_SYS_EVENT_LOG",
        "RECON_SUPPORT_TICKET",
        "RECON_SUPPORT_COMMENT",
        "RECON_SUPPORT_ATTACHMENT",
    }.issubset(tbls)

    # Seed OPS_SUPPORT_TEAM có đủ danh mục Team xử lý mặc định
    with eng.connect() as conn:
        rows = conn.execute(
            text("SELECT LOOKUP_CODE FROM RECON_LOOKUP_CODE WHERE LOOKUP_TYPE = 'OPS_SUPPORT_TEAM'")
        ).fetchall()
        codes = {str(r[0]) for r in rows}
        assert {"UI", "BACKEND", "AI", "DATA", "INFRA"}.issubset(codes)

    drift = check_live_drift(eng)
    ops_drifts = [
        d
        for d in drift["drifts"]
        if str(d.get("table") or "")
        in (
            "RECON_SYS_EVENT_LOG",
            "RECON_SUPPORT_TICKET",
            "RECON_SUPPORT_COMMENT",
            "RECON_SUPPORT_ATTACHMENT",
        )
    ]
    assert ops_drifts == [], f"Schema drift found on Ops Incident tables: {ops_drifts}"

    command.downgrade(cfg, "0043_ai_analyst_model_cfg")
    eng.dispose()
    eng2 = create_engine(db_url)
    insp2 = inspect(eng2)
    assert "RECON_SYS_EVENT_LOG" not in insp2.get_table_names()
    assert "RECON_SUPPORT_TICKET" not in insp2.get_table_names()
    eng2.dispose()

    command.upgrade(cfg, "head")
    eng3 = create_engine(db_url)
    insp3 = inspect(eng3)
    assert {"RECON_SYS_EVENT_LOG", "RECON_SUPPORT_TICKET", "RECON_SUPPORT_COMMENT", "RECON_SUPPORT_ATTACHMENT"}.issubset(
        set(insp3.get_table_names())
    )
    eng3.dispose()


def test_ops_incident_dtos_and_menu_registered() -> None:
    assert {"AI_RUN", "SERVICE_ERROR", "UI_CLIENT_ERROR", "WORKER_ERROR"} == set(VALID_EVENT_TYPES)
    assert {"USER_REPORT", "FROM_EVENT_LOG"} == set(VALID_TICKET_SOURCES)
    assert {"P1", "P2", "P3", "P4"} == set(VALID_TICKET_PRIORITIES)
    assert {
        "NEW",
        "TRIAGED",
        "IN_PROGRESS",
        "BLOCKED",
        "PENDING_APPROVAL",
        "FIXED",
        "VERIFIED",
        "CLOSED",
        "CANCELLED",
    } == set(VALID_TICKET_STATUSES)

    dto = OpsSupportTicketCreateDTO(
        title="Lỗi màn hình phân tích AI không tải bảng",
        description="Khi nhấn Enter bị báo lỗi hệ thống.",
        priority="P2",
        page_path="/ai-analyst",
        request_id="d8b303ada8ef",
    )
    assert dto.priority == "P2"

    with pytest.raises(ValidationError):
        OpsSupportTicketCreateDTO(title="ab", description="x", priority="INVALID")  # type: ignore[arg-type]

    triage = OpsTicketTriageDTO(
        ticket_id=1,
        team_code="AI",
        priority="P1",
        status="IN_PROGRESS",
        root_cause="LLM trả sorts không có target_type",
        fix_guide="Chuẩn hóa sorts trong _sanitize_intent_dict",
        expected_row_version=1,
    )
    assert triage.status == "IN_PROGRESS"

    cmt = OpsTicketCommentDTO(ticket_id=1, body="Đã tái hiện được trên dev.")
    assert cmt.ticket_id == 1

    js_err = OpsClientErrorDTO(message="Uncaught TypeError: Cannot read properties of null", page_path="/templates")
    assert js_err.page_path == "/templates"

    assert "ops_incidents" in MENU_BY_CODE
    assert MENU_BY_CODE["ops_incidents"].path == "/ops-incidents"
    for role_code in ("TEMPLATE_OWNER", "OPERATOR", "VIEWER"):
        assert "ops_incidents" in ROLE_MENUS_SEED[role_code]
