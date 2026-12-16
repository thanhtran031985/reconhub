"""Màn hình Theo dõi lỗi đã gửi dành riêng cho End-user (/my-incidents — Task 1004)."""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.schemas.ops_incident import VALID_TICKET_STATUSES, OpsTicketCommentDTO
from app.services.ops_incident import (
    add_ticket_comment,
    get_support_attachment_for_download,
    get_support_metadata_options,
)
from app.services.perm import effective_menus
from app.ui.components.empty_state import empty_state
from app.ui.components.notification import toast_error
from app.ui.components.ops_ticket_view import (
    STATUS_META,
    build_bug_workflow_modals,
    register_bug_workflow_callbacks,
    render_ticket_detail_card,
    render_tickets_master_list,
)

MENU_CODE = "my_incidents"

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path="/my-incidents",
        title="Theo dõi lỗi đã gửi — ReconHub",
        name="Theo dõi lỗi đã gửi",
    )
except Exception:
    pass


def _parse_query_ticket_id(search_str: str | None) -> int | None:
    if not search_str:
        return None
    qs = parse_qs(search_str.lstrip("?"))
    vals = qs.get("ticket_id") or []
    raw = vals[0] if vals else None
    if raw and str(raw).isdigit():
        return int(raw)
    return None


def _load_meta_options(ctx: Ctx | None) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    if ctx is None:
        return [], []
    res = get_support_metadata_options(ctx)
    if res.ok and isinstance(res.data, dict):
        return list(res.data.get("teams") or []), list(res.data.get("users") or [])
    return [], []


def _load_teams(ctx: Ctx | None) -> list[dict[str, str]]:
    teams, _users = _load_meta_options(ctx)
    return teams


def render_my_tickets_master(
    ctx: Ctx | None,
    status: str | None,
    search: str | None,
    selected_id: int | None,
    *,
    view_mode: str = "reported",
) -> tuple[Any, dict[str, Any]]:
    mode = str(view_mode or "reported")
    empty_titles = {
        "reported": "Bạn chưa gửi báo lỗi nào",
        "assigned": "Chưa có công việc nào được giao cho bạn",
        "pending_approval": "Không có phiếu nào đang chờ bạn duyệt",
    }
    return render_tickets_master_list(
        ctx,
        team_code=None,
        status=status,
        source=None,
        search=search,
        selected_id=selected_id,
        only_mine=(mode == "reported"),
        view_mode=mode,
        row_type="my-inc-tkt-row",
        retry_id="my-inc-refresh-btn",
        empty_title=empty_titles.get(mode, "Không có phiếu nào"),
    )


def render_my_ticket_detail(
    ctx: Ctx | None,
    ticket_id: int | None,
    *,
    teams: list[dict[str, str]],
    users: list[dict[str, Any]] | None = None,
    active_tab: str = "overview",
) -> Any:
    return render_ticket_detail_card(
        ctx,
        ticket_id,
        teams=teams,
        users=users or [],
        allow_admin_triage=False,
        thumb_type="my-inc-att-thumb",
        cmt_input_type="my-inc-chat-input",
        cmt_btn_type="my-inc-chat-send-btn",
        action_prefix="my-inc",
        active_tab=active_tab,
    )


def send_my_ticket_chat_action(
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
        return {"ok": False, "message": "Vui lòng nhập nội dung tin nhắn."}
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
        return {"ok": False, "message": res.message or "Không thể gửi tin nhắn."}
    return {"ok": True, "message": "Đã gửi tin nhắn tới bộ phận hỗ trợ.", "ticket": res.data}


def layout(**kwargs: Any) -> Any:
    """Trang Theo dõi lỗi đã gửi (Phong cách Chat Workspace — không có nút Báo lỗi thừa)."""
    ctx = get_current_ctx()
    if ctx is None:
        return empty_state("Chưa đăng nhập", "Vui lòng đăng nhập để theo dõi phản hồi lỗi.")
    if "my_incidents" not in effective_menus(ctx):
        return empty_state("Không có quyền truy cập", "Vai trò hiện tại chưa được cấp quyền màn hình này.")

    status_options = [{"value": s, "label": STATUS_META[s][0]} for s in VALID_TICKET_STATUSES]
    teams, users = _load_meta_options(ctx)

    return dmc.Box(
        [
            dmc.NotificationContainer(id="my-inc-toast-slot", position="top-right", zIndex=9999),
            dcc.Store(id="my-inc-selected-store", data=None),
            dcc.Store(id="my-inc-refresh-store", data=0),
            build_bug_workflow_modals("my-inc", teams=teams, users=users),
            dmc.Modal(
                id="my-inc-lightbox-modal",
                title="Ảnh chụp màn hình đính kèm",
                size="xl",
                radius="lg",
                centered=True,
                opened=False,
                children=[
                    dmc.Stack(
                        [
                            html.Img(id="my-inc-lightbox-img", className="kb-lightbox-img", src=""),
                            dmc.Text(id="my-inc-lightbox-caption", size="xs", c="dimmed"),
                        ],
                        gap="xs",
                    )
                ],
            ),
            html.Div(
                className="ops-chat-workspace",
                children=[
                    html.Aside(
                        id="my-inc-master-col",
                        className="ops-rail-pane",
                        children=[
                            html.Div(
                                className="ops-rail-header",
                                children=[
                                    html.Div(
                                        className="chat-master-title-row",
                                        children=[
                                            html.H2("Theo dõi lỗi đã gửi", className="chat-page-title"),
                                            dmc.Group(
                                                [
                                                    dmc.Tooltip(
                                                        dcc.Link(
                                                            dmc.ActionIcon(
                                                                DashIconify(icon="lucide:calendar-days", width=15),
                                                                id="my-inc-cal-link-btn",
                                                                variant="light",
                                                                color="blue",
                                                                radius="xl",
                                                                size="md",
                                                                **{"aria-label": "Mở Lịch tháng xử lý"},
                                                            ),
                                                            href="/ops-incidents?view=calendar",
                                                        ),
                                                        label="Lịch tháng",
                                                    ),
                                                    dmc.Tooltip(
                                                        dmc.ActionIcon(
                                                            DashIconify(icon="lucide:refresh-cw", width=15),
                                                            id="my-inc-refresh-btn",
                                                            variant="light",
                                                            color="blue",
                                                            radius="xl",
                                                            size="md",
                                                            **{"aria-label": "Tải lại danh sách"},
                                                        ),
                                                        label="Tải lại danh sách",
                                                    ),
                                                ],
                                                gap="xs",
                                            ),
                                        ],
                                    ),
                                    dmc.SegmentedControl(
                                        id="my-inc-scope",
                                        value="reported",
                                        size="xs",
                                        radius="xl",
                                        fullWidth=True,
                                        data=[
                                            {"value": "reported", "label": "Tôi gửi"},
                                            {"value": "assigned", "label": "Giao cho tôi"},
                                            {"value": "pending_approval", "label": "Chờ tôi duyệt"},
                                        ],
                                    ),
                                    dmc.Group(
                                        [
                                            dmc.TextInput(
                                                id="my-inc-search",
                                                placeholder="Tìm mã phiếu, tiêu đề...",
                                                leftSection=DashIconify(icon="lucide:search", width=14),
                                                radius="xl",
                                                size="xs",
                                                debounce=300,
                                                style={"flex": 1, "minWidth": 0},
                                            ),
                                            dmc.Select(
                                                id="my-inc-status",
                                                placeholder="Trạng thái",
                                                data=status_options,
                                                clearable=True,
                                                radius="xl",
                                                size="xs",
                                                w=130,
                                            ),
                                        ],
                                        gap="xs",
                                        wrap="nowrap",
                                    ),
                                ],
                            ),
                            html.Div(id="my-inc-master-list", className="ops-rail-scroll"),
                        ],
                    ),
                    html.Section(
                        id="my-inc-detail-col",
                        className="ops-detail-canvas",
                        children=[html.Div(id="my-inc-detail-pane")],
                    ),
                ],
            ),
        ],
        className="ops-page",
    )


@callback(
    Output("my-inc-master-list", "children"),
    Output("my-inc-selected-store", "data"),
    Input("my-inc-search", "value"),
    Input("my-inc-status", "value"),
    Input("my-inc-scope", "value"),
    Input("my-inc-refresh-btn", "n_clicks"),
    Input("my-inc-refresh-store", "data"),
    State("my-inc-selected-store", "data"),
    State("app-location", "search"),
)
def handle_load_my_tickets_list(
    search: str | None,
    status: str | None,
    view_mode: str | None,
    _refresh_clicks: int | None,
    _tick: int | None,
    selected_id: int | None,
    query_search: str | None,
) -> tuple[Any, Any]:
    ctx = get_current_ctx()
    target_id = selected_id if selected_id is not None else _parse_query_ticket_id(query_search)
    node, meta = render_my_tickets_master(
        ctx,
        status,
        search,
        target_id,
        view_mode=str(view_mode or "reported"),
    )
    visible_ids = set(meta.get("visible_ids") or [])
    next_id = target_id if (target_id is not None and target_id in visible_ids) else meta.get("first_id")
    out_sel: Any = dash.no_update if next_id == selected_id else next_id
    return node, out_sel


@callback(
    Output("my-inc-selected-store", "data", allow_duplicate=True),
    Input({"type": "my-inc-tkt-row", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def handle_select_my_ticket_row(n_clicks: list[int | None] | None) -> int:
    if not any(c for c in (n_clicks or []) if c):
        raise dash.exceptions.PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict) or trig.get("index") is None:
        raise dash.exceptions.PreventUpdate
    return int(trig["index"])


@callback(
    Output("my-inc-detail-pane", "children"),
    Input("my-inc-selected-store", "data"),
    Input("my-inc-refresh-store", "data"),
    State("my-inc-detail-tab-store", "data"),
)
def handle_render_my_ticket_detail(
    selected_id: int | None, _tick: int | None, active_tab: str | None = "overview"
) -> Any:
    ctx = get_current_ctx()
    teams, users = _load_meta_options(ctx)
    return render_my_ticket_detail(ctx, selected_id, teams=teams, users=users, active_tab=str(active_tab or "overview"))


@callback(
    Output("my-inc-refresh-store", "data"),
    Output("my-inc-toast-slot", "sendNotifications"),
    Input({"type": "my-inc-chat-send-btn", "index": ALL}, "n_clicks"),
    State({"type": "my-inc-chat-input", "index": ALL}, "value"),
    State({"type": "my-inc-chat-reply-store", "index": ALL}, "data"),
    State("my-inc-refresh-store", "data"),
    prevent_initial_call=True,
)
def handle_send_my_ticket_chat(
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
    res = send_my_ticket_chat_action(
        ctx,
        ticket_id=tid,
        body=body_vals[0] if body_vals else "",
        reply_to_comment_id=rep_id,
    )
    if not res["ok"]:
        return dash.no_update, [toast_error(str(res["message"]))]
    return int(tick or 0) + 1, dash.no_update


register_bug_workflow_callbacks(
    prefix="my-inc",
    selected_store_id="my-inc-selected-store",
    refresh_store_id="my-inc-refresh-store",
    toast_slot_id="my-inc-toast-slot",
)


@callback(
    Output("my-inc-lightbox-modal", "opened"),
    Output("my-inc-lightbox-img", "src"),
    Output("my-inc-lightbox-caption", "children"),
    Input({"type": "my-inc-att-thumb", "index": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def handle_open_my_inc_lightbox(n_clicks: list[int | None] | None) -> tuple[bool, str, str]:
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


dash.clientside_callback(
    """
    function(selTicketId) {
        var box = document.getElementById("my-inc-master-list");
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
    Output("my-inc-master-list", "data-selected"),
    Input("my-inc-selected-store", "data"),
)
