"""Component Sơ đồ luồng các bước duyệt trực quan dùng chung (Task 132–133 — Bước 4A).

Kiến trúc Structured HTML Cards + CSS Design Tokens (`.aflow-*`) + Lucide Icons:
- Không phụ thuộc thư viện JS ngoài (không dùng ``mermaid.min.js``), render nhanh (< 5 ms).
- Tương thích 100% chế độ Sáng / Tối qua biến CSS trong ``app/ui/assets/tokens.css``.
- Tham số hóa theo ``entity_type`` để tái sử dụng cho OCR Chứng từ, Issue, Template, Dataset Batch.
- Hỗ trợ hiển thị Quorum, Duyệt hàng loạt, nhánh SLA & Leo thang quá hạn, Ủy quyền phê duyệt
  và nút Điều phối lại cấp đang chờ dành cho Admin.

Hàm public:
1. ``render_approval_flow_builder(...)`` — Canvas dọc có cấu trúc cho ``/approval-workflows``.
2. ``render_approval_flow_tracker(...)`` — Thanh tiến độ ngang gọn cho ``/ocr-documents`` & ``/issues``.
3. ``render_approval_history_modal_content(...)`` — Nội dung Modal sơ đồ đầy đủ và lịch sử vòng duyệt.
4. ``format_vn_datetime(...)`` — Định dạng chuỗi thời gian UTC sang giờ Việt Nam (+07).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import dash_mantine_components as dmc
from dash import html
from dash_iconify import DashIconify

from app.engine.approval_rules import describe_condition_group
from app.schemas.approval import (
    APPROVAL_MODE_LABELS,
    ENTITY_TYPE_LABELS,
    MAKER_CHECKER_LABELS,
    SEND_BACK_TARGET_LABELS,
    TRIGGER_MODE_LABELS,
)

# ---------------------------------------------------------------------------
# Ánh xạ trạng thái chuẩn (màu luôn đi kèm icon Lucide + nhãn tiếng Việt)
# ---------------------------------------------------------------------------

STEP_TASK_STATUS_META: dict[str, tuple[str, str, str, str]] = {
    # status -> (mantine_color, lucide_icon, vietnamese_label, css_class)
    "APPROVED": ("ok", "lucide:check-circle-2", "Đã duyệt", "is-approved"),
    "PENDING": ("info", "lucide:clock", "Đang chờ", "is-pending"),
    "SKIPPED": ("off", "lucide:fast-forward", "Tự động bỏ qua", "is-skipped"),
    "SENT_BACK": ("warn", "lucide:corner-up-left", "Trả về sửa", "is-sent-back"),
    "REJECTED": ("crit", "lucide:x-circle", "Từ chối", "is-rejected"),
    "WAITING": ("off", "lucide:circle-dashed", "Chưa tới", "is-waiting"),
    "CANCELLED": ("off", "lucide:ban", "Đã hủy", "is-cancelled"),
}

INSTANCE_STATUS_META: dict[str, tuple[str, str, str]] = {
    "IN_PROGRESS": ("info", "lucide:clock", "Đang trình duyệt"),
    "SENT_BACK": ("warn", "lucide:corner-up-left", "Trả về sửa"),
    "APPROVED": ("ok", "lucide:check-circle-2", "Đã phê duyệt"),
    "REJECTED": ("crit", "lucide:x-circle", "Đã từ chối"),
    "CANCELLED": ("off", "lucide:ban", "Đã hủy"),
}

_BUILDER_ENTITY_LABELS: dict[str, str] = {
    **ENTITY_TYPE_LABELS,
    "ISSUE": "Chênh lệch đối soát (ISSUE)",
}

_NOTIFY_CHANNEL_CHIP_META: dict[str, tuple[str, str]] = {
    "IN_APP": ("Chuông", "lucide:bell"),
    "EMAIL": ("Email", "lucide:mail"),
    "CHAT": ("Chat", "lucide:message-square"),
}

_SLA_STATUS_META: dict[str, tuple[str, str, str]] = {
    # status -> (lucide_icon, css_class, default_label)
    "ON_TRACK": ("lucide:clock", "is-on-track", "Đúng hạn SLA"),
    "WARNING": ("lucide:alert-triangle", "is-warning", "Sắp quá hạn"),
    "BREACHED": ("lucide:flame", "is-breached", "Quá hạn SLA"),
}


def _is_truthy_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val != 0
    if isinstance(val, str):
        return val.strip().upper() in {"Y", "TRUE", "1", "YES"}
    return False


def _safe_positive_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        parsed = int(val)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _render_step_feature_badges(step: dict[str, Any]) -> list[Any]:
    """Dựng các badge gọn cho Quorum và Duyệt hàng loạt trên thẻ cấp duyệt."""
    badges: list[Any] = []
    mode = str(step.get("approval_mode") or "ANY_ONE").strip().upper()
    quorum = _safe_positive_int(step.get("quorum_count"))
    if mode == "QUORUM" and quorum is not None:
        badges.append(
            dmc.Badge(
                f"Quorum {quorum}",
                color="purple",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:users", width=11),
            )
        )
    if _is_truthy_flag(step.get("allow_bulk")):
        badges.append(
            dmc.Badge(
                "Duyệt hàng loạt",
                color="teal",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:layers", width=11),
            )
        )
    return badges


def _render_sla_branch(step: dict[str, Any]) -> html.Div | None:
    """Dựng nhánh cấu hình SLA & Leo thang quá hạn trên thẻ cấp duyệt (Builder mode)."""
    sla_hours = _safe_positive_int(step.get("sla_hours"))
    if sla_hours is None:
        return None

    cal_mode = str(step.get("sla_calendar_mode") or "WALL_CLOCK").strip().upper()
    cal_label = "Giờ làm việc" if cal_mode == "BUSINESS_HOURS" else "Giờ thực"
    sla_text = f"SLA {sla_hours} giờ ({cal_label})"

    remind_min = _safe_positive_int(step.get("remind_before_minutes"))
    if remind_min is not None:
        sla_text += f" · Nhắc trước {remind_min} phút"

    esc_action = str(step.get("escalation_action") or "NONE").strip().upper()
    esc_refs = [str(x).strip() for x in (step.get("escalate_to_refs") or []) if str(x).strip()]
    esc_refs_txt = ", ".join(esc_refs) if esc_refs else "Chưa chỉ định"
    if esc_action == "WARN_ONLY":
        esc_text = "→ Quá hạn: Cảnh báo quá hạn"
    elif esc_action == "ESCALATE_TO":
        esc_text = f"→ Quá hạn: Leo thang sang {esc_refs_txt}"
    elif esc_action == "AUTO_SKIP_IF_CLEAN":
        esc_text = "→ Quá hạn: Tự bỏ qua nếu sạch lỗi"
    else:
        esc_text = "→ Không leo thang"

    channel_chips: list[Any] = []
    seen_channels: set[str] = set()
    for raw_ch in step.get("notify_channels") or []:
        ch = str(raw_ch or "").strip().upper()
        if ch in _NOTIFY_CHANNEL_CHIP_META and ch not in seen_channels:
            seen_channels.add(ch)
            ch_label, ch_icon = _NOTIFY_CHANNEL_CHIP_META[ch]
            channel_chips.append(
                html.Span(
                    [
                        DashIconify(icon=ch_icon, width=11),
                        html.Span(ch_label),
                    ],
                    className="aflow-sla-channel-chip",
                )
            )

    content_rows: list[Any] = [
        html.Div(sla_text, className="aflow-sla-branch-main"),
        html.Div(esc_text, className="aflow-sla-branch-esc"),
    ]
    if channel_chips:
        content_rows.append(html.Div(channel_chips, className="aflow-sla-channel-row"))

    return html.Div(
        [
            DashIconify(icon="lucide:timer", width=13),
            html.Div(content_rows, className="aflow-sla-branch-body"),
        ],
        className="aflow-sla-branch",
    )


def _render_sla_chip(
    task: dict[str, Any],
    *,
    include_escalated_suffix: bool = True,
) -> html.Div | None:
    """Dựng chip trạng thái SLA 3 mức (ON_TRACK / WARNING / BREACHED) kèm icon + chữ tiếng Việt."""
    sla_info = task.get("sla_info")
    if not isinstance(sla_info, dict):
        return None
    sla_status = str(sla_info.get("status") or "NONE").strip().upper()
    meta = _SLA_STATUS_META.get(sla_status)
    if meta is None:
        return None
    icon_name, state_cls, default_label = meta
    label = str(sla_info.get("label") or "").strip() or default_label
    if include_escalated_suffix and task.get("escalated_at"):
        label = f"{label} · Đã leo thang"
    return html.Div(
        [
            DashIconify(icon=icon_name, width=12),
            html.Span(label),
        ],
        className=f"aflow-sla-chip {state_cls}",
    )


def _render_delegation_pair_chips(pairs: Any) -> list[Any]:
    """Dựng các chip gọn `user_A ⇄ user_B` khi cấp đang chờ có ủy quyền hiệu lực."""
    if not isinstance(pairs, list) or not pairs:
        return []
    chips: list[Any] = []
    for item in pairs:
        if not isinstance(item, dict):
            continue
        frm = str(item.get("from_username") or "").strip()
        to = str(item.get("to_username") or "").strip()
        if not frm or not to:
            continue
        reason = str(item.get("reason") or "").strip()
        chips.append(
            html.Span(
                [
                    DashIconify(icon="lucide:arrow-left-right", width=11),
                    html.Span(f"{frm} ⇄ {to}"),
                ],
                className="aflow-delegation-chip",
                title=reason or None,
            )
        )
    return chips


def _render_sim_extras(sim_step: dict[str, Any]) -> list[Any]:
    """Dựng thông tin mở rộng của Dry-run: hạn SLA dự kiến, ủy quyền hiệu lực và ủy quyền bị chặn."""
    extras: list[Any] = []
    predicted_due = sim_step.get("predicted_due_at")
    if predicted_due:
        extras.append(
            html.Div(
                [
                    DashIconify(icon="lucide:calendar-clock", width=13),
                    html.Span(f"Hạn SLA dự kiến: {format_vn_datetime(predicted_due)}"),
                ],
                className="aflow-sim-detail",
            )
        )

    for pair in sim_step.get("delegation_pairs") or []:
        if not isinstance(pair, dict):
            continue
        frm = str(pair.get("from_username") or "").strip()
        to = str(pair.get("to_username") or "").strip()
        if not frm or not to:
            continue
        reason = str(pair.get("reason") or "").strip()
        text = f"Ủy quyền: {frm} ⇄ {to}" + (f" · {reason}" if reason else "")
        extras.append(
            html.Div(
                [
                    DashIconify(icon="lucide:arrow-left-right", width=13),
                    html.Span(text),
                ],
                className="aflow-sim-delegation",
            )
        )

    blocked = sim_step.get("blocked_delegations") or []
    if isinstance(blocked, list) and blocked:
        for item in blocked:
            if isinstance(item, dict):
                frm = str(item.get("from_username") or "").strip()
                to = str(item.get("to_username") or "").strip()
                reason = str(item.get("reason") or "").strip()
                if frm and to:
                    b_text = f"Chặn ủy quyền (Maker-Checker): {frm} ⇄ {to}" + (
                        f" · {reason}" if reason else ""
                    )
                else:
                    b_text = reason or "Chặn ủy quyền do quy tắc kiểm soát Maker-Checker"
            else:
                b_text = str(item or "").strip() or "Chặn ủy quyền do quy tắc kiểm soát Maker-Checker"
            extras.append(
                html.Div(
                    [
                        DashIconify(icon="lucide:shield-alert", width=13),
                        html.Span(b_text),
                    ],
                    className="aflow-sim-blocked",
                )
            )
    return extras

# ---------------------------------------------------------------------------
# Hàm thuần hỗ trợ định dạng điều kiện & trích xuất dữ liệu an toàn
# ---------------------------------------------------------------------------


def summarize_condition_group(
    group: dict[str, Any] | None,
    *,
    field_labels: dict[str, str] | None = None,
) -> str:
    """Chuyển cấu trúc ConditionGroupDTO (dict) thành chuỗi mô tả ngắn dễ đọc."""
    if not isinstance(group, dict):
        return ""
    return describe_condition_group(group, field_labels)


def _format_approver_line(step: dict[str, Any]) -> tuple[str, str]:
    """Trả về (lucide_icon, chuỗi hiển thị người duyệt)."""
    approver_type = str(step.get("approver_type") or step.get("assigned_type") or "ROLE").upper()
    refs = step.get("approver_refs")
    if refs is None:
        refs = step.get("assigned_refs")
    clean_refs = [str(x).strip() for x in (refs or []) if str(x).strip()]
    joined = ", ".join(clean_refs) if clean_refs else "Chưa chỉ định"
    if approver_type == "USERS":
        return "lucide:user-check", f"Người dùng: {joined}"
    return "lucide:users", f"Vai trò: {joined}"


def _format_approval_mode(step: dict[str, Any]) -> str:
    mode = str(step.get("approval_mode") or "ANY_ONE").upper()
    if mode == "QUORUM":
        q = step.get("quorum_count")
        return f"Đủ {q} người duyệt" if q else APPROVAL_MODE_LABELS["QUORUM"]
    return APPROVAL_MODE_LABELS.get(mode, mode)


def _format_send_back_target(step: dict[str, Any]) -> str:
    target = str(step.get("send_back_target") or "SUBMITTER").upper()
    if target == "PREVIOUS_STEP":
        return "Trả về: Cấp liền trước"
    return f"Trả về: {SEND_BACK_TARGET_LABELS.get(target, 'Người trình ban đầu')}"


def _normalize_simulation_steps(simulation: dict[str, Any] | None) -> dict[int, dict[str, Any]]:
    if not isinstance(simulation, dict):
        return {}
    raw = simulation.get("steps") or simulation.get("step_results") or simulation.get("nodes") or []
    out: dict[int, dict[str, Any]] = {}
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict) and item.get("step_no") is not None:
                out[int(item["step_no"])] = item
    return out


def _group_lint_issues(
    lint_issues: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    policy_issues: list[dict[str, Any]] = []
    step_issues: dict[int, list[dict[str, Any]]] = {}
    for issue in lint_issues or []:
        if not isinstance(issue, dict):
            continue
        raw_step = issue.get("step_no")
        if raw_step is None:
            policy_issues.append(issue)
        else:
            step_issues.setdefault(int(raw_step), []).append(issue)
    return policy_issues, step_issues


def _render_lint_badges(issues: list[dict[str, Any]]) -> html.Div | None:
    if not issues:
        return None
    rows: list[Any] = []
    for issue in issues:
        sev = str(issue.get("severity") or issue.get("level") or "WARNING").upper()
        is_err = sev == "ERROR"
        badge_color = "red" if is_err else "yellow"
        icon_name = "lucide:alert-circle" if is_err else "lucide:alert-triangle"
        label = "Lỗi" if is_err else "Cảnh báo"
        msg = str(issue.get("message") or "").strip()
        row_cls = "aflow-lint-row is-error" if is_err else "aflow-lint-row is-warn"
        rows.append(
            html.Div(
                [
                    dmc.Badge(
                        label,
                        color=badge_color,
                        variant="light",
                        size="xs",
                        leftSection=DashIconify(icon=icon_name, width=12),
                        style={"flexShrink": 0},
                    ),
                    html.Span(msg, className="aflow-lint-msg"),
                ],
                className=row_cls,
            )
        )
    return html.Div(rows, className="aflow-lint-list")


def _render_sim_badge(sim_step: dict[str, Any]) -> tuple[str, html.Div | None]:
    """Trả về (css_state_class, component badge mô phỏng cho 1 cấp)."""
    status = str(sim_step.get("status") or sim_step.get("outcome") or "").upper()
    reason = str(
        sim_step.get("reason")
        or sim_step.get("skip_reason")
        or sim_step.get("conflict_reason")
        or sim_step.get("message")
        or ""
    ).strip()
    approvers = (
        sim_step.get("eligible_approvers")
        or sim_step.get("approvers")
        or sim_step.get("resolved_approvers")
        or []
    )
    approvers_txt = ", ".join(str(a) for a in approvers if str(a).strip())

    if status == "WILL_RUN":
        detail = f"Sẽ chạy cấp · Người duyệt hợp lệ: {approvers_txt}" if approvers_txt else "Sẽ chạy cấp"
        return (
            "sim-active",
            html.Div(
                [
                    DashIconify(icon="lucide:check-circle-2", width=14),
                    html.Span(detail),
                ],
                className="aflow-sim-pill is-run",
            ),
        )
    if status == "WILL_SKIP":
        detail = f"Tự động bỏ qua · {reason}" if reason else "Tự động bỏ qua"
        return (
            "sim-skipped",
            html.Div(
                [
                    DashIconify(icon="lucide:fast-forward", width=14),
                    html.Span(detail),
                ],
                className="aflow-sim-pill is-skip",
            ),
        )
    if status == "MAKER_CHECKER_CONFLICT":
        detail = f"Xung đột Maker-Checker · {reason}" if reason else "Xung đột Maker-Checker"
        return (
            "sim-conflict",
            html.Div(
                [
                    DashIconify(icon="lucide:shield-alert", width=14),
                    html.Span(detail),
                ],
                className="aflow-sim-pill is-conflict",
            ),
        )
    return ("", None)


def _render_vertical_connector(
    *,
    after_step: int | None = None,
    can_insert: bool = False,
    insert_aria_label: str = "Chèn cấp duyệt",
    sim_state: str = "",
) -> html.Div:
    """Đường nối dọc giữa 2 node (kèm nút `[+]` chèn cấp ở chế độ Builder)."""
    conn_cls = "aflow-connector"
    if sim_state == "sim-active":
        conn_cls += " is-sim-active"
    elif sim_state == "sim-skipped":
        conn_cls += " is-sim-skipped"
    elif sim_state == "sim-conflict":
        conn_cls += " is-sim-conflict"

    children: list[Any] = [html.Div(className="aflow-conn-stem")]
    if can_insert and after_step is not None:
        children.append(
            dmc.Tooltip(
                label=insert_aria_label,
                position="right",
                withArrow=True,
                children=dmc.ActionIcon(
                    DashIconify(icon="lucide:plus", width=13),
                    id={"type": "aw-flow-insert", "after_step": after_step},
                    variant="outline",
                    color="primary",
                    radius="xl",
                    size="sm",
                    className="aflow-insert-btn",
                    **{"aria-label": insert_aria_label},
                ),
            )
        )
        children.append(html.Div(className="aflow-conn-stem"))

    children.append(
        html.Span(
            DashIconify(icon="lucide:chevron-down", width=14),
            className="aflow-conn-arrow",
        )
    )
    return html.Div(children, className=conn_cls)


# ---------------------------------------------------------------------------
# 1. Public API — Mode Builder (Canvas dọc trên /approval-workflows)
# ---------------------------------------------------------------------------


def render_approval_flow_builder(
    policy: dict[str, Any],
    steps: list[dict[str, Any]],
    *,
    selected_step_no: int | None = None,
    lint_issues: list[dict[str, Any]] | None = None,
    simulation: dict[str, Any] | None = None,
    can_edit: bool = True,
    field_labels: dict[str, str] | None = None,
    condition_summary: str = "",
) -> html.Div:
    """Dựng Structured Vertical Flow Canvas (mode='builder') cho trang /approval-workflows."""
    policy_data = policy or {}
    sorted_steps = sorted(
        [dict(s) for s in (steps or [])],
        key=lambda item: int(item.get("step_no") or 0),
    )

    policy_lint, step_lint_map = _group_lint_issues(lint_issues)
    sim_step_map = _normalize_simulation_steps(simulation)
    has_sim = isinstance(simulation, dict)
    sim_matched = bool(simulation.get("matched", True)) if has_sim and simulation is not None else False

    # --- Node 1: Trigger Card ---
    entity_type = str(policy_data.get("entity_type") or "OCR_DOC").upper()
    entity_label = _BUILDER_ENTITY_LABELS.get(entity_type, entity_type)
    priority = policy_data.get("priority")
    priority_txt = f"Ưu tiên {priority}" if priority is not None else "Ưu tiên 100"
    trigger_mode = str(policy_data.get("trigger_mode") or "MANUAL_SUBMIT").upper()
    trigger_label = TRIGGER_MODE_LABELS.get(trigger_mode, trigger_mode)
    mc_mode = str(policy_data.get("maker_checker_mode") or "NO_SELF_APPROVE").upper()
    mc_label = MAKER_CHECKER_LABELS.get(mc_mode, mc_mode)

    scope = policy_data.get("scope_filter") or {}
    doc_types = [str(x) for x in (scope.get("doc_type_codes") or []) if str(x).strip()]
    channels = [str(x) for x in (scope.get("source_channels") or []) if str(x).strip()]
    if entity_type == "ISSUE" and not doc_types and not channels:
        scope_parts = ["Mọi bản ghi chênh lệch đối soát"]
    else:
        scope_parts = [
            f"Loại chứng từ: {', '.join(doc_types)}" if doc_types else "Mọi loại chứng từ",
            f"Kênh: {', '.join(channels)}" if channels else "Mọi kênh tiếp nhận",
        ]

    resolved_cond = condition_summary.strip() or summarize_condition_group(
        policy_data.get("condition_rules"),
        field_labels=field_labels,
    )
    if not resolved_cond:
        resolved_cond = (
            "Áp dụng cho mọi hồ sơ chênh lệch trong phạm vi"
            if entity_type == "ISSUE"
            else "Áp dụng cho mọi chứng từ trong phạm vi"
        )

    trigger_badges: list[Any] = [
        dmc.Badge(
            entity_label,
            color="primary",
            variant="light",
            size="xs",
            leftSection=DashIconify(icon="lucide:layers", width=11),
        ),
        dmc.Badge(priority_txt, color="purple", variant="light", size="xs"),
    ]
    if has_sim:
        if sim_matched:
            trigger_badges.append(
                dmc.Badge(
                    "Khớp quy trình",
                    color="ok",
                    variant="light",
                    size="xs",
                    leftSection=DashIconify(icon="lucide:check-circle-2", width=11),
                )
            )
        else:
            trigger_badges.append(
                dmc.Badge(
                    "Không khớp quy trình",
                    color="off",
                    variant="light",
                    size="xs",
                    leftSection=DashIconify(icon="lucide:x-circle", width=11),
                )
            )

    trigger_children: list[Any] = [
        html.Div(
            [
                html.Div(
                    [
                        DashIconify(icon="lucide:play-circle", width=15),
                        html.Span("KHỞI TẠO QUY TRÌNH", className="aflow-node-kicker"),
                    ],
                    className="aflow-node-title-row",
                ),
                html.Div(trigger_badges, className="aflow-badge-row"),
            ],
            className="aflow-node-head",
        ),
        html.Div(
            [
                html.Div(
                    [
                        DashIconify(icon="lucide:target", width=13),
                        html.Span(" · ".join(scope_parts)),
                    ],
                    className="aflow-meta-line",
                ),
                html.Div(
                    [
                        DashIconify(icon="lucide:zap", width=13),
                        html.Span(f"Kích hoạt: {trigger_label} · {mc_label}"),
                    ],
                    className="aflow-meta-line",
                ),
                html.Div(
                    [
                        DashIconify(icon="lucide:filter", width=13),
                        html.Span(f"Điều kiện: {resolved_cond}"),
                    ],
                    className="aflow-cond-box",
                ),
            ],
            className="aflow-node-content",
        ),
    ]
    policy_lint_node = _render_lint_badges(policy_lint)
    if policy_lint_node is not None:
        trigger_children.append(policy_lint_node)

    trigger_cls = "aflow-node aflow-node-trigger"
    if has_sim:
        trigger_cls += " sim-active" if sim_matched else " sim-skipped"

    flow_nodes: list[Any] = [html.Div(trigger_children, className=trigger_cls)]

    # --- Node 2..N+1: Step Cards (hoặc Empty Node) ---
    if not sorted_steps:
        flow_nodes.append(_render_vertical_connector(can_insert=False))
        empty_children: list[Any] = [
            DashIconify(icon="lucide:git-pull-request-arrow", width=22),
            html.Div("Chưa có cấp phê duyệt nào", className="aflow-empty-title"),
            html.Div(
                "Thêm cấp duyệt để thiết lập chuỗi kiểm soát theo vai trò hoặc người dùng.",
                className="aflow-empty-desc",
            ),
        ]
        if can_edit:
            empty_children.append(
                dmc.Button(
                    "Thêm cấp duyệt đầu tiên",
                    id={"type": "aw-flow-insert", "after_step": 0},
                    size="xs",
                    variant="light",
                    color="primary",
                    leftSection=DashIconify(icon="lucide:plus", width=14),
                    mt=6,
                    **{"aria-label": "Chèn cấp duyệt đầu tiên"},
                )
            )
        flow_nodes.append(html.Div(empty_children, className="aflow-node aflow-node-empty"))
        flow_nodes.append(_render_vertical_connector(can_insert=False))
    else:
        first_step_no = int(sorted_steps[0].get("step_no") or 1)
        first_sim_cls = _render_sim_badge(sim_step_map[first_step_no])[0] if first_step_no in sim_step_map else ""
        flow_nodes.append(
            _render_vertical_connector(
                after_step=0,
                can_insert=can_edit,
                insert_aria_label="Chèn cấp duyệt đầu tiên",
                sim_state=first_sim_cls,
            )
        )

        total_steps = len(sorted_steps)
        for idx, step in enumerate(sorted_steps):
            step_no = int(step.get("step_no") or (idx + 1))
            step_name = str(step.get("step_name") or f"Cấp duyệt {step_no}")
            is_selected = selected_step_no is not None and int(selected_step_no) == step_no

            sim_cls = ""
            sim_badge_node: html.Div | None = None
            if step_no in sim_step_map:
                sim_cls, sim_badge_node = _render_sim_badge(sim_step_map[step_no])

            card_cls = "aflow-node aflow-node-step"
            if is_selected:
                card_cls += " is-selected"
            if sim_cls:
                card_cls += f" {sim_cls}"

            select_btn = html.Button(
                [
                    html.Span(f"Cấp {step_no}", className="aflow-step-num"),
                    html.Span(step_name, className="aflow-step-name"),
                ],
                id={"type": "aw-flow-select", "step_no": step_no},
                type="button",
                className="aflow-step-select-btn",
                **{"aria-label": f"Chọn cấp {step_no}: {step_name}"},  # type: ignore[arg-type]
            )

            header_items: list[Any] = [select_btn]
            if can_edit:
                header_items.append(
                    html.Div(
                        [
                            dmc.Tooltip(
                                label="Di chuyển lên",
                                position="top",
                                withArrow=True,
                                children=dmc.ActionIcon(
                                    DashIconify(icon="lucide:arrow-up", width=13),
                                    id={"type": "aw-flow-move-up", "step_no": step_no},
                                    variant="subtle",
                                    color="gray",
                                    size="sm",
                                    disabled=(idx == 0),
                                    **{"aria-label": f"Di chuyển cấp {step_no} lên"},
                                ),
                            ),
                            dmc.Tooltip(
                                label="Di chuyển xuống",
                                position="top",
                                withArrow=True,
                                children=dmc.ActionIcon(
                                    DashIconify(icon="lucide:arrow-down", width=13),
                                    id={"type": "aw-flow-move-down", "step_no": step_no},
                                    variant="subtle",
                                    color="gray",
                                    size="sm",
                                    disabled=(idx == total_steps - 1),
                                    **{"aria-label": f"Di chuyển cấp {step_no} xuống"},
                                ),
                            ),
                            dmc.Tooltip(
                                label="Xóa cấp duyệt",
                                position="top",
                                withArrow=True,
                                children=dmc.ActionIcon(
                                    DashIconify(icon="lucide:trash-2", width=13),
                                    id={"type": "aw-flow-delete", "step_no": step_no},
                                    variant="subtle",
                                    color="crit",
                                    size="sm",
                                    **{"aria-label": f"Xóa cấp {step_no}"},
                                ),
                            ),
                        ],
                        className="aflow-step-actions",
                    )
                )

            approver_icon, approver_text = _format_approver_line(step)
            mode_text = _format_approval_mode(step)
            send_back_text = _format_send_back_target(step)
            feature_badges = _render_step_feature_badges(step)

            meta_row_items: list[Any] = [
                html.Span(
                    [
                        DashIconify(icon="lucide:check-check", width=13),
                        html.Span(f"Đồng thuận: {mode_text}"),
                    ],
                    className="aflow-meta-chip",
                ),
                html.Span(
                    [
                        DashIconify(icon="lucide:corner-up-left", width=13),
                        html.Span(send_back_text),
                    ],
                    className="aflow-meta-chip",
                ),
                *feature_badges,
            ]

            body_items: list[Any] = [
                html.Div(
                    [
                        DashIconify(icon=approver_icon, width=13),
                        html.Span(approver_text),
                    ],
                    className="aflow-meta-line",
                ),
                html.Div(meta_row_items, className="aflow-meta-row"),
            ]

            skip_summary_txt = str(step.get("skip_summary") or "").strip() or summarize_condition_group(
                step.get("skip_condition"),
                field_labels=field_labels,
            )
            if skip_summary_txt:
                body_items.append(
                    html.Div(
                        [
                            DashIconify(icon="lucide:git-branch", width=13),
                            html.Span(f"Tự động bỏ qua (SKIP) nếu: {skip_summary_txt}"),
                        ],
                        className="aflow-skip-branch",
                    )
                )

            sla_branch_node = _render_sla_branch(step)
            if sla_branch_node is not None:
                body_items.append(sla_branch_node)

            step_lint_node = _render_lint_badges(step_lint_map.get(step_no, []))
            if step_lint_node is not None:
                body_items.append(step_lint_node)

            if sim_badge_node is not None:
                body_items.append(sim_badge_node)

            if step_no in sim_step_map:
                body_items.extend(_render_sim_extras(sim_step_map[step_no]))

            flow_nodes.append(
                html.Div(
                    [
                        html.Div(header_items, className="aflow-step-head"),
                        html.Div(body_items, className="aflow-node-content"),
                    ],
                    className=card_cls,
                    **{"data-step-no": str(step_no)},  # type: ignore[arg-type]
                )
            )

            flow_nodes.append(
                _render_vertical_connector(
                    after_step=step_no,
                    can_insert=can_edit,
                    insert_aria_label=f"Chèn cấp duyệt sau cấp {step_no}",
                    sim_state=sim_cls,
                )
            )

    # --- Node cuối: Completion Card ---
    post_action = policy_data.get("post_action") or {}
    emit_webhook = bool(post_action.get("emit_webhook", True))
    auto_push = bool(post_action.get("auto_push_dataset", False))
    post_chips: list[Any] = []
    if emit_webhook:
        webhook_event = "ISSUE_APPROVED" if entity_type == "ISSUE" else "OCR_DOC_APPROVED"
        post_chips.append(
            dmc.Badge(
                f"Phát Webhook {webhook_event}",
                color="info",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:webhook", width=11),
            )
        )
    if auto_push:
        post_chips.append(
            dmc.Badge(
                "Tự đẩy vào Kho dữ liệu",
                color="ok",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:database", width=11),
            )
        )
    if not post_chips:
        post_chips.append(
            html.Span("Cập nhật trạng thái chứng từ sang Đã phê duyệt", className="aflow-end-note")
        )

    end_cls = "aflow-node aflow-node-end"
    if has_sim:
        has_conflict = any(
            str(s.get("status") or s.get("outcome") or "").upper() == "MAKER_CHECKER_CONFLICT"
            for s in sim_step_map.values()
        )
        if not sim_matched:
            end_cls += " sim-skipped"
        elif has_conflict:
            end_cls += " sim-conflict"
        else:
            end_cls += " sim-active"

    flow_nodes.append(
        html.Div(
            [
                html.Div(
                    [
                        DashIconify(icon="lucide:flag", width=15),
                        html.Span("Hoàn tất phê duyệt (APPROVED)", className="aflow-end-title"),
                    ],
                    className="aflow-node-title-row",
                ),
                html.Div(post_chips, className="aflow-badge-row"),
            ],
            className=end_cls,
        )
    )

    return html.Div(flow_nodes, className="aflow-canvas")


# ---------------------------------------------------------------------------
# 2. Public API — Mode Tracker (Thanh ngang gọn trên /ocr-documents)
# ---------------------------------------------------------------------------


def _extract_task_progress(task: dict[str, Any]) -> str:
    """Tính chuỗi tiến độ k/n cho chế độ ALL/QUORUM hoặc tên người đã xử lý."""
    status = str(task.get("status") or "WAITING").upper()
    mode = str(task.get("approval_mode") or "ANY_ONE").upper()
    acted_by = str(task.get("acted_by") or "").strip()

    if mode in ("ALL", "QUORUM"):
        approvals = task.get("approvals") or []
        approved_cnt = len(approvals) if isinstance(approvals, (list, dict)) else 0
        refs = task.get("assigned_refs") or task.get("approver_refs") or []
        total_cnt = int(
            task.get("required_approvers_count")
            or task.get("required_count")
            or (task.get("quorum_count") if mode == "QUORUM" else None)
            or len(refs)
            or 0
        )
        if total_cnt > 0:
            return f"{approved_cnt}/{total_cnt} người"
        if approved_cnt > 0:
            return f"{approved_cnt} người"

    if status in ("APPROVED", "SENT_BACK", "REJECTED") and acted_by:
        return acted_by
    return ""


def _resolve_current_round_tasks(timeline: dict[str, Any], round_no: int) -> list[dict[str, Any]]:
    raw = timeline.get("current_round_tasks")
    if isinstance(raw, list):
        return sorted([dict(t) for t in raw], key=lambda item: int(item.get("step_no") or 0))
    all_tasks = _collect_all_round_tasks(timeline)
    filtered = [t for t in all_tasks if int(t.get("round_no") or 1) == round_no]
    return sorted(filtered, key=lambda item: int(item.get("step_no") or 0))


def _collect_all_round_tasks(timeline: dict[str, Any]) -> list[dict[str, Any]]:
    """Thu thập toàn bộ task qua các vòng duyệt (hỗ trợ cả flat list và grouped rounds)."""
    out: list[dict[str, Any]] = []
    flat = timeline.get("all_tasks") or timeline.get("history")
    if isinstance(flat, list) and flat:
        for item in flat:
            if isinstance(item, dict):
                out.append(dict(item))
        return out

    rounds = timeline.get("rounds")
    if isinstance(rounds, list) and rounds:
        for rd in rounds:
            if not isinstance(rd, dict):
                continue
            rno = int(rd.get("round_no") or 1)
            for t in rd.get("tasks") or []:
                if isinstance(t, dict):
                    row = dict(t)
                    row.setdefault("round_no", rno)
                    out.append(row)
        return out

    curr = timeline.get("current_round_tasks")
    if isinstance(curr, list):
        for t in curr:
            if isinstance(t, dict):
                out.append(dict(t))
    return out


def render_approval_flow_tracker(
    timeline: dict[str, Any] | None,
    *,
    open_modal_btn_id: str = "ocr-approval-open-modal",
) -> html.Div:
    """Dựng thanh tiến độ luồng duyệt ngang gọn (mode='tracker') cho /ocr-documents."""
    data = timeline or {}
    instance = data.get("instance") if isinstance(data, dict) else None

    if not isinstance(instance, dict) or not instance:
        matched_name = str(
            data.get("matched_policy_name")
            or (data.get("matched_policy") or {}).get("name")
            or ""
        ).strip()
        if matched_name:
            return html.Div(
                [
                    html.Div(
                        [
                            DashIconify(icon="lucide:git-pull-request-arrow", width=14),
                            html.Span(f"Sẵn sàng trình theo quy trình: {matched_name}"),
                        ],
                        className="aflow-tracker-idle-label is-ready",
                    )
                ],
                className="aflow-tracker-empty",
            )
        return html.Div(
            [
                html.Div(
                    [
                        DashIconify(icon="lucide:check-square", width=14),
                        html.Span("Chế độ duyệt 1 bước"),
                    ],
                    className="aflow-tracker-idle-label",
                )
            ],
            className="aflow-tracker-empty",
        )

    inst_status = str(instance.get("status") or "IN_PROGRESS").upper()
    round_no = int(instance.get("round_no") or 1)
    submitted_by = str(instance.get("submitted_by") or "system")
    tasks = _resolve_current_round_tasks(data, round_no)

    nodes: list[Any] = [
        html.Div(
            [
                DashIconify(icon="lucide:send", width=13),
                html.Span(f"Trình bởi {submitted_by} (Vòng {round_no})"),
            ],
            className="aflow-tracker-pill is-start",
        )
    ]

    for task in tasks:
        nodes.append(
            html.Span(
                DashIconify(icon="lucide:chevron-right", width=14),
                className="aflow-tracker-arrow",
            )
        )
        step_no = int(task.get("step_no") or 0)
        step_name = str(task.get("step_name") or f"Cấp {step_no}")
        t_status = str(task.get("status") or "WAITING").upper()
        _, t_icon, t_label, t_cls = STEP_TASK_STATUS_META.get(
            t_status, ("off", "lucide:circle", t_status, "is-waiting")
        )
        progress_txt = _extract_task_progress(task)
        acted_by = str(task.get("acted_by") or "").strip()
        delegated_from = str(task.get("delegated_from_username") or "").strip()
        if t_status in ("APPROVED", "SENT_BACK", "REJECTED") and acted_by and delegated_from:
            delegated_actor = f"{acted_by} (ủy quyền từ {delegated_from})"
            mode = str(task.get("approval_mode") or "ANY_ONE").upper()
            if mode in ("ALL", "QUORUM") and progress_txt and progress_txt != acted_by:
                sub_txt = f"{t_label} · {progress_txt} · {delegated_actor}"
            else:
                sub_txt = f"{t_label} · {delegated_actor}"
        else:
            sub_txt = f"{t_label} · {progress_txt}" if progress_txt else t_label

        pill_children: list[Any] = [
            html.Div(
                [
                    DashIconify(icon=t_icon, width=13),
                    html.Span(f"Cấp {step_no}: {step_name}", className="aflow-tracker-step-title"),
                ],
                className="aflow-tracker-pill-top",
            ),
            html.Div(sub_txt, className="aflow-tracker-pill-sub"),
        ]

        if t_status == "PENDING":
            extra_items: list[Any] = []
            sla_chip = _render_sla_chip(task, include_escalated_suffix=True)
            if sla_chip is not None:
                extra_items.append(sla_chip)
            extra_items.extend(_render_delegation_pair_chips(task.get("delegation_pairs")))
            if extra_items:
                pill_children.append(html.Div(extra_items, className="aflow-tracker-pill-extras"))

        nodes.append(
            html.Div(
                pill_children,
                className=f"aflow-tracker-pill {t_cls}",
            )
        )

    nodes.append(
        html.Span(
            DashIconify(icon="lucide:chevron-right", width=14),
            className="aflow-tracker-arrow",
        )
    )

    end_cls = "aflow-tracker-pill aflow-tracker-end"
    end_icon = "lucide:flag"
    if inst_status == "APPROVED":
        end_cls += " is-approved"
        end_icon = "lucide:check-circle-2"
    elif inst_status == "REJECTED":
        end_cls += " is-rejected"
        end_icon = "lucide:x-circle"
    elif inst_status == "SENT_BACK":
        end_cls += " is-sent-back"
        end_icon = "lucide:corner-up-left"

    nodes.append(
        html.Div(
            [
                DashIconify(icon=end_icon, width=13),
                html.Span("Hoàn tất"),
            ],
            className=end_cls,
        )
    )

    open_btn = dmc.Tooltip(
        label="Xem sơ đồ đầy đủ và lịch sử vòng duyệt",
        position="left",
        withArrow=True,
        children=dmc.ActionIcon(
            DashIconify(icon="lucide:git-branch", width=15),
            id=open_modal_btn_id,
            variant="light",
            color="primary",
            size="sm",
            **{"aria-label": "Xem sơ đồ đầy đủ và lịch sử vòng duyệt"},
        ),
    )

    return html.Div(
        [
            html.Div(nodes, className="aflow-tracker-nodes"),
            html.Div(open_btn, className="aflow-tracker-action"),
        ],
        className="aflow-tracker-strip",
    )


# ---------------------------------------------------------------------------
# 3. Public API — Nội dung Modal Sơ đồ đầy đủ & Lịch sử vòng duyệt
# ---------------------------------------------------------------------------


_TRACK_EVENT_META: dict[str, tuple[str, str, str]] = {
    "SUBMITTED": ("primary", "lucide:send", "Trình phê duyệt"),
    "SKIPPED": ("off", "lucide:fast-forward", "Tự động bỏ qua"),
    "PENDING": ("primary", "lucide:clock", "Đang chờ duyệt"),
    "APPROVED_PARTIAL": ("info", "lucide:user-check", "Đã ký đồng thuận"),
    "APPROVED": ("ok", "lucide:check-circle-2", "Đã phê duyệt"),
    "SENT_BACK": ("warn", "lucide:corner-up-left", "Trả về sửa"),
    "REJECTED": ("crit", "lucide:x-circle", "Từ chối"),
    "CANCELLED": ("off", "lucide:ban", "Thu hồi / Đã hủy"),
    "COMPLETED": ("ok", "lucide:award", "Hoàn tất phê duyệt"),
    "SLA_WARNING": ("warn", "lucide:alert-triangle", "Cảnh báo SLA"),
    "SLA_BREACHED": ("crit", "lucide:flame", "Quá hạn SLA"),
    "ESCALATED": ("warn", "lucide:arrow-up-right", "Đã leo thang"),
    "REASSIGNED": ("orange", "lucide:user-cog", "Điều phối lại"),
    "NOTIFICATION": ("info", "lucide:bell-ring", "Thông báo"),
}

_NOTIF_STATUS_META: dict[str, tuple[str, str, str]] = {
    "SENT": ("ok", "lucide:check-circle-2", "Đã gửi"),
    "FAILED": ("crit", "lucide:x-circle", "Lỗi"),
    "SKIPPED": ("off", "lucide:minus-circle", "Bỏ qua"),
}

_NOTIF_CHANNEL_META: dict[str, tuple[str, str]] = {
    "IN_APP": ("lucide:bell", "IN_APP"),
    "EMAIL": ("lucide:mail", "EMAIL"),
    "CHAT": ("lucide:message-square", "CHAT"),
}


def format_vn_datetime(raw: Any) -> str:
    """Định dạng chuỗi ISO UTC (hoặc datetime) sang giờ Việt Nam (DD/MM/YYYY HH:mm:ss)."""
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
        dt_vn = dt.astimezone(timezone(timedelta(hours=7)))
        return dt_vn.strftime("%d/%m/%Y %H:%M:%S")
    text = str(raw or "").strip()
    if not text or text == "—":
        return "—"
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_vn = dt.astimezone(timezone(timedelta(hours=7)))
        return dt_vn.strftime("%d/%m/%Y %H:%M:%S")
    except ValueError:
        return text


_format_vn_datetime = format_vn_datetime


def _render_horizontal_connector() -> html.Div:
    """Mũi tên nối ngang giữa các bước trong Modal sơ đồ không cuộn."""
    return html.Div(
        DashIconify(icon="lucide:arrow-right", width=16),
        className="aflow-h-connector",
    )


def render_approval_history_modal_content(
    timeline: dict[str, Any] | None,
    *,
    can_open_config: bool = False,
    reassign_btn_id: str | None = None,
) -> html.Div:
    """Dựng nội dung Modal 2 tab: Tab 1 Sơ đồ luồng ngang gọn (không scroll), Tab 2 Nhật ký Track Log."""
    _ = can_open_config  # Không hiển thị nút điều hướng trang cấu hình trong Modal chứng từ
    data = timeline or {}
    instance = data.get("instance") if isinstance(data, dict) else None
    matched_policy = data.get("matched_policy") if isinstance(data, dict) else None

    # Trường hợp chứng từ CHƯA trình duyệt -> vẽ sơ đồ ngang dự kiến + Tab Track Log trống
    if not isinstance(instance, dict) or not instance:
        if isinstance(matched_policy, dict) and matched_policy.get("steps"):
            p_code = str(matched_policy.get("code") or "")
            p_name = str(matched_policy.get("name") or p_code)
            p_ver = int(matched_policy.get("policy_version") or 1)
            preview_steps = list(matched_policy.get("steps") or [])

            summary_preview = html.Div(
                [
                    html.Div(
                        [
                            html.Span("Quy trình dự kiến", className="aflow-kv-label"),
                            html.Div(
                                [
                                    html.Span(f"{p_code} (v{p_ver})", className="aflow-mono"),
                                    html.Span(f" · {p_name}" if p_name else ""),
                                ],
                                className="aflow-kv-val",
                            ),
                        ],
                        className="aflow-kv",
                    ),
                    html.Div(
                        [
                            html.Span("Trạng thái", className="aflow-kv-label"),
                            dmc.Badge(
                                "Chưa trình phê duyệt",
                                color="blue",
                                variant="light",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:git-pull-request-arrow", width=12),
                            ),
                        ],
                        className="aflow-kv",
                    ),
                ],
                className="aflow-modal-summary",
            )
            preview_nodes: list[Any] = [
                html.Div(
                    [
                        html.Div(
                            [
                                DashIconify(icon="lucide:play-circle", width=14),
                                html.Span("QUY TRÌNH DỰ KIẾN", className="aflow-node-kicker"),
                            ],
                            className="aflow-node-title-row",
                        ),
                        html.Div(f"{p_code} (v{p_ver})", className="aflow-meta-line aflow-mono"),
                        html.Div(p_name, className="aflow-meta-line"),
                    ],
                    className="aflow-node aflow-node-trigger aflow-h-node aflow-h-node-edge",
                )
            ]
            for st in preview_steps:
                preview_nodes.append(_render_horizontal_connector())
                s_no = int(st.get("step_no") or 0)
                s_name = str(st.get("step_name") or f"Cấp {s_no}")
                sim_st = str(st.get("sim_status") or "WILL_RUN").upper()
                approver_icon, approver_text = _format_approver_line(st)
                elig = [str(u) for u in (st.get("eligible_approvers") or []) if str(u).strip()]
                if sim_st == "WILL_SKIP":
                    b_color, b_icon, b_label, n_cls = ("off", "lucide:fast-forward", "Dự kiến bỏ qua", "is-skipped")
                else:
                    b_color, b_icon, b_label, n_cls = ("info", "lucide:circle-dot", "Sẽ thực thi", "is-waiting")

                st_body: list[Any] = [
                    html.Div([DashIconify(icon=approver_icon, width=13), html.Span(approver_text)], className="aflow-meta-line"),
                ]
                st_feature_badges = _render_step_feature_badges(st)
                if st_feature_badges:
                    st_body.append(html.Div(st_feature_badges, className="aflow-badge-row"))
                if elig and sim_st != "WILL_SKIP":
                    st_body.append(
                        html.Div(
                            [DashIconify(icon="lucide:user-check", width=13), html.Span(f"Người duyệt hợp lệ: {', '.join(elig)}")],
                            className="aflow-meta-line",
                        )
                    )
                st_del_chips = _render_delegation_pair_chips(st.get("delegation_pairs"))
                if st_del_chips:
                    st_body.append(html.Div(st_del_chips, className="aflow-badge-row"))
                if st.get("skip_summary"):
                    st_body.append(html.Div(f"Điều kiện bỏ qua: {st['skip_summary']}", className="aflow-cond-box"))

                preview_nodes.append(
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.Div(
                                        [
                                            html.Span(f"Cấp {s_no}", className="aflow-step-num"),
                                            html.Span(s_name, className="aflow-step-name"),
                                        ],
                                        className="aflow-node-title-row",
                                    ),
                                    dmc.Badge(
                                        b_label,
                                        color=b_color,
                                        variant="light",
                                        size="xs",
                                        leftSection=DashIconify(icon=b_icon, width=11),
                                    ),
                                ],
                                className="aflow-node-head",
                            ),
                            html.Div(st_body, className="aflow-node-content"),
                        ],
                        className=f"aflow-node aflow-node-step aflow-task-node aflow-h-node {n_cls}",
                    )
                )
            preview_nodes.append(_render_horizontal_connector())
            preview_nodes.append(
                html.Div(
                    [
                        html.Div(
                            [
                                DashIconify(icon="lucide:check-circle-2", width=15),
                                html.Span("Hoàn tất (APPROVED)", className="aflow-end-title"),
                            ],
                            className="aflow-node-title-row",
                        )
                    ],
                    className="aflow-node aflow-node-end aflow-h-node aflow-h-node-edge",
                )
            )
            tabs_preview = dmc.Tabs(
                value="flow",
                children=[
                    dmc.TabsList(
                        [
                            dmc.TabsTab(
                                "Sơ đồ luồng phê duyệt",
                                value="flow",
                                leftSection=DashIconify(icon="lucide:git-branch", width=14),
                            ),
                            dmc.TabsTab(
                                "Nhật ký tiến trình từng bước (Track Log)",
                                value="track_log",
                                leftSection=DashIconify(icon="lucide:history", width=14),
                                rightSection=dmc.Badge("0", size="xs", variant="light", color="gray"),
                            ),
                        ]
                    ),
                    dmc.TabsPanel(
                        html.Div(preview_nodes, className="aflow-canvas aflow-canvas-readonly aflow-canvas-horizontal"),
                        value="flow",
                        pt="sm",
                    ),
                    dmc.TabsPanel(
                        html.Div(
                            [
                                DashIconify(icon="lucide:history", width=18),
                                html.Div(
                                    "Chứng từ chưa được trình phê duyệt nên chưa phát sinh nhật ký tiến trình.",
                                    className="aflow-empty-desc",
                                ),
                            ],
                            className="aflow-node aflow-node-empty",
                        ),
                        value="track_log",
                        pt="sm",
                    ),
                ],
            )
            return html.Div([summary_preview, tabs_preview], className="aflow-modal-wrap")

        return html.Div(
            [
                html.Div(
                    [
                        DashIconify(icon="lucide:git-branch", width=20),
                        html.Div(
                            "Chứng từ chưa có phiên trình phê duyệt và không khớp quy trình nhiều cấp nào đang bật (áp dụng chế độ duyệt trực tiếp 1 bước).",
                            className="aflow-empty-desc",
                        ),
                    ],
                    className="aflow-node aflow-node-empty",
                ),
            ],
            className="aflow-modal-wrap",
        )

    policy_code = str(instance.get("policy_code") or "—")
    policy_name = str(
        instance.get("policy_name")
        or (instance.get("policy_snapshot") or {}).get("name")
        or ""
    ).strip()
    policy_version = int(instance.get("policy_version") or 1)
    round_no = int(instance.get("round_no") or 1)
    inst_status = str(instance.get("status") or "IN_PROGRESS").upper()
    st_color, st_icon, st_label = INSTANCE_STATUS_META.get(
        inst_status, ("off", "lucide:info", inst_status)
    )
    submitted_by = str(instance.get("submitted_by") or "—")
    submitted_at_vn = _format_vn_datetime(instance.get("submitted_at"))
    completed_by = str(instance.get("completed_by") or "").strip()
    completed_at_vn = _format_vn_datetime(instance.get("completed_at"))
    full_sha = str(instance.get("snapshot_sha256") or "")
    short_sha = f"{full_sha[:12]}..." if len(full_sha) > 12 else (full_sha or "—")
    current_tasks = _resolve_current_round_tasks(data, round_no)

    # Banner vị trí đang PENDING / kết quả gọn 1 dòng để không tốn chiều cao Modal
    pending_task = next((t for t in current_tasks if str(t.get("status") or "").upper() == "PENDING"), None)
    status_banner: Any = None
    if inst_status == "IN_PROGRESS" and pending_task is not None:
        p_no = int(pending_task.get("step_no") or 0)
        p_name = str(pending_task.get("step_name") or f"Cấp {p_no}")
        waiters = pending_task.get("pending_approvers") or pending_task.get("eligible_approvers") or pending_task.get("assigned_refs") or []
        waiters_txt = ", ".join(str(u) for u in waiters if str(u).strip()) or "Chưa xác định"
        since_txt = _format_vn_datetime(pending_task.get("created_at"))
        pending_msg = (
            f"Đang chờ phê duyệt (PENDING) tại Cấp {p_no}: {p_name} · "
            f"Người chờ xử lý: {waiters_txt} · Chuyển tới lúc: {since_txt}."
        )
        can_reassign = bool(data.get("can_admin_reassign")) and bool(reassign_btn_id)
        banner_content: Any = pending_msg
        if can_reassign and reassign_btn_id is not None:
            banner_content = dmc.Group(
                [
                    html.Span(pending_msg, className="aflow-pending-banner-text"),
                    dmc.Button(
                        "Điều phối lại cấp đang chờ",
                        id=reassign_btn_id,
                        variant="light",
                        color="orange",
                        size="xs",
                        leftSection=DashIconify(icon="lucide:user-cog", width=13),
                    ),
                ],
                justify="space-between",
                align="center",
                wrap="wrap",
                gap="xs",
            )
        status_banner = dmc.Alert(
            banner_content,
            color="blue",
            icon=DashIconify(icon="lucide:clock", width=15),
            py=6,
            px="xs",
        )
    elif inst_status == "SENT_BACK":
        reason_txt = str(instance.get("final_note") or "").strip()
        status_banner = dmc.Alert(
            f"Chứng từ đang bị trả về sửa (Vòng {round_no})" + (f" · Lý do: {reason_txt}" if reason_txt else "."),
            color="orange",
            icon=DashIconify(icon="lucide:corner-up-left", width=15),
            py=6,
            px="xs",
        )
    elif inst_status == "REJECTED":
        reason_txt = str(instance.get("final_note") or "").strip()
        status_banner = dmc.Alert(
            f"Đã từ chối lúc {completed_at_vn} bởi {completed_by or '—'}" + (f" · Lý do: {reason_txt}" if reason_txt else "."),
            color="red",
            icon=DashIconify(icon="lucide:x-circle", width=15),
            py=6,
            px="xs",
        )

    summary_items: list[Any] = [
        html.Div(
            [
                html.Span("Quy trình áp dụng", className="aflow-kv-label"),
                html.Div(
                    [
                        html.Span(f"{policy_code} (v{policy_version})", className="aflow-mono"),
                        html.Span(f" · {policy_name}" if policy_name else ""),
                    ],
                    className="aflow-kv-val",
                    title=f"{policy_code} (v{policy_version}) · {policy_name}" if policy_name else f"{policy_code} (v{policy_version})",
                ),
            ],
            className="aflow-kv aflow-kv-wide",
        ),
        html.Div(
            [
                html.Span("Trạng thái", className="aflow-kv-label"),
                dmc.Badge(
                    st_label,
                    color=st_color,
                    variant="light",
                    size="xs",
                    leftSection=DashIconify(icon=st_icon, width=12),
                ),
            ],
            className="aflow-kv",
        ),
        html.Div(
            [
                html.Span("Vòng duyệt", className="aflow-kv-label"),
                html.Span(f"Vòng {round_no}", className="aflow-kv-val"),
            ],
            className="aflow-kv",
        ),
        html.Div(
            [
                html.Span("Người trình", className="aflow-kv-label"),
                html.Span(submitted_by, className="aflow-kv-val"),
            ],
            className="aflow-kv",
        ),
        html.Div(
            [
                html.Span("Thời gian trình", className="aflow-kv-label"),
                html.Span(submitted_at_vn, className="aflow-kv-val aflow-mono"),
            ],
            className="aflow-kv",
        ),
        html.Div(
            [
                html.Span("Dấu vân tay SHA-256", className="aflow-kv-label"),
                html.Span(short_sha, className="aflow-kv-val aflow-mono", title=full_sha or None),
            ],
            className="aflow-kv",
        ),
    ]

    summary_block = html.Div(summary_items, className="aflow-modal-summary aflow-modal-summary-6col")

    # --- Sơ đồ ngang vòng hiện tại (hiển thị trọn vẹn không cần scroll) ---
    diagram_nodes: list[Any] = [
        html.Div(
            [
                html.Div(
                    [
                        DashIconify(icon="lucide:send", width=14),
                        html.Span(f"TRÌNH DUYỆT · VÒNG {round_no}", className="aflow-node-kicker"),
                    ],
                    className="aflow-node-title-row",
                ),
                html.Div(
                    [DashIconify(icon="lucide:user", width=13), html.Span(submitted_by)],
                    className="aflow-meta-line",
                ),
                html.Div(
                    [DashIconify(icon="lucide:clock", width=13), html.Span(submitted_at_vn, className="aflow-mono")],
                    className="aflow-meta-line",
                ),
            ],
            className="aflow-node aflow-node-trigger aflow-h-node aflow-h-node-edge",
        )
    ]

    for task in current_tasks:
        diagram_nodes.append(_render_horizontal_connector())
        step_no = int(task.get("step_no") or 0)
        step_name = str(task.get("step_name") or f"Cấp {step_no}")
        t_status = str(task.get("status") or "WAITING").upper()
        t_color, t_icon, t_label, t_cls = STEP_TASK_STATUS_META.get(
            t_status, ("off", "lucide:circle", t_status, "is-waiting")
        )
        approver_icon, approver_text = _format_approver_line(task)
        progress_txt = _extract_task_progress(task)
        created_at_vn = _format_vn_datetime(task.get("created_at"))
        acted_at_vn = _format_vn_datetime(task.get("acted_at"))
        note = str(task.get("skip_reason") or task.get("comment_text") or "").strip()

        t_body: list[Any] = [
            html.Div(
                [
                    DashIconify(icon=approver_icon, width=13),
                    html.Span(approver_text),
                ],
                className="aflow-meta-line",
            )
        ]

        card_badges: list[Any] = _render_step_feature_badges(task)
        modal_sla_chip = _render_sla_chip(task, include_escalated_suffix=False)
        if modal_sla_chip is not None:
            card_badges.append(modal_sla_chip)
        if task.get("escalated_at"):
            card_badges.append(
                dmc.Badge(
                    "Đã leo thang",
                    color="warn",
                    variant="light",
                    size="xs",
                    leftSection=DashIconify(icon="lucide:arrow-up-right", width=11),
                )
            )
        if card_badges:
            t_body.append(html.Div(card_badges, className="aflow-badge-row"))

        if t_status == "PENDING":
            waiters = task.get("pending_approvers") or task.get("eligible_approvers") or task.get("assigned_refs") or []
            waiters_txt = ", ".join(str(u) for u in waiters if str(u).strip())
            if waiters_txt:
                t_body.append(
                    html.Div(
                        [
                            DashIconify(icon="lucide:user-clock", width=13),
                            html.Span(f"Đang chờ: {waiters_txt}"),
                        ],
                        className="aflow-meta-line",
                    )
                )
            del_chips = _render_delegation_pair_chips(task.get("delegation_pairs"))
            if del_chips:
                t_body.append(html.Div(del_chips, className="aflow-badge-row"))

        acted_by = str(task.get("acted_by") or "").strip()
        delegated_from = str(task.get("delegated_from_username") or "").strip()
        if acted_by and delegated_from:
            t_body.append(
                html.Div(
                    [
                        DashIconify(icon="lucide:arrow-left-right", width=13),
                        html.Span(f"Duyệt bởi {acted_by} (ủy quyền từ {delegated_from})"),
                    ],
                    className="aflow-meta-line aflow-delegation-note",
                )
            )
        time_parts: list[str] = []
        if progress_txt:
            time_parts.append(progress_txt)
        if t_status == "PENDING" and created_at_vn != "—":
            time_parts.append(f"Chờ từ {created_at_vn}")
        elif acted_at_vn != "—":
            time_parts.append(f"Lúc {acted_at_vn}")
        if time_parts:
            t_body.append(
                html.Div(
                    [
                        DashIconify(icon="lucide:clock", width=13),
                        html.Span(" · ".join(time_parts)),
                    ],
                    className="aflow-meta-line",
                )
            )
        if note:
            t_body.append(html.Div(f"Ghi chú: {note}", className="aflow-cond-box"))

        diagram_nodes.append(
            html.Div(
                [
                    html.Div(
                        [
                            html.Div(
                                [
                                    html.Span(f"Cấp {step_no}", className="aflow-step-num"),
                                    html.Span(step_name, className="aflow-step-name"),
                                ],
                                className="aflow-node-title-row",
                            ),
                            dmc.Badge(
                                t_label,
                                color=t_color,
                                variant="light",
                                size="xs",
                                leftSection=DashIconify(icon=t_icon, width=11),
                            ),
                        ],
                        className="aflow-node-head",
                    ),
                    html.Div(t_body, className="aflow-node-content"),
                ],
                className=f"aflow-node aflow-node-step aflow-task-node aflow-h-node {t_cls}",
            )
        )

    diagram_nodes.append(_render_horizontal_connector())
    end_cls = "aflow-node aflow-node-end aflow-h-node aflow-h-node-edge"
    if inst_status == "APPROVED":
        end_cls += " sim-active"
    elif inst_status == "REJECTED":
        end_cls += " sim-conflict"
    end_meta: list[Any] = [
        html.Div(
            [
                DashIconify(icon=st_icon, width=15),
                html.Span(f"Kết quả vòng {round_no}", className="aflow-end-title"),
            ],
            className="aflow-node-title-row",
        ),
        dmc.Badge(st_label, color=st_color, variant="light", size="xs"),
    ]
    if inst_status in ("APPROVED", "REJECTED") and completed_at_vn != "—":
        end_meta.append(
            html.Div(
                [DashIconify(icon="lucide:clock", width=12), html.Span(completed_at_vn, className="aflow-mono")],
                className="aflow-meta-line",
            )
        )
    diagram_nodes.append(html.Div(end_meta, className=end_cls))

    # --- Nhật ký tiến trình chi tiết theo dòng thời gian (Track Log) ---
    track_events = list(data.get("track_log") or [])
    history_rows: list[Any] = [
        html.Div(
            [
                html.Span("Vòng"),
                html.Span("Bước / Sự kiện"),
                html.Span("Trạng thái"),
                html.Span("Người thực hiện"),
                html.Span("Thời điểm (VN)"),
                html.Span("Chi tiết / Lý do"),
            ],
            className="aflow-history-head",
        )
    ]

    track_count = 0
    if track_events:
        track_count = len(track_events)
        for ev in track_events:
            r_no = int(ev.get("round_no") or 1)
            s_no = ev.get("step_no")
            s_name = str(ev.get("step_name") or "—")
            step_label = f"Cấp {s_no}: {s_name}" if s_no is not None else s_name
            ev_type = str(ev.get("event_type") or "PENDING").upper()
            r_color, r_icon, r_label = _TRACK_EVENT_META.get(ev_type, ("off", "lucide:info", ev_type))
            actor = str(ev.get("actor") or "—")
            ts_vn = _format_vn_datetime(ev.get("timestamp"))
            detail_txt = str(ev.get("detail") or "—")

            step_cell: Any = html.Span(step_label)
            status_badge = dmc.Badge(
                r_label,
                color=r_color,
                variant="light",
                size="xs",
                leftSection=DashIconify(icon=r_icon, width=11),
            )
            actor_cell: Any = html.Span(actor)

            if ev_type == "NOTIFICATION":
                ch_code = str(ev.get("channel") or "IN_APP").upper()
                ch_icon, ch_label = _NOTIF_CHANNEL_META.get(ch_code, ("lucide:bell", ch_code))
                nst_code = str(ev.get("notif_status") or "SENT").upper()
                r_color, r_icon, r_label = _NOTIF_STATUS_META.get(nst_code, ("off", "lucide:info", nst_code))
                rec_name = str(ev.get("recipient") or actor or "—")
                step_cell = html.Span(
                    [
                        html.Span(step_label),
                        dmc.Badge(
                            ch_label,
                            color="info",
                            variant="outline",
                            size="xs",
                            leftSection=DashIconify(icon=ch_icon, width=11),
                        ),
                    ],
                    style={"display": "inline-flex", "alignItems": "center", "gap": "6px", "flexWrap": "wrap"},
                )
                status_badge = dmc.Badge(
                    r_label,
                    color=r_color,
                    variant="light",
                    size="xs",
                    leftSection=DashIconify(icon=r_icon, width=11),
                )
                actor_cell = html.Span(rec_name, className="aflow-mono")

            history_rows.append(
                html.Div(
                    [
                        html.Span(f"Vòng {r_no}", className="aflow-mono"),
                        step_cell,
                        html.Span(status_badge),
                        actor_cell,
                        html.Span(ts_vn, className="aflow-mono"),
                        html.Span(detail_txt, className="aflow-history-note"),
                    ],
                    className="aflow-history-row",
                )
            )
    else:
        all_tasks = sorted(
            _collect_all_round_tasks(data),
            key=lambda item: (int(item.get("round_no") or 1), int(item.get("step_no") or 0)),
        )
        track_count = len(all_tasks)
        for row in all_tasks:
            r_no = int(row.get("round_no") or 1)
            s_no = int(row.get("step_no") or 0)
            s_name = str(row.get("step_name") or f"Cấp {s_no}")
            r_st = str(row.get("status") or "WAITING").upper()
            r_color, r_icon, r_label, _ = STEP_TASK_STATUS_META.get(
                r_st, ("off", "lucide:circle", r_st, "is-waiting")
            )
            actor = str(row.get("acted_by") or "").strip() or _extract_task_progress(row) or "—"
            acted_at_vn = _format_vn_datetime(row.get("acted_at") or row.get("created_at"))
            note_txt = str(row.get("comment_text") or row.get("skip_reason") or "—")

            history_rows.append(
                html.Div(
                    [
                        html.Span(f"Vòng {r_no}", className="aflow-mono"),
                        html.Span(f"Cấp {s_no}: {s_name}"),
                        html.Span(
                            dmc.Badge(
                                r_label,
                                color=r_color,
                                variant="light",
                                size="xs",
                                leftSection=DashIconify(icon=r_icon, width=11),
                            )
                        ),
                        html.Span(actor),
                        html.Span(acted_at_vn, className="aflow-mono"),
                        html.Span(note_txt, className="aflow-history-note"),
                    ],
                    className="aflow-history-row",
                )
            )

    tabs_block = dmc.Tabs(
        value="flow",
        children=[
            dmc.TabsList(
                [
                    dmc.TabsTab(
                        "Sơ đồ luồng phê duyệt",
                        value="flow",
                        leftSection=DashIconify(icon="lucide:git-branch", width=14),
                    ),
                    dmc.TabsTab(
                        "Nhật ký tiến trình từng bước (Track Log)",
                        value="track_log",
                        leftSection=DashIconify(icon="lucide:history", width=14),
                        rightSection=dmc.Badge(str(track_count), size="xs", variant="light", color="blue"),
                    ),
                ]
            ),
            dmc.TabsPanel(
                html.Div(diagram_nodes, className="aflow-canvas aflow-canvas-readonly aflow-canvas-horizontal"),
                value="flow",
                pt="sm",
            ),
            dmc.TabsPanel(
                html.Div(history_rows, className="aflow-history-table aflow-history-table-scroll"),
                value="track_log",
                pt="sm",
            ),
        ],
    )

    sections: list[Any] = [summary_block]
    if status_banner is not None:
        sections.append(status_banner)
    sections.append(tabs_block)
    return html.Div(sections, className="aflow-modal-wrap")
