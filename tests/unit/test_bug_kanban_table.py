"""Unit tests Bước 1 (Task 1008) — Server-side Pagination, Bảng tổng hợp & Kanban State Machine Guard."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine

from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.metadata import metadata, recon_role, recon_user, recon_user_role
from app.schemas.errors import ErrorCode
from app.schemas.ops_incident import OpsSupportTicketCreateDTO, OpsSupportTicketFilterDTO


@pytest.fixture()
def kb_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "kanban_tbl.db"
    eng = create_engine(f"sqlite:///{db_path.as_posix()}", connect_args={"check_same_thread": False})
    metadata.create_all(eng)
    now = utc_now_naive()

    with eng.begin() as conn:
        for uid, uname, fname in (
            (1, "admin", "Quản trị viên"),
            (2, "op1", "Operator 1"),
            (3, "lead", "Team Lead"),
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
        "lead": Ctx(user_id=3, username="lead", full_name="Team Lead", roles=[Role.OPERATOR]),
    }


def test_server_side_pagination_order_no_overlap(kb_env: dict[str, Any]) -> None:
    from app.services.ops_incident import create_assigned_bug_or_task, list_support_tickets

    for idx in range(25):
        res = create_assigned_bug_or_task(
            kb_env["admin"],
            OpsSupportTicketCreateDTO(
                title=f"Bug phân trang #{idx:02d}",
                description="Kiểm tra phân trang 20 dòng ổn định.",
                ticket_kind="BUG",
                priority="P2",
                team_code="BACKEND",
                assignee_user_id=2,
                approver_user_id=3,
                start_date=date.today(),
                due_date=date.today() + timedelta(days=2),
            ),
        )
        assert res.ok

    p1 = list_support_tickets(kb_env["admin"], OpsSupportTicketFilterDTO(page=1, page_size=20))
    p2 = list_support_tickets(kb_env["admin"], OpsSupportTicketFilterDTO(page=2, page_size=20))
    assert p1.ok and p2.ok
    assert p1.data["total"] == 25
    assert p1.data["total_pages"] == 2
    assert len(p1.data["items"]) == 20
    assert len(p2.data["items"]) == 5

    ids1 = [x["id"] for x in p1.data["items"]]
    ids2 = [x["id"] for x in p2.data["items"]]
    assert set(ids1).isdisjoint(set(ids2))
    assert len(set(ids1) | set(ids2)) == 25


def test_render_table_and_kanban_views_and_dnd_guard(kb_env: dict[str, Any]) -> None:
    from app.schemas.ops_incident import OpsTicketTransitionDTO
    from app.services.ops_incident import create_assigned_bug_or_task, transition_support_ticket
    from app.ui.components.ops_ticket_view import (
        KANBAN_COLUMNS,
        handle_kanban_drop_transition,
        render_tickets_kanban_board,
        render_tickets_table_view,
    )

    t1 = create_assigned_bug_or_task(
        kb_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug Kanban Cột 1",
            description="Kiểm tra hiển thị Kanban.",
            ticket_kind="BUG",
            priority="P1",
            team_code="UI",
            assignee_user_id=2,
            approver_user_id=3,
            start_date=date.today() - timedelta(days=3),
            due_date=date.today() - timedelta(days=1),
        ),
    )
    assert t1.ok
    tid = int(t1.data["id"])

    tbl_node, tbl_meta = render_tickets_table_view(
        kb_env["admin"],
        team_code=None,
        status=None,
        source=None,
        search="",
        view_mode="all",
        due_scope=None,
        page=1,
        page_size=20,
    )
    assert tbl_meta["total"] == 1
    tbl_str = str(tbl_node)
    assert "Bug Kanban Cột 1" in tbl_str
    assert "Quá hạn" in tbl_str

    kb_node, kb_meta = render_tickets_kanban_board(
        kb_env["admin"],
        team_code=None,
        status=None,
        source=None,
        search="",
        view_mode="all",
        due_scope=None,
    )
    assert kb_meta["count"] == 1
    assert len(KANBAN_COLUMNS) == 5
    kb_str = str(kb_node)
    assert "ops-kanban-board" in kb_str
    assert "Bug Kanban Cột 1" in kb_str
    assert "Mới / Đã phân loại" in kb_str

    # 1. Drag hợp lệ: TRIAGED -> IN_PROGRESS
    mv1 = handle_kanban_drop_transition(
        kb_env["op1"],
        ticket_id=tid,
        from_status="TRIAGED",
        target_status="IN_PROGRESS",
        row_version=1,
    )
    assert mv1["action"] == "done" and mv1["ok"] is True

    # 2. Drag sang BLOCKED -> yêu cầu mở modal nhập blocked_reason
    mv_blk = handle_kanban_drop_transition(
        kb_env["op1"],
        ticket_id=tid,
        from_status="IN_PROGRESS",
        target_status="BLOCKED",
        row_version=2,
    )
    assert mv_blk["action"] == "open_reason_modal" and mv_blk["mode"] == "BLOCKED"

    # 3. Assignee cố kéo thẳng sang VERIFIED (tự duyệt / nhảy cóc) -> bị backend từ chối!
    mv_bypass = handle_kanban_drop_transition(
        kb_env["op1"],
        ticket_id=tid,
        from_status="IN_PROGRESS",
        target_status="VERIFIED",
        row_version=2,
    )
    assert mv_bypass["ok"] is False

    # 4. Đưa sang PENDING_APPROVAL rồi Approver kéo về IN_PROGRESS -> yêu cầu mở modal reject_note
    assert transition_support_ticket(
        kb_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="PENDING_APPROVAL", expected_row_version=2),
    ).ok
    mv_rej = handle_kanban_drop_transition(
        kb_env["lead"],
        ticket_id=tid,
        from_status="PENDING_APPROVAL",
        target_status="IN_PROGRESS",
        row_version=3,
    )
    assert mv_rej["action"] == "open_reason_modal" and mv_rej["mode"] == "REJECT_APPROVAL"

    # Assignee cố kéo từ PENDING_APPROVAL sang VERIFIED -> OPS_SELF_APPROVAL_FORBIDDEN
    mv_self = handle_kanban_drop_transition(
        kb_env["op1"],
        ticket_id=tid,
        from_status="PENDING_APPROVAL",
        target_status="VERIFIED",
        row_version=3,
    )
    assert mv_self["ok"] is False
    assert mv_self["code"] == ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN
