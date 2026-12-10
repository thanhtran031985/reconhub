"""Trang Quản trị Quy trình phê duyệt nhiều cấp (/approval-workflows) — Task 132–133 Bước 4B.

Giao diện Master–Detail Fluent Compact (không cuộn toàn trang ở 1440×900 & 1366×768):
- Cột trái (Master ~320px): tìm kiếm, lọc Phân hệ (`?entity=OCR_DOC|ISSUE`), lọc Trạng thái,
  danh sách quy trình cuộn độc lập với đủ 4 trạng thái (đang tải, trống, lỗi giữ dữ liệu cũ + Thử lại, có dữ liệu).
- Cột phải (Detail cuộn độc lập):
  1. Khối 1 — Phạm vi & Trình dựng điều kiện kích hoạt động (Dynamic Rule Builder hỗ trợ cả `OCR_DOC` và `ISSUE`).
  2. Khối 2 — Sơ đồ luồng trực quan (`render_approval_flow_builder`) + Step Inspector (55% / 45%)
     hỗ trợ chèn cấp giữa `[+]`, chọn cấp, di chuyển lên/xuống, xóa cấp, điều kiện bỏ qua cấp (`SKIP`),
     và các cấu hình GĐ2 (Quorum K, Duyệt hàng loạt, SLA giờ, Lịch SLA, Nhắc trước hạn, Kênh thông báo, Leo thang quá hạn).
  3. Khối 3 — Kiểm soát Maker–Checker & Hậu xử lý.
- Drawer Ủy quyền phê duyệt khi vắng mặt dùng chung (`render_delegation_drawer`).
- Modal Mô phỏng thử quy trình (Dry-run) cho `OCR_DOC` & `ISSUE`, tô sáng trực tiếp `sim-active` / `sim-skipped` / `sim-conflict`.
- Modal Xác nhận xóa quy trình chưa phát sinh lịch sử.
- Phân quyền: `ADMIN` toàn quyền cấu hình; `TEMPLATE_OWNER` chế độ chỉ xem + chạy Mô phỏng thử + quản lý ủy quyền của bản thân.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Literal
from urllib.parse import parse_qs

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html, no_update
from dash import ctx as dash_ctx
from dash_iconify import DashIconify
from pydantic import ValidationError

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.engine.approval_rules import lint_policy_definition
from app.schemas.approval import (
    APPROVAL_MODE_LABELS,
    ENTITY_TYPE_LABELS,
    MAKER_CHECKER_LABELS,
    OPERATOR_LABELS,
    SEND_BACK_TARGET_LABELS,
    TRIGGER_MODE_LABELS,
    UNARY_OPERATORS,
    VALID_ESCALATION_ACTIONS,
    VALID_NOTIFY_CHANNELS,
    VALID_SLA_CALENDAR_MODES,
    ApprovalDelegationSaveDTO,
    ApprovalDryRunRequestDTO,
    ApprovalPolicySaveDTO,
)
from app.services.approval_workflow import (
    clone_policy,
    delete_policy,
    dry_run_policy,
    get_policy_detail,
    get_rule_builder_catalog,
    list_approval_delegations,
    list_policies,
    revoke_approval_delegation,
    save_approval_delegation,
    save_policy_with_steps,
    toggle_policy_active,
)
from app.services.perm import has_role, page_gate
from app.ui.components.alert_box import alert_box
from app.ui.components.approval_delegation_drawer import (
    default_delegation_window_vn,
    render_delegation_drawer,
    render_delegation_list,
    vn_datetime_local_to_utc_iso,
)
from app.ui.components.approval_flow_diagram import (
    format_vn_datetime,
    render_approval_flow_builder,
    summarize_condition_group,
)
from app.ui.components.button import button_danger, button_primary, button_subtle
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.notification import toast_error, toast_success
from app.ui.components.page_header import page_header
from app.ui.components.skeleton_grid import skeleton_grid

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/approval-workflows",
        title="Quy trình phê duyệt — ReconHub",
        name="Quy trình phê duyệt",
    )
except Exception:
    pass

MENU_CODE = "approval_workflows"

# ---------------------------------------------------------------------------
# Hằng số lựa chọn UI (tái sử dụng schema từ app.schemas.approval)
# ---------------------------------------------------------------------------

_UI_ENTITY_LABELS: dict[str, str] = {
    **ENTITY_TYPE_LABELS,
    "ISSUE": "Chênh lệch đối soát (ISSUE)",
}

ENTITY_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "ALL", "label": "Tất cả phân hệ"},
    *[{"value": k, "label": v} for k, v in _UI_ENTITY_LABELS.items()],
]

ENTITY_SELECT_OPTIONS: list[dict[str, str]] = [
    {"value": k, "label": v} for k, v in _UI_ENTITY_LABELS.items()
]

STATUS_FILTER_OPTIONS: list[dict[str, str]] = [
    {"value": "ALL", "label": "Tất cả trạng thái"},
    {"value": "ACTIVE", "label": "Đang bật"},
    {"value": "DRAFT", "label": "Nháp"},
]

TRIGGER_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": k, "label": v} for k, v in TRIGGER_MODE_LABELS.items()
]

MAKER_CHECKER_OPTIONS: list[dict[str, str]] = [
    {"value": k, "label": v} for k, v in MAKER_CHECKER_LABELS.items()
]

APPROVER_TYPE_OPTIONS: list[dict[str, str]] = [
    {"value": "ROLE", "label": "Theo vai trò"},
    {"value": "USERS", "label": "Theo người dùng"},
]

STEP_APPROVAL_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": "ANY_ONE", "label": APPROVAL_MODE_LABELS["ANY_ONE"]},
    {"value": "ALL", "label": APPROVAL_MODE_LABELS["ALL"]},
    {"value": "QUORUM", "label": APPROVAL_MODE_LABELS["QUORUM"]},
]

SEND_BACK_OPTIONS: list[dict[str, str]] = [
    {"value": k, "label": v} for k, v in SEND_BACK_TARGET_LABELS.items()
]

SLA_CALENDAR_OPTIONS: list[dict[str, str]] = [
    {"value": "WALL_CLOCK", "label": "Giờ thực (24/7)"},
    {"value": "BUSINESS_HOURS", "label": "Giờ làm việc (T2–T6)"},
]

NOTIFY_CHANNEL_OPTIONS: list[dict[str, str]] = [
    {"value": "IN_APP", "label": "Chuông Topbar"},
    {"value": "EMAIL", "label": "Email"},
    {"value": "CHAT", "label": "Chat nội bộ"},
]

ESCALATION_ACTION_OPTIONS: list[dict[str, str]] = [
    {"value": "NONE", "label": "Không xử lý tự động"},
    {"value": "WARN_ONLY", "label": "Cảnh báo quá hạn"},
    {"value": "ESCALATE_TO", "label": "Leo thang sang người/vai trò dự phòng"},
    {"value": "AUTO_SKIP_IF_CLEAN", "label": "Tự bỏ qua nếu sạch lỗi"},
]

ESCALATE_TO_TYPE_OPTIONS: list[dict[str, str]] = [
    {"value": "ROLE", "label": "Theo Vai trò"},
    {"value": "USERS", "label": "Người dùng cụ thể"},
]

COND_LOGIC_OPTIONS: list[dict[str, str]] = [
    {"value": "ALL", "label": "Thỏa tất cả điều kiện"},
    {"value": "ANY", "label": "Thỏa ít nhất 1 điều kiện"},
]

OPERATOR_OPTIONS: list[dict[str, str]] = [
    {"value": k, "label": v} for k, v in OPERATOR_LABELS.items()
]

DRYRUN_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": "REAL_DOC", "label": "Chứng từ OCR thật"},
    {"value": "SAMPLE", "label": "Dữ liệu giả lập"},
]

DRYRUN_ISSUE_MODE_OPTIONS: list[dict[str, str]] = [
    {"value": "REAL_DOC", "label": "Hồ sơ chênh lệch thật"},
    {"value": "SAMPLE", "label": "Dữ liệu giả lập"},
]

_BOOL_RULE_FIELDS: frozenset[str] = frozenset(
    {"has_validation_error", "has_validation_warning", "has_assignee"}
)
_STEP_INSPECTOR_PROP_COUNT = 23
_CANVAS_ACTION_OUT_COUNT = 2 + _STEP_INSPECTOR_PROP_COUNT
_STEP_INSPECTOR_SYNC_OUT_COUNT = 10
_LOCK_CONTROL_COUNT = 32  # 32 control bị khóa + 1 banner = 33 outputs


# ---------------------------------------------------------------------------
# Pure Helpers — Quyền, Chuẩn hóa Draft, Thao tác Bước & Chuyển đổi DTO
# ---------------------------------------------------------------------------


def _can_edit_policies(ctx: Ctx | None) -> bool:
    return bool(ctx is not None and has_role(ctx, "ADMIN"))


def _is_policy_editable(draft: dict[str, Any] | None, *, can_edit: bool) -> bool:
    """Chỉ cho phép chỉnh sửa/xóa khi là ADMIN và quy trình chưa ở trạng thái Đang bật trong DB."""
    if not can_edit:
        return False
    if not isinstance(draft, dict):
        return True
    is_persisted_active = bool(draft.get("persisted_is_active", False)) and draft.get("id") is not None
    return not is_persisted_active


def _render_active_lock_banner(draft: dict[str, Any] | None, *, can_edit: bool) -> Any:
    if can_edit and not _is_policy_editable(draft, can_edit=can_edit):
        return alert_box(
            message=(
                "Quy trình đang ở trạng thái Đang bật nên đã khóa chỉnh sửa và xóa. "
                "Bấm Tạm ngưng để mở khóa chỉnh sửa hoặc bấm Nhân bản để tạo bản nháp mới."
            ),
            tone="info",
        )
    return None


def _clean_msg(text: str | None) -> str:
    return str(text or "").replace("!", ".").strip()


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors()[:3]:
        loc = ".".join(str(x) for x in err.get("loc", []))
        msg = _clean_msg(str(err.get("msg") or "Dữ liệu không hợp lệ").replace("Value error, ", ""))
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) if parts else "Dữ liệu cấu hình quy trình chưa hợp lệ."


def _inline_switch(switch_el: Any) -> html.Div:
    return html.Div(className="rh-inline-switch-cell", children=[switch_el])


def parse_entity_query_param(search: str | None) -> str | None:
    """Trích xuất `?entity=OCR_DOC` từ URL query string nếu hợp lệ."""
    if not search:
        return None
    raw = str(search).lstrip("?").strip()
    if not raw:
        return None
    params = parse_qs(raw, keep_blank_values=False)
    vals = params.get("entity")
    if not vals:
        return None
    candidate = str(vals[0] or "").strip().upper()
    if candidate in ENTITY_TYPE_LABELS:
        return candidate
    if candidate == "ALL":
        return "ALL"
    return None


def _normalize_condition_group(group: Any) -> dict[str, Any] | None:
    """Chuẩn hóa điều kiện về dạng phẳng `{"logic": "ALL"|"ANY", "rules": [...]}` hoặc `None`."""
    if not isinstance(group, dict):
        return None
    logic = str(group.get("logic") or "ALL").strip().upper()
    if logic not in ("ALL", "ANY"):
        logic = "ALL"
    raw_rules = group.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        return None
    clean_rules: list[dict[str, Any]] = []
    for item in raw_rules:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "").strip()
        op = str(item.get("op") or "EQ").strip().upper()
        val = item.get("value")
        if op in UNARY_OPERATORS:
            val = None
        clean_rules.append({"field": field, "op": op, "value": val})
    if not clean_rules:
        return None
    return {"logic": logic, "rules": clean_rules}


def _operator_arity_changed(
    prev_group: dict[str, Any] | None,
    new_group: dict[str, Any] | None,
) -> bool:
    """Trả True nếu có ít nhất 1 dòng đổi giữa toán tử 1 ngôi (IS_EMPTY/NOT_EMPTY) và 2 ngôi."""
    prev_rules = list((prev_group or {}).get("rules") or []) if isinstance(prev_group, dict) else []
    new_rules = list((new_group or {}).get("rules") or []) if isinstance(new_group, dict) else []
    if len(prev_rules) != len(new_rules):
        return True
    for p_item, n_item in zip(prev_rules, new_rules, strict=False):
        p_op = str((p_item or {}).get("op") or "").strip().upper()
        n_op = str((n_item or {}).get("op") or "").strip().upper()
        if (p_op in UNARY_OPERATORS) != (n_op in UNARY_OPERATORS):
            return True
    return False


def _safe_opt_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    try:
        parsed = int(val)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _normalize_notify_channels(raw: Any) -> list[str]:
    if raw is None:
        return ["IN_APP"]
    allowed = set(VALID_NOTIFY_CHANNELS)
    out: list[str] = []
    seen: set[str] = set()
    for item in raw if isinstance(raw, (list, tuple, set)) else []:
        ch = str(item or "").strip().upper()
        if ch in allowed and ch not in seen:
            seen.add(ch)
            out.append(ch)
    return out


def renumber_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Đánh số lại danh sách cấp duyệt liên tục `1..N` và chuẩn hóa các thuộc tính GĐ2."""
    out: list[dict[str, Any]] = []
    for idx, raw in enumerate(steps or [], start=1):
        st = copy.deepcopy(raw)
        st["step_no"] = idx
        st["step_name"] = str(st.get("step_name") or f"Cấp duyệt {idx}")
        st["approver_type"] = str(st.get("approver_type") or "ROLE").strip().upper()
        if st["approver_type"] not in ("ROLE", "USERS"):
            st["approver_type"] = "ROLE"
        st["approver_refs"] = [str(x).strip() for x in (st.get("approver_refs") or []) if str(x).strip()]
        st["approval_mode"] = str(st.get("approval_mode") or "ANY_ONE").strip().upper()
        if st["approval_mode"] not in ("ANY_ONE", "ALL", "QUORUM"):
            st["approval_mode"] = "ANY_ONE"
        st["quorum_count"] = _safe_opt_int(st.get("quorum_count")) if st["approval_mode"] == "QUORUM" else None
        st["send_back_target"] = str(st.get("send_back_target") or "SUBMITTER").strip().upper()
        if st["send_back_target"] not in ("SUBMITTER", "PREVIOUS_STEP"):
            st["send_back_target"] = "SUBMITTER"
        st["skip_condition"] = _normalize_condition_group(st.get("skip_condition"))
        st["allow_bulk"] = bool(st.get("allow_bulk", False))
        st["sla_hours"] = _safe_opt_int(st.get("sla_hours"))
        sla_cal = str(st.get("sla_calendar_mode") or "WALL_CLOCK").strip().upper()
        st["sla_calendar_mode"] = sla_cal if sla_cal in VALID_SLA_CALENDAR_MODES else "WALL_CLOCK"
        st["remind_before_minutes"] = _safe_opt_int(st.get("remind_before_minutes"))
        st["notify_channels"] = _normalize_notify_channels(st.get("notify_channels"))
        esc_action = str(st.get("escalation_action") or "NONE").strip().upper()
        st["escalation_action"] = esc_action if esc_action in VALID_ESCALATION_ACTIONS else "NONE"
        raw_esc_type = str(st.get("escalate_to_type") or "").strip().upper()
        st["escalate_to_type"] = raw_esc_type if raw_esc_type in ("ROLE", "USERS") else None
        st["escalate_to_refs"] = [str(x).strip() for x in (st.get("escalate_to_refs") or []) if str(x).strip()]
        out.append(st)
    return out


def make_default_step(step_no: int = 1) -> dict[str, Any]:
    """Tạo một cấp duyệt mặc định mới (đủ cấu hình GĐ2)."""
    return {
        "step_no": int(step_no),
        "step_name": f"Cấp duyệt {int(step_no)}",
        "approver_type": "ROLE",
        "approver_refs": [],
        "approval_mode": "ANY_ONE",
        "quorum_count": None,
        "send_back_target": "SUBMITTER",
        "skip_condition": None,
        "allow_bulk": False,
        "sla_hours": None,
        "sla_calendar_mode": "WALL_CLOCK",
        "remind_before_minutes": None,
        "notify_channels": ["IN_APP"],
        "escalation_action": "NONE",
        "escalate_to_type": None,
        "escalate_to_refs": [],
    }


def make_blank_policy_draft(entity_type: str = "OCR_DOC") -> dict[str, Any]:
    """Khởi tạo bản nháp quy trình phê duyệt mới với 1 cấp duyệt mặc định."""
    eff_entity = entity_type if entity_type in ENTITY_TYPE_LABELS else "OCR_DOC"
    return {
        "id": None,
        "code": "",
        "name": "",
        "description": "",
        "entity_type": eff_entity,
        "priority": 100,
        "trigger_mode": "MANUAL_SUBMIT",
        "scope_filter": {"doc_type_codes": [], "source_channels": []},
        "condition_rules": None,
        "maker_checker_mode": "NO_SELF_APPROVE",
        "require_comment_on_override": True,
        "post_action": {"emit_webhook": True, "auto_push_dataset": False},
        "policy_version": 1,
        "is_active": False,
        "persisted_is_active": False,
        "row_version": None,
        "total_instance_count": 0,
        "active_instance_count": 0,
        "steps": [make_default_step(1)],
    }


def _safe_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool) or val == "":
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def normalize_policy_to_draft(policy: dict[str, Any] | None) -> dict[str, Any]:
    """Chuẩn hóa dict quy trình từ service về cấu trúc draft thống nhất cho UI."""
    if not isinstance(policy, dict) or not policy:
        return make_blank_policy_draft()
    raw_scope = policy.get("scope_filter")
    scope: dict[str, Any] = dict(raw_scope) if isinstance(raw_scope, dict) else {}
    raw_post = policy.get("post_action")
    post_action: dict[str, Any] = dict(raw_post) if isinstance(raw_post, dict) else {}
    raw_steps = sorted(
        [dict(s) for s in (policy.get("steps") or []) if isinstance(s, dict)],
        key=lambda x: _safe_int(x.get("step_no"), 0),
    )
    return {
        "id": _safe_int(policy.get("id")) if policy.get("id") is not None else None,
        "code": str(policy.get("code") or ""),
        "name": str(policy.get("name") or ""),
        "description": str(policy.get("description") or ""),
        "entity_type": str(policy.get("entity_type") or "OCR_DOC").strip().upper(),
        "priority": _safe_int(policy.get("priority"), 100),
        "trigger_mode": str(policy.get("trigger_mode") or "MANUAL_SUBMIT").strip().upper(),
        "scope_filter": {
            "doc_type_codes": [str(x).strip().upper() for x in (scope.get("doc_type_codes") or []) if str(x).strip()],
            "source_channels": [str(x).strip().upper() for x in (scope.get("source_channels") or []) if str(x).strip()],
        },
        "condition_rules": _normalize_condition_group(policy.get("condition_rules")),
        "maker_checker_mode": str(policy.get("maker_checker_mode") or "NO_SELF_APPROVE").strip().upper(),
        "require_comment_on_override": bool(policy.get("require_comment_on_override", True)),
        "post_action": {
            "emit_webhook": bool(post_action.get("emit_webhook", True)),
            "auto_push_dataset": bool(post_action.get("auto_push_dataset", False)),
        },
        "policy_version": _safe_int(policy.get("policy_version"), 1),
        "is_active": bool(policy.get("is_active", False)),
        "persisted_is_active": bool(policy.get("is_active", False)),
        "row_version": _safe_int(policy.get("row_version")) if policy.get("row_version") is not None else None,
        "total_instance_count": _safe_int(policy.get("total_instance_count"), 0),
        "active_instance_count": _safe_int(policy.get("active_instance_count"), 0),
        "steps": renumber_steps(raw_steps),
    }


def find_step_in_draft(draft: dict[str, Any] | None, step_no: int | None) -> dict[str, Any] | None:
    if not isinstance(draft, dict) or step_no is None:
        return None
    for st in draft.get("steps") or []:
        if isinstance(st, dict) and _safe_int(st.get("step_no"), 0) == int(step_no):
            return st
    return None


def insert_step_in_draft(draft: dict[str, Any], after_step: int) -> tuple[dict[str, Any], int]:
    """Chèn 1 cấp duyệt mới ngay sau `after_step` (`0` = đầu danh sách) và đánh số lại `1..N`."""
    out = copy.deepcopy(draft)
    steps = list(out.get("steps") or [])
    insert_idx = max(0, min(int(after_step), len(steps)))
    new_step = make_default_step(insert_idx + 1)
    steps.insert(insert_idx, new_step)
    out["steps"] = renumber_steps(steps)
    return out, insert_idx + 1


def move_step_in_draft(
    draft: dict[str, Any],
    step_no: int,
    direction: Literal["up", "down"],
) -> tuple[dict[str, Any], int]:
    """Hoán đổi thứ tự cấp duyệt lên hoặc xuống và đánh số lại `1..N`."""
    out = copy.deepcopy(draft)
    steps = renumber_steps(list(out.get("steps") or []))
    idx = next((i for i, s in enumerate(steps) if int(s["step_no"]) == int(step_no)), None)
    if idx is None:
        out["steps"] = steps
        return out, int(step_no)
    target_idx = idx - 1 if direction == "up" else idx + 1
    if target_idx < 0 or target_idx >= len(steps):
        out["steps"] = steps
        return out, idx + 1
    steps[idx], steps[target_idx] = steps[target_idx], steps[idx]
    out["steps"] = renumber_steps(steps)
    return out, target_idx + 1


def delete_step_in_draft(draft: dict[str, Any], step_no: int) -> tuple[dict[str, Any], int | None]:
    """Xóa cấp duyệt `step_no` và đánh số lại các cấp còn lại `1..N`."""
    out = copy.deepcopy(draft)
    steps = renumber_steps(list(out.get("steps") or []))
    remaining = [s for s in steps if int(s["step_no"]) != int(step_no)]
    renumbered = renumber_steps(remaining)
    out["steps"] = renumbered
    if not renumbered:
        return out, None
    next_sel = min(int(step_no), len(renumbered))
    return out, next_sel


def update_step_in_draft(
    draft: dict[str, Any],
    step_no: int,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Cập nhật thuộc tính của cấp `step_no` trong draft (giữ nguyên `skip_condition` nếu không truyền vào)."""
    out = copy.deepcopy(draft)
    steps = list(out.get("steps") or [])
    for st in steps:
        if int(st.get("step_no") or 0) == int(step_no):
            for key, val in updates.items():
                if key == "skip_condition":
                    st["skip_condition"] = _normalize_condition_group(val)
                else:
                    st[key] = copy.deepcopy(val)
            break
    out["steps"] = renumber_steps(steps)
    return out


def _coerce_rule_input_value(field: str, op: str, raw_val: Any) -> Any:
    if op in UNARY_OPERATORS:
        return None
    if raw_val is None:
        return ""
    if isinstance(raw_val, bool):
        return raw_val
    text = str(raw_val).strip()
    if field in _BOOL_RULE_FIELDS:
        low = text.lower()
        if low in ("true", "1", "y", "yes", "có", "co"):
            return True
        if low in ("false", "0", "n", "no", "không", "khong"):
            return False
    return text


def build_condition_group_from_rows(
    logic: str | None,
    fields: list[Any] | None,
    ops: list[Any] | None,
    vals: list[Any] | None,
    *,
    drop_incomplete: bool = False,
) -> dict[str, Any] | None:
    """Dựng `ConditionGroupDTO` dạng dict từ các dòng nhập liệu Dynamic Rule Builder."""
    eff_logic = str(logic or "ALL").strip().upper()
    if eff_logic not in ("ALL", "ANY"):
        eff_logic = "ALL"

    f_list = list(fields or [])
    o_list = list(ops or [])
    v_list = list(vals or [])
    count = max(len(f_list), len(o_list), len(v_list))
    if count == 0:
        return None

    rules: list[dict[str, Any]] = []
    for idx in range(count):
        field = str(f_list[idx] or "").strip() if idx < len(f_list) else ""
        op = str(o_list[idx] or "EQ").strip().upper() if idx < len(o_list) else "EQ"
        raw_val = v_list[idx] if idx < len(v_list) else ""
        if drop_incomplete and not field:
            continue
        val = _coerce_rule_input_value(field, op, raw_val)
        rules.append({"field": field, "op": op, "value": val})

    if not rules:
        return None
    return {"logic": eff_logic, "rules": rules}


def _clean_condition_for_save(group: dict[str, Any] | None) -> dict[str, Any] | None:
    """Làm sạch nhóm điều kiện trước khi đưa vào `ApprovalPolicySaveDTO`."""
    if not isinstance(group, dict):
        return None
    raw_rules = group.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        return None
    cleaned: list[dict[str, Any]] = []
    for item in raw_rules:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "").strip()
        op = str(item.get("op") or "EQ").strip().upper()
        if not field:
            continue
        val = _coerce_rule_input_value(field, op, item.get("value"))
        cleaned.append({"field": field, "op": op, "value": val})
    if not cleaned:
        return None
    logic = str(group.get("logic") or "ALL").strip().upper()
    return {"logic": "ANY" if logic == "ANY" else "ALL", "rules": cleaned}


def build_save_dto_from_draft(draft: dict[str, Any]) -> ApprovalPolicySaveDTO:
    """Chuyển đổi bản nháp UI thành `ApprovalPolicySaveDTO` có kiểm tra Pydantic v2."""
    raw_scope = draft.get("scope_filter")
    scope: dict[str, Any] = dict(raw_scope) if isinstance(raw_scope, dict) else {}
    raw_post = draft.get("post_action")
    post_action: dict[str, Any] = dict(raw_post) if isinstance(raw_post, dict) else {}
    priority_int = _safe_int(draft.get("priority"), 100)

    steps_clean = []
    for st in renumber_steps(list(draft.get("steps") or [])):
        esc_action = str(st.get("escalation_action") or "NONE").strip().upper()
        esc_type = st.get("escalate_to_type") if esc_action == "ESCALATE_TO" else None
        esc_refs = list(st.get("escalate_to_refs") or []) if esc_action == "ESCALATE_TO" else []
        steps_clean.append(
            {
                "id": st.get("id"),
                "step_no": int(st["step_no"]),
                "step_name": str(st.get("step_name") or f"Cấp duyệt {st['step_no']}").strip(),
                "approver_type": st["approver_type"],
                "approver_refs": list(st.get("approver_refs") or []),
                "approval_mode": st["approval_mode"],
                "quorum_count": st.get("quorum_count") if st["approval_mode"] == "QUORUM" else None,
                "skip_condition": _clean_condition_for_save(st.get("skip_condition")),
                "send_back_target": st["send_back_target"],
                "allow_bulk": bool(st.get("allow_bulk", False)),
                "sla_hours": st.get("sla_hours"),
                "sla_calendar_mode": str(st.get("sla_calendar_mode") or "WALL_CLOCK").strip().upper(),
                "remind_before_minutes": st.get("remind_before_minutes"),
                "notify_channels": list(st["notify_channels"])
                if isinstance(st.get("notify_channels"), list)
                else ["IN_APP"],
                "escalation_action": esc_action,
                "escalate_to_type": esc_type,
                "escalate_to_refs": esc_refs,
            }
        )

    payload: dict[str, Any] = {
        "id": int(draft["id"]) if draft.get("id") is not None else None,
        "code": str(draft.get("code") or "").strip().upper(),
        "name": str(draft.get("name") or "").strip(),
        "description": str(draft.get("description") or "").strip() or None,
        "entity_type": str(draft.get("entity_type") or "OCR_DOC").strip().upper(),
        "scope_filter": {
            "doc_type_codes": list(scope.get("doc_type_codes") or []),
            "source_channels": list(scope.get("source_channels") or []),
        },
        "trigger_mode": str(draft.get("trigger_mode") or "MANUAL_SUBMIT").strip().upper(),
        "condition_rules": _clean_condition_for_save(draft.get("condition_rules")),
        "priority": priority_int,
        "maker_checker_mode": str(draft.get("maker_checker_mode") or "NO_SELF_APPROVE").strip().upper(),
        "require_comment_on_override": bool(draft.get("require_comment_on_override", True)),
        "post_action": {
            "emit_webhook": bool(post_action.get("emit_webhook", True)),
            "auto_push_dataset": bool(post_action.get("auto_push_dataset", False)),
        },
        "is_active": bool(draft.get("is_active", False)),
        "row_version": int(draft["row_version"]) if draft.get("row_version") is not None else None,
        "steps": steps_clean,
    }
    return ApprovalPolicySaveDTO.model_validate(payload)


def normalize_simulation_for_builder(sim: dict[str, Any] | None) -> dict[str, Any] | None:
    """Chuẩn hóa kết quả từ `dry_run_policy` / `simulate_policy_flow` khớp với `render_approval_flow_builder`."""
    if not isinstance(sim, dict):
        return None
    out = copy.deepcopy(sim)
    out["matched"] = bool(out.get("will_trigger", out.get("matched", True)))
    norm_steps: list[dict[str, Any]] = []
    for raw_st in out.get("steps") or []:
        if not isinstance(raw_st, dict):
            continue
        st = dict(raw_st)
        st_status = str(st.get("sim_status") or st.get("status") or st.get("outcome") or "").upper()
        st["status"] = st_status
        st["sim_status"] = st_status
        norm_steps.append(st)
    out["steps"] = norm_steps
    return out


# ---------------------------------------------------------------------------
# Pure Helpers — Dựng Options & Pure UI Renderers (4 trạng thái)
# ---------------------------------------------------------------------------


def build_field_select_options(
    catalog: dict[str, Any] | None,
    *,
    extra_keys: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Tạo danh sách option nhóm theo nguồn (Header loại chứng từ / Hệ thống) cho Rule Builder."""
    fields = (catalog or {}).get("fields") or []
    grouped: dict[str, list[dict[str, str]]] = {}
    known_keys: set[str] = set()
    for item in fields:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if not key or key in known_keys:
            continue
        known_keys.add(key)
        label = str(item.get("label") or key).strip()
        grp = str(item.get("group") or "Khác").strip()
        grouped.setdefault(grp, []).append({"value": key, "label": f"{label} ({key})"})

    for extra in extra_keys or []:
        ek = str(extra or "").strip()
        if ek and ek not in known_keys:
            known_keys.add(ek)
            grouped.setdefault("Trường đã lưu", []).append({"value": ek, "label": ek})

    return [{"group": grp, "items": items} for grp, items in grouped.items() if items]


def build_delegation_user_options(catalog: dict[str, Any] | None) -> list[dict[str, str]]:
    """Tạo options người dùng `(value=str(id))` cho Drawer Ủy quyền."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for u in (catalog or {}).get("users") or []:
        if not isinstance(u, dict) or u.get("id") is None:
            continue
        uid = str(int(u["id"]))
        if uid in seen:
            continue
        seen.add(uid)
        uname = str(u.get("username") or "").strip()
        fname = str(u.get("full_name") or uname).strip()
        out.append({"value": uid, "label": f"{uname} — {fname}" if uname else fname})
    return out


def build_delegation_policy_options(items: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    """Tạo options quy trình `(value=str(id))` cho Drawer Ủy quyền."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for p in items or []:
        if not isinstance(p, dict) or p.get("id") is None:
            continue
        pid = str(int(p["id"]))
        if pid in seen:
            continue
        seen.add(pid)
        code = str(p.get("code") or "").strip()
        name = str(p.get("name") or code).strip()
        ent = str(p.get("entity_type") or "OCR_DOC").strip().upper()
        out.append({"value": pid, "label": f"{code} — {name} ({ent})" if code else name})
    return out


def build_approver_ref_options(
    catalog: dict[str, Any] | None,
    approver_type: str,
    *,
    current_refs: list[str] | None = None,
) -> list[dict[str, str]]:
    """Tạo options động cho MultiSelect Người duyệt theo `ROLE` hoặc `USERS`."""
    cat = catalog or {}
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    if str(approver_type or "ROLE").upper() == "USERS":
        for u in cat.get("users") or []:
            uname = str(u.get("username") or "").strip()
            if not uname or uname in seen:
                continue
            seen.add(uname)
            full_name = str(u.get("full_name") or uname).strip()
            out.append({"value": uname, "label": f"{uname} — {full_name}"})
    else:
        members_map = cat.get("role_members_map") or {}
        for r in cat.get("roles") or []:
            code = str(r.get("code") or "").strip()
            if not code or code in seen:
                continue
            seen.add(code)
            name = str(r.get("name") or code).strip()
            cnt = len(members_map.get(code) or [])
            out.append({"value": code, "label": f"{code} — {name} ({cnt} người)"})

    for ref in current_refs or []:
        r_str = str(ref or "").strip()
        if r_str and r_str not in seen:
            seen.add(r_str)
            out.append({"value": r_str, "label": f"{r_str} (đã lưu)"})
    return out


def _status_badge(is_active: bool) -> dmc.Badge:
    if is_active:
        return dmc.Badge(
            "Đang bật",
            color="ok",
            variant="light",
            size="xs",
            leftSection=DashIconify(icon="lucide:check-circle-2", width=11),
        )
    return dmc.Badge(
        "Nháp",
        color="off",
        variant="light",
        size="xs",
        leftSection=DashIconify(icon="lucide:file-edit", width=11),
    )


def render_policy_master_list(
    items: list[dict[str, Any]] | None,
    *,
    selected_id: int | None = None,
    loading: bool = False,
    error: str | None = None,
    has_filter: bool = False,
) -> Any:
    """Dựng danh sách quy trình phê duyệt ở cột trái với đủ 4 trạng thái chuẩn."""
    if loading:
        return skeleton_grid(rows=5)

    nodes: list[Any] = []
    if error:
        nodes.append(
            error_state(
                title="Không thể tải danh sách quy trình",
                message=_clean_msg(error),
                action=button_primary(
                    "Thử lại",
                    id={"type": "aw-retry-list", "idx": 0},
                    icon="lucide:refresh-cw",
                    size="xs",
                ),
                banner_only=True,
            )
        )
        if not items:
            return dmc.Stack(nodes, gap="xs")

    if not items:
        return empty_state(
            title="Không tìm thấy quy trình phù hợp" if has_filter else "Chưa có quy trình phê duyệt",
            description=(
                "Hãy thử điều chỉnh từ khóa, phân hệ hoặc trạng thái lọc."
                if has_filter
                else "Bấm Tạo quy trình để thiết lập luồng phê duyệt đầu tiên."
            ),
            icon="lucide:git-pull-request-arrow",
        )

    for p in items:
        pid = int(p["id"])
        code = str(p.get("code") or "")
        name = str(p.get("name") or "")
        priority = _safe_int(p.get("priority"), 100)
        step_count = _safe_int(p.get("step_count"), len(p.get("steps") or []))
        ver = int(p.get("policy_version") or 1)
        is_active = bool(p.get("is_active", False))
        is_selected = selected_id is not None and int(selected_id) == pid
        cls = "ds-item-card ds-item-selected" if is_selected else "ds-item-card"

        nodes.append(
            html.Button(
                id={"type": "aw-policy-item", "policy_id": pid},
                n_clicks=0,
                type="button",
                className=cls,
                children=[
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                        gap=6,
                        children=[
                            html.Span(code, className="rh-code aflow-mono ds-truncate"),
                            _status_badge(is_active),
                        ],
                    ),
                    dmc.Text(name, size="xs", fw=600, className="ds-truncate"),
                    dmc.Group(
                        gap=4,
                        wrap="wrap",
                        children=[
                            dmc.Badge(f"Ưu tiên {priority}", size="xs", variant="light", color="purple"),
                            dmc.Badge(f"{step_count} cấp", size="xs", variant="outline", color="gray"),
                            dmc.Badge(f"v{ver}", size="xs", variant="light", color="info"),
                        ],
                    ),
                ],
            )
        )
    return nodes


def render_detail_header_bar(draft: dict[str, Any] | None) -> Any:
    """Dựng phần tiêu đề + badge phiên bản + badge trạng thái trên thanh công cụ cột phải."""
    d = draft or make_blank_policy_draft()
    is_new = d.get("id") is None
    code = str(d.get("code") or "").strip()
    name = str(d.get("name") or "").strip()
    ver = int(d.get("policy_version") or 1)
    is_active = bool(d.get("is_active", False))

    title_text = "Tạo quy trình phê duyệt mới" if is_new else (f"{code} — {name}" if code else name or "Quy trình phê duyệt")
    badges: list[Any] = [
        dmc.Badge(f"v{ver}", size="xs", variant="light", color="info"),
        _status_badge(is_active),
    ]
    if is_new:
        badges.append(dmc.Badge("Chưa lưu", size="xs", variant="outline", color="warn"))

    return dmc.Group(
        gap="xs",
        align="center",
        wrap="wrap",
        style={"minWidth": 0, "flex": "1 1 auto"},
        children=[
            dmc.Title(title_text, order=5, className="ds-truncate", style={"maxWidth": "420px"}),
            dmc.Group(badges, gap=4, wrap="nowrap"),
        ],
    )


def render_condition_rows(
    prefix: Literal["aw-cond", "aw-skip"],
    group: dict[str, Any] | None,
    catalog: dict[str, Any] | None,
    *,
    can_edit: bool = True,
) -> Any:
    """Dựng danh sách dòng điều kiện dùng chung cho Khối 1 (`aw-cond`) và Step Skip (`aw-skip`)."""
    rules = list((group or {}).get("rules") or []) if isinstance(group, dict) else []
    if not rules:
        empty_note = (
            "Chưa có điều kiện kích hoạt — quy trình áp dụng cho mọi chứng từ thuộc phạm vi."
            if prefix == "aw-cond"
            else "Chưa có điều kiện tự động bỏ qua — cấp duyệt này luôn được thực thi."
        )
        return dmc.Text(empty_note, size="xs", c="dimmed")

    extra_keys = [str(r.get("field") or "") for r in rules if isinstance(r, dict) and r.get("field")]
    field_options = build_field_select_options(catalog, extra_keys=extra_keys)

    rows: list[Any] = []
    for idx, rule in enumerate(rules):
        if not isinstance(rule, dict):
            continue
        field_val = str(rule.get("field") or "") or None
        op_val = str(rule.get("op") or "EQ").upper()
        raw_val = rule.get("value")
        if isinstance(raw_val, bool):
            val_str = "true" if raw_val else "false"
        elif raw_val is None:
            val_str = ""
        else:
            val_str = str(raw_val)
        is_unary = op_val in UNARY_OPERATORS

        rows.append(
            html.Div(
                style={
                    "display": "grid",
                    "gridTemplateColumns": "minmax(0, 1.4fr) minmax(0, 1fr) minmax(0, 1.1fr) auto",
                    "gap": "var(--space-6)",
                    "alignItems": "center",
                },
                children=[
                    dmc.Select(
                        id={"type": f"{prefix}-field", "idx": idx},
                        data=field_options,
                        value=field_val,
                        placeholder="Chọn trường dữ liệu",
                        searchable=True,
                        size="xs",
                        disabled=not can_edit,
                        **{"aria-label": f"Trường điều kiện dòng {idx + 1}"},
                    ),
                    dmc.Select(
                        id={"type": f"{prefix}-op", "idx": idx},
                        data=OPERATOR_OPTIONS,
                        value=op_val,
                        allowDeselect=False,
                        size="xs",
                        disabled=not can_edit,
                        **{"aria-label": f"Toán tử dòng {idx + 1}"},
                    ),
                    dmc.TextInput(
                        id={"type": f"{prefix}-val", "idx": idx},
                        value="" if is_unary else val_str,
                        placeholder="Không cần giá trị" if is_unary else "Nhập giá trị so sánh",
                        size="xs",
                        disabled=(not can_edit) or is_unary,
                        **{"aria-label": f"Giá trị điều kiện dòng {idx + 1}"},
                    ),
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:trash-2", width=13),
                        id={"type": f"{prefix}-del", "idx": idx},
                        variant="subtle",
                        color="crit",
                        size="sm",
                        disabled=not can_edit,
                        **{"aria-label": f"Xóa dòng điều kiện {idx + 1}"},
                    ),
                ],
            )
        )
    return dmc.Stack(rows, gap=6)


def render_lint_summary_bar(lint_issues: list[dict[str, Any]] | None) -> Any:
    """Hiển thị tóm tắt live Linter trên đầu Khối 2."""
    issues = lint_issues or []
    err_cnt = sum(1 for x in issues if str(x.get("level") or "").lower() == "error")
    warn_cnt = sum(1 for x in issues if str(x.get("level") or "").lower() != "error")
    if err_cnt == 0 and warn_cnt == 0:
        return dmc.Badge(
            "Cấu hình hợp lệ",
            color="ok",
            variant="light",
            size="xs",
            leftSection=DashIconify(icon="lucide:check-circle-2", width=11),
        )
    badges: list[Any] = []
    if err_cnt > 0:
        badges.append(
            dmc.Badge(
                f"{err_cnt} lỗi cấu hình",
                color="crit",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:alert-circle", width=11),
            )
        )
    if warn_cnt > 0:
        badges.append(
            dmc.Badge(
                f"{warn_cnt} cảnh báo",
                color="warn",
                variant="light",
                size="xs",
                leftSection=DashIconify(icon="lucide:alert-triangle", width=11),
            )
        )
    return dmc.Group(badges, gap=4)


def render_canvas_with_live_lint(
    draft: dict[str, Any] | None,
    *,
    selected_step_no: int | None = None,
    simulation: dict[str, Any] | None = None,
    catalog: dict[str, Any] | None = None,
    can_edit: bool = True,
) -> tuple[Any, Any]:
    """Chạy `lint_policy_definition` live và dựng Canvas sơ đồ + thanh tóm tắt lỗi."""
    d = draft or make_blank_policy_draft()
    cat = catalog or {}
    steps = list(d.get("steps") or [])
    active_roles = {str(r["code"]) for r in (cat.get("roles") or []) if r.get("code")}
    active_users = {str(u["username"]) for u in (cat.get("users") or []) if u.get("username")}
    role_members_map = cat.get("role_members_map") or {}
    field_labels = cat.get("field_labels") or {}

    lint_issues = lint_policy_definition(
        d,
        steps,
        active_roles,
        active_users,
        role_members_map=role_members_map,
    )
    cond_summary = summarize_condition_group(d.get("condition_rules"), field_labels=field_labels)
    canvas = render_approval_flow_builder(
        d,
        steps,
        selected_step_no=selected_step_no,
        lint_issues=lint_issues,
        simulation=normalize_simulation_for_builder(simulation),
        can_edit=can_edit,
        field_labels=field_labels,
        condition_summary=cond_summary,
    )
    return canvas, render_lint_summary_bar(lint_issues)


def render_dryrun_result_panel(
    sim: dict[str, Any] | None,
    *,
    error: str | None = None,
) -> Any:
    """Dựng khối kết quả chi tiết cho Modal Mô phỏng thử quy trình (Dry-run)."""
    if error:
        return alert_box(title="Không thể chạy mô phỏng", message=_clean_msg(error), tone="crit")
    if not isinstance(sim, dict):
        return dmc.Text(
            "Chọn chứng từ thật hoặc nhập thông số giả lập rồi bấm Chạy mô phỏng để xem đường đi thực tế và tô sáng trực tiếp trên sơ đồ.",
            size="xs",
            c="dimmed",
        )

    will_trigger = bool(sim.get("will_trigger", sim.get("matched", False)))
    matched_scope = bool(sim.get("matched_scope", True))
    matched_cond = bool(sim.get("matched_condition", True))
    summary = _clean_msg(sim.get("summary") or "")
    doc_summary = str(sim.get("doc_summary") or "")
    submitter = str(sim.get("submitter_username") or "")

    step_nodes: list[Any] = []
    for st in sim.get("steps") or []:
        st_no = int(st.get("step_no") or 0)
        st_name = str(st.get("step_name") or f"Cấp {st_no}")
        st_status = str(st.get("sim_status") or st.get("status") or "").upper()
        reason = _clean_msg(st.get("reason") or "")
        eligible = [str(u) for u in (st.get("eligible_approvers") or [])]
        blocked = [str(u) for u in (st.get("blocked_approvers") or [])]

        if st_status == "WILL_RUN":
            badge = dmc.Badge("Sẽ chạy", color="ok", variant="light", size="xs", leftSection=DashIconify(icon="lucide:check-circle-2", width=11))
        elif st_status == "WILL_SKIP":
            badge = dmc.Badge("Tự động bỏ qua", color="off", variant="light", size="xs", leftSection=DashIconify(icon="lucide:fast-forward", width=11))
        else:
            badge = dmc.Badge("Xung đột Maker-Checker", color="warn", variant="light", size="xs", leftSection=DashIconify(icon="lucide:shield-alert", width=11))

        meta_lines: list[Any] = [dmc.Text(reason, size="xs", c="dimmed")]
        if eligible:
            meta_lines.append(dmc.Text(f"Người duyệt hợp lệ: {', '.join(eligible)}", size="xs"))
        if blocked:
            meta_lines.append(dmc.Text(f"Bị chặn bởi Maker-Checker: {', '.join(blocked)}", size="xs", c="warn"))
        predicted_due = st.get("predicted_due_at")
        if predicted_due:
            meta_lines.append(
                dmc.Text(f"Hạn SLA dự kiến: {format_vn_datetime(predicted_due)}", size="xs", c="dimmed")
            )
        for pair in st.get("delegation_pairs") or []:
            if isinstance(pair, dict) and pair.get("from_username") and pair.get("to_username"):
                meta_lines.append(
                    dmc.Text(
                        f"Ủy quyền hiệu lực: {pair['from_username']} -> {pair['to_username']}",
                        size="xs",
                        c="info",
                    )
                )
        for b_del in st.get("blocked_delegations") or []:
            if isinstance(b_del, dict) and b_del.get("from_username") and b_del.get("to_username"):
                meta_lines.append(
                    dmc.Text(
                        f"Chặn ủy quyền (Maker-Checker): {b_del['from_username']} -> {b_del['to_username']}",
                        size="xs",
                        c="warn",
                    )
                )

        step_nodes.append(
            dmc.Paper(
                withBorder=True,
                radius="sm",
                p="xs",
                bg="var(--surface)",
                children=dmc.Stack(
                    gap=4,
                    children=[
                        dmc.Group(
                            justify="space-between",
                            align="center",
                            children=[
                                dmc.Text(f"Cấp {st_no}: {st_name}", size="xs", fw=600),
                                badge,
                            ],
                        ),
                        *meta_lines,
                    ],
                ),
            )
        )

    return dmc.Stack(
        gap="xs",
        children=[
            alert_box(
                title="Kết quả mô phỏng quy trình",
                message=summary or "Đã hoàn tất mô phỏng.",
                tone="ok" if will_trigger else "warn",
            ),
            dmc.Group(
                gap=6,
                wrap="wrap",
                children=[
                    dmc.Badge(
                        "Khớp phạm vi" if matched_scope else "Ngoài phạm vi",
                        color="ok" if matched_scope else "off",
                        variant="light",
                        size="xs",
                    ),
                    dmc.Badge(
                        "Thỏa điều kiện" if matched_cond else "Không thỏa điều kiện",
                        color="ok" if matched_cond else "off",
                        variant="light",
                        size="xs",
                    ),
                    *(
                        [dmc.Badge(doc_summary, color="info", variant="outline", size="xs")]
                        if doc_summary
                        else []
                    ),
                    *(
                        [dmc.Badge(f"Người trình: {submitter}", color="gray", variant="outline", size="xs")]
                        if submitter
                        else []
                    ),
                ],
            ),
            dmc.Stack(step_nodes, gap=6) if step_nodes else dmc.Text("Quy trình chưa có cấp duyệt nào.", size="xs", c="dimmed"),
        ],
    )


# ---------------------------------------------------------------------------
# Service Action Wrappers (dùng chung cho Callback & Unit Test)
# ---------------------------------------------------------------------------


def load_policies_action(
    ctx: Ctx | None,
    *,
    entity_type: str | None = None,
    status_filter: str | None = "ALL",
    search: str | None = None,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    eff_entity = None if (not entity_type or entity_type == "ALL") else str(entity_type).strip().upper()
    eff_active: bool | None = None
    if status_filter == "ACTIVE":
        eff_active = True
    elif status_filter == "DRAFT":
        eff_active = False
    res = list_policies(ctx, entity_type=eff_entity, is_active=eff_active, search=(search or "").strip() or None)
    if not res.ok:
        return None, _clean_msg(res.message or "Không thể tải danh sách quy trình.")
    return list(res.data or []), None


def load_policy_detail_action(ctx: Ctx | None, policy_id: int) -> tuple[dict[str, Any] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    res = get_policy_detail(ctx, int(policy_id))
    if not res.ok or not res.data:
        return None, _clean_msg(res.message or f"Không tìm thấy quy trình id={policy_id}.")
    return normalize_policy_to_draft(res.data), None


def save_policy_action(ctx: Ctx | None, draft: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not _can_edit_policies(ctx):
        return None, "Chỉ quản trị viên (ADMIN) mới có quyền lưu quy trình phê duyệt."
    try:
        dto = build_save_dto_from_draft(draft)
    except ValidationError as exc:
        return None, _format_validation_error(exc)
    res = save_policy_with_steps(ctx, dto)
    if not res.ok or not res.data:
        return None, _clean_msg(res.message or "Không thể lưu quy trình phê duyệt.")
    return normalize_policy_to_draft(res.data), None


def clone_policy_action(ctx: Ctx | None, policy_id: int | None) -> tuple[dict[str, Any] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not policy_id:
        return None, "Hãy lưu quy trình trước khi nhân bản."
    res = clone_policy(ctx, int(policy_id))
    if not res.ok or not res.data:
        return None, _clean_msg(res.message or "Không thể nhân bản quy trình.")
    return normalize_policy_to_draft(res.data), None


def toggle_policy_active_action(
    ctx: Ctx | None,
    policy_id: int | None,
    *,
    is_active: bool,
    row_version: int | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not policy_id:
        return None, "Hãy lưu quy trình trước khi bật hoặc tạm ngưng."
    res = toggle_policy_active(ctx, int(policy_id), is_active=bool(is_active), row_version=row_version)
    if not res.ok or not res.data:
        return None, _clean_msg(res.message or "Không thể thay đổi trạng thái quy trình.")
    return normalize_policy_to_draft(res.data), None


def delete_policy_action(ctx: Ctx | None, policy_id: int | None) -> tuple[bool, str]:
    if ctx is None:
        return False, "Phiên đăng nhập đã hết hạn."
    if not policy_id:
        return False, "Không có quy trình nào để xóa."
    res = delete_policy(ctx, int(policy_id))
    if not res.ok:
        return False, _clean_msg(res.message or "Không thể xóa quy trình.")
    code = str((res.data or {}).get("code") or f"id={policy_id}")
    return True, f"Đã xóa quy trình {code}."


def load_delegations_action(ctx: Ctx | None) -> tuple[list[dict[str, Any]], str | None]:
    if ctx is None:
        return [], "Phiên đăng nhập đã hết hạn."
    res = list_approval_delegations(ctx)
    if not res.ok:
        return [], _clean_msg(res.message or "Không thể tải danh sách lịch ủy quyền.")
    return list(res.data or []), None


def save_delegation_action(
    ctx: Ctx | None,
    *,
    from_user_id: str | int | None,
    to_user_id: str | int | None,
    entity_type: str | None,
    policy_id: str | int | None,
    valid_from_vn: str | None,
    valid_to_vn: str | None,
    reason: str | None,
) -> tuple[dict[str, Any] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if to_user_id in (None, ""):
        return None, "Vui lòng chọn người nhận ủy quyền."
    try:
        parsed_to = int(str(to_user_id).strip())
    except ValueError:
        return None, "Người nhận ủy quyền không hợp lệ."

    parsed_from: int | None = None
    if from_user_id not in (None, ""):
        try:
            parsed_from = int(str(from_user_id).strip())
        except ValueError:
            return None, "Người ủy quyền không hợp lệ."

    parsed_policy: int | None = None
    if policy_id not in (None, ""):
        try:
            parsed_policy = int(str(policy_id).strip())
        except ValueError:
            return None, "Quy trình áp dụng không hợp lệ."

    valid_from_utc = vn_datetime_local_to_utc_iso(valid_from_vn)
    valid_to_utc = vn_datetime_local_to_utc_iso(valid_to_vn)
    if not valid_from_utc or not valid_to_utc:
        return None, "Vui lòng nhập đầy đủ thời điểm bắt đầu và kết thúc ủy quyền."

    try:
        dto = ApprovalDelegationSaveDTO(
            from_user_id=parsed_from,
            to_user_id=parsed_to,
            entity_type=str(entity_type or "*").strip().upper(),
            policy_id=parsed_policy,
            valid_from=valid_from_utc,
            valid_to=valid_to_utc,
            reason=str(reason or "").strip() or None,
        )
    except ValidationError as exc:
        return None, _format_validation_error(exc)

    res = save_approval_delegation(ctx, dto)
    if not res.ok or not res.data:
        return None, _clean_msg(res.message or "Không thể lưu lịch ủy quyền.")
    return dict(res.data), None


def revoke_delegation_action(
    ctx: Ctx | None,
    delegation_id: int | None,
) -> tuple[dict[str, Any] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    if not delegation_id:
        return None, "Không xác định được lịch ủy quyền cần thu hồi."
    res = revoke_approval_delegation(ctx, int(delegation_id))
    if not res.ok or not res.data:
        return None, _clean_msg(res.message or "Không thể thu hồi lịch ủy quyền.")
    return dict(res.data), None


def run_dryrun_action(
    ctx: Ctx | None,
    draft: dict[str, Any] | None,
    *,
    mode: str = "SAMPLE",
    doc_id: str | int | None = None,
    doc_type_code: str | None = None,
    total_amount: str | int | float | None = None,
    confidence_score: str | int | float | None = None,
    has_warning: bool = False,
    submitter_username: str | None = None,
    extra_json: str | None = None,
) -> tuple[dict[str, Any] | None, str | None]:
    if ctx is None:
        return None, "Phiên đăng nhập đã hết hạn."
    pol_draft = draft or make_blank_policy_draft()
    eff_entity = str(pol_draft.get("entity_type") or "OCR_DOC").strip().upper()
    is_issue = eff_entity == "ISSUE"

    eff_mode = str(mode or "SAMPLE").strip().upper()
    submitter = str(submitter_username or "").strip() or None

    if eff_mode == "REAL_DOC":
        if doc_id in (None, ""):
            msg = (
                "Vui lòng chọn một hồ sơ chênh lệch thật để chạy mô phỏng."
                if is_issue
                else "Vui lòng chọn một chứng từ OCR thật để chạy mô phỏng."
            )
            return None, msg
        try:
            parsed_doc_id = int(str(doc_id).strip())
        except ValueError:
            return None, "Mã hồ sơ mô phỏng không hợp lệ."
        dto = ApprovalDryRunRequestDTO(
            doc_id=parsed_doc_id,
            submitter_username=submitter,
        )
    else:
        parsed_extra: dict[str, Any] = {}
        if extra_json and str(extra_json).strip():
            try:
                raw_extra = json.loads(str(extra_json))
            except json.JSONDecodeError as exc:
                return None, f"JSON trường bổ sung không hợp lệ: {exc.msg}."
            if not isinstance(raw_extra, dict):
                return None, "JSON trường bổ sung phải là đối tượng key-value dạng dict."
            parsed_extra = raw_extra

        if is_issue:
            sample_payload: dict[str, Any] = {"status": "OPEN"}
            if total_amount not in (None, ""):
                sample_payload["diff_amount"] = str(total_amount).strip()
            if doc_type_code and str(doc_type_code).strip():
                sample_payload["template_code"] = str(doc_type_code).strip().upper()
            sample_payload.update(parsed_extra)
            if "abs_diff_amount" in parsed_extra and "diff_amount" not in parsed_extra:
                sample_payload["diff_amount"] = parsed_extra["abs_diff_amount"]
            dto = ApprovalDryRunRequestDTO(
                submitter_username=submitter,
                sample_payload=sample_payload,
            )
        else:
            sample_payload = {
                "has_validation_warning": bool(has_warning),
                "has_validation_error": False,
            }
            if total_amount not in (None, ""):
                sample_payload["total_amount"] = str(total_amount).strip()
            if confidence_score not in (None, ""):
                sample_payload["confidence_score"] = str(confidence_score).strip()
            sample_payload.update(parsed_extra)
            dto = ApprovalDryRunRequestDTO(
                doc_type_code=(str(doc_type_code or "").strip().upper() or None),
                submitter_username=submitter,
                sample_payload=sample_payload,
            )

    res = dry_run_policy(
        ctx,
        int(pol_draft["id"]) if pol_draft.get("id") is not None else None,
        dto,
        draft_policy=pol_draft,
        draft_steps=list(pol_draft.get("steps") or []),
    )
    if not res.ok or not res.data:
        return None, _clean_msg(res.message or "Không thể mô phỏng quy trình.")
    return normalize_simulation_for_builder(res.data), None


# ---------------------------------------------------------------------------
# Internal UI Sync Helpers
# ---------------------------------------------------------------------------


def _step_inspector_props_for(
    draft: dict[str, Any],
    selected_step_no: int | None,
    catalog: dict[str, Any] | None,
    *,
    can_edit: bool,
) -> tuple[Any, ...]:
    """Trả tuple 23 props để điền đồng bộ cho Step Inspector (gồm đủ các trường GĐ2)."""
    step = find_step_in_draft(draft, selected_step_no)
    if step is None:
        return (
            "Chọn một cấp duyệt trên sơ đồ",
            {"display": "block"},
            {"display": "none"},
            "",
            "ROLE",
            build_approver_ref_options(catalog, "ROLE"),
            [],
            "ANY_ONE",
            "SUBMITTER",
            "ALL",
            render_condition_rows("aw-skip", None, catalog, can_edit=can_edit),
            {"display": "none"},
            None,
            False,
            None,
            "WALL_CLOCK",
            None,
            ["IN_APP"],
            "NONE",
            {"display": "none"},
            None,
            build_approver_ref_options(catalog, "ROLE"),
            [],
        )

    approver_type = str(step.get("approver_type") or "ROLE").upper()
    approver_refs = list(step.get("approver_refs") or [])
    skip_cond = step.get("skip_condition")
    skip_logic = str((skip_cond or {}).get("logic") or "ALL").upper() if isinstance(skip_cond, dict) else "ALL"
    approval_mode = str(step.get("approval_mode") or "ANY_ONE").upper()
    if approval_mode not in ("ANY_ONE", "ALL", "QUORUM"):
        approval_mode = "ANY_ONE"
    quorum_count = _safe_opt_int(step.get("quorum_count")) if approval_mode == "QUORUM" else None
    quorum_style = {"display": "block"} if approval_mode == "QUORUM" else {"display": "none"}
    allow_bulk = bool(step.get("allow_bulk", False))
    sla_hours = _safe_opt_int(step.get("sla_hours"))
    sla_cal = str(step.get("sla_calendar_mode") or "WALL_CLOCK").strip().upper()
    if sla_cal not in VALID_SLA_CALENDAR_MODES:
        sla_cal = "WALL_CLOCK"
    remind_min = _safe_opt_int(step.get("remind_before_minutes"))
    notify_channels = _normalize_notify_channels(step.get("notify_channels"))
    esc_action = str(step.get("escalation_action") or "NONE").strip().upper()
    if esc_action not in VALID_ESCALATION_ACTIONS:
        esc_action = "NONE"
    esc_target_style = {"display": "block"} if esc_action == "ESCALATE_TO" else {"display": "none"}
    raw_esc_type = str(step.get("escalate_to_type") or "").strip().upper()
    esc_type: str | None = raw_esc_type if raw_esc_type in ("ROLE", "USERS") else None
    esc_refs = list(step.get("escalate_to_refs") or [])
    esc_opts = build_approver_ref_options(catalog, esc_type or "ROLE", current_refs=esc_refs)

    return (
        f"Chi tiết Cấp {int(step['step_no'])}: {step.get('step_name') or ''}",
        {"display": "none"},
        {"display": "flex", "flexDirection": "column", "gap": "var(--space-8)"},
        str(step.get("step_name") or ""),
        approver_type,
        build_approver_ref_options(catalog, approver_type, current_refs=approver_refs),
        approver_refs,
        approval_mode,
        str(step.get("send_back_target") or "SUBMITTER").upper(),
        skip_logic,
        render_condition_rows("aw-skip", skip_cond, catalog, can_edit=can_edit),
        quorum_style,
        quorum_count,
        allow_bulk,
        sla_hours,
        sla_cal,
        remind_min,
        notify_channels,
        esc_action,
        esc_target_style,
        esc_type,
        esc_opts,
        esc_refs,
    )


def _policy_form_props_for(
    draft: dict[str, Any],
    catalog: dict[str, Any] | None,
    *,
    can_edit: bool,
) -> tuple[Any, ...]:
    """Trả tuple props để điền đồng bộ cho Khối 1, Khối 3 và thanh công cụ."""
    scope = draft.get("scope_filter") or {}
    post_action = draft.get("post_action") or {}
    cond = draft.get("condition_rules")
    cond_logic = str((cond or {}).get("logic") or "ALL").upper() if isinstance(cond, dict) else "ALL"
    is_saved = draft.get("id") is not None
    is_active = bool(draft.get("is_active", False))
    persisted_is_active = bool(draft.get("persisted_is_active", is_active))
    eff_can_edit = _is_policy_editable(draft, can_edit=can_edit)
    toggle_label = "Tạm ngưng" if persisted_is_active else "Bật quy trình"

    return (
        render_detail_header_bar(draft),
        toggle_label,
        (not can_edit) or (not is_saved),
        (not can_edit) or (not is_saved),
        (not eff_can_edit) or (not is_saved),
        str(draft.get("code") or ""),
        str(draft.get("name") or ""),
        str(draft.get("entity_type") or "OCR_DOC"),
        _safe_int(draft.get("priority"), 100),
        str(draft.get("trigger_mode") or "MANUAL_SUBMIT"),
        list(scope.get("doc_type_codes") or []),
        list(scope.get("source_channels") or []),
        str(draft.get("description") or ""),
        cond_logic,
        render_condition_rows("aw-cond", cond, catalog, can_edit=eff_can_edit),
        str(draft.get("maker_checker_mode") or "NO_SELF_APPROVE"),
        bool(draft.get("require_comment_on_override", True)),
        bool(post_action.get("emit_webhook", True)),
        bool(post_action.get("auto_push_dataset", False)),
        is_active,
    )


def _merge_current_ui_into_draft(
    draft: dict[str, Any],
    *,
    code: str | None,
    name: str | None,
    entity_type: str | None,
    priority: int | float | str | None,
    trigger_mode: str | None,
    doc_types: list[str] | None,
    channels: list[str] | None,
    description: str | None,
    cond_logic: str | None,
    cond_fields: list[Any] | None,
    cond_ops: list[Any] | None,
    cond_vals: list[Any] | None,
    mc_mode: str | None,
    req_comment: bool | None,
    emit_webhook: bool | None,
    auto_push: bool | None,
    is_active: bool | None,
    selected_step_no: int | None,
    step_name: str | None,
    step_approver_type: str | None,
    step_approver_refs: list[str] | None,
    step_mode: str | None,
    step_sendback: str | None,
    skip_logic: str | None,
    skip_fields: list[Any] | None,
    skip_ops: list[Any] | None,
    skip_vals: list[Any] | None,
    step_quorum: int | float | str | None = None,
    step_allow_bulk: bool | None = None,
    step_sla_hours: int | float | str | None = None,
    step_sla_calendar: str | None = None,
    step_remind_min: int | float | str | None = None,
    step_notify_channels: list[str] | None = None,
    step_esc_action: str | None = None,
    step_esc_type: str | None = None,
    step_esc_refs: list[str] | None = None,
) -> dict[str, Any]:
    """Hợp nhất giá trị hiện tại trên giao diện vào bản nháp ngay trước khi Lưu hoặc Mô phỏng."""
    out = copy.deepcopy(draft or make_blank_policy_draft())
    out["code"] = str(code or "").strip().upper()
    out["name"] = str(name or "").strip()
    out["entity_type"] = str(entity_type or out.get("entity_type") or "OCR_DOC").strip().upper()
    try:
        out["priority"] = int(priority) if priority not in (None, "") else 100
    except (TypeError, ValueError):
        out["priority"] = 100
    out["trigger_mode"] = str(trigger_mode or "MANUAL_SUBMIT").strip().upper()
    out["scope_filter"] = {
        "doc_type_codes": [str(x).strip().upper() for x in (doc_types or []) if str(x).strip()],
        "source_channels": [str(x).strip().upper() for x in (channels or []) if str(x).strip()],
    }
    out["description"] = str(description or "")
    out["condition_rules"] = build_condition_group_from_rows(cond_logic, cond_fields, cond_ops, cond_vals)
    out["maker_checker_mode"] = str(mc_mode or "NO_SELF_APPROVE").strip().upper()
    out["require_comment_on_override"] = bool(req_comment)
    out["post_action"] = {
        "emit_webhook": bool(emit_webhook),
        "auto_push_dataset": bool(auto_push),
    }
    out["is_active"] = bool(is_active)

    cur_step = find_step_in_draft(out, selected_step_no)
    if selected_step_no is not None and cur_step is not None:
        eff_mode = str(step_mode or "ANY_ONE").strip().upper()
        if eff_mode not in ("ANY_ONE", "ALL", "QUORUM"):
            eff_mode = "ANY_ONE"
        eff_esc_action = str(step_esc_action or cur_step.get("escalation_action") or "NONE").strip().upper()
        eff_esc_type_raw = str(step_esc_type or "").strip().upper()
        eff_esc_type = eff_esc_type_raw if eff_esc_type_raw in ("ROLE", "USERS") else None
        out = update_step_in_draft(
            out,
            int(selected_step_no),
            {
                "step_name": str(step_name or "").strip() or f"Cấp duyệt {int(selected_step_no)}",
                "approver_type": str(step_approver_type or "ROLE").strip().upper(),
                "approver_refs": list(step_approver_refs or []),
                "approval_mode": eff_mode,
                "quorum_count": _safe_opt_int(step_quorum) if eff_mode == "QUORUM" else None,
                "send_back_target": str(step_sendback or "SUBMITTER").strip().upper(),
                "skip_condition": build_condition_group_from_rows(skip_logic, skip_fields, skip_ops, skip_vals),
                "allow_bulk": bool(cur_step.get("allow_bulk", False)) if step_allow_bulk is None else bool(step_allow_bulk),
                "sla_hours": _safe_opt_int(step_sla_hours),
                "sla_calendar_mode": str(step_sla_calendar or cur_step.get("sla_calendar_mode") or "WALL_CLOCK").strip().upper(),
                "remind_before_minutes": _safe_opt_int(step_remind_min),
                "notify_channels": _normalize_notify_channels(
                    cur_step.get("notify_channels") if step_notify_channels is None else step_notify_channels
                ),
                "escalation_action": eff_esc_action,
                "escalate_to_type": eff_esc_type if eff_esc_action == "ESCALATE_TO" else None,
                "escalate_to_refs": list(step_esc_refs or []) if eff_esc_action == "ESCALATE_TO" else [],
            },
        )
    return out


# ---------------------------------------------------------------------------
# Page Layout
# ---------------------------------------------------------------------------


def _build_step_inspector_panel(
    draft: dict[str, Any],
    selected_step_no: int | None,
    catalog: dict[str, Any],
    *,
    can_edit: bool,
) -> dmc.Paper:
    (
        title_txt,
        empty_style,
        form_style,
        step_name,
        approver_type,
        approver_opts,
        approver_refs,
        approval_mode,
        sendback_val,
        skip_logic,
        skip_rows_ui,
        quorum_wrap_style,
        quorum_val,
        allow_bulk_val,
        sla_hours_val,
        sla_cal_val,
        remind_min_val,
        notify_channels_val,
        esc_action_val,
        esc_target_style,
        esc_type_val,
        esc_refs_opts,
        esc_refs_val,
    ) = _step_inspector_props_for(draft, selected_step_no, catalog, can_edit=can_edit)

    return dmc.Paper(
        id="aw-step-inspector",
        withBorder=True,
        radius="md",
        p="sm",
        bg="var(--surface)",
        style={"position": "sticky", "top": 0, "minWidth": 0},
        children=[
            dmc.Group(
                gap=6,
                align="center",
                mb="xs",
                children=[
                    DashIconify(icon="lucide:settings-2", width=15),
                    dmc.Text(title_txt, id="aw-step-inspector-title", size="sm", fw=600),
                ],
            ),
            html.Div(
                id="aw-step-inspector-empty",
                style=empty_style,
                children=empty_state(
                    title="Chưa chọn cấp duyệt",
                    description="Bấm vào một thẻ cấp duyệt trên sơ đồ bên trái hoặc bấm nút thêm cấp để cấu hình người duyệt và điều kiện bỏ qua.",
                    icon="lucide:mouse-pointer-click",
                ),
            ),
            html.Div(
                id="aw-step-inspector-form",
                style=form_style,
                children=[
                    dmc.TextInput(
                        id="aw-step-name",
                        label="Tên cấp duyệt",
                        placeholder="Nhập tên cấp phê duyệt",
                        value=step_name,
                        size="xs",
                        disabled=not can_edit,
                    ),
                    dmc.Stack(
                        gap=4,
                        children=[
                            dmc.Text("Kiểu người duyệt", size="xs", fw=600),
                            dmc.SegmentedControl(
                                id="aw-step-approver-type",
                                data=APPROVER_TYPE_OPTIONS,
                                value=approver_type,
                                size="xs",
                                fullWidth=True,
                                disabled=not can_edit,
                            ),
                        ],
                    ),
                    dmc.MultiSelect(
                        id="aw-step-approver-refs",
                        label="Danh sách người duyệt",
                        placeholder="Chọn vai trò hoặc tài khoản người duyệt",
                        data=approver_opts,
                        value=approver_refs,
                        searchable=True,
                        clearable=True,
                        size="xs",
                        disabled=not can_edit,
                    ),
                    dmc.SimpleGrid(
                        cols=2,
                        spacing="xs",
                        children=[
                            dmc.Select(
                                id="aw-step-mode",
                                label="Quy tắc đồng thuận",
                                data=STEP_APPROVAL_MODE_OPTIONS,
                                value=approval_mode,
                                allowDeselect=False,
                                size="xs",
                                disabled=not can_edit,
                            ),
                            dmc.Select(
                                id="aw-step-sendback",
                                label="Đích khi Trả về sửa",
                                data=SEND_BACK_OPTIONS,
                                value=sendback_val,
                                allowDeselect=False,
                                size="xs",
                                disabled=not can_edit,
                            ),
                        ],
                    ),
                    html.Div(
                        id="aw-step-quorum-wrap",
                        style=quorum_wrap_style,
                        children=[
                            dmc.NumberInput(
                                id="aw-step-quorum",
                                label="Số người tối thiểu (Quorum)",
                                placeholder="Nhập số người duyệt tối thiểu",
                                value=quorum_val,
                                min=1,
                                max=50,
                                step=1,
                                size="xs",
                                disabled=not can_edit,
                            ),
                        ],
                    ),
                    _inline_switch(
                        dmc.Switch(
                            id="aw-step-allow-bulk",
                            label="Cho phép duyệt hàng loạt",
                            checked=allow_bulk_val,
                            size="xs",
                            disabled=not can_edit,
                        )
                    ),
                    dmc.Divider(my=2),
                    dmc.Group(
                        gap=4,
                        align="center",
                        children=[
                            DashIconify(icon="lucide:timer", width=14),
                            dmc.Text("SLA, thông báo và leo thang quá hạn", size="xs", fw=600),
                        ],
                    ),
                    dmc.SimpleGrid(
                        cols=2,
                        spacing="xs",
                        children=[
                            dmc.NumberInput(
                                id="aw-step-sla-hours",
                                label="Thời hạn SLA (giờ)",
                                placeholder="Không giới hạn",
                                value=sla_hours_val,
                                min=1,
                                max=720,
                                step=1,
                                size="xs",
                                disabled=not can_edit,
                            ),
                            dmc.Select(
                                id="aw-step-sla-calendar",
                                label="Chế độ lịch SLA",
                                data=SLA_CALENDAR_OPTIONS,
                                value=sla_cal_val,
                                allowDeselect=False,
                                size="xs",
                                disabled=not can_edit,
                            ),
                        ],
                    ),
                    dmc.SimpleGrid(
                        cols=2,
                        spacing="xs",
                        children=[
                            dmc.NumberInput(
                                id="aw-step-remind-min",
                                label="Nhắc trước hạn (phút)",
                                placeholder="Không nhắc trước",
                                value=remind_min_val,
                                min=5,
                                max=10080,
                                step=5,
                                size="xs",
                                disabled=not can_edit,
                            ),
                            dmc.MultiSelect(
                                id="aw-step-notify-channels",
                                label="Kênh thông báo",
                                placeholder="Chọn kênh thông báo",
                                data=NOTIFY_CHANNEL_OPTIONS,
                                value=notify_channels_val,
                                clearable=True,
                                size="xs",
                                disabled=not can_edit,
                            ),
                        ],
                    ),
                    dmc.Select(
                        id="aw-step-esc-action",
                        label="Hành động khi quá hạn",
                        data=ESCALATION_ACTION_OPTIONS,
                        value=esc_action_val,
                        allowDeselect=False,
                        size="xs",
                        disabled=not can_edit,
                    ),
                    html.Div(
                        id="aw-step-esc-target-wrap",
                        style=esc_target_style,
                        children=[
                            dmc.SimpleGrid(
                                cols=2,
                                spacing="xs",
                                children=[
                                    dmc.Select(
                                        id="aw-step-esc-type",
                                        label="Đối tượng leo thang",
                                        placeholder="Chọn kiểu đối tượng",
                                        data=ESCALATE_TO_TYPE_OPTIONS,
                                        value=esc_type_val,
                                        clearable=True,
                                        size="xs",
                                        disabled=not can_edit,
                                    ),
                                    dmc.MultiSelect(
                                        id="aw-step-esc-refs",
                                        label="Vai trò / Người nhận leo thang",
                                        placeholder="Chọn vai trò hoặc người nhận",
                                        data=esc_refs_opts,
                                        value=esc_refs_val,
                                        searchable=True,
                                        clearable=True,
                                        size="xs",
                                        disabled=not can_edit,
                                    ),
                                ],
                            ),
                        ],
                    ),
                    dmc.Divider(my=2),
                    dmc.Group(
                        justify="space-between",
                        align="center",
                        wrap="wrap",
                        gap=6,
                        children=[
                            dmc.Group(
                                gap=4,
                                align="center",
                                children=[
                                    DashIconify(icon="lucide:git-branch", width=14),
                                    dmc.Text("Điều kiện tự động bỏ qua cấp", size="xs", fw=600),
                                ],
                            ),
                            dmc.Group(
                                gap=6,
                                wrap="nowrap",
                                children=[
                                    dmc.Select(
                                        id="aw-skip-logic",
                                        data=COND_LOGIC_OPTIONS,
                                        value=skip_logic,
                                        allowDeselect=False,
                                        size="xs",
                                        w=175,
                                        disabled=not can_edit,
                                        **{"aria-label": "Logic điều kiện bỏ qua cấp"},
                                    ),
                                    dmc.Button(
                                        "Thêm điều kiện bỏ qua",
                                        id="aw-skip-add",
                                        size="xs",
                                        variant="light",
                                        color="primary",
                                        leftSection=DashIconify(icon="lucide:plus", width=13),
                                        disabled=not can_edit,
                                    ),
                                ],
                            ),
                        ],
                    ),
                    html.Div(id="aw-skip-rows", children=skip_rows_ui),
                ],
            ),
        ],
    )


def _build_dryrun_modal(catalog: dict[str, Any]) -> dmc.Modal:
    doc_type_options = [
        {"value": str(dt["value"]), "label": str(dt["label"])}
        for dt in (catalog.get("doc_types") or [])
    ]
    sample_doc_options = [
        {"value": str(d["id"]), "label": str(d["label"])}
        for d in (catalog.get("sample_docs") or [])
    ]
    default_doc_type = doc_type_options[0]["value"] if doc_type_options else "INVOICE"

    return dmc.Modal(
        id="aw-dryrun-modal",
        title="Mô phỏng thử quy trình phê duyệt",
        size="lg",
        centered=True,
        opened=False,
        children=dmc.Stack(
            id="aw-dryrun-content",
            gap="xs",
            children=[
                dmc.SegmentedControl(
                    id="aw-dryrun-mode",
                    data=DRYRUN_MODE_OPTIONS,
                    value="SAMPLE",
                    size="xs",
                    fullWidth=True,
                ),
                html.Div(
                    id="aw-dryrun-real-panel",
                    style={"display": "none"},
                    children=[
                        dmc.Select(
                            id="aw-dryrun-doc-id",
                            label="Chứng từ OCR thật",
                            placeholder="Chọn một chứng từ OCR đã nạp trong hệ thống",
                            data=sample_doc_options,
                            value=sample_doc_options[0]["value"] if sample_doc_options else None,
                            searchable=True,
                            clearable=True,
                            size="xs",
                        ),
                    ],
                ),
                html.Div(
                    id="aw-dryrun-sample-panel",
                    style={"display": "flex", "flexDirection": "column", "gap": "var(--space-8)"},
                    children=[
                        dmc.SimpleGrid(
                            cols=2,
                            spacing="xs",
                            children=[
                                dmc.Select(
                                    id="aw-dryrun-doc-type",
                                    label="Loại chứng từ",
                                    placeholder="Chọn loại chứng từ",
                                    data=doc_type_options,
                                    value=default_doc_type,
                                    searchable=True,
                                    clearable=True,
                                    size="xs",
                                ),
                                dmc.TextInput(
                                    id="aw-dryrun-amount",
                                    label="Tổng tiền",
                                    placeholder="Nhập giá trị số tiền",
                                    value="50000000",
                                    size="xs",
                                ),
                                dmc.TextInput(
                                    id="aw-dryrun-confidence",
                                    label="Độ tin cậy OCR",
                                    placeholder="Nhập độ tin cậy trong khoảng 0 đến 1",
                                    value="0.95",
                                    size="xs",
                                ),
                                _inline_switch(
                                    dmc.Switch(
                                        id="aw-dryrun-has-warning",
                                        label="Có cảnh báo hậu kiểm",
                                        checked=False,
                                        size="xs",
                                    )
                                ),
                            ],
                        ),
                        dmc.Textarea(
                            id="aw-dryrun-extra-json",
                            label="Trường bổ sung dạng JSON",
                            placeholder="Nhập đối tượng JSON chứa các trường bổ sung nếu cần",
                            minRows=2,
                            size="xs",
                            className="aflow-mono",
                        ),
                    ],
                ),
                dmc.TextInput(
                    id="aw-dryrun-submitter",
                    label="Người trình giả lập",
                    placeholder="Để trống để dùng tài khoản hiện tại",
                    size="xs",
                ),
                dmc.Group(
                    justify="space-between",
                    align="center",
                    children=[
                        dmc.Button(
                            "Xóa tô sáng mô phỏng",
                            id="aw-dryrun-clear",
                            variant="subtle",
                            color="gray",
                            size="xs",
                            leftSection=DashIconify(icon="lucide:eraser", width=14),
                        ),
                        button_primary(
                            "Chạy mô phỏng",
                            id="aw-dryrun-run",
                            icon="lucide:play",
                            size="xs",
                        ),
                    ],
                ),
                dmc.Divider(),
                dcc.Loading(
                    type="circle",
                    color="var(--primary)",
                    delay_show=250,
                    children=html.Div(
                        id="aw-dryrun-result",
                        children=render_dryrun_result_panel(None),
                    ),
                ),
            ],
        ),
    )


def _build_delete_modal() -> dmc.Modal:
    return dmc.Modal(
        id="aw-delete-modal",
        title="Xác nhận xóa quy trình phê duyệt",
        size="md",
        centered=True,
        opened=False,
        children=dmc.Stack(
            id="aw-delete-content",
            gap="sm",
            children=[
                html.Div(
                    id="aw-delete-message",
                    children=dmc.Text(
                        "Bạn có chắc chắn muốn xóa quy trình này. Quy trình đã có lịch sử phê duyệt sẽ không thể xóa.",
                        size="sm",
                    ),
                ),
                dmc.Group(
                    justify="flex-end",
                    gap="xs",
                    children=[
                        dmc.Button(
                            "Hủy",
                            id="aw-delete-cancel",
                            variant="subtle",
                            color="gray",
                            size="xs",
                        ),
                        button_danger(
                            "Xác nhận xóa",
                            id="aw-delete-confirm",
                            size="xs",
                        ),
                    ],
                ),
            ],
        ),
    )


def layout(entity: str | None = None, **_: Any) -> Any:
    """Layout chính của màn hình Quy trình phê duyệt (/approval-workflows)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            className="ds-gate-wrap",
            children=[
                dcc.Location(id="aw-gate-redirect", href=gate),
                alert_box("Bạn không có quyền truy cập trang Quy trình phê duyệt.", tone="crit"),
            ],
        )

    assert ctx is not None
    can_edit = _can_edit_policies(ctx)

    init_entity_param = str(entity or "").strip().upper()
    initial_entity_filter = init_entity_param if init_entity_param in ENTITY_TYPE_LABELS else "ALL"
    eff_query_entity = None if initial_entity_filter == "ALL" else initial_entity_filter

    list_res = list_policies(ctx, entity_type=eff_query_entity)
    items = list(list_res.data or []) if list_res.ok else []
    list_err = None if list_res.ok else _clean_msg(list_res.message or "Không thể tải danh sách quy trình.")

    initial_policy_id: int | None = int(items[0]["id"]) if items else None
    initial_draft = make_blank_policy_draft(eff_query_entity or "OCR_DOC")
    if initial_policy_id is not None:
        det_res = get_policy_detail(ctx, initial_policy_id)
        if det_res.ok and det_res.data:
            initial_draft = normalize_policy_to_draft(det_res.data)

    scope_codes = (initial_draft.get("scope_filter") or {}).get("doc_type_codes") or None
    cat_res = get_rule_builder_catalog(
        ctx,
        entity_type=str(initial_draft.get("entity_type") or "OCR_DOC"),
        doc_type_codes=scope_codes,
    )
    initial_catalog: dict[str, Any] = dict(cat_res.data) if (cat_res.ok and cat_res.data) else {
        "entity_type": "OCR_DOC",
        "doc_types": [],
        "templates": [],
        "source_channels": [],
        "fields": [],
        "field_labels": {},
        "roles": [],
        "users": [],
        "role_members_map": {},
        "sample_docs": [],
        "can_edit": can_edit,
    }

    init_steps = initial_draft.get("steps") or []
    initial_step_no: int | None = int(init_steps[0]["step_no"]) if init_steps else None
    init_editable = _is_policy_editable(initial_draft, can_edit=can_edit)

    (
        header_bar_ui,
        toggle_label,
        toggle_disabled,
        clone_disabled,
        delete_disabled,
        init_code,
        init_name,
        init_entity,
        init_priority,
        init_trigger,
        init_doc_types,
        init_channels,
        init_desc,
        init_cond_logic,
        init_cond_rows_ui,
        init_mc,
        init_req_comment,
        init_emit_webhook,
        init_auto_push,
        init_is_active,
    ) = _policy_form_props_for(initial_draft, initial_catalog, can_edit=can_edit)

    canvas_ui, lint_bar_ui = render_canvas_with_live_lint(
        initial_draft,
        selected_step_no=initial_step_no,
        simulation=None,
        catalog=initial_catalog,
        can_edit=init_editable,
    )

    doc_type_options = [
        {"value": str(dt["value"]), "label": str(dt["label"])}
        for dt in (initial_catalog.get("doc_types") or [])
    ]
    channel_options = [
        {"value": str(ch["value"]), "label": str(ch["label"])}
        for ch in (initial_catalog.get("source_channels") or [])
    ]

    init_delegations, _del_err = load_delegations_action(ctx)
    del_user_options = build_delegation_user_options(initial_catalog)
    del_policy_options = build_delegation_policy_options(items)

    header_actions: list[Any] = [
        dmc.Button(
            "Ủy quyền vắng mặt",
            id="aw-btn-open-delegation",
            variant="default",
            size="xs",
            leftSection=DashIconify(icon="lucide:arrow-left-right", width=14),
        ),
        button_subtle(
            "Làm mới",
            id="aw-btn-refresh",
            icon="lucide:refresh-cw",
            size="xs",
        ),
        button_primary(
            "Tạo quy trình",
            id="aw-btn-new",
            icon="lucide:plus",
            size="xs",
            disabled=not can_edit,
            style={} if can_edit else {"display": "none"},
        ),
    ]

    children: list[Any] = [
        dcc.Location(id="aw-url", refresh=False),
        dcc.Store(id="aw-catalog-store", data=initial_catalog),
        dcc.Store(id="aw-list-store", data=items),
        dcc.Store(id="aw-selected-policy-store", data=initial_policy_id),
        dcc.Store(id="aw-draft-store", data=initial_draft),
        dcc.Store(id="aw-selected-step-store", data=initial_step_no),
        dcc.Store(id="aw-sim-store", data=None),
        dcc.Store(id="aw-refresh-seq", data=0),
        dmc.NotificationContainer(id="aw-toast-slot", position="top-right", **{"aria-live": "polite"}),
        page_header(
            title=dmc.Title("Quy trình phê duyệt", order=4, size=18, fw=600, style={"lineHeight": 1.3, "whiteSpace": "nowrap"}),
            subtitle="Thiết lập chuỗi cấp phê duyệt động, điều kiện bỏ qua cấp, kiểm soát Maker-Checker và mô phỏng thử",
            actions=header_actions,
            mb=0,
        ),
    ]

    if not can_edit:
        children.append(
            alert_box(
                message="Chế độ chỉ xem — bạn có thể kiểm tra sơ đồ và chạy Mô phỏng thử. Liên hệ ADMIN để chỉnh sửa quy trình.",
                tone="info",
                id="aw-readonly-banner",
                p="xs",
                style={"flexShrink": 0},
            )
        )

    children.extend(
        [
            html.Div(
                className="ds-workspace",
                children=[
                    # Cột trái: Master list (~320px)
                    html.Div(
                        className="ds-master-pane",
                        children=[
                            html.Div(
                                className="ds-master-toolbar",
                                children=dmc.Stack(
                                    gap=6,
                                    children=[
                                        dmc.TextInput(
                                            id="aw-search",
                                            placeholder="Tìm mã hoặc tên quy trình...",
                                            leftSection=DashIconify(icon="lucide:search", width=14),
                                            size="xs",
                                            **{"aria-label": "Tìm kiếm quy trình phê duyệt"},
                                        ),
                                        dmc.SimpleGrid(
                                            cols=2,
                                            spacing=6,
                                            children=[
                                                dmc.Select(
                                                    id="aw-filter-entity",
                                                    data=ENTITY_FILTER_OPTIONS,
                                                    value=initial_entity_filter,
                                                    allowDeselect=False,
                                                    size="xs",
                                                    **{"aria-label": "Lọc phân hệ"},
                                                ),
                                                dmc.Select(
                                                    id="aw-filter-status",
                                                    data=STATUS_FILTER_OPTIONS,
                                                    value="ALL",
                                                    allowDeselect=False,
                                                    size="xs",
                                                    **{"aria-label": "Lọc trạng thái"},
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ),
                            html.Div(
                                className="ds-master-scroll",
                                children=dcc.Loading(
                                    type="circle",
                                    color="var(--primary)",
                                    delay_show=250,
                                    children=html.Div(
                                        id="aw-policy-list",
                                        style={
                                            "display": "flex",
                                            "flexDirection": "column",
                                            "gap": "var(--space-6)",
                                        },
                                        children=render_policy_master_list(
                                            items,
                                            selected_id=initial_policy_id,
                                            error=list_err,
                                            has_filter=(initial_entity_filter != "ALL"),
                                        ),
                                    ),
                                ),
                            ),
                        ],
                    ),
                    # Cột phải: Detail cuộn độc lập
                    html.Div(
                        className="ds-detail-pane",
                        children=[
                            # Thanh công cụ quy trình
                            html.Div(
                                className="ds-detail-header",
                                children=dmc.Group(
                                    justify="space-between",
                                    align="center",
                                    wrap="wrap",
                                    gap="xs",
                                    children=[
                                        html.Div(id="aw-detail-header-bar", children=header_bar_ui),
                                        dmc.Group(
                                            gap=6,
                                            wrap="wrap",
                                            children=[
                                                dmc.Button(
                                                    "Mô phỏng thử",
                                                    id="aw-btn-open-dryrun",
                                                    size="xs",
                                                    variant="light",
                                                    color="info",
                                                    leftSection=DashIconify(icon="lucide:play", width=13),
                                                ),
                                                button_subtle(
                                                    "Nhân bản",
                                                    id="aw-btn-clone",
                                                    icon="lucide:copy",
                                                    size="xs",
                                                    disabled=clone_disabled,
                                                ),
                                                button_subtle(
                                                    toggle_label,
                                                    id="aw-btn-toggle-active",
                                                    icon="lucide:power",
                                                    size="xs",
                                                    disabled=toggle_disabled,
                                                ),
                                                button_subtle(
                                                    "Xóa",
                                                    id="aw-btn-delete-open",
                                                    icon="lucide:trash-2",
                                                    color="crit",
                                                    size="xs",
                                                    disabled=delete_disabled,
                                                ),
                                                button_primary(
                                                    "Lưu quy trình",
                                                    id="aw-btn-save",
                                                    icon="lucide:save",
                                                    size="xs",
                                                    disabled=not init_editable,
                                                ),
                                            ],
                                        ),
                                    ],
                                ),
                            ),
                            # Nội dung chi tiết cuộn độc lập
                            html.Div(
                                className="ig-detail-scroll",
                                children=[
                                    html.Div(id="aw-feedback", **{"aria-live": "polite"}),  # type: ignore[arg-type]
                                    html.Div(
                                        id="aw-active-lock-banner",
                                        children=_render_active_lock_banner(initial_draft, can_edit=can_edit),
                                    ),
                                    # Khối 1 — Phạm vi & Điều kiện kích hoạt động
                                    html.Div(
                                        className="ig-section-box",
                                        children=dmc.Stack(
                                            gap="xs",
                                            children=[
                                                dmc.Group(
                                                    gap=6,
                                                    align="center",
                                                    children=[
                                                        DashIconify(icon="lucide:sliders-horizontal", width=15),
                                                        dmc.Text(
                                                            "1. Phạm vi và điều kiện kích hoạt động",
                                                            size="sm",
                                                            fw=600,
                                                        ),
                                                    ],
                                                ),
                                                dmc.SimpleGrid(
                                                    cols=4,
                                                    spacing="xs",
                                                    children=[
                                                        dmc.TextInput(
                                                            id="aw-input-code",
                                                            label="Mã quy trình",
                                                            placeholder="Nhập mã quy trình (chữ hoa, số, gạch dưới)",
                                                            value=init_code,
                                                            size="xs",
                                                            className="aflow-mono",
                                                            disabled=not init_editable,
                                                        ),
                                                        dmc.TextInput(
                                                            id="aw-input-name",
                                                            label="Tên quy trình",
                                                            placeholder="Nhập tên quy trình phê duyệt",
                                                            value=init_name,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                        dmc.Select(
                                                            id="aw-input-entity",
                                                            label="Phân hệ áp dụng",
                                                            data=ENTITY_SELECT_OPTIONS,
                                                            value=init_entity,
                                                            allowDeselect=False,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                        dmc.NumberInput(
                                                            id="aw-input-priority",
                                                            label="Độ ưu tiên",
                                                            placeholder="Số nhỏ ưu tiên trước",
                                                            value=init_priority,
                                                            min=1,
                                                            max=9999,
                                                            step=1,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                    ],
                                                ),
                                                dmc.SimpleGrid(
                                                    cols=4,
                                                    spacing="xs",
                                                    children=[
                                                        dmc.Select(
                                                            id="aw-input-trigger",
                                                            label="Chế độ trình duyệt",
                                                            data=TRIGGER_MODE_OPTIONS,
                                                            value=init_trigger,
                                                            allowDeselect=False,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                        dmc.MultiSelect(
                                                            id="aw-input-doc-types",
                                                            label="Loại chứng từ",
                                                            placeholder="Để trống áp dụng mọi loại",
                                                            data=doc_type_options,
                                                            value=init_doc_types,
                                                            searchable=True,
                                                            clearable=True,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                        dmc.MultiSelect(
                                                            id="aw-input-channels",
                                                            label="Kênh tiếp nhận",
                                                            placeholder="Để trống áp dụng mọi kênh",
                                                            data=channel_options,
                                                            value=init_channels,
                                                            clearable=True,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                        dmc.TextInput(
                                                            id="aw-input-desc",
                                                            label="Mô tả ngắn",
                                                            placeholder="Ghi chú phạm vi và mục đích quy trình",
                                                            value=init_desc,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                    ],
                                                ),
                                                dmc.Divider(my=2),
                                                dmc.Group(
                                                    justify="space-between",
                                                    align="center",
                                                    wrap="wrap",
                                                    gap="xs",
                                                    children=[
                                                        dmc.Group(
                                                            gap=6,
                                                            align="center",
                                                            children=[
                                                                DashIconify(icon="lucide:filter", width=14),
                                                                dmc.Text("Điều kiện kích hoạt động", size="xs", fw=600),
                                                            ],
                                                        ),
                                                        dmc.Group(
                                                            gap=6,
                                                            wrap="nowrap",
                                                            children=[
                                                                dmc.Select(
                                                                    id="aw-cond-logic",
                                                                    data=COND_LOGIC_OPTIONS,
                                                                    value=init_cond_logic,
                                                                    allowDeselect=False,
                                                                    size="xs",
                                                                    w=210,
                                                                    disabled=not init_editable,
                                                                    **{"aria-label": "Logic điều kiện kích hoạt"},
                                                                ),
                                                                dmc.Button(
                                                                    "Thêm điều kiện",
                                                                    id="aw-cond-add",
                                                                    size="xs",
                                                                    variant="light",
                                                                    color="primary",
                                                                    leftSection=DashIconify(icon="lucide:plus", width=13),
                                                                    disabled=not init_editable,
                                                                ),
                                                            ],
                                                        ),
                                                    ],
                                                ),
                                                html.Div(id="aw-cond-rows", children=init_cond_rows_ui),
                                            ],
                                        ),
                                    ),
                                    # Khối 2 — Sơ đồ luồng trực quan & Step Inspector (55% / 45%)
                                    html.Div(
                                        className="ig-section-box",
                                        children=dmc.Stack(
                                            gap="xs",
                                            children=[
                                                dmc.Group(
                                                    justify="space-between",
                                                    align="center",
                                                    wrap="wrap",
                                                    gap="xs",
                                                    children=[
                                                        dmc.Group(
                                                            gap=6,
                                                            align="center",
                                                            children=[
                                                                DashIconify(icon="lucide:git-pull-request-arrow", width=15),
                                                                dmc.Text(
                                                                    "2. Sơ đồ luồng trực quan và chi tiết cấp duyệt",
                                                                    size="sm",
                                                                    fw=600,
                                                                ),
                                                            ],
                                                        ),
                                                        html.Div(id="aw-lint-summary-bar", children=lint_bar_ui),
                                                    ],
                                                ),
                                                html.Div(
                                                    style={
                                                        "display": "grid",
                                                        "gridTemplateColumns": "minmax(0, 55%) minmax(0, 45%)",
                                                        "gap": "var(--space-12)",
                                                        "alignItems": "start",
                                                    },
                                                    children=[
                                                        dmc.Paper(
                                                            withBorder=True,
                                                            radius="md",
                                                            p="sm",
                                                            bg="var(--surface)",
                                                            style={"minWidth": 0},
                                                            children=html.Div(
                                                                id="aw-flow-canvas",
                                                                children=canvas_ui,
                                                            ),
                                                        ),
                                                        _build_step_inspector_panel(
                                                            initial_draft,
                                                            initial_step_no,
                                                            initial_catalog,
                                                            can_edit=init_editable,
                                                        ),
                                                    ],
                                                ),
                                            ],
                                        ),
                                    ),
                                    # Khối 3 — Kiểm soát Maker–Checker & Hậu xử lý
                                    html.Div(
                                        className="ig-section-box",
                                        children=dmc.Stack(
                                            gap="xs",
                                            children=[
                                                dmc.Group(
                                                    gap=6,
                                                    align="center",
                                                    children=[
                                                        DashIconify(icon="lucide:shield-check", width=15),
                                                        dmc.Text(
                                                            "3. Kiểm soát Maker-Checker và hậu xử lý",
                                                            size="sm",
                                                            fw=600,
                                                        ),
                                                    ],
                                                ),
                                                dmc.SimpleGrid(
                                                    cols=3,
                                                    spacing="xs",
                                                    children=[
                                                        dmc.Select(
                                                            id="aw-input-mc",
                                                            label="Chế độ Maker-Checker",
                                                            data=MAKER_CHECKER_OPTIONS,
                                                            value=init_mc,
                                                            allowDeselect=False,
                                                            size="xs",
                                                            disabled=not init_editable,
                                                        ),
                                                        _inline_switch(
                                                            dmc.Switch(
                                                                id="aw-input-req-comment",
                                                                label="Bắt buộc ghi chú khi duyệt có cảnh báo",
                                                                checked=init_req_comment,
                                                                size="xs",
                                                                disabled=not init_editable,
                                                            )
                                                        ),
                                                        _inline_switch(
                                                            dmc.Switch(
                                                                id="aw-input-is-active",
                                                                label="Kích hoạt quy trình",
                                                                checked=init_is_active,
                                                                size="xs",
                                                                disabled=not init_editable,
                                                            )
                                                        ),
                                                    ],
                                                ),
                                                dmc.SimpleGrid(
                                                    cols=2,
                                                    spacing="xs",
                                                    children=[
                                                        _inline_switch(
                                                            dmc.Switch(
                                                                id="aw-input-emit-webhook",
                                                                label="Phát Outbound Webhook OCR_DOC_APPROVED",
                                                                checked=init_emit_webhook,
                                                                size="xs",
                                                                disabled=not init_editable,
                                                            )
                                                        ),
                                                        _inline_switch(
                                                            dmc.Switch(
                                                                id="aw-input-auto-push",
                                                                label="Tự đẩy sang Kho dữ liệu đích",
                                                                checked=init_auto_push,
                                                                size="xs",
                                                                disabled=not init_editable,
                                                            )
                                                        ),
                                                    ],
                                                ),
                                            ],
                                        ),
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
            _build_dryrun_modal(initial_catalog),
            _build_delete_modal(),
            render_delegation_drawer(
                "aw",
                is_admin=can_edit,
                user_options=del_user_options,
                policy_options=del_policy_options,
                initial_items=init_delegations,
                current_user_id=ctx.user_id,
            ),
        ]
    )

    return html.Div(id="aw-page-root", className="ds-page-root", children=children)


# ---------------------------------------------------------------------------
# Dash Callbacks
# ---------------------------------------------------------------------------


@callback(
    Output("aw-filter-entity", "value"),
    Input("aw-url", "search"),
    prevent_initial_call=True,
)
def cb_sync_entity_from_url(search: str | None) -> Any:
    parsed = parse_entity_query_param(search)
    return parsed if parsed is not None else no_update


@callback(
    Output("aw-policy-list", "children"),
    Output("aw-list-store", "data"),
    Input("aw-search", "value"),
    Input("aw-filter-entity", "value"),
    Input("aw-filter-status", "value"),
    Input("aw-btn-refresh", "n_clicks"),
    Input("aw-refresh-seq", "data"),
    Input({"type": "aw-retry-list", "idx": ALL}, "n_clicks"),
    Input("aw-selected-policy-store", "data"),
    State("aw-list-store", "data"),
    prevent_initial_call=True,
)
def cb_load_policy_list(
    search: str | None,
    entity_filter: str | None,
    status_filter: str | None,
    _refresh_clicks: int | None,
    _refresh_seq: int | None,
    _retry_clicks: list[int | None] | None,
    selected_policy_id: int | None,
    prev_items: list[dict[str, Any]] | None,
) -> tuple[Any, Any]:
    ctx = get_current_ctx()
    has_filter = bool(
        (search and str(search).strip())
        or (entity_filter and entity_filter != "ALL")
        or (status_filter and status_filter != "ALL")
    )

    # Nếu chỉ đổi selected_policy_id thì highlight lại danh sách hiện có mà không gọi DB thừa
    if dash_ctx.triggered_id == "aw-selected-policy-store" and isinstance(prev_items, list):
        return (
            render_policy_master_list(
                prev_items,
                selected_id=selected_policy_id,
                has_filter=has_filter,
            ),
            no_update,
        )

    items, err = load_policies_action(
        ctx,
        entity_type=entity_filter,
        status_filter=status_filter,
        search=search,
    )
    if err is not None:
        return (
            render_policy_master_list(
                prev_items or [],
                selected_id=selected_policy_id,
                error=err,
                has_filter=has_filter,
            ),
            no_update,
        )
    safe_items = items or []
    return (
        render_policy_master_list(
            safe_items,
            selected_id=selected_policy_id,
            has_filter=has_filter,
        ),
        safe_items,
    )


@callback(
    Output("aw-catalog-store", "data"),
    Output("aw-cond-rows", "children", allow_duplicate=True),
    Output("aw-skip-rows", "children", allow_duplicate=True),
    Input("aw-input-entity", "value"),
    Input("aw-input-doc-types", "value"),
    State("aw-draft-store", "data"),
    State("aw-selected-step-store", "data"),
    prevent_initial_call=True,
)
def cb_refresh_rule_catalog(
    entity_type: str | None,
    doc_type_codes: list[str] | None,
    draft: dict[str, Any] | None,
    selected_step_no: int | None,
) -> tuple[Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_update
    res = get_rule_builder_catalog(
        ctx,
        entity_type=str(entity_type or "OCR_DOC"),
        doc_type_codes=list(doc_type_codes) if doc_type_codes else None,
    )
    if not res.ok or not res.data:
        return no_update, no_update, no_update

    catalog = dict(res.data)
    can_edit = _can_edit_policies(ctx)
    catalog["can_edit"] = can_edit
    d = draft or make_blank_policy_draft()
    eff_can_edit = _is_policy_editable(d, can_edit=can_edit)
    step = find_step_in_draft(d, selected_step_no)
    return (
        catalog,
        render_condition_rows("aw-cond", d.get("condition_rules"), catalog, can_edit=eff_can_edit),
        render_condition_rows(
            "aw-skip",
            step.get("skip_condition") if step else None,
            catalog,
            can_edit=eff_can_edit,
        ),
    )


@callback(
    Output("aw-active-lock-banner", "children"),
    Output("aw-btn-save", "disabled"),
    Output("aw-input-code", "disabled"),
    Output("aw-input-name", "disabled"),
    Output("aw-input-entity", "disabled"),
    Output("aw-input-priority", "disabled"),
    Output("aw-input-trigger", "disabled"),
    Output("aw-input-doc-types", "disabled"),
    Output("aw-input-channels", "disabled"),
    Output("aw-input-desc", "disabled"),
    Output("aw-cond-logic", "disabled"),
    Output("aw-cond-add", "disabled"),
    Output("aw-step-name", "disabled"),
    Output("aw-step-approver-type", "disabled"),
    Output("aw-step-approver-refs", "disabled"),
    Output("aw-step-mode", "disabled"),
    Output("aw-step-sendback", "disabled"),
    Output("aw-step-quorum", "disabled"),
    Output("aw-step-allow-bulk", "disabled"),
    Output("aw-step-sla-hours", "disabled"),
    Output("aw-step-sla-calendar", "disabled"),
    Output("aw-step-remind-min", "disabled"),
    Output("aw-step-notify-channels", "disabled"),
    Output("aw-step-esc-action", "disabled"),
    Output("aw-step-esc-type", "disabled"),
    Output("aw-step-esc-refs", "disabled"),
    Output("aw-skip-logic", "disabled"),
    Output("aw-skip-add", "disabled"),
    Output("aw-input-mc", "disabled"),
    Output("aw-input-req-comment", "disabled"),
    Output("aw-input-is-active", "disabled"),
    Output("aw-input-emit-webhook", "disabled"),
    Output("aw-input-auto-push", "disabled"),
    Input("aw-draft-store", "data"),
    State("aw-catalog-store", "data"),
    State("aw-btn-save", "disabled"),
    prevent_initial_call=True,
)
def cb_sync_active_lock_controls(
    draft: dict[str, Any] | None,
    catalog: dict[str, Any] | None,
    prev_locked: bool | None = None,
) -> tuple[Any, ...]:
    can_edit = bool((catalog or {}).get("can_edit", False))
    eff_can_edit = _is_policy_editable(draft, can_edit=can_edit)
    locked = not eff_can_edit
    if prev_locked is not None and bool(prev_locked) == locked:
        return (no_update,) * (_LOCK_CONTROL_COUNT + 1)
    return (
        _render_active_lock_banner(draft, can_edit=can_edit),
        *((locked,) * _LOCK_CONTROL_COUNT),
    )


@callback(
    Output("aw-flow-canvas", "children"),
    Output("aw-lint-summary-bar", "children"),
    Input("aw-draft-store", "data"),
    Input("aw-selected-step-store", "data"),
    Input("aw-sim-store", "data"),
    Input("aw-catalog-store", "data"),
    prevent_initial_call=True,
)
def cb_render_flow_canvas(
    draft: dict[str, Any] | None,
    selected_step_no: int | None,
    simulation: dict[str, Any] | None,
    catalog: dict[str, Any] | None,
) -> tuple[Any, Any]:
    can_edit = bool((catalog or {}).get("can_edit", False))
    eff_can_edit = _is_policy_editable(draft, can_edit=can_edit)
    return render_canvas_with_live_lint(
        draft,
        selected_step_no=selected_step_no,
        simulation=simulation,
        catalog=catalog,
        can_edit=eff_can_edit,
    )


@callback(
    Output("aw-draft-store", "data", allow_duplicate=True),
    Output("aw-detail-header-bar", "children", allow_duplicate=True),
    Input("aw-input-code", "value"),
    Input("aw-input-name", "value"),
    Input("aw-input-entity", "value"),
    Input("aw-input-priority", "value"),
    Input("aw-input-trigger", "value"),
    Input("aw-input-doc-types", "value"),
    Input("aw-input-channels", "value"),
    Input("aw-input-desc", "value"),
    Input("aw-input-mc", "value"),
    Input("aw-input-req-comment", "checked"),
    Input("aw-input-emit-webhook", "checked"),
    Input("aw-input-auto-push", "checked"),
    Input("aw-input-is-active", "checked"),
    State("aw-draft-store", "data"),
    prevent_initial_call=True,
)
def cb_sync_policy_fields_to_draft(
    code: str | None,
    name: str | None,
    entity_type: str | None,
    priority: int | float | str | None,
    trigger_mode: str | None,
    doc_types: list[str] | None,
    channels: list[str] | None,
    description: str | None,
    mc_mode: str | None,
    req_comment: bool | None,
    emit_webhook: bool | None,
    auto_push: bool | None,
    is_active: bool | None,
    draft: dict[str, Any] | None,
) -> tuple[Any, Any]:
    base = copy.deepcopy(draft or make_blank_policy_draft())
    if not _is_policy_editable(base, can_edit=True):
        return no_update, no_update
    updated = copy.deepcopy(base)
    updated["code"] = str(code or "").strip().upper()
    updated["name"] = str(name or "").strip()
    updated["entity_type"] = str(entity_type or base.get("entity_type") or "OCR_DOC").strip().upper()
    try:
        updated["priority"] = int(priority) if priority not in (None, "") else 100
    except (TypeError, ValueError):
        updated["priority"] = 100
    updated["trigger_mode"] = str(trigger_mode or "MANUAL_SUBMIT").strip().upper()
    updated["scope_filter"] = {
        "doc_type_codes": [str(x).strip().upper() for x in (doc_types or []) if str(x).strip()],
        "source_channels": [str(x).strip().upper() for x in (channels or []) if str(x).strip()],
    }
    updated["description"] = str(description or "")
    updated["maker_checker_mode"] = str(mc_mode or "NO_SELF_APPROVE").strip().upper()
    updated["require_comment_on_override"] = bool(req_comment)
    updated["post_action"] = {
        "emit_webhook": bool(emit_webhook),
        "auto_push_dataset": bool(auto_push),
    }
    updated["is_active"] = bool(is_active)

    if updated == base:
        return no_update, no_update
    return updated, render_detail_header_bar(updated)


@callback(
    Output("aw-draft-store", "data", allow_duplicate=True),
    Output("aw-cond-rows", "children", allow_duplicate=True),
    Input("aw-cond-add", "n_clicks"),
    Input({"type": "aw-cond-del", "idx": ALL}, "n_clicks"),
    Input("aw-cond-logic", "value"),
    Input({"type": "aw-cond-field", "idx": ALL}, "value"),
    Input({"type": "aw-cond-op", "idx": ALL}, "value"),
    Input({"type": "aw-cond-val", "idx": ALL}, "value"),
    State("aw-draft-store", "data"),
    State("aw-catalog-store", "data"),
    prevent_initial_call=True,
)
def cb_policy_condition_builder(
    add_clicks: int | None,
    del_clicks: list[int | None] | None,
    cond_logic: str | None,
    fields: list[Any] | None,
    ops: list[Any] | None,
    vals: list[Any] | None,
    draft: dict[str, Any] | None,
    catalog: dict[str, Any] | None,
) -> tuple[Any, Any]:
    trig = dash_ctx.triggered_id
    if trig is None:
        return no_update, no_update

    base = copy.deepcopy(draft or make_blank_policy_draft())
    can_edit = _is_policy_editable(base, can_edit=bool((catalog or {}).get("can_edit", False)))
    if not can_edit:
        return no_update, no_update
    eff_logic = "ANY" if str(cond_logic or "ALL").upper() == "ANY" else "ALL"

    if trig == "aw-cond-add":
        if not add_clicks or not can_edit:
            return no_update, no_update
        cur_group = build_condition_group_from_rows(eff_logic, fields, ops, vals)
        rules = list((cur_group or {}).get("rules") or [])
        cat_fields = (catalog or {}).get("fields") or []
        default_field = str(cat_fields[0]["key"]) if cat_fields else "doc_type_code"
        rules.append({"field": default_field, "op": "EQ", "value": ""})
        base["condition_rules"] = {"logic": eff_logic, "rules": rules}
        return base, render_condition_rows("aw-cond", base["condition_rules"], catalog, can_edit=can_edit)

    if isinstance(trig, dict) and trig.get("type") == "aw-cond-del":
        if not can_edit or not any(c for c in (del_clicks or []) if c):
            return no_update, no_update
        del_idx = int(trig.get("idx", -1))
        cur_group = build_condition_group_from_rows(eff_logic, fields, ops, vals)
        rules = list((cur_group or {}).get("rules") or [])
        if 0 <= del_idx < len(rules):
            rules.pop(del_idx)
        base["condition_rules"] = {"logic": eff_logic, "rules": rules} if rules else None
        return base, render_condition_rows("aw-cond", base["condition_rules"], catalog, can_edit=can_edit)

    prev_cond = _normalize_condition_group(base.get("condition_rules"))
    new_cond = build_condition_group_from_rows(eff_logic, fields, ops, vals)
    if new_cond == prev_cond:
        return no_update, no_update

    base["condition_rules"] = new_cond
    # Chỉ render lại dòng khi toán tử thực sự đổi giữa nhóm 1 ngôi và 2 ngôi để bật/tắt ô giá trị
    need_rerender = (
        isinstance(trig, dict)
        and trig.get("type") == "aw-cond-op"
        and _operator_arity_changed(prev_cond, new_cond)
    )
    return (
        base,
        render_condition_rows("aw-cond", new_cond, catalog, can_edit=can_edit) if need_rerender else no_update,
    )


@callback(
    Output("aw-draft-store", "data", allow_duplicate=True),
    Output("aw-selected-step-store", "data", allow_duplicate=True),
    Output("aw-step-inspector-title", "children", allow_duplicate=True),
    Output("aw-step-inspector-empty", "style", allow_duplicate=True),
    Output("aw-step-inspector-form", "style", allow_duplicate=True),
    Output("aw-step-name", "value", allow_duplicate=True),
    Output("aw-step-approver-type", "value", allow_duplicate=True),
    Output("aw-step-approver-refs", "data", allow_duplicate=True),
    Output("aw-step-approver-refs", "value", allow_duplicate=True),
    Output("aw-step-mode", "value", allow_duplicate=True),
    Output("aw-step-sendback", "value", allow_duplicate=True),
    Output("aw-skip-logic", "value", allow_duplicate=True),
    Output("aw-skip-rows", "children", allow_duplicate=True),
    Output("aw-step-quorum-wrap", "style", allow_duplicate=True),
    Output("aw-step-quorum", "value", allow_duplicate=True),
    Output("aw-step-allow-bulk", "checked", allow_duplicate=True),
    Output("aw-step-sla-hours", "value", allow_duplicate=True),
    Output("aw-step-sla-calendar", "value", allow_duplicate=True),
    Output("aw-step-remind-min", "value", allow_duplicate=True),
    Output("aw-step-notify-channels", "value", allow_duplicate=True),
    Output("aw-step-esc-action", "value", allow_duplicate=True),
    Output("aw-step-esc-target-wrap", "style", allow_duplicate=True),
    Output("aw-step-esc-type", "value", allow_duplicate=True),
    Output("aw-step-esc-refs", "data", allow_duplicate=True),
    Output("aw-step-esc-refs", "value", allow_duplicate=True),
    Input({"type": "aw-flow-insert", "after_step": ALL}, "n_clicks"),
    Input({"type": "aw-flow-select", "step_no": ALL}, "n_clicks"),
    Input({"type": "aw-flow-move-up", "step_no": ALL}, "n_clicks"),
    Input({"type": "aw-flow-move-down", "step_no": ALL}, "n_clicks"),
    Input({"type": "aw-flow-delete", "step_no": ALL}, "n_clicks"),
    State("aw-draft-store", "data"),
    State("aw-selected-step-store", "data"),
    State("aw-catalog-store", "data"),
    prevent_initial_call=True,
)
def cb_canvas_step_actions(
    insert_clicks: list[int | None] | None,
    select_clicks: list[int | None] | None,
    up_clicks: list[int | None] | None,
    down_clicks: list[int | None] | None,
    delete_clicks: list[int | None] | None,
    draft: dict[str, Any] | None,
    selected_step_no: int | None,
    catalog: dict[str, Any] | None,
) -> tuple[Any, ...]:
    trig = dash_ctx.triggered_id
    if not isinstance(trig, dict):
        return (no_update,) * _CANVAS_ACTION_OUT_COUNT

    # Bảo vệ khi component pattern-matching mới được render với n_clicks = None/0
    trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
    if not trig_val:
        return (no_update,) * _CANVAS_ACTION_OUT_COUNT

    _ = (insert_clicks, select_clicks, up_clicks, down_clicks, delete_clicks)
    cur_draft = copy.deepcopy(draft or make_blank_policy_draft())
    can_edit = _is_policy_editable(cur_draft, can_edit=bool((catalog or {}).get("can_edit", False)))
    t_type = str(trig.get("type") or "")

    new_draft: Any = cur_draft
    new_sel: int | None = selected_step_no

    if t_type == "aw-flow-select":
        target_step = int(trig["step_no"])
        if selected_step_no is not None and target_step == int(selected_step_no):
            return (no_update,) * _CANVAS_ACTION_OUT_COUNT
        new_sel = target_step
        new_draft = no_update
    elif t_type == "aw-flow-insert":
        if not can_edit:
            return (no_update,) * _CANVAS_ACTION_OUT_COUNT
        new_draft, new_sel = insert_step_in_draft(cur_draft, int(trig["after_step"]))
    elif t_type == "aw-flow-move-up":
        if not can_edit:
            return (no_update,) * _CANVAS_ACTION_OUT_COUNT
        new_draft, new_sel = move_step_in_draft(cur_draft, int(trig["step_no"]), "up")
    elif t_type == "aw-flow-move-down":
        if not can_edit:
            return (no_update,) * _CANVAS_ACTION_OUT_COUNT
        new_draft, new_sel = move_step_in_draft(cur_draft, int(trig["step_no"]), "down")
    elif t_type == "aw-flow-delete":
        if not can_edit:
            return (no_update,) * _CANVAS_ACTION_OUT_COUNT
        new_draft, new_sel = delete_step_in_draft(cur_draft, int(trig["step_no"]))
    else:
        return (no_update,) * _CANVAS_ACTION_OUT_COUNT

    eff_draft = cur_draft if new_draft is no_update else new_draft
    insp_props = _step_inspector_props_for(eff_draft, new_sel, catalog, can_edit=can_edit)
    if (
        t_type in ("aw-flow-move-up", "aw-flow-move-down")
        and selected_step_no is not None
        and int(trig["step_no"]) == int(selected_step_no)
    ):
        # Đang di chuyển chính cấp đang mở ở Inspector -> chỉ đổi tiêu đề cấp, không re-mount các input thừa
        return (new_draft, new_sel, insp_props[0], *((no_update,) * (_STEP_INSPECTOR_PROP_COUNT - 1)))
    return (new_draft, new_sel, *insp_props)


@callback(
    Output("aw-draft-store", "data", allow_duplicate=True),
    Output("aw-step-inspector-title", "children", allow_duplicate=True),
    Output("aw-step-approver-refs", "data", allow_duplicate=True),
    Output("aw-step-approver-refs", "value", allow_duplicate=True),
    Output("aw-skip-rows", "children", allow_duplicate=True),
    Output("aw-step-quorum-wrap", "style", allow_duplicate=True),
    Output("aw-step-esc-target-wrap", "style", allow_duplicate=True),
    Output("aw-step-esc-type", "value", allow_duplicate=True),
    Output("aw-step-esc-refs", "data", allow_duplicate=True),
    Output("aw-step-esc-refs", "value", allow_duplicate=True),
    Input("aw-step-name", "value"),
    Input("aw-step-approver-type", "value"),
    Input("aw-step-approver-refs", "value"),
    Input("aw-step-mode", "value"),
    Input("aw-step-sendback", "value"),
    Input("aw-step-quorum", "value"),
    Input("aw-step-allow-bulk", "checked"),
    Input("aw-step-sla-hours", "value"),
    Input("aw-step-sla-calendar", "value"),
    Input("aw-step-remind-min", "value"),
    Input("aw-step-notify-channels", "value"),
    Input("aw-step-esc-action", "value"),
    Input("aw-step-esc-type", "value"),
    Input("aw-step-esc-refs", "value"),
    Input("aw-skip-logic", "value"),
    Input("aw-skip-add", "n_clicks"),
    Input({"type": "aw-skip-del", "idx": ALL}, "n_clicks"),
    Input({"type": "aw-skip-field", "idx": ALL}, "value"),
    Input({"type": "aw-skip-op", "idx": ALL}, "value"),
    Input({"type": "aw-skip-val", "idx": ALL}, "value"),
    State("aw-draft-store", "data"),
    State("aw-selected-step-store", "data"),
    State("aw-catalog-store", "data"),
    prevent_initial_call=True,
)
def cb_step_inspector_sync(
    step_name: str | None,
    approver_type: str | None,
    approver_refs: list[str] | None,
    approval_mode: str | None,
    sendback_target: str | None,
    quorum_count: int | float | str | None,
    allow_bulk: bool | None,
    sla_hours: int | float | str | None,
    sla_calendar_mode: str | None,
    remind_before_minutes: int | float | str | None,
    notify_channels: list[str] | None,
    escalation_action: str | None,
    escalate_to_type: str | None,
    escalate_to_refs: list[str] | None,
    skip_logic: str | None,
    skip_add_clicks: int | None,
    skip_del_clicks: list[int | None] | None,
    skip_fields: list[Any] | None,
    skip_ops: list[Any] | None,
    skip_vals: list[Any] | None,
    draft: dict[str, Any] | None,
    selected_step_no: int | None,
    catalog: dict[str, Any] | None,
) -> tuple[Any, ...]:
    noop = (no_update,) * _STEP_INSPECTOR_SYNC_OUT_COUNT
    trig = dash_ctx.triggered_id
    if trig is None or selected_step_no is None:
        return noop

    base = copy.deepcopy(draft or make_blank_policy_draft())
    can_edit = _is_policy_editable(base, can_edit=bool((catalog or {}).get("can_edit", False)))
    if not can_edit:
        return noop
    cur_step = find_step_in_draft(base, selected_step_no)
    if cur_step is None:
        return noop

    eff_type = str(approver_type or cur_step.get("approver_type") or "ROLE").strip().upper()
    if eff_type not in ("ROLE", "USERS"):
        eff_type = "ROLE"
    eff_mode = str(approval_mode or cur_step.get("approval_mode") or "ANY_ONE").strip().upper()
    if eff_mode not in ("ANY_ONE", "ALL", "QUORUM"):
        eff_mode = "ANY_ONE"
    prev_mode = str(cur_step.get("approval_mode") or "ANY_ONE").strip().upper()

    eff_sla_cal = str(sla_calendar_mode or cur_step.get("sla_calendar_mode") or "WALL_CLOCK").strip().upper()
    if eff_sla_cal not in VALID_SLA_CALENDAR_MODES:
        eff_sla_cal = "WALL_CLOCK"

    eff_esc_action = str(escalation_action or cur_step.get("escalation_action") or "NONE").strip().upper()
    if eff_esc_action not in VALID_ESCALATION_ACTIONS:
        eff_esc_action = "NONE"
    prev_esc_action = str(cur_step.get("escalation_action") or "NONE").strip().upper()

    raw_esc_type = str(escalate_to_type or "").strip().upper()
    eff_esc_type: str | None = raw_esc_type if raw_esc_type in ("ROLE", "USERS") else None
    prev_esc_type_raw = str(cur_step.get("escalate_to_type") or "").strip().upper()
    prev_esc_type: str | None = prev_esc_type_raw if prev_esc_type_raw in ("ROLE", "USERS") else None

    eff_skip_logic = "ANY" if str(skip_logic or "ALL").upper() == "ANY" else "ALL"

    out_refs_data: Any = no_update
    out_refs_val: Any = no_update
    out_skip_rows: Any = no_update
    out_quorum_style: Any = no_update
    out_esc_wrap_style: Any = no_update
    out_esc_type: Any = no_update
    out_esc_refs_data: Any = no_update
    out_esc_refs_val: Any = no_update

    next_refs = list(approver_refs or [])
    type_changed = (trig == "aw-step-approver-type") and (
        eff_type != str(cur_step.get("approver_type") or "ROLE").upper()
    )
    if type_changed:
        out_refs_data = build_approver_ref_options(catalog, eff_type)
        valid_values = {opt["value"] for opt in out_refs_data}
        next_refs = [r for r in next_refs if r in valid_values]
        out_refs_val = next_refs

    if trig == "aw-step-mode" and eff_mode != prev_mode:
        out_quorum_style = {"display": "block"} if eff_mode == "QUORUM" else {"display": "none"}

    next_esc_refs = list(escalate_to_refs or [])
    if trig == "aw-step-esc-action" and eff_esc_action != prev_esc_action:
        out_esc_wrap_style = {"display": "block"} if eff_esc_action == "ESCALATE_TO" else {"display": "none"}
        if eff_esc_action == "ESCALATE_TO" and eff_esc_type is None:
            eff_esc_type = "ROLE"
            out_esc_type = "ROLE"
            out_esc_refs_data = build_approver_ref_options(catalog, "ROLE")
            valid_esc = {opt["value"] for opt in out_esc_refs_data}
            next_esc_refs = [r for r in next_esc_refs if r in valid_esc]
            out_esc_refs_val = next_esc_refs
    elif trig == "aw-step-esc-type" and eff_esc_type != prev_esc_type:
        out_esc_refs_data = build_approver_ref_options(catalog, eff_esc_type or "ROLE")
        valid_esc = {opt["value"] for opt in out_esc_refs_data}
        next_esc_refs = [r for r in next_esc_refs if r in valid_esc]
        out_esc_refs_val = next_esc_refs

    if trig == "aw-skip-add":
        if not skip_add_clicks:
            return noop
        cur_skip = build_condition_group_from_rows(eff_skip_logic, skip_fields, skip_ops, skip_vals)
        rules = list((cur_skip or {}).get("rules") or [])
        cat_fields = (catalog or {}).get("fields") or []
        default_field = str(cat_fields[0]["key"]) if cat_fields else "confidence_score"
        rules.append({"field": default_field, "op": "LT", "value": ""})
        next_skip: dict[str, Any] | None = {"logic": eff_skip_logic, "rules": rules}
        out_skip_rows = render_condition_rows("aw-skip", next_skip, catalog, can_edit=can_edit)
    elif isinstance(trig, dict) and trig.get("type") == "aw-skip-del":
        if not any(c for c in (skip_del_clicks or []) if c):
            return noop
        del_idx = int(trig.get("idx", -1))
        cur_skip = build_condition_group_from_rows(eff_skip_logic, skip_fields, skip_ops, skip_vals)
        rules = list((cur_skip or {}).get("rules") or [])
        if 0 <= del_idx < len(rules):
            rules.pop(del_idx)
        next_skip = {"logic": eff_skip_logic, "rules": rules} if rules else None
        out_skip_rows = render_condition_rows("aw-skip", next_skip, catalog, can_edit=can_edit)
    else:
        prev_skip = _normalize_condition_group(cur_step.get("skip_condition"))
        next_skip = build_condition_group_from_rows(eff_skip_logic, skip_fields, skip_ops, skip_vals)
        if (
            isinstance(trig, dict)
            and trig.get("type") == "aw-skip-op"
            and next_skip != prev_skip
            and _operator_arity_changed(prev_skip, next_skip)
        ):
            out_skip_rows = render_condition_rows("aw-skip", next_skip, catalog, can_edit=can_edit)

    clean_name = str(step_name or "").strip() or f"Cấp duyệt {int(selected_step_no)}"
    base_norm = copy.deepcopy(base)
    base_norm["steps"] = renumber_steps(list(base.get("steps") or []))
    updated = update_step_in_draft(
        base_norm,
        int(selected_step_no),
        {
            "step_name": clean_name,
            "approver_type": eff_type,
            "approver_refs": next_refs,
            "approval_mode": eff_mode,
            "quorum_count": _safe_opt_int(quorum_count) if eff_mode == "QUORUM" else None,
            "send_back_target": str(sendback_target or "SUBMITTER").strip().upper(),
            "skip_condition": next_skip,
            "allow_bulk": bool(allow_bulk),
            "sla_hours": _safe_opt_int(sla_hours),
            "sla_calendar_mode": eff_sla_cal,
            "remind_before_minutes": _safe_opt_int(remind_before_minutes),
            "notify_channels": _normalize_notify_channels(notify_channels),
            "escalation_action": eff_esc_action,
            "escalate_to_type": eff_esc_type,
            "escalate_to_refs": next_esc_refs,
        },
    )

    if (
        updated == base_norm
        and out_refs_data is no_update
        and out_skip_rows is no_update
        and out_quorum_style is no_update
        and out_esc_wrap_style is no_update
        and out_esc_type is no_update
        and out_esc_refs_data is no_update
    ):
        return noop

    title_txt = f"Chi tiết Cấp {int(selected_step_no)}: {clean_name}"
    return (
        updated,
        title_txt,
        out_refs_data,
        out_refs_val,
        out_skip_rows,
        out_quorum_style,
        out_esc_wrap_style,
        out_esc_type,
        out_esc_refs_data,
        out_esc_refs_val,
    )


@callback(
    Output("aw-draft-store", "data"),
    Output("aw-selected-policy-store", "data"),
    Output("aw-selected-step-store", "data"),
    Output("aw-sim-store", "data", allow_duplicate=True),
    Output("aw-refresh-seq", "data"),
    Output("aw-feedback", "children"),
    Output("aw-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("aw-delete-modal", "opened", allow_duplicate=True),
    Output("aw-detail-header-bar", "children"),
    Output("aw-btn-toggle-active", "children"),
    Output("aw-btn-toggle-active", "disabled"),
    Output("aw-btn-clone", "disabled"),
    Output("aw-btn-delete-open", "disabled"),
    Output("aw-input-code", "value"),
    Output("aw-input-name", "value"),
    Output("aw-input-entity", "value"),
    Output("aw-input-priority", "value"),
    Output("aw-input-trigger", "value"),
    Output("aw-input-doc-types", "value"),
    Output("aw-input-channels", "value"),
    Output("aw-input-desc", "value"),
    Output("aw-cond-logic", "value"),
    Output("aw-cond-rows", "children"),
    Output("aw-input-mc", "value"),
    Output("aw-input-req-comment", "checked"),
    Output("aw-input-emit-webhook", "checked"),
    Output("aw-input-auto-push", "checked"),
    Output("aw-input-is-active", "checked"),
    Output("aw-step-inspector-title", "children"),
    Output("aw-step-inspector-empty", "style"),
    Output("aw-step-inspector-form", "style"),
    Output("aw-step-name", "value"),
    Output("aw-step-approver-type", "value"),
    Output("aw-step-approver-refs", "data"),
    Output("aw-step-approver-refs", "value"),
    Output("aw-step-mode", "value"),
    Output("aw-step-sendback", "value"),
    Output("aw-skip-logic", "value"),
    Output("aw-skip-rows", "children"),
    Output("aw-step-quorum-wrap", "style"),
    Output("aw-step-quorum", "value"),
    Output("aw-step-allow-bulk", "checked"),
    Output("aw-step-sla-hours", "value"),
    Output("aw-step-sla-calendar", "value"),
    Output("aw-step-remind-min", "value"),
    Output("aw-step-notify-channels", "value"),
    Output("aw-step-esc-action", "value"),
    Output("aw-step-esc-target-wrap", "style"),
    Output("aw-step-esc-type", "value"),
    Output("aw-step-esc-refs", "data"),
    Output("aw-step-esc-refs", "value"),
    Input({"type": "aw-policy-item", "policy_id": ALL}, "n_clicks"),
    Input("aw-btn-new", "n_clicks"),
    Input("aw-btn-save", "n_clicks"),
    Input("aw-btn-clone", "n_clicks"),
    Input("aw-btn-toggle-active", "n_clicks"),
    Input("aw-delete-confirm", "n_clicks"),
    State("aw-draft-store", "data"),
    State("aw-selected-policy-store", "data"),
    State("aw-selected-step-store", "data"),
    State("aw-refresh-seq", "data"),
    State("aw-catalog-store", "data"),
    State("aw-filter-entity", "value"),
    State("aw-input-code", "value"),
    State("aw-input-name", "value"),
    State("aw-input-entity", "value"),
    State("aw-input-priority", "value"),
    State("aw-input-trigger", "value"),
    State("aw-input-doc-types", "value"),
    State("aw-input-channels", "value"),
    State("aw-input-desc", "value"),
    State("aw-cond-logic", "value"),
    State({"type": "aw-cond-field", "idx": ALL}, "value"),
    State({"type": "aw-cond-op", "idx": ALL}, "value"),
    State({"type": "aw-cond-val", "idx": ALL}, "value"),
    State("aw-input-mc", "value"),
    State("aw-input-req-comment", "checked"),
    State("aw-input-emit-webhook", "checked"),
    State("aw-input-auto-push", "checked"),
    State("aw-input-is-active", "checked"),
    State("aw-step-name", "value"),
    State("aw-step-approver-type", "value"),
    State("aw-step-approver-refs", "value"),
    State("aw-step-mode", "value"),
    State("aw-step-sendback", "value"),
    State("aw-skip-logic", "value"),
    State({"type": "aw-skip-field", "idx": ALL}, "value"),
    State({"type": "aw-skip-op", "idx": ALL}, "value"),
    State({"type": "aw-skip-val", "idx": ALL}, "value"),
    State("aw-step-quorum", "value"),
    State("aw-step-allow-bulk", "checked"),
    State("aw-step-sla-hours", "value"),
    State("aw-step-sla-calendar", "value"),
    State("aw-step-remind-min", "value"),
    State("aw-step-notify-channels", "value"),
    State("aw-step-esc-action", "value"),
    State("aw-step-esc-type", "value"),
    State("aw-step-esc-refs", "value"),
    prevent_initial_call=True,
)
def cb_policy_lifecycle(
    item_clicks: list[int | None] | None,
    new_clicks: int | None,
    save_clicks: int | None,
    clone_clicks: int | None,
    toggle_clicks: int | None,
    delete_confirm_clicks: int | None,
    draft: dict[str, Any] | None,
    selected_policy_id: int | None,
    selected_step_no: int | None,
    refresh_seq: int | None,
    catalog: dict[str, Any] | None,
    entity_filter: str | None,
    in_code: str | None,
    in_name: str | None,
    in_entity: str | None,
    in_priority: int | float | str | None,
    in_trigger: str | None,
    in_doc_types: list[str] | None,
    in_channels: list[str] | None,
    in_desc: str | None,
    in_cond_logic: str | None,
    in_cond_fields: list[Any] | None,
    in_cond_ops: list[Any] | None,
    in_cond_vals: list[Any] | None,
    in_mc: str | None,
    in_req_comment: bool | None,
    in_emit_webhook: bool | None,
    in_auto_push: bool | None,
    in_is_active: bool | None,
    in_step_name: str | None,
    in_step_approver_type: str | None,
    in_step_approver_refs: list[str] | None,
    in_step_mode: str | None,
    in_step_sendback: str | None,
    in_skip_logic: str | None,
    in_skip_fields: list[Any] | None,
    in_skip_ops: list[Any] | None,
    in_skip_vals: list[Any] | None,
    in_step_quorum: int | float | str | None = None,
    in_step_allow_bulk: bool | None = None,
    in_step_sla_hours: int | float | str | None = None,
    in_step_sla_calendar: str | None = None,
    in_step_remind_min: int | float | str | None = None,
    in_step_notify_channels: list[str] | None = None,
    in_step_esc_action: str | None = None,
    in_step_esc_type: str | None = None,
    in_step_esc_refs: list[str] | None = None,
) -> tuple[Any, ...]:
    total_outputs = 8 + 20 + _STEP_INSPECTOR_PROP_COUNT
    trig = dash_ctx.triggered_id
    trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
    if trig is None or not trig_val:
        return (no_update,) * total_outputs

    _ = (item_clicks, new_clicks, save_clicks, clone_clicks, toggle_clicks, delete_confirm_clicks)
    ctx = get_current_ctx()
    can_edit = _can_edit_policies(ctx)
    next_seq = int(refresh_seq or 0) + 1

    def _error_response(msg: str, *, close_delete_modal: bool = False) -> tuple[Any, ...]:
        out: list[Any] = [no_update] * total_outputs
        out[5] = alert_box(title="Không thể thực hiện", message=_clean_msg(msg), tone="crit")
        out[6] = [toast_error(_clean_msg(msg))]
        if close_delete_modal:
            out[7] = False
        return tuple(out)

    def _apply_loaded_draft(
        loaded: dict[str, Any],
        *,
        feedback_node: Any = None,
        toast_payload: Any = no_update,
        bump_list: bool = False,
        reset_sim: bool = True,
        close_del_modal: Any = no_update,
        prefer_step_no: int | None = None,
    ) -> tuple[Any, ...]:
        steps = loaded.get("steps") or []
        if prefer_step_no is not None and find_step_in_draft(loaded, prefer_step_no) is not None:
            sel_step: int | None = int(prefer_step_no)
        else:
            sel_step = int(steps[0]["step_no"]) if steps else None

        eff_can_edit = _is_policy_editable(loaded, can_edit=can_edit)
        form_props = _policy_form_props_for(loaded, catalog, can_edit=can_edit)
        insp_props = _step_inspector_props_for(loaded, sel_step, catalog, can_edit=eff_can_edit)
        return (
            loaded,
            loaded.get("id"),
            sel_step,
            None if reset_sim else no_update,
            next_seq if bump_list else no_update,
            feedback_node,
            toast_payload,
            close_del_modal,
            *form_props,
            *insp_props,
        )

    # 1. Chọn quy trình ở cột trái
    if isinstance(trig, dict) and trig.get("type") == "aw-policy-item":
        pid = int(trig["policy_id"])
        loaded, err = load_policy_detail_action(ctx, pid)
        if err or loaded is None:
            return _error_response(err or "Không thể tải chi tiết quy trình.")
        return _apply_loaded_draft(loaded, feedback_node=None, bump_list=False, reset_sim=True)

    # 2. Tạo quy trình mới
    if trig == "aw-btn-new":
        if not can_edit:
            return _error_response("Chỉ quản trị viên (ADMIN) mới có quyền tạo quy trình mới.")
        default_ent = entity_filter if entity_filter in ENTITY_TYPE_LABELS else "OCR_DOC"
        blank = make_blank_policy_draft(str(default_ent))
        return _apply_loaded_draft(
            blank,
            feedback_node=alert_box(
                message="Đang tạo quy trình mới. Điền thông tin, thêm các cấp duyệt rồi bấm Lưu quy trình.",
                tone="info",
            ),
            bump_list=False,
            reset_sim=True,
        )

    # 3. Lưu quy trình
    if trig == "aw-btn-save":
        merged = _merge_current_ui_into_draft(
            draft or make_blank_policy_draft(),
            code=in_code,
            name=in_name,
            entity_type=in_entity,
            priority=in_priority,
            trigger_mode=in_trigger,
            doc_types=in_doc_types,
            channels=in_channels,
            description=in_desc,
            cond_logic=in_cond_logic,
            cond_fields=in_cond_fields,
            cond_ops=in_cond_ops,
            cond_vals=in_cond_vals,
            mc_mode=in_mc,
            req_comment=in_req_comment,
            emit_webhook=in_emit_webhook,
            auto_push=in_auto_push,
            is_active=in_is_active,
            selected_step_no=selected_step_no,
            step_name=in_step_name,
            step_approver_type=in_step_approver_type,
            step_approver_refs=in_step_approver_refs,
            step_mode=in_step_mode,
            step_sendback=in_step_sendback,
            skip_logic=in_skip_logic,
            skip_fields=in_skip_fields,
            skip_ops=in_skip_ops,
            skip_vals=in_skip_vals,
            step_quorum=in_step_quorum,
            step_allow_bulk=in_step_allow_bulk,
            step_sla_hours=in_step_sla_hours,
            step_sla_calendar=in_step_sla_calendar,
            step_remind_min=in_step_remind_min,
            step_notify_channels=in_step_notify_channels,
            step_esc_action=in_step_esc_action,
            step_esc_type=in_step_esc_type,
            step_esc_refs=in_step_esc_refs,
        )
        saved, err = save_policy_action(ctx, merged)
        if err or saved is None:
            return _error_response(err or "Không thể lưu quy trình.")
        msg = f"Đã lưu quy trình {saved['code']} (v{saved['policy_version']})."
        return _apply_loaded_draft(
            saved,
            feedback_node=alert_box(message=msg, tone="ok"),
            toast_payload=[toast_success(msg)],
            bump_list=True,
            reset_sim=False,
            prefer_step_no=selected_step_no,
        )

    # 4. Nhân bản quy trình
    if trig == "aw-btn-clone":
        target_id = (draft or {}).get("id") or selected_policy_id
        cloned, err = clone_policy_action(ctx, int(target_id) if target_id is not None else None)
        if err or cloned is None:
            return _error_response(err or "Không thể nhân bản quy trình.")
        msg = f"Đã nhân bản thành quy trình nháp {cloned['code']}."
        return _apply_loaded_draft(
            cloned,
            feedback_node=alert_box(message=msg, tone="ok"),
            toast_payload=[toast_success(msg)],
            bump_list=True,
            reset_sim=True,
        )

    # 5. Bật / Tạm ngưng quy trình
    if trig == "aw-btn-toggle-active":
        cur_d = draft or {}
        target_id = cur_d.get("id") or selected_policy_id
        next_active = not bool(cur_d.get("persisted_is_active", cur_d.get("is_active", False)))
        toggled, err = toggle_policy_active_action(
            ctx,
            int(target_id) if target_id is not None else None,
            is_active=next_active,
            row_version=cur_d.get("row_version"),
        )
        if err or toggled is None:
            return _error_response(err or "Không thể đổi trạng thái quy trình.")
        msg = f"Đã {'kích hoạt' if toggled['is_active'] else 'tạm ngưng'} quy trình {toggled['code']}."
        return _apply_loaded_draft(
            toggled,
            feedback_node=alert_box(message=msg, tone="ok"),
            toast_payload=[toast_success(msg)],
            bump_list=True,
            reset_sim=False,
            prefer_step_no=selected_step_no,
        )

    # 6. Xác nhận xóa quy trình
    if trig == "aw-delete-confirm":
        cur_d = draft or {}
        target_id = cur_d.get("id") or selected_policy_id
        ok, msg = delete_policy_action(ctx, int(target_id) if target_id is not None else None)
        if not ok:
            return _error_response(msg, close_delete_modal=True)

        # Nạp quy trình còn lại đầu tiên hoặc mở form trống
        rem_items, _ = load_policies_action(ctx, entity_type=entity_filter, status_filter="ALL", search=None)
        if rem_items:
            first_loaded, _ = load_policy_detail_action(ctx, int(rem_items[0]["id"]))
            next_draft = first_loaded or make_blank_policy_draft()
        else:
            next_draft = make_blank_policy_draft()
        return _apply_loaded_draft(
            next_draft,
            feedback_node=alert_box(message=msg, tone="ok"),
            toast_payload=[toast_success(msg)],
            bump_list=True,
            reset_sim=True,
            close_del_modal=False,
        )

    return (no_update,) * total_outputs


@callback(
    Output("aw-delete-modal", "opened", allow_duplicate=True),
    Output("aw-delete-message", "children"),
    Input("aw-btn-delete-open", "n_clicks"),
    Input("aw-delete-cancel", "n_clicks"),
    State("aw-draft-store", "data"),
    prevent_initial_call=True,
)
def cb_toggle_delete_modal(
    open_clicks: int | None,
    cancel_clicks: int | None,
    draft: dict[str, Any] | None,
) -> tuple[Any, Any]:
    trig = dash_ctx.triggered_id
    if trig == "aw-delete-cancel" and cancel_clicks:
        return False, no_update
    if trig == "aw-btn-delete-open" and open_clicks:
        d = draft or {}
        if not _is_policy_editable(d, can_edit=True):
            return False, no_update
        code = str(d.get("code") or "")
        name = str(d.get("name") or "")
        return (
            True,
            dmc.Text(
                f"Xác nhận xóa quy trình {code} — {name}. Thao tác này không thể hoàn tác nếu quy trình chưa có lịch sử phê duyệt.",
                size="sm",
            ),
        )
    return no_update, no_update


@callback(
    Output("aw-dryrun-modal", "opened"),
    Output("aw-dryrun-mode", "data"),
    Output("aw-dryrun-doc-id", "label"),
    Output("aw-dryrun-doc-id", "data"),
    Output("aw-dryrun-doc-type", "label"),
    Output("aw-dryrun-doc-type", "data"),
    Output("aw-dryrun-doc-type", "value"),
    Output("aw-dryrun-amount", "label"),
    Input("aw-btn-open-dryrun", "n_clicks"),
    State("aw-catalog-store", "data"),
    State("aw-draft-store", "data"),
    prevent_initial_call=True,
)
def cb_open_dryrun_modal(
    open_clicks: int | None,
    catalog: dict[str, Any] | None,
    draft: dict[str, Any] | None,
) -> tuple[Any, ...]:
    if not open_clicks:
        return (no_update,) * 8
    cat = catalog or {}
    entity_type = str((draft or {}).get("entity_type") or "OCR_DOC").strip().upper()
    is_issue = entity_type == "ISSUE"

    raw_samples = (cat.get("sample_issues") if is_issue else cat.get("sample_docs")) or []
    doc_opts = [{"value": str(d["id"]), "label": str(d["label"])} for d in raw_samples]
    scope_codes = ((draft or {}).get("scope_filter") or {}).get("doc_type_codes") or []
    preferred_dt: Any
    if is_issue:
        dt_opts = [
            {
                "value": str(t["code"]),
                "label": f"{t['code']} — {t['name']}" if t.get("name") else str(t["code"]),
            }
            for t in (cat.get("templates") or [])
            if isinstance(t, dict) and t.get("code")
        ]
        valid_vals = {o["value"] for o in dt_opts}
        if scope_codes and str(scope_codes[0]) in valid_vals:
            preferred_dt = str(scope_codes[0])
        else:
            preferred_dt = None
    else:
        dt_opts = [{"value": str(dt["value"]), "label": str(dt["label"])} for dt in (cat.get("doc_types") or [])]
        valid_vals = {o["value"] for o in dt_opts}
        preferred_dt = no_update
        if scope_codes and str(scope_codes[0]) in valid_vals:
            preferred_dt = str(scope_codes[0])
        elif "INVOICE" in valid_vals:
            preferred_dt = "INVOICE"
        elif dt_opts:
            preferred_dt = dt_opts[0]["value"]
    return (
        True,
        DRYRUN_ISSUE_MODE_OPTIONS if is_issue else DRYRUN_MODE_OPTIONS,
        "Hồ sơ chênh lệch thật" if is_issue else "Chứng từ OCR thật",
        doc_opts,
        "Mã template đối soát" if is_issue else "Loại chứng từ",
        dt_opts,
        preferred_dt,
        "Giá trị chênh lệch" if is_issue else "Tổng tiền",
    )


@callback(
    Output("aw-dryrun-real-panel", "style"),
    Output("aw-dryrun-sample-panel", "style"),
    Input("aw-dryrun-mode", "value"),
)
def cb_toggle_dryrun_mode_panels(mode: str | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if str(mode or "SAMPLE").upper() == "REAL_DOC":
        return (
            {"display": "block"},
            {"display": "none"},
        )
    return (
        {"display": "none"},
        {"display": "flex", "flexDirection": "column", "gap": "var(--space-8)"},
    )


@callback(
    Output("aw-sim-store", "data", allow_duplicate=True),
    Output("aw-dryrun-result", "children"),
    Input("aw-dryrun-run", "n_clicks"),
    Input("aw-dryrun-clear", "n_clicks"),
    State("aw-draft-store", "data"),
    State("aw-dryrun-mode", "value"),
    State("aw-dryrun-doc-id", "value"),
    State("aw-dryrun-doc-type", "value"),
    State("aw-dryrun-amount", "value"),
    State("aw-dryrun-confidence", "value"),
    State("aw-dryrun-has-warning", "checked"),
    State("aw-dryrun-submitter", "value"),
    State("aw-dryrun-extra-json", "value"),
    prevent_initial_call=True,
)
def cb_run_dryrun(
    run_clicks: int | None,
    clear_clicks: int | None,
    draft: dict[str, Any] | None,
    mode: str | None,
    doc_id: str | int | None,
    doc_type_code: str | None,
    total_amount: str | None,
    confidence_score: str | None,
    has_warning: bool | None,
    submitter_username: str | None,
    extra_json: str | None,
) -> tuple[Any, Any]:
    trig = dash_ctx.triggered_id
    if trig == "aw-dryrun-clear" and clear_clicks:
        return None, render_dryrun_result_panel(None)
    if trig != "aw-dryrun-run" or not run_clicks:
        return no_update, no_update

    ctx = get_current_ctx()
    sim, err = run_dryrun_action(
        ctx,
        draft,
        mode=str(mode or "SAMPLE"),
        doc_id=doc_id,
        doc_type_code=doc_type_code,
        total_amount=total_amount,
        confidence_score=confidence_score,
        has_warning=bool(has_warning),
        submitter_username=submitter_username,
        extra_json=extra_json,
    )
    if err is not None:
        return no_update, render_dryrun_result_panel(None, error=err)
    return sim, render_dryrun_result_panel(sim)


@callback(
    Output("aw-delegation-drawer", "opened"),
    Output("aw-del-list-wrap", "children", allow_duplicate=True),
    Output("aw-del-from-user", "data"),
    Output("aw-del-from-user", "value", allow_duplicate=True),
    Output("aw-del-to-user", "data"),
    Output("aw-del-policy", "data"),
    Output("aw-del-valid-from", "value", allow_duplicate=True),
    Output("aw-del-valid-to", "value", allow_duplicate=True),
    Output("aw-del-feedback", "children", allow_duplicate=True),
    Input("aw-btn-open-delegation", "n_clicks"),
    State("aw-catalog-store", "data"),
    State("aw-list-store", "data"),
    prevent_initial_call=True,
)
def cb_open_delegation_drawer(
    open_clicks: int | None,
    catalog: dict[str, Any] | None,
    policy_items: list[dict[str, Any]] | None,
) -> tuple[Any, ...]:
    if not open_clicks:
        return (no_update,) * 9
    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * 9

    can_edit = _can_edit_policies(ctx)
    items, err = load_delegations_action(ctx)
    all_policies, _ = load_policies_action(ctx, entity_type="ALL", status_filter="ALL", search=None)
    user_opts = build_delegation_user_options(catalog)
    policy_opts = build_delegation_policy_options(all_policies if all_policies is not None else policy_items)
    vf_default, vt_default = default_delegation_window_vn()
    feedback = alert_box(message=err, tone="crit") if err else None
    list_ui = render_delegation_list(
        items,
        prefix="aw",
        current_user_id=ctx.user_id,
        is_admin=can_edit,
        can_revoke_all=can_edit,
    )
    return (
        True,
        list_ui,
        user_opts,
        str(ctx.user_id),
        user_opts,
        policy_opts,
        vf_default,
        vt_default,
        feedback,
    )


@callback(
    Output("aw-del-list-wrap", "children", allow_duplicate=True),
    Output("aw-del-feedback", "children", allow_duplicate=True),
    Output("aw-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("aw-del-to-user", "value", allow_duplicate=True),
    Output("aw-del-policy", "value", allow_duplicate=True),
    Output("aw-del-reason", "value", allow_duplicate=True),
    Input("aw-del-save-btn", "n_clicks"),
    State("aw-del-from-user", "value"),
    State("aw-del-to-user", "value"),
    State("aw-del-entity", "value"),
    State("aw-del-policy", "value"),
    State("aw-del-valid-from", "value"),
    State("aw-del-valid-to", "value"),
    State("aw-del-reason", "value"),
    prevent_initial_call=True,
)
def cb_save_delegation(
    save_clicks: int | None,
    from_user_id: str | int | None,
    to_user_id: str | int | None,
    entity_type: str | None,
    policy_id: str | int | None,
    valid_from_vn: str | None,
    valid_to_vn: str | None,
    reason: str | None,
) -> tuple[Any, ...]:
    if not save_clicks:
        return (no_update,) * 6
    ctx = get_current_ctx()
    can_edit = _can_edit_policies(ctx)
    saved, err = save_delegation_action(
        ctx,
        from_user_id=from_user_id if can_edit else None,
        to_user_id=to_user_id,
        entity_type=entity_type,
        policy_id=policy_id,
        valid_from_vn=valid_from_vn,
        valid_to_vn=valid_to_vn,
        reason=reason,
    )
    if err or saved is None:
        msg = err or "Không thể lưu lịch ủy quyền."
        return no_update, alert_box(message=msg, tone="crit"), [toast_error(msg)], no_update, no_update, no_update

    items, _ = load_delegations_action(ctx)
    list_ui = render_delegation_list(
        items,
        prefix="aw",
        current_user_id=ctx.user_id if ctx else None,
        is_admin=can_edit,
        can_revoke_all=can_edit,
    )
    from_u = str(saved.get("from_username") or "")
    to_u = str(saved.get("to_username") or "")
    ok_msg = f"Đã lưu lịch ủy quyền phê duyệt từ {from_u} sang {to_u}."
    return list_ui, alert_box(message=ok_msg, tone="ok"), [toast_success(ok_msg)], None, None, ""


@callback(
    Output("aw-del-from-user", "value", allow_duplicate=True),
    Output("aw-del-to-user", "value", allow_duplicate=True),
    Output("aw-del-entity", "value"),
    Output("aw-del-policy", "value", allow_duplicate=True),
    Output("aw-del-valid-from", "value", allow_duplicate=True),
    Output("aw-del-valid-to", "value", allow_duplicate=True),
    Output("aw-del-reason", "value", allow_duplicate=True),
    Output("aw-del-feedback", "children", allow_duplicate=True),
    Input("aw-del-reset-btn", "n_clicks"),
    prevent_initial_call=True,
)
def cb_reset_delegation_form(reset_clicks: int | None) -> tuple[Any, ...]:
    if not reset_clicks:
        return (no_update,) * 8
    ctx = get_current_ctx()
    vf_default, vt_default = default_delegation_window_vn()
    return (
        str(ctx.user_id) if ctx is not None else None,
        None,
        "*",
        None,
        vf_default,
        vt_default,
        "",
        None,
    )


@callback(
    Output("aw-del-list-wrap", "children", allow_duplicate=True),
    Output("aw-del-feedback", "children", allow_duplicate=True),
    Output("aw-toast-slot", "sendNotifications", allow_duplicate=True),
    Input({"type": "aw-del-revoke", "id": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def cb_revoke_delegation(revoke_clicks: list[int | None] | None) -> tuple[Any, Any, Any]:
    trig = dash_ctx.triggered_id
    trig_val = dash_ctx.triggered[0].get("value") if dash_ctx.triggered else None
    if not isinstance(trig, dict) or trig.get("type") != "aw-del-revoke" or not trig_val:
        return no_update, no_update, no_update
    _ = revoke_clicks
    ctx = get_current_ctx()
    can_edit = _can_edit_policies(ctx)
    revoked, err = revoke_delegation_action(ctx, int(trig["id"]))
    if err or revoked is None:
        msg = err or "Không thể thu hồi lịch ủy quyền."
        return no_update, alert_box(message=msg, tone="crit"), [toast_error(msg)]

    items, _ = load_delegations_action(ctx)
    list_ui = render_delegation_list(
        items,
        prefix="aw",
        current_user_id=ctx.user_id if ctx else None,
        is_admin=can_edit,
        can_revoke_all=can_edit,
    )
    ok_msg = f"Đã thu hồi lịch ủy quyền từ {revoked.get('from_username', '')} sang {revoked.get('to_username', '')}."
    return list_ui, alert_box(message=ok_msg, tone="ok"), [toast_success(ok_msg)]
