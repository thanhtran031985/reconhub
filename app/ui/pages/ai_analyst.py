"""Trang AI Report Analyst (/ai-analyst) — Task 1003.

Bố cục Fluent Compact Master–Detail tái sử dụng trực tiếp layout & CSS của
Chat nội bộ (`/chat`, task 131) cho vùng hỏi đáp bên trái (~38%) và Output
Canvas 3 tab (Biểu đồ & Tóm tắt · Bảng dữ liệu · Kiểm chứng & SQL) bên phải (~62%).
"""

from __future__ import annotations

import json
from typing import Any, cast

import dash
import dash_ag_grid as dag
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html, no_update
from dash_iconify import DashIconify

from app.core.session import get_current_ctx
from app.schemas.ai_analyst import AiAnalystAskDTO, AiAnalystRetestDTO, AiAnalystSessionCreateDTO
from app.services.ai_analyst import (
    ask_question,
    create_session,
    delete_session,
    get_session_detail,
    list_active_models_for_analyst,
    list_ollama_models_for_analyst,
    list_sessions,
    retest_message,
)
from app.services.perm import effective_menus
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.grid_defaults import GRID_DEFAULTS
from app.ui.components.kpi_card import kpi_card
from app.ui.components.semantic_visuals import _CHART_DARK, _CHART_LIGHT, _CHART_SERIES, _CHART_SERIES_DARK

MENU_CODE = "ai_analyst"

dash.register_page(  # type: ignore[no-untyped-call]
    __name__,
    path="/ai-analyst",
    name="Trợ lý AI Dữ liệu",
    title="Trợ lý AI Dữ liệu — ReconHub",
)

_SAMPLE_QUESTIONS: tuple[str, ...] = (
    "Tổng doanh thu theo chi nhánh",
    "Xu hướng số lượng giao dịch theo tháng",
    "Top 5 đơn vị có giá trị cao nhất",
)


def _no_permission_view() -> Any:
    return html.Div(
        dmc.Alert(
            "Bạn chưa được cấp quyền truy cập chức năng Trợ lý AI Dữ liệu. Vui lòng liên hệ quản trị viên.",
            title="Không có quyền truy cập",
            color="yellow",
            icon=DashIconify(icon="lucide:lock", width=18),
        ),
        className="chat-gate-wrap",
    )


def _format_num(val: Any) -> str:
    if val is None or val == "":
        return "—"
    try:
        num = float(val)
        if num == 0:
            return "0"
        if num.is_integer():
            return f"{int(num):,}"
        return f"{num:,.2f}".rstrip("0").rstrip(".")
    except (ValueError, TypeError):
        return str(val)


def _render_table_grid(columns: list[dict[str, Any]], rows: list[dict[str, Any]]) -> Any:
    if not columns or not rows:
        return empty_state(title="Chưa có dữ liệu bảng", description="Hãy đặt câu hỏi để AI truy vấn dữ liệu.")
    col_defs: list[dict[str, Any]] = []
    for col in columns:
        key = str(col.get("key") or col.get("name") or "")
        label = str(col.get("label") or col.get("display_name") or key)
        dtype = str(col.get("data_type") or "STRING").upper()
        cdef: dict[str, Any] = {
            "field": key,
            "headerName": label,
            "sortable": True,
            "filter": True,
            "resizable": True,
            "minWidth": 130,
        }
        if dtype in ("NUMBER", "DECIMAL", "INT", "FLOAT", "INTEGER"):
            cdef["type"] = "numericColumn"
        col_defs.append(cdef)
    return dag.AgGrid(
        id="ai-analyst-result-grid",
        rowData=rows,
        columnDefs=col_defs,
        defaultColDef={"flex": 1, "minWidth": 120, "sortable": True, "filter": True, "resizable": True},
        dashGridOptions={**GRID_DEFAULTS, "pagination": True, "paginationPageSize": 50},
        style={"height": "100%", "width": "100%"},
    )


def render_output_visual(
    *,
    chart_spec: dict[str, Any] | None,
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    dark_mode: bool = False,
) -> Any:
    """Dựng biểu đồ Plotly / KPI Card / Table tương thích Sáng/Tối."""
    if not columns or not rows:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Chọn hoặc đặt một câu hỏi tiếng Việt ở khung chat bên trái để xem phân tích.",
        )

    spec = chart_spec or {}
    ctype = str(spec.get("chart_type") or "bar").lower()
    title = str(spec.get("title") or "Kết quả phân tích")
    col_keys = [str(c.get("key") or c.get("name") or "") for c in columns]

    if ctype == "table":
        return html.Div(_render_table_grid(columns, rows), style={"height": "420px", "width": "100%"})

    x_field = str(spec.get("x_field") or (col_keys[0] if col_keys else ""))
    y_fields = [str(y) for y in (spec.get("y_fields") or []) if str(y) in col_keys]
    if not y_fields:
        num_cols = [
            str(c.get("key") or c.get("name") or "")
            for c in columns
            if str(c.get("data_type") or "").upper() in ("NUMBER", "DECIMAL", "INT", "FLOAT", "INTEGER")
        ]
        y_fields = num_cols[:2] or ([col_keys[-1]] if col_keys else [])

    if ctype == "kpi" and y_fields:
        val = rows[0].get(y_fields[0])
        return html.Div(
            kpi_card(
                label=title or y_fields[0],
                value=_format_num(val),
                icon="lucide:trending-up",
            ),
            style={"maxWidth": "360px"},
        )

    palette = _CHART_SERIES_DARK if dark_mode else _CHART_SERIES
    chart_tokens = _CHART_DARK if dark_mode else _CHART_LIGHT
    font_color = chart_tokens["font"]
    grid_color = chart_tokens["grid"]
    paper_color = "rgba(0,0,0,0)"

    x_vals = [str(r.get(x_field, "")) for r in rows]
    traces: list[dict[str, Any]] = []
    if ctype == "pie" and y_fields:
        traces.append(
            {
                "type": "pie",
                "labels": x_vals,
                "values": [r.get(y_fields[0], 0) for r in rows],
                "hole": 0.35,
                "marker": {"colors": list(palette)},
            }
        )
    else:
        chart_mode = "lines+markers" if ctype == "line" else None
        trace_type = "scatter" if ctype == "line" else "bar"
        for idx, yf in enumerate(y_fields):
            tr: dict[str, Any] = {
                "type": trace_type,
                "name": yf,
                "x": x_vals,
                "y": [r.get(yf, 0) for r in rows],
                "marker": {"color": palette[idx % len(palette)]},
            }
            if chart_mode:
                tr["mode"] = chart_mode
            traces.append(tr)

    fig = {
        "data": traces,
        "layout": {
            "title": {"text": title, "font": {"size": 14, "color": font_color}},
            "paper_bgcolor": paper_color,
            "plot_bgcolor": paper_color,
            "font": {"color": font_color, "size": 12},
            "margin": {"l": 48, "r": 20, "t": 44, "b": 48},
            "xaxis": {"gridcolor": grid_color},
            "yaxis": {"gridcolor": grid_color},
            "height": 380,
        },
    }
    return dcc.Graph(
        id="ai-analyst-chart-graph",
        figure=fig,
        config={"displayModeBar": True, "responsive": True},
        style={"width": "100%"},
    )


def _render_chat_messages(messages: list[dict[str, Any]], active_msg_id: int | None) -> Any:
    if not messages:
        return html.Div(
            [
                empty_state(
                    title="Sẵn sàng hỏi đáp dữ liệu",
                    description="Chọn Semantic Model bên trên rồi nhập câu hỏi tiếng Việt hoặc bấm một gợi ý bên dưới.",
                ),
                html.Div(
                    [
                        html.Button(
                            q,
                            type="button",
                            id={"type": "ai-analyst-sample-chip", "idx": idx},
                            className="ai-analyst-sample-chip",
                        )
                        for idx, q in enumerate(_SAMPLE_QUESTIONS)
                    ],
                    className="ai-analyst-samples-row",
                ),
            ]
        )

    items: list[Any] = []
    for msg in messages:
        is_user = str(msg.get("role") or "") == "USER"
        mid = int(msg["id"])
        row_cls = "ai-analyst-msg-row " + ("ai-analyst-msg-user" if is_user else "ai-analyst-msg-assistant")
        bubble_cls = "ai-analyst-bubble " + ("ai-analyst-bubble-user" if is_user else "ai-analyst-bubble-assistant")
        children: list[Any] = [html.Div(str(msg.get("content") or ""))]
        if not is_user:
            status = str(msg.get("status") or "OK")
            meta_parts: list[Any] = []
            if status == "ERROR":
                meta_parts.append(dmc.Badge("Lỗi", color="red", size="xs", variant="light"))
            else:
                rc = msg.get("row_count")
                dur = msg.get("duration_ms")
                meta_parts.append(
                    dmc.Badge(f"{rc if rc is not None else 0} dòng", color="blue", size="xs", variant="light")
                )
                if dur is not None:
                    meta_parts.append(html.Span(f"{dur} ms"))
                if msg.get("intent"):
                    is_selected = active_msg_id == mid
                    meta_parts.append(
                        dmc.Button(
                            "Đang xem" if is_selected else "Xem kết quả",
                            id={"type": "ai-analyst-select-msg", "msg_id": mid},
                            size="compact-xs",
                            variant="filled" if is_selected else "subtle",
                            color="blue",
                        )
                    )
            children.append(html.Div(meta_parts, className="ai-analyst-bubble-meta"))
        items.append(html.Div(html.Div(children, className=bubble_cls), className=row_cls))
    return html.Div(items, className="chat-stream-inner")


def layout(**_kwargs: Any) -> Any:
    ctx = get_current_ctx()
    if ctx is None or MENU_CODE not in effective_menus(ctx):
        return _no_permission_view()

    models_res = list_active_models_for_analyst(ctx)
    models = models_res.data if models_res.ok and isinstance(models_res.data, list) else []
    model_options = [
        {"value": f"{m['model_id']}:{m['active_version_id']}", "label": f"{m['name']} (v{m['version_no']})"}
        for m in models
    ]
    default_model_val = model_options[0]["value"] if model_options else None

    ollama_res = list_ollama_models_for_analyst(ctx)
    ollama_info = ollama_res.data if ollama_res.ok and isinstance(ollama_res.data, dict) else {"online": False, "models": []}
    ollama_models = list(cast(list[str], ollama_info.get("models") or []))
    ollama_options = [{"value": m, "label": m} for m in ollama_models]
    default_ollama = ollama_models[0] if ollama_models else "qwen2.5:7b"
    if default_ollama and not any(o["value"] == default_ollama for o in ollama_options):
        ollama_options.append({"value": default_ollama, "label": f"{default_ollama} (mặc định)"})

    sess_res = list_sessions(ctx)
    sessions = sess_res.data if sess_res.ok and isinstance(sess_res.data, list) else []
    sess_options = [{"value": str(s["id"]), "label": s["title"]} for s in sessions]
    default_sess_val = sess_options[0]["value"] if sess_options else None

    ollama_online = bool(ollama_info.get("online"))
    conn_badge_cls = "chat-conn-badge " + ("chat-conn-online" if ollama_online else "chat-conn-offline")
    conn_label = "Ollama sẵn sàng" if ollama_online else "Ollama ngoại tuyến"

    return html.Div(
        id="ai-analyst-page-root",
        className="ai-analyst-page-root",
        children=[
            dcc.Store(id="ai-analyst-state-store", data={"session_id": int(default_sess_val) if default_sess_val else None, "active_msg_id": None}),
            html.Div(
                className="chat-workspace ai-analyst-workspace",
                children=[
                    # Trái: Khung Chat theo thiết kế Chat nội bộ
                    html.Aside(
                        className="ai-analyst-chat-pane",
                        children=[
                            html.Div(
                                className="chat-master-header",
                                children=[
                                    html.Div(
                                        className="chat-master-title-row",
                                        children=[
                                            html.Div(
                                                className="chat-title-group",
                                                children=[
                                                    html.H2("Trợ lý AI Dữ liệu", className="chat-page-title"),
                                                    html.Span(
                                                        [html.Span(className="chat-conn-dot"), html.Span(conn_label)],
                                                        id="ai-analyst-ollama-badge",
                                                        className=conn_badge_cls,
                                                    ),
                                                ],
                                            ),
                                            dmc.Group(
                                                gap="xs",
                                                children=[
                                                    dmc.Tooltip(
                                                        dmc.ActionIcon(
                                                            DashIconify(icon="lucide:square-pen", width=16),
                                                            id="ai-analyst-btn-new-session",
                                                            variant="light",
                                                            color="blue",
                                                            **cast(dict[str, Any], {"aria-label": "Phiên hỏi đáp mới"}),
                                                        ),
                                                        label="Tạo phiên hỏi đáp mới",
                                                    ),
                                                    dmc.Tooltip(
                                                        dmc.ActionIcon(
                                                            DashIconify(icon="lucide:trash-2", width=16),
                                                            id="ai-analyst-btn-delete-session",
                                                            variant="subtle",
                                                            color="red",
                                                            disabled=default_sess_val is None,
                                                            **cast(dict[str, Any], {"aria-label": "Xóa phiên hiện tại"}),
                                                        ),
                                                        label="Xóa phiên hiện tại",
                                                    ),
                                                ],
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            html.Div(
                                className="ai-analyst-controls-bar",
                                children=[
                                    dmc.Select(
                                        id="ai-analyst-model-select",
                                        label="Semantic Model (ACTIVE)",
                                        data=model_options,
                                        value=default_model_val,
                                        placeholder="Chọn mô hình...",
                                        size="xs",
                                        searchable=True,
                                    ),
                                    dmc.Select(
                                        id="ai-analyst-ollama-select",
                                        label="Model Ollama Local",
                                        data=ollama_options,
                                        value=default_ollama,
                                        size="xs",
                                        searchable=True,
                                    ),
                                ],
                            ),
                            html.Div(
                                className="ai-analyst-session-bar",
                                children=[
                                    html.Div(
                                        className="ai-analyst-session-select",
                                        children=[
                                            dmc.Select(
                                                id="ai-analyst-session-select",
                                                label="Phiên hỏi đáp",
                                                data=sess_options,
                                                value=default_sess_val,
                                                placeholder="Chưa có phiên nào — nhấn nút + hoặc gửi câu hỏi",
                                                size="xs",
                                                clearable=False,
                                            )
                                        ],
                                    ),
                                ],
                            ),
                            dcc.Loading(
                                id="ai-analyst-chat-loading",
                                type="circle",
                                parent_style={"flex": "1 1 0%", "minHeight": "0", "display": "flex", "flexDirection": "column"},
                                children=[
                                    html.Div(
                                        id="ai-analyst-messages-pane",
                                        className="chat-messages-pane",
                                        children=_render_chat_messages([], None),
                                    ),
                                ],
                            ),
                            html.Div(id="ai-analyst-chat-feedback", style={"padding": "0 var(--space-12)"}),
                            html.Div(
                                className="chat-composer-wrap",
                                children=[
                                    html.Div(
                                        className="chat-composer",
                                        children=[
                                            dmc.Textarea(
                                                id="ai-analyst-question-input",
                                                placeholder="Nhập câu hỏi phân tích dữ liệu bằng tiếng Việt...",
                                                autosize=True,
                                                minRows=1,
                                                maxRows=4,
                                                variant="unstyled",
                                                style={"flex": "1 1 0%"},
                                            ),
                                            html.Button(
                                                DashIconify(icon="lucide:send", width=16),
                                                id="ai-analyst-btn-send",
                                                type="button",
                                                className="chat-send-circle-btn",
                                                title="Gửi câu hỏi",
                                                **cast(dict[str, Any], {"aria-label": "Gửi câu hỏi"}),
                                            ),
                                        ],
                                    )
                                ],
                            ),
                        ],
                    ),
                    # Phải: Output Canvas 3 tab
                    html.Section(
                        className="ai-analyst-output-pane",
                        children=[
                            html.Div(
                                className="ai-analyst-output-toolbar",
                                children=[
                                    html.Div(
                                        className="ai-analyst-toolbar-group",
                                        children=[
                                            dmc.Select(
                                                id="ai-analyst-chart-type-select",
                                                data=[
                                                    {"value": "bar", "label": "Biểu đồ Cột (Bar)"},
                                                    {"value": "line", "label": "Biểu đồ Đường (Line)"},
                                                    {"value": "pie", "label": "Biểu đồ Tròn (Pie)"},
                                                    {"value": "kpi", "label": "Thẻ KPI"},
                                                    {"value": "table", "label": "Bảng số liệu"},
                                                ],
                                                value="bar",
                                                size="xs",
                                                w=175,
                                            ),
                                            dmc.Button(
                                                "Chạy lại Test",
                                                id="ai-analyst-btn-retest",
                                                leftSection=DashIconify(icon="lucide:play", width=14),
                                                size="xs",
                                                variant="light",
                                                disabled=True,
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        className="ai-analyst-toolbar-group",
                                        children=[
                                            dmc.Anchor(
                                                dmc.Button(
                                                    "Xuất Excel",
                                                    id="ai-analyst-btn-export-xlsx",
                                                    leftSection=DashIconify(icon="lucide:file-spreadsheet", width=14),
                                                    size="xs",
                                                    variant="default",
                                                    disabled=True,
                                                ),
                                                id="ai-analyst-link-export-xlsx",
                                                href="#",
                                                target="_blank",
                                            ),
                                            dmc.Anchor(
                                                dmc.Button(
                                                    "Xuất Word",
                                                    id="ai-analyst-btn-export-docx",
                                                    leftSection=DashIconify(icon="lucide:file-text", width=14),
                                                    size="xs",
                                                    variant="default",
                                                    disabled=True,
                                                ),
                                                id="ai-analyst-link-export-docx",
                                                href="#",
                                                target="_blank",
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            dmc.Tabs(
                                id="ai-analyst-output-tabs",
                                value="chart",
                                className="ai-analyst-tabs-root",
                                children=[
                                    dmc.TabsList(
                                        children=[
                                            dmc.TabsTab("Biểu đồ & Tóm tắt", value="chart", leftSection=DashIconify(icon="lucide:bar-chart-2", width=14)),
                                            dmc.TabsTab("Bảng dữ liệu", value="table", leftSection=DashIconify(icon="lucide:table-2", width=14)),
                                            dmc.TabsTab("Kiểm chứng & SQL (Test)", value="sql", leftSection=DashIconify(icon="lucide:code-2", width=14)),
                                        ]
                                    ),
                                    dmc.TabsPanel(
                                        id="ai-analyst-panel-chart",
                                        value="chart",
                                        className="ai-analyst-tab-panel",
                                        children=render_output_visual(chart_spec=None, columns=[], rows=[]),
                                    ),
                                    dmc.TabsPanel(
                                        id="ai-analyst-panel-table",
                                        value="table",
                                        className="ai-analyst-tab-panel",
                                        children=_render_table_grid([], []),
                                    ),
                                    dmc.TabsPanel(
                                        id="ai-analyst-panel-sql",
                                        value="sql",
                                        className="ai-analyst-tab-panel",
                                        children=empty_state(
                                            title="Chưa có truy vấn kiểm chứng",
                                            description="SQL biên dịch an toàn và SemanticQueryIntent JSON sẽ hiển thị tại đây.",
                                        ),
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )


def _render_sql_panel(msg: dict[str, Any] | None) -> Any:
    if not msg or not msg.get("compiled_sql"):
        return empty_state(
            title="Chưa có truy vấn kiểm chứng",
            description="SQL biên dịch an toàn và SemanticQueryIntent JSON sẽ hiển thị tại đây.",
        )
    intent_pretty = json.dumps(msg.get("intent") or {}, ensure_ascii=False, indent=2)
    binds_pretty = json.dumps(msg.get("binds") or {}, ensure_ascii=False, indent=2)
    return dmc.Stack(
        gap="sm",
        children=[
            dmc.Group(
                gap="sm",
                children=[
                    dmc.Badge(f"Số dòng: {msg.get('row_count') or 0}", color="blue", variant="light"),
                    dmc.Badge(f"Thời gian: {msg.get('duration_ms') or 0} ms", color="teal", variant="light"),
                ],
            ),
            dmc.Text("SQL biên dịch an toàn (chỉ đọc, bind param):", fw=600, size="xs"),
            html.Pre(str(msg.get("compiled_sql") or ""), className="ai-analyst-sql-box"),
            dmc.Text("SemanticQueryIntent JSON:", fw=600, size="xs"),
            html.Pre(intent_pretty, className="ai-analyst-sql-box"),
            dmc.Text("Bind Parameters:", fw=600, size="xs"),
            html.Pre(binds_pretty, className="ai-analyst-sql-box"),
        ],
    )


def _render_output_panels(
    msg: dict[str, Any] | None,
    qdata: dict[str, Any] | None,
    *,
    dark_mode: bool = False,
) -> tuple[Any, Any, Any, str, bool, str, bool, str, bool]:
    if not msg or not qdata:
        empty_chart = render_output_visual(chart_spec=None, columns=[], rows=[], dark_mode=dark_mode)
        empty_tbl = _render_table_grid([], [])
        empty_sql = _render_sql_panel(None)
        return empty_chart, empty_tbl, empty_sql, "bar", True, "#", True, "#", True

    cols = list(qdata.get("columns") or [])
    rows = list(qdata.get("rows") or [])
    chart_spec = msg.get("chart_spec") or {}
    ctype = str(chart_spec.get("chart_type") or "bar").lower()
    summary_text = str(msg.get("content") or "")
    chart_body = dmc.Stack(
        gap="sm",
        children=[
            dmc.Paper(dmc.Text(summary_text, size="sm"), p="sm", withBorder=True, radius="md") if summary_text else None,
            render_output_visual(chart_spec=chart_spec, columns=cols, rows=rows, dark_mode=dark_mode),
        ],
    )
    tbl_body = html.Div(_render_table_grid(cols, rows), style={"height": "460px", "width": "100%"})
    sql_body = _render_sql_panel(msg)
    mid = int(msg["id"])
    return (
        chart_body,
        tbl_body,
        sql_body,
        ctype,
        False,
        f"/download/ai-analyst-export/{mid}?fmt=xlsx",
        False,
        f"/download/ai-analyst-export/{mid}?fmt=docx",
        False,
    )


@callback(
    Output("ai-analyst-question-input", "value", allow_duplicate=True),
    Input({"type": "ai-analyst-sample-chip", "idx": ALL}, "n_clicks"),
    prevent_initial_call=True,
)
def on_sample_chip_click(clicks: list[int | None]) -> Any:
    if not any(clicks or []):
        return no_update
    trig = dash.ctx.triggered_id
    if isinstance(trig, dict) and "idx" in trig:
        idx = int(trig["idx"])
        if 0 <= idx < len(_SAMPLE_QUESTIONS):
            return _SAMPLE_QUESTIONS[idx]
    return no_update


@callback(
    Output("ai-analyst-state-store", "data"),
    Output("ai-analyst-session-select", "data"),
    Output("ai-analyst-session-select", "value"),
    Output("ai-analyst-btn-delete-session", "disabled"),
    Output("ai-analyst-messages-pane", "children"),
    Output("ai-analyst-panel-chart", "children"),
    Output("ai-analyst-panel-table", "children"),
    Output("ai-analyst-panel-sql", "children"),
    Output("ai-analyst-chart-type-select", "value"),
    Output("ai-analyst-btn-retest", "disabled"),
    Output("ai-analyst-link-export-xlsx", "href"),
    Output("ai-analyst-btn-export-xlsx", "disabled"),
    Output("ai-analyst-link-export-docx", "href"),
    Output("ai-analyst-btn-export-docx", "disabled"),
    Output("ai-analyst-chat-feedback", "children"),
    Output("ai-analyst-question-input", "value"),
    Input("ai-analyst-btn-new-session", "n_clicks"),
    Input("ai-analyst-btn-delete-session", "n_clicks"),
    Input("ai-analyst-session-select", "value"),
    Input("ai-analyst-btn-send", "n_clicks"),
    Input("ai-analyst-btn-retest", "n_clicks"),
    Input("ai-analyst-chart-type-select", "value"),
    Input({"type": "ai-analyst-select-msg", "msg_id": ALL}, "n_clicks"),
    State("ai-analyst-state-store", "data"),
    State("ai-analyst-model-select", "value"),
    State("ai-analyst-ollama-select", "value"),
    State("ai-analyst-question-input", "value"),
    prevent_initial_call=True,
)
def on_analyst_action(
    _new_clicks: int | None,
    _del_clicks: int | None,
    selected_sess: str | None,
    _send_clicks: int | None,
    _retest_clicks: int | None,
    chart_type_val: str | None,
    select_msg_clicks: list[int | None],
    state_data: dict[str, Any] | None,
    model_val: str | None,
    ollama_val: str | None,
    question_val: str | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * 16

    trig = dash.ctx.triggered_id
    state = dict(state_data or {})
    sess_id: int | None = int(selected_sess) if selected_sess else state.get("session_id")
    active_msg_id: int | None = state.get("active_msg_id")
    feedback: Any = None
    clear_q: Any = no_update

    def _reload_sessions(target_id: int | None) -> tuple[list[dict[str, str]], str | None]:
        sres = list_sessions(ctx)
        slist = sres.data if sres.ok and isinstance(sres.data, list) else []
        opts = [{"value": str(s["id"]), "label": s["title"]} for s in slist]
        val = str(target_id) if target_id and any(o["value"] == str(target_id) for o in opts) else (opts[0]["value"] if opts else None)
        return opts, val

    if trig == "ai-analyst-btn-new-session":
        if not model_val or ":" not in model_val:
            feedback = error_state(title="Thiếu mô hình", message="Vui lòng chọn một Semantic Model ACTIVE trước khi tạo phiên.")
            return (no_update,) * 14 + (feedback, no_update)
        mid_s, vid_s = model_val.split(":", 1)
        cres = create_session(
            ctx,
            AiAnalystSessionCreateDTO(
                title="Phân tích dữ liệu mới",
                model_id=int(mid_s),
                model_version_id=int(vid_s),
                ollama_model=str(ollama_val or "qwen2.5:7b"),
            ),
        )
        if not cres.ok or not isinstance(cres.data, dict):
            feedback = error_state(title="Không tạo được phiên", message=cres.message or "Lỗi tạo phiên.")
            return (no_update,) * 14 + (feedback, no_update)
        sess_id = int(cres.data["id"])
        active_msg_id = None

    elif trig == "ai-analyst-btn-delete-session" and sess_id:
        dres = delete_session(ctx, sess_id)
        if not dres.ok:
            feedback = error_state(title="Không xóa được phiên", message=dres.message or "Lỗi xóa phiên.")
            return (no_update,) * 14 + (feedback, no_update)
        sess_id = None
        active_msg_id = None

    elif trig == "ai-analyst-btn-send":
        qtext = (question_val or "").strip()
        if not qtext:
            feedback = error_state(title="Thiếu câu hỏi", message="Vui lòng nhập câu hỏi tiếng Việt trước khi gửi.")
            return (no_update,) * 14 + (feedback, no_update)
        if not sess_id:
            if not model_val or ":" not in model_val:
                feedback = error_state(title="Thiếu mô hình", message="Cần có ít nhất một Semantic Model ACTIVE.")
                return (no_update,) * 14 + (feedback, no_update)
            mid_s, vid_s = model_val.split(":", 1)
            cres = create_session(
                ctx,
                AiAnalystSessionCreateDTO(
                    title=qtext[:80],
                    model_id=int(mid_s),
                    model_version_id=int(vid_s),
                    ollama_model=str(ollama_val or "qwen2.5:7b"),
                ),
            )
            if not cres.ok or not isinstance(cres.data, dict):
                feedback = error_state(title="Không tạo được phiên", message=cres.message or "Lỗi tạo phiên.")
                return (no_update,) * 14 + (feedback, no_update)
            sess_id = int(cres.data["id"])

        ares = ask_question(
            ctx,
            AiAnalystAskDTO(session_id=sess_id, question=qtext, ollama_model=ollama_val),
        )
        clear_q = ""
        if not ares.ok or not isinstance(ares.data, dict):
            feedback = error_state(title="Truy vấn chưa thành công", message=ares.message or "Lỗi phân tích AI.")
        else:
            active_msg_id = int(ares.data["assistant_message"]["id"])

    elif isinstance(trig, dict) and trig.get("type") == "ai-analyst-select-msg":
        if not any(select_msg_clicks or []):
            return (no_update,) * 16
        active_msg_id = int(trig["msg_id"])

    elif trig in ("ai-analyst-btn-retest", "ai-analyst-chart-type-select") and active_msg_id:
        rres = retest_message(
            ctx,
            AiAnalystRetestDTO(
                msg_id=int(active_msg_id),
                chart_type=cast(Any, chart_type_val or "bar"),
            ),
        )
        if not rres.ok:
            feedback = error_state(title="Chạy lại Test thất bại", message=rres.message or "Lỗi chạy lại truy vấn.")

    opts, sess_val = _reload_sessions(sess_id)
    final_sess_id = int(sess_val) if sess_val else None

    messages: list[dict[str, Any]] = []
    active_msg: dict[str, Any] | None = None
    qdata: dict[str, Any] | None = None

    if final_sess_id:
        det = get_session_detail(ctx, final_sess_id)
        if det.ok and isinstance(det.data, dict):
            messages = list(det.data.get("messages") or [])
            ok_asst = [m for m in messages if m.get("role") == "ASSISTANT" and m.get("intent")]
            if active_msg_id is not None:
                active_msg = next((m for m in ok_asst if int(m["id"]) == int(active_msg_id)), None)
            if active_msg is None and ok_asst:
                active_msg = ok_asst[-1]
                active_msg_id = int(active_msg["id"])
            if active_msg is not None:
                rr = retest_message(ctx, AiAnalystRetestDTO(msg_id=int(active_msg["id"])))
                if rr.ok and isinstance(rr.data, dict):
                    qdata = rr.data.get("query_result")

    out_panels = _render_output_panels(active_msg, qdata)
    new_state = {"session_id": final_sess_id, "active_msg_id": active_msg_id}
    return (
        new_state,
        opts,
        sess_val,
        final_sess_id is None,
        _render_chat_messages(messages, active_msg_id),
        *out_panels,
        feedback,
        clear_q,
    )
