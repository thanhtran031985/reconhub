"""Unit tests Bước 1 (Task 1007) — 4 Tabs Detail Card, Role-based Action Bar, Checklist, Sub-tasks & Modals."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.metadata import metadata, recon_role, recon_user, recon_user_role
from app.schemas.ops_incident import (
    OpsChecklistItemDTO,
    OpsExtensionRequestDTO,
    OpsSupportTicketCreateDTO,
    OpsTicketTransitionDTO,
)


@pytest.fixture()
def ui_wf_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "ui_wf.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    metadata.create_all(eng)
    now = utc_now_naive()

    with eng.begin() as conn:
        for uid, uname, fname in (
            (1, "admin", "Quản trị viên"),
            (2, "op1", "Operator 1"),
            (3, "op2", "Operator 2"),
            (4, "lead", "Team Lead"),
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
                CREATED_BY="sys",
                CREATED_AT=now,
                UPDATED_BY="sys",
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
                CREATED_BY="sys",
                CREATED_AT=now,
                UPDATED_BY="sys",
                UPDATED_AT=now,
            )
        )
        conn.execute(recon_user_role.insert().values(USER_ID=1, ROLE_ID=1, ASSIGNED_BY="sys", CREATED_AT=now))
        for uid in (2, 3, 4):
            conn.execute(recon_user_role.insert().values(USER_ID=uid, ROLE_ID=2, ASSIGNED_BY="sys", CREATED_AT=now))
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
        "op2": Ctx(user_id=3, username="op2", full_name="Operator 2", roles=[Role.OPERATOR]),
        "lead": Ctx(user_id=4, username="lead", full_name="Team Lead", roles=[Role.OPERATOR]),
    }


def _walk_ids(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk_ids(item))
        return out
    nid = getattr(node, "id", None)
    if nid is not None:
        out.append(nid)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk_ids(children))
    return out


def test_render_4_tabs_overdue_role_actions_and_anti_self_approval(ui_wf_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        add_checklist_item,
        create_assigned_bug_or_task,
        request_due_extension,
        transition_support_ticket,
    )
    from app.ui.components.ops_ticket_view import build_bug_workflow_modals, render_ticket_detail_card

    past_due = date.today() - timedelta(days=2)
    parent_res = create_assigned_bug_or_task(
        ui_wf_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug quá hạn cần xử lý",
            description="Chi tiết bug quá hạn.",
            ticket_kind="BUG",
            priority="P1",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=4,
            collaborator_ids=[3],
            start_date=past_due - timedelta(days=3),
            due_date=past_due,
        ),
    )
    assert parent_res.ok
    tid = int(parent_res.data["id"])

    # Tạo checklist, sub-task & extension request, chuyển sang PENDING_APPROVAL
    assert add_checklist_item(ui_wf_env["op1"], OpsChecklistItemDTO(ticket_id=tid, title="Kiểm tra log SQL")).ok
    sub_res = create_assigned_bug_or_task(
        ui_wf_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Sub-task kiểm tra index",
            description="Sub-task con.",
            ticket_kind="BUG",
            parent_ticket_id=tid,
            assignee_user_id=3,
            approver_user_id=2,
        ),
    )
    assert sub_res.ok
    assert transition_support_ticket(
        ui_wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="IN_PROGRESS", progress_pct=65, expected_row_version=1),
    ).ok
    assert request_due_extension(
        ui_wf_env["op1"],
        OpsExtensionRequestDTO(
            ticket_id=tid,
            requested_due_date=date.today() + timedelta(days=5),
            reason="Cần thêm thời gian kiểm chứng dữ liệu tháng 12",
        ),
    ).ok
    assert transition_support_ticket(
        ui_wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="PENDING_APPROVAL", progress_pct=100, expected_row_version=2),
    ).ok

    teams = [{"code": "BACKEND", "label": "Backend / Nghiệp vụ"}]
    users = [
        {"id": 1, "username": "admin", "full_name": "Admin"},
        {"id": 2, "username": "op1", "full_name": "Op 1"},
        {"id": 3, "username": "op2", "full_name": "Op 2"},
        {"id": 4, "username": "lead", "full_name": "Team Lead"},
    ]

    # Render dưới góc nhìn Assignee op1 khi PENDING_APPROVAL: KHÔNG được thấy nút Phê duyệt / Trả lại
    op1_card = render_ticket_detail_card(
        ui_wf_env["op1"],
        tid,
        teams=teams,
        users=users,
        allow_admin_triage=False,
        action_prefix="my-inc",
    )
    op1_str = str(op1_card)
    assert "Tổng quan & Chat" in op1_str
    assert "Checklist" in op1_str
    assert "Công việc con" in op1_str
    assert "Lịch sử" in op1_str
    assert "Quá hạn" in op1_str
    assert "Kiểm tra log SQL" in op1_str
    assert "Sub-task kiểm tra index" in op1_str
    assert "my-inc-act-approve" not in op1_str
    assert "my-inc-act-open-reject" not in op1_str
    assert "my-inc-ext-approve-btn" not in op1_str

    # Render dưới góc nhìn Approver lead: thấy nút Phê duyệt, Trả lại và Duyệt gia hạn!
    lead_card = render_ticket_detail_card(
        ui_wf_env["lead"],
        tid,
        teams=teams,
        users=users,
        allow_admin_triage=False,
        action_prefix="my-inc",
    )
    lead_str = str(lead_card)
    assert "my-inc-act-approve" in lead_str
    assert "my-inc-act-open-reject" in lead_str
    assert "my-inc-ext-approve-btn" in lead_str

    # Modals static builder không dùng suffix -body / -header / -title (CAND-UI-004)
    modals_tree = build_bug_workflow_modals("my-inc", teams=teams, users=users)
    ids = _walk_ids(modals_tree)
    for sid in ids:
        if isinstance(sid, str):
            assert not sid.endswith(("-body", "-header", "-title")), f"Vi phạm CAND-UI-004: {sid}"


def test_ui_action_dispatchers(ui_wf_env: dict[str, Any]) -> None:
    from app.ui.components.ops_ticket_view import (
        checklist_add_action,
        checklist_delete_action,
        checklist_toggle_action,
        create_bug_or_subtask_action,
        execute_bug_transition_action,
        extension_request_action,
        extension_review_action,
        transfer_approver_action,
    )

    created = create_bug_or_subtask_action(
        ui_wf_env["admin"],
        title="Giao xử lý Bug E2E",
        description="Mô tả lỗi giao từ Modal",
        ticket_kind="BUG",
        priority="P2",
        team_code="UI",
        assignee_user_id="2",
        approver_user_id="4",
        collaborator_ids=["3"],
        start_date=date.today().isoformat(),
        due_date=(date.today() + timedelta(days=3)).isoformat(),
    )
    assert created["ok"] is True, created["message"]
    tid = int(created["ticket"]["id"])

    add_chk = checklist_add_action(ui_wf_env["op1"], ticket_id=tid, title="Bước 1")
    assert add_chk["ok"] is True
    item_id = int(add_chk["ticket"]["checklist"][0]["id"])
    assert checklist_toggle_action(ui_wf_env["op1"], item_id=item_id, is_done=True)["ok"] is True
    assert checklist_delete_action(ui_wf_env["op1"], item_id=item_id)["ok"] is True

    ext = extension_request_action(
        ui_wf_env["op1"],
        ticket_id=tid,
        requested_due_date=(date.today() + timedelta(days=6)).isoformat(),
        reason="Cần thêm thời gian test",
    )
    assert ext["ok"] is True
    ext_id = int(ext["extension"]["id"])
    assert extension_review_action(
        ui_wf_env["lead"], ext_req_id=ext_id, decision="APPROVED", review_note="OK"
    )["ok"] is True

    tr = transfer_approver_action(
        ui_wf_env["admin"], ticket_id=tid, new_approver_user_id="3", reason="Đổi người duyệt"
    )
    assert tr["ok"] is True

    t1 = execute_bug_transition_action(
        ui_wf_env["op1"], ticket_id=tid, to_status="IN_PROGRESS", expected_row_version=3
    )
    assert t1["ok"] is True
