"""Unit tests Bước 4 — Giao diện /ops-incidents Master-Detail Fluent Compact & RBAC (TDD)."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from app.core.context import Ctx, Role
from app.db.metadata import metadata, recon_role, recon_user, recon_user_role
from app.schemas.ops_incident import OpsAttachmentUploadDTO, OpsSupportTicketCreateDTO

PNG_SAMPLE = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"0" * 32


@pytest.fixture()
def page_ops_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "page_ops.db"
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    metadata.create_all(eng)
    now = pytest.importorskip("app.core.time").utc_now_naive()

    with eng.begin() as conn:
        for uid, uname, fname in (
            (1, "admin", "Quản trị viên"),
            (2, "op1", "Operator 1"),
            (3, "op2", "Operator 2"),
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
        conn.execute(
            recon_role.insert().values(
                ID=1,
                CODE="ADMIN",
                NAME="Admin",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
                UPDATED_AT=now,
            )
        )
        conn.execute(
            recon_role.insert().values(
                ID=2,
                CODE="OPERATOR",
                NAME="Operator",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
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
    from app.core.config import get_settings

    perm_svc.clear_perm_cache()
    monkeypatch.setattr(db_engine, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(ops_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(lookup_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "get_recon_engine", lambda: eng)
    monkeypatch.setattr(perm_svc, "effective_menus", lambda ctx, engine=None: {"ops_incidents"})

    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    monkeypatch.setattr(settings, "RECON_STORAGE_DIR", str(storage_dir))

    return {
        "engine": eng,
        "admin": Ctx(user_id=1, username="admin", full_name="Quản trị viên", roles=[Role.ADMIN]),
        "op1": Ctx(user_id=2, username="op1", full_name="Operator 1", roles=[Role.OPERATOR]),
        "op2": Ctx(user_id=3, username="op2", full_name="Operator 2", roles=[Role.OPERATOR]),
    }


def test_ops_incidents_page_rbac_empty_data_and_actions(page_ops_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    import app.ui.pages.ops_incidents as page
    from app.services.ops_incident import create_support_ticket, record_system_event, sync_ai_run_event

    # Chưa có dữ liệu: Admin thấy đủ 2 Tab + empty state chuẩn
    monkeypatch.setattr(page, "get_current_ctx", lambda: page_ops_env["admin"])
    layout_node = page.layout()
    layout_text = str(layout_node)
    assert "Nhật ký & Xử lý lỗi" in layout_text
    assert "Phiếu báo lỗi & Chia team" in layout_text
    assert "Nhật ký chạy & Lỗi hệ thống" in layout_text

    # Operator chỉ thấy 1 Tab "Phiếu báo lỗi của tôi" (TUYỆT ĐỐI không render Tab Nhật ký)
    monkeypatch.setattr(page, "get_current_ctx", lambda: page_ops_env["op1"])
    op_layout_text = str(page.layout())
    assert "Phiếu báo lỗi của tôi" in op_layout_text
    assert "Nhật ký chạy & Lỗi hệ thống" not in op_layout_text

    # Tạo phiếu của op1 kèm ảnh + event AI_RUN + event SERVICE_ERROR
    tkt = create_support_ticket(
        page_ops_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Biểu đồ KPI sai số liệu",
            description="Doanh thu tháng 12 bị nhân đôi",
            priority="P2",
            page_path="/ai-analyst",
            request_id="d8b303ada8ef",
            attachments=[
                OpsAttachmentUploadDTO(
                    file_name="kpi.png",
                    content_base64=base64.b64encode(PNG_SAMPLE).decode("ascii"),
                )
            ],
        ),
    )
    assert tkt.ok
    tkt_id = int(tkt.data["id"])

    tkt2 = create_support_ticket(
        page_ops_env["op2"],
        OpsSupportTicketCreateDTO(
            title="Phiếu bí mật của op2",
            description="Không được lộ cho op1",
            priority="P3",
        ),
    )
    assert tkt2.ok

    ev_id = record_system_event(
        event_type="SERVICE_ERROR",
        summary="ZeroDivisionError in compare_engine",
        request_id="deadbeef1234",
        user_name="op1",
        page_path="/runs",
        stacktrace="Traceback...\nZeroDivisionError",
    )
    assert ev_id is not None

    ai_ev_id = sync_ai_run_event(
        user_name="op1",
        question="Top 5 đơn vị doanh thu cao nhất?",
        answer="BDP đứng đầu với 5.2 tỷ.",
        duration_ms=1420,
        ai_msg_id=77,
        trace_payload={"steps": [{"step": 1, "title": "Sinh JSON", "status": "OK", "duration_ms": 900}]},
        compiled_sql="SELECT ORG_CODE, SUM(TOTAL_AMOUNT_VND) FROM FACT_BILL GROUP BY ORG_CODE",
        status="OK",
    )
    assert ai_ev_id is not None

    # Render danh sách & chi tiết phiếu phía Operator op1: chỉ thấy phiếu mình, KHÔNG thấy form Triage của Admin
    master_op1, meta_op1 = page.render_tickets_master(page_ops_env["op1"], None, None, None, "", tkt_id)
    assert "Biểu đồ KPI sai số liệu" in str(master_op1)
    assert "Phiếu bí mật của op2" not in str(master_op1)
    assert meta_op1["count"] == 1

    detail_op1 = page.render_ticket_detail(page_ops_env["op1"], tkt_id, teams=[{"code": "AI", "label": "AI / Ollama"}], users=[])
    detail_op1_str = str(detail_op1)
    assert "kpi.png" in detail_op1_str
    assert "/download/support-attachment/" in detail_op1_str
    assert "ops-triage-save-btn" not in detail_op1_str

    # Render phía Admin: thấy đủ phiếu, thấy form phân Team/Assignee/Root Cause/Fix Guide, triage & bình luận
    detail_adm = page.render_ticket_detail(
        page_ops_env["admin"],
        tkt_id,
        teams=[{"code": "AI", "label": "AI / Ollama"}],
        users=[{"id": 2, "username": "op1", "full_name": "Operator 1"}],
    )
    detail_adm_str = str(detail_adm)
    assert "ops-triage-save-btn" in detail_adm_str

    saved = page.save_ticket_triage_action(
        page_ops_env["admin"],
        ticket_id=tkt_id,
        team_code="AI",
        priority="P1",
        status="IN_PROGRESS",
        assignee_user_id="2",
        root_cause="SQL JOIN nhân đôi dòng FACT.",
        fix_guide="Dùng DISTINCT trước khi SUM.",
        expected_row_version=1,
    )
    assert saved["ok"] is True
    assert saved["ticket"]["team_code"] == "AI"
    assert saved["ticket"]["row_version"] == 2

    # Render Tab Nhật ký hệ thống phía Admin: tìm được deadbeef1234 & AI_RUN, chuyển log -> phiếu
    ev_master, ev_meta = page.render_events_master(page_ops_env["admin"], None, "deadbeef1234", ev_id)
    assert ev_meta["count"] == 1
    assert "deadbeef1234" in str(ev_master)

    ev_detail = page.render_event_detail(
        page_ops_env["admin"],
        ai_ev_id,
        teams=[{"code": "AI", "label": "AI / Ollama"}],
        users=[{"id": 2, "username": "op1", "full_name": "Operator 1"}],
    )
    ev_detail_str = str(ev_detail)
    assert "Top 5 đơn vị doanh thu cao nhất?" in ev_detail_str
    assert "BDP đứng đầu" in ev_detail_str
    assert "ops-escalate-btn" in ev_detail_str

    esc = page.escalate_event_action(
        page_ops_env["admin"],
        event_id=ev_id,
        team_code="BACKEND",
        priority="P2",
        assignee_user_id="2",
    )
    assert esc["ok"] is True
    assert esc["ticket"]["linked_event_id"] == ev_id


def test_my_incidents_portal_isolation_stepper_and_chat(
    page_ops_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.ui.pages.my_incidents as my_page
    import app.ui.pages.ops_incidents as ops_page
    from app.services.ops_incident import create_support_ticket

    t1 = create_support_ticket(
        page_ops_env["op1"],
        OpsSupportTicketCreateDTO(title="Lỗi của op1", description="Chi tiết lỗi 1", priority="P2"),
    )
    t2 = create_support_ticket(
        page_ops_env["op2"],
        OpsSupportTicketCreateDTO(title="Lỗi riêng của op2", description="Chi tiết lỗi 2", priority="P3"),
    )
    assert t1.ok and t2.ok
    t1_id = int(t1.data["id"])

    # Admin trả lời và chia team
    ops_page.save_ticket_triage_action(
        page_ops_env["admin"],
        ticket_id=t1_id,
        team_code="UI",
        priority="P1",
        status="IN_PROGRESS",
        assignee_user_id="2",
        root_cause="Lỗi CSS flex",
        fix_guide="Đang cập nhật bản vá tối nay.",
        expected_row_version=1,
    )
    ops_page.add_ticket_comment_action(page_ops_env["admin"], ticket_id=t1_id, body="Admin đã tiếp nhận nhé.")

    # End-user mở /my-incidents: thấy layout, chỉ thấy phiếu của mình, thấy Stepper + Team + Chat bong bóng
    monkeypatch.setattr(my_page, "get_current_ctx", lambda: page_ops_env["op1"])
    monkeypatch.setattr(my_page, "effective_menus", lambda ctx, engine=None: {"ops_incidents", "my_incidents"})
    my_layout_str = str(my_page.layout())
    assert "Theo dõi lỗi đã gửi" in my_layout_str
    assert "my-inc-new-bug-btn" not in my_layout_str

    master, meta = my_page.render_my_tickets_master(page_ops_env["op1"], None, "", t1_id)
    assert meta["count"] == 1
    assert "Lỗi của op1" in str(master)
    assert "Lỗi riêng của op2" not in str(master)

    detail_str = str(my_page.render_my_ticket_detail(page_ops_env["op1"], t1_id, teams=[{"code": "UI", "label": "UI / Giao diện"}]))
    assert "Tiến độ xử lý" in detail_str
    assert "Team phụ trách: UI — UI / Giao diện" in detail_str
    assert "Đang cập nhật bản vá tối nay." in detail_str
    assert "Admin đã tiếp nhận nhé." in detail_str
    assert "ops-chat-msg-team" in detail_str

    chat_res = my_page.send_my_ticket_chat_action(page_ops_env["op1"], ticket_id=t1_id, body="Cảm ơn team đã hỗ trợ!")
    assert chat_res["ok"] is True
    detail_after = str(my_page.render_my_ticket_detail(page_ops_env["op1"], t1_id, teams=[{"code": "UI", "label": "UI / Giao diện"}]))
    assert "Cảm ơn team đã hỗ trợ!" in detail_after
    assert "ops-chat-msg-mine" in detail_after

    # Task 1007: kiểm tra pill scope Tôi gửi / Giao cho tôi / Chờ tôi duyệt & nút Tạo trên /ops-incidents
    assert "my-inc-scope" in my_layout_str
    master_assigned, meta_assigned = my_page.render_my_tickets_master(
        page_ops_env["op1"], None, "", None, view_mode="assigned"
    )
    assert meta_assigned["count"] == 1
    assert "Lỗi của op1" in str(master_assigned)

    master_pending, meta_pending = my_page.render_my_tickets_master(
        page_ops_env["op1"], None, "", None, view_mode="pending_approval"
    )
    assert meta_pending["count"] == 0

    monkeypatch.setattr(ops_page, "get_current_ctx", lambda: page_ops_env["admin"])
    monkeypatch.setattr(ops_page, "effective_menus", lambda ctx, engine=None: {"ops_incidents"})
    ops_layout_str = str(ops_page.layout())
    assert "ops-tkt-create-btn" in ops_layout_str
    assert "ops-tkt-scope" in ops_layout_str
