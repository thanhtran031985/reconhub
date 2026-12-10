"""Unit tests cho Component Sơ đồ luồng duyệt & Drawer Ủy quyền (Task 132–133 — Bước 4A)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.ui.components.approval_delegation_drawer import (
    default_delegation_window_vn,
    render_delegation_drawer,
    render_delegation_list,
    vn_datetime_local_to_utc_iso,
)
from app.ui.components.approval_flow_diagram import (
    render_approval_flow_builder,
    render_approval_flow_tracker,
    render_approval_history_modal_content,
    summarize_condition_group,
)

# ---------------------------------------------------------------------------
# Helpers duyệt cây Dash component
# ---------------------------------------------------------------------------


def _walk(node: Any) -> list[Any]:
    out: list[Any] = []
    if node is None or isinstance(node, (str, int, float, bool)):
        return out
    if isinstance(node, (list, tuple)):
        for item in node:
            out.extend(_walk(item))
        return out
    out.append(node)
    children = getattr(node, "children", None)
    if children is not None:
        out.extend(_walk(children))
    left_sec = getattr(node, "leftSection", None)
    if left_sec is not None:
        out.extend(_walk(left_sec))
    return out


def _collect_text(node: Any) -> str:
    parts: list[str] = []
    if node is None or isinstance(node, bool):
        return ""
    if isinstance(node, (str, int, float)):
        return str(node)
    if isinstance(node, (list, tuple)):
        for item in node:
            t = _collect_text(item)
            if t:
                parts.append(t)
        return " ".join(parts)
    children = getattr(node, "children", None)
    if children is not None:
        t = _collect_text(children)
        if t:
            parts.append(t)
    return " ".join(parts)


def _find_by_id(root: Any, target_id: Any) -> list[Any]:
    return [c for c in _walk(root) if getattr(c, "id", None) == target_id]


def _all_ids(root: Any) -> list[Any]:
    ids: list[Any] = []
    for c in _walk(root):
        cid = getattr(c, "id", None)
        if cid is not None:
            ids.append(cid)
    return ids


def _find_by_class(root: Any, cls_token: str) -> list[Any]:
    hits: list[Any] = []
    for c in _walk(root):
        cn = str(getattr(c, "className", "") or "")
        if cls_token in cn.split():
            hits.append(c)
    return hits


def _sample_policy() -> dict[str, Any]:
    return {
        "code": "INV_HIGH_VALUE",
        "name": "Duyệt hóa đơn giá trị lớn",
        "entity_type": "OCR_DOC",
        "priority": 10,
        "trigger_mode": "MANUAL_SUBMIT",
        "maker_checker_mode": "NO_SELF_APPROVE",
        "scope_filter": {
            "doc_type_codes": ["INVOICE"],
            "source_channels": ["UPLOAD", "EMAIL"],
        },
        "condition_rules": {
            "logic": "ALL",
            "rules": [
                {"field": "total_amount", "op": "GTE", "value": "10000000"},
                {"field": "has_validation_error", "op": "EQ", "value": False},
            ],
        },
        "post_action": {
            "emit_webhook": True,
            "auto_push_dataset": True,
        },
        "is_active": True,
    }


def _sample_steps() -> list[dict[str, Any]]:
    return [
        {
            "step_no": 1,
            "step_name": "Kiểm soát chứng từ",
            "approver_type": "ROLE",
            "approver_refs": ["TEMPLATE_OWNER"],
            "approval_mode": "ANY_ONE",
            "send_back_target": "SUBMITTER",
            "skip_condition": None,
        },
        {
            "step_no": 2,
            "step_name": "Kế toán trưởng",
            "approver_type": "USERS",
            "approver_refs": ["ktt_01", "ktt_02"],
            "approval_mode": "ALL",
            "send_back_target": "PREVIOUS_STEP",
            "skip_condition": {
                "logic": "ALL",
                "rules": [
                    {"field": "total_amount", "op": "LT", "value": "50000000"},
                    {"field": "has_validation_warning", "op": "EQ", "value": False},
                ],
            },
        },
        {
            "step_no": 3,
            "step_name": "Giám đốc tài chính",
            "approver_type": "USERS",
            "approver_refs": ["cfo_01"],
            "approval_mode": "ANY_ONE",
            "send_back_target": "SUBMITTER",
            "skip_condition": None,
        },
    ]


# ---------------------------------------------------------------------------
# Tests: summarize_condition_group
# ---------------------------------------------------------------------------


def test_summarize_condition_group_formats_nested_and_unary() -> None:
    group = {
        "logic": "ALL",
        "rules": [
            {"field": "total_amount", "op": "GTE", "value": "50000000"},
            {
                "logic": "ANY",
                "rules": [
                    {"field": "vendor_tax_code", "op": "IS_EMPTY"},
                    {"field": "has_validation_warning", "op": "EQ", "value": True},
                ],
            },
        ],
    }
    text = summarize_condition_group(
        group,
        field_labels={"total_amount": "Tổng tiền", "vendor_tax_code": "MST NCC"},
    )
    assert "Tổng tiền >= 50.000.000" in text
    assert "VÀ" in text
    assert "(MST NCC đang trống HOẶC Có cảnh báo hậu kiểm = Có)" in text
    assert "!" not in text


# ---------------------------------------------------------------------------
# Tests: Builder mode
# ---------------------------------------------------------------------------


def test_builder_renders_trigger_steps_connectors_and_completion() -> None:
    root = render_approval_flow_builder(
        _sample_policy(),
        _sample_steps(),
        selected_step_no=2,
        field_labels={"total_amount": "Tổng tiền"},
        can_edit=True,
    )
    full_text = _collect_text(root)

    # Trigger card metadata
    assert "OCR Chứng từ" in full_text
    assert "Ưu tiên 10" in full_text
    assert "INVOICE" in full_text
    assert "Trình duyệt thủ công" in full_text
    assert "Tổng tiền >= 10.000.000" in full_text

    # Insert buttons: after_step 0, 1, 2, 3 — duy nhất, không trùng ID
    ids = _all_ids(root)
    serialized_ids = [str(i) for i in ids]
    assert len(serialized_ids) == len(set(serialized_ids)), "Không được trùng ID trong DOM"

    for after_step in (0, 1, 2, 3):
        btn = _find_by_id(root, {"type": "aw-flow-insert", "after_step": after_step})
        assert len(btn) == 1

    # Select buttons + selected state chỉ ở cấp 2
    for step_no in (1, 2, 3):
        sel = _find_by_id(root, {"type": "aw-flow-select", "step_no": step_no})
        assert len(sel) == 1

    selected_cards = _find_by_class(root, "is-selected")
    assert len(selected_cards) == 1
    assert getattr(selected_cards[0], "data-step-no", None) == "2"

    # Move up / down disabled đúng ở biên
    up_1 = _find_by_id(root, {"type": "aw-flow-move-up", "step_no": 1})[0]
    down_1 = _find_by_id(root, {"type": "aw-flow-move-down", "step_no": 1})[0]
    up_3 = _find_by_id(root, {"type": "aw-flow-move-up", "step_no": 3})[0]
    down_3 = _find_by_id(root, {"type": "aw-flow-move-down", "step_no": 3})[0]
    assert up_1.disabled is True
    assert down_1.disabled is False
    assert up_3.disabled is False
    assert down_3.disabled is True

    # Delete buttons
    for step_no in (1, 2, 3):
        assert len(_find_by_id(root, {"type": "aw-flow-delete", "step_no": step_no})) == 1

    # Step content & skip branch
    assert "Vai trò: TEMPLATE_OWNER" in full_text
    assert "Người dùng: ktt_01, ktt_02" in full_text
    assert "1 người duyệt" in full_text
    assert "Tất cả cùng duyệt" in full_text
    assert "Trả về: Người trình ban đầu" in full_text
    assert "Trả về: Cấp liền trước" in full_text

    skip_branches = _find_by_class(root, "aflow-skip-branch")
    assert len(skip_branches) == 1
    assert "Tự động bỏ qua (SKIP) nếu:" in _collect_text(skip_branches[0])
    assert "Tổng tiền < 50.000.000" in _collect_text(skip_branches[0])

    # Completion card
    assert "Hoàn tất phê duyệt (APPROVED)" in full_text
    assert "Phát Webhook OCR_DOC_APPROVED" in full_text
    assert "Tự đẩy vào Kho dữ liệu" in full_text
    assert "!" not in full_text


def test_builder_empty_steps_and_default_condition() -> None:
    policy = {"entity_type": "OCR_DOC", "priority": 50, "condition_rules": None, "post_action": {}}
    root = render_approval_flow_builder(policy, [], can_edit=True)
    text = _collect_text(root)

    assert "Áp dụng cho mọi chứng từ trong phạm vi" in text
    assert "Thêm cấp duyệt đầu tiên" in text
    assert len(_find_by_id(root, {"type": "aw-flow-insert", "after_step": 0})) == 1


def test_builder_linter_badges_and_simulation_highlights() -> None:
    lint_issues = [
        {"step_no": None, "severity": "WARNING", "message": "Quy trình chưa bật kích hoạt"},
        {"step_no": 1, "severity": "ERROR", "message": "Vai trò chưa có người dùng hoạt động"},
        {"step_no": 2, "severity": "WARNING", "message": "Chế độ ALL nên có tối thiểu 2 người duyệt"},
    ]
    simulation = {
        "matched": True,
        "steps": [
            {"step_no": 1, "status": "WILL_RUN", "eligible_approvers": ["owner_a", "owner_b"]},
            {"step_no": 2, "status": "WILL_SKIP", "reason": "Tổng tiền nhỏ hơn 50 triệu và sạch lỗi"},
            {
                "step_no": 3,
                "status": "MAKER_CHECKER_CONFLICT",
                "reason": "Người trình trùng duy nhất người duyệt cfo_01",
            },
        ],
    }

    root = render_approval_flow_builder(
        _sample_policy(),
        _sample_steps(),
        lint_issues=lint_issues,
        simulation=simulation,
        can_edit=True,
    )
    text = _collect_text(root)

    # Trigger match badge + policy lint
    assert "Khớp quy trình" in text
    assert "Quy trình chưa bật kích hoạt" in text

    # Linter error & warning badges
    err_rows = _find_by_class(root, "is-error")
    warn_rows = _find_by_class(root, "is-warn")
    assert len(err_rows) == 1
    assert len(warn_rows) == 2
    assert "Vai trò chưa có người dùng hoạt động" in _collect_text(err_rows[0])

    # Dry-run step classes
    step_cards = _find_by_class(root, "aflow-node-step")
    step_classes = {getattr(c, "data-step-no", ""): str(c.className).split() for c in step_cards}
    assert "sim-active" in step_classes["1"]
    assert "sim-skipped" in step_classes["2"]
    assert "sim-conflict" in step_classes["3"]

    assert "Sẽ chạy cấp · Người duyệt hợp lệ: owner_a, owner_b" in text
    assert "Tự động bỏ qua · Tổng tiền nhỏ hơn 50 triệu và sạch lỗi" in text
    assert "Xung đột Maker-Checker · Người trình trùng duy nhất người duyệt cfo_01" in text


def test_builder_simulation_unmatched_and_readonly_mode() -> None:
    root = render_approval_flow_builder(
        _sample_policy(),
        _sample_steps(),
        simulation={"matched": False, "steps": []},
        can_edit=False,
    )
    text = _collect_text(root)
    assert "Không khớp quy trình" in text

    # Không có bất kỳ nút sửa/chèn/xóa nào khi can_edit=False
    all_ids = _all_ids(root)
    for cid in all_ids:
        if isinstance(cid, dict):
            assert cid.get("type") not in {
                "aw-flow-insert",
                "aw-flow-move-up",
                "aw-flow-move-down",
                "aw-flow-delete",
            }
    # Vẫn cho phép bấm chọn node để xem chi tiết
    assert len(_find_by_id(root, {"type": "aw-flow-select", "step_no": 1})) == 1


# ---------------------------------------------------------------------------
# Tests: Tracker mode & History Modal
# ---------------------------------------------------------------------------


def test_tracker_idle_states_no_policy_and_matched_policy() -> None:
    idle_1step = render_approval_flow_tracker(None)
    assert "Chế độ duyệt 1 bước" in _collect_text(idle_1step)

    ready = render_approval_flow_tracker(
        {"instance": None, "matched_policy_name": "Duyệt hóa đơn >= 50tr"}
    )
    assert "Sẵn sàng trình theo quy trình: Duyệt hóa đơn >= 50tr" in _collect_text(ready)


def test_tracker_in_progress_3_steps_with_skipped_and_all_mode() -> None:
    timeline = {
        "instance": {
            "status": "IN_PROGRESS",
            "round_no": 1,
            "submitted_by": "operator_a",
            "policy_code": "INV_HIGH_VALUE",
            "policy_version": 2,
        },
        "current_round_tasks": [
            {
                "step_no": 1,
                "step_name": "Kiểm soát chứng từ",
                "status": "APPROVED",
                "approval_mode": "ANY_ONE",
                "acted_by": "owner_01",
            },
            {
                "step_no": 2,
                "step_name": "Kế toán trưởng",
                "status": "SKIPPED",
                "approval_mode": "ANY_ONE",
                "skip_reason": "Nhỏ hơn 50 triệu",
            },
            {
                "step_no": 3,
                "step_name": "Ban giám đốc",
                "status": "PENDING",
                "approval_mode": "ALL",
                "assigned_refs": ["cfo_01", "ceo_01"],
                "approvals": [{"username": "cfo_01", "acted_at": "2026-12-10 10:00"}],
            },
        ],
    }

    root = render_approval_flow_tracker(timeline, open_modal_btn_id="custom-open-btn")
    text = _collect_text(root)

    assert "Trình bởi operator_a (Vòng 1)" in text
    assert "Cấp 1: Kiểm soát chứng từ" in text
    assert "Đã duyệt · owner_01" in text
    assert "Cấp 2: Kế toán trưởng" in text
    assert "Tự động bỏ qua" in text
    assert "Cấp 3: Ban giám đốc" in text
    assert "Đang chờ · 1/2 người" in text
    assert "Hoàn tất" in text

    assert len(_find_by_id(root, "custom-open-btn")) == 1
    assert len(_find_by_class(root, "is-approved")) == 1
    assert len(_find_by_class(root, "is-skipped")) == 1
    assert len(_find_by_class(root, "is-pending")) == 1


def test_tracker_all_mode_role_uses_required_approvers_count() -> None:
    """Fix #5: Giao cho ROLE có 3 user hợp lệ -> hiển thị đúng 1/3 người thay vì 1/1 người."""
    timeline = {
        "instance": {
            "status": "IN_PROGRESS",
            "round_no": 1,
            "submitted_by": "operator_a",
        },
        "current_round_tasks": [
            {
                "step_no": 1,
                "step_name": "Hội đồng kiểm soát",
                "status": "PENDING",
                "approval_mode": "ALL",
                "assigned_type": "ROLE",
                "assigned_refs": ["TEMPLATE_OWNER"],
                "required_approvers_count": 3,
                "approvals": [{"username": "u1", "acted_at": "2026-12-10 10:00"}],
            },
        ],
    }

    root = render_approval_flow_tracker(timeline)
    text = _collect_text(root)
    assert "Đang chờ · 1/3 người" in text
    assert "1/1 người" not in text


def test_tracker_approved_and_sent_back_states() -> None:
    approved_tl = {
        "instance": {"status": "APPROVED", "round_no": 1, "submitted_by": "op1"},
        "current_round_tasks": [
            {"step_no": 1, "step_name": "KTT", "status": "APPROVED", "acted_by": "ktt_01"}
        ],
    }
    approved_root = render_approval_flow_tracker(approved_tl)
    end_nodes = _find_by_class(approved_root, "aflow-tracker-end")
    assert len(end_nodes) == 1
    assert "is-approved" in str(end_nodes[0].className).split()

    sent_back_tl = {
        "instance": {"status": "SENT_BACK", "round_no": 1, "submitted_by": "op1"},
        "current_round_tasks": [
            {"step_no": 1, "step_name": "KTT", "status": "SENT_BACK", "acted_by": "ktt_01"}
        ],
    }
    sb_root = render_approval_flow_tracker(sent_back_tl)
    assert "Trả về sửa · ktt_01" in _collect_text(sb_root)
    assert len(_find_by_class(sb_root, "is-sent-back")) >= 2  # step pill + end pill


def test_history_modal_content_multi_round_and_no_body_id_suffix() -> None:
    empty_modal = render_approval_history_modal_content(None)
    assert "chưa có phiên trình phê duyệt" in _collect_text(empty_modal).lower()

    timeline = {
        "instance": {
            "policy_code": "INV_HIGH_VALUE",
            "policy_name": "Duyệt hóa đơn lớn",
            "policy_version": 3,
            "round_no": 2,
            "status": "APPROVED",
            "submitted_by": "operator_a",
            "submitted_at": "2026-12-10 09:30:00",
            "snapshot_sha256": "abcdef1234567890abcdef1234567890",
        },
        "current_round_tasks": [
            {
                "round_no": 2,
                "step_no": 1,
                "step_name": "Kiểm soát",
                "assigned_type": "ROLE",
                "assigned_refs": ["TEMPLATE_OWNER"],
                "status": "APPROVED",
                "acted_by": "owner_01",
                "acted_at": "2026-12-10 09:40:00",
                "comment_text": "Đã kiểm tra đầy đủ",
            },
            {
                "round_no": 2,
                "step_no": 2,
                "step_name": "Kế toán trưởng",
                "assigned_type": "USERS",
                "assigned_refs": ["ktt_01"],
                "status": "APPROVED",
                "acted_by": "ktt_01",
                "acted_at": "2026-12-10 09:45:00",
                "comment_text": "Đồng ý chi",
            },
        ],
        "all_tasks": [
            {
                "round_no": 1,
                "step_no": 1,
                "step_name": "Kiểm soát",
                "status": "SENT_BACK",
                "acted_by": "owner_01",
                "acted_at": "2026-12-10 08:15:00",
                "comment_text": "Thiếu số hóa đơn",
            },
            {
                "round_no": 2,
                "step_no": 1,
                "step_name": "Kiểm soát",
                "status": "APPROVED",
                "acted_by": "owner_01",
                "acted_at": "2026-12-10 09:40:00",
                "comment_text": "Đã kiểm tra đầy đủ",
            },
            {
                "round_no": 2,
                "step_no": 2,
                "step_name": "Kế toán trưởng",
                "status": "APPROVED",
                "acted_by": "ktt_01",
                "acted_at": "2026-12-10 09:45:00",
                "comment_text": "Đồng ý chi",
            },
        ],
    }

    modal = render_approval_history_modal_content(timeline)
    text = _collect_text(modal)

    assert "INV_HIGH_VALUE (v3)" in text
    assert "Vòng 2" in text
    assert "Vòng 1" in text
    assert "abcdef123456..." in text
    assert "Thiếu số hóa đơn" in text
    assert "Đã kiểm tra đầy đủ" in text
    assert "Đồng ý chi" in text
    assert len(_find_by_class(modal, "aflow-canvas")) == 1
    assert len(_find_by_class(modal, "aflow-history-row")) == 3

    # CAND-UI-004: Không ID con nào trong Modal kết thúc bằng '-body'
    for cid in _all_ids(modal):
        assert not str(cid).endswith("-body")


def test_history_modal_preview_unsubmitted_and_config_footer_visibility() -> None:
    """Chứng từ chưa trình duyệt nhưng khớp quy trình -> vẽ sơ đồ dự kiến; link cấu hình chỉ hiện khi can_open_config=True."""
    timeline_preview = {
        "instance": None,
        "matched_policy": {
            "code": "WF_OCR_2STEP",
            "name": "Duyệt hóa đơn 2 cấp",
            "policy_version": 2,
            "steps": [
                {
                    "step_no": 1,
                    "step_name": "Kiểm soát chứng từ",
                    "approver_type": "ROLE",
                    "approver_refs": ["TEMPLATE_OWNER"],
                    "sim_status": "WILL_RUN",
                    "eligible_approvers": ["rev_01", "rev_02"],
                },
                {
                    "step_no": 2,
                    "step_name": "Kế toán trưởng",
                    "approver_type": "USERS",
                    "approver_refs": ["ktt_01"],
                    "sim_status": "WILL_SKIP",
                    "skip_summary": "Tổng tiền < 50.000.000",
                    "eligible_approvers": ["ktt_01"],
                },
            ],
        },
    }

    modal_op = render_approval_history_modal_content(timeline_preview, can_open_config=False)
    txt_op = _collect_text(modal_op)
    assert "QUY TRÌNH DỰ KIẾN" in txt_op
    assert "WF_OCR_2STEP (v2)" in txt_op
    assert "Sẽ thực thi" in txt_op
    assert "Dự kiến bỏ qua" in txt_op
    assert "Người duyệt hợp lệ: rev_01, rev_02" in txt_op
    assert "Sơ đồ luồng phê duyệt" in txt_op
    assert "Nhật ký tiến trình từng bước (Track Log)" in txt_op
    assert "Mở trang cấu hình quy trình" not in txt_op
    assert len(_find_by_class(modal_op, "aflow-canvas-horizontal")) == 1

    # Không hiển thị nút Mở trang cấu hình quy trình trong Modal kể cả khi can_open_config=True
    modal_admin = render_approval_history_modal_content(timeline_preview, can_open_config=True)
    txt_admin = _collect_text(modal_admin)
    assert "Mở trang cấu hình quy trình" not in txt_admin


def test_history_modal_in_progress_pending_banner_and_track_log_vn_time() -> None:
    """Modal khi đang IN_PROGRESS phải hiện rõ banner PENDING, người chờ xử lý, giờ VN (+07) và Track Log từng bước."""
    timeline = {
        "instance": {
            "policy_code": "WF_OCR_2STEP",
            "policy_name": "Duyệt hóa đơn 2 cấp",
            "policy_version": 1,
            "round_no": 1,
            "status": "IN_PROGRESS",
            "submitted_by": "op_01",
            "submitted_at": "2026-12-10T02:30:00+00:00",
            "snapshot_sha256": "1234567890abcdef1234567890abcdef",
        },
        "current_round_tasks": [
            {
                "round_no": 1,
                "step_no": 1,
                "step_name": "Kiểm soát",
                "assigned_type": "ROLE",
                "assigned_refs": ["TEMPLATE_OWNER"],
                "status": "APPROVED",
                "acted_by": "rev_01",
                "created_at": "2026-12-10T02:30:00+00:00",
                "acted_at": "2026-12-10T02:45:00+00:00",
                "comment_text": "Hợp lệ cấp 1",
            },
            {
                "round_no": 1,
                "step_no": 2,
                "step_name": "Kế toán trưởng",
                "assigned_type": "USERS",
                "assigned_refs": ["ktt_01"],
                "pending_approvers": ["ktt_01"],
                "status": "PENDING",
                "created_at": "2026-12-10T02:45:01+00:00",
            },
        ],
        "track_log": [
            {
                "round_no": 1,
                "step_no": None,
                "step_name": "Trình phê duyệt",
                "event_type": "SUBMITTED",
                "actor": "op_01",
                "timestamp": "2026-12-10T02:30:00+00:00",
                "detail": "Áp dụng quy trình WF_OCR_2STEP (v1)",
            },
            {
                "round_no": 1,
                "step_no": 1,
                "step_name": "Kiểm soát",
                "event_type": "APPROVED",
                "actor": "rev_01",
                "timestamp": "2026-12-10T02:45:00+00:00",
                "detail": "Hợp lệ cấp 1",
            },
            {
                "round_no": 1,
                "step_no": 2,
                "step_name": "Kế toán trưởng",
                "event_type": "PENDING",
                "actor": "ktt_01",
                "timestamp": "2026-12-10T02:45:01+00:00",
                "detail": "Đang chờ xử lý: ktt_01",
            },
        ],
    }

    modal = render_approval_history_modal_content(timeline, can_open_config=False)
    txt = _collect_text(modal)

    assert "Đang chờ phê duyệt (PENDING) tại Cấp 2: Kế toán trưởng" in txt
    assert "Người chờ xử lý: ktt_01" in txt
    assert "10/12/2026 09:30:00" in txt  # 02:30 UTC -> 09:30 VN
    assert "10/12/2026 09:45:01" in txt  # 02:45:01 UTC -> 09:45:01 VN
    assert "Nhật ký tiến trình từng bước (Track Log)" in txt
    assert len(_find_by_class(modal, "aflow-history-row")) == 3
    assert "!" not in txt


# ---------------------------------------------------------------------------
# Task 133 — Bước 4A: SLA, Escalation, Quorum, Bulk, Delegation & Admin Reassign
# ---------------------------------------------------------------------------


def test_builder_issue_quorum_bulk_sla_branch_and_dry_run_delegation() -> None:
    policy = {
        "code": "ISSUE_LARGE_DIFF",
        "name": "Duyệt chênh lệch lớn",
        "entity_type": "ISSUE",
        "priority": 5,
        "trigger_mode": "MANUAL_SUBMIT",
        "maker_checker_mode": "STRICT_FOUR_EYES",
        "scope_filter": {},
        "condition_rules": None,
        "post_action": {"emit_webhook": True, "auto_push_dataset": False},
    }
    steps = [
        {
            "step_no": 1,
            "step_name": "Hội đồng đối soát",
            "approver_type": "USERS",
            "approver_refs": ["user_a", "user_c", "user_d"],
            "approval_mode": "QUORUM",
            "quorum_count": 2,
            "allow_bulk": True,
            "send_back_target": "SUBMITTER",
            "sla_hours": 16,
            "sla_calendar_mode": "BUSINESS_HOURS",
            "remind_before_minutes": 60,
            "notify_channels": ["IN_APP", "EMAIL", "CHAT"],
            "escalation_action": "ESCALATE_TO",
            "escalate_to_type": "ROLE",
            "escalate_to_refs": ["ADMIN"],
        },
        {
            "step_no": 2,
            "step_name": "Kiểm soát nội bộ",
            "approver_type": "ROLE",
            "approver_refs": ["TEMPLATE_OWNER"],
            "approval_mode": "ANY_ONE",
            "allow_bulk": "Y",
            "send_back_target": "PREVIOUS_STEP",
            "sla_hours": 8,
            "sla_calendar_mode": "WALL_CLOCK",
            "escalation_action": "WARN_ONLY",
        },
        {
            "step_no": 3,
            "step_name": "Tự bỏ qua khi sạch",
            "approver_type": "ROLE",
            "approver_refs": ["ADMIN"],
            "approval_mode": "ANY_ONE",
            "sla_hours": 4,
            "sla_calendar_mode": "WALL_CLOCK",
            "escalation_action": "AUTO_SKIP_IF_CLEAN",
        },
    ]
    simulation = {
        "matched": True,
        "steps": [
            {
                "step_no": 1,
                "status": "WILL_RUN",
                "eligible_approvers": ["user_b", "user_c"],
                "predicted_due_at": "2026-12-11T03:00:00+00:00",
                "delegation_pairs": [
                    {"from_username": "user_a", "to_username": "user_b", "reason": "Nghỉ phép năm"}
                ],
                "blocked_delegations": [
                    {
                        "from_username": "user_d",
                        "to_username": "submitter_01",
                        "reason": "Trùng người trình",
                    }
                ],
            },
        ],
    }

    root = render_approval_flow_builder(policy, steps, simulation=simulation, can_edit=True)
    text = _collect_text(root)

    assert "Chênh lệch đối soát (ISSUE)" in text
    assert "Phát Webhook ISSUE_APPROVED" in text
    assert "Quorum 2" in text
    assert "Duyệt hàng loạt" in text

    sla_branches = _find_by_class(root, "aflow-sla-branch")
    assert len(sla_branches) == 3
    branch_1_txt = _collect_text(sla_branches[0])
    assert "SLA 16 giờ (Giờ làm việc)" in branch_1_txt
    assert "Nhắc trước 60 phút" in branch_1_txt
    assert "Leo thang sang ADMIN" in branch_1_txt
    assert "Chuông" in branch_1_txt
    assert "Email" in branch_1_txt
    assert "Chat" in branch_1_txt

    assert "SLA 8 giờ (Giờ thực)" in _collect_text(sla_branches[1])
    assert "Cảnh báo quá hạn" in _collect_text(sla_branches[1])
    assert "Tự bỏ qua nếu sạch lỗi" in _collect_text(sla_branches[2])

    # Dry-run SLA & Delegation overlays
    assert "Hạn SLA dự kiến: 11/12/2026 10:00:00" in text
    assert "Ủy quyền: user_a ⇄ user_b" in text
    assert "Nghỉ phép năm" in text
    assert "Chặn ủy quyền (Maker-Checker): user_d ⇄ submitter_01" in text
    assert "!" not in text


def test_tracker_sla_3_levels_escalation_and_delegation() -> None:
    def _build_tracker(sla_info: dict[str, Any], escalated_at: str | None = None) -> Any:
        timeline = {
            "instance": {
                "status": "IN_PROGRESS",
                "round_no": 1,
                "submitted_by": "op_01",
            },
            "current_round_tasks": [
                {
                    "step_no": 1,
                    "step_name": "Kiểm soát",
                    "status": "APPROVED",
                    "acted_by": "user_b",
                    "delegated_from_username": "user_a",
                },
                {
                    "step_no": 2,
                    "step_name": "Kế toán trưởng",
                    "status": "PENDING",
                    "sla_info": sla_info,
                    "escalated_at": escalated_at,
                    "delegation_pairs": [
                        {"from_username": "ktt_01", "to_username": "ktt_deputy", "reason": "Công tác"}
                    ],
                },
            ],
        }
        return render_approval_flow_tracker(timeline)

    root_ok = _build_tracker({"status": "ON_TRACK", "label": "Còn 6 giờ"})
    txt_ok = _collect_text(root_ok)
    assert "user_b (ủy quyền từ user_a)" in txt_ok
    assert "Còn 6 giờ" in txt_ok
    assert "ktt_01 ⇄ ktt_deputy" in txt_ok
    assert len(_find_by_class(root_ok, "is-on-track")) == 1
    assert "!" not in txt_ok

    root_warn = _build_tracker({"status": "WARNING", "label": "Sắp quá hạn · còn 40 phút"})
    assert "Sắp quá hạn · còn 40 phút" in _collect_text(root_warn)
    assert len(_find_by_class(root_warn, "is-warning")) == 1

    root_breach = _build_tracker(
        {"status": "BREACHED", "label": "Quá hạn 2 giờ"},
        escalated_at="2026-12-10T05:00:00+00:00",
    )
    txt_breach = _collect_text(root_breach)
    assert "Quá hạn 2 giờ · Đã leo thang" in txt_breach
    assert len(_find_by_class(root_breach, "is-breached")) == 1


def test_history_modal_sla_delegation_and_admin_reassign_visibility() -> None:
    base_timeline: dict[str, Any] = {
        "instance": {
            "policy_code": "WF_SLA_01",
            "policy_name": "Quy trình SLA 2 cấp",
            "policy_version": 2,
            "round_no": 1,
            "status": "IN_PROGRESS",
            "submitted_by": "op_01",
            "submitted_at": "2026-12-10T01:00:00+00:00",
            "snapshot_sha256": "deadbeef1234567890",
        },
        "current_round_tasks": [
            {
                "round_no": 1,
                "step_no": 1,
                "step_name": "Kiểm soát",
                "assigned_type": "USERS",
                "assigned_refs": ["user_a"],
                "approval_mode": "QUORUM",
                "quorum_count": 2,
                "allow_bulk": True,
                "status": "APPROVED",
                "acted_by": "user_b",
                "delegated_from_username": "user_a",
                "acted_at": "2026-12-10T02:00:00+00:00",
            },
            {
                "round_no": 1,
                "step_no": 2,
                "step_name": "Ban giám đốc",
                "assigned_type": "USERS",
                "assigned_refs": ["cfo_01"],
                "pending_approvers": ["cfo_01", "cfo_proxy"],
                "status": "PENDING",
                "created_at": "2026-12-10T02:00:01+00:00",
                "sla_info": {"status": "BREACHED", "label": "Quá hạn 3 giờ"},
                "escalated_at": "2026-12-10T05:00:00+00:00",
                "delegation_pairs": [
                    {"from_username": "cfo_01", "to_username": "cfo_proxy", "reason": "Họp ngoài"}
                ],
            },
        ],
        "can_admin_reassign": True,
    }

    modal_admin = render_approval_history_modal_content(
        base_timeline,
        reassign_btn_id="ocr-modal-admin-reassign-btn",
    )
    txt_admin = _collect_text(modal_admin)
    assert "Duyệt bởi user_b (ủy quyền từ user_a)" in txt_admin
    assert "Quorum 2" in txt_admin
    assert "Duyệt hàng loạt" in txt_admin
    assert "Quá hạn 3 giờ" in txt_admin
    assert "Đã leo thang" in txt_admin
    assert "cfo_01 ⇄ cfo_proxy" in txt_admin
    assert "Điều phối lại cấp đang chờ" in txt_admin
    assert len(_find_by_id(modal_admin, "ocr-modal-admin-reassign-btn")) == 1
    assert "!" not in txt_admin
    for cid in _all_ids(modal_admin):
        assert not str(cid).endswith("-body")

    # Không hiển thị nút điều phối khi can_admin_reassign=False
    non_admin_tl = {**base_timeline, "can_admin_reassign": False}
    modal_non_admin = render_approval_history_modal_content(
        non_admin_tl,
        reassign_btn_id="ocr-modal-admin-reassign-btn",
    )
    assert len(_find_by_id(modal_non_admin, "ocr-modal-admin-reassign-btn")) == 0
    assert "Điều phối lại cấp đang chờ" not in _collect_text(modal_non_admin)

    # Không hiển thị nút điều phối khi không truyền reassign_btn_id
    modal_no_id = render_approval_history_modal_content(base_timeline)
    assert "Điều phối lại cấp đang chờ" not in _collect_text(modal_no_id)


def test_delegation_drawer_and_list_rules_and_permissions() -> None:
    user_opts = [
        {"value": "1", "label": "admin"},
        {"value": "2", "label": "ktt_01"},
        {"value": "3", "label": "ktt_02"},
    ]
    policy_opts = [{"value": "10", "label": "WF_OCR_2STEP · Duyệt hóa đơn 2 cấp"}]

    # 1. Admin drawer: from_user visible & enabled
    drawer_admin = render_delegation_drawer(
        "aw",
        is_admin=True,
        user_options=user_opts,
        policy_options=policy_opts,
    )
    assert drawer_admin.id == "aw-delegation-drawer"
    assert drawer_admin.position == "right"
    assert drawer_admin.size == "lg"
    assert drawer_admin.title == "Ủy quyền phê duyệt khi vắng mặt"

    expected_ids = [
        "aw-delegation-drawer",
        "aw-del-from-user",
        "aw-del-to-user",
        "aw-del-entity",
        "aw-del-policy",
        "aw-del-valid-from",
        "aw-del-valid-to",
        "aw-del-reason",
        "aw-del-save-btn",
        "aw-del-reset-btn",
        "aw-del-list-wrap",
    ]
    for eid in expected_ids:
        assert len(_find_by_id(drawer_admin, eid)) == 1, f"Thiếu ID bắt buộc: {eid}"

    # CAND-UI-004: Không ID nào kết thúc bằng '-body'
    for cid in _all_ids(drawer_admin):
        assert not str(cid).endswith("-body"), f"Vi phạm CAND-UI-004: {cid}"

    from_admin = _find_by_id(drawer_admin, "aw-del-from-user")[0]
    assert from_admin.disabled is False
    assert len(_find_by_class(drawer_admin, "is-hidden")) == 0

    # UI-007: Kiểm tra không chứa 'VD:', không chứa '!', không chứa emoji
    txt_admin = _collect_text(drawer_admin)
    assert "Chưa có lịch ủy quyền phê duyệt nào." in txt_admin
    assert "!" not in txt_admin
    for node in _walk(drawer_admin):
        lbl = getattr(node, "label", None)
        if isinstance(lbl, str):
            assert "VD:" not in lbl
            assert "!" not in lbl

    # 2. Non-admin drawer: from_user hidden & disabled
    drawer_op = render_delegation_drawer(
        "ocr",
        is_admin=False,
        user_options=user_opts,
        policy_options=policy_opts,
    )
    from_op = _find_by_id(drawer_op, "ocr-del-from-user")[0]
    assert from_op.disabled is True
    assert len(_find_by_class(drawer_op, "is-hidden")) == 1

    # 3. Delegation list: 4 statuses + owner/admin revoke button visibility
    items = [
        {
            "id": 101,
            "from_user_id": 2,
            "from_username": "ktt_01",
            "to_username": "ktt_02",
            "entity_type": "OCR_DOC",
            "policy_id": 10,
            "policy_name": "Duyệt hóa đơn 2 cấp",
            "valid_from": "2026-01-01T00:00:00+00:00",
            "valid_to": "2099-12-31T00:00:00+00:00",
            "reason": "Nghỉ phép",
            "status": "ACTIVE",
            "is_active": True,
        },
        {
            "id": 102,
            "from_user_id": 3,
            "from_username": "ktt_02",
            "to_username": "cfo_01",
            "entity_type": "*",
            "valid_from": "2099-01-01T00:00:00+00:00",
            "valid_to": "2099-01-10T00:00:00+00:00",
            "status": "UPCOMING",
            "is_active": True,
        },
        {
            "id": 103,
            "from_user_id": 2,
            "from_username": "ktt_01",
            "to_username": "cfo_01",
            "entity_type": "ISSUE",
            "valid_from": "2025-01-01T00:00:00+00:00",
            "valid_to": "2025-01-05T00:00:00+00:00",
            "status": "EXPIRED",
            "is_active": True,
        },
        {
            "id": 104,
            "from_user_id": 2,
            "from_username": "ktt_01",
            "to_username": "admin",
            "entity_type": "*",
            "valid_from": "2026-06-01T00:00:00+00:00",
            "valid_to": "2026-06-10T00:00:00+00:00",
            "status": "REVOKED",
            "is_active": False,
        },
    ]

    # Owner (user_id=2, non-admin): chỉ thấy nút Thu hồi ở bản ghi 101 (ACTIVE của mình), không ở 102/103/104
    list_owner = render_delegation_list(items, prefix="ocr", current_user_id=2, is_admin=False)
    owner_txt = _collect_text(list_owner)
    assert "ktt_01 ⇄ ktt_02" in owner_txt
    assert "Đang hiệu lực" in owner_txt
    assert "Sắp tới" in owner_txt
    assert "Hết hạn" in owner_txt
    assert "Đã thu hồi" in owner_txt
    assert "!" not in owner_txt
    assert len(_find_by_id(list_owner, {"type": "ocr-del-revoke", "id": 101})) == 1
    assert len(_find_by_id(list_owner, {"type": "ocr-del-revoke", "id": 102})) == 0
    assert len(_find_by_id(list_owner, {"type": "ocr-del-revoke", "id": 103})) == 0
    assert len(_find_by_id(list_owner, {"type": "ocr-del-revoke", "id": 104})) == 0

    # Admin: thấy nút Thu hồi ở cả 101 (ACTIVE) và 102 (UPCOMING), không ở 103 (EXPIRED) / 104 (REVOKED)
    list_admin = render_delegation_list(items, prefix="aw", current_user_id=1, is_admin=True)
    assert len(_find_by_id(list_admin, {"type": "aw-del-revoke", "id": 101})) == 1
    assert len(_find_by_id(list_admin, {"type": "aw-del-revoke", "id": 102})) == 1
    assert len(_find_by_id(list_admin, {"type": "aw-del-revoke", "id": 103})) == 0
    assert len(_find_by_id(list_admin, {"type": "aw-del-revoke", "id": 104})) == 0


def test_delegation_vn_datetime_shared_helpers() -> None:
    """Finding #13: Helper giờ VN dùng chung cho Drawer Ủy quyền."""
    # Naive UTC 2026-12-10 01:30 -> VN UTC+7 2026-12-10T08:30 .. 2026-12-17T08:30
    start_s, end_s = default_delegation_window_vn(datetime(2026, 12, 10, 1, 30))
    assert start_s == "2026-12-10T08:30"
    assert end_s == "2026-12-17T08:30"

    # Aware UTC input cho kết quả tương đương
    start_a, end_a = default_delegation_window_vn(datetime(2026, 12, 10, 1, 30, tzinfo=timezone.utc))
    assert (start_a, end_a) == (start_s, end_s)

    # Chuyển đổi VN datetime-local và ISO có múi giờ về UTC ISO
    assert vn_datetime_local_to_utc_iso(None) == ""
    assert vn_datetime_local_to_utc_iso("   ") == ""
    assert vn_datetime_local_to_utc_iso("2026-12-11T08:00") == "2026-12-11T01:00:00"
    assert vn_datetime_local_to_utc_iso("2026-12-11T08:00:00+07:00") == "2026-12-11T01:00:00"
    assert vn_datetime_local_to_utc_iso("2026-12-11T01:00:00Z") == "2026-12-11T01:00:00"


def test_step4a_components_have_no_hex_colors_or_exclamation() -> None:
    root = Path(__file__).resolve().parent.parent.parent
    hex_pat = re.compile(r"#[0-9a-fA-F]{3,6}\b")
    for rel in (
        "app/ui/components/approval_flow_diagram.py",
        "app/ui/components/approval_delegation_drawer.py",
    ):
        src = (root / rel).read_text(encoding="utf-8")
        for i, line in enumerate(src.splitlines(), 1):
            if line.strip().startswith("#"):
                continue
            assert not hex_pat.search(line), f"Không được viết mã hex cứng tại {rel}:{i}: {line}"
