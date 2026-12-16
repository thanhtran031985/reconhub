"""Màn hình Nhật ký chạy AI, Giám sát lỗi Hệ thống & Phiếu báo lỗi Chia team (/ops-incidents — Task 1004)."""

from __future__ import annotations

import json
from typing import Any, cast
from urllib.parse import parse_qs, urlencode

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.engine.bug_workflow import parse_date_opt, today_vn
from app.schemas.ops_incident import (
    VALID_EVENT_TYPES,
    VALID_TICKET_PRIORITIES,
    VALID_TICKET_SOURCES,
    VALID_TICKET_STATUSES,
    OpsSysEventFilterDTO,
    OpsTicketCommentDTO,
    OpsTicketEscalateDTO,
    OpsTicketTriageDTO,
    TicketPriorityLit,
    TicketStatusLit,
)
from app.services.ops_incident import (
    add_ticket_comment,
    escalate_event_to_ticket,
    get_support_attachment_for_download,
    get_support_metadata_options,
    get_system_event_detail,
    list_system_events,
    triage_support_ticket,
)
from app.services.perm import effective_menus, is_admin
from app.ui.components.drawer import drawer_right
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.notification import toast_error, toast_success
from app.ui.components.ops_ticket_view import (
    PRIORITY_META as _PRIORITY_META,
)
from app.ui.components.ops_ticket_view import (
    SOURCE_LABEL as _SOURCE_LABEL,
)
from app.ui.components.ops_ticket_view import (
    STATUS_META as _STATUS_META,
)
from app.ui.components.ops_ticket_view import (
    build_bug_workflow_modals,
    handle_kanban_drop_transition,
    register_bug_workflow_callbacks,
    render_bug_report_dashboard_content,
    render_ticket_detail_card,
    render_tickets_calendar_view,
    render_tickets_kanban_board,
    render_tickets_master_list,
    render_tickets_table_view,
)
from app.ui.components.ops_ticket_view import (
    meta_badge as _meta_badge,
)
from app.ui.formatters import format_short_dt

MENU_CODE = "ops_incidents"

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/ops-incidents",
        title="Nhật ký & Xử lý lỗi — ReconHub",
        name="Nhật ký & Xử lý lỗi",
    )
except Exception:
    pass

_EVENT_META: dict[str, tuple[str, str, str]] = {
    "AI_RUN": ("Chạy AI Analyst", "purple", "lucide:sparkles"),
    "SERVICE_ERROR": ("Lỗi Service", "red", "lucide:server-crash"),
    "UI_CLIENT_ERROR": ("Lỗi Client JS", "orange", "lucide:monitor-x"),
    "WORKER_ERROR": ("Lỗi Worker", "red", "lucide:cpu"),
}


def _load_meta_options(ctx: Ctx | None) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    if ctx is None:
        return [], []
    res = get_support_metadata_options(ctx)
    if res.ok and isinstance(res.data, dict):
        return list(res.data.get("teams") or []), list(res.data.get("users") or [])
    return [], []


def _parse_query_ticket_id(search_str: str | None) -> int | None:
    if not search_str:
        return None
    qs = parse_qs(search_str.lstrip("?"))
    vals = qs.get("ticket_id") or []
    raw = vals[0] if vals else None
    if raw and str(raw).isdigit():
        return int(raw)
    return None


def render_tickets_master(
    ctx: Ctx | None,
    team_code: str | None,
    status: str | None,
    source: str | None,
    search: str | None,
    selected_id: int | None,
    *,
    view_mode: str | None = None,
    due_scope: str | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Dựng danh sách phiếu sự cố bên trái (dùng chung component với /my-incidents)."""
    return render_tickets_master_list(
        ctx,
        team_code=team_code,
        status=status,
        source=source,
        search=search,
        selected_id=selected_id,
        only_mine=False,
        view_mode=view_mode,
        due_scope=due_scope,
        row_type="ops-tkt-row",
        retry_id="ops-tkt-refresh-btn",
    )


def render_ticket_detail(
    ctx: Ctx | None,
    ticket_id: int | None,
    *,
    teams: list[dict[str, str]],
    users: list[dict[str, Any]],
    active_tab: str = "overview",
) -> Any:
    """Dựng chi tiết phiếu, Stepper tiến độ, ảnh chụp Lightbox, form chia Team (Admin) & Chat."""
    return render_ticket_detail_card(
        ctx,
        ticket_id,
        teams=teams,
        users=users,
        allow_admin_triage=bool(ctx is not None and is_admin(ctx)),
        thumb_type="ops-att-thumb",
        cmt_input_type="ops-tkt-cmt-input",
        cmt_btn_type="ops-tkt-cmt-btn",
        active_tab=active_tab,
    )


def render_events_master(
    ctx: Ctx | None,
    event_type: str | None,
    search: str | None,
    selected_id: int | None,
) -> tuple[Any, dict[str, Any]]:
    """Dựng danh sách Nhật ký chạy AI & Lỗi hệ thống bên trái (Admin only)."""
    if ctx is None or not is_admin(ctx):
        return empty_state("Chỉ dành cho Quản trị viên", "Bạn không có quyền xem nhật ký hệ thống."), {"count": 0}

    dto = OpsSysEventFilterDTO(
        event_type=event_type or None,
        search=(search or "").strip() or None,
        limit=150,
    )
    res = list_system_events(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        return error_state("Không tải được nhật ký hệ thống", res.message, retry_id="ops-ev-refresh-btn"), {"count": 0}

    items = list(res.data.get("items") or [])
    if not items:
        return (
            empty_state(
                "Chưa có nhật ký sự kiện nào khớp bộ lọc",
                "Lỗi @service, chạy AI Analyst và lỗi Client JS sẽ tự động xuất hiện tại đây.",
                icon="lucide:activity",
            ),
            {"count": 0, "first_id": None},
        )

    rows: list[Any] = []
    for item in items:
        eid = int(item["id"])
        is_sel = selected_id is not None and eid == int(selected_id)
        et = str(item.get("event_type") or "")
        e_label, e_color, e_icon = _EVENT_META.get(et, (et, "gray", "lucide:activity"))
        occ = int(item.get("occurrence_count") or 1)

        badges: list[Any] = [_meta_badge(e_label, e_color, e_icon)]
        if item.get("request_id"):
            badges.append(dmc.Badge(str(item["request_id"]), variant="outline", color="gray", size="sm", className="rh-code"))
        if occ > 1:
            badges.append(dmc.Badge(f"×{occ}", variant="filled", color="red", size="xs"))
        if int(item.get("linked_ticket_count") or 0) > 0:
            badges.append(dmc.Badge("Đã giao team", variant="light", color="teal", size="xs"))

        meta_bits = []
        if item.get("user_name"):
            meta_bits.append(str(item["user_name"]))
        if item.get("page_path"):
            meta_bits.append(str(item["page_path"]))
        if item.get("duration_ms") is not None:
            meta_bits.append(f"{int(item['duration_ms']) / 1000:.2f}s")
        meta_bits.append(format_short_dt(item.get("last_seen_at")))

        rows.append(
            html.Button(
                dmc.Stack(
                    [
                        dmc.Group(badges, gap="xs", wrap="wrap"),
                        dmc.Text(item.get("summary") or "(Không có tóm tắt)", size="sm", fw=600, lineClamp=2),
                        dmc.Text(" · ".join(meta_bits), size="xs", c="dimmed"),
                    ],
                    gap=4,
                ),
                id={"type": "ops-ev-row", "index": eid},
                n_clicks=0,
                className=f"ops-list-item{' is-selected' if is_sel else ''}",
            )
        )

    visible_ids = [int(item["id"]) for item in items]
    return html.Div(rows), {"count": len(items), "first_id": visible_ids[0], "visible_ids": visible_ids}


def render_event_detail(
    ctx: Ctx | None,
    event_id: int | None,
    *,
    teams: list[dict[str, str]],
    users: list[dict[str, Any]],
) -> Any:
    """Dựng chi tiết Telemetry AI Analyst / Stacktrace & nút Giao team xử lý."""
    if ctx is None or not is_admin(ctx):
        return empty_state("Chỉ dành cho Quản trị viên", "Không thể xem chi tiết telemetry.")
    if not event_id:
        return dmc.Box(
            empty_state(
                "Chọn một dòng nhật ký",
                "Xem câu hỏi & trả lời AI, thời gian chạy từng bước, stacktrace đã che mật khẩu hoặc giao team xử lý.",
                icon="lucide:terminal",
            ),
            p="md",
        )

    res = get_system_event_detail(ctx, int(event_id))
    if not res.ok or not isinstance(res.data, dict):
        return dmc.Box(error_state("Không đọc được chi tiết sự kiện", res.message), p="md")

    ev = res.data
    eid = int(ev["id"])
    et = str(ev.get("event_type") or "")
    e_label, e_color, e_icon = _EVENT_META.get(et, (et, "gray", "lucide:activity"))

    badges = [
        _meta_badge(e_label, e_color, e_icon),
        dmc.Badge(f"Lặp {ev.get('occurrence_count', 1)} lần", variant="light", color="gray", size="sm"),
    ]
    if ev.get("request_id"):
        badges.append(dmc.Badge(f"Mã tham chiếu: {ev['request_id']}", variant="light", color="red", size="sm", className="rh-code"))
    if ev.get("duration_ms") is not None:
        badges.append(dmc.Badge(f"Thời gian chạy: {int(ev['duration_ms']) / 1000:.2f}s", variant="light", color="blue", size="sm"))

    sections: list[Any] = [
        dmc.Group(badges, gap="xs", wrap="wrap"),
        dmc.Title(ev.get("summary") or "", order=5),
        dmc.Text(
            f"User: {ev.get('user_name') or '—'} · Trang: {ev.get('page_path') or '—'} · "
            f"Ghi nhận lần đầu: {format_short_dt(ev.get('first_seen_at'))} · Gần nhất: {format_short_dt(ev.get('last_seen_at'))}",
            size="xs",
            c="dimmed",
        ),
    ]

    if ev.get("question_text") or ev.get("answer_text"):
        sections.append(
            dmc.Paper(
                dmc.Stack(
                    [
                        dmc.Text("Nội dung hỏi – đáp AI Analyst", size="xs", fw=600, c="dimmed"),
                        dmc.Text(f"Câu hỏi: {ev.get('question_text') or '—'}", size="sm", fw=500),
                        dmc.Text(f"Câu trả lời: {ev.get('answer_text') or '—'}", size="sm"),
                    ],
                    gap="xs",
                ),
                withBorder=True,
                p="sm",
                radius="sm",
                bg="var(--surface)",
            )
        )

    trace_obj = ev.get("trace")
    if isinstance(trace_obj, dict):
        steps = trace_obj.get("steps")
        if isinstance(steps, list) and steps:
            step_rows = [
                dmc.Group(
                    [
                        dmc.Badge(str(st.get("status") or "OK"), size="xs", color="red" if st.get("status") == "ERROR" else "teal"),
                        dmc.Text(str(st.get("title") or st.get("key") or "Bước"), size="xs", fw=600),
                        dmc.Text(f"{int(st.get('duration_ms') or 0) / 1000:.2f}s", size="xs", c="dimmed", className="rh-code"),
                        dmc.Text(str(st.get("detail") or ""), size="xs", c="dimmed", style={"flex": 1}),
                    ],
                    gap="xs",
                    wrap="wrap",
                )
                for st in steps
            ]
            sections.append(
                dmc.Paper(
                    dmc.Stack([dmc.Text("Các bước xử lý (Trace)", size="xs", fw=600, c="dimmed"), *step_rows], gap="xs"),
                    withBorder=True,
                    p="sm",
                    radius="sm",
                    bg="var(--surface)",
                )
            )
        if trace_obj.get("compiled_sql"):
            sections.append(
                dmc.Stack(
                    [
                        dmc.Text("Câu SQL tự sinh (Read-only)", size="xs", fw=600, c="dimmed"),
                        html.Pre(str(trace_obj["compiled_sql"]), className="ops-pre-box"),
                    ],
                    gap="xs",
                )
            )

    if ev.get("stacktrace_masked"):
        sections.append(
            dmc.Stack(
                [
                    dmc.Text("Stacktrace kỹ thuật (đã tự động che thông tin nhạy cảm)", size="xs", fw=600, c="dimmed"),
                    html.Pre(str(ev["stacktrace_masked"]), className="ops-pre-box"),
                ],
                gap="xs",
            )
        )
    elif ev.get("trace_json"):
        pretty = json.dumps(trace_obj, ensure_ascii=False, indent=2) if isinstance(trace_obj, (dict, list)) else str(ev["trace_json"])
        sections.append(
            dmc.Stack(
                [
                    dmc.Text("Dữ liệu Trace JSON", size="xs", fw=600, c="dimmed"),
                    html.Pre(pretty[:8000], className="ops-pre-box"),
                ],
                gap="xs",
            )
        )

    team_options = [{"value": tm["code"], "label": f"{tm['code']} — {tm['label']}"} for tm in teams]
    user_options = [{"value": str(u["id"]), "label": f"{u['username']} ({u['full_name']})"} for u in users]
    prio_options = [{"value": p, "label": _PRIORITY_META[p][0]} for p in VALID_TICKET_PRIORITIES]

    linked_tickets = list(ev.get("linked_tickets") or [])
    linked_nodes = [
        dmc.Badge(f"{lt['ticket_code']} ({lt['status']})", variant="light", color="teal", size="sm", className="rh-code")
        for lt in linked_tickets
    ]

    sections.append(
        dmc.Paper(
            dmc.Stack(
                [
                    dmc.Group(
                        [
                            DashIconify(icon="lucide:forward", width=16),
                            dmc.Text("Chuyển dòng nhật ký này thành phiếu Giao team xử lý", size="sm", fw=600),
                        ],
                        gap="xs",
                    ),
                    dmc.Group(linked_nodes, gap="xs") if linked_nodes else None,
                    dmc.SimpleGrid(
                        cols={"base": 1, "sm": 3},
                        spacing="sm",
                        children=[
                            dmc.Select(
                                id={"type": "ops-esc-team", "index": eid},
                                label="Team xử lý",
                                data=team_options,
                                value="AI" if et == "AI_RUN" else "BACKEND",
                                clearable=True,
                            ),
                            dmc.Select(
                                id={"type": "ops-esc-assignee", "index": eid},
                                label="Người phụ trách",
                                data=user_options,
                                clearable=True,
                                searchable=True,
                                placeholder="Chọn thành viên...",
                            ),
                            dmc.Select(
                                id={"type": "ops-esc-prio", "index": eid},
                                label="Mức ưu tiên",
                                data=prio_options,
                                value="P2",
                                allowDeselect=False,
                            ),
                        ],
                    ),
                    dmc.Group(
                        [
                            dmc.Button(
                                "Giao team xử lý",
                                id={"type": "ops-escalate-btn", "index": eid},
                                leftSection=DashIconify(icon="lucide:ticket-plus", width=15),
                                color="blue",
                                size="sm",
                            )
                        ],
                        justify="flex-end",
                    ),
                ],
                gap="sm",
            ),
            withBorder=True,
            p="sm",
            radius="sm",
            bg="var(--surface)",
        )
    )

    return dmc.Stack([s for s in sections if s is not None], gap="sm", p="md")


def save_ticket_triage_action(
    ctx: Ctx | None,
    *,
    ticket_id: int,
    team_code: str | None,
    priority: str | None,
    status: str | None,
    assignee_user_id: str | int | None,
    approver_user_id: str | int | None = None,
    collaborator_user_ids: list[str | int] | None = None,
    start_date: Any = None,
    due_date: Any = None,
    root_cause: str | None,
    fix_guide: str | None,
    expected_row_version: int,
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    aid = int(assignee_user_id) if assignee_user_id and str(assignee_user_id).isdigit() else None
    apid = int(approver_user_id) if approver_user_id and str(approver_user_id).isdigit() else None
    collab_ids = (
        [int(u) for u in collaborator_user_ids if str(u).isdigit()]
        if collaborator_user_ids is not None
        else None
    )
    prio_val = cast(TicketPriorityLit, priority if priority in VALID_TICKET_PRIORITIES else "P3")
    status_val = cast(TicketStatusLit, status if status in VALID_TICKET_STATUSES else "TRIAGED")
    dto = OpsTicketTriageDTO(
        ticket_id=int(ticket_id),
        team_code=team_code or None,
        priority=prio_val,
        status=status_val,
        assignee_user_id=aid,
        approver_user_id=apid,
        collaborator_user_ids=collab_ids,
        start_date=parse_date_opt(start_date),
        due_date=parse_date_opt(due_date),
        root_cause=root_cause or None,
        fix_guide=fix_guide or None,
        expected_row_version=int(expected_row_version),
    )
    res = triage_support_ticket(ctx, dto)
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể lưu cập nhật phiếu."}
    return {"ok": True, "message": f"Đã cập nhật phiếu {res.data.get('ticket_code')}.", "ticket": res.data}


def add_ticket_comment_action(
    ctx: Ctx | None,
    *,
    ticket_id: int,
    body: str | None,
    reply_to_comment_id: int | None = None,
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    clean_body = str(body or "").strip()
    if not clean_body:
        return {"ok": False, "message": "Vui lòng nhập nội dung bình luận."}
    res = add_ticket_comment(
        ctx,
        OpsTicketCommentDTO(
            ticket_id=int(ticket_id),
            body=clean_body,
            reply_to_comment_id=reply_to_comment_id,
            silent=True,
        ),
    )
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể gửi bình luận."}
    return {"ok": True, "message": "Đã thêm bình luận mới.", "ticket": res.data}


def escalate_event_action(
    ctx: Ctx | None,
    *,
    event_id: int,
    team_code: str | None,
    priority: str | None,
    assignee_user_id: str | int | None,
) -> dict[str, Any]:
    if ctx is None:
        return {"ok": False, "message": "Chưa đăng nhập."}
    aid = int(assignee_user_id) if assignee_user_id and str(assignee_user_id).isdigit() else None
    prio_val = cast(TicketPriorityLit, priority if priority in VALID_TICKET_PRIORITIES else "P2")
    res = escalate_event_to_ticket(
        ctx,
        OpsTicketEscalateDTO(
            event_id=int(event_id),
            team_code=team_code or None,
            priority=prio_val,
            assignee_user_id=aid,
        ),
    )
    if not res.ok or not isinstance(res.data, dict):
        return {"ok": False, "message": res.message or "Không thể tạo phiếu từ nhật ký."}
    return {
        "ok": True,
        "message": f"Đã tạo phiếu {res.data.get('ticket_code')} từ nhật ký #{event_id}.",
        "ticket": res.data,
    }


def _build_tickets_tab_panel(
    teams: list[dict[str, str]],
    adm: bool,
    *,
    initial_view: str = "chat",
) -> dmc.TabsPanel:
    team_options = [{"value": tm["code"], "label": f"{tm['code']} — {tm['label']}"} for tm in teams]
    status_options = [{"value": s, "label": _STATUS_META[s][0]} for s in VALID_TICKET_STATUSES]
    source_options = [{"value": src, "label": _SOURCE_LABEL[src]} for src in VALID_TICKET_SOURCES]
    safe_view = initial_view if initial_view in ("chat", "table", "kanban", "calendar") else "chat"

    return dmc.TabsPanel(
        value="tickets",
        className="ops-tab-panel",
        children=[
            html.Div(
                className="ops-view-toolbar",
                children=[
                    dmc.Group(
                        [
                            html.H2(
                                "Phiếu sự cố" if adm else "Phiếu của tôi",
                                className="chat-page-title",
                            ),
                            dmc.SegmentedControl(
                                id="ops-tkt-scope",
                                value="all",
                                size="xs",
                                radius="xl",
                                data=[
                                    {"value": "all", "label": "Tất cả"},
                                    {"value": "assigned", "label": "Giao tôi"},
                                    {"value": "pending_approval", "label": "Chờ duyệt"},
                                ],
                            ),
                            dmc.SegmentedControl(
                                id="ops-tkt-view-mode",
                                value=safe_view,
                                size="xs",
                                radius="xl",
                                data=[
                                    {"value": "chat", "label": "Chi tiết"},
                                    {"value": "table", "label": "Bảng"},
                                    {"value": "kanban", "label": "Kanban"},
                                    {"value": "calendar", "label": "Lịch"},
                                ],
                            ),
                        ],
                        gap="sm",
                        wrap="wrap",
                    ),
                    dmc.Group(
                        [
                            dmc.TextInput(
                                id="ops-tkt-search",
                                placeholder="Tìm INC-, mã lỗi, tiêu đề, trang...",
                                leftSection=DashIconify(icon="lucide:search", width=14),
                                radius="xl",
                                size="xs",
                                w=210,
                                debounce=300,
                            ),
                            dmc.Select(
                                id="ops-tkt-team",
                                placeholder="Team",
                                data=team_options,
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=145,
                            ),
                            dmc.Select(
                                id="ops-tkt-status",
                                placeholder="Trạng thái",
                                data=status_options,
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=145,
                            ),
                            dmc.Select(
                                id="ops-tkt-source",
                                placeholder="Mọi nguồn",
                                data=source_options,
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=140,
                            )
                            if adm
                            else html.Div(id="ops-tkt-source", style={"display": "none"}),
                            dmc.Select(
                                id="ops-tkt-due-scope",
                                placeholder="Hạn xử lý",
                                data=[
                                    {"value": "OVERDUE", "label": "Quá hạn"},
                                    {"value": "DUE_SOON", "label": "Sắp đến hạn"},
                                    {"value": "NO_DUE", "label": "Chưa có hạn"},
                                ],
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=130,
                            ),
                            dmc.Button(
                                "Giao việc / Tạo bug",
                                id="ops-tkt-create-btn",
                                size="xs",
                                variant="filled",
                                color="blue",
                                leftSection=DashIconify(icon="lucide:plus", width=13),
                            )
                            if adm
                            else html.Button(id="ops-tkt-create-btn", style={"display": "none"}),
                            dmc.Tooltip(
                                dmc.ActionIcon(
                                    DashIconify(icon="lucide:refresh-cw", width=15),
                                    id="ops-tkt-refresh-btn",
                                    variant="light",
                                    color="blue",
                                    radius="xl",
                                    size="md",
                                    **{"aria-label": "Tải lại danh sách phiếu"},
                                ),
                                label="Tải lại danh sách phiếu",
                            ),
                        ],
                        gap="xs",
                        wrap="wrap",
                    ),
                ],
            ),
            html.Div(
                id="ops-tkt-chat-wrap",
                className="ops-chat-workspace",
                children=[
                    html.Aside(
                        id="ops-tkt-master-col",
                        className="ops-rail-pane",
                        children=[
                            html.Div(id="ops-tkt-master-list", className="ops-rail-scroll"),
                        ],
                    ),
                    html.Section(
                        id="ops-tkt-detail-col",
                        className="ops-detail-canvas",
                        children=[html.Div(id="ops-tkt-detail-pane")],
                    ),
                ],
            ),
            html.Div(
                id="ops-tkt-view-wrap",
                className="ops-view-workspace",
                style={"display": "none"},
                children=[
                    html.Div(id="ops-tkt-board-wrap", className="ops-board-scroll"),
                    html.Div(
                        id="ops-tkt-tbl-footer",
                        className="ops-tbl-footer",
                        style={"display": "none"},
                        children=[
                            dmc.Text(id="ops-tkt-tbl-summary", size="xs", c="dimmed"),
                            dmc.Pagination(
                                id="ops-tkt-tbl-pagination",
                                total=1,
                                value=1,
                                size="sm",
                                radius="xl",
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )


def _build_events_tab_panel() -> dmc.TabsPanel:
    event_options = [{"value": et, "label": _EVENT_META[et][0]} for et in VALID_EVENT_TYPES]
    return dmc.TabsPanel(
        value="events",
        className="ops-tab-panel",
        children=[
            dcc.Store(id="ops-selected-event-store", data=None),
            dcc.Store(id="ops-ev-refresh-store", data=0),
            html.Div(
                className="ops-chat-workspace",
                children=[
                    html.Aside(
                        id="ops-ev-master-col",
                        className="ops-rail-pane",
                        children=[
                            html.Div(
                                className="ops-rail-header",
                                children=[
                                    html.Div(
                                        className="chat-master-title-row",
                                        children=[
                                            html.H2("Nhật ký chạy & Lỗi", className="chat-page-title"),
                                            dmc.Tooltip(
                                                dmc.ActionIcon(
                                                    DashIconify(icon="lucide:refresh-cw", width=15),
                                                    id="ops-ev-refresh-btn",
                                                    variant="light",
                                                    color="blue",
                                                    radius="xl",
                                                    size="md",
                                                    **{"aria-label": "Tải lại nhật ký"},
                                                ),
                                                label="Tải lại nhật ký chạy & lỗi",
                                            ),
                                        ],
                                    ),
                                    dmc.TextInput(
                                        id="ops-ev-search",
                                        placeholder="Tra mã tham chiếu, user, câu hỏi AI...",
                                        leftSection=DashIconify(icon="lucide:search", width=14),
                                        radius="xl",
                                        size="xs",
                                        debounce=300,
                                    ),
                                    dmc.Select(
                                        id="ops-ev-type",
                                        placeholder="Mọi loại sự kiện",
                                        data=event_options,
                                        clearable=True,
                                        radius="xl",
                                        size="xs",
                                    ),
                                ],
                            ),
                            html.Div(id="ops-ev-master-list", className="ops-rail-scroll"),
                        ],
                    ),
                    html.Section(
                        id="ops-ev-detail-col",
                        className="ops-detail-canvas",
                        children=[html.Div(id="ops-ev-detail-pane")],
                    ),
                ],
            ),
        ],
    )


def _build_analytics_tab_panel(teams: list[dict[str, str]], adm: bool) -> dmc.TabsPanel:
    team_options = [{"value": tm["code"], "label": f"{tm['code']} — {tm['label']}"} for tm in teams]
    status_options = [{"value": s, "label": _STATUS_META[s][0]} for s in VALID_TICKET_STATUSES]
    source_options = [{"value": src, "label": _SOURCE_LABEL[src]} for src in VALID_TICKET_SOURCES]

    return dmc.TabsPanel(
        value="analytics",
        className="ops-tab-panel",
        children=[
            html.Div(
                className="ops-view-toolbar",
                children=[
                    dmc.Group(
                        [
                            html.H2("Báo cáo tiến độ Bug", className="chat-page-title"),
                            dmc.SegmentedControl(
                                id="ops-rpt-scope",
                                value="all",
                                size="xs",
                                radius="xl",
                                data=[
                                    {"value": "all", "label": "Tất cả"},
                                    {"value": "assigned", "label": "Giao tôi"},
                                    {"value": "pending_approval", "label": "Chờ duyệt"},
                                ],
                            ),
                        ],
                        gap="sm",
                        wrap="wrap",
                    ),
                    dmc.Group(
                        [
                            dmc.DateInput(
                                id="ops-rpt-from",
                                placeholder="Từ ngày",
                                value="",
                                valueFormat="YYYY-MM-DD",
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=128,
                            ),
                            dmc.DateInput(
                                id="ops-rpt-to",
                                placeholder="Đến ngày",
                                value="",
                                valueFormat="YYYY-MM-DD",
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=128,
                            ),
                            dmc.Select(
                                id="ops-rpt-team",
                                placeholder="Team",
                                data=team_options,
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=135,
                            ),
                            dmc.Select(
                                id="ops-rpt-status",
                                placeholder="Trạng thái",
                                data=status_options,
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=135,
                            ),
                            dmc.Select(
                                id="ops-rpt-source",
                                placeholder="Mọi nguồn",
                                data=source_options,
                                clearable=True,
                                radius="xl",
                                size="xs",
                                w=130,
                            )
                            if adm
                            else html.Div(id="ops-rpt-source", style={"display": "none"}),
                            dmc.Tooltip(
                                dmc.ActionIcon(
                                    DashIconify(icon="lucide:refresh-cw", width=15),
                                    id="ops-rpt-refresh-btn",
                                    variant="light",
                                    color="blue",
                                    radius="xl",
                                    size="md",
                                    **{"aria-label": "Làm mới báo cáo"},
                                ),
                                label="Làm mới báo cáo",
                            ),
                            html.A(
                                dmc.Button(
                                    "Xuất CSV",
                                    id="ops-rpt-csv-btn",
                                    size="xs",
                                    variant="light",
                                    color="blue",
                                    leftSection=DashIconify(icon="lucide:file-text", width=13),
                                ),
                                id="ops-rpt-csv-link",
                                href="/download/bug-report-export?fmt=csv",
                                target="_blank",
                            ),
                            html.A(
                                dmc.Button(
                                    "Xuất Excel",
                                    id="ops-rpt-xlsx-btn",
                                    size="xs",
                                    variant="filled",
                                    color="blue",
                                    leftSection=DashIconify(icon="lucide:file-spreadsheet", width=13),
                                ),
                                id="ops-rpt-xlsx-link",
                                href="/download/bug-report-export?fmt=xlsx",
                                target="_blank",
                            ),
                        ],
                        gap="xs",
                        wrap="wrap",
                    ),
                ],
            ),
            dcc.Loading(
                html.Div(id="ops-rpt-body", className="ops-rpt-body"),
                type="circle",
            ),
        ],
    )


def layout(**kwargs: Any) -> Any:
    """Bố cục Fluent Compact Master–Detail cho /ops-incidents (RBAC 2 tab Admin vs 1 tab User)."""
    ctx = get_current_ctx()
    if ctx is None:
        return empty_state("Chưa đăng nhập", "Vui lòng đăng nhập để truy cập Nhật ký & Xử lý lỗi.")
    if "ops_incidents" not in effective_menus(ctx):
        return empty_state("Không có quyền truy cập", "Vai trò hiện tại chưa được cấp quyền màn hình này.")

    adm = is_admin(ctx)
    teams, users = _load_meta_options(ctx)
    raw_view = str(kwargs.get("view") or "chat").strip().lower()
    initial_view = raw_view if raw_view in ("chat", "table", "kanban", "calendar") else "chat"
    cur_vn = today_vn()
    tabs_list = [
        dmc.TabsTab(
            "Phiếu báo lỗi & Chia team" if adm else "Phiếu báo lỗi của tôi",
            value="tickets",
            leftSection=DashIconify(icon="lucide:ticket", width=15),
        )
    ]
    panels: list[Any] = [_build_tickets_tab_panel(teams, adm, initial_view=initial_view)]
    if adm:
        tabs_list.append(
            dmc.TabsTab(
                "Nhật ký chạy & Lỗi hệ thống",
                value="events",
                leftSection=DashIconify(icon="lucide:activity", width=15),
            )
        )
        panels.append(_build_events_tab_panel())
    tabs_list.append(
        dmc.TabsTab(
            "Báo cáo tiến độ",
            value="analytics",
            leftSection=DashIconify(icon="lucide:bar-chart-3", width=15),
        )
    )
    panels.append(_build_analytics_tab_panel(teams, adm))

    return dmc.Box(
        [
            dmc.NotificationContainer(id="ops-toast-slot", position="top-right", zIndex=9999),
            dcc.Store(id="ops-selected-ticket-store", data=None),
            dcc.Store(id="ops-tkt-refresh-store", data=0),
            dcc.Store(id="ops-tkt-drawer-open-store", data=False),
            dcc.Store(id="ops-tkt-kanban-drop-store", data=None),
            dcc.Store(id="ops-tkt-cal-ym-store", data={"year": cur_vn.year, "month": cur_vn.month}),
            dcc.Store(id="ops-rpt-dark-store", data=False),
            drawer_right(
                id="ops-tkt-detail-drawer",
                title="Chi tiết phiếu",
                size="xl",
                opened=False,
                children=html.Div(id="ops-tkt-drawer-content"),
            ),
            build_bug_workflow_modals("ops-tkt", teams=teams, users=users),
            dmc.Modal(
                id="ops-lightbox-modal",
                title="Ảnh chụp màn hình đính kèm",
                size="xl",
                radius="lg",
                centered=True,
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            html.Img(id="ops-lightbox-img", className="kb-lightbox-img", src=""),
                            dmc.Text(id="ops-lightbox-caption", size="xs", c="dimmed"),
                        ],
                        gap="xs",
                    )
                ],
            ),
            dmc.Tabs(
                [
                    html.Div(
                        [
                            dmc.Group(
                                [
                                    dmc.ThemeIcon(
                                        DashIconify(icon="lucide:life-buoy", width=16),
                                        variant="light",
                                        color="blue",
                                        radius="xl",
                                        size="md",
                                    ),
                                    dmc.Text("Nhật ký & Xử lý lỗi", fw=700, size="md"),
                                ],
                                gap="xs",
                            ),
                            dmc.TabsList(tabs_list),
                        ],
                        className="ops-top-bar",
                    ),
                    *panels,
                ],
                id="ops-tabs",
                value="tickets",
                variant="pills",
                radius="xl",
                className="ops-tabs",
                keepMounted=True,
            ),
        ],
        className="ops-page",
    )


@callback(
    Output("ops-tkt-master-list", "children"),
    Output("ops-selected-ticket-store", "data"),
    Input("ops-tkt-search", "value"),
    Input("ops-tkt-team", "value"),
    Input("ops-tkt-status", "value"),
    Input("ops-tkt-source", "value"),
    Input("ops-tkt-scope", "value"),
    Input("ops-tkt-due-scope", "value"),
    Input("ops-tkt-refresh-btn", "n_clicks"),
    Input("ops-tkt-refresh-store", "data"),
    Input("ops-tkt-view-mode", "value"),
    State("ops-selected-ticket-store", "data"),
    State("app-location", "search"),
)
def handle_load_tickets_list(
    search: str | None,
    team_code: str | None,
    status: str | None,
    source: str | None,
    scope_mode: str | None,
    due_scope: str | None,
    _refresh_clicks: int | None,
    _refresh_tick: int | None,
    board_view: str | None,
    selected_id: int | None,
    query_search: str | None,
) -> tuple[Any, Any]:
    if board_view in ("table", "kanban", "calendar"):
        return dash.no_update, dash.no_update
    ctx = get_current_ctx()
    target_id = selected_id if selected_id is not None else _parse_query_ticket_id(query_search)
    node, meta = render_tickets_master(
        ctx,
        team_code,
        status,
        source,
        search,
        target_id,
        view_mode=scope_mode or "all",
        due_scope=due_scope,
    )
    visible_ids = set(meta.get("visible_ids") or [])
    next_id = target_id if (target_id is not None and target_id in visible_ids) else meta.get("first_id")
    out_sel: Any = dash.no_update if next_id == selected_id else next_id
    return node, out_sel


@callback(
    Output("ops-tkt-chat-wrap", "style"),
    Output("ops-tkt-view-wrap", "style"),
    Output("ops-tkt-board-wrap", "children"),
    Output("ops-tkt-tbl-footer", "style"),
    Output("ops-tkt-tbl-pagination", "total"),
    Output("ops-tkt-tbl-pagination", "value"),
    Output("ops-tkt-tbl-summary", "children"),
    Input("ops-tkt-view-mode", "value"),
    Input("ops-tkt-search", "value"),
    Input("ops-tkt-team", "value"),
    Input("ops-tkt-status", "value"),
    Input("ops-tkt-source", "value"),
    Input("ops-tkt-scope", "value"),
    Input("ops-tkt-due-scope", "value"),
    Input("ops-tkt-refresh-btn", "n_clicks"),
    Input("ops-tkt-refresh-store", "data"),
    Input("ops-tkt-tbl-pagination", "value"),
    Input("ops-tkt-cal-ym-store", "data"),
)
def handle_render_board_view_cb(
    board_view: str | None,
    search: str | None,
    team_code: str | None,
    status: str | None,
    source: str | None,
    scope_mode: str | None,
    due_scope: str | None,
    _refresh_clicks: int | None,
    _refresh_tick: int | None,
    cur_page: int | None,
    cal_ym: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, int, int, str]:
    if board_view not in ("table", "kanban", "calendar"):
        return {"display": "flex"}, {"display": "none"}, html.Div(), {"display": "none"}, 1, 1, ""

    ctx = get_current_ctx()
    if board_view == "calendar":
        cur_vn = today_vn()
        y = int((cal_ym or {}).get("year") or cur_vn.year)
        m = int((cal_ym or {}).get("month") or cur_vn.month)
        cal_node, _cal_meta = render_tickets_calendar_view(
            ctx,
            year=y,
            month=m,
            team_code=team_code,
            status=status,
            source=source,
            search=search,
            view_mode=scope_mode or "all",
        )
        return {"display": "none"}, {"display": "flex"}, cal_node, {"display": "none"}, 1, 1, ""

    if board_view == "table":
        trig = dash.callback_context.triggered_id
        keep_page = trig in ("ops-tkt-tbl-pagination", "ops-tkt-refresh-store", "ops-tkt-refresh-btn")
        req_page = max(1, int(cur_page or 1)) if keep_page else 1
        node, meta = render_tickets_table_view(
            ctx,
            team_code=team_code,
            status=status,
            source=source,
            search=search,
            view_mode=scope_mode or "all",
            due_scope=due_scope,
            page=req_page,
            page_size=20,
        )
        total = int(meta.get("total") or 0)
        tp = max(1, int(meta.get("total_pages") or 1))
        pg = max(1, min(tp, int(meta.get("page") or req_page)))
        summary = f"Tổng {total} phiếu · Trang {pg}/{tp} (tối đa 20 dòng/trang)" if total else "Không có phiếu"
        return {"display": "none"}, {"display": "flex"}, node, {"display": "flex"}, tp, pg, summary

    kb_node, _kb_meta = render_tickets_kanban_board(
        ctx,
        team_code=team_code,
        status=status,
        source=source,
        search=search,
        view_mode=scope_mode or "all",
        due_scope=due_scope,
    )
    return {"display": "none"}, {"display": "flex"}, kb_node, {"display": "none"}, 1, 1, ""


@callback(
    Output("ops-selected-ticket-store", "data", allow_duplicate=True),
    Output("ops-tkt-drawer-open-store", "data", allow_duplicate=True),
    Input({"type": "ops-tkt-row", "index": ALL}, "n_clicks"),
    Input({"type": "ops-tkt-open-drawer", "index": ALL}, "n_clicks"),
    Input("ops-tkt-view-mode", "value"),
    State("ops-selected-ticket-store", "data"),
    prevent_initial_call=True,
)
def handle_select_ticket_or_drawer(
    row_clicks: list[int | None] | None,
    drawer_clicks: list[int | None] | None,
    _board_view: str | None,
    current_selected: int | None,
) -> tuple[Any, Any]:
    trig = dash.callback_context.triggered_id
    if trig == "ops-tkt-view-mode":
        return dash.no_update, False
    if not isinstance(trig, dict) or trig.get("index") is None:
        raise dash.exceptions.PreventUpdate
    ttype = str(trig.get("type") or "")
    if ttype == "ops-tkt-row" and any(c for c in (row_clicks or []) if c):
        next_tid = int(trig["index"])
        return (dash.no_update if current_selected == next_tid else next_tid), dash.no_update
    if ttype == "ops-tkt-open-drawer" and any(c for c in (drawer_clicks or []) if c):
        raw_idx = str(trig["index"]).split("|", 1)[0]
        return int(raw_idx), True
    raise dash.exceptions.PreventUpdate


@callback(
    Output("ops-tkt-cal-ym-store", "data"),
    Input({"type": "ops-tkt-cal-nav", "index": ALL}, "n_clicks"),
    State("ops-tkt-cal-ym-store", "data"),
    prevent_initial_call=True,
)
def handle_calendar_month_nav_cb(
    nav_clicks: list[int | None] | None,
    cal_ym: dict[str, Any] | None,
) -> dict[str, int]:
    if not any(c for c in (nav_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict) or trig.get("index") is None:
        raise dash.exceptions.PreventUpdate
    action = str(trig["index"])
    cur_vn = today_vn()
    if action == "today":
        return {"year": cur_vn.year, "month": cur_vn.month}
    y = int((cal_ym or {}).get("year") or cur_vn.year)
    m = int((cal_ym or {}).get("month") or cur_vn.month)
    if action == "prev":
        return {"year": y - 1, "month": 12} if m == 1 else {"year": y, "month": m - 1}
    if action == "next":
        return {"year": y + 1, "month": 1} if m == 12 else {"year": y, "month": m + 1}
    raise dash.exceptions.PreventUpdate


@callback(
    Output("ops-tkt-status", "value"),
    Input({"type": "ops-tkt-cal-status", "index": ALL}, "n_clicks"),
    State("ops-tkt-status", "value"),
    prevent_initial_call=True,
)
def handle_calendar_status_card_filter_cb(
    card_clicks: list[int | None] | None,
    cur_status: str | None,
) -> Any:
    if not any(c for c in (card_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict) or trig.get("index") is None:
        raise dash.exceptions.PreventUpdate
    chosen = str(trig["index"])
    if chosen == "ALL" or chosen == cur_status:
        return None
    return chosen


@callback(
    Output("ops-tkt-drawer-open-store", "data", allow_duplicate=True),
    Input("ops-tkt-detail-drawer", "opened"),
    State("ops-tkt-drawer-open-store", "data"),
    prevent_initial_call=True,
)
def handle_sync_drawer_closed(opened: bool | None, store_open: bool | None) -> bool:
    if opened or not store_open:
        raise dash.exceptions.PreventUpdate
    return False


@callback(
    Output("ops-tkt-detail-pane", "children"),
    Output("ops-tkt-drawer-content", "children"),
    Output("ops-tkt-detail-drawer", "opened"),
    Input("ops-selected-ticket-store", "data"),
    Input("ops-tkt-refresh-store", "data"),
    Input("ops-tkt-view-mode", "value"),
    Input("ops-tkt-drawer-open-store", "data"),
    State("ops-tkt-detail-tab-store", "data"),
)
def handle_render_ticket_detail_cb(
    selected_id: int | None,
    _tick: int | None,
    board_view: str | None,
    drawer_open: bool | None,
    active_tab: str | None = "overview",
) -> tuple[Any, Any, bool]:
    ctx = get_current_ctx()
    teams, users = _load_meta_options(ctx)
    if board_view in ("table", "kanban", "calendar"):
        if drawer_open and selected_id is not None:
            card = render_ticket_detail(
                ctx, selected_id, teams=teams, users=users, active_tab=str(active_tab or "overview")
            )
            return html.Div(), card, True
        return html.Div(), html.Div(), False

    card = render_ticket_detail(
        ctx, selected_id, teams=teams, users=users, active_tab=str(active_tab or "overview")
    )
    return card, html.Div(), False


@callback(
    Output("ops-tkt-refresh-store", "data", allow_duplicate=True),
    Output("ops-toast-slot", "sendNotifications", allow_duplicate=True),
    Output("ops-tkt-wf-reason-modal", "opened", allow_duplicate=True),
    Output("ops-tkt-wf-reason-ctx-store", "data", allow_duplicate=True),
    Output("ops-tkt-wf-reason-input", "value", allow_duplicate=True),
    Input("ops-tkt-kanban-drop-store", "data"),
    Input({"type": "ops-tkt-kb-step", "index": ALL}, "n_clicks"),
    State("ops-tkt-refresh-store", "data"),
    prevent_initial_call=True,
)
def handle_kanban_drop_or_step_cb(
    drop_payload: dict[str, Any] | None,
    step_clicks: list[int | None] | None,
    tick: int | None,
) -> tuple[Any, Any, Any, Any, Any]:
    trig = dash.callback_context.triggered_id
    ctx = get_current_ctx()
    if trig == "ops-tkt-kanban-drop-store":
        if not isinstance(drop_payload, dict) or not drop_payload.get("ticket_id"):
            raise dash.exceptions.PreventUpdate
        tid = int(drop_payload["ticket_id"])
        from_st = str(drop_payload.get("from_status") or "")
        target_st = str(drop_payload.get("target_status") or "")
        rv = int(drop_payload.get("row_version") or 1)
    elif isinstance(trig, dict) and trig.get("type") == "ops-tkt-kb-step":
        if not any(c for c in (step_clicks or []) if c):
            raise dash.exceptions.PreventUpdate
        parts = str(trig.get("index") or "").split("|")
        if len(parts) != 4:
            raise dash.exceptions.PreventUpdate
        tid, from_st, target_st, rv = int(parts[0]), parts[1], parts[2], int(parts[3])
    else:
        raise dash.exceptions.PreventUpdate

    res = handle_kanban_drop_transition(
        ctx,
        ticket_id=tid,
        from_status=from_st,
        target_status=target_st,
        row_version=rv,
    )
    if res["action"] == "noop":
        raise dash.exceptions.PreventUpdate
    if res["action"] == "open_reason_modal":
        ctx_data = {
            "mode": res["mode"],
            "target_id": int(res["ticket_id"]),
            "row_version": int(res["row_version"]),
        }
        return dash.no_update, dash.no_update, True, ctx_data, ""
    if not res["ok"]:
        return dash.no_update, [toast_error(str(res["message"]))], dash.no_update, dash.no_update, dash.no_update
    return (
        int(tick or 0) + 1,
        [toast_success(str(res.get("message") or "Đã chuyển trạng thái phiếu."))],
        dash.no_update,
        dash.no_update,
        dash.no_update,
    )


@callback(
    Output("ops-tkt-refresh-store", "data"),
    Output("ops-toast-slot", "sendNotifications"),
    Input({"type": "ops-triage-save-btn", "index": ALL}, "n_clicks"),
    State({"type": "ops-triage-team", "index": ALL}, "value"),
    State({"type": "ops-triage-assignee", "index": ALL}, "value"),
    State({"type": "ops-triage-approver", "index": ALL}, "value"),
    State({"type": "ops-triage-start", "index": ALL}, "value"),
    State({"type": "ops-triage-due", "index": ALL}, "value"),
    State({"type": "ops-triage-collabs", "index": ALL}, "value"),
    State({"type": "ops-triage-status", "index": ALL}, "value"),
    State({"type": "ops-triage-prio", "index": ALL}, "value"),
    State({"type": "ops-triage-root-cause", "index": ALL}, "value"),
    State({"type": "ops-triage-fix-guide", "index": ALL}, "value"),
    State({"type": "ops-triage-rowver", "index": ALL}, "data"),
    State("ops-tkt-refresh-store", "data"),
    prevent_initial_call=True,
)
def handle_save_ticket_triage_cb(
    n_clicks: list[int | None] | None,
    teams_vals: list[Any],
    assignee_vals: list[Any],
    approver_vals: list[Any],
    start_vals: list[Any],
    due_vals: list[Any],
    collabs_vals: list[Any],
    status_vals: list[Any],
    prio_vals: list[Any],
    rc_vals: list[Any],
    fg_vals: list[Any],
    rowver_vals: list[Any],
    tick: int | None,
) -> tuple[Any, Any]:
    if not any(c for c in (n_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    ctx = get_current_ctx()
    if not isinstance(trig, dict) or trig.get("index") is None or ctx is None:
        raise dash.exceptions.PreventUpdate

    tid = int(trig["index"])
    res = save_ticket_triage_action(
        ctx,
        ticket_id=tid,
        team_code=teams_vals[0] if teams_vals else None,
        assignee_user_id=assignee_vals[0] if assignee_vals else None,
        approver_user_id=approver_vals[0] if approver_vals else None,
        start_date=start_vals[0] if start_vals else None,
        due_date=due_vals[0] if due_vals else None,
        collaborator_user_ids=collabs_vals[0] if collabs_vals else None,
        status=status_vals[0] if status_vals else "TRIAGED",
        priority=prio_vals[0] if prio_vals else "P3",
        root_cause=rc_vals[0] if rc_vals else None,
        fix_guide=fg_vals[0] if fg_vals else None,
        expected_row_version=int(rowver_vals[0]) if rowver_vals and rowver_vals[0] else 1,
    )
    if not res["ok"]:
        return dash.no_update, [toast_error(str(res["message"]))]
    return int(tick or 0) + 1, [toast_success(str(res["message"]))]


@callback(
    Output("ops-tkt-refresh-store", "data", allow_duplicate=True),
    Output("ops-toast-slot", "sendNotifications", allow_duplicate=True),
    Input({"type": "ops-tkt-cmt-btn", "index": ALL}, "n_clicks"),
    State({"type": "ops-tkt-cmt-input", "index": ALL}, "value"),
    State({"type": "ops-tkt-chat-reply-store", "index": ALL}, "data"),
    State("ops-tkt-refresh-store", "data"),
    prevent_initial_call=True,
)
def handle_add_comment_cb(
    n_clicks: list[int | None] | None,
    body_vals: list[Any],
    reply_vals: list[Any],
    tick: int | None,
) -> tuple[Any, Any]:
    if not any(c for c in (n_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    ctx = get_current_ctx()
    if not isinstance(trig, dict) or trig.get("index") is None or ctx is None:
        raise dash.exceptions.PreventUpdate

    tid = int(trig["index"])
    rep_id = int(reply_vals[0]) if reply_vals and reply_vals[0] else None
    res = add_ticket_comment_action(
        ctx,
        ticket_id=tid,
        body=body_vals[0] if body_vals else "",
        reply_to_comment_id=rep_id,
    )
    if not res["ok"]:
        return dash.no_update, [toast_error(str(res["message"]))]
    return int(tick or 0) + 1, dash.no_update


@callback(
    Output("ops-lightbox-modal", "opened"),
    Output("ops-lightbox-img", "src"),
    Output("ops-lightbox-caption", "children"),
    Input({"type": "ops-att-thumb", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def handle_open_lightbox_cb(n_clicks: list[int | None] | None) -> tuple[bool, str, str]:
    if not any(c for c in (n_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    ctx = get_current_ctx()
    if not isinstance(trig, dict) or trig.get("index") is None or ctx is None:
        raise dash.exceptions.PreventUpdate
    att_id = int(trig["index"])
    res = get_support_attachment_for_download(ctx, att_id)
    if not res.ok or not isinstance(res.data, dict):
        raise dash.exceptions.PreventUpdate
    return True, f"/download/support-attachment/{att_id}?inline=1", str(res.data.get("file_name") or "")


@callback(
    Output("ops-ev-master-list", "children"),
    Output("ops-selected-event-store", "data"),
    Input("ops-ev-search", "value"),
    Input("ops-ev-type", "value"),
    Input("ops-ev-refresh-btn", "n_clicks"),
    Input("ops-ev-refresh-store", "data"),
    State("ops-selected-event-store", "data"),
)
def handle_load_events_list_cb(
    search: str | None,
    event_type: str | None,
    _refresh_clicks: int | None,
    _tick: int | None,
    selected_id: int | None,
) -> tuple[Any, int | None]:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        raise dash.exceptions.PreventUpdate
    node, meta = render_events_master(ctx, event_type, search, selected_id)
    visible_ids = set(meta.get("visible_ids") or [])
    next_id = selected_id if (selected_id is not None and selected_id in visible_ids) else meta.get("first_id")
    out_sel: Any = dash.no_update if next_id == selected_id else next_id
    return node, out_sel


@callback(
    Output("ops-selected-event-store", "data", allow_duplicate=True),
    Input({"type": "ops-ev-row", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def handle_select_event_row(n_clicks: list[int | None] | None) -> int:
    if not any(c for c in (n_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict) or trig.get("index") is None:
        raise dash.exceptions.PreventUpdate
    return int(trig["index"])


@callback(
    Output("ops-ev-detail-pane", "children"),
    Input("ops-selected-event-store", "data"),
)
def handle_render_event_detail_cb(selected_id: int | None) -> Any:
    ctx = get_current_ctx()
    if ctx is None or not is_admin(ctx):
        return empty_state("Chỉ dành cho Quản trị viên", "Không có quyền xem nhật ký.")
    teams, users = _load_meta_options(ctx)
    return render_event_detail(ctx, selected_id, teams=teams, users=users)


@callback(
    Output("ops-tabs", "value"),
    Output("ops-selected-ticket-store", "data", allow_duplicate=True),
    Output("ops-tkt-refresh-store", "data", allow_duplicate=True),
    Output("ops-toast-slot", "sendNotifications", allow_duplicate=True),
    Input({"type": "ops-escalate-btn", "index": ALL}, "n_clicks"),
    State({"type": "ops-esc-team", "index": ALL}, "value"),
    State({"type": "ops-esc-assignee", "index": ALL}, "value"),
    State({"type": "ops-esc-prio", "index": ALL}, "value"),
    State("ops-tkt-refresh-store", "data"),
    prevent_initial_call=True,
)
def handle_escalate_event_cb(
    n_clicks: list[int | None] | None,
    team_vals: list[Any],
    assignee_vals: list[Any],
    prio_vals: list[Any],
    tick: int | None,
) -> tuple[Any, Any, Any, Any]:
    if not any(c for c in (n_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    ctx = get_current_ctx()
    if not isinstance(trig, dict) or trig.get("index") is None or ctx is None:
        raise dash.exceptions.PreventUpdate
    eid = int(trig["index"])
    res = escalate_event_action(
        ctx,
        event_id=eid,
        team_code=team_vals[0] if team_vals else None,
        assignee_user_id=assignee_vals[0] if assignee_vals else None,
        priority=prio_vals[0] if prio_vals else "P2",
    )
    if not res["ok"]:
        return dash.no_update, dash.no_update, dash.no_update, [toast_error(str(res["message"]))]
    new_tid = int(res["ticket"]["id"])
    return "tickets", new_tid, int(tick or 0) + 1, [toast_success(str(res["message"]))]


register_bug_workflow_callbacks(
    prefix="ops-tkt",
    selected_store_id="ops-selected-ticket-store",
    refresh_store_id="ops-tkt-refresh-store",
    toast_slot_id="ops-toast-slot",
    create_btn_id="ops-tkt-create-btn",
)

dash.clientside_callback(
    """
    function(selTicketId) {
        var box = document.getElementById("ops-tkt-master-list");
        if (box) {
            var btns = box.querySelectorAll(".ops-list-item");
            for (var i = 0; i < btns.length; i++) {
                try {
                    var parsed = JSON.parse(btns[i].id || "{}");
                    btns[i].classList.toggle("is-selected", selTicketId !== null && String(selTicketId) === String(parsed.index));
                } catch (_e) {}
            }
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output("ops-tkt-master-list", "data-selected"),
    Input("ops-selected-ticket-store", "data"),
)


dash.clientside_callback(
    """
    function(selEventId) {
        var box = document.getElementById("ops-ev-master-list");
        if (box) {
            var btns = box.querySelectorAll(".ops-list-item");
            for (var i = 0; i < btns.length; i++) {
                try {
                    var parsed = JSON.parse(btns[i].id || "{}");
                    btns[i].classList.toggle("is-selected", selEventId !== null && String(selEventId) === String(parsed.index));
                } catch (_e) {}
            }
        }
        return window.dash_clientside.no_update;
    }
    """,
    Output("ops-ev-master-list", "data-selected"),
    Input("ops-selected-event-store", "data"),
)


dash.clientside_callback(
    """
    function(_tabVal) {
        return document.documentElement.getAttribute("data-mantine-color-scheme") === "dark";
    }
    """,
    Output("ops-rpt-dark-store", "data"),
    Input("ops-tabs", "value"),
)


@callback(
    Output("ops-rpt-body", "children"),
    Output("ops-rpt-csv-link", "href"),
    Output("ops-rpt-xlsx-link", "href"),
    Input("ops-tabs", "value"),
    Input("ops-rpt-scope", "value"),
    Input("ops-rpt-from", "value"),
    Input("ops-rpt-to", "value"),
    Input("ops-rpt-team", "value"),
    Input("ops-rpt-status", "value"),
    Input("ops-rpt-source", "value"),
    Input("ops-rpt-refresh-btn", "n_clicks"),
    Input("ops-tkt-refresh-store", "data"),
    Input("ops-rpt-dark-store", "data"),
)
def handle_render_analytics_tab_cb(
    active_tab: str | None,
    scope_mode: str | None,
    from_date: str | None,
    to_date: str | None,
    team_code: str | None,
    status: str | None,
    source: str | None,
    _refresh_clicks: int | None,
    _tick: int | None,
    dark_mode: bool | None,
) -> tuple[Any, str, str]:
    params: dict[str, str] = {}
    if scope_mode:
        params["scope"] = str(scope_mode)
    if from_date:
        params["from_date"] = str(from_date)
    if to_date:
        params["to_date"] = str(to_date)
    if team_code:
        params["team"] = str(team_code)
    if status:
        params["status"] = str(status)
    if source:
        params["source"] = str(source)
    csv_qs = urlencode({"fmt": "csv", **params})
    xlsx_qs = urlencode({"fmt": "xlsx", **params})
    csv_href = f"/download/bug-report-export?{csv_qs}"
    xlsx_href = f"/download/bug-report-export?{xlsx_qs}"

    if active_tab != "analytics":
        return dash.no_update, csv_href, xlsx_href

    ctx = get_current_ctx()
    body = render_bug_report_dashboard_content(
        ctx,
        team_code=team_code,
        status=status,
        source=source,
        view_mode=scope_mode or "all",
        from_date=from_date,
        to_date=to_date,
        dark_mode=bool(dark_mode),
    )
    return body, csv_href, xlsx_href


@callback(
    Output("ops-tabs", "value", allow_duplicate=True),
    Output("ops-tkt-view-mode", "value"),
    Output("ops-selected-ticket-store", "data", allow_duplicate=True),
    Input({"type": "ops-rpt-open-tkt", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def handle_open_overdue_from_analytics_cb(n_clicks: list[int | None] | None) -> tuple[str, str, int]:
    if not any(c for c in (n_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict) or trig.get("index") is None:
        raise dash.exceptions.PreventUpdate
    return "tickets", "chat", int(trig["index"])
