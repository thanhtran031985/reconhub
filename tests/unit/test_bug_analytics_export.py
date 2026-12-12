"""Unit tests Bước 1 (Task 1010) — Bug KPI Analytics, ACL Scope, Formula-Safe CSV/Excel & Route."""

from __future__ import annotations

import io
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import openpyxl
import pytest
from sqlalchemy import create_engine

from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.metadata import metadata, recon_role, recon_user, recon_user_role
from app.schemas.ops_incident import OpsSupportTicketCreateDTO, OpsTicketTransitionDTO


@pytest.fixture()
def rpt_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "bug_rpt.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    metadata.create_all(eng)
    now = utc_now_naive()

    with eng.begin() as conn:
        for uid, uname, fname in (
            (1, "admin", "Quản trị viên"),
            (2, "op1", "Operator 1"),
            (3, "outsider", "Người ngoài"),
        ):
            conn.execute(
                recon_user.insert().values(
                    ID=uid,
                    USERNAME=uname,
                    FULL_NAME=fname,
                    PASSWORD_HASH="x",
                    IS_ACTIVE="Y",
                    CREATED_BY="admin",
                    CREATED_AT=now,
                    UPDATED_AT=now,
                )
            )
        for rid, code, name in ((1, "ADMIN", "Admin"), (2, "OPERATOR", "Operator")):
            conn.execute(
                recon_role.insert().values(
                    ID=rid,
                    CODE=code,
                    NAME=name,
                    IS_SYSTEM="Y",
                    IS_ACTIVE="Y",
                    CREATED_BY="sys",
                    CREATED_AT=now,
                    UPDATED_BY="sys",
                    UPDATED_AT=now,
                )
            )
        conn.execute(recon_user_role.insert().values(USER_ID=1, ROLE_ID=1, ASSIGNED_BY="sys", CREATED_AT=now))
        conn.execute(recon_user_role.insert().values(USER_ID=2, ROLE_ID=2, ASSIGNED_BY="sys", CREATED_AT=now))
        conn.execute(recon_user_role.insert().values(USER_ID=3, ROLE_ID=2, ASSIGNED_BY="sys", CREATED_AT=now))
        from app.services.lookup import ensure_default_lookup_data

        ensure_default_lookup_data(conn)

    import app.db.engine as db_engine
    import app.services.lookup as lookup_svc
    import app.services.ops_incident as ops_svc
    import app.services.perm as perm_svc

    perm_svc.clear_perm_cache()
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(ops_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(lookup_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "effective_menus", lambda ctx, engine=None: {"ops_incidents", "my_incidents"})

    return {
        "engine": eng,
        "admin": Ctx(user_id=1, username="admin", full_name="Quản trị viên", roles=[Role.ADMIN]),
        "op1": Ctx(user_id=2, username="op1", full_name="Operator 1", roles=[Role.OPERATOR]),
        "outsider": Ctx(user_id=3, username="outsider", full_name="Người ngoài", roles=[Role.OPERATOR]),
    }


def test_kpi_zero_denominator_and_sql_acl_reconciliation(rpt_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        create_assigned_bug_or_task,
        get_bug_report_summary,
        transition_support_ticket,
    )

    # 1. Tập rỗng -> completion_pct = 0.0, avg_resolution_hours = 0.0
    empty_res = get_bug_report_summary(rpt_env["outsider"])
    assert empty_res.ok
    assert empty_res.data["kpi"]["total"] == 0
    assert empty_res.data["kpi"]["completion_pct"] == 0.0
    assert empty_res.data["kpi"]["avg_resolution_hours"] == 0.0

    # 2. Tạo 2 phiếu cho op1: 1 quá hạn, 1 đã hoàn thành (VERIFIED)
    t_over = create_assigned_bug_or_task(
        rpt_env["admin"],
        OpsSupportTicketCreateDTO(
            title="=CMD|'/C calc'!A0 Lỗi quá hạn",
            description="Payload nguy hiểm kiểm tra escape.",
            ticket_kind="BUG",
            priority="P1",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=1,
            start_date=date.today() - timedelta(days=5),
            due_date=date.today() - timedelta(days=1),
        ),
    )
    t_done = create_assigned_bug_or_task(
        rpt_env["admin"],
        OpsSupportTicketCreateDTO(
            title="+1+1 Phiếu đã nghiệm thu",
            description="Đã fix hoàn tất.",
            ticket_kind="TASK",
            priority="P2",
            team_code="UI",
            assignee_user_id=2,
            approver_user_id=1,
            start_date=date.today() - timedelta(days=2),
            due_date=date.today() + timedelta(days=2),
        ),
    )
    assert t_over.ok and t_done.ok
    tid_done = int(t_done.data["id"])
    assert transition_support_ticket(
        rpt_env["op1"], OpsTicketTransitionDTO(ticket_id=tid_done, to_status="IN_PROGRESS", expected_row_version=1)
    ).ok
    assert transition_support_ticket(
        rpt_env["op1"], OpsTicketTransitionDTO(ticket_id=tid_done, to_status="PENDING_APPROVAL", expected_row_version=2)
    ).ok
    assert transition_support_ticket(
        rpt_env["admin"], OpsTicketTransitionDTO(ticket_id=tid_done, to_status="VERIFIED", expected_row_version=3)
    ).ok

    adm_sum = get_bug_report_summary(rpt_env["admin"])
    assert adm_sum.ok
    kpi = adm_sum.data["kpi"]
    assert kpi["total"] == 2
    assert kpi["completed_cnt"] == 1
    assert kpi["overdue_cnt"] == 1
    assert kpi["completion_pct"] == 50.0
    assert kpi["avg_resolution_hours"] >= 0.0
    assert len(adm_sum.data["overdue_items"]) == 1
    assert any(row["team_code"] == "BACKEND" for row in adm_sum.data["by_team"])

    # Outsider không có quyền với 2 phiếu trên -> vẫn thấy 0!
    out_sum = get_bug_report_summary(rpt_env["outsider"])
    assert out_sum.ok
    assert out_sum.data["kpi"]["total"] == 0


def test_tc22_csv_excel_formula_injection_and_download_route(
    rpt_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.engine.export_styles import sanitize_spreadsheet_cell
    from app.services.ops_incident import create_assigned_bug_or_task, export_bug_report

    for raw in ("=SUM(A1:A2)", "+100", "-200", "@IMPORT", "\tcmd", "\rcmd"):
        escaped = sanitize_spreadsheet_cell(raw)
        assert isinstance(escaped, str) and escaped.startswith("'")
    assert sanitize_spreadsheet_cell("Lỗi giao diện bình thường") == "Lỗi giao diện bình thường"
    assert sanitize_spreadsheet_cell(42) == 42

    r_inj = create_assigned_bug_or_task(
        rpt_env["admin"],
        OpsSupportTicketCreateDTO(
            title="=1+1 Formula Bug",
            description="@SUM(1,2) mô tả nguy hiểm",
            ticket_kind="BUG",
            priority="P1",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=1,
            start_date=date.today(),
            due_date=date.today(),
        ),
    )
    assert r_inj.ok

    # Xuất CSV -> UTF-8 BOM + escaped '=1+1 Formula Bug'
    csv_res = export_bug_report(rpt_env["admin"], fmt="csv")
    assert csv_res.ok
    csv_bytes: bytes = csv_res.data["bytes"]
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    csv_text = csv_bytes.decode("utf-8-sig")
    assert "'=1+1 Formula Bug" in csv_text

    # Xuất Excel -> hợp lệ openpyxl & cell đã được sanitize
    xlsx_res = export_bug_report(rpt_env["admin"], fmt="xlsx")
    assert xlsx_res.ok
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_res.data["bytes"]))
    ws = wb.active
    assert ws is not None
    cell_texts = [str(ws.cell(r, c).value or "") for r in range(1, ws.max_row + 1) for c in range(1, ws.max_column + 1)]
    assert any("'=1+1 Formula Bug" in t for t in cell_texts)

    # Kiểm tra Flask route /download/bug-report-export (302/401 khi chưa login, 200 + no-store khi đã login)
    import app.ui.app as app_mod
    from app.routes import file_routes

    monkeypatch.setattr(app_mod, "get_recon_engine", lambda: rpt_env["engine"])
    app_dash = app_mod.create_app()
    client = app_dash.server.test_client()
    r_unauth = client.get("/download/bug-report-export?fmt=csv")
    assert r_unauth.status_code in (302, 401)

    from sqlalchemy import select as sa_select

    monkeypatch.setattr(file_routes, "get_current_ctx", lambda: rpt_env["admin"])
    with rpt_env["engine"].connect() as conn:
        sv = int(conn.execute(sa_select(recon_user.c.SESSION_VERSION).where(recon_user.c.ID == 1)).scalar() or 1)
    with client.session_transaction() as sess:
        sess["user_id"] = 1
        sess["username"] = "admin"
        sess["session_version"] = sv
    r_csv = client.get("/download/bug-report-export?fmt=csv")
    assert r_csv.status_code == 200
    assert r_csv.headers.get("Cache-Control") == "no-store"
    assert r_csv.data.startswith(b"\xef\xbb\xbf")
    assert b"'=1+1 Formula Bug" in r_csv.data
