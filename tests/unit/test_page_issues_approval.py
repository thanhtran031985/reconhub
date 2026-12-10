from __future__ import annotations

import ast
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import dash
import pytest
from sqlalchemy import create_engine, select

from app.core.auth import hash_password
from app.core.config import get_settings
from app.core.context import Ctx, Role
from app.db.metadata import (
    metadata,
    recon_data_source,
    recon_issue,
    recon_result_row,
    recon_run,
    recon_template,
    recon_user,
)
from app.schemas.approval import ApprovalPolicySaveDTO, ApprovalPolicyStepDTO
from app.services.approval_workflow import save_policy_with_steps
from app.services.issue import ensure_default_reasons
from app.ui.pages import issues as issues_page

REPO_ROOT = Path(__file__).resolve().parents[2]
ISSUES_PAGE_PATH = REPO_ROOT / "app" / "ui" / "pages" / "issues.py"

_HEX_COLOR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b")
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def _find_by_id(comp: Any, target_id: Any) -> Any:
    if getattr(comp, "id", None) == target_id:
        return comp
    children = getattr(comp, "children", None)
    if isinstance(children, (list, tuple)):
        for c in children:
            found = _find_by_id(c, target_id)
            if found is not None:
                return found
    elif children is not None:
        return _find_by_id(children, target_id)
    return None


def _collect_texts(comp: Any, out: list[str]) -> None:
    if isinstance(comp, str):
        out.append(comp)
        return
    title = getattr(comp, "title", None)
    if isinstance(title, str) and title:
        out.append(title)
    children = getattr(comp, "children", None)
    if isinstance(children, (list, tuple)):
        for c in children:
            _collect_texts(c, out)
    elif children is not None:
        _collect_texts(children, out)


def _mock_callback_ctx(prop_id: str, value: Any = 1, triggered_id: Any = None) -> Any:
    tid = triggered_id if triggered_id is not None else prop_id.split(".")[0]
    return type(
        "MockDashCtx",
        (),
        {
            "triggered": [{"prop_id": prop_id, "value": value}],
            "triggered_id": tid,
        },
    )()


@pytest.fixture
def issues_approval_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "issues_approval_ui.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("RECON_DB_URL", db_url)
    monkeypatch.setenv("RECON_SECRET_KEY", "super-secret-issues-approval-test")
    get_settings.cache_clear()

    engine = create_engine(db_url)
    metadata.create_all(engine)

    from tests.conftest import seed_perm_basics

    seed_perm_basics(engine)
    now = datetime.now(timezone.utc).replace(tzinfo=None)

    with engine.begin() as conn:
        u_admin = conn.execute(
            recon_user.insert().values(
                ID=1,
                USERNAME="admin_wf",
                FULL_NAME="Admin Workflow",
                PASSWORD_HASH=hash_password("pw123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="system",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]
        u_op = conn.execute(
            recon_user.insert().values(
                ID=10,
                USERNAME="op_maker",
                FULL_NAME="Operator Maker",
                PASSWORD_HASH=hash_password("pw123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="admin_wf",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]
        u_app1 = conn.execute(
            recon_user.insert().values(
                ID=11,
                USERNAME="approver_l1",
                FULL_NAME="Truong Nhom Duyet",
                PASSWORD_HASH=hash_password("pw123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="admin_wf",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]
        u_app2 = conn.execute(
            recon_user.insert().values(
                ID=12,
                USERNAME="approver_l2",
                FULL_NAME="Ke Toan Truong",
                PASSWORD_HASH=hash_password("pw123"),
                IS_ACTIVE="Y",
                MUST_CHANGE_PW="N",
                SESSION_VERSION=1,
                CREATED_BY="admin_wf",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]

        seed_perm_basics(
            engine,
            {
                u_admin: ["ADMIN"],
                u_op: ["OPERATOR"],
                u_app1: ["OPERATOR"],
                u_app2: ["TEMPLATE_OWNER"],
            },
            conn=conn,
        )

        ds_id = conn.execute(
            recon_data_source.insert().values(
                NAME="Oracle Approval DS",
                ENV="TEST",
                PURPOSE="SOURCE",
                DB_TYPE="ORACLE",
                HOST="localhost",
                PORT=1521,
                SERVICE_NAME="XEPDB1",
                USERNAME="test",
                PASSWORD_ENC="dummy",
                IS_ACTIVE="Y",
                CREATED_BY="admin_wf",
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]

        tmpl_id = conn.execute(
            recon_template.insert().values(
                CODE="DTP_APP_TEST",
                NAME="DTP Đối soát phê duyệt",
                DESCRIPTION="Template test approval",
                OWNER="admin_wf",
                STATUS="ACTIVE",
                CURRENT_VERSION=1,
                CREATED_AT=now,
                UPDATED_AT=now,
            )
        ).inserted_primary_key[0]

        run_id = conn.execute(
            recon_run.insert().values(
                TEMPLATE_ID=tmpl_id,
                TEMPLATE_VERSION=1,
                PROFILE_CODE="DEFAULT",
                DATA_SOURCE_ID=ds_id,
                STATUS="DONE",
                P_FROM=now,
                P_TO=now,
                CREATED_BY="op_maker",
                CREATED_AT=now,
            )
        ).inserted_primary_key[0]

        conn.execute(
            recon_result_row.insert().values(
                RUN_ID=run_id,
                ROW_NO=1,
                KEY_TEXT="INV-APP-001",
                KEY_HASH="hash_inv_app_001",
                STATUS="DIFF",
                KEY_JSON={"inv": "INV-APP-001"},
                EXCEL_JSON={"TOTAL_AMOUNT": 50000000},
                DB_JSON={"TOTAL_AMOUNT": 45000000},
                DIFF_JSON={"TOTAL_AMOUNT": 5000000},
                ABS_DIFF_MAIN=5000000,
                ABS_DIFF_SORT=5000000.0,
            )
        )
        conn.execute(
            recon_result_row.insert().values(
                RUN_ID=run_id,
                ROW_NO=2,
                KEY_TEXT="INV-APP-002",
                KEY_HASH="hash_inv_app_002",
                STATUS="DIFF",
                KEY_JSON={"inv": "INV-APP-002"},
                EXCEL_JSON={"TOTAL_AMOUNT": 1000000},
                DB_JSON={"TOTAL_AMOUNT": 990000},
                DIFF_JSON={"TOTAL_AMOUNT": 10000},
                ABS_DIFF_MAIN=10000,
                ABS_DIFF_SORT=10000.0,
            )
        )

        ensure_default_reasons(conn)

        issue_id_1 = conn.execute(
            recon_issue.insert().values(
                TEMPLATE_ID=tmpl_id,
                PROFILE_CODE="DEFAULT",
                KEY_TEXT="INV-APP-001",
                KEY_HASH="hash_inv_app_001",
                FIRST_RUN_ID=run_id,
                LAST_RUN_ID=run_id,
                STATUS="OPEN",
                REASON_CODE="POLICY_EXCEPTION",
                ASSIGNEE_ID=10,
                NOTE="Lệch 5 triệu cần phê duyệt 2 cấp",
                UPDATED_AT=now,
                UPDATED_BY="op_maker",
                ROW_VERSION=1,
            )
        ).inserted_primary_key[0]

        issue_id_2 = conn.execute(
            recon_issue.insert().values(
                TEMPLATE_ID=tmpl_id,
                PROFILE_CODE="DEFAULT",
                KEY_TEXT="INV-APP-002",
                KEY_HASH="hash_inv_app_002",
                FIRST_RUN_ID=run_id,
                LAST_RUN_ID=run_id,
                STATUS="OPEN",
                REASON_CODE="ROUNDING",
                ASSIGNEE_ID=10,
                NOTE="Lệch làm tròn nhỏ",
                UPDATED_AT=now,
                UPDATED_BY="op_maker",
                ROW_VERSION=1,
            )
        ).inserted_primary_key[0]

    ctxs = {
        "admin": Ctx(user_id=1, username="admin_wf", roles=[Role.ADMIN], full_name="Admin Workflow"),
        "op": Ctx(user_id=10, username="op_maker", roles=[Role.OPERATOR], full_name="Operator Maker"),
        "app1": Ctx(user_id=11, username="approver_l1", roles=[Role.OPERATOR], full_name="Truong Nhom Duyet"),
        "app2": Ctx(user_id=12, username="approver_l2", roles=[Role.TEMPLATE_OWNER], full_name="Ke Toan Truong"),
    }
    return {
        "engine": engine,
        "ctxs": ctxs,
        "tmpl_id": tmpl_id,
        "run_id": run_id,
        "issue_1": int(issue_id_1),
        "issue_2": int(issue_id_2),
    }


def _create_two_step_issue_policy(admin_ctx: Ctx) -> dict[str, Any]:
    dto = ApprovalPolicySaveDTO(
        code="ISSUE_TWO_STEP_UI",
        name="Quy trình duyệt chênh lệch 2 cấp",
        entity_type="ISSUE",
        priority=10,
        maker_checker_mode="NO_SELF_APPROVE",
        is_active=True,
        steps=[
            ApprovalPolicyStepDTO(
                step_no=1,
                step_name="Trưởng nhóm kiểm tra",
                approver_type="USERS",
                approver_refs=["op_maker", "approver_l1"],
                approval_mode="ANY_ONE",
                send_back_target="SUBMITTER",
            ),
            ApprovalPolicyStepDTO(
                step_no=2,
                step_name="Kế toán trưởng phê duyệt",
                approver_type="USERS",
                approver_refs=["approver_l2"],
                approval_mode="ANY_ONE",
                send_back_target="SUBMITTER",
            ),
        ],
    )
    res = save_policy_with_steps(admin_ctx, dto)
    assert res.ok, res.message
    return dict(res.data)


def test_issues_page_layout_ids_and_static_ui_hygiene(
    issues_approval_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Layout render đủ ID phê duyệt, không hardcode hex, không !, không emoji, không import từ pages/*."""
    op_ctx = issues_approval_env["ctxs"]["op"]
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)

    root = issues_page.layout()
    required_ids = (
        "issues-bulk-feedback",
        "issues-filter-pending-me",
        "issues-approval-tracker-wrap",
        "issues-approval-action-bar",
        "issues-approval-toolbar-sep",
        "issues-btn-approval-submit",
        "issues-btn-approval-recall",
        "issues-btn-approval-approve",
        "issues-btn-approval-sendback",
        "issues-btn-approval-reject",
        "issues-btn-open-workflow-modal",
        "issues-approval-mc-notice",
        "issues-approval-action-modal",
        "issues-approval-action-content",
        "issues-approval-action-comment",
        "issues-approval-action-cancel",
        "issues-approval-action-confirm",
        "issues-approval-history-modal",
        "issues-approval-history-content",
        "issues-approval-timeline-store",
        "issues-approval-pending-action",
        "issues-approval-refresh-trigger",
    )
    for cid in required_ids:
        assert _find_by_id(root, cid) is not None, f"Thiếu component #{cid} trong layout /issues"

    src = ISSUES_PAGE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(ISSUES_PAGE_PATH))

    # UI-001: không import từ app.ui.pages.*
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app.ui.pages"):
            pytest.fail(f"Vi phạm UI-001: import từ {node.module}")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("app.ui.pages"):
                    pytest.fail(f"Vi phạm UI-001: import {alias.name}")

    # Không có hex color, không có emoji, không có dấu chấm than (!) trong chuỗi nguồn
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            val = node.value
            assert not _HEX_COLOR_RE.search(val), f"Phát hiện mã màu hex cứng trong issues.py: {val!r}"
            assert not _EMOJI_RE.search(val), f"Phát hiện emoji trong issues.py: {val!r}"
            if val != "!":
                assert "!" not in val, f"Phát hiện dấu chấm than trong chuỗi issues.py: {val!r}"


def test_issue_drawer_without_matching_policy_stays_idle_clean(
    issues_approval_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khi không có quy trình ISSUE nào đang bật, không hiện tracker thừa hay nút phê duyệt (UI-014)."""
    op_ctx = issues_approval_env["ctxs"]["op"]
    issue_id = issues_approval_env["issue_1"]
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)

    res = issues_page.sync_issue_drawer_approval(
        issue_id=issue_id,
        _approval_trigger=0,
        _reload_trigger=0,
        drawer_opened=True,
    )
    tracker_ui = res[2]
    disabled_status, disabled_reason, disabled_assignee, disabled_note, disabled_save = res[4:9]
    action_bar_cls = res[9]
    submit_cls = res[11]
    wf_btn_cls = res[18]

    assert tracker_ui == []
    assert disabled_status is False
    assert disabled_reason is False
    assert disabled_assignee is False
    assert disabled_note is False
    assert disabled_save is False
    assert action_bar_cls == "ocr-hidden"
    assert submit_cls == "ocr-hidden"
    assert wf_btn_cls == "ocr-hidden"


def test_issue_drawer_matching_policy_and_two_step_approval_end_to_end(
    issues_approval_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Khớp quy trình 2 cấp -> Trình duyệt (khóa sửa + tracker ngang + badge + lọc Chờ tôi duyệt) -> Duyệt 2 cấp -> RESOLVED + mở Modal 2 tab từ cả 2 nút."""
    engine = issues_approval_env["engine"]
    admin_ctx = issues_approval_env["ctxs"]["admin"]
    op_ctx = issues_approval_env["ctxs"]["op"]
    app1_ctx = issues_approval_env["ctxs"]["app1"]
    app2_ctx = issues_approval_env["ctxs"]["app2"]
    issue_1 = issues_approval_env["issue_1"]

    _create_two_step_issue_policy(admin_ctx)

    # 1. Trước khi trình: mở drawer cho Operator -> thấy nút Trình phê duyệt + Quy trình duyệt, KHÔNG có tracker thừa (UI-014)
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)
    pre_sync = issues_page.sync_issue_drawer_approval(issue_id=issue_1, drawer_opened=True)
    assert pre_sync[2] == []
    assert pre_sync[4] is False  # status chưa khóa
    assert pre_sync[8] is False  # save btn chưa khóa
    assert pre_sync[9] == "ocr-approval-inline-group"
    assert pre_sync[10] == "ocr-toolbar-sep"
    assert pre_sync[11] == ""  # submit btn hiện
    assert pre_sync[12] == "Trình phê duyệt"
    assert pre_sync[18] == ""  # workflow modal btn hiện

    # Mở Modal 2 tab dự kiến trước khi trình
    m_opened, m_title, m_content = issues_page.open_issue_approval_history_modal_from_btn(
        1, issue_1, pre_sync[3]
    )
    assert m_opened is True
    assert "INV-APP-001" in m_title
    pre_modal_texts: list[str] = []
    _collect_texts(m_content, pre_modal_texts)
    assert any("Sơ đồ luồng phê duyệt" in t for t in pre_modal_texts)
    assert any("Trưởng nhóm kiểm tra" in t for t in pre_modal_texts)

    # 2. Operator bấm Trình phê duyệt
    fb_submit, app_seq, reload_seq = issues_page.handle_issue_approval_submit(
        n_clicks=1,
        issue_id=issue_1,
        note_val="Đề nghị phê duyệt lệch 5 triệu",
        app_seq=0,
        reload_seq=0,
    )
    assert app_seq == 1
    assert reload_seq > 0
    fb_texts: list[str] = []
    _collect_texts(fb_submit, fb_texts)
    assert any("Vòng 1" in t and "Cấp 1" in t for t in fb_texts)

    # 3. Sau khi trình: Drawer của Operator bị khóa sửa, hiện tracker ngang (có nút issues-approval-open-modal), hiện nút Thu hồi & cảnh báo Maker-Checker
    post_submit_op = issues_page.sync_issue_drawer_approval(issue_id=issue_1, drawer_opened=True)
    tracker_ui = post_submit_op[2]
    op_timeline_store = post_submit_op[3]
    assert tracker_ui != []
    assert _find_by_id(tracker_ui, "issues-approval-open-modal") is not None
    tracker_texts: list[str] = []
    _collect_texts(tracker_ui, tracker_texts)
    assert any("Trưởng nhóm kiểm tra" in t for t in tracker_texts)
    assert any("Kế toán trưởng phê duyệt" in t for t in tracker_texts)
    # Khóa toàn bộ input + nút lưu
    assert post_submit_op[4:9] == (True, True, True, True, True)
    # Ẩn nút trình, hiện nút thu hồi, ẩn nút duyệt (do Maker-Checker) và có badge MC notice
    assert post_submit_op[11] == "ocr-hidden"
    assert post_submit_op[13] == ""  # recall btn hiện
    assert post_submit_op[14] == "ocr-hidden"  # approve btn ẩn do Maker-Checker
    mc_texts: list[str] = []
    _collect_texts(post_submit_op[19], mc_texts)
    assert any("Maker-Checker" in t for t in mc_texts)

    # Mở Modal 2 tab từ cả 2 nút (#issues-btn-open-workflow-modal và #issues-approval-open-modal)
    btn_opened, _, btn_content = issues_page.open_issue_approval_history_modal_from_btn(
        1, issue_1, op_timeline_store
    )
    trk_opened, _, trk_content = issues_page.open_issue_approval_history_modal_from_tracker(
        1, issue_1, op_timeline_store
    )
    assert btn_opened is True
    assert trk_opened is True
    trk_texts: list[str] = []
    _collect_texts(trk_content, trk_texts)
    assert any("Nhật ký tiến trình từng bước (Track Log)" in t for t in trk_texts)
    assert btn_content is not None

    # 4. Bảng Issue hiển thị badge "Đang chờ duyệt" và lọc nhanh "Chờ tôi duyệt" cho Approver 1
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: app1_ctx)
    chip_label, chip_color = issues_page.refresh_pending_me_chip(_refresh=1, _trigger=1)
    assert chip_label == "Chờ tôi duyệt (1)"
    assert chip_color == "orange"

    _, _, table_pending_app1 = issues_page.update_issues_view(
        tmpl_val="ALL",
        pending_me_only=True,
        _refresh=1,
        _trigger=1,
        selected_ids=[],
    )
    tbl_texts: list[str] = []
    _collect_texts(table_pending_app1, tbl_texts)
    assert "INV-APP-001" in tbl_texts
    assert "INV-APP-002" not in tbl_texts
    assert "Đang chờ duyệt" in tbl_texts

    # 5. Approver 1 mở Drawer -> thấy nút Phê duyệt Cấp 1, Trả về sửa, Từ chối -> xác nhận duyệt Cấp 1
    app1_sync = issues_page.sync_issue_drawer_approval(issue_id=issue_1, drawer_opened=True)
    assert app1_sync[14] == ""  # approve btn hiện
    assert app1_sync[15] == "Phê duyệt Cấp 1"
    assert app1_sync[16] == ""  # sendback hiện
    assert app1_sync[17] == ""  # reject hiện

    monkeypatch.setattr(
        dash,
        "callback_context",
        _mock_callback_ctx("issues-btn-approval-approve.n_clicks", value=1),
    )
    m_act = issues_page.open_or_cancel_issue_approval_action_modal(
        1, None, None, None, None, app1_sync[3]
    )
    assert m_act[0] is True
    assert m_act[7] == "Phê duyệt Cấp 1"
    pending_l1 = m_act[9]
    assert pending_l1["action"] == "APPROVE"

    res_l1 = issues_page.confirm_issue_approval_action_modal(
        n_clicks=1,
        pending=pending_l1,
        comment="Đã đối chiếu chứng từ gốc",
        app_seq=1,
        reload_seq=reload_seq,
    )
    assert res_l1[0] is False  # modal đóng
    assert res_l1[3] == 2

    # 6. Approver 2 thấy "Chờ tôi duyệt (1)", mở Drawer -> Phê duyệt Cấp 2 -> Issue chuyển RESOLVED & APPROVED
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: app2_ctx)
    chip_l2, _ = issues_page.refresh_pending_me_chip(_refresh=1, _trigger=2)
    assert chip_l2 == "Chờ tôi duyệt (1)"

    app2_sync = issues_page.sync_issue_drawer_approval(issue_id=issue_1, drawer_opened=True)
    assert app2_sync[14] == ""
    assert app2_sync[15] == "Phê duyệt Cấp 2"

    monkeypatch.setattr(
        dash,
        "callback_context",
        _mock_callback_ctx("issues-btn-approval-approve.n_clicks", value=1),
    )
    m_act2 = issues_page.open_or_cancel_issue_approval_action_modal(
        1, None, None, None, None, app2_sync[3]
    )
    pending_l2 = m_act2[9]
    res_l2 = issues_page.confirm_issue_approval_action_modal(
        n_clicks=1,
        pending=pending_l2,
        comment="Đồng ý duyệt chốt",
        app_seq=2,
        reload_seq=res_l1[4],
    )
    assert res_l2[0] is False
    assert res_l2[3] == 3

    # Kiểm tra DB và Drawer sau phê duyệt cuối
    with engine.connect() as conn:
        row = conn.execute(select(recon_issue).where(recon_issue.c.ID == issue_1)).mappings().one()
        assert row["STATUS"] == "RESOLVED"
        assert row["APPROVAL_STATE"] == "APPROVED"

    final_sync = issues_page.sync_issue_drawer_approval(issue_id=issue_1, drawer_opened=True)
    assert final_sync[1] == "RESOLVED"
    assert final_sync[4:9] == (True, True, True, True, True)

    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)
    _, _, final_tbl = issues_page.update_issues_view(tmpl_val="ALL", _refresh=1, _trigger=3, selected_ids=[])
    final_tbl_texts: list[str] = []
    _collect_texts(final_tbl, final_tbl_texts)
    assert "Đã duyệt" in final_tbl_texts


def test_issue_sendback_resubmit_recall_and_reject_flows(
    issues_approval_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Kiểm tra đủ luồng Trả về sửa (bắt buộc lý do) -> Trình lại vòng 2 -> Thu hồi -> Từ chối."""
    admin_ctx = issues_approval_env["ctxs"]["admin"]
    op_ctx = issues_approval_env["ctxs"]["op"]
    app1_ctx = issues_approval_env["ctxs"]["app1"]
    issue_2 = issues_approval_env["issue_2"]

    _create_two_step_issue_policy(admin_ctx)

    # Submit vòng 1
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)
    _, seq1, rel1 = issues_page.handle_issue_approval_submit(1, issue_2, "Trình vòng 1", 0, 0)
    assert seq1 == 1

    # Approver 1 chọn Trả về sửa
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: app1_ctx)
    sync_l1 = issues_page.sync_issue_drawer_approval(issue_id=issue_2, drawer_opened=True)
    monkeypatch.setattr(
        dash,
        "callback_context",
        _mock_callback_ctx("issues-btn-approval-sendback.n_clicks", value=1),
    )
    sb_modal = issues_page.open_or_cancel_issue_approval_action_modal(
        None, 1, None, None, None, sync_l1[3]
    )
    assert sb_modal[0] is True
    assert sb_modal[5] is True  # withAsterisk bắt buộc nhập lý do
    sb_pending = sb_modal[9]

    # Bỏ trống lý do -> giữ modal mở kèm cảnh báo
    sb_missing = issues_page.confirm_issue_approval_action_modal(1, sb_pending, "   ", seq1, rel1)
    assert sb_missing[0] is True
    assert sb_missing[3] is dash.no_update

    # Nhập lý do -> trả về thành công
    sb_ok = issues_page.confirm_issue_approval_action_modal(1, sb_pending, "Bổ sung số hóa đơn", seq1, rel1)
    assert sb_ok[0] is False

    # Operator thấy mở khóa chỉnh sửa + nút "Trình lại vòng 2" + badge "Trả về sửa" trên bảng
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)
    sb_op_sync = issues_page.sync_issue_drawer_approval(issue_id=issue_2, drawer_opened=True)
    assert sb_op_sync[4:9] == (False, False, False, False, False)
    assert sb_op_sync[11] == ""
    assert sb_op_sync[12] == "Trình lại vòng 2"

    _, _, sb_tbl = issues_page.update_issues_view(tmpl_val="ALL", _refresh=1, _trigger=2, selected_ids=[])
    sb_tbl_texts: list[str] = []
    _collect_texts(sb_tbl, sb_tbl_texts)
    assert "Trả về sửa" in sb_tbl_texts

    # Operator trình lại vòng 2 rồi Thu hồi trình
    _, seq2, rel2 = issues_page.handle_issue_approval_submit(1, issue_2, "Đã bổ sung", sb_ok[3], sb_ok[4])
    assert seq2 == sb_ok[3] + 1
    r2_sync = issues_page.sync_issue_drawer_approval(issue_id=issue_2, drawer_opened=True)
    assert r2_sync[13] == ""  # recall btn hiện

    monkeypatch.setattr(
        dash,
        "callback_context",
        _mock_callback_ctx("issues-btn-approval-recall.n_clicks", value=1),
    )
    rc_modal = issues_page.open_or_cancel_issue_approval_action_modal(
        None, None, None, 1, None, r2_sync[3]
    )
    rc_ok = issues_page.confirm_issue_approval_action_modal(1, rc_modal[9], "Thu hồi sửa thêm", seq2, rel2)
    assert rc_ok[0] is False

    after_recall = issues_page.sync_issue_drawer_approval(issue_id=issue_2, drawer_opened=True)
    assert after_recall[4:9] == (False, False, False, False, False)
    assert after_recall[11] == ""  # sẵn sàng trình lại

    # Trình lại rồi Approver 1 Từ chối
    _, seq3, rel3 = issues_page.handle_issue_approval_submit(1, issue_2, "Trình lại sau thu hồi", rc_ok[3], rc_ok[4])
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: app1_ctx)
    rej_sync = issues_page.sync_issue_drawer_approval(issue_id=issue_2, drawer_opened=True)
    monkeypatch.setattr(
        dash,
        "callback_context",
        _mock_callback_ctx("issues-btn-approval-reject.n_clicks", value=1),
    )
    rej_modal = issues_page.open_or_cancel_issue_approval_action_modal(
        None, None, 1, None, None, rej_sync[3]
    )
    assert rej_modal[0] is True
    assert rej_modal[5] is True
    rej_ok = issues_page.confirm_issue_approval_action_modal(1, rej_modal[9], "Sai chứng từ hoàn toàn", seq3, rel3)
    assert rej_ok[0] is False

    # Kiểm tra hủy modal đóng sạch
    monkeypatch.setattr(
        dash,
        "callback_context",
        _mock_callback_ctx("issues-approval-action-cancel.n_clicks", value=1),
    )
    cancel_res = issues_page.open_or_cancel_issue_approval_action_modal(
        None, None, None, None, 1, rej_sync[3]
    )
    assert cancel_res[0] is False
    assert cancel_res[9] is None

    # Bảng hiển thị badge "Từ chối"
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)
    _, _, rej_tbl = issues_page.update_issues_view(tmpl_val="ALL", _refresh=1, _trigger=5, selected_ids=[])
    rej_tbl_texts: list[str] = []
    _collect_texts(rej_tbl, rej_tbl_texts)
    assert "Từ chối" in rej_tbl_texts


def test_issue_deeplink_layout_and_url_callback(
    issues_approval_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deep-link /issues?issue_id=<id> tự mở Issue Detail Drawer cả ở layout() lẫn callback URL."""
    admin_ctx = issues_approval_env["ctxs"]["admin"]
    op_ctx = issues_approval_env["ctxs"]["op"]
    issue_1 = issues_approval_env["issue_1"]
    _create_two_step_issue_policy(admin_ctx)
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)

    # 1. Deep-link qua layout(issue_id=...)
    root = issues_page.layout(issue_id=str(issue_1))
    drawer = _find_by_id(root, "issues-edit-drawer")
    drawer_id_store = _find_by_id(root, "issues-drawer-issue-id")
    submit_btn = _find_by_id(root, "issues-btn-approval-submit")
    assert drawer is not None and drawer.opened is True
    assert drawer_id_store is not None and drawer_id_store.data == issue_1
    assert submit_btn is not None and submit_btn.className == ""

    # 2. Deep-link qua URL callback khi đang ở /issues
    url_res = issues_page.open_issue_drawer_from_url(
        search=f"?issue_id={issue_1}",
        pathname="/issues",
        current_issue_id=None,
        is_opened=False,
    )
    assert url_res[0] is True
    assert url_res[6] == issue_1

    # 3. Pathname khác /issues hoặc query không hợp lệ -> no_update
    other_page = issues_page.open_issue_drawer_from_url(
        search=f"?issue_id={issue_1}",
        pathname="/runs",
        current_issue_id=None,
        is_opened=False,
    )
    assert other_page[0] is dash.no_update

    bad_query = issues_page.open_issue_drawer_from_url(
        search="?issue_id=abc",
        pathname="/issues",
        current_issue_id=None,
        is_opened=False,
    )
    assert bad_query[0] is dash.no_update

    # Đảm bảo JSON serializable toàn bộ cây component layout (không lỗi serialize Dash)
    json.dumps(root.to_plotly_json(), ensure_ascii=False, default=str)


def test_handle_bulk_apply_surfaces_approval_guard_error_and_preserves_selection(
    issues_approval_env: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Finding #12: Khi bulk_update_issues_by_ids thất bại (approval guard), hiển thị alert lỗi và giữ nguyên selection."""
    from app.schemas.errors import ErrorCode, ServiceResult

    op_ctx = issues_approval_env["ctxs"]["op"]
    issue_1 = issues_approval_env["issue_1"]
    monkeypatch.setattr(issues_page, "get_current_ctx", lambda: op_ctx)

    set_props_calls: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(
        dash,
        "set_props",
        lambda cid, props: set_props_calls.append((cid, props)),
    )

    # 1. Service trả lỗi approval-guard -> trả (no_update, no_update) và cập nhật issues-bulk-feedback bằng alert_box lỗi
    monkeypatch.setattr(
        issues_page,
        "bulk_update_issues_by_ids",
        lambda *_args, **_kwargs: ServiceResult.fail(
            ErrorCode.CONFLICT,
            "Chênh lệch #1 đang chờ phê duyệt nhiều cấp, không thể cập nhật hàng loạt!",
        ),
    )
    trig_err, sel_err = issues_page.handle_bulk_apply(
        n_clicks=1,
        selected_ids=[issue_1],
        reason_code="ROUNDING",
        assignee_val="10",
        status_val="RESOLVED",
    )
    assert trig_err is dash.no_update
    assert sel_err is dash.no_update
    assert len(set_props_calls) == 1
    fb_cid, fb_props = set_props_calls[0]
    assert fb_cid == "issues-bulk-feedback"
    fb_texts: list[str] = []
    _collect_texts(fb_props["children"], fb_texts)
    joined = " ".join(fb_texts)
    assert "đang chờ phê duyệt nhiều cấp" in joined
    assert "!" not in joined
    assert getattr(fb_props["children"], "color", None) == "crit"

    # 2. Service thành công -> xóa thông báo lỗi cũ và làm mới danh sách + xóa selection
    set_props_calls.clear()
    monkeypatch.setattr(
        issues_page,
        "bulk_update_issues_by_ids",
        lambda *_args, **_kwargs: ServiceResult.success({"updated": 1}),
    )
    trig_ok, sel_ok = issues_page.handle_bulk_apply(
        n_clicks=2,
        selected_ids=[issue_1],
        reason_code="ROUNDING",
        assignee_val="10",
        status_val="IN_PROGRESS",
    )
    assert isinstance(trig_ok, int) and trig_ok > 0
    assert sel_ok == []
    assert set_props_calls == [("issues-bulk-feedback", {"children": None})]
