"""Unit tests Bước 1 (Task 1011) — Self-Approve khi trùng người, Rollup %, Cascade Cancel, Triage đủ trường & Chat File."""

from __future__ import annotations

import base64
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select

from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.metadata import (
    metadata,
    recon_notification,
    recon_role,
    recon_user,
    recon_user_role,
)
from app.schemas.errors import ErrorCode
from app.schemas.ops_incident import (
    OpsSupportTicketCreateDTO,
    OpsTicketCommentDTO,
    OpsTicketEscalateDTO,
    OpsTicketTransitionDTO,
    OpsTicketTriageDTO,
    OpsTicketUpdateDTO,
)

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


@pytest.fixture()
def pol_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "polish.db"
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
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

    monkeypatch.setenv("RECON_STORAGE_DIR", str(storage_dir))
    from app.core.config import get_settings

    get_settings.cache_clear()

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


def test_triage_full_fields_and_self_complete_when_same_person(pol_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        create_support_ticket,
        escalate_event_to_ticket,
        record_system_event,
        transition_support_ticket,
        triage_support_ticket,
    )

    # 1. Bug End-user -> Admin triage gắn đủ ngày bắt đầu/hết hạn, người nhận = op1, người duyệt = op1 (trùng), phối hợp = [3]
    r_usr = create_support_ticket(
        pol_env["op1"],
        OpsSupportTicketCreateDTO(title="Lỗi màn hình runs", description="Chi tiết lỗi", priority="P2", page_path="/runs"),
    )
    assert r_usr.ok
    tid = int(r_usr.data["id"])
    d0, d1 = date.today(), date.today() + timedelta(days=3)
    tr = triage_support_ticket(
        pol_env["admin"],
        OpsTicketTriageDTO(
            ticket_id=tid,
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=2,
            collaborator_user_ids=[3],
            start_date=d0,
            due_date=d1,
            status="IN_PROGRESS",
            priority="P1",
            expected_row_version=1,
        ),
    )
    assert tr.ok
    assert tr.data["start_date"] == d0.isoformat()
    assert tr.data["due_date"] == d1.isoformat()
    assert tr.data["approver_user_id"] == 2
    assert len(tr.data["collaborators"]) == 1

    # Vì Assignee == Approver == op1 -> op1 tự hoàn tất thẳng từ IN_PROGRESS -> VERIFIED!
    fin = transition_support_ticket(
        pol_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="VERIFIED", expected_row_version=2),
    )
    assert fin.ok
    assert fin.data["status"] == "VERIFIED"

    # 2. Event log -> escalate gắn đủ ngày & approver khác người (3), op1 KHÔNG được tự duyệt
    ev = record_system_event(event_type="SERVICE_ERROR", summary="Lỗi SQL", page_path="/runs", user_name="op1")
    assert ev is not None
    esc = escalate_event_to_ticket(
        pol_env["admin"],
        OpsTicketEscalateDTO(
            event_id=int(ev),
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=3,
            collaborator_user_ids=[1],
            start_date=d0,
            due_date=d1,
            priority="P2",
        ),
    )
    assert esc.ok
    tid2 = int(esc.data["id"])
    assert esc.data["approver_user_id"] == 3
    bad = transition_support_ticket(
        pol_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid2, to_status="VERIFIED", expected_row_version=1),
    )
    assert not bad.ok and bad.code in (ErrorCode.OPS_INVALID_TRANSITION, ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN)


def test_parent_rollup_avg_and_cascade_cancel(pol_env: dict[str, Any]) -> None:
    from app.schemas.ops_incident import OpsSupportTicketFilterDTO
    from app.services.ops_incident import (
        create_assigned_bug_or_task,
        get_support_ticket_detail,
        list_support_tickets,
        transition_support_ticket,
        update_support_ticket_details,
    )

    p = create_assigned_bug_or_task(
        pol_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Việc Cha Rollup",
            description="Cha",
            ticket_kind="TASK",
            priority="P2",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=3,
            start_date=date.today(),
            due_date=date.today() + timedelta(days=5),
        ),
    )
    assert p.ok
    pid = int(p.data["id"])

    c1 = create_assigned_bug_or_task(
        pol_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Việc Con 1",
            description="Mô tả C1",
            ticket_kind="TASK",
            priority="P2",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=3,
            parent_ticket_id=pid,
        ),
    )
    c2 = create_assigned_bug_or_task(
        pol_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Việc Con 2",
            description="Mô tả C2",
            ticket_kind="TASK",
            priority="P2",
            team_code="BACKEND",
            assignee_user_id=2,
            approver_user_id=3,
            parent_ticket_id=pid,
        ),
    )
    assert c1.ok and c2.ok
    cid1, cid2 = int(c1.data["id"]), int(c2.data["id"])

    # Cập nhật tiến độ c1 = 40%, c2 = 80% -> cha phải = (40+80)/2 = 60%
    assert update_support_ticket_details(
        pol_env["op1"], OpsTicketUpdateDTO(ticket_id=cid1, progress_pct=40, expected_row_version=1)
    ).ok
    assert update_support_ticket_details(
        pol_env["op1"], OpsTicketUpdateDTO(ticket_id=cid2, progress_pct=80, expected_row_version=1)
    ).ok
    p_det = get_support_ticket_detail(pol_env["admin"], pid)
    assert p_det.data["progress_pct"] == 60

    # Hủy việc con 1 -> cha vẫn giữ nguyên trạng thái (TRIAGED), % cha tự tính lại còn 80% (loại con hủy)
    assert transition_support_ticket(
        pol_env["admin"],
        OpsTicketTransitionDTO(ticket_id=cid1, to_status="CANCELLED", cancel_reason="Không cần làm nữa", expected_row_version=2),
    ).ok
    p_det2 = get_support_ticket_detail(pol_env["admin"], pid)
    assert p_det2.data["status"] == "TRIAGED"
    assert p_det2.data["progress_pct"] == 80

    # Hủy việc cha -> tự động cascade hủy luôn việc con 2
    assert transition_support_ticket(
        pol_env["admin"],
        OpsTicketTransitionDTO(
            ticket_id=pid, to_status="CANCELLED", cancel_reason="Hủy toàn bộ đầu việc", expected_row_version=p_det2.data["row_version"]
        ),
    ).ok
    c2_det = get_support_ticket_detail(pol_env["admin"], cid2)
    assert c2_det.data["status"] == "CANCELLED"

    # Phân trang dạng cây: trả 1 việc cha gốc kèm 2 con lồng dưới
    paged = list_support_tickets(pol_env["admin"], OpsSupportTicketFilterDTO(page=1, page_size=20, tree_mode=True))
    assert paged.ok
    roots = [x for x in paged.data["items"] if x.get("parent_ticket_id") is None]
    assert len(roots) == 1 and roots[0]["id"] == pid


def test_ticket_chat_reply_upload_soft_delete_and_silent(pol_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        add_ticket_comment,
        create_assigned_bug_or_task,
        get_support_ticket_detail,
        soft_delete_ticket_comment,
    )

    t = create_assigned_bug_or_task(
        pol_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug Chat Nâng Cao",
            description="Test chat",
            ticket_kind="BUG",
            priority="P2",
            team_code="UI",
            assignee_user_id=2,
            approver_user_id=3,
        ),
    )
    tid = int(t.data["id"])
    with pol_env["engine"].connect() as conn:
        notif_before = len(conn.execute(select(recon_notification)).all())

    b64_png = base64.b64encode(PNG_BYTES).decode("ascii")
    m1 = add_ticket_comment(
        pol_env["op1"],
        OpsTicketCommentDTO(
            ticket_id=tid,
            body="Đính kèm ảnh chụp lỗi",
            attachment_name="bug.png",
            attachment_b64=b64_png,
            silent=True,
        ),
    )
    assert m1.ok
    c1_obj = m1.data["comments"][-1]
    mid1 = int(c1_obj["id"])
    assert c1_obj["attachment_id"] is not None

    m2 = add_ticket_comment(
        pol_env["admin"],
        OpsTicketCommentDTO(
            ticket_id=tid,
            body="Đã nhận ảnh, mình check ngay",
            reply_to_comment_id=mid1,
            silent=True,
        ),
    )
    assert m2.ok
    assert m2.data["comments"][-1]["reply_to_comment_id"] == mid1

    # Im lặng khi silent=True -> không đẻ thêm RECON_NOTIFICATION
    with pol_env["engine"].connect() as conn:
        notif_after = len(conn.execute(select(recon_notification)).all())
    assert notif_after == notif_before

    # Xóa mềm tin nhắn m1 bởi chính op1
    d1 = soft_delete_ticket_comment(pol_env["op1"], comment_id=mid1)
    assert d1.ok
    det = get_support_ticket_detail(pol_env["admin"], tid)
    cmts = {int(c["id"]): c for c in det.data["comments"]}
    assert cmts[mid1]["is_deleted"] is True
