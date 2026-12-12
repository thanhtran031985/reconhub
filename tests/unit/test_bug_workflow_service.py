"""Unit tests Bước 2 (Task 1006) — Service State Machine, Chống tự duyệt, Sub-task, Checklist, Gia hạn & ACL."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine, select

from app.core.context import Ctx, Role
from app.core.time import utc_now_naive
from app.db.metadata import (
    metadata,
    recon_audit_log,
    recon_notification,
    recon_role,
    recon_support_comment,
    recon_support_event,
    recon_support_ext_req,
    recon_user,
    recon_user_role,
)
from app.schemas.errors import ErrorCode
from app.schemas.ops_incident import (
    OpsApproverTransferDTO,
    OpsChecklistItemDTO,
    OpsChecklistToggleDTO,
    OpsCommentUpdateDTO,
    OpsExtensionRequestDTO,
    OpsExtensionReviewDTO,
    OpsSupportTicketCreateDTO,
    OpsSupportTicketFilterDTO,
    OpsTicketCommentDTO,
    OpsTicketTransitionDTO,
    OpsTicketUpdateDTO,
)


@pytest.fixture()
def wf_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    db_path = tmp_path / "test_bug_wf.db"
    eng = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
    )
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
                NAME="Quản trị viên",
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
                NAME="Người vận hành",
                IS_SYSTEM="Y",
                IS_ACTIVE="Y",
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_BY="system",
                UPDATED_AT=now,
            )
        )
        conn.execute(recon_user_role.insert().values(USER_ID=1, ROLE_ID=1, ASSIGNED_BY="system", ASSIGNED_AT=now, CREATED_AT=now))
        for uid in (2, 3, 4):
            conn.execute(recon_user_role.insert().values(USER_ID=uid, ROLE_ID=2, ASSIGNED_BY="system", ASSIGNED_AT=now, CREATED_AT=now))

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


def test_create_assigned_self_approval_forbidden_and_happy_path(wf_env: dict[str, Any]) -> None:
    from app.services.ops_incident import create_assigned_bug_or_task, list_support_tickets

    # Tự giao cho chính mình mà không chọn approver khác -> OPS_SELF_APPROVAL_FORBIDDEN
    self_bad = create_assigned_bug_or_task(
        wf_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Bug tự giao thiếu người duyệt",
            description="Không được phép tự duyệt phiếu của mình.",
            ticket_kind="BUG",
            assignee_user_id=2,
            start_date=date(2026, 12, 12),
            due_date=date(2026, 12, 15),
        ),
    )
    assert not self_bad.ok
    assert self_bad.code == ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN

    # Chọn lead (4) làm approver, collab op2 (3) -> thành công
    ok_res = create_assigned_bug_or_task(
        wf_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Tối ưu SQL Report Studio",
            description="Giao việc tối ưu câu query Oracle.",
            ticket_kind="TASK",
            priority="P2",
            assignee_user_id=2,
            approver_user_id=4,
            collaborator_ids=[3],
            start_date=date(2026, 12, 12),
            due_date=date(2026, 12, 18),
        ),
    )
    assert ok_res.ok, ok_res.message
    t = ok_res.data
    assert t["ticket_kind"] == "TASK"
    assert t["approver_user_id"] == 4
    assert t["original_due_date"] == "2026-12-18"
    assert t["due_date"] == "2026-12-18"
    assert [c["user_id"] for c in t["collaborators"]] == [3]

    # Collaborator op2 thấy trong scope="assigned"
    op2_assigned = list_support_tickets(wf_env["op2"], OpsSupportTicketFilterDTO(view_mode="assigned"))
    assert op2_assigned.ok
    assert any(x["id"] == t["id"] for x in op2_assigned.data["items"])


def test_task_vs_bug_acl_anti_idor(wf_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        create_assigned_bug_or_task,
        get_support_ticket_detail,
        list_support_tickets,
    )

    # op1 tạo TASK nội bộ với op2 (không có admin tham gia)
    task_res = create_assigned_bug_or_task(
        wf_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Task nội bộ op1 -> op2",
            description="Công việc riêng giữa op1 và op2.",
            ticket_kind="TASK",
            assignee_user_id=3,
            approver_user_id=2,
        ),
    )
    assert task_res.ok
    task_id = int(task_res.data["id"])

    # Admin KHÔNG tham gia vào TASK -> bị chặn xem chi tiết & danh sách
    adm_detail = get_support_ticket_detail(wf_env["admin"], task_id)
    assert adm_detail.code == ErrorCode.FORBIDDEN
    adm_list = list_support_tickets(wf_env["admin"], OpsSupportTicketFilterDTO(view_mode="all"))
    assert all(x["id"] != task_id for x in adm_list.data["items"])

    # Ngược lại BUG do op1 tạo gửi op2 -> Admin vẫn xem được để điều phối team
    bug_res = create_assigned_bug_or_task(
        wf_env["op1"],
        OpsSupportTicketCreateDTO(
            title="Bug hệ thống op1 -> op2",
            description="Bug cần admin nắm để điều phối.",
            ticket_kind="BUG",
            assignee_user_id=3,
            approver_user_id=2,
        ),
    )
    assert bug_res.ok
    bug_id = int(bug_res.data["id"])
    assert get_support_ticket_detail(wf_env["admin"], bug_id).ok


def test_subtask_depth_5_cycle_and_independent_completion(wf_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        create_assigned_bug_or_task,
        get_support_ticket_detail,
        transition_support_ticket,
        update_support_ticket_details,
    )

    parent_id: int | None = None
    created_ids: list[int] = []
    for level in range(1, 6):
        res = create_assigned_bug_or_task(
            wf_env["admin"],
            OpsSupportTicketCreateDTO(
                title=f"Công việc cấp {level}",
                description=f"Mô tả cấp {level}",
                ticket_kind="BUG",
                parent_ticket_id=parent_id,
                assignee_user_id=2,
                approver_user_id=1,
            ),
        )
        assert res.ok, f"Level {level} failed: {res.message}"
        parent_id = int(res.data["id"])
        created_ids.append(parent_id)

    # Cấp 6 bị chặn OPS_PARENT_CYCLE_DETECTED
    lvl6 = create_assigned_bug_or_task(
        wf_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Công việc cấp 6 vượt ngưỡng",
            description="Không được tạo cấp 6",
            ticket_kind="BUG",
            parent_ticket_id=parent_id,
            assignee_user_id=2,
            approver_user_id=1,
        ),
    )
    assert not lvl6.ok
    assert lvl6.code == ErrorCode.OPS_PARENT_CYCLE_DETECTED

    # Cố gắn parent của cấp 1 trỏ về cấp 3 (cycle) -> OPS_PARENT_CYCLE_DETECTED
    cyc = update_support_ticket_details(
        wf_env["admin"],
        OpsTicketUpdateDTO(
            ticket_id=created_ids[0],
            parent_ticket_id=created_ids[2],
            expected_row_version=1,
        ),
    )
    assert not cyc.ok
    assert cyc.code == ErrorCode.OPS_PARENT_CYCLE_DETECTED

    # Hoàn thành sub-task cấp 2 không tự đóng cha cấp 1
    child_id = created_ids[1]
    assert transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=child_id, to_status="IN_PROGRESS", expected_row_version=1),
    ).ok
    assert transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=child_id, to_status="PENDING_APPROVAL", expected_row_version=2),
    ).ok
    assert transition_support_ticket(
        wf_env["admin"],
        OpsTicketTransitionDTO(ticket_id=child_id, to_status="VERIFIED", expected_row_version=3),
    ).ok
    parent_detail = get_support_ticket_detail(wf_env["admin"], created_ids[0])
    assert parent_detail.data["status"] == "TRIAGED"


def test_full_transition_lifecycle_reject_void_immutability_and_concurrency(wf_env: dict[str, Any]) -> None:
    from app.services.ops_incident import (
        create_assigned_bug_or_task,
        transition_support_ticket,
        update_support_ticket_details,
    )

    res = create_assigned_bug_or_task(
        wf_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Bug tính tổng Excel lệch Decimal",
            description="Sai số phần thập phân.",
            ticket_kind="BUG",
            assignee_user_id=2,
            approver_user_id=4,
            start_date=date(2026, 12, 12),
            due_date=date(2026, 12, 16),
        ),
    )
    assert res.ok
    tid = int(res.data["id"])

    # Bắt đầu xử lý (v=1 -> v=2)
    t1 = transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="IN_PROGRESS", progress_pct=30, expected_row_version=1),
    )
    assert t1.ok and t1.data["row_version"] == 2

    # BLOCKED thiếu lý do -> VALIDATION_ERROR; có lý do -> v=3
    b_bad = transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="BLOCKED", expected_row_version=2),
    )
    assert b_bad.code == ErrorCode.VALIDATION_ERROR
    b_ok = transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(
            ticket_id=tid,
            to_status="BLOCKED",
            blocked_reason="Thiếu quyền đọc bảng nguồn",
            expected_row_version=2,
        ),
    )
    assert b_ok.ok and b_ok.data["row_version"] == 3

    # Gửi nghiệm thu PENDING_APPROVAL (v=3 -> v=4)
    sub = transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(
            ticket_id=tid,
            to_status="PENDING_APPROVAL",
            progress_pct=90,
            fix_guide="Đã ép Decimal(str(val)).",
            expected_row_version=3,
        ),
    )
    assert sub.ok and sub.data["row_version"] == 4

    # Assignee op1 cố tự duyệt -> OPS_SELF_APPROVAL_FORBIDDEN
    self_app = transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="VERIFIED", expected_row_version=4),
    )
    assert self_app.code == ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN

    # Người tạo sửa title khi đang PENDING_APPROVAL -> tự VOID về IN_PROGRESS (v=4 -> v=5)
    edited = update_support_ticket_details(
        wf_env["admin"],
        OpsTicketUpdateDTO(
            ticket_id=tid,
            title="Bug tính tổng Excel lệch Decimal (đã cập nhật phạm vi)",
            expected_row_version=4,
        ),
    )
    assert edited.ok
    assert edited.data["status"] == "IN_PROGRESS"
    assert edited.data["row_version"] == 5

    # Gửi lại nghiệm thu (v=5 -> v=6)
    sub2 = transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="PENDING_APPROVAL", expected_row_version=5),
    )
    assert sub2.ok and sub2.data["row_version"] == 6

    # Lead từ chối thiếu note -> VALIDATION_ERROR; có note -> IN_PROGRESS (v=6 -> v=7)
    rej_bad = transition_support_ticket(
        wf_env["lead"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="IN_PROGRESS", expected_row_version=6),
    )
    assert rej_bad.code == ErrorCode.VALIDATION_ERROR
    rej_ok = transition_support_ticket(
        wf_env["lead"],
        OpsTicketTransitionDTO(
            ticket_id=tid,
            to_status="IN_PROGRESS",
            reject_note="Cần bổ sung unit test số âm",
            expected_row_version=6,
        ),
    )
    assert rej_ok.ok and rej_ok.data["row_version"] == 7

    # Gửi lại (v=7 -> v=8) + Xung đột ROW_VERSION + Duyệt VERIFIED (v=8 -> v=9) + CLOSED (v=9 -> v=10)
    assert transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="PENDING_APPROVAL", expected_row_version=7),
    ).ok
    stale = transition_support_ticket(
        wf_env["lead"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="VERIFIED", expected_row_version=7),
    )
    assert stale.code == ErrorCode.STALE_DATA

    ver = transition_support_ticket(
        wf_env["lead"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="VERIFIED", expected_row_version=8),
    )
    assert ver.ok
    assert ver.data["progress_pct"] == 100
    assert ver.data["completed_at"] is not None

    cls_res = transition_support_ticket(
        wf_env["admin"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="CLOSED", expected_row_version=9),
    )
    assert cls_res.ok and cls_res.data["status"] == "CLOSED"

    # Phiếu đã CLOSED bất biến
    mut_closed = update_support_ticket_details(
        wf_env["admin"],
        OpsTicketUpdateDTO(ticket_id=tid, title="Sửa sau đóng", expected_row_version=10),
    )
    assert mut_closed.code == ErrorCode.OPS_INVALID_TRANSITION


def test_due_extension_assignee_guard_checklist_approver_transfer_and_comment_window(
    wf_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.ops_incident import (
        add_checklist_item,
        add_ticket_comment,
        create_assigned_bug_or_task,
        delete_checklist_item,
        edit_ticket_comment,
        get_support_ticket_detail,
        request_due_extension,
        review_due_extension,
        toggle_checklist_item,
        transfer_ticket_approver,
        update_support_ticket_details,
    )

    eng = wf_env["engine"]
    res = create_assigned_bug_or_task(
        wf_env["admin"],
        OpsSupportTicketCreateDTO(
            title="Task gia hạn & checklist",
            description="Kiểm thử gia hạn deadline.",
            ticket_kind="BUG",
            assignee_user_id=2,
            approver_user_id=4,
            start_date=date(2026, 12, 12),
            due_date=date(2026, 12, 15),
        ),
    )
    tid = int(res.data["id"])

    # Assignee không được sửa trực tiếp DUE_DATE -> FORBIDDEN
    direct_due = update_support_ticket_details(
        wf_env["op1"],
        OpsTicketUpdateDTO(ticket_id=tid, due_date=date(2026, 12, 20), expected_row_version=1),
    )
    assert direct_due.code == ErrorCode.FORBIDDEN

    # Xin gia hạn ngày <= hiện tại -> VALIDATION_ERROR
    bad_ext = request_due_extension(
        wf_env["op1"],
        OpsExtensionRequestDTO(ticket_id=tid, requested_due_date=date(2026, 12, 15), reason="Xin thêm ngày"),
    )
    assert bad_ext.code == ErrorCode.VALIDATION_ERROR

    # Xin gia hạn hợp lệ + chặn 2 PENDING song song
    ext1 = request_due_extension(
        wf_env["op1"],
        OpsExtensionRequestDTO(
            ticket_id=tid,
            requested_due_date=date(2026, 12, 20),
            reason="Chờ dữ liệu đối soát thực tế từ đơn vị",
        ),
    )
    assert ext1.ok
    ext_id = int(ext1.data["id"])

    ext_dup = request_due_extension(
        wf_env["op1"],
        OpsExtensionRequestDTO(ticket_id=tid, requested_due_date=date(2026, 12, 22), reason="Xin tiếp lần 2"),
    )
    assert ext_dup.code == ErrorCode.OPS_PENDING_EXTENSION_EXISTS

    # Người xin không thể tự duyệt gia hạn
    self_rev = review_due_extension(
        wf_env["op1"],
        OpsExtensionReviewDTO(ext_req_id=ext_id, decision="APPROVED"),
    )
    assert self_rev.code == ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN

    # Approver duyệt gia hạn -> DUE_DATE đổi thành 2026-12-20, ORIGINAL_DUE_DATE giữ 2026-12-15
    rev_ok = review_due_extension(
        wf_env["lead"],
        OpsExtensionReviewDTO(ext_req_id=ext_id, decision="APPROVED", review_note="Đồng ý lùi hạn"),
    )
    assert rev_ok.ok
    detail = get_support_ticket_detail(wf_env["admin"], tid).data
    assert detail["due_date"] == "2026-12-20"
    assert detail["original_due_date"] == "2026-12-15"

    # Checklist CRUD
    chk = add_checklist_item(wf_env["op1"], OpsChecklistItemDTO(ticket_id=tid, title="Chạy pytest unit"))
    assert chk.ok
    item_id = int(chk.data["checklist"][0]["id"])
    toggled = toggle_checklist_item(wf_env["op1"], OpsChecklistToggleDTO(item_id=item_id, is_done=True))
    assert toggled.ok and toggled.data["checklist"][0]["is_done"] is True
    assert toggled.data["checklist"][0]["done_by"] == "op1"
    deleted = delete_checklist_item(wf_env["op1"], item_id)
    assert deleted.ok and deleted.data["checklist"] == []

    # Chuyển người duyệt -> cấm chuyển sang Assignee; hợp lệ chuyển sang op2 (3)
    tr_bad = transfer_ticket_approver(
        wf_env["admin"],
        OpsApproverTransferDTO(ticket_id=tid, new_approver_user_id=2, reason="Thử sai"),
    )
    assert tr_bad.code == ErrorCode.OPS_SELF_APPROVAL_FORBIDDEN
    tr_ok = transfer_ticket_approver(
        wf_env["admin"],
        OpsApproverTransferDTO(ticket_id=tid, new_approver_user_id=3, reason="Lead nghỉ phép"),
    )
    assert tr_ok.ok and tr_ok.data["approver_user_id"] == 3

    # Comment sửa trong 15 phút & bị khóa sau 15 phút
    cmt_res = add_ticket_comment(wf_env["op1"], OpsTicketCommentDTO(ticket_id=tid, body="Bình luận ban đầu"))
    assert cmt_res.ok
    cmt_id = int(cmt_res.data["comments"][0]["id"])
    edited_cmt = edit_ticket_comment(wf_env["op1"], OpsCommentUpdateDTO(comment_id=cmt_id, body="Đã sửa nội dung"))
    assert edited_cmt.ok and edited_cmt.data["comments"][0]["body"] == "Đã sửa nội dung"

    # Người khác sửa -> FORBIDDEN
    other_cmt = edit_ticket_comment(wf_env["op2"], OpsCommentUpdateDTO(comment_id=cmt_id, body="Sửa hộ"))
    assert other_cmt.code == ErrorCode.FORBIDDEN

    # Quá 15 phút -> FORBIDDEN
    with eng.begin() as conn:
        old_at = utc_now_naive() - timedelta(minutes=20)
        conn.execute(
            recon_support_comment.update()
            .where(recon_support_comment.c.ID == cmt_id)
            .values(CREATED_AT=old_at)
        )
    expired_cmt = edit_ticket_comment(wf_env["op1"], OpsCommentUpdateDTO(comment_id=cmt_id, body="Sửa trễ"))
    assert expired_cmt.code == ErrorCode.FORBIDDEN

    # Verify audit, event log, ext_req, post-commit notifications populated
    with eng.connect() as conn:
        evts = conn.execute(select(recon_support_event).where(recon_support_event.c.TICKET_ID == tid)).all()
        exts = conn.execute(select(recon_support_ext_req).where(recon_support_ext_req.c.TICKET_ID == tid)).all()
        audits = conn.execute(select(recon_audit_log)).all()
        notifs = conn.execute(select(recon_notification)).all()
    assert len(evts) >= 5
    assert len(exts) == 1
    assert len(audits) >= 5
    assert len(notifs) >= 2


def test_post_commit_notify_and_list_no_n_plus_1(
    wf_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import event

    import app.services.ops_incident as ops_svc
    from app.services.ops_incident import (
        create_assigned_bug_or_task,
        list_support_tickets,
        transition_support_ticket,
    )

    eng = wf_env["engine"]
    seen_committed_status: list[str] = []
    real_notify = ops_svc.notify_user

    def _spy_notify(engine: Any, username: str, *args: Any, **kwargs: Any) -> Any:
        # Đọc bằng connection mới hoàn toàn — chỉ thấy VERIFIED nếu transaction đã commit trước notify_user
        with eng.connect() as chk_conn:
            st_rows = chk_conn.exec_driver_sql("SELECT STATUS FROM RECON_SUPPORT_TICKET").fetchall()
            seen_committed_status.extend(str(r[0]) for r in st_rows)
        return real_notify(engine, username, *args, **kwargs)

    monkeypatch.setattr(ops_svc, "notify_user", _spy_notify)

    created_ids: list[int] = []
    for i in range(6):
        r = create_assigned_bug_or_task(
            wf_env["admin"],
            OpsSupportTicketCreateDTO(
                title=f"Bug batch {i}",
                description=f"Mô tả {i}",
                ticket_kind="BUG",
                assignee_user_id=2,
                approver_user_id=4,
            ),
        )
        assert r.ok
        created_ids.append(int(r.data["id"]))

    tid = created_ids[0]
    assert transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="IN_PROGRESS", expected_row_version=1),
    ).ok
    assert transition_support_ticket(
        wf_env["op1"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="PENDING_APPROVAL", expected_row_version=2),
    ).ok
    seen_committed_status.clear()
    assert transition_support_ticket(
        wf_env["lead"],
        OpsTicketTransitionDTO(ticket_id=tid, to_status="VERIFIED", expected_row_version=3),
    ).ok
    assert "VERIFIED" in seen_committed_status

    # Đo số lượng SQL SELECT khi liệt kê 6 ticket (không phát sinh O(N) query per ticket)
    sql_count = 0

    def _before_exec(*_args: Any, **_kwargs: Any) -> None:
        nonlocal sql_count
        sql_count += 1

    event.listen(eng, "before_cursor_execute", _before_exec)
    try:
        res = list_support_tickets(wf_env["admin"], OpsSupportTicketFilterDTO(view_mode="all"))
        assert res.ok and len(res.data["items"]) == 6
    finally:
        event.remove(eng, "before_cursor_execute", _before_exec)

    assert sql_count <= 10, f"N+1 detected in list_support_tickets: {sql_count} queries for 6 rows"
