from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any, Literal
from urllib.parse import parse_qs

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html
from dash.exceptions import MissingCallbackContextException
from dash_iconify import DashIconify
from pydantic import ValidationError

from app.core.session import get_current_ctx
from app.schemas.approval import ApprovalActionDTO
from app.schemas.run import RunListFilter
from app.services.approval_workflow import (
    act_on_approval_step,
    get_entity_approval_timeline,
    list_pending_for_user,
    recall_submission,
    submit_for_approval,
)
from app.services.issue import (
    bulk_update_issues_by_ids,
    get_issue,
    list_assignees,
    list_issues,
    list_reasons,
    update_issue_by_id,
)
from app.services.lookup import list_active_lookup_codes
from app.services.perm import has_role, page_gate
from app.services.run_service import list_runs
from app.services.template import list_templates
from app.ui.components.alert_box import alert_box
from app.ui.components.approval_flow_diagram import (
    render_approval_flow_tracker,
    render_approval_history_modal_content,
)
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.drawer import drawer_right
from app.ui.components.empty_state import empty_state
from app.ui.components.kpi_card import kpi_card
from app.ui.components.status_chip import status_chip

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        f"pages.{__name__.split('.')[-1]}",
        path="/issues",
        title="Xử lý chênh lệch — ReconHub",
    )
except Exception:
    pass

MENU_CODE = "issue"

# Task 87 (D2): 4 trạng thái mặc định dùng chung cho thanh lọc, drawer sửa và
# thanh bulk — chỉ là fallback khi lookup ISSUE_STATUS rỗng/lỗi. KHÔNG import
# từ run_result.py (module trang không import lẫn nhau). Nhãn fallback giữ
# nguyên như trước task 87; khi lookup có dữ liệu, nhãn hiển thị lấy từ lookup.
DEFAULT_ISSUE_STATUS_OPTIONS: list[dict[str, str]] = [
    {"value": "OPEN", "label": "Chờ xử lý (Mở)"},
    {"value": "IN_PROGRESS", "label": "Đang xử lý"},
    {"value": "RESOLVED", "label": "Đã xử lý"},
    {"value": "ACCEPTED", "label": "Đã chấp nhận lệch"},
]

_ISSUE_APPROVAL_BADGE_META: dict[str, tuple[str, str, str]] = {
    "IN_PROGRESS": ("info", "lucide:clock", "Đang chờ duyệt"),
    "SENT_BACK": ("warn", "lucide:corner-up-left", "Trả về sửa"),
    "APPROVED": ("ok", "lucide:check-circle-2", "Đã duyệt"),
    "REJECTED": ("crit", "lucide:x-circle", "Từ chối"),
}


def _clean_msg(msg: str) -> str:
    """Chuẩn hóa thông điệp hiển thị: không chứa dấu chấm than."""
    return str(msg or "").replace("!", ".").strip()


def _set_bulk_feedback(content: Any) -> None:
    """Cập nhật vùng thông báo thao tác hàng loạt mà không phá hợp đồng return 2-tuple."""
    try:
        dash.set_props("issues-bulk-feedback", {"children": content})
    except MissingCallbackContextException:
        pass


def _parse_issue_id_param(raw: str | int | None) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = int(text)
        return val if val > 0 else None
    except ValueError:
        return None


def _parse_issue_id_from_search(search: str | None) -> int | None:
    if not search:
        return None
    qs = parse_qs(search.lstrip("?"))
    raw_vals = qs.get("issue_id")
    if not raw_vals:
        return None
    return _parse_issue_id_param(raw_vals[0])


def _render_issue_approval_badge(approval_state: str | None) -> Any:
    """Badge gọn trạng thái phê duyệt nhiều cấp khi approval_state khác NONE."""
    st = str(approval_state or "NONE").strip().upper()
    meta = _ISSUE_APPROVAL_BADGE_META.get(st)
    if meta is None:
        return None
    color, icon, label = meta
    return dmc.Badge(
        label,
        color=color,
        variant="light",
        size="xs",
        leftSection=DashIconify(icon=icon, width=11),
    )


def _count_pending_issues_for_user(ctx: Any) -> int:
    res = list_pending_for_user(ctx, entity_type="ISSUE")
    if not res.ok or not isinstance(res.data, list):
        return 0
    return len(res.data)


def _render_drawer_header_info(iss: dict[str, Any]) -> dmc.Stack:
    """Khối tiêu đề Issue trong Drawer (kèm badge phê duyệt nếu đã phát sinh)."""
    st = str(iss.get("STATUS", "OPEN"))
    app_badge = _render_issue_approval_badge(iss.get("approval_state") or iss.get("APPROVAL_STATE"))
    chips: list[Any] = [
        dmc.Text(iss.get("KEY_TEXT", "—"), fw=700, className="mono", size="lg"),
        status_chip(st),
    ]
    if app_badge is not None:
        chips.append(app_badge)
    return dmc.Stack(
        [
            dmc.Group(chips, gap="sm", wrap="wrap"),
            dmc.Text(
                f"Template: {iss.get('TEMPLATE_NAME') or iss.get('TEMPLATE_CODE')} ({iss.get('PROFILE_CODE')})",
                size="sm",
                c="dimmed",
            ),
            dmc.Text(
                f"Phát hiện lần đầu ở Run #{iss.get('FIRST_RUN_ID', '—')} · Gần nhất ở Run #{iss.get('LAST_RUN_ID', '—')}",
                size="xs",
                c="dimmed",
            ),
        ],
        gap=4,
        mb="md",
    )


def _compute_issue_approval_ui_state(
    iss: dict[str, Any] | None,
    *,
    can_edit: bool,
) -> dict[str, Any]:
    """Tính toán đồng bộ trạng thái Tracker, khóa nhập liệu và nút thao tác phê duyệt (UI-014)."""
    raw_tl = iss.get("approval_timeline") if isinstance(iss, dict) else None
    timeline: dict[str, Any] = raw_tl if isinstance(raw_tl, dict) else {}
    approval_state = (
        str(
            (iss.get("approval_state") if isinstance(iss, dict) else None)
            or (iss.get("APPROVAL_STATE") if isinstance(iss, dict) else None)
            or "NONE"
        )
        .strip()
        .upper()
    )
    raw_inst = timeline.get("instance")
    has_instance = isinstance(raw_inst, dict) and bool(raw_inst)
    has_policy = bool(timeline.get("has_matching_policy"))
    is_locked = bool(timeline.get("is_locked_for_edit")) or approval_state in ("IN_PROGRESS", "APPROVED")

    can_submit = bool(timeline.get("can_submit")) and can_edit
    submit_label = str(timeline.get("submit_label") or "Trình phê duyệt")
    can_recall = bool(timeline.get("can_recall"))
    can_act = bool(timeline.get("can_act_current_step"))
    curr_step_no = timeline.get("current_step_no")
    approve_label = f"Phê duyệt Cấp {curr_step_no}" if curr_step_no is not None else "Phê duyệt"
    mc_reason = str(timeline.get("maker_checker_blocked_reason") or "").strip()

    show_workflow_btn = has_policy or has_instance
    show_approval_bar = can_submit or can_recall or can_act or show_workflow_btn or bool(mc_reason)
    show_sep = can_edit and show_approval_bar
    inputs_disabled = (not can_edit) or is_locked

    # UI-014: chỉ dựng tracker khi đã có phiên phê duyệt; khi chưa trình giữ rỗng []
    tracker_ui: Any = (
        render_approval_flow_tracker(
            timeline,
            open_modal_btn_id="issues-approval-open-modal",
        )
        if has_instance
        else []
    )
    mc_notice_ui: Any = (
        dmc.Badge(
            mc_reason,
            color="orange",
            variant="light",
            size="sm",
            leftSection=DashIconify(icon="lucide:shield-alert", width=13),
        )
        if mc_reason
        else []
    )

    timeline_store = (
        {
            "issue_id": int(iss["ID"]),
            "key_text": str(iss.get("KEY_TEXT") or f"Chênh lệch #{iss['ID']}"),
            "approval_timeline": timeline,
        }
        if isinstance(iss, dict) and iss.get("ID") is not None
        else None
    )

    return {
        "tracker_ui": tracker_ui,
        "timeline_store": timeline_store,
        "inputs_disabled": inputs_disabled,
        "show_approval_bar": show_approval_bar,
        "show_sep": show_sep,
        "can_submit": can_submit,
        "submit_label": submit_label,
        "can_recall": can_recall,
        "can_act": can_act,
        "approve_label": approve_label,
        "show_workflow_btn": show_workflow_btn,
        "mc_notice_ui": mc_notice_ui,
    }


def _lookup_status_options(ctx: Any) -> list[dict[str, Any]]:
    """Trạng thái xử lý từ lookup ISSUE_STATUS (mã đang dùng, DISPLAY_ORDER).

    Lookup rỗng/lỗi → fallback 4 trạng thái mặc định.
    """
    res = list_active_lookup_codes(ctx, lookup_type="ISSUE_STATUS")
    if not res.ok or not res.data:
        return list(DEFAULT_ISSUE_STATUS_OPTIONS)
    options = [
        {"value": c.get("lookup_code"), "label": c.get("meaning") or c.get("lookup_code")}
        for c in res.data
        if c.get("lookup_code")
    ]
    return options or list(DEFAULT_ISSUE_STATUS_OPTIONS)


def _run_filter_options(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Option cho Select lọc theo lần chạy: Run #<id> · <template_code> · <dd/mm/yyyy hh:mm>."""
    options = [{"value": "ALL", "label": "Tất cả lần chạy"}]
    for r in runs:
        label = f"Run #{r.get('id')}"
        code = r.get("template_code")
        if code:
            label += f" · {code}"
        created = r.get("created_at")
        if created:
            try:
                label += f" · {datetime.fromisoformat(str(created)).strftime('%d/%m/%Y %H:%M')}"
            except ValueError:
                pass
        options.append({"value": str(r.get("id")), "label": label})
    return options


def render_header(kpis: dict[str, int]) -> dmc.Stack:
    """Tiêu đề H1 và phụ đề màn hình Xử lý chênh lệch."""
    open_cnt = kpis.get("open", 0)
    title_text = f"Xử lý chênh lệch: {open_cnt} đang mở"
    return dmc.Stack(
        [
            dmc.Title(title_text, order=3, size="h4", id="issues-page-title"),
            dmc.Text(
                "Chênh lệch theo template và khóa logic, được theo dõi và giữ qua các lần chạy đối soát.",
                c="dimmed",
                size="xs",
            ),
        ],
        gap=2,
    )


def render_kpi_cards(kpis: dict[str, int]) -> dmc.SimpleGrid:
    """Các thẻ KPI tổng quan trạng thái chênh lệch."""
    return dmc.SimpleGrid(
        cols={"base": 1, "xs": 2, "md": 5},
        spacing="xs",
        children=[
            kpi_card(
                label="Tổng chênh lệch",
                value=kpis.get("total", 0),
                tone="primary",
                icon="lucide:alert-circle",
            ),
            kpi_card(
                label="Chờ xử lý (Mở)",
                value=kpis.get("open", 0),
                tone="warn",
                icon="lucide:flag",
            ),
            kpi_card(
                label="Đang xử lý",
                value=kpis.get("in_progress", 0),
                tone="info",
                icon="lucide:clock",
            ),
            kpi_card(
                label="Đã xử lý",
                value=kpis.get("resolved", 0),
                tone="ok",
                icon="lucide:check-circle",
            ),
            kpi_card(
                label="Đã chấp nhận lệch",
                value=kpis.get("accepted", 0),
                tone="purple",
                icon="lucide:shield-check",
            ),
        ],
    )


def render_filter_bar(
    templates: list[dict[str, Any]],
    assignees: list[dict[str, Any]],
    status_options: list[dict[str, Any]] | None = None,
    runs: list[dict[str, Any]] | None = None,
    pending_my_approval_count: int = 0,
) -> dmc.Paper:
    """Thanh lọc theo template, lần chạy, trạng thái, người xử lý, chờ tôi duyệt và tìm kiếm theo khóa."""
    tmpl_options = [{"value": "ALL", "label": "Tất cả Template"}] + [
        {"value": str(t["id"]), "label": f"{t['code']} – {t['name']}"} for t in templates
    ]

    status_options = list(status_options) if status_options else list(DEFAULT_ISSUE_STATUS_OPTIONS)
    status_data = [{"value": "ALL", "label": "Tất cả trạng thái"}] + status_options

    assignee_options = [
        {"value": "ALL", "label": "Tất cả người xử lý"},
        {"value": "UNASSIGNED", "label": "Chưa giao"},
    ] + [{"value": str(u["ID"]), "label": f"{u['FULL_NAME'] or u['USERNAME']} (@{u['USERNAME']})"} for u in assignees]

    pending_cnt = int(pending_my_approval_count or 0)

    return dmc.Paper(
        withBorder=True,
        p="xs",
        radius="sm",
        children=dmc.Group(
            [
                dmc.Select(
                    id="issues-filter-template",
                    data=tmpl_options,
                    value="ALL",
                    searchable=True,
                    style={"width": 220},
                    size="xs",
                    placeholder="Lọc theo template",
                ),
                dmc.Select(
                    id="issues-filter-run",
                    data=_run_filter_options(runs or []),
                    value="ALL",
                    searchable=True,
                    style={"width": 190},
                    size="xs",
                    placeholder="Lọc theo lần chạy",
                ),
                dmc.Select(
                    id="issues-filter-status",
                    data=status_data,
                    value="ALL",
                    style={"width": 150},
                    size="xs",
                    placeholder="Trạng thái",
                ),
                dmc.Select(
                    id="issues-filter-assignee",
                    data=assignee_options,
                    value="ALL",
                    searchable=True,
                    style={"width": 185},
                    size="xs",
                    placeholder="Người xử lý",
                ),
                dmc.Chip(
                    f"Chờ tôi duyệt ({pending_cnt})",
                    id="issues-filter-pending-me",
                    checked=False,
                    size="xs",
                    variant="light",
                    color="orange" if pending_cnt > 0 else "gray",
                ),
                dmc.TextInput(
                    id="issues-filter-search",
                    placeholder="Tìm theo khóa...",
                    leftSection=DashIconify(icon="lucide:search", width=14),
                    size="xs",
                    style={"flex": 1, "minWidth": 150},
                ),
                button_subtle("Làm mới", id="issues-refresh-btn", icon="lucide:refresh-cw", size="xs"),
            ],
            gap="xs",
            align="center",
            wrap="wrap",
        ),
    )


def render_issues_table(
    issues: list[dict[str, Any]],
    selected_ids: list[int],
    can_edit: bool,
) -> Any:
    """Dựng bảng dữ liệu chênh lệch với checkbox chọn và nút hành động theo chuẩn Screen09."""
    if not issues:
        return empty_state(
            title="Không tìm thấy chênh lệch nào",
            description="Không có bản ghi chênh lệch nào phù hợp với bộ lọc hiện tại.",
            icon="lucide:check-circle-2",
        )

    th_style = {
        "position": "sticky",
        "top": 0,
        "backgroundColor": "var(--surface-2)",
        "zIndex": 1,
        "height": "32px",
        "fontSize": "12px",
        "fontWeight": 600,
        "textAlign": "center",
    }
    headers = []
    if can_edit:
        all_selected = len(issues) > 0 and all(it["ID"] in selected_ids for it in issues)
        headers.append(
            dmc.TableTh(
                dmc.Center(
                    dmc.Checkbox(
                        id="issues-select-all",
                        checked=all_selected,
                        disabled=len(issues) == 0,
                        size="sm",
                        style={"cursor": "pointer" if issues else "default"},
                        **{"aria-label": "Chọn tất cả chênh lệch"},
                    )
                ),
                w=44,
                style={
                    **th_style,
                    "width": "44px",
                    "minWidth": "44px",
                    "maxWidth": "44px",
                    "textAlign": "center",
                    "verticalAlign": "middle",
                    "padding": "0 8px",
                },
            )
        )

    headers.extend(
        [
            dmc.TableTh("Khóa đối soát", style={**th_style, "minWidth": "160px", "whiteSpace": "nowrap"}),
            dmc.TableTh("Template & Profile", style={**th_style, "minWidth": "180px", "whiteSpace": "nowrap"}),
            dmc.TableTh("Trạng thái xử lý", style={**th_style, "minWidth": "140px", "whiteSpace": "nowrap"}),
            dmc.TableTh("Nguyên nhân", style={**th_style, "minWidth": "150px", "whiteSpace": "nowrap"}),
            dmc.TableTh("Người xử lý", style={**th_style, "minWidth": "140px", "whiteSpace": "nowrap"}),
            dmc.TableTh("Lần đầu / Gần nhất", style={**th_style, "minWidth": "130px", "whiteSpace": "nowrap"}),
            dmc.TableTh("Thao tác", style={**th_style, "minWidth": "90px", "textAlign": "center", "whiteSpace": "nowrap"}),
        ]
    )

    tbody_rows = []
    for it in issues:
        i_id = int(it["ID"])
        is_checked = i_id in selected_ids

        tds = []
        if can_edit:
            tds.append(
                dmc.TableTd(
                    dmc.Center(
                        dmc.Checkbox(
                            id={"type": "issues-row-select", "index": i_id},
                            checked=is_checked,
                            size="sm",
                            style={"cursor": "pointer"},
                            **{"aria-label": f"Chọn chênh lệch #{i_id}"},
                        )
                    ),
                    w=44,
                    style={
                        "width": "44px",
                        "minWidth": "44px",
                        "maxWidth": "44px",
                        "textAlign": "center",
                        "verticalAlign": "middle",
                        "padding": "0 8px",
                    },
                )
            )

        # Khóa đối soát
        tds.append(
            dmc.TableTd(
                dmc.Text(it.get("KEY_TEXT", "—"), fw=600, className="rh-code", size="sm"),
                style={"whiteSpace": "nowrap", "verticalAlign": "middle"},
            )
        )

        # Template & Profile
        tmpl_label = (
            f"{it.get('TEMPLATE_CODE') or it.get('TEMPLATE_NAME') or '—'} · {it.get('PROFILE_CODE') or 'DEFAULT'}"
        )
        tds.append(
            dmc.TableTd(
                dmc.Text(tmpl_label, size="sm"),
                style={"whiteSpace": "nowrap", "verticalAlign": "middle"},
            )
        )

        # Trạng thái xử lý (+ badge phê duyệt nhiều cấp khi approval_state != NONE)
        st = str(it.get("STATUS", "OPEN"))
        app_badge = _render_issue_approval_badge(it.get("approval_state") or it.get("APPROVAL_STATE"))
        st_cell: Any = (
            dmc.Group([status_chip(st), app_badge], gap=6, wrap="nowrap")
            if app_badge is not None
            else status_chip(st)
        )
        tds.append(
            dmc.TableTd(
                st_cell,
                style={"whiteSpace": "nowrap", "verticalAlign": "middle"},
            )
        )

        # Nguyên nhân
        reason_label = it.get("REASON_LABEL") or it.get("REASON_CODE") or "—"
        tds.append(
            dmc.TableTd(
                dmc.Text(reason_label, size="sm"),
                style={"whiteSpace": "nowrap", "verticalAlign": "middle"},
            )
        )

        # Người xử lý
        assignee_label = it.get("ASSIGNEE_NAME") or (
            f"@{it.get('ASSIGNEE_USERNAME')}" if it.get("ASSIGNEE_USERNAME") else "—"
        )
        tds.append(
            dmc.TableTd(
                dmc.Text(assignee_label, size="sm", className="rh-code" if it.get("ASSIGNEE_USERNAME") else None),
                style={"whiteSpace": "nowrap", "verticalAlign": "middle"},
            )
        )

        # Lần đầu / Gần nhất
        runs_label = f"#{it.get('FIRST_RUN_ID', '—')} / #{it.get('LAST_RUN_ID', '—')}"
        tds.append(
            dmc.TableTd(
                dmc.Text(runs_label, size="sm", className="rh-code", c="dimmed"),
                style={"whiteSpace": "nowrap", "verticalAlign": "middle"},
            )
        )

        # Thao tác
        action_btn = button_subtle(
            "Xử lý",
            id={"type": "issues-row-action", "index": i_id},
            size="xs",
            icon="lucide:pencil",
        )
        tds.append(
            dmc.TableTd(
                dmc.Group([action_btn], justify="flex-end"),
                style={"whiteSpace": "nowrap", "verticalAlign": "middle"},
            )
        )

        tbody_rows.append(
            dmc.TableTr(
                tds,
                style={
                    "backgroundColor": "var(--mantine-color-blue-light)" if is_checked else "transparent",
                },
            )
        )

    # Thanh thống kê ở chân bảng
    pagination_bar = dmc.Group(
        justify="space-between",
        align="center",
        p="xs",
        style={"borderTop": "1px solid var(--line)"},
        children=[
            dmc.Text(
                f"Hiển thị {len(issues)} chênh lệch",
                size="xs",
                c="dimmed",
                fw=500,
            ),
        ],
    )

    return dmc.Card(
        [
            dmc.TableScrollContainer(
                minWidth=1100,
                style={"height": "100%", "overflow": "auto"},
                children=dmc.Table(
                    [
                        dmc.TableThead(dmc.TableTr(headers)),
                        dmc.TableTbody(tbody_rows),
                    ],
                    striped=False,
                    highlightOnHover=True,
                    withTableBorder=False,
                    withColumnBorders=False,
                    verticalSpacing="xs",
                    style={"fontSize": "13px"},
                ),
            ),
            pagination_bar,
        ],
        withBorder=True,
        padding=0,
        radius="sm",
        style={"flex": 1, "minHeight": 0, "display": "flex", "flexDirection": "column", "overflow": "hidden"},
    )


def layout(issue_id: str | int | None = None, **kwargs: Any) -> Any:
    """Layout chính màn hình Xử lý chênh lệch (Screen09)."""
    ctx = get_current_ctx()
    if ctx is None:
        return html.Div(
            [
                dcc.Location(id="issues-forbidden-redirect", href="/forbidden"),
                alert_box("Bạn cần đăng nhập để truy cập màn hình này.", tone="crit"),
            ]
        )

    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            [
                dcc.Location(id="issues-forbidden-redirect", href=gate),
                alert_box("Bạn không có quyền truy cập màn hình này.", tone="crit"),
            ]
        )

    can_edit = has_role(ctx, "ADMIN", "OPERATOR", "TEMPLATE_OWNER")

    # Nạp danh sách Template và Assignees
    tmpl_res = list_templates(ctx)
    templates = tmpl_res.data if tmpl_res.ok and tmpl_res.data else []

    assignees_res = list_assignees(ctx)
    assignees = assignees_res.data if assignees_res.ok and assignees_res.data else []

    reasons_res = list_reasons(ctx)
    reasons = reasons_res.data if reasons_res.ok and reasons_res.data else []

    # Danh mục cho modal/drawer: trạng thái đọc từ lookup ISSUE_STATUS
    # (task 87), rỗng/lỗi → fallback 4 trạng thái mặc định.
    status_options = _lookup_status_options(ctx)
    reason_options = [{"value": r["CODE"], "label": r["LABEL"]} for r in reasons]
    assignee_options = [
        {"value": str(u["ID"]), "label": f"{u['FULL_NAME'] or u['USERNAME']} (@{u['USERNAME']})"} for u in assignees
    ]

    # Danh sách lần chạy cho bộ lọc (task 87, D4): tối đa 100 run mới nhất;
    # lỗi → Select chỉ còn "Tất cả", trang không vỡ.
    runs_res = list_runs(ctx, RunListFilter(page=1, page_size=100))
    runs = runs_res.data.get("items", []) if runs_res.ok and runs_res.data else []

    pending_cnt = _count_pending_issues_for_user(ctx)

    # Deep-link ?issue_id=<id> (từ Chuông / Email / Chat thông báo phê duyệt)
    initial_issue_id = _parse_issue_id_param(issue_id if issue_id is not None else kwargs.get("issue_id"))
    init_issue: dict[str, Any] | None = None
    if initial_issue_id is not None:
        init_res = get_issue(ctx, issue_id=initial_issue_id)
        if init_res.ok and isinstance(init_res.data, dict):
            init_issue = init_res.data

    drawer_opened = init_issue is not None
    init_header = _render_drawer_header_info(init_issue) if init_issue is not None else None
    init_status = str(init_issue.get("STATUS", "OPEN")) if init_issue is not None else "OPEN"
    init_reason = init_issue.get("REASON_CODE") if init_issue is not None else None
    init_assignee = (
        str(init_issue["ASSIGNEE_ID"])
        if init_issue is not None and init_issue.get("ASSIGNEE_ID")
        else None
    )
    init_note = (init_issue.get("NOTE") or "") if init_issue is not None else ""
    init_drawer_id = int(init_issue["ID"]) if init_issue is not None else None
    init_app = _compute_issue_approval_ui_state(init_issue, can_edit=can_edit)

    approval_history_modal = dmc.Modal(
        id="issues-approval-history-modal",
        title="Sơ đồ luồng phê duyệt và lịch sử vòng duyệt",
        opened=False,
        size="min(1120px, 92vw)",
        centered=True,
        children=[
            html.Div(id="issues-approval-history-content"),
        ],
    )

    approval_action_modal = dmc.Modal(
        id="issues-approval-action-modal",
        title="Xác nhận thao tác phê duyệt",
        opened=False,
        size="md",
        centered=True,
        children=[
            dmc.Stack(
                [
                    html.Div(id="issues-approval-action-content"),
                    dmc.Textarea(
                        id="issues-approval-action-comment",
                        label="Ghi chú / Lý do",
                        placeholder="Nhập ghi chú hoặc lý do xử lý...",
                        minRows=3,
                        autosize=True,
                        size="xs",
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Hủy",
                                id="issues-approval-action-cancel",
                                variant="default",
                                size="xs",
                            ),
                            dmc.Button(
                                "Xác nhận",
                                id="issues-approval-action-confirm",
                                size="xs",
                                color="teal",
                                leftSection=DashIconify(icon="lucide:check", width=14),
                            ),
                        ],
                        justify="flex-end",
                        gap="xs",
                    ),
                ],
                gap="sm",
            )
        ],
    )

    return dmc.Box(
        [
            # Stores lưu trạng thái UI
            dcc.Store(id="issues-selected-store", data=[]),
            dcc.Store(id="issues-reload-trigger", data=0),
            dcc.Store(id="issues-approval-refresh-trigger", data=0),
            dcc.Store(id="issues-approval-timeline-store", data=init_app["timeline_store"]),
            dcc.Store(id="issues-approval-pending-action", data=None),
            # Header
            html.Div(id="issues-header-container", children=render_header({})),
            # KPI Cards
            html.Div(id="issues-kpi-container", children=render_kpi_cards({})),
            # Filter bar
            render_filter_bar(
                templates,
                assignees,
                status_options=status_options,
                runs=runs,
                pending_my_approval_count=pending_cnt,
            ),
            # Thanh hành động hàng loạt (khi có chọn dòng)
            html.Div(id="issues-bulk-bar-container"),
            html.Div(id="issues-bulk-feedback"),
            # Bảng dữ liệu chênh lệch
            html.Div(
                id="issues-table-container",
                style={"flex": 1, "minHeight": 0, "display": "flex", "flexDirection": "column", "overflow": "hidden"},
                children=dmc.Center(dmc.Loader(size="md", my="xl")),
            ),
            # Drawer cập nhật issue đơn lẻ
            drawer_right(
                id="issues-edit-drawer",
                title="Cập nhật xử lý chênh lệch",
                opened=drawer_opened,
                size=640,
                children=dmc.Stack(
                    [
                        html.Div(id="issues-drawer-header-info", children=init_header),
                        html.Div(id="issues-approval-tracker-wrap", children=init_app["tracker_ui"]),
                        dmc.Select(
                            id="issues-drawer-status",
                            label="Trạng thái",
                            data=status_options,
                            value=init_status,
                            disabled=init_app["inputs_disabled"],
                        ),
                        dmc.Select(
                            id="issues-drawer-reason",
                            label="Nguyên nhân chênh lệch",
                            placeholder="Chọn nguyên nhân",
                            data=reason_options,
                            value=init_reason,
                            clearable=True,
                            disabled=init_app["inputs_disabled"],
                        ),
                        dmc.Select(
                            id="issues-drawer-assignee",
                            label="Người xử lý",
                            placeholder="Chọn người được giao",
                            data=assignee_options,
                            value=init_assignee,
                            clearable=True,
                            disabled=init_app["inputs_disabled"],
                        ),
                        dmc.Textarea(
                            id="issues-drawer-note",
                            label="Ghi chú giải trình",
                            placeholder="Nhập ghi chú chi tiết...",
                            value=init_note,
                            minRows=3,
                            disabled=init_app["inputs_disabled"],
                        ),
                        dcc.Store(id="issues-drawer-issue-id", data=init_drawer_id),
                        html.Div(id="issues-drawer-feedback"),
                        dmc.Group(
                            [
                                button_primary(
                                    "Lưu xử lý",
                                    id="issues-drawer-save-btn",
                                    icon="lucide:save",
                                    disabled=init_app["inputs_disabled"],
                                    size="xs",
                                    className="" if can_edit else "ocr-hidden",
                                ),
                                html.Div(
                                    id="issues-approval-action-bar",
                                    className=(
                                        "ocr-approval-inline-group"
                                        if init_app["show_approval_bar"]
                                        else "ocr-hidden"
                                    ),
                                    children=[
                                        dmc.Group(
                                            [
                                                html.Span(
                                                    "|",
                                                    id="issues-approval-toolbar-sep",
                                                    className=(
                                                        "ocr-toolbar-sep"
                                                        if init_app["show_sep"]
                                                        else "ocr-hidden"
                                                    ),
                                                    role="separator",
                                                ),
                                                dmc.Button(
                                                    init_app["submit_label"],
                                                    id="issues-btn-approval-submit",
                                                    size="xs",
                                                    leftSection=DashIconify(icon="lucide:send", width=14),
                                                    className="" if init_app["can_submit"] else "ocr-hidden",
                                                ),
                                                dmc.Button(
                                                    "Thu hồi trình",
                                                    id="issues-btn-approval-recall",
                                                    size="xs",
                                                    variant="default",
                                                    leftSection=DashIconify(icon="lucide:undo-2", width=14),
                                                    className="" if init_app["can_recall"] else "ocr-hidden",
                                                ),
                                                dmc.Button(
                                                    init_app["approve_label"],
                                                    id="issues-btn-approval-approve",
                                                    size="xs",
                                                    color="teal",
                                                    leftSection=DashIconify(icon="lucide:check-circle-2", width=14),
                                                    className="" if init_app["can_act"] else "ocr-hidden",
                                                ),
                                                dmc.Button(
                                                    "Trả về sửa",
                                                    id="issues-btn-approval-sendback",
                                                    size="xs",
                                                    color="orange",
                                                    variant="light",
                                                    leftSection=DashIconify(icon="lucide:corner-up-left", width=14),
                                                    className="" if init_app["can_act"] else "ocr-hidden",
                                                ),
                                                dmc.Button(
                                                    "Từ chối",
                                                    id="issues-btn-approval-reject",
                                                    size="xs",
                                                    color="red",
                                                    variant="light",
                                                    leftSection=DashIconify(icon="lucide:x-circle", width=14),
                                                    className="" if init_app["can_act"] else "ocr-hidden",
                                                ),
                                                dmc.Button(
                                                    "Quy trình duyệt",
                                                    id="issues-btn-open-workflow-modal",
                                                    size="xs",
                                                    variant="subtle",
                                                    color="blue",
                                                    leftSection=DashIconify(icon="lucide:git-branch", width=14),
                                                    className="" if init_app["show_workflow_btn"] else "ocr-hidden",
                                                ),
                                                html.Div(
                                                    id="issues-approval-mc-notice",
                                                    children=init_app["mc_notice_ui"],
                                                ),
                                            ],
                                            gap="xs",
                                            wrap="wrap",
                                            align="center",
                                        )
                                    ],
                                ),
                            ],
                            justify="flex-end",
                            align="center",
                            gap="xs",
                            wrap="wrap",
                            mt="sm",
                        ),
                    ],
                    gap="sm",
                ),
            ),
            approval_history_modal,
            approval_action_modal,
        ],
        style={
            "height": "100%",
            "display": "flex",
            "flexDirection": "column",
            "overflow": "hidden",
            "padding": "12px 16px",
            "gap": "8px",
        },
    )


@callback(
    Output("issues-header-container", "children"),
    Output("issues-kpi-container", "children"),
    Output("issues-table-container", "children"),
    Input("issues-filter-template", "value"),
    Input("issues-filter-run", "value"),
    Input("issues-filter-status", "value"),
    Input("issues-filter-assignee", "value"),
    Input("issues-filter-search", "value"),
    Input("issues-filter-pending-me", "checked"),
    Input("issues-refresh-btn", "n_clicks"),
    Input("issues-reload-trigger", "data"),
    State("issues-selected-store", "data"),
)
def update_issues_view(
    tmpl_val: str | None,
    run_val: str | None = None,
    st_val: str | None = None,
    assignee_val: str | None = None,
    search_val: str | None = None,
    pending_me_only: bool | None = False,
    _refresh: int | None = None,
    _trigger: int | None = None,
    selected_ids: list[int] | None = None,
) -> tuple[Any, Any, Any]:
    """Cập nhật dữ liệu bảng và thẻ KPI khi người dùng thay đổi bộ lọc hoặc bấm Làm mới."""
    ctx = get_current_ctx()
    if ctx is None:
        return dash.no_update, dash.no_update, dash.no_update

    t_id = int(tmpl_val) if tmpl_val and tmpl_val != "ALL" and tmpl_val.isdigit() else None
    run_id = int(run_val) if run_val and run_val != "ALL" and run_val.isdigit() else None
    st = st_val if st_val and st_val != "ALL" else None

    ass_id = None
    unassigned_only = assignee_val == "UNASSIGNED"
    if assignee_val and assignee_val != "ALL" and not unassigned_only:
        if assignee_val.isdigit():
            ass_id = int(assignee_val)

    res = list_issues(
        ctx,
        template_id=t_id,
        status=st,
        assignee_id=ass_id,
        unassigned_only=unassigned_only,
        run_id=run_id,
        search=search_val.strip() if search_val else None,
        page=1,
        page_size=200 if pending_me_only else 100,
    )

    if not res.ok:
        err_ui = alert_box(f"Không tải được danh sách chênh lệch: {res.message}", tone="crit")
        return dash.no_update, dash.no_update, err_ui

    data = res.data or {}
    kpis = data.get("kpis", {})
    items = list(data.get("items", []))

    if pending_me_only:
        pending_res = list_pending_for_user(ctx, entity_type="ISSUE")
        if pending_res.ok and isinstance(pending_res.data, list):
            pending_ids = {
                int(r["entity_id"])
                for r in pending_res.data
                if isinstance(r, dict) and r.get("entity_id") is not None
            }
            items = [it for it in items if int(it["ID"]) in pending_ids]
        else:
            items = []

    header_ui = render_header(kpis)
    kpi_ui = render_kpi_cards(kpis)

    can_edit = has_role(ctx, "ADMIN", "OPERATOR", "TEMPLATE_OWNER")
    table_ui = render_issues_table(items, selected_ids or [], can_edit=can_edit)

    return header_ui, kpi_ui, table_ui


@callback(
    Output("issues-filter-pending-me", "children"),
    Output("issues-filter-pending-me", "color"),
    Input("issues-refresh-btn", "n_clicks"),
    Input("issues-reload-trigger", "data"),
    prevent_initial_call=True,
)
def refresh_pending_me_chip(
    _refresh: int | None = None,
    _trigger: int | None = None,
) -> tuple[Any, Any]:
    """Cập nhật số lượng chênh lệch đang chờ chính người dùng phê duyệt trên nút lọc nhanh."""
    ctx = get_current_ctx()
    if ctx is None:
        return dash.no_update, dash.no_update
    cnt = _count_pending_issues_for_user(ctx)
    return f"Chờ tôi duyệt ({cnt})", ("orange" if cnt > 0 else "gray")


@callback(
    Output("issues-selected-store", "data"),
    Input("issues-select-all", "checked"),
    Input({"type": "issues-row-select", "index": ALL}, "checked"),
    State({"type": "issues-row-select", "index": ALL}, "id"),
    State("issues-selected-store", "data"),
    prevent_initial_call=True,
)
def handle_selection(
    select_all_checked: bool | None,
    row_checked_list: list[bool | None],
    row_ids: list[dict[str, Any]],
    current_selected: list[int] | None,
) -> list[int]:
    """Cập nhật danh sách ID các dòng được chọn (chọn tất cả hoặc chọn lẻ)."""
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered:
        return current_selected or []

    trigger_prop = ctx_dash.triggered[0]["prop_id"]

    if trigger_prop.startswith("issues-select-all"):
        if select_all_checked:
            return [int(item["index"]) for item in row_ids]
        return []

    # Chọn đơn lẻ
    selected: list[int] = []
    for checked, r_id in zip(row_checked_list, row_ids, strict=False):
        if checked:
            selected.append(int(r_id["index"]))
    return selected


@callback(
    Output("issues-bulk-bar-container", "children"),
    Input("issues-selected-store", "data"),
)
def render_bulk_action_bar(selected_ids: list[int] | None) -> Any:
    """Hiển thị thanh công cụ hàng loạt khi có dòng được chọn."""
    if not selected_ids:
        _set_bulk_feedback(None)
        return html.Div()

    ctx = get_current_ctx()
    if ctx is None:
        return html.Div()

    reasons_res = list_reasons(ctx)
    reasons = reasons_res.data if reasons_res.ok and reasons_res.data else []

    assignees_res = list_assignees(ctx)
    assignees = assignees_res.data if assignees_res.ok and assignees_res.data else []

    status_options = _lookup_status_options(ctx)
    reason_options = [{"value": r["CODE"], "label": r["LABEL"]} for r in reasons]
    assignee_options = [
        {"value": str(u["ID"]), "label": f"{u['FULL_NAME'] or u['USERNAME']} (@{u['USERNAME']})"} for u in assignees
    ]

    return alert_box(
        title=f"Đã chọn {len(selected_ids)} dòng chênh lệch",
        tone="info",
        message=dmc.Group(
            [
                dmc.Select(
                    id="issues-bulk-reason",
                    placeholder="Nguyên nhân",
                    data=reason_options,
                    clearable=True,
                    style={"width": 220},
                ),
                dmc.Select(
                    id="issues-bulk-assignee",
                    placeholder="Giao cho",
                    data=assignee_options,
                    clearable=True,
                    style={"width": 200},
                ),
                dmc.Select(
                    id="issues-bulk-status",
                    placeholder="Trạng thái",
                    data=status_options,
                    clearable=True,
                    style={"width": 180},
                ),
                button_primary("Áp dụng hàng loạt", id="issues-bulk-apply-btn", size="sm"),
            ],
            gap="xs",
            mt="xs",
        ),
    )


@callback(
    Output("issues-reload-trigger", "data", allow_duplicate=True),
    Output("issues-selected-store", "data", allow_duplicate=True),
    Input("issues-bulk-apply-btn", "n_clicks"),
    State("issues-selected-store", "data"),
    State("issues-bulk-reason", "value"),
    State("issues-bulk-assignee", "value"),
    State("issues-bulk-status", "value"),
    prevent_initial_call=True,
)
def handle_bulk_apply(
    n_clicks: int | None,
    selected_ids: list[int] | None,
    reason_code: str | None,
    assignee_val: str | None,
    status_val: str | None,
) -> tuple[Any, Any]:
    """Áp dụng cập nhật trạng thái/nguyên nhân/người xử lý hàng loạt cho các dòng đã chọn."""
    if not n_clicks or not selected_ids:
        return dash.no_update, dash.no_update

    ctx = get_current_ctx()
    if ctx is None:
        return dash.no_update, dash.no_update

    ass_id = int(assignee_val) if assignee_val and assignee_val.isdigit() else None

    res = bulk_update_issues_by_ids(
        ctx,
        issue_ids=selected_ids,
        reason_code=reason_code,
        assignee_id=ass_id,
        status=status_val,
    )
    if not res.ok:
        _set_bulk_feedback(
            alert_box(
                _clean_msg(res.message or "Không thể cập nhật hàng loạt."),
                tone="crit",
            )
        )
        return dash.no_update, dash.no_update

    _set_bulk_feedback(None)
    return int(time.time()), []


@callback(
    Output("issues-edit-drawer", "opened"),
    Output("issues-drawer-header-info", "children"),
    Output("issues-drawer-status", "value"),
    Output("issues-drawer-reason", "value"),
    Output("issues-drawer-assignee", "value"),
    Output("issues-drawer-note", "value"),
    Output("issues-drawer-issue-id", "data"),
    Output("issues-drawer-feedback", "children"),
    Input({"type": "issues-row-action", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def open_issue_edit_drawer(
    clicks: list[int | None],
) -> tuple[bool, Any, str, str | None, str | None, str | None, int | None, Any]:
    """Mở Drawer chỉnh sửa chi tiết khi bấm nút 'Xử lý' trên dòng."""
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not any(clicks):
        return False, dash.no_update, "OPEN", None, None, None, None, None

    trigger_prop = ctx_dash.triggered[0]["prop_id"]
    row_meta = json.loads(trigger_prop.split(".")[0])
    issue_id = int(row_meta["index"])

    ctx = get_current_ctx()
    if ctx is None:
        return False, dash.no_update, "OPEN", None, None, None, None, None

    res = get_issue(ctx, issue_id=issue_id)
    if not res.ok or not res.data:
        return False, dash.no_update, "OPEN", None, None, None, None, None

    iss = res.data
    st = str(iss.get("STATUS", "OPEN"))
    r_code = iss.get("REASON_CODE")
    ass_id_str = str(iss["ASSIGNEE_ID"]) if iss.get("ASSIGNEE_ID") else None
    note_val = iss.get("NOTE") or ""

    hdr = _render_drawer_header_info(iss)

    return True, hdr, st, r_code, ass_id_str, note_val, issue_id, None


@callback(
    Output("issues-edit-drawer", "opened", allow_duplicate=True),
    Output("issues-drawer-header-info", "children", allow_duplicate=True),
    Output("issues-drawer-status", "value", allow_duplicate=True),
    Output("issues-drawer-reason", "value", allow_duplicate=True),
    Output("issues-drawer-assignee", "value", allow_duplicate=True),
    Output("issues-drawer-note", "value", allow_duplicate=True),
    Output("issues-drawer-issue-id", "data", allow_duplicate=True),
    Output("issues-drawer-feedback", "children", allow_duplicate=True),
    Input("app-location", "search"),
    State("app-location", "pathname"),
    State("issues-drawer-issue-id", "data"),
    State("issues-edit-drawer", "opened"),
    prevent_initial_call=True,
)
def open_issue_drawer_from_url(
    search: str | None,
    pathname: str | None,
    current_issue_id: int | None,
    is_opened: bool | None,
) -> tuple[Any, ...]:
    """Tự động mở Drawer chi tiết Issue khi URL có tham số ?issue_id=<id>."""
    if pathname and pathname.rstrip("/") != "/issues":
        return (dash.no_update,) * 8
    parsed_id = _parse_issue_id_from_search(search)
    if parsed_id is None:
        return (dash.no_update,) * 8
    if is_opened and current_issue_id is not None and int(current_issue_id) == parsed_id:
        return (dash.no_update,) * 8

    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 8

    res = get_issue(ctx, issue_id=parsed_id)
    if not res.ok or not res.data:
        return (dash.no_update,) * 8

    iss = res.data
    st = str(iss.get("STATUS", "OPEN"))
    r_code = iss.get("REASON_CODE")
    ass_id_str = str(iss["ASSIGNEE_ID"]) if iss.get("ASSIGNEE_ID") else None
    note_val = iss.get("NOTE") or ""
    hdr = _render_drawer_header_info(iss)

    return True, hdr, st, r_code, ass_id_str, note_val, parsed_id, None


@callback(
    Output("issues-drawer-header-info", "children", allow_duplicate=True),
    Output("issues-drawer-status", "value", allow_duplicate=True),
    Output("issues-approval-tracker-wrap", "children"),
    Output("issues-approval-timeline-store", "data"),
    Output("issues-drawer-status", "disabled"),
    Output("issues-drawer-reason", "disabled"),
    Output("issues-drawer-assignee", "disabled"),
    Output("issues-drawer-note", "disabled"),
    Output("issues-drawer-save-btn", "disabled"),
    Output("issues-approval-action-bar", "className"),
    Output("issues-approval-toolbar-sep", "className"),
    Output("issues-btn-approval-submit", "className"),
    Output("issues-btn-approval-submit", "children"),
    Output("issues-btn-approval-recall", "className"),
    Output("issues-btn-approval-approve", "className"),
    Output("issues-btn-approval-approve", "children"),
    Output("issues-btn-approval-sendback", "className"),
    Output("issues-btn-approval-reject", "className"),
    Output("issues-btn-open-workflow-modal", "className"),
    Output("issues-approval-mc-notice", "children"),
    Input("issues-drawer-issue-id", "data"),
    Input("issues-approval-refresh-trigger", "data"),
    Input("issues-reload-trigger", "data"),
    Input("issues-edit-drawer", "opened"),
    prevent_initial_call=True,
)
def sync_issue_drawer_approval(
    issue_id: int | None,
    _approval_trigger: int | None = None,
    _reload_trigger: int | None = None,
    drawer_opened: bool | None = True,
) -> tuple[Any, ...]:
    """Đồng bộ Approval Tracker, trạng thái khóa chỉnh sửa và nhóm nút phê duyệt trong Issue Drawer."""
    if not drawer_opened:
        return (dash.no_update,) * 20

    ctx = get_current_ctx()
    if ctx is None:
        return (dash.no_update,) * 20

    can_edit = has_role(ctx, "ADMIN", "OPERATOR", "TEMPLATE_OWNER")
    if not issue_id:
        empty_app = _compute_issue_approval_ui_state(None, can_edit=can_edit)
        return (
            dash.no_update,
            dash.no_update,
            empty_app["tracker_ui"],
            empty_app["timeline_store"],
            empty_app["inputs_disabled"],
            empty_app["inputs_disabled"],
            empty_app["inputs_disabled"],
            empty_app["inputs_disabled"],
            empty_app["inputs_disabled"],
            "ocr-hidden",
            "ocr-hidden",
            "ocr-hidden",
            empty_app["submit_label"],
            "ocr-hidden",
            "ocr-hidden",
            empty_app["approve_label"],
            "ocr-hidden",
            "ocr-hidden",
            "ocr-hidden",
            [],
        )

    res = get_issue(ctx, issue_id=int(issue_id))
    if not res.ok or not isinstance(res.data, dict):
        return (dash.no_update,) * 20

    iss = res.data
    app = _compute_issue_approval_ui_state(iss, can_edit=can_edit)
    hdr = _render_drawer_header_info(iss)
    st = str(iss.get("STATUS", "OPEN"))
    disabled = bool(app["inputs_disabled"])

    return (
        hdr,
        st,
        app["tracker_ui"],
        app["timeline_store"],
        disabled,
        disabled,
        disabled,
        disabled,
        disabled,
        "ocr-approval-inline-group" if app["show_approval_bar"] else "ocr-hidden",
        "ocr-toolbar-sep" if app["show_sep"] else "ocr-hidden",
        "" if app["can_submit"] else "ocr-hidden",
        app["submit_label"],
        "" if app["can_recall"] else "ocr-hidden",
        "" if app["can_act"] else "ocr-hidden",
        app["approve_label"],
        "" if app["can_act"] else "ocr-hidden",
        "" if app["can_act"] else "ocr-hidden",
        "" if app["show_workflow_btn"] else "ocr-hidden",
        app["mc_notice_ui"],
    )


@callback(
    Output("issues-drawer-feedback", "children", allow_duplicate=True),
    Output("issues-reload-trigger", "data", allow_duplicate=True),
    Input("issues-drawer-save-btn", "n_clicks"),
    State("issues-drawer-issue-id", "data"),
    State("issues-drawer-status", "value"),
    State("issues-drawer-reason", "value"),
    State("issues-drawer-assignee", "value"),
    State("issues-drawer-note", "value"),
    prevent_initial_call=True,
)
def save_issue_detail(
    n_clicks: int | None,
    issue_id: int | None,
    status_val: str | None,
    reason_code: str | None,
    assignee_val: str | None,
    note_val: str | None,
) -> tuple[Any, Any]:
    """Lưu thông tin cập nhật của một Issue từ Drawer."""
    if not n_clicks or not issue_id:
        return dash.no_update, dash.no_update

    ctx = get_current_ctx()
    if ctx is None:
        return alert_box("Phiên làm việc hết hạn. Vui lòng đăng nhập lại.", tone="crit"), dash.no_update

    ass_id = int(assignee_val) if assignee_val and assignee_val.isdigit() else None

    res = update_issue_by_id(
        ctx,
        issue_id=issue_id,
        reason_code=reason_code,
        assignee_id=ass_id,
        status=status_val,
        note=note_val,
    )

    if not res.ok:
        return alert_box(f"Lỗi cập nhật: {_clean_msg(res.message or '')}", tone="crit"), dash.no_update

    return alert_box("Đã lưu cập nhật xử lý chênh lệch.", tone="ok"), int(time.time())


@callback(
    Output("issues-drawer-feedback", "children", allow_duplicate=True),
    Output("issues-approval-refresh-trigger", "data"),
    Output("issues-reload-trigger", "data", allow_duplicate=True),
    Input("issues-btn-approval-submit", "n_clicks"),
    State("issues-drawer-issue-id", "data"),
    State("issues-drawer-note", "value"),
    State("issues-approval-refresh-trigger", "data"),
    State("issues-reload-trigger", "data"),
    running=[(Output("issues-btn-approval-submit", "loading"), True, False)],
    prevent_initial_call=True,
)
def handle_issue_approval_submit(
    n_clicks: int | None,
    issue_id: int | None,
    note_val: str | None,
    app_seq: int | None = 0,
    reload_seq: int | None = 0,
) -> tuple[Any, Any, Any]:
    """Trình phê duyệt (hoặc trình lại vòng mới sau khi bị trả về sửa) cho bản ghi chênh lệch."""
    if not n_clicks:
        return dash.no_update, dash.no_update, dash.no_update
    ctx = get_current_ctx()
    if ctx is None:
        return alert_box("Phiên đăng nhập đã hết hạn.", tone="crit"), dash.no_update, dash.no_update
    if not issue_id:
        return alert_box("Vui lòng chọn chênh lệch trước khi trình phê duyệt.", tone="warn"), dash.no_update, dash.no_update

    res = submit_for_approval(
        ctx,
        "ISSUE",
        int(issue_id),
        note=(note_val or "").strip() or None,
    )
    if not res.ok or not isinstance(res.data, dict):
        return (
            alert_box(_clean_msg(res.message or "Không thể trình phê duyệt chênh lệch."), tone="crit"),
            dash.no_update,
            dash.no_update,
        )

    inst = res.data.get("instance") or {}
    if str(inst.get("status") or "").upper() == "APPROVED":
        msg = "Đã trình và hoàn tất phê duyệt tự động (toàn bộ cấp duyệt thỏa điều kiện bỏ qua)."
    else:
        round_no = inst.get("round_no", 1)
        step_no = inst.get("current_step_no", 1)
        msg = f"Đã trình phê duyệt thành công (Vòng {round_no}, chờ duyệt Cấp {step_no})."

    next_reload = max(int(time.time()), int(reload_seq or 0) + 1)
    return alert_box(msg, tone="ok"), int(app_seq or 0) + 1, next_reload


@callback(
    Output("issues-approval-action-modal", "opened"),
    Output("issues-approval-action-modal", "title"),
    Output("issues-approval-action-content", "children"),
    Output("issues-approval-action-comment", "value"),
    Output("issues-approval-action-comment", "label"),
    Output("issues-approval-action-comment", "withAsterisk"),
    Output("issues-approval-action-comment", "placeholder"),
    Output("issues-approval-action-confirm", "children"),
    Output("issues-approval-action-confirm", "color"),
    Output("issues-approval-pending-action", "data"),
    Input("issues-btn-approval-approve", "n_clicks"),
    Input("issues-btn-approval-sendback", "n_clicks"),
    Input("issues-btn-approval-reject", "n_clicks"),
    Input("issues-btn-approval-recall", "n_clicks"),
    Input("issues-approval-action-cancel", "n_clicks"),
    State("issues-approval-timeline-store", "data"),
    prevent_initial_call=True,
)
def open_or_cancel_issue_approval_action_modal(
    _approve_clicks: int | None,
    _sendback_clicks: int | None,
    _reject_clicks: int | None,
    _recall_clicks: int | None,
    _cancel_clicks: int | None,
    timeline_store: dict[str, Any] | None,
) -> tuple[Any, ...]:
    """Mở Modal xác nhận lý do cho Phê duyệt / Trả về sửa / Từ chối / Thu hồi hoặc đóng khi bấm Hủy."""
    ctx_dash = dash.callback_context
    if not ctx_dash.triggered or not ctx_dash.triggered[0].get("value"):
        return (dash.no_update,) * 10
    prop_id = str(ctx_dash.triggered[0].get("prop_id") or "")
    trig = str(getattr(ctx_dash, "triggered_id", "") or prop_id.split(".")[0])

    if trig == "issues-approval-action-cancel":
        return (
            False,
            dash.no_update,
            [],
            "",
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            None,
        )

    if not isinstance(timeline_store, dict) or not timeline_store.get("issue_id"):
        return (
            False,
            dash.no_update,
            [],
            "",
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            None,
        )

    raw_tl = timeline_store.get("approval_timeline")
    timeline: dict[str, Any] = raw_tl if isinstance(raw_tl, dict) else {}
    raw_inst = timeline.get("instance")
    inst: dict[str, Any] | None = raw_inst if isinstance(raw_inst, dict) else None
    if not inst or not inst.get("id"):
        return (
            False,
            dash.no_update,
            [],
            "",
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            None,
        )

    key_label = str(timeline_store.get("key_text") or f"Chênh lệch #{timeline_store['issue_id']}")
    step_no = timeline.get("current_step_no")
    step_name = str(timeline.get("current_step_name") or "")
    req_override = bool(timeline.get("require_comment_on_approve"))
    step_suffix = f"Cấp {step_no}" if step_no is not None else "cấp hiện tại"
    step_full = f"{step_suffix}: {step_name}" if step_name else step_suffix

    action_code = ""
    title = "Xác nhận thao tác phê duyệt"
    content: Any = []
    label = "Ghi chú / Lý do"
    required = False
    placeholder = "Nhập ghi chú xử lý..."
    confirm_label = "Xác nhận"
    confirm_color = "teal"

    if trig == "issues-btn-approval-approve":
        action_code = "APPROVE"
        title = f"Xác nhận phê duyệt — {step_suffix}"
        required = req_override
        label = "Ghi chú phê duyệt"
        content = dmc.Alert(
            f"Xác nhận phê duyệt chênh lệch {key_label} tại {step_full}.",
            color="teal",
            icon=DashIconify(icon="lucide:check-circle-2", width=16),
            p="xs",
        )
        placeholder = (
            "Nhập ghi chú xác nhận phê duyệt..."
            if req_override
            else "Nhập ghi chú phê duyệt (tùy chọn)..."
        )
        confirm_label = f"Phê duyệt {step_suffix}"
        confirm_color = "teal"
    elif trig == "issues-btn-approval-sendback":
        action_code = "SEND_BACK"
        title = f"Trả về sửa — {step_suffix}"
        required = True
        label = "Lý do trả về sửa"
        content = dmc.Alert(
            f"Trả chênh lệch {key_label} về để kiểm tra và bổ sung giải trình trước khi trình duyệt tiếp.",
            color="orange",
            icon=DashIconify(icon="lucide:corner-up-left", width=16),
            p="xs",
        )
        placeholder = "Nhập rõ nội dung cần chỉnh sửa hoặc bổ sung..."
        confirm_label = "Xác nhận trả về sửa"
        confirm_color = "orange"
    elif trig == "issues-btn-approval-reject":
        action_code = "REJECT"
        title = f"Từ chối phê duyệt — {step_suffix}"
        required = True
        label = "Lý do từ chối"
        content = dmc.Alert(
            f"Từ chối chênh lệch {key_label} sẽ kết thúc phiên phê duyệt hiện tại và chuyển trạng thái xử lý về Mở.",
            color="red",
            icon=DashIconify(icon="lucide:x-circle", width=16),
            p="xs",
        )
        placeholder = "Nhập lý do từ chối..."
        confirm_label = "Xác nhận từ chối"
        confirm_color = "red"
    elif trig == "issues-btn-approval-recall":
        action_code = "RECALL"
        title = "Thu hồi phiên trình phê duyệt"
        required = False
        label = "Lý do thu hồi"
        content = dmc.Alert(
            f"Thu hồi phiên trình phê duyệt hiện tại của chênh lệch {key_label}. Sau khi thu hồi, bạn có thể chỉnh sửa lại nội dung.",
            color="blue",
            icon=DashIconify(icon="lucide:undo-2", width=16),
            p="xs",
        )
        placeholder = "Nhập lý do thu hồi (tùy chọn)..."
        confirm_label = "Xác nhận thu hồi"
        confirm_color = "blue"
    else:
        return (dash.no_update,) * 10

    pending_payload = {
        "action": action_code,
        "instance_id": int(inst["id"]),
        "row_version": int(inst.get("row_version") or 1),
        "step_no": step_no,
        "require_comment": required,
    }
    return (
        True,
        title,
        content,
        "",
        label,
        required,
        placeholder,
        confirm_label,
        confirm_color,
        pending_payload,
    )


@callback(
    Output("issues-approval-action-modal", "opened", allow_duplicate=True),
    Output("issues-approval-action-content", "children", allow_duplicate=True),
    Output("issues-drawer-feedback", "children", allow_duplicate=True),
    Output("issues-approval-refresh-trigger", "data", allow_duplicate=True),
    Output("issues-reload-trigger", "data", allow_duplicate=True),
    Input("issues-approval-action-confirm", "n_clicks"),
    State("issues-approval-pending-action", "data"),
    State("issues-approval-action-comment", "value"),
    State("issues-approval-refresh-trigger", "data"),
    State("issues-reload-trigger", "data"),
    running=[(Output("issues-approval-action-confirm", "loading"), True, False)],
    prevent_initial_call=True,
)
def confirm_issue_approval_action_modal(
    n_clicks: int | None,
    pending: dict[str, Any] | None,
    comment: str | None,
    app_seq: int | None = 0,
    reload_seq: int | None = 0,
) -> tuple[Any, Any, Any, Any, Any]:
    """Thực thi hành động phê duyệt (Phê duyệt / Trả về sửa / Từ chối / Thu hồi) sau khi xác nhận."""
    if not n_clicks:
        return (dash.no_update,) * 5
    ctx = get_current_ctx()
    if ctx is None:
        return (
            False,
            [],
            alert_box("Phiên đăng nhập đã hết hạn.", tone="crit"),
            dash.no_update,
            dash.no_update,
        )
    if not isinstance(pending, dict) or not pending.get("instance_id") or not pending.get("action"):
        return (
            False,
            [],
            alert_box("Không xác định được thao tác phê duyệt cần thực hiện.", tone="warn"),
            dash.no_update,
            dash.no_update,
        )

    action_code = str(pending["action"]).upper()
    instance_id = int(pending["instance_id"])
    comment_clean = (comment or "").strip() or None
    require_comment = bool(pending.get("require_comment"))

    if require_comment and not comment_clean:
        warn_alert = dmc.Alert(
            "Vui lòng nhập lý do hoặc ghi chú bắt buộc trước khi xác nhận.",
            color="red",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
            p="xs",
        )
        return True, warn_alert, dash.no_update, dash.no_update, dash.no_update

    next_reload = max(int(time.time()), int(reload_seq or 0) + 1)

    if action_code == "RECALL":
        res = recall_submission(ctx, instance_id, note=comment_clean)
        if not res.ok:
            err_msg = _clean_msg(res.message or "Không thể thu hồi phiên trình phê duyệt.")
            err_alert = dmc.Alert(
                err_msg,
                color="red",
                icon=DashIconify(icon="lucide:alert-circle", width=16),
                p="xs",
            )
            return True, err_alert, dash.no_update, dash.no_update, dash.no_update
        return (
            False,
            [],
            alert_box("Đã thu hồi phiên trình phê duyệt và mở khóa chỉnh sửa chênh lệch.", tone="ok"),
            int(app_seq or 0) + 1,
            next_reload,
        )

    eff_action: Literal["APPROVE", "SEND_BACK", "REJECT"]
    if action_code == "APPROVE":
        eff_action = "APPROVE"
    elif action_code == "SEND_BACK":
        eff_action = "SEND_BACK"
    elif action_code == "REJECT":
        eff_action = "REJECT"
    else:
        return (
            False,
            [],
            alert_box("Hành động phê duyệt không hợp lệ.", tone="crit"),
            dash.no_update,
            dash.no_update,
        )

    try:
        dto = ApprovalActionDTO(
            action=eff_action,
            comment=comment_clean,
            row_version=int(pending["row_version"]) if pending.get("row_version") is not None else None,
        )
    except ValidationError as exc:
        err_msg = _clean_msg("; ".join(str(e.get("msg") or "") for e in exc.errors()) or "Dữ liệu không hợp lệ.")
        err_alert = dmc.Alert(
            err_msg,
            color="red",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
            p="xs",
        )
        return True, err_alert, dash.no_update, dash.no_update, dash.no_update

    res = act_on_approval_step(ctx, instance_id, dto)
    if not res.ok or not isinstance(res.data, dict):
        err_msg = _clean_msg(res.message or "Không thể thực hiện thao tác phê duyệt.")
        err_alert = dmc.Alert(
            err_msg,
            color="red",
            icon=DashIconify(icon="lucide:alert-circle", width=16),
            p="xs",
        )
        return True, err_alert, dash.no_update, dash.no_update, dash.no_update

    inst = res.data.get("instance") or {}
    inst_status = str(inst.get("status") or "").upper()
    step_no = pending.get("step_no")
    next_step_no = inst.get("current_step_no")

    if eff_action == "APPROVE":
        if inst_status == "APPROVED":
            ok_msg = "Đã hoàn tất phê duyệt chênh lệch ở cấp cuối cùng và chuyển trạng thái sang Đã xử lý."
        elif step_no is not None and next_step_no == step_no:
            ok_msg = f"Đã ghi nhận xác nhận Cấp {step_no}, đang chờ người duyệt đồng thuận còn lại."
        else:
            ok_msg = f"Đã phê duyệt Cấp {step_no}, chuyển tiếp sang Cấp {next_step_no}."
    elif eff_action == "SEND_BACK":
        if inst_status == "IN_PROGRESS" and next_step_no is not None:
            ok_msg = f"Đã trả về Cấp {next_step_no} để xem xét lại."
        else:
            ok_msg = "Đã trả chênh lệch về người trình để kiểm tra và chỉnh sửa lại."
    else:
        ok_msg = "Đã từ chối phê duyệt chênh lệch."

    return (
        False,
        [],
        alert_box(ok_msg, tone="ok"),
        int(app_seq or 0) + 1,
        next_reload,
    )


def _build_issue_approval_history_modal_response(
    issue_id: int | None,
    timeline_store: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    """Dựng nội dung Modal 2 tab (Sơ đồ luồng + Track Log) cho bản ghi chênh lệch."""
    ctx = get_current_ctx()
    if ctx is None:
        return False, "Sơ đồ luồng phê duyệt và lịch sử vòng duyệt", []
    eff_id = (
        int(issue_id)
        if issue_id
        else (
            int(timeline_store["issue_id"])
            if isinstance(timeline_store, dict) and timeline_store.get("issue_id")
            else None
        )
    )
    if not eff_id:
        return (
            True,
            "Quy trình phê duyệt chênh lệch",
            dmc.Alert(
                "Vui lòng chọn một chênh lệch để xem sơ đồ luồng phê duyệt và nhật ký tiến trình từng bước.",
                color="blue",
                icon=DashIconify(icon="lucide:info", width=16),
                p="xs",
            ),
        )
    res = get_entity_approval_timeline(ctx, "ISSUE", eff_id)
    fallback_tl = (
        timeline_store.get("approval_timeline")
        if isinstance(timeline_store, dict) and isinstance(timeline_store.get("approval_timeline"), dict)
        else {}
    )
    timeline = res.data if (res.ok and isinstance(res.data, dict)) else fallback_tl
    key_label = (
        str(timeline_store.get("key_text") or "").strip() if isinstance(timeline_store, dict) else ""
    ) or f"Chênh lệch #{eff_id}"
    return (
        True,
        f"Quy trình phê duyệt & Track Log — {key_label}",
        render_approval_history_modal_content(timeline),
    )


@callback(
    Output("issues-approval-history-modal", "opened"),
    Output("issues-approval-history-modal", "title"),
    Output("issues-approval-history-content", "children"),
    Input("issues-btn-open-workflow-modal", "n_clicks"),
    State("issues-drawer-issue-id", "data"),
    State("issues-approval-timeline-store", "data"),
    prevent_initial_call=True,
)
def open_issue_approval_history_modal_from_btn(
    n_clicks: int | None,
    issue_id: int | None,
    timeline_store: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    """Mở Modal 2 tab Quy trình duyệt & Track Log từ nút tĩnh trên thanh thao tác Drawer."""
    if not n_clicks:
        return dash.no_update, dash.no_update, dash.no_update
    return _build_issue_approval_history_modal_response(issue_id, timeline_store)


@callback(
    Output("issues-approval-history-modal", "opened", allow_duplicate=True),
    Output("issues-approval-history-modal", "title", allow_duplicate=True),
    Output("issues-approval-history-content", "children", allow_duplicate=True),
    Input("issues-approval-open-modal", "n_clicks"),
    State("issues-drawer-issue-id", "data"),
    State("issues-approval-timeline-store", "data"),
    prevent_initial_call=True,
)
def open_issue_approval_history_modal_from_tracker(
    n_clicks: int | None,
    issue_id: int | None,
    timeline_store: dict[str, Any] | None,
) -> tuple[Any, Any, Any]:
    """Mở Modal 2 tab Quy trình duyệt & Track Log từ nút icon trên thanh tracker ngang (CAND-UI-005)."""
    if not n_clicks:
        return dash.no_update, dash.no_update, dash.no_update
    return _build_issue_approval_history_modal_response(issue_id, timeline_store)
