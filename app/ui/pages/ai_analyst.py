"""Trang AI Report Analyst (/ai-analyst) — Task 1003.

Bố cục AI hiện đại 3 vùng:
1. Sidebar trái (thu gọn/mở rộng): Danh sách phiên chat + nút Phiên mới / Xóa phiên.
2. Khung Chat chính giữa:
   - Header + Thanh chọn Semantic Model / Ollama / Timeout + nút Chọn trường LLM (Tree).
   - 1 Toolbar cố định luôn nằm trên & trái khung chat (Cột · Đường · Tròn · Bảng (mặc định) · KPI | Xuất Excel · Xuất Word · Kiểm chứng & SQL).
   - Luồng chat hiển thị Realtime Trace và kết quả trực tiếp ngay trong bong bóng AI (dmc.Table phân trang 20 dòng/trang, Biểu đồ Plotly, Thẻ KPI).
3. Slider phải (ẩn mặc định): Kiểm chứng & SQL (Test), trượt mở khi bấm Kiểm chứng & SQL.
"""

from __future__ import annotations

import json
import math
from decimal import Decimal
from typing import Any, cast

import dash
import dash_mantine_components as dmc
from dash import ALL, Input, Output, State, callback, dcc, html, no_update
from dash_iconify import DashIconify

from app.core.session import get_current_ctx
from app.schemas.ai_analyst import (
    DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS,
    AiAnalystAskDTO,
    AiAnalystModelFieldCfgDTO,
    AiAnalystRetestDTO,
    AiAnalystSampleQuestionsCfgDTO,
    AiAnalystSessionCreateDTO,
)
from app.services.ai_analyst import (
    DEFAULT_AI_ANALYST_TIMEOUT_SEC,
    _decimal_to_py_num,
    _to_decimal_num,
    compute_matrix_totals,
    configure_message_matrix_view,
    create_session,
    delete_session,
    get_cached_query_result,
    get_message_detail,
    get_message_table_page,
    get_model_ai_fields_config,
    get_model_sample_questions_cfg,
    get_running_message_progress,
    get_session_detail,
    list_active_models_for_analyst,
    list_ollama_models_for_analyst,
    list_sessions,
    normalize_matrix_options,
    retest_message,
    save_model_ai_fields_config,
    save_model_sample_questions_cfg,
    start_ask_job,
    switch_message_chart_view,
)
from app.services.perm import effective_menus
from app.ui.components.alert_box import alert_box
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.kpi_card import kpi_card
from app.ui.components.semantic_visuals import (
    _CHART_DARK,
    _CHART_LIGHT,
    _CHART_SERIES,
    _CHART_SERIES_DARK,
)

MENU_CODE = "ai_analyst"

dash.register_page(  # type: ignore[no-untyped-call]
    __name__,
    path="/ai-analyst",
    name="Trợ lý AI Dữ liệu",
    title="Trợ lý AI Dữ liệu — ReconHub",
)

_SAMPLE_QUESTIONS: tuple[str, ...] = DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS
_TABLE_PAGE_SIZE = 20

_ANALYST_THINKING_OPTIONS: list[dict[str, str]] = [
    {"label": "Think: Auto", "value": "auto"},
    {"label": "Think: Off", "value": "off"},
    {"label": "Think: Low", "value": "low"},
    {"label": "Think: Medium", "value": "medium"},
    {"label": "Think: High", "value": "high"},
]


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


def _format_sec(duration_ms: Any) -> str:
    if duration_ms is None:
        return "0.00s"
    return f"{float(duration_ms) / 1000:.2f}s"


def _format_hhmm(iso_ts: Any) -> str:
    if not iso_ts:
        return ""
    s = str(iso_ts)
    if "T" in s and len(s) >= 16:
        return s[11:16]
    return s[:5]


def _render_dmc_table(
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    msg_id: int | None = None,
    page: int = 1,
    page_size: int = _TABLE_PAGE_SIZE,
    total_rows: int | None = None,
) -> Any:
    """Vẽ bảng kết quả bằng dmc.Table thuần (phân trang 20 dòng/trang, nhãn cột tiếng Việt)."""
    if not columns or not rows:
        return empty_state(title="Chưa có dữ liệu bảng", description="Không có dòng dữ liệu nào phù hợp.")
    col_keys = [str(c.get("key") or c.get("name") or "") for c in columns]
    col_labels = [str(c.get("label") or c.get("display_name") or k) for c, k in zip(columns, col_keys, strict=False)]
    col_types = [str(c.get("data_type") or "STRING").upper() for c in columns]

    display_rows = rows[:page_size]
    header = dmc.TableThead(
        dmc.TableTr([dmc.TableTh(lbl, style={"whiteSpace": "nowrap"}) for lbl in col_labels])
    )
    body_rows = []
    for row in display_rows:
        cells = []
        for idx, key in enumerate(col_keys):
            val = row.get(key)
            is_num = col_types[idx] in ("NUMBER", "DECIMAL", "INT", "FLOAT", "INTEGER")
            txt = _format_num(val) if is_num else ("—" if val is None else str(val))
            cells.append(
                dmc.TableTd(
                    txt,
                    style={"textAlign": "right" if is_num else "left", "whiteSpace": "nowrap"},
                )
            )
        body_rows.append(dmc.TableTr(cells))

    tbl = dmc.Table(
        striped=True,
        highlightOnHover=True,
        withTableBorder=True,
        withColumnBorders=True,
        stickyHeader=True,
        children=[header, dmc.TableTbody(body_rows)],
    )
    total = total_rows if total_rows is not None else len(rows)
    total_pages = max(1, math.ceil(total / max(1, page_size)))
    cur_page = max(1, min(page, total_pages))

    pager = (
        html.Div(
            className="ai-analyst-table-pager",
            children=[
                html.Span(f"Trang {cur_page}/{total_pages} · Hiển thị {len(display_rows)} / {total:,} dòng"),
                dmc.Group(
                    gap="xs",
                    children=[
                        dmc.Button(
                            "Trước",
                            id={"type": "ai-analyst-table-page", "msg_id": msg_id or 0, "dir": "prev"},
                            size="compact-xs",
                            variant="default",
                            disabled=(cur_page <= 1 or msg_id is None),
                        ),
                        dmc.Button(
                            "Sau",
                            id={"type": "ai-analyst-table-page", "msg_id": msg_id or 0, "dir": "next"},
                            size="compact-xs",
                            variant="default",
                            disabled=(cur_page >= total_pages or msg_id is None),
                        ),
                    ],
                )
                if total_pages > 1 and msg_id is not None
                else None,
            ],
        )
    )
    return html.Div([html.Div(tbl, className="ai-analyst-chat-table-wrap"), pager])


def _matrix_pill_chip(*, msg_id: int, axis: str, idx: str, label: str, active: bool) -> Any:
    """Chip dạng viên thuốc Mantine v8 (có icon check khi đang chọn, chuẩn Sáng/Tối không phụ thuộc cache CSS)."""
    return dmc.Button(
        label,
        id={"type": "ai-analyst-matrix-chip", "msg_id": int(msg_id), "axis": axis, "idx": idx},
        size="compact-xs",
        radius="xl",
        variant="light" if active else "default",
        color="blue" if active else "gray",
        fw=700 if active else 500,
        leftSection=DashIconify(icon="lucide:check", width=12) if active else None,
        className="ai-analyst-matrix-chip" + (" ai-analyst-matrix-chip-active" if active else ""),
    )


def _render_visual_chip_controls(
    *,
    avail_dims: list[dict[str, Any]],
    avail_measures: list[dict[str, Any]],
    options: dict[str, Any],
    msg_id: int | None,
    visual_kind: str = "matrix",
) -> Any:
    """Thanh chip Mantine v8 dùng chung cho Matrix và mọi loại Biểu đồ (Bar/Line/Pie/KPI)."""
    if msg_id is None:
        return None
    vkind = visual_kind.lower()
    show_measures = len(avail_measures) >= 2
    show_row_dims = vkind in ("matrix", "bar", "line", "pie") and len(avail_dims) >= 2
    show_col_dims = vkind in ("matrix", "bar", "line") and len(avail_dims) >= 2
    if not (show_measures or show_row_dims or show_col_dims):
        return None

    row_dims = [int(x) for x in (options.get("row_dims") or []) if isinstance(x, int)]
    col_dims = [int(x) for x in (options.get("col_dims") or []) if isinstance(x, int)]
    series_none = bool(options.get("series_none")) and vkind in ("bar", "line")
    raw_sel_m = options.get("measure_idx")
    sel_m: int | None = int(raw_sel_m) if isinstance(raw_sel_m, int) and not isinstance(raw_sel_m, bool) else None
    if vkind == "pie" and sel_m is None and avail_measures:
        sel_m = int(avail_measures[0]["idx"])

    sections: list[Any] = []
    if show_measures:
        m_chips: list[Any] = []
        if vkind != "pie":
            m_chips.append(
                _matrix_pill_chip(
                    msg_id=int(msg_id),
                    axis="measure",
                    idx="all",
                    label="Tất cả",
                    active=(sel_m is None),
                )
            )
        for m in avail_measures:
            mi = int(m["idx"])
            mlbl = str(m.get("label") or f"Chỉ số {mi + 1}")
            m_chips.append(
                _matrix_pill_chip(
                    msg_id=int(msg_id),
                    axis="measure",
                    idx=str(mi),
                    label=mlbl,
                    active=(sel_m == mi),
                )
            )
        sections.append(
            dmc.Group(
                gap="xs",
                wrap="wrap",
                align="center",
                className="ai-analyst-matrix-chip-group",
                children=[
                    dmc.Group(
                        gap=4,
                        wrap="nowrap",
                        align="center",
                        children=[
                            DashIconify(icon="lucide:sigma", width=13),
                            dmc.Text("Chỉ số:", size="xs", fw=700, c="dimmed"),
                        ],
                    ),
                    dmc.Group(gap=6, wrap="wrap", align="center", children=m_chips),
                ],
            )
        )

    if show_row_dims:
        row_title = "Hàng:" if vkind == "matrix" else ("Nhóm:" if vkind == "pie" else "Hàng (Trục X):")
        r_chips = [
            _matrix_pill_chip(
                msg_id=int(msg_id),
                axis="row",
                idx=str(int(d["idx"])),
                label=str(d.get("label") or f"Chiều {int(d['idx']) + 1}"),
                active=(int(d["idx"]) in row_dims),
            )
            for d in avail_dims
        ]
        if sections:
            sections.append(dmc.Divider(orientation="vertical"))
        sections.append(
            dmc.Group(
                gap="xs",
                wrap="wrap",
                align="center",
                className="ai-analyst-matrix-chip-group",
                children=[
                    dmc.Group(
                        gap=4,
                        wrap="nowrap",
                        align="center",
                        children=[
                            DashIconify(icon="lucide:rows-3", width=13),
                            dmc.Text(row_title, size="xs", fw=700, c="dimmed"),
                        ],
                    ),
                    dmc.Group(gap=6, wrap="wrap", align="center", children=r_chips),
                ],
            )
        )

    if show_col_dims:
        col_title = "Cột:" if vkind == "matrix" else "Cột (Phân nhóm):"
        c_chips: list[Any] = []
        if vkind in ("bar", "line"):
            c_chips.append(
                _matrix_pill_chip(
                    msg_id=int(msg_id),
                    axis="col",
                    idx="none",
                    label="Gộp chung",
                    active=series_none,
                )
            )
        for d in avail_dims:
            di = int(d["idx"])
            dlbl = str(d.get("label") or f"Chiều {di + 1}")
            c_chips.append(
                _matrix_pill_chip(
                    msg_id=int(msg_id),
                    axis="col",
                    idx=str(di),
                    label=dlbl,
                    active=(not series_none and di in col_dims),
                )
            )
        if sections:
            sections.append(dmc.Divider(orientation="vertical"))
        sections.append(
            dmc.Group(
                gap="xs",
                wrap="wrap",
                align="center",
                className="ai-analyst-matrix-chip-group",
                children=[
                    dmc.Group(
                        gap=4,
                        wrap="nowrap",
                        align="center",
                        children=[
                            DashIconify(icon="lucide:columns-3", width=13),
                            dmc.Text(col_title, size="xs", fw=700, c="dimmed"),
                        ],
                    ),
                    dmc.Group(gap=6, wrap="wrap", align="center", children=c_chips),
                ],
            )
        )

    return dmc.Paper(
        withBorder=True,
        radius="md",
        p="xs",
        className="ai-analyst-matrix-controls",
        children=dmc.Group(gap="sm", wrap="wrap", align="center", children=sections),
    )


def _render_matrix_chip_controls(pivot: dict[str, Any], msg_id: int | None) -> Any:
    """Wrapper tương thích cho Matrix từ dữ liệu pivot."""
    return _render_visual_chip_controls(
        avail_dims=list(pivot.get("available_dimensions") or []),
        avail_measures=list(pivot.get("available_measures") or []),
        options=dict(pivot.get("matrix_options") or {}),
        msg_id=msg_id,
        visual_kind="matrix",
    )


def _render_matrix_dmc_table(
    pivot: dict[str, Any],
    *,
    truncated: bool = False,
    msg_id: int | None = None,
) -> Any:
    """Vẽ Ma trận bằng dmc.Table kèm tổng hàng ngang/dọc in đậm và thanh chip chọn Hàng/Cột/Chỉ số."""
    row_headers = list(pivot.get("row_headers") or [])
    col_headers = list(pivot.get("col_headers") or [])
    cells = list(pivot.get("cells") or [])
    if not row_headers or not col_headers:
        return empty_state(title="Chưa có dữ liệu ma trận", description="Không có dòng dữ liệu nào phù hợp.")

    row_label = str(pivot.get("row_label") or "")
    orientation = str(pivot.get("orientation") or "").strip()
    caption_left = orientation or (f"Hàng: {row_label}" if row_label else "Bảng xoay chiều (Matrix)")

    if "row_sums" in pivot and "col_sums" in pivot:
        totals_info = pivot
    else:
        raw_vlabel = str(pivot.get("value_label") or "")
        vlabels = [p.strip() for p in raw_vlabel.split(" · ") if p.strip()] if " · " in raw_vlabel else ([raw_vlabel] if raw_vlabel else None)
        totals_info = compute_matrix_totals(cells, col_headers, value_labels=vlabels)

    has_sums = bool(totals_info.get("has_numeric_sums"))
    sum_col_labels = list(totals_info.get("sum_col_labels") or ["Tổng cộng"]) if has_sums else []
    row_sums = list(totals_info.get("row_sums") or [])
    col_sums = list(totals_info.get("col_sums") or [])
    grand_sums = list(totals_info.get("grand_sums") or [])

    banner = None
    if truncated or pivot.get("truncated"):
        shown_rows = len(row_headers)
        shown_cols = len(col_headers)
        total_rows = int(pivot.get("total_row_headers") or shown_rows)
        total_cols = int(pivot.get("total_col_headers") or shown_cols)
        max_rows = int(pivot.get("display_max_rows") or 200)
        max_cols = int(pivot.get("display_max_cols") or 36)
        banner = alert_box(
            title="Kết quả đã bị cắt ngắn",
            message=(
                f"Ma trận vượt giới hạn hiển thị ({max_rows} hàng × {max_cols} cột): "
                f"chỉ hiển thị {shown_rows:,}/{total_rows:,} hàng và {shown_cols:,}/{total_cols:,} cột "
                f"(đã cắt {max(0, total_rows - shown_rows):,} hàng, {max(0, total_cols - shown_cols):,} cột). "
                "Thu hẹp bộ lọc hoặc dùng dạng Bảng để xem đủ dữ liệu."
            ),
            tone="warn",
        )

    header_cells = [
        dmc.TableTh(row_label, style={"textAlign": "center", "whiteSpace": "nowrap"}),
        *[
            dmc.TableTh(str(h), style={"textAlign": "center", "whiteSpace": "nowrap"})
            for h in col_headers
        ],
    ]
    if has_sums:
        for s_lbl in sum_col_labels:
            header_cells.append(
                dmc.TableTh(
                    str(s_lbl),
                    className="ai-analyst-matrix-total-col",
                    style={
                        "textAlign": "center",
                        "whiteSpace": "nowrap",
                        "fontWeight": 700,
                        "backgroundColor": "var(--mantine-color-blue-light)",
                    },
                )
            )
    header = dmc.TableThead(dmc.TableTr(header_cells))

    body_rows = []
    for i, rh in enumerate(row_headers):
        row_cells = list(cells[i]) if i < len(cells) and isinstance(cells[i], (list, tuple)) else []
        tr_cells = [
            dmc.TableTd(str(rh), style={"textAlign": "left", "whiteSpace": "nowrap"}),
            *[
                dmc.TableTd(
                    _format_num(row_cells[j] if j < len(row_cells) else None),
                    style={
                        "textAlign": "right",
                        "whiteSpace": "nowrap",
                        "fontVariantNumeric": "tabular-nums",
                    },
                )
                for j in range(len(col_headers))
            ],
        ]
        if has_sums:
            r_sum_list = row_sums[i] if i < len(row_sums) else []
            for s_idx in range(len(sum_col_labels)):
                tr_cells.append(
                    dmc.TableTd(
                        _format_num(r_sum_list[s_idx] if s_idx < len(r_sum_list) else None),
                        className="ai-analyst-matrix-total-col",
                        style={
                            "textAlign": "right",
                            "whiteSpace": "nowrap",
                            "fontVariantNumeric": "tabular-nums",
                            "fontWeight": 700,
                            "backgroundColor": "var(--mantine-color-blue-light)",
                        },
                    )
                )
        body_rows.append(dmc.TableTr(tr_cells))

    if has_sums:
        total_tr_cells = [
            dmc.TableTd(
                "Tổng cộng",
                style={
                    "textAlign": "left",
                    "whiteSpace": "nowrap",
                    "fontWeight": 700,
                    "backgroundColor": "var(--mantine-color-default-hover)",
                },
            ),
            *[
                dmc.TableTd(
                    _format_num(col_sums[j] if j < len(col_sums) else None),
                    style={
                        "textAlign": "right",
                        "whiteSpace": "nowrap",
                        "fontVariantNumeric": "tabular-nums",
                        "fontWeight": 700,
                        "backgroundColor": "var(--mantine-color-default-hover)",
                    },
                )
                for j in range(len(col_headers))
            ],
            *[
                dmc.TableTd(
                    _format_num(grand_sums[s_idx] if s_idx < len(grand_sums) else None),
                    className="ai-analyst-matrix-total-col ai-analyst-matrix-grand-total",
                    style={
                        "textAlign": "right",
                        "whiteSpace": "nowrap",
                        "fontVariantNumeric": "tabular-nums",
                        "fontWeight": 700,
                        "backgroundColor": "var(--mantine-color-blue-light)",
                    },
                )
                for s_idx in range(len(sum_col_labels))
            ],
        ]
        body_rows.append(dmc.TableTr(total_tr_cells, className="ai-analyst-matrix-total-row"))

    tbl = dmc.Table(
        striped=True,
        highlightOnHover=True,
        withTableBorder=True,
        withColumnBorders=True,
        stickyHeader=True,
        className="ai-analyst-matrix-table",
        children=[header, dmc.TableTbody(body_rows)],
    )
    chip_controls = _render_matrix_chip_controls(pivot, msg_id)
    caption = dmc.Group(
        [
            dmc.Text(caption_left, size="xs", c="dimmed"),
            dmc.Text(f"{len(row_headers):,} dòng × {len(col_headers):,} cột", size="xs", c="dimmed"),
        ],
        justify="space-between",
        align="center",
        gap="xs",
    )
    children = [
        c
        for c in (
            banner,
            chip_controls,
            caption,
            html.Div(tbl, className="ai-analyst-chat-table-wrap ai-analyst-matrix-wrap"),
        )
        if c is not None
    ]
    return dmc.Stack(children, gap="xs")


def _resolve_chart_dims_and_measures(
    columns: list[dict[str, Any]],
    spec: dict[str, Any],
    intent: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Tách danh sách chiều (dimensions), chỉ số (measures) và cấu hình chip hiện hành cho Bar/Line/Pie/KPI."""
    col_keys = [str(c.get("key") or c.get("name") or "") for c in columns]
    col_labels = [str(c.get("label") or c.get("display_name") or k) for c, k in zip(columns, col_keys, strict=False)]
    col_types = [str(c.get("data_type") or "STRING").upper() for c in columns]

    intent_dims = list((intent or {}).get("dimensions") or [])
    intent_measures = list((intent or {}).get("measures") or []) + list((intent or {}).get("calculations") or [])
    if intent_dims and intent_measures and len(columns) >= len(intent_dims) + len(intent_measures):
        d_cnt = len(intent_dims)
        m_cnt = len(intent_measures)
        dim_cols = [{"idx": i, "key": col_keys[i], "label": col_labels[i]} for i in range(d_cnt)]
        meas_cols = [
            {"idx": mi, "key": col_keys[d_cnt + mi], "label": col_labels[d_cnt + mi]} for mi in range(m_cnt)
        ]
    else:
        num_set = {"NUMBER", "DECIMAL", "INT", "FLOAT", "INTEGER"}
        raw_dims = [(i, col_keys[i], col_labels[i]) for i in range(len(columns)) if col_types[i] not in num_set]
        raw_meas = [(i, col_keys[i], col_labels[i]) for i in range(len(columns)) if col_types[i] in num_set]
        if not raw_meas and columns:
            raw_meas = [(len(columns) - 1, col_keys[-1], col_labels[-1])]
        dim_cols = [{"idx": di, "key": k, "label": lbl} for di, (_, k, lbl) in enumerate(raw_dims)]
        meas_cols = [{"idx": mi, "key": k, "label": lbl} for mi, (_, k, lbl) in enumerate(raw_meas)]

    raw_opts = spec.get("matrix_options") if isinstance(spec.get("matrix_options"), dict) else None
    def_col_idx = max(0, len(dim_cols) - 1)
    if not raw_opts and len(dim_cols) >= 2:
        x_key = str(spec.get("x_field") or "")
        dim_keys = [d["key"] for d in dim_cols]
        if x_key in dim_keys:
            xi = dim_keys.index(x_key)
            others = [i for i in range(len(dim_cols)) if i != xi]
            if others:
                def_col_idx = others[0]
    norm_opts = normalize_matrix_options(len(dim_cols), len(meas_cols), def_col_idx, raw_opts)
    return dim_cols, meas_cols, norm_opts


def _join_dim_label(row: dict[str, Any], keys: list[str]) -> str:
    if not keys:
        return "Tổng"
    parts: list[str] = []
    for k in keys:
        v = row.get(k)
        parts.append("—" if v is None else ("(Trống)" if v == "" else str(v)))
    return " · ".join(parts)


def render_output_visual(
    *,
    chart_spec: dict[str, Any] | None,
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    dark_mode: bool = False,
    total_rows: int | None = None,
    msg_id: int | None = None,
    page: int = 1,
    page_size: int = _TABLE_PAGE_SIZE,
    pivot: dict[str, Any] | None = None,
    truncated: bool = False,
    intent: dict[str, Any] | None = None,
) -> Any:
    """Dựng Bảng / Ma trận / Biểu đồ Plotly / Thẻ KPI tương thích Sáng/Tối kèm thanh chip Chỉ số/Hàng/Cột."""
    if not columns or not rows:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Không có dòng dữ liệu nào được trả về từ truy vấn.",
        )

    spec = chart_spec or {}
    ctype = str(spec.get("chart_type") or "table").lower()
    title = str(spec.get("title") or "Kết quả phân tích")

    if ctype == "matrix" and pivot:
        return _render_matrix_dmc_table(pivot, truncated=truncated, msg_id=msg_id)

    if ctype in ("table", "matrix"):
        return _render_dmc_table(
            columns,
            rows,
            msg_id=msg_id,
            page=page,
            page_size=page_size,
            total_rows=total_rows,
        )

    dim_cols, meas_cols, norm_opts = _resolve_chart_dims_and_measures(columns, spec, intent)
    chip_bar = _render_visual_chip_controls(
        avail_dims=[{"idx": d["idx"], "label": d["label"]} for d in dim_cols],
        avail_measures=[{"idx": m["idx"], "label": m["label"]} for m in meas_cols],
        options=norm_opts,
        msg_id=msg_id,
        visual_kind=ctype,
    )

    sel_m_idx = norm_opts.get("measure_idx")
    if isinstance(sel_m_idx, int) and 0 <= sel_m_idx < len(meas_cols):
        active_measures = [meas_cols[sel_m_idx]]
    elif ctype == "pie" and meas_cols:
        active_measures = [meas_cols[0]]
    else:
        active_measures = list(meas_cols)

    row_dim_indices = [int(i) for i in (norm_opts.get("row_dims") or []) if 0 <= int(i) < len(dim_cols)]
    col_dim_indices = [int(i) for i in (norm_opts.get("col_dims") or []) if 0 <= int(i) < len(dim_cols)]
    series_none = bool(norm_opts.get("series_none"))

    if ctype == "kpi" and active_measures:
        kpi_cards: list[Any] = []
        for m in active_measures:
            mkey = str(m["key"])
            mlbl = str(m["label"])
            if len(rows) == 1:
                agg_val: Any = rows[0].get(mkey)
            else:
                acc = Decimal(0)
                has_num = False
                for r in rows:
                    d = _to_decimal_num(r.get(mkey))
                    if d is not None:
                        acc += d
                        has_num = True
                agg_val = _decimal_to_py_num(acc) if has_num else rows[0].get(mkey)
            card_lbl = mlbl if len(active_measures) > 1 else (title if title and title != "Kết quả phân tích" else mlbl)
            kpi_cards.append(
                kpi_card(
                    label=card_lbl,
                    value=_format_num(agg_val),
                    meta=f"Tổng hợp từ {len(rows):,} dòng" if len(rows) > 1 else None,
                    icon="lucide:trending-up",
                )
            )
        kpi_body: Any = (
            html.Div(kpi_cards[0], style={"maxWidth": "360px"})
            if len(kpi_cards) == 1
            else dmc.SimpleGrid(cols={"base": 1, "sm": min(3, len(kpi_cards))}, spacing="sm", children=kpi_cards)
        )
        return dmc.Stack([c for c in (chip_bar, kpi_body) if c is not None], gap="xs")

    palette = _CHART_SERIES_DARK if dark_mode else _CHART_SERIES
    chart_tokens = _CHART_DARK if dark_mode else _CHART_LIGHT
    font_color = chart_tokens["font"]
    grid_color = chart_tokens["grid"]
    paper_color = "rgba(0,0,0,0)"

    x_keys = [str(dim_cols[i]["key"]) for i in row_dim_indices] or (
        [str(dim_cols[0]["key"])] if dim_cols else []
    )
    s_keys = (
        [str(dim_cols[i]["key"]) for i in col_dim_indices]
        if (ctype in ("bar", "line") and not series_none and col_dim_indices)
        else []
    )

    traces: list[dict[str, Any]] = []
    if ctype == "pie" and active_measures:
        mkey = str(active_measures[0]["key"])
        pie_order: list[str] = []
        pie_sums: dict[str, Decimal] = {}
        for r in rows:
            xl = _join_dim_label(r, x_keys)
            if xl not in pie_sums:
                pie_order.append(xl)
                pie_sums[xl] = Decimal(0)
            d = _to_decimal_num(r.get(mkey))
            if d is not None:
                pie_sums[xl] += d
        traces.append(
            {
                "type": "pie",
                "labels": pie_order,
                "values": [_decimal_to_py_num(pie_sums[k]) for k in pie_order],
                "hole": 0.35,
                "marker": {"colors": list(palette)},
            }
        )
    else:
        chart_mode = "lines+markers" if ctype == "line" else None
        trace_type = "scatter" if ctype == "line" else "bar"
        x_order: list[str] = []
        seen_x: set[str] = set()
        series_order: list[str] = []
        seen_s: set[str] = set()
        cell_acc: dict[tuple[str, str, str], Decimal] = {}

        for r in rows:
            xl = _join_dim_label(r, x_keys)
            if xl not in seen_x:
                seen_x.add(xl)
                x_order.append(xl)
            sl = _join_dim_label(r, s_keys) if s_keys else ""
            if sl not in seen_s:
                seen_s.add(sl)
                series_order.append(sl)
            for m in active_measures:
                mk = str(m["key"])
                d = _to_decimal_num(r.get(mk))
                if d is not None:
                    ckey = (xl, sl, mk)
                    cell_acc[ckey] = cell_acc.get(ckey, Decimal(0)) + d

        color_idx = 0
        for sl in series_order:
            for m in active_measures:
                mk = str(m["key"])
                ml = str(m["label"])
                if s_keys and len(active_measures) > 1:
                    t_name = f"{sl} · {ml}"
                elif s_keys:
                    t_name = sl
                else:
                    t_name = ml
                tr: dict[str, Any] = {
                    "type": trace_type,
                    "name": t_name,
                    "x": x_order,
                    "y": [_decimal_to_py_num(cell_acc[(xl, sl, mk)]) if (xl, sl, mk) in cell_acc else 0 for xl in x_order],
                    "marker": {"color": palette[color_idx % len(palette)]},
                }
                if chart_mode:
                    tr["mode"] = chart_mode
                traces.append(tr)
                color_idx += 1

    fig = {
        "data": traces,
        "layout": {
            "title": {"text": title, "font": {"size": 14, "color": font_color}},
            "paper_bgcolor": paper_color,
            "plot_bgcolor": paper_color,
            "font": {"color": font_color, "size": 12},
            "margin": {"l": 44, "r": 16, "t": 40, "b": 44},
            "xaxis": {"gridcolor": grid_color},
            "yaxis": {"gridcolor": grid_color},
            "height": 320,
        },
    }
    graph_el = dcc.Graph(
        figure=fig,
        config={"displayModeBar": True, "responsive": True},
        style={"width": "100%"},
    )
    if chip_bar is None:
        return graph_el
    return dmc.Stack([chip_bar, graph_el], gap="xs")


def _render_trace_steps_block(msg: dict[str, Any], *, open_by_default: bool = False) -> Any:
    """Khối hiển thị realtime các bước xử lý, dữ liệu gửi/nhận LLM và SQL tự sinh."""
    trace = msg.get("trace") or {}
    steps = list(trace.get("steps") or [])
    sql_expl = str(trace.get("sql_explanation") or "").strip()
    compiled_sql = str(msg.get("compiled_sql") or "").strip()
    llm_input = str(trace.get("llm_input_preview") or "").strip()
    llm_input_chars = int(trace.get("llm_input_chars") or len(llm_input))
    llm_raw_output = str(trace.get("llm_raw_output") or "").strip()
    llm_metrics = trace.get("llm_metrics") or {}
    started_at_ms = trace.get("started_at_ms")
    is_running = str(msg.get("status") or "").upper() == "RUNNING"

    if not steps and not compiled_sql and not llm_input:
        return None

    step_nodes: list[Any] = []
    for st in steps:
        st_status = str(st.get("status") or "OK").upper()
        badge_color = (
            "teal"
            if st_status == "OK"
            else ("blue" if st_status == "RUNNING" else ("yellow" if st_status == "RETRY" else "red"))
        )
        if st_status == "RUNNING" and st.get("started_at_ms"):
            timer_el: Any = html.Span(
                "0.0s",
                className="ai-analyst-step-detail",
                **cast(dict[str, Any], {"data-live-start": str(st["started_at_ms"])}),
            )
        elif st.get("duration_ms") is not None:
            timer_el = html.Span(_format_sec(st["duration_ms"]), className="ai-analyst-step-detail")
        else:
            timer_el = None

        step_nodes.append(
            html.Div(
                className="ai-analyst-step-item",
                children=[
                    html.Div(
                        className="ai-analyst-step-head",
                        children=[
                            dmc.Group(
                                gap="xs",
                                children=[
                                    html.Span(className="ai-analyst-step-spinner") if st_status == "RUNNING" else None,
                                    html.Span(f"Bước {st.get('step', '')}: {st.get('title', '')}"),
                                ],
                            ),
                            dmc.Group(
                                gap="xs",
                                children=[
                                    timer_el,
                                    dmc.Badge(st_status, color=badge_color, size="xs", variant="light"),
                                ],
                            ),
                        ],
                    ),
                    html.Div(str(st.get("detail") or ""), className="ai-analyst-step-detail"),
                ],
            )
        )

    extra_blocks: list[Any] = []
    if llm_input:
        extra_blocks.append(
            html.Details(
                className="ai-analyst-sub-details",
                children=[
                    html.Summary(f"Dữ liệu gửi vào LLM ({llm_input_chars:,} ký tự)", className="ai-analyst-sub-summary"),
                    html.Pre(llm_input, className="ai-analyst-sql-inline"),
                ],
            )
        )
    thoughts_preview = str(llm_metrics.get("thoughts_preview") or "").strip()
    if thoughts_preview:
        ttok = int(llm_metrics.get("thoughts_tokens") or 0)
        tlvl = str(llm_metrics.get("thinking_level") or "auto")
        t_meta = f" (think={tlvl}" + (f" · {ttok} tokens)" if ttok else ")")
        extra_blocks.append(
            html.Details(
                className="ai-analyst-sub-details",
                children=[
                    html.Summary(f"Suy luận của LLM{t_meta}", className="ai-analyst-sub-summary"),
                    html.Pre(thoughts_preview, className="ai-analyst-sql-inline"),
                ],
            )
        )
    if llm_raw_output:
        ptok = int(llm_metrics.get("prompt_tokens") or 0)
        etok = int(llm_metrics.get("eval_tokens") or 0)
        ttok = int(llm_metrics.get("thoughts_tokens") or 0)
        tlvl = str(llm_metrics.get("thinking_level") or "").strip()
        tok_parts: list[str] = []
        if tlvl:
            tok_parts.append(f"think={tlvl}")
        if ptok or etok or ttok:
            tok_parts.append(f"{ptok}+{etok} tokens" + (f", thinking {ttok}" if ttok else ""))
        tok_label = f" · {' · '.join(tok_parts)}" if tok_parts else ""
        extra_blocks.append(
            html.Details(
                className="ai-analyst-sub-details",
                children=[
                    html.Summary(f"Phản hồi từ LLM{tok_label}", className="ai-analyst-sub-summary"),
                    html.Pre(llm_raw_output, className="ai-analyst-sql-inline"),
                ],
            )
        )
    if sql_expl:
        extra_blocks.append(
            html.Div(f"Cách sinh SQL: {sql_expl}", className="ai-analyst-step-detail", style={"marginTop": "8px"})
        )
    if compiled_sql:
        extra_blocks.append(html.Pre(compiled_sql, className="ai-analyst-sql-inline ai-analyst-sql-compiled"))

    if is_running and started_at_ms:
        summary_node: Any = html.Summary(
            className="ai-analyst-trace-summary",
            children=[
                html.Span(className="ai-analyst-step-spinner", style={"marginRight": "6px"}),
                html.Span(f"Đang xử lý ({len(steps)} bước · "),
                html.Span("0.0s", **cast(dict[str, Any], {"data-live-start": str(started_at_ms)})),
                html.Span(")"),
            ],
        )
    else:
        total_ms = msg.get("duration_ms")
        summary_label = f"Quá trình xử lý ({len(steps)} bước" + (f" · {_format_sec(total_ms)}" if total_ms is not None else "") + ") & SQL tự sinh"
        summary_node = html.Summary(summary_label, className="ai-analyst-trace-summary")

    return html.Details(
        open=open_by_default or is_running,
        className="ai-analyst-trace-details",
        children=[
            summary_node,
            html.Div(step_nodes, className="ai-analyst-step-list") if step_nodes else None,
            *extra_blocks,
        ],
    )


def _preview_data_for_msg(msg: dict[str, Any], username: str = "") -> dict[str, Any] | None:
    mid = int(msg["id"])
    cached = get_cached_query_result(mid, username)
    if cached is not None:
        return cached
    trace = msg.get("trace") or {}
    snap = trace.get("preview_data")
    if isinstance(snap, dict) and snap.get("columns") is not None:
        return snap
    return None


def _render_top_toolbar(active_msg: dict[str, Any] | None, *, preferred_view: str = "table") -> Any:
    """Toolbar dạng thanh icon dọc nổi khối bo tròn (hover hiện chú thích) ở cạnh trái khung chat."""
    has_data = bool(active_msg and active_msg.get("intent") and str(active_msg.get("status") or "") == "OK")
    mid = int(active_msg["id"]) if active_msg else None
    chart_spec = (active_msg or {}).get("chart_spec") or {}
    fallback_mode = preferred_view if preferred_view in ("table", "matrix", "bar", "line", "pie", "kpi") else "table"
    active_mode = str(chart_spec.get("chart_type") or fallback_mode).lower() if has_data else fallback_mode

    view_defs = (
        ("table", "Hiển thị dạng Bảng", "lucide:table-2"),
        ("matrix", "Hiển thị dạng Ma trận", "lucide:grid-3x3"),
        ("bar", "Biểu đồ Cột", "lucide:bar-chart-2"),
        ("line", "Biểu đồ Đường", "lucide:trending-up"),
        ("pie", "Biểu đồ Tròn", "lucide:pie-chart"),
        ("kpi", "Thẻ KPI tổng hợp", "lucide:gauge"),
    )
    mode_buttons = [
        dmc.Tooltip(
            dmc.ActionIcon(
                DashIconify(icon=icon_name, width=18),
                id=f"ai-analyst-tb-view-{mode}",
                size="lg",
                variant="subtle",
                className="ai-analyst-rail-btn" + (" ai-analyst-rail-btn-active" if active_mode == mode else ""),
                **cast(dict[str, Any], {"aria-label": tip}),
            ),
            label=tip,
            position="right",
            withArrow=True,
        )
        for mode, tip, icon_name in view_defs
    ]

    xlsx_href = f"/download/ai-analyst-export/{mid}?fmt=xlsx" if has_data and mid else "#"
    docx_href = f"/download/ai-analyst-export/{mid}?fmt=docx" if has_data and mid else "#"
    xlsx_btn = dmc.ActionIcon(
        DashIconify(icon="lucide:file-spreadsheet", width=18),
        id="ai-analyst-btn-export-xlsx",
        size="lg",
        variant="subtle",
        disabled=not has_data,
        className="ai-analyst-rail-btn ai-analyst-rail-xlsx",
        **cast(dict[str, Any], {"aria-label": "Xuất Excel (.xlsx)"}),
    )
    docx_btn = dmc.ActionIcon(
        DashIconify(icon="lucide:book-open-text", width=18),
        id="ai-analyst-btn-export-docx",
        size="lg",
        variant="subtle",
        disabled=not has_data,
        className="ai-analyst-rail-btn ai-analyst-rail-docx",
        **cast(dict[str, Any], {"aria-label": "Xuất Word (.docx)"}),
    )

    return html.Div(
        className="ai-analyst-icon-rail",
        children=[
            *mode_buttons,
            html.Div(className="ai-analyst-rail-sep"),
            dmc.Tooltip(
                dmc.Anchor(
                    xlsx_btn,
                    id="ai-analyst-link-export-xlsx",
                    href=xlsx_href,
                    target="_blank" if has_data else None,
                )
                if has_data
                else html.Span(xlsx_btn),
                label="Xuất Excel (.xlsx)" if has_data else "Xuất Excel (.xlsx) — chưa có dữ liệu",
                position="right",
                withArrow=True,
            ),
            dmc.Tooltip(
                dmc.Anchor(
                    docx_btn,
                    id="ai-analyst-link-export-docx",
                    href=docx_href,
                    target="_blank" if has_data else None,
                )
                if has_data
                else html.Span(docx_btn),
                label="Xuất Word (.docx)" if has_data else "Xuất Word (.docx) — chưa có dữ liệu",
                position="right",
                withArrow=True,
            ),
            html.Div(className="ai-analyst-rail-sep"),
            dmc.Tooltip(
                dmc.ActionIcon(
                    DashIconify(icon="lucide:code-2", width=18),
                    id="ai-analyst-btn-toggle-sql-slider",
                    size="lg",
                    variant="subtle",
                    className="ai-analyst-rail-btn",
                    **cast(dict[str, Any], {"aria-label": "Kiểm chứng & SQL"}),
                ),
                label="Kiểm chứng & SQL",
                position="right",
                withArrow=True,
            ),
        ],
    )


def _visible_sidebar_sessions(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Ẩn các phiên nháp rỗng (0 tin nhắn, tiêu đề mặc định cũ) để danh sách gọn như Gemini/Claude."""
    out: list[dict[str, Any]] = []
    for s in sessions:
        msg_cnt = s.get("msg_count")
        title = str(s.get("title") or "").strip()
        if msg_cnt == 0 and (not title or title.startswith("Phân tích dữ liệu mới")):
            continue
        out.append(s)
    return out


def _render_sidebar_sessions(sessions: list[dict[str, Any]], active_sess_id: int | None) -> Any:
    if not sessions:
        return empty_state(
            title="Chưa có cuộc trò chuyện nào",
            description="Nhấn Cuộc trò chuyện mới hoặc nhập câu hỏi để bắt đầu.",
        )
    rows: list[Any] = []
    for s in sessions[:30]:
        sid = int(s["id"])
        is_active = active_sess_id == sid
        row_cls = "ai-analyst-session-row" + (" ai-analyst-session-row-active" if is_active else "")
        rows.append(
            html.Div(
                className=row_cls,
                children=[
                    html.Button(
                        className="ai-analyst-session-btn",
                        type="button",
                        id={"type": "ai-analyst-select-session", "session_id": sid},
                        children=[
                            html.Div(str(s.get("title") or f"Phiên #{sid}"), className="ai-analyst-session-title"),
                            html.Div(
                                f"{s.get('ollama_model', '')} · {_format_hhmm(s.get('updated_at'))}",
                                className="ai-analyst-session-meta",
                            ),
                        ],
                    ),
                    html.Button(
                        DashIconify(icon="lucide:trash-2", width=13),
                        type="button",
                        id={"type": "ai-analyst-del-session", "session_id": sid},
                        className="ai-analyst-session-del",
                        title="Xóa phiên này",
                        **cast(dict[str, Any], {"aria-label": f"Xóa phiên {sid}"}),
                    ),
                ],
            )
        )
    return html.Div(rows, className="ai-analyst-session-list")


def _render_msg_warnings_block(msg: dict[str, Any]) -> Any:
    """Hiện warnings minh bạch + trạng thái CLARIFY/UNSUPPORTED ngay trong bong bóng (TC-UI-01)."""
    trace = msg.get("trace") or {}
    warnings = [str(w) for w in (trace.get("warnings") or []) if str(w).strip()]
    ctype = str((msg.get("chart_spec") or {}).get("chart_type") or "").lower()
    has_matrix_pivot = ctype == "matrix" and isinstance((trace.get("preview_data") or {}).get("pivot"), dict)
    if has_matrix_pivot:
        warnings = [w for w in warnings if not w.startswith("Ma trận vượt giới hạn hiển thị")]
    intent_status = str(trace.get("intent_status") or "").upper()
    if not warnings and intent_status not in ("CLARIFY", "UNSUPPORTED"):
        return None
    children: list[Any] = []
    if intent_status in ("CLARIFY", "UNSUPPORTED"):
        label = "Cần làm rõ thêm" if intent_status == "CLARIFY" else "Ngoài khả năng hiện tại"
        children.append(dmc.Badge(label, color="yellow" if intent_status == "CLARIFY" else "gray", size="xs", variant="light"))
    for w in warnings:
        children.append(dmc.Text(w, size="xs", c="dimmed"))
    return html.Div(children, className="ai-analyst-msg-warnings")

def _render_msg_visual_slot_children(msg: dict[str, Any], *, username: str = "") -> list[Any]:
    """Dựng vùng cảnh báo + bảng/biểu đồ kết quả của 1 bong bóng assistant (cập nhật cục bộ khi đổi chart)."""
    status = str(msg.get("status") or "OK")
    mid = int(msg["id"])
    warnings_node = _render_msg_warnings_block(msg)
    inline_card: Any = None
    if status == "OK" and msg.get("intent"):
        qdata = _preview_data_for_msg(msg, username)
        chart_spec = msg.get("chart_spec") or {}
        if qdata is not None:
            raw_total = qdata.get("total")
            total_val = int(raw_total if raw_total is not None else (msg.get("row_count") or 0))
            page_val = int(qdata.get("page") or 1)
            psize_val = int(qdata.get("page_size") or _TABLE_PAGE_SIZE)
            inline_card = html.Div(
                className="ai-analyst-result-card",
                children=render_output_visual(
                    chart_spec=chart_spec,
                    columns=list(qdata.get("columns") or []),
                    rows=list(qdata.get("rows") or []),
                    total_rows=total_val,
                    msg_id=mid,
                    page=page_val,
                    page_size=psize_val,
                    pivot=qdata.get("pivot") if isinstance(qdata.get("pivot"), dict) else None,
                    truncated=bool(qdata.get("truncated")),
                    intent=msg.get("intent") if isinstance(msg.get("intent"), dict) else None,
                ),
            )
        else:
            inline_card = html.Div(
                className="ai-analyst-result-card",
                children=dmc.Text(
                    "Phiên bản cũ chưa có cache hiển thị. Bấm Kiểm chứng & SQL -> Chạy lại Test để nạp kết quả.",
                    size="xs",
                    c="dimmed",
                ),
            )
    return [warnings_node, inline_card]


def _render_single_message_item(msg: dict[str, Any], active_msg_id: int | None, *, username: str = "") -> Any:
    """Dựng 1 bong bóng tin nhắn (USER hoặc ASSISTANT kèm trace/visual/footer)."""
    is_user = str(msg.get("role") or "") == "USER"
    mid = int(msg["id"])
    hhmm = _format_hhmm(msg.get("created_at"))
    if is_user:
        return html.Div(
            className="chat-msg-row chat-msg-mine",
            children=[
                html.Div(
                    className="chat-msg-col",
                    children=[
                        html.Div(
                            className="chat-bubble-wrap",
                            children=[
                                html.Div(
                                    className="chat-msg-bubble",
                                    children=[
                                        html.Div(str(msg.get("content") or ""), className="chat-msg-body"),
                                        html.Div(
                                            className="chat-msg-foot",
                                            children=[
                                                html.Span(hhmm),
                                                html.Span("✓✓", className="chat-msg-ticks chat-msg-ticks-seen"),
                                            ],
                                        ),
                                    ],
                                )
                            ],
                        )
                    ],
                )
            ],
        )

    status = str(msg.get("status") or "OK")
    is_selected = active_msg_id == mid
    slot_children = _render_msg_visual_slot_children(msg, username=username)
    visual_slot: Any = (
        html.Div(slot_children)
        if status == "RUNNING"
        else html.Div(
            id={"type": "ai-analyst-msg-visual-slot", "msg_id": mid},
            children=slot_children,
        )
    )

    foot_parts: list[Any] = []
    if status == "RUNNING":
        foot_parts.append(dmc.Badge("Đang xử lý", color="blue", size="xs", variant="light"))
    elif status == "ERROR":
        foot_parts.append(dmc.Badge("Lỗi", color="red", size="xs", variant="light"))
    else:
        rc = msg.get("row_count")
        foot_parts.append(dmc.Badge(f"{rc if rc is not None else 0} dòng", color="blue", size="xs", variant="light"))
        if msg.get("intent"):
            foot_parts.append(
                dmc.Button(
                    "Đang chọn trên Toolbar" if is_selected else "Chọn lên Toolbar",
                    id={"type": "ai-analyst-inspect-msg", "msg_id": mid},
                    size="compact-xs",
                    variant="filled" if is_selected else "subtle",
                    color="blue",
                )
            )
    if hhmm:
        foot_parts.append(html.Span(hhmm))

    return html.Div(
        className="chat-msg-row chat-msg-other",
        children=[
            html.Div("AI", className="chat-avatar chat-avatar-sm chat-av-1 chat-msg-avatar"),
            html.Div(
                className="chat-msg-col",
                children=[
                    html.Div(
                        className="chat-bubble-wrap",
                        children=[
                            html.Div(
                                className="chat-msg-bubble",
                                children=[
                                    html.Div("Trợ lý AI Dữ liệu", className="chat-msg-sender"),
                                    html.Div(str(msg.get("content") or ""), className="chat-msg-body"),
                                    _render_trace_steps_block(
                                        msg, open_by_default=(status in ("RUNNING", "ERROR") or is_selected)
                                    ),
                                    visual_slot,
                                    html.Div(foot_parts, className="chat-msg-foot"),
                                ],
                            )
                        ],
                    )
                ],
            ),
        ],
    )


def _render_live_progress_bubbles(user_msg: dict[str, Any] | None, asst_msg: dict[str, Any] | None, *, username: str = "") -> Any:
    """Chỉ dựng luồng đang xử lý ở cuối chat để polling không re-render toàn bộ biểu đồ/bảng cũ."""
    live_items: list[Any] = []
    if user_msg is not None:
        live_items.append(_render_single_message_item(user_msg, None, username=username))
    if asst_msg is not None:
        live_items.append(_render_single_message_item(asst_msg, None, username=username))
    if not live_items:
        return None
    return html.Div(
        className="chat-stream-inner ai-analyst-live-stream",
        children=[html.Div(live_items, className="chat-messages-stream")],
    )


def _render_chat_messages(
    messages: list[dict[str, Any]],
    active_msg_id: int | None,
    *,
    user_name: str = "",
    username: str = "",
    sample_questions: list[str] | tuple[str, ...] | None = None,
) -> Any:
    if not messages:
        hello_name = (user_name or "").strip() or "bạn"
        chips_src = list(sample_questions) if sample_questions else list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS)
        return html.Div(
            className="chat-stream-inner",
            children=[
                html.Div(
                    className="ai-analyst-welcome-hero",
                    children=[
                        html.Div(
                            DashIconify(icon="lucide:sparkles", width=22),
                            className="ai-analyst-welcome-badge",
                        ),
                        html.Div(f"Xin chào {hello_name}", className="ai-analyst-welcome-title"),
                        html.Div(
                            "Tôi là Trợ lý AI Dữ liệu, tôi có thể giúp gì cho bạn?",
                            className="ai-analyst-welcome-sub",
                        ),
                    ],
                ),
                html.Div(
                    [
                        html.Button(
                            q,
                            type="button",
                            id={"type": "ai-analyst-sample-chip", "idx": idx},
                            className="ai-analyst-sample-chip",
                        )
                        for idx, q in enumerate(chips_src)
                    ],
                    className="ai-analyst-samples-row",
                ),
            ],
        )

    items = [_render_single_message_item(msg, active_msg_id, username=username) for msg in messages]

    return html.Div(
        className="chat-stream-inner",
        children=[
            html.Div(html.Span("Luồng hỏi đáp & phân tích dữ liệu", className="chat-date-pill"), className="chat-date-divider"),
            html.Div(items, className="chat-messages-stream"),
        ],
    )


def _render_sql_panel(msg: dict[str, Any] | None) -> Any:
    if not msg or (not msg.get("compiled_sql") and not msg.get("trace")):
        return empty_state(
            title="Chưa chọn câu trả lời để kiểm chứng",
            description="Bấm nút 'Kiểm chứng & SQL' trên thanh Toolbar để xem quy trình sinh SQL và chạy thử lại.",
        )
    trace = msg.get("trace") or {}
    steps = list(trace.get("steps") or [])
    sql_expl = str(trace.get("sql_explanation") or "").strip()
    llm_input = str(trace.get("llm_input_preview") or "").strip()
    llm_raw_output = str(trace.get("llm_raw_output") or "").strip()
    llm_metrics = trace.get("llm_metrics") or {}
    intent_pretty = json.dumps(msg.get("intent") or {}, ensure_ascii=False, indent=2)
    binds_pretty = json.dumps(msg.get("binds") or {}, ensure_ascii=False, indent=2)

    step_cards = [
        dmc.Paper(
            p="xs",
            withBorder=True,
            radius="sm",
            children=dmc.Group(
                justify="space-between",
                align="flex-start",
                children=[
                    dmc.Stack(
                        gap=2,
                        children=[
                            dmc.Text(f"Bước {st.get('step', '')}: {st.get('title', '')}", size="xs", fw=600),
                            dmc.Text(str(st.get("detail") or ""), size="xs", c="dimmed"),
                        ],
                    ),
                    dmc.Group(
                        gap="xs",
                        children=[
                            dmc.Badge(_format_sec(st.get("duration_ms")), size="xs", variant="light", color="gray"),
                            dmc.Badge(
                                str(st.get("status") or "OK"),
                                size="xs",
                                variant="light",
                                color="teal" if str(st.get("status") or "OK") == "OK" else ("yellow" if str(st.get("status")) == "RETRY" else "red"),
                            ),
                        ],
                    ),
                ],
            ),
        )
        for st in steps
    ]

    return dmc.Stack(
        gap="sm",
        children=[
            dmc.Group(
                gap="sm",
                children=[
                    dmc.Badge(f"Số dòng: {msg.get('row_count') or 0}", color="blue", variant="light"),
                    dmc.Badge(f"Tổng thời gian: {_format_sec(msg.get('duration_ms'))}", color="teal", variant="light"),
                    dmc.Badge(
                        f"Tokens: {llm_metrics.get('prompt_tokens', 0)}+{llm_metrics.get('eval_tokens', 0)}"
                        + (f" (think {llm_metrics.get('thoughts_tokens', 0)})" if llm_metrics.get("thoughts_tokens") else ""),
                        color="violet",
                        variant="light",
                    )
                    if llm_metrics
                    else None,
                ],
            ),
            dmc.Text("Các bước xử lý của AI & Semantic Engine:", fw=600, size="xs") if step_cards else None,
            dmc.Stack(gap="xs", children=step_cards) if step_cards else None,
            dmc.Text("Cách câu SQL được tự sinh:", fw=600, size="xs") if sql_expl else None,
            dmc.Paper(dmc.Text(sql_expl, size="xs"), p="xs", withBorder=True, radius="sm") if sql_expl else None,
            dmc.Text("SQL biên dịch an toàn (chỉ đọc, bind param):", fw=600, size="xs") if msg.get("compiled_sql") else None,
            html.Pre(str(msg.get("compiled_sql") or ""), className="ai-analyst-sql-box") if msg.get("compiled_sql") else None,
            dmc.Text("Dữ liệu gửi vào LLM:", fw=600, size="xs") if llm_input else None,
            html.Pre(llm_input, className="ai-analyst-sql-box") if llm_input else None,
            dmc.Text("Phản hồi từ LLM:", fw=600, size="xs") if llm_raw_output else None,
            html.Pre(llm_raw_output, className="ai-analyst-sql-box") if llm_raw_output else None,
            dmc.Text("SemanticQueryIntent JSON:", fw=600, size="xs") if msg.get("intent") else None,
            html.Pre(intent_pretty, className="ai-analyst-sql-box") if msg.get("intent") else None,
            dmc.Text("Bind Parameters:", fw=600, size="xs") if msg.get("binds") else None,
            html.Pre(binds_pretty, className="ai-analyst-sql-box") if msg.get("binds") else None,
        ],
    )


def _render_fields_tree(all_fields: list[dict[str, Any]], selected_codes: list[str], search_q: str = "") -> tuple[Any, str]:
    """Dựng cây Bảng -> Field bên trong 1 dmc.CheckboxGroup duy nhất + đếm realtime."""
    q = (search_q or "").strip().lower()
    selected_set = set(selected_codes)

    grouped: dict[str, list[dict[str, Any]]] = {}
    for f in all_fields:
        tname = str(f.get("table_name") or "Khác")
        grouped.setdefault(tname, []).append(f)

    tree_nodes: list[Any] = []
    for tbl_idx, (tname, tfields) in enumerate(grouped.items()):
        visible_fields = (
            [
                f
                for f in tfields
                if q in f["field_code"].lower() or q in f["display_name"].lower() or q in tname.lower()
            ]
            if q
            else tfields
        )
        if not visible_fields:
            continue
        tbl_codes = [f["field_code"] for f in tfields]
        sel_in_tbl = sum(1 for c in tbl_codes if c in selected_set)
        all_tbl_selected = sel_in_tbl == len(tbl_codes) and len(tbl_codes) > 0

        tree_nodes.append(
            html.Div(
                className="ai-analyst-tree-node",
                children=[
                    html.Div(
                        className="ai-analyst-tree-head",
                        children=[
                            dmc.Group(
                                gap="xs",
                                children=[
                                    DashIconify(icon="lucide:table-2", width=14),
                                    html.Span(tname),
                                    dmc.Badge(f"{sel_in_tbl}/{len(tbl_codes)}", size="xs", variant="light", color="blue"),
                                ],
                            ),
                            dmc.Button(
                                "Bỏ chọn bảng" if all_tbl_selected else "Chọn cả bảng",
                                id={"type": "ai-analyst-tree-toggle-tbl", "idx": tbl_idx, "table": tname},
                                size="compact-xs",
                                variant="subtle",
                                color="gray" if all_tbl_selected else "blue",
                            ),
                        ],
                    ),
                    html.Div(
                        className="ai-analyst-tree-children",
                        children=[
                            dmc.Checkbox(
                                value=f["field_code"],
                                label=f"{f['display_name']} ({f['field_code']} · {f['data_type']})",
                                size="xs",
                            )
                            for f in visible_fields
                        ],
                    ),
                ],
            )
        )

    count_text = f"Đã chọn: {len(selected_set)} / {len(all_fields)} trường"
    return (tree_nodes if tree_nodes else empty_state(title="Không tìm thấy trường nào", description="Thử từ khóa khác.")), count_text


def _field_btn_label(ctx: Any, model_val: str | None) -> str:
    if not model_val or ":" not in model_val:
        return "Trường LLM"
    mid_s, vid_s = model_val.split(":", 1)
    res = get_model_ai_fields_config(ctx, int(mid_s), int(vid_s))
    if not res.ok or not isinstance(res.data, dict):
        return "Trường LLM"
    total = int(res.data.get("total_fields") or 0)
    selected = list(res.data.get("selected_codes") or [])
    if selected:
        return f"Trường LLM ({len(selected)}/{total})"
    return f"Trường LLM (tự động/{total})"


def _sample_questions_for_model(ctx: Any, model_val: str | None) -> tuple[list[str], bool]:
    if not model_val or ":" not in model_val:
        return list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS), False
    mid_s, _vid_s = model_val.split(":", 1)
    try:
        res = get_model_sample_questions_cfg(ctx, int(mid_s))
    except Exception:
        return list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS), False
    if not res.ok or not isinstance(res.data, dict):
        return list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS), False
    qs = [str(q).strip() for q in (res.data.get("questions") or []) if str(q or "").strip()]
    return (qs if qs else list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS)), bool(res.data.get("is_custom"))


def _samples_btn_label(questions: list[str], is_custom: bool) -> str:
    return f"Câu hỏi mẫu ({len(questions)})" if is_custom else "Câu hỏi mẫu"


def _render_samples_editor_rows(questions: list[str]) -> tuple[Any, str]:
    total = len(questions)
    badge_txt = f"{total} / 20 câu hỏi"
    if not questions:
        return empty_state(title="Chưa có câu hỏi mẫu", description="Nhập câu hỏi mới ở ô phía trên để thêm."), badge_txt
    rows: list[Any] = []
    for idx, q in enumerate(questions):
        rows.append(
            dmc.Group(
                gap="xs",
                align="center",
                wrap="nowrap",
                children=[
                    dmc.Badge(str(idx + 1), size="xs", variant="light", color="gray", w=24),
                    dmc.TextInput(
                        id={"type": "ai-analyst-sample-item-input", "idx": idx},
                        value=q,
                        size="xs",
                        style={"flex": "1 1 0%"},
                    ),
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:arrow-up", width=13),
                        id={"type": "ai-analyst-sample-move", "idx": idx, "dir": "up"},
                        size="sm",
                        variant="subtle",
                        color="gray",
                        disabled=(idx == 0),
                        **cast(dict[str, Any], {"aria-label": f"Đưa câu hỏi {idx + 1} lên"}),
                    ),
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:arrow-down", width=13),
                        id={"type": "ai-analyst-sample-move", "idx": idx, "dir": "down"},
                        size="sm",
                        variant="subtle",
                        color="gray",
                        disabled=(idx == total - 1),
                        **cast(dict[str, Any], {"aria-label": f"Đưa câu hỏi {idx + 1} xuống"}),
                    ),
                    dmc.ActionIcon(
                        DashIconify(icon="lucide:trash-2", width=13),
                        id={"type": "ai-analyst-sample-del", "idx": idx},
                        size="sm",
                        variant="subtle",
                        color="red",
                        **cast(dict[str, Any], {"aria-label": f"Xóa câu hỏi {idx + 1}"}),
                    ),
                ],
            )
        )
    return dmc.Stack(gap="xs", children=rows), badge_txt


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
    ollama_info = (
        ollama_res.data
        if ollama_res.ok and isinstance(ollama_res.data, dict)
        else {"online": False, "models": [], "choices": [], "timeout_sec": DEFAULT_AI_ANALYST_TIMEOUT_SEC}
    )
    ollama_models = list(cast(list[str], ollama_info.get("models") or []))
    llm_choices = list(cast(list[dict[str, Any]], ollama_info.get("choices") or []))
    default_timeout_sec = max(
        DEFAULT_AI_ANALYST_TIMEOUT_SEC,
        int(cast(Any, ollama_info.get("timeout_sec") or DEFAULT_AI_ANALYST_TIMEOUT_SEC)),
    )
    default_thinking = "auto"
    provider_meta_map: dict[str, dict[str, Any]] = {}
    if llm_choices:
        ollama_options = [{"value": str(c["value"]), "label": str(c["label"])} for c in llm_choices]
        for c in llm_choices:
            c_val = str(c["value"])
            c_t = max(DEFAULT_AI_ANALYST_TIMEOUT_SEC, int(c.get("timeout_sec") or DEFAULT_AI_ANALYST_TIMEOUT_SEC))
            c_th = str(c.get("thinking_level")) if c.get("thinking_level") in {"auto", "off", "low", "medium", "high"} else "auto"
            provider_meta_map[c_val] = {"timeout_sec": c_t, "thinking_level": c_th}
        def_choice = next((c for c in llm_choices if c.get("is_default")), llm_choices[0])
        default_ollama = str(def_choice["value"])
        if def_choice.get("timeout_sec"):
            default_timeout_sec = max(DEFAULT_AI_ANALYST_TIMEOUT_SEC, int(def_choice["timeout_sec"]))
        if def_choice.get("thinking_level") in {"auto", "off", "low", "medium", "high"}:
            default_thinking = str(def_choice["thinking_level"])
    else:
        ollama_options = [{"value": m, "label": m} for m in ollama_models]
        default_ollama = ollama_models[0] if ollama_models else "qwen2.5:7b"
        if default_ollama and not any(o["value"] == default_ollama for o in ollama_options):
            ollama_options.append({"value": default_ollama, "label": f"{default_ollama} (mặc định)"})

    sess_res = list_sessions(ctx)
    raw_sessions = sess_res.data if sess_res.ok and isinstance(sess_res.data, list) else []
    sessions = _visible_sidebar_sessions(raw_sessions)
    default_sess_id: int | None = int(sessions[0]["id"]) if sessions else None
    init_messages: list[dict[str, Any]] = []
    init_active_msg: dict[str, Any] | None = None
    if default_sess_id is not None:
        det = get_session_detail(ctx, default_sess_id)
        if det.ok and isinstance(det.data, dict):
            init_messages = list(det.data.get("messages") or [])
            asst_msgs = [m for m in init_messages if m.get("role") == "ASSISTANT" and m.get("intent")]
            if asst_msgs:
                init_active_msg = asst_msgs[-1]

    init_active_mid = int(init_active_msg["id"]) if init_active_msg else None
    ollama_online = bool(ollama_info.get("online"))
    conn_badge_cls = "chat-conn-badge " + ("chat-conn-online" if ollama_online else "chat-conn-offline")
    conn_label = "LLM sẵn sàng" if ollama_online else "LLM ngoại tuyến"
    fields_btn_label = _field_btn_label(ctx, default_model_val)
    init_samples, init_samples_custom = _sample_questions_for_model(ctx, default_model_val)
    samples_btn_label = _samples_btn_label(init_samples, init_samples_custom)

    return html.Div(
        id="ai-analyst-page-root",
        className="ai-analyst-page-root",
        children=[
            dcc.Store(id="ai-analyst-provider-meta-store", data=provider_meta_map),
            dcc.Store(id="ai-analyst-active-samples-store", data=init_samples),
            dcc.Store(id="ai-analyst-samples-draft-store", data=init_samples),
            dcc.Store(
                id="ai-analyst-state-store",
                data={
                    "session_id": default_sess_id,
                    "active_msg_id": init_active_mid,
                    "running_msg_id": None,
                    "preferred_view": "table",
                    "table_pages": {},
                },
            ),
            dcc.Store(id="ai-analyst-live-sig-store", data=None),
            dcc.Store(id="ai-analyst-job-done-seq", data=0),
            dcc.Interval(id="ai-analyst-poll-interval", interval=1800, disabled=True),
            html.Div(
                className="chat-workspace ai-analyst-workspace",
                children=[
                    # 1. Sidebar trái: Phiên chat
                    html.Aside(
                        id="ai-analyst-sidebar",
                        className="ai-analyst-sidebar",
                        children=[
                            html.Div(
                                className="ai-analyst-sidebar-head",
                                children=[
                                    dmc.Button(
                                        "Cuộc trò chuyện mới",
                                        id="ai-analyst-btn-new-session",
                                        leftSection=DashIconify(icon="lucide:square-pen", width=15),
                                        size="xs",
                                        variant="light",
                                        fullWidth=True,
                                    ),
                                ],
                            ),
                            html.Div(
                                id="ai-analyst-session-list-wrap",
                                className="ai-analyst-session-list",
                                children=_render_sidebar_sessions(sessions, default_sess_id),
                            ),
                        ],
                    ),
                    # 2. Khung Chat chính giữa
                    html.Section(
                        className="ai-analyst-main-chat",
                        children=[
                            html.Div(
                                className="chat-detail-header",
                                children=[
                                    html.Div(
                                        className="chat-detail-identity",
                                        children=[
                                            dmc.Tooltip(
                                                dmc.ActionIcon(
                                                    DashIconify(icon="lucide:panel-left", width=16),
                                                    id="ai-analyst-btn-toggle-sidebar",
                                                    variant="subtle",
                                                    color="gray",
                                                    **cast(dict[str, Any], {"aria-label": "Ẩn/hiện danh sách phiên"}),
                                                ),
                                                label="Ẩn/hiện danh sách phiên chat",
                                            ),
                                            html.Div("AI", className="chat-avatar chat-avatar-md chat-av-0"),
                                            html.Div(
                                                className="chat-detail-title-col",
                                                children=[
                                                    html.Div("Trợ lý AI Dữ liệu", className="chat-room-title"),
                                                    html.Div(
                                                        className="chat-room-meta",
                                                        children=[
                                                            html.Span(
                                                                [html.Span(className="chat-conn-dot"), html.Span(conn_label)],
                                                                id="ai-analyst-ollama-badge",
                                                                className=conn_badge_cls,
                                                            ),
                                                        ],
                                                    ),
                                                ],
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        className="chat-detail-actions ai-analyst-header-controls",
                                        children=[
                                            dmc.Tooltip(
                                                html.Div(
                                                    dmc.Select(
                                                        id="ai-analyst-model-select",
                                                        data=model_options,
                                                        value=default_model_val,
                                                        placeholder="Semantic Model...",
                                                        size="xs",
                                                        searchable=True,
                                                        w=185,
                                                        **cast(dict[str, Any], {"aria-label": "Semantic Model"}),
                                                    ),
                                                ),
                                                label="Semantic Model",
                                            ),
                                            dmc.Tooltip(
                                                html.Div(
                                                    dmc.Select(
                                                        id="ai-analyst-ollama-select",
                                                        data=ollama_options,
                                                        value=default_ollama,
                                                        placeholder="Chọn Model LLM (Multi-LLM)...",
                                                        size="xs",
                                                        searchable=True,
                                                        w=230,
                                                        **cast(dict[str, Any], {"aria-label": "Model LLM"}),
                                                    ),
                                                ),
                                                label="Model LLM (lấy từ cấu hình Multi-LLM OCR)",
                                            ),
                                            dmc.Tooltip(
                                                html.Div(
                                                    dmc.Select(
                                                        id="ai-analyst-thinking-select",
                                                        data=_ANALYST_THINKING_OPTIONS,
                                                        value=default_thinking,
                                                        allowDeselect=False,
                                                        size="xs",
                                                        w=135,
                                                        **cast(dict[str, Any], {"aria-label": "Mức suy luận LLM"}),
                                                    ),
                                                ),
                                                label="Mức suy luận (Thinking Level)",
                                            ),
                                            dmc.Tooltip(
                                                html.Div(
                                                    dmc.NumberInput(
                                                        id="ai-analyst-timeout-input",
                                                        value=default_timeout_sec,
                                                        min=15,
                                                        max=1800,
                                                        step=30,
                                                        size="xs",
                                                        suffix="s",
                                                        w=78,
                                                        **cast(dict[str, Any], {"aria-label": "Timeout (s)"}),
                                                    ),
                                                ),
                                                label="Timeout gọi LLM (giây)",
                                            ),
                                            dmc.Button(
                                                fields_btn_label,
                                                id="ai-analyst-btn-open-fields",
                                                leftSection=DashIconify(icon="lucide:sliders-horizontal", width=14),
                                                size="xs",
                                                variant="default",
                                                disabled=default_model_val is None,
                                            ),
                                            dmc.Button(
                                                samples_btn_label,
                                                id="ai-analyst-btn-open-samples",
                                                leftSection=DashIconify(icon="lucide:message-square-plus", width=14),
                                                size="xs",
                                                variant="default",
                                                disabled=default_model_val is None,
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            # Thân khung chat: Toolbar icon dọc bên trái + Luồng hỏi đáp & ô nhập liệu bên phải
                            html.Div(
                                className="ai-analyst-chat-body",
                                children=[
                                    html.Aside(
                                        id="ai-analyst-top-toolbar-host",
                                        className="ai-analyst-left-rail-host",
                                        children=_render_top_toolbar(init_active_msg),
                                    ),
                                    html.Div(
                                        className="ai-analyst-chat-column",
                                        children=[
                                            html.Div(
                                                id="ai-analyst-messages-pane",
                                                className="chat-messages-pane",
                                                children=[
                                                    html.Div(
                                                        id="ai-analyst-messages-history",
                                                        children=_render_chat_messages(
                                                            init_messages,
                                                            init_active_mid,
                                                            user_name=ctx.full_name or ctx.username,
                                                            username=ctx.username,
                                                            sample_questions=init_samples,
                                                        ),
                                                    ),
                                                    html.Div(id="ai-analyst-live-progress-host"),
                                                ],
                                            ),
                                            html.Div(id="ai-analyst-chat-feedback", style={"padding": "0 var(--space-12)"}),
                                            html.Div(
                                                className="chat-composer-wrap",
                                                children=[
                                                    html.Div(
                                                        className="chat-composer-card",
                                                        children=[
                                                            html.Div(
                                                                className="chat-composer-row",
                                                                children=[
                                                                    dmc.Textarea(
                                                                        id="ai-analyst-question-input",
                                                                        placeholder="Nhập câu hỏi phân tích dữ liệu... (Enter gửi · Shift+Enter xuống dòng)",
                                                                        autosize=True,
                                                                        minRows=1,
                                                                        maxRows=4,
                                                                        variant="unstyled",
                                                                        className="chat-textarea",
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
                                                    )
                                                ],
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                    # 3. Slider phải (ẩn mặc định): Kiểm chứng & SQL (Test)
                    html.Aside(
                        id="ai-analyst-sql-slider",
                        className="ai-analyst-sql-slider ai-analyst-slider-closed",
                        children=[
                            html.Div(
                                className="ai-analyst-slider-head",
                                children=[
                                    dmc.Group(
                                        gap="xs",
                                        children=[
                                            DashIconify(icon="lucide:code-2", width=16),
                                            dmc.Text("Kiểm chứng & SQL (Test)", fw=700, size="sm"),
                                        ],
                                    ),
                                    dmc.Group(
                                        gap="xs",
                                        children=[
                                            dmc.Button(
                                                "Chạy lại Test",
                                                id="ai-analyst-btn-retest",
                                                leftSection=DashIconify(icon="lucide:play", width=13),
                                                size="xs",
                                                variant="light",
                                                disabled=(init_active_msg is None),
                                            ),
                                            dmc.ActionIcon(
                                                DashIconify(icon="lucide:x", width=16),
                                                id="ai-analyst-btn-close-sql-slider",
                                                variant="subtle",
                                                color="gray",
                                                **cast(dict[str, Any], {"aria-label": "Đóng thanh kiểm chứng"}),
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                            html.Div(
                                id="ai-analyst-panel-sql",
                                className="ai-analyst-slider-body",
                                children=_render_sql_panel(init_active_msg),
                            ),
                        ],
                    ),
                ],
            ),
            # Modal Tree chọn trường dữ liệu gửi LLM theo MODEL_ID (Phương án B)
            dmc.Modal(
                id="ai-analyst-fields-modal",
                title="Chọn trường dữ liệu gửi vào LLM (theo Semantic Model)",
                opened=False,
                size="lg",
                children=[
                    dmc.Stack(
                        gap="sm",
                        children=[
                            dmc.Group(
                                justify="space-between",
                                children=[
                                    dmc.Text(
                                        "Cây Bảng → Trường dữ liệu. Nếu bỏ chọn hết, hệ thống tự động chọn top 30 trường theo câu hỏi.",
                                        size="xs",
                                        c="dimmed",
                                    ),
                                    dmc.Badge(
                                        "Đã chọn: 0 / 0 trường",
                                        id="ai-analyst-fields-count-badge",
                                        color="blue",
                                        variant="light",
                                        size="sm",
                                    ),
                                ],
                            ),
                            dmc.TextInput(
                                id="ai-analyst-fields-search",
                                placeholder="Tìm theo tên bảng, mã cột hoặc nhãn tiếng Việt...",
                                leftSection=DashIconify(icon="lucide:search", width=14),
                                size="xs",
                            ),
                            html.Div(
                                id="ai-analyst-fields-list-wrap",
                                className="ai-analyst-fields-scroll",
                                children=dmc.CheckboxGroup(
                                    id="ai-analyst-fields-checklist",
                                    value=[],
                                    children=[],
                                ),
                            ),
                            dmc.Group(
                                justify="space-between",
                                children=[
                                    dmc.Button(
                                        "Dùng mặc định tự động",
                                        id="ai-analyst-btn-fields-auto",
                                        variant="subtle",
                                        size="xs",
                                        color="gray",
                                    ),
                                    dmc.Group(
                                        gap="xs",
                                        children=[
                                            dmc.Button(
                                                "Đóng",
                                                id="ai-analyst-btn-fields-cancel",
                                                variant="default",
                                                size="xs",
                                            ),
                                            dmc.Button(
                                                "Lưu cấu hình",
                                                id="ai-analyst-btn-fields-save",
                                                size="xs",
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    )
                ],
            ),
            # Modal khai báo câu hỏi mẫu gợi ý theo Semantic Model (Phương án A)
            dmc.Modal(
                id="ai-analyst-samples-modal",
                title="Câu hỏi mẫu gợi ý theo Semantic Model",
                opened=False,
                size="lg",
                children=[
                    dmc.Stack(
                        gap="sm",
                        children=[
                            dmc.Group(
                                justify="space-between",
                                children=[
                                    dmc.Text(
                                        "Các câu hỏi này hiển thị thành nút gợi ý nhanh khi bắt đầu cuộc trò chuyện mới trên Semantic Model đang chọn.",
                                        size="xs",
                                        c="dimmed",
                                    ),
                                    dmc.Badge(
                                        f"{len(init_samples)} / 20 câu hỏi",
                                        id="ai-analyst-samples-count-badge",
                                        color="blue",
                                        variant="light",
                                        size="sm",
                                    ),
                                ],
                            ),
                            dmc.Group(
                                gap="xs",
                                align="center",
                                children=[
                                    dmc.TextInput(
                                        id="ai-analyst-sample-new-input",
                                        placeholder="Nhập câu hỏi mẫu mới (vd: So sánh doanh thu tháng này và tháng trước)...",
                                        size="xs",
                                        style={"flex": "1 1 0%"},
                                    ),
                                    dmc.Button(
                                        "Thêm",
                                        id="ai-analyst-btn-sample-add",
                                        leftSection=DashIconify(icon="lucide:plus", width=13),
                                        size="xs",
                                        variant="light",
                                    ),
                                ],
                            ),
                            html.Div(
                                id="ai-analyst-samples-list-wrap",
                                className="ai-analyst-fields-scroll",
                                children=_render_samples_editor_rows(init_samples)[0],
                            ),
                            dmc.Group(
                                justify="space-between",
                                children=[
                                    dmc.Button(
                                        "Khôi phục mặc định",
                                        id="ai-analyst-btn-samples-reset",
                                        variant="subtle",
                                        size="xs",
                                        color="gray",
                                    ),
                                    dmc.Group(
                                        gap="xs",
                                        children=[
                                            dmc.Button(
                                                "Đóng",
                                                id="ai-analyst-btn-samples-cancel",
                                                variant="default",
                                                size="xs",
                                            ),
                                            dmc.Button(
                                                "Lưu câu hỏi mẫu",
                                                id="ai-analyst-btn-samples-save",
                                                size="xs",
                                            ),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    )
                ],
            ),
        ],
    )


@callback(
    Output("ai-analyst-thinking-select", "value"),
    Output("ai-analyst-timeout-input", "value"),
    Input("ai-analyst-ollama-select", "value"),
    State("ai-analyst-provider-meta-store", "data"),
    State("ai-analyst-thinking-select", "value"),
    State("ai-analyst-timeout-input", "value"),
    prevent_initial_call=True,
)
def on_llm_provider_select_change(
    ollama_val: str | None,
    meta_map: dict[str, Any] | None,
    cur_thinking: str | None,
    cur_timeout: int | float | None,
) -> tuple[Any, Any]:
    if not ollama_val or not isinstance(meta_map, dict) or ollama_val not in meta_map:
        return no_update, no_update
    info = meta_map.get(ollama_val) or {}
    next_th = str(info.get("thinking_level") or "auto")
    next_to = max(DEFAULT_AI_ANALYST_TIMEOUT_SEC, int(info.get("timeout_sec") or DEFAULT_AI_ANALYST_TIMEOUT_SEC))
    out_th: Any = no_update if next_th == cur_thinking else next_th
    out_to: Any = no_update if (cur_timeout is not None and int(cur_timeout) == next_to) else next_to
    return out_th, out_to


@callback(
    Output("ai-analyst-question-input", "value", allow_duplicate=True),
    Input({"type": "ai-analyst-sample-chip", "idx": ALL}, "n_clicks"),
    State("ai-analyst-active-samples-store", "data"),
    prevent_initial_call=True,
)
def on_sample_chip_click(clicks: list[int | None], active_samples: list[str] | None) -> Any:
    if not any(clicks or []):
        return no_update
    trig = dash.ctx.triggered_id
    src = list(active_samples) if active_samples else list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS)
    if isinstance(trig, dict) and "idx" in trig:
        idx = int(trig["idx"])
        if 0 <= idx < len(src):
            return src[idx]
    return no_update


@callback(
    Output("ai-analyst-samples-modal", "opened"),
    Output("ai-analyst-samples-list-wrap", "children"),
    Output("ai-analyst-samples-draft-store", "data"),
    Output("ai-analyst-samples-count-badge", "children"),
    Output("ai-analyst-sample-new-input", "value"),
    Output("ai-analyst-btn-open-samples", "children"),
    Output("ai-analyst-active-samples-store", "data"),
    Output("ai-analyst-messages-history", "children", allow_duplicate=True),
    Input("ai-analyst-btn-open-samples", "n_clicks"),
    Input("ai-analyst-btn-sample-add", "n_clicks"),
    Input("ai-analyst-btn-samples-save", "n_clicks"),
    Input("ai-analyst-btn-samples-reset", "n_clicks"),
    Input("ai-analyst-btn-samples-cancel", "n_clicks"),
    Input("ai-analyst-model-select", "value"),
    Input({"type": "ai-analyst-sample-move", "idx": ALL, "dir": ALL}, "n_clicks"),
    Input({"type": "ai-analyst-sample-del", "idx": ALL}, "n_clicks"),
    State("ai-analyst-samples-modal", "opened"),
    State("ai-analyst-samples-draft-store", "data"),
    State("ai-analyst-sample-new-input", "value"),
    State({"type": "ai-analyst-sample-item-input", "idx": ALL}, "value"),
    State("ai-analyst-state-store", "data"),
    prevent_initial_call=True,
)
def on_samples_modal_action(
    _open_clicks: int | None,
    _add_clicks: int | None,
    _save_clicks: int | None,
    _reset_clicks: int | None,
    _cancel_clicks: int | None,
    model_val: str | None,
    move_clicks: list[int | None],
    del_clicks: list[int | None],
    is_opened: bool | None,
    draft_data: list[str] | None,
    new_question: str | None,
    item_inputs: list[str | None] | None,
    state_data: dict[str, Any] | None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None or not model_val or ":" not in model_val:
        return (False, no_update, no_update, no_update, no_update, "Câu hỏi mẫu", list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS), no_update)

    mid_s, _vid_s = model_val.split(":", 1)
    model_id = int(mid_s)
    trig = dash.ctx.triggered_id
    state = dict(state_data or {})
    on_welcome = state.get("session_id") is None

    if trig == "ai-analyst-btn-samples-cancel":
        return False, no_update, no_update, no_update, no_update, no_update, no_update, no_update

    if trig == "ai-analyst-model-select":
        qs, is_custom = _sample_questions_for_model(ctx, model_val)
        rows_ui, badge_txt = _render_samples_editor_rows(qs)
        hist_upd: Any = (
            _render_chat_messages([], None, user_name=ctx.full_name or ctx.username, username=ctx.username, sample_questions=qs)
            if on_welcome
            else no_update
        )
        return False, rows_ui, qs, badge_txt, "", _samples_btn_label(qs, is_custom), qs, hist_upd

    if trig == "ai-analyst-btn-open-samples":
        qs, _is_custom = _sample_questions_for_model(ctx, model_val)
        rows_ui, badge_txt = _render_samples_editor_rows(qs)
        return True, rows_ui, qs, badge_txt, "", no_update, no_update, no_update

    if not is_opened:
        return (no_update,) * 8

    current = list(draft_data or [])
    if item_inputs is not None and len(item_inputs) == len(current):
        current = [str(x or "").strip() for x in item_inputs if str(x or "").strip()]

    if trig == "ai-analyst-btn-sample-add":
        cand = (new_question or "").strip()[:500]
        if cand and cand.casefold() not in {q.casefold() for q in current} and len(current) < 20:
            current.append(cand)
        rows_ui, badge_txt = _render_samples_editor_rows(current)
        return True, rows_ui, current, badge_txt, "", no_update, no_update, no_update

    if isinstance(trig, dict) and trig.get("type") == "ai-analyst-sample-move":
        trig_items = list(dash.ctx.triggered or [])
        trig_val = trig_items[0].get("value") if trig_items else None
        if not trig_val or not any(move_clicks or []):
            return (no_update,) * 8
        idx = int(trig["idx"])
        direction = str(trig.get("dir") or "")
        if direction == "up" and 0 < idx < len(current):
            current[idx - 1], current[idx] = current[idx], current[idx - 1]
        elif direction == "down" and 0 <= idx < len(current) - 1:
            current[idx + 1], current[idx] = current[idx], current[idx + 1]
        rows_ui, badge_txt = _render_samples_editor_rows(current)
        return True, rows_ui, current, badge_txt, no_update, no_update, no_update, no_update

    if isinstance(trig, dict) and trig.get("type") == "ai-analyst-sample-del":
        trig_items = list(dash.ctx.triggered or [])
        trig_val = trig_items[0].get("value") if trig_items else None
        if not trig_val or not any(del_clicks or []):
            return (no_update,) * 8
        idx = int(trig["idx"])
        if 0 <= idx < len(current):
            current.pop(idx)
        rows_ui, badge_txt = _render_samples_editor_rows(current)
        return True, rows_ui, current, badge_txt, no_update, no_update, no_update, no_update

    if trig == "ai-analyst-btn-samples-reset":
        sres = save_model_sample_questions_cfg(ctx, AiAnalystSampleQuestionsCfgDTO(model_id=model_id, questions=[]))
        qs_out = list((sres.data or {}).get("questions") or DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS) if sres.ok else list(DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS)
        hist_upd = (
            _render_chat_messages([], None, user_name=ctx.full_name or ctx.username, username=ctx.username, sample_questions=qs_out)
            if on_welcome
            else no_update
        )
        return False, no_update, qs_out, no_update, "", _samples_btn_label(qs_out, False), qs_out, hist_upd

    if trig == "ai-analyst-btn-samples-save":
        sres = save_model_sample_questions_cfg(ctx, AiAnalystSampleQuestionsCfgDTO(model_id=model_id, questions=current))
        qs_out = list((sres.data or {}).get("questions") or DEFAULT_AI_ANALYST_SAMPLE_QUESTIONS) if sres.ok else current
        is_custom_out = bool((sres.data or {}).get("is_custom")) if sres.ok else bool(current)
        hist_upd = (
            _render_chat_messages([], None, user_name=ctx.full_name or ctx.username, username=ctx.username, sample_questions=qs_out)
            if on_welcome
            else no_update
        )
        return False, no_update, qs_out, no_update, "", _samples_btn_label(qs_out, is_custom_out), qs_out, hist_upd

    return (no_update,) * 8


@callback(
    Output("ai-analyst-fields-modal", "opened"),
    Output("ai-analyst-fields-checklist", "children"),
    Output("ai-analyst-fields-checklist", "value"),
    Output("ai-analyst-fields-count-badge", "children"),
    Output("ai-analyst-btn-open-fields", "children"),
    Input("ai-analyst-btn-open-fields", "n_clicks"),
    Input("ai-analyst-btn-fields-save", "n_clicks"),
    Input("ai-analyst-btn-fields-auto", "n_clicks"),
    Input("ai-analyst-btn-fields-cancel", "n_clicks"),
    Input("ai-analyst-fields-search", "value"),
    Input("ai-analyst-model-select", "value"),
    Input("ai-analyst-fields-checklist", "value"),
    Input({"type": "ai-analyst-tree-toggle-tbl", "idx": ALL, "table": ALL}, "n_clicks"),
    State("ai-analyst-fields-modal", "opened"),
    prevent_initial_call=True,
)
def on_fields_modal_action(
    _open_clicks: int | None,
    _save_clicks: int | None,
    _auto_clicks: int | None,
    _cancel_clicks: int | None,
    search_val: str | None,
    model_val: str | None,
    checked_vals: list[str] | None,
    tbl_toggle_clicks: list[int | None],
    is_opened: bool | None,
) -> tuple[Any, Any, Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None or not model_val or ":" not in model_val:
        return False, [], [], "Đã chọn: 0 / 0 trường", "Trường LLM"

    mid_s, vid_s = model_val.split(":", 1)
    model_id = int(mid_s)
    version_id = int(vid_s)
    trig = dash.ctx.triggered_id

    if trig == "ai-analyst-btn-fields-cancel":
        return False, no_update, no_update, no_update, no_update

    if trig == "ai-analyst-btn-fields-save":
        save_model_ai_fields_config(
            ctx,
            AiAnalystModelFieldCfgDTO(model_id=model_id, field_codes=list(checked_vals or [])),
        )
        return False, no_update, no_update, no_update, _field_btn_label(ctx, model_val)

    if trig == "ai-analyst-btn-fields-auto":
        save_model_ai_fields_config(ctx, AiAnalystModelFieldCfgDTO(model_id=model_id, field_codes=[]))
        return False, no_update, [], "Đã chọn: 0 trường (tự động)", _field_btn_label(ctx, model_val)

    if trig == "ai-analyst-model-select":
        return False, no_update, no_update, no_update, _field_btn_label(ctx, model_val)

    if trig == "ai-analyst-fields-search" and not is_opened:
        return no_update, no_update, no_update, no_update, no_update

    cfg_res = get_model_ai_fields_config(ctx, model_id, version_id)
    if not cfg_res.ok or not isinstance(cfg_res.data, dict):
        return True, [], [], "Đã chọn: 0 / 0 trường", _field_btn_label(ctx, model_val)

    all_fields = list(cfg_res.data.get("fields") or [])
    saved_codes = list(cfg_res.data.get("selected_codes") or [])

    if trig == "ai-analyst-btn-open-fields":
        active_val = saved_codes
        tree_nodes, count_text = _render_fields_tree(all_fields, active_val, search_val or "")
        return True, tree_nodes, active_val, count_text, no_update

    if not is_opened:
        return no_update, no_update, no_update, no_update, no_update

    active_val = list(checked_vals or [])

    # Bấm Chọn cả bảng / Bỏ chọn bảng trong Tree
    if isinstance(trig, dict) and trig.get("type") == "ai-analyst-tree-toggle-tbl":
        if not any(tbl_toggle_clicks or []):
            return no_update, no_update, no_update, no_update, no_update
        target_tbl = str(trig.get("table") or "")
        tbl_codes = [f["field_code"] for f in all_fields if str(f.get("table_name") or "Khác") == target_tbl]
        active_set = set(active_val)
        if tbl_codes and all(c in active_set for c in tbl_codes):
            active_val = [c for c in active_val if c not in set(tbl_codes)]
        else:
            for c in tbl_codes:
                if c not in active_set:
                    active_val.append(c)
                    active_set.add(c)
        tree_nodes, count_text = _render_fields_tree(all_fields, active_val, search_val or "")
        return True, tree_nodes, active_val, count_text, no_update

    # Khi tích/bỏ checkbox từng field con -> cập nhật badge đếm & tree badge tức thì (không đổi value)
    tree_nodes, count_text = _render_fields_tree(all_fields, active_val, search_val or "")
    if trig == "ai-analyst-fields-checklist":
        return True, tree_nodes, no_update, count_text, no_update
    return True, tree_nodes, active_val, count_text, no_update


def _trace_poll_signature(msg: dict[str, Any]) -> str:
    """Chữ ký gọn của trạng thái RUNNING để chỉ re-render DOM khi có bước tiến triển thực sự."""
    tr = msg.get("trace") or {}
    steps = list(tr.get("steps") or [])
    last_st = steps[-1] if steps else {}
    return (
        f"{msg.get('status')}|{len(steps)}|"
        f"{last_st.get('key', '')}:{last_st.get('status', '')}:{len(str(last_st.get('detail') or ''))}|"
        f"{bool(msg.get('compiled_sql'))}"
    )


@callback(
    Output("ai-analyst-poll-interval", "disabled", allow_duplicate=True),
    Output("ai-analyst-live-sig-store", "data", allow_duplicate=True),
    Output("ai-analyst-live-progress-host", "children", allow_duplicate=True),
    Output("ai-analyst-panel-sql", "children", allow_duplicate=True),
    Output("ai-analyst-job-done-seq", "data"),
    Input("ai-analyst-poll-interval", "n_intervals"),
    State("ai-analyst-state-store", "data"),
    State("ai-analyst-live-sig-store", "data"),
    State("ai-analyst-job-done-seq", "data"),
    prevent_initial_call=True,
)
def on_analyst_poll(
    _n_intervals: int | None,
    state_data: dict[str, Any] | None,
    prev_sig: str | None,
    done_seq: int | None,
) -> tuple[Any, Any, Any, Any, Any]:
    ctx = get_current_ctx()
    if ctx is None:
        return True, no_update, no_update, no_update, no_update
    state = dict(state_data or {})
    running_msg_id = state.get("running_msg_id")
    if running_msg_id is None:
        return True, None, None, no_update, no_update
    pres = get_running_message_progress(ctx, int(running_msg_id))
    if pres.ok and isinstance(pres.data, dict) and str(pres.data.get("status") or "") == "RUNNING":
        live_msg = pres.data
        sig = _trace_poll_signature(live_msg)
        if sig == prev_sig:
            # Không có bước tiến triển mới -> không chạm DOM để giữ thao tác UI/cuộn trang mượt tuyệt đối.
            return False, no_update, no_update, no_update, no_update
        live_user_msg = state.get("live_user_msg")
        return (
            False,
            sig,
            _render_live_progress_bubbles(live_user_msg, live_msg, username=ctx.username),
            _render_sql_panel(live_msg),
            no_update,
        )
    return True, None, no_update, no_update, int(done_seq or 0) + 1


@callback(
    Output("ai-analyst-state-store", "data", allow_duplicate=True),
    Output("ai-analyst-top-toolbar-host", "children", allow_duplicate=True),
    Output({"type": "ai-analyst-msg-visual-slot", "msg_id": ALL}, "children"),
    Output("ai-analyst-chat-feedback", "children", allow_duplicate=True),
    Input("ai-analyst-tb-view-bar", "n_clicks"),
    Input("ai-analyst-tb-view-line", "n_clicks"),
    Input("ai-analyst-tb-view-pie", "n_clicks"),
    Input("ai-analyst-tb-view-table", "n_clicks"),
    Input("ai-analyst-tb-view-matrix", "n_clicks"),
    Input("ai-analyst-tb-view-kpi", "n_clicks"),
    Input({"type": "ai-analyst-table-page", "msg_id": ALL, "dir": ALL}, "n_clicks"),
    Input({"type": "ai-analyst-matrix-chip", "msg_id": ALL, "axis": ALL, "idx": ALL}, "n_clicks"),
    State("ai-analyst-state-store", "data"),
    State({"type": "ai-analyst-msg-visual-slot", "msg_id": ALL}, "id"),
    prevent_initial_call=True,
)
def on_analyst_visual_action(
    _tb_bar: int | None,
    _tb_line: int | None,
    _tb_pie: int | None,
    _tb_table: int | None,
    _tb_matrix: int | None,
    _tb_kpi: int | None,
    table_page_clicks: list[int | None],
    matrix_chip_clicks: list[int | None],
    state_data: dict[str, Any] | None,
    slot_ids: list[dict[str, Any]] | None,
) -> tuple[Any, Any, list[Any], Any]:
    """Đổi biểu đồ / phân trang / chip Ma trận cục bộ trên đúng 1 bong bóng kết quả (0ms re-render lịch sử)."""
    n_slots = len(slot_ids or [])
    no_slots = [no_update] * n_slots
    ctx = get_current_ctx()
    if ctx is None:
        return no_update, no_update, no_slots, no_update

    trig = dash.ctx.triggered_id
    state = dict(state_data or {})
    active_msg_id: int | None = state.get("active_msg_id")
    preferred_view: str = str(state.get("preferred_view") or "table").lower()
    table_pages: dict[str, int] = {str(k): int(v) for k, v in dict(state.get("table_pages") or {}).items()}
    trig_items = list(dash.ctx.triggered or [])
    trig_val = trig_items[0].get("value") if trig_items else None
    if not trig_val:
        return no_update, no_update, no_slots, no_update

    def _slot_updates(target_mid: int, msg_obj: dict[str, Any]) -> list[Any]:
        children = _render_msg_visual_slot_children(msg_obj, username=ctx.username)
        return [
            children if int(sid.get("msg_id") or 0) == int(target_mid) else no_update
            for sid in (slot_ids or [])
        ]

    if isinstance(trig, str) and trig.startswith("ai-analyst-tb-view-"):
        target_mode = trig.removeprefix("ai-analyst-tb-view-")
        if target_mode not in ("table", "matrix", "bar", "line", "pie", "kpi"):
            return no_update, no_update, no_slots, no_update
        new_state = {**state, "preferred_view": target_mode}
        if not active_msg_id:
            return new_state, _render_top_toolbar(None, preferred_view=target_mode), no_slots, no_update
        sw_res = switch_message_chart_view(ctx, int(active_msg_id), target_mode)
        if not sw_res.ok or not isinstance(sw_res.data, dict):
            return no_update, no_update, no_slots, error_state(title="Không đổi được hiển thị", message=sw_res.message or "Lỗi đổi chế độ xem.")
        updated_msg = sw_res.data
        return (
            new_state,
            _render_top_toolbar(updated_msg, preferred_view=target_mode),
            _slot_updates(int(active_msg_id), updated_msg),
            None,
        )

    if isinstance(trig, dict) and trig.get("type") == "ai-analyst-table-page":
        if not any(table_page_clicks or []):
            return no_update, no_update, no_slots, no_update
        target_mid = int(trig["msg_id"])
        cur_p = int(table_pages.get(str(target_mid), 1))
        target_page = max(1, cur_p - 1) if str(trig.get("dir") or "") == "prev" else cur_p + 1
        pg_res = get_message_table_page(ctx, target_mid, page=target_page, page_size=_TABLE_PAGE_SIZE)
        if not pg_res.ok or not isinstance(pg_res.data, dict):
            return no_update, no_update, no_slots, error_state(title="Không tải được trang", message=pg_res.message or "Lỗi phân trang dữ liệu.")
        from app.services.ai_analyst import _cache_live_query_result

        _cache_live_query_result(target_mid, ctx.username, pg_res.data)
        table_pages[str(target_mid)] = int(pg_res.data.get("page") or target_page)
        mdet = get_message_detail(ctx, target_mid)
        if not mdet.ok or not isinstance(mdet.data, dict):
            return no_update, no_update, no_slots, no_update
        new_state = {**state, "active_msg_id": target_mid, "table_pages": table_pages}
        return (
            new_state,
            _render_top_toolbar(mdet.data, preferred_view=preferred_view),
            _slot_updates(target_mid, mdet.data),
            None,
        )

    if isinstance(trig, dict) and trig.get("type") == "ai-analyst-matrix-chip":
        if not any(matrix_chip_clicks or []):
            return no_update, no_update, no_slots, no_update
        target_mid = int(trig["msg_id"])
        axis_str = str(trig.get("axis") or "")
        idx_str = str(trig.get("idx") or "")
        m_res = configure_message_matrix_view(ctx, target_mid, axis=axis_str, idx=idx_str)
        if not m_res.ok or not isinstance(m_res.data, dict):
            return no_update, no_update, no_slots, error_state(title="Không đổi được cấu hình Ma trận", message=m_res.message or "Lỗi cập nhật Ma trận.")
        if not m_res.data.get("changed"):
            return no_update, no_update, no_slots, no_update
        updated_msg = m_res.data["message"]
        new_state = {**state, "active_msg_id": target_mid}
        return (
            new_state,
            _render_top_toolbar(updated_msg, preferred_view=preferred_view),
            _slot_updates(target_mid, updated_msg),
            None,
        )

    return no_update, no_update, no_slots, no_update


@callback(
    Output("ai-analyst-state-store", "data", allow_duplicate=True),
    Output("ai-analyst-poll-interval", "disabled", allow_duplicate=True),
    Output("ai-analyst-live-sig-store", "data", allow_duplicate=True),
    Output("ai-analyst-sql-slider", "className"),
    Output("ai-analyst-session-list-wrap", "children"),
    Output("ai-analyst-top-toolbar-host", "children", allow_duplicate=True),
    Output("ai-analyst-messages-history", "children", allow_duplicate=True),
    Output("ai-analyst-live-progress-host", "children", allow_duplicate=True),
    Output("ai-analyst-panel-sql", "children", allow_duplicate=True),
    Output("ai-analyst-btn-retest", "disabled"),
    Output("ai-analyst-btn-send", "disabled"),
    Output("ai-analyst-chat-feedback", "children", allow_duplicate=True),
    Output("ai-analyst-question-input", "value"),
    Input("ai-analyst-btn-new-session", "n_clicks"),
    Input("ai-analyst-btn-send", "n_clicks"),
    Input("ai-analyst-job-done-seq", "data"),
    Input("ai-analyst-btn-retest", "n_clicks"),
    Input({"type": "ai-analyst-select-session", "session_id": ALL}, "n_clicks"),
    Input({"type": "ai-analyst-del-session", "session_id": ALL}, "n_clicks"),
    Input({"type": "ai-analyst-inspect-msg", "msg_id": ALL}, "n_clicks"),
    State("ai-analyst-state-store", "data"),
    State("ai-analyst-model-select", "value"),
    State("ai-analyst-ollama-select", "value"),
    State("ai-analyst-thinking-select", "value"),
    State("ai-analyst-timeout-input", "value"),
    State("ai-analyst-question-input", "value"),
    prevent_initial_call=True,
)
def on_analyst_action(
    _new_clicks: int | None,
    _send_clicks: int | None,
    _job_done_seq: int | None,
    _retest_clicks: int | None,
    sel_sess_clicks: list[int | None],
    del_sess_clicks: list[int | None],
    inspect_msg_clicks: list[int | None],
    state_data: dict[str, Any] | None = None,
    model_val: str | None = None,
    ollama_val: str | None = None,
    thinking_val: str | None = None,
    timeout_val: int | float | None = None,
    question_val: str | None = None,
) -> tuple[Any, ...]:
    ctx = get_current_ctx()
    if ctx is None:
        return (no_update,) * 13

    trig = dash.ctx.triggered_id
    state = dict(state_data or {})
    sess_id: int | None = state.get("session_id")
    active_msg_id: int | None = state.get("active_msg_id")
    running_msg_id: int | None = state.get("running_msg_id")
    preferred_view: str = str(state.get("preferred_view") or "table").lower()
    table_pages: dict[str, int] = {str(k): int(v) for k, v in dict(state.get("table_pages") or {}).items()}
    live_user_msg: dict[str, Any] | None = state.get("live_user_msg")
    feedback: Any = None
    clear_q: Any = no_update
    draft_new = False

    if trig == "ai-analyst-btn-new-session":
        # Phong cách Gemini / Claude: chỉ đưa về màn hình sẵn sàng, chưa ghi phiên rỗng vào DB
        # cho tới khi người dùng thực sự gửi câu hỏi đầu tiên (lấy làm tiêu đề phiên).
        sess_id = None
        active_msg_id = None
        running_msg_id = None
        live_user_msg = None
        preferred_view = "table"
        draft_new = True
        clear_q = ""

    elif isinstance(trig, dict) and trig.get("type") == "ai-analyst-select-session":
        if not any(sel_sess_clicks or []):
            return (no_update,) * 13
        sess_id = int(trig["session_id"])
        active_msg_id = None
        running_msg_id = None
        live_user_msg = None

    elif isinstance(trig, dict) and trig.get("type") == "ai-analyst-del-session":
        if not any(del_sess_clicks or []):
            return (no_update,) * 13
        del_id = int(trig["session_id"])
        dres = delete_session(ctx, del_id)
        if not dres.ok:
            feedback = error_state(title="Không xóa được phiên", message=dres.message or "Lỗi xóa phiên.")
            return (no_update,) * 11 + (feedback, no_update)
        if sess_id == del_id:
            sess_id = None
            active_msg_id = None
            running_msg_id = None
            live_user_msg = None

    elif trig == "ai-analyst-btn-send":
        qtext = (question_val or "").strip()
        if not qtext:
            feedback = error_state(title="Thiếu câu hỏi", message="Vui lòng nhập câu hỏi tiếng Việt trước khi gửi.")
            return (no_update,) * 11 + (feedback, no_update)
        if running_msg_id is not None:
            chk_live = get_running_message_progress(ctx, int(running_msg_id))
            if chk_live.ok and isinstance(chk_live.data, dict) and str(chk_live.data.get("status") or "") == "RUNNING":
                return (no_update,) * 13
            running_msg_id = None

        created_new_sess = False
        if not sess_id:
            if not model_val or ":" not in model_val:
                feedback = error_state(title="Thiếu mô hình", message="Cần có ít nhất một Semantic Model ACTIVE.")
                return (no_update,) * 11 + (feedback, no_update)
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
                return (no_update,) * 11 + (feedback, no_update)
            sess_id = int(cres.data["id"])
            created_new_sess = True

        parsed_timeout = int(timeout_val) if timeout_val is not None else None
        eff_thinking: Any = (
            thinking_val if thinking_val in {"auto", "off", "low", "medium", "high"} else None
        )
        jres = start_ask_job(
            ctx,
            AiAnalystAskDTO(
                session_id=sess_id,
                question=qtext,
                ollama_model=ollama_val,
                thinking_level=eff_thinking,
                timeout_sec=parsed_timeout,
            ),
        )
        clear_q = ""
        if not jres.ok or not isinstance(jres.data, dict):
            feedback = error_state(title="Không khởi chạy được truy vấn", message=jres.message or "Lỗi khởi tạo AI Analyst.")
        else:
            live_user_msg = jres.data["user_message"]
            live_asst_msg = jres.data["assistant_message"]
            running_msg_id = int(live_asst_msg["id"])
            active_msg_id = running_msg_id
            # Trả về ngay luồng live mà không vẽ lại toàn bộ bảng/biểu đồ cũ -> hết khựng màn hình khi bấm Enter
            new_state_fast = {
                "session_id": sess_id,
                "active_msg_id": active_msg_id,
                "running_msg_id": running_msg_id,
                "preferred_view": preferred_view,
                "table_pages": table_pages,
                "live_user_msg": live_user_msg,
            }
            sb_update: Any = no_update
            hist_update: Any = no_update
            if created_new_sess:
                sres_fast = list_sessions(ctx)
                vis_fast = _visible_sidebar_sessions(
                    sres_fast.data if sres_fast.ok and isinstance(sres_fast.data, list) else []
                )
                sb_update = _render_sidebar_sessions(vis_fast, sess_id)
                hist_update = None
            return (
                new_state_fast,
                False,
                _trace_poll_signature(live_asst_msg),
                no_update,
                sb_update,
                no_update,
                hist_update,
                _render_live_progress_bubbles(live_user_msg, live_asst_msg, username=ctx.username),
                _render_sql_panel(live_asst_msg),
                True,
                True,
                None,
                "",
            )

    elif isinstance(trig, dict) and trig.get("type") == "ai-analyst-inspect-msg":
        if not any(inspect_msg_clicks or []):
            return (no_update,) * 13
        target_mid = int(trig["msg_id"])
        active_msg_id = target_mid
        inspected_msg: dict[str, Any] | None = None
        messages_insp: list[dict[str, Any]] = []
        if sess_id:
            det_insp = get_session_detail(ctx, int(sess_id))
            if det_insp.ok and isinstance(det_insp.data, dict):
                messages_insp = list(det_insp.data.get("messages") or [])
                inspected_msg = next((m for m in messages_insp if int(m["id"]) == target_mid), None)
        new_state = {**state, "active_msg_id": active_msg_id}
        can_retest = not (inspected_msg and inspected_msg.get("intent") and not running_msg_id)
        return (
            new_state,
            no_update,
            no_update,
            "ai-analyst-sql-slider",
            no_update,
            _render_top_toolbar(inspected_msg, preferred_view=preferred_view),
            _render_chat_messages(messages_insp, active_msg_id, user_name=ctx.full_name or ctx.username, username=ctx.username),
            no_update,
            _render_sql_panel(inspected_msg),
            can_retest,
            no_update,
            no_update,
            no_update,
        )

    elif trig == "ai-analyst-btn-retest" and active_msg_id and not running_msg_id:
        rres = retest_message(ctx, AiAnalystRetestDTO(msg_id=int(active_msg_id)))
        if not rres.ok:
            feedback = error_state(title="Chạy lại Test thất bại", message=rres.message or "Lỗi chạy lại truy vấn.")

    sres = list_sessions(ctx)
    raw_sessions = sres.data if sres.ok and isinstance(sres.data, list) else []
    sessions = _visible_sidebar_sessions(raw_sessions)
    if draft_new:
        final_sess_id = None
    elif sess_id is None or not any(int(s["id"]) == int(sess_id) for s in sessions):
        final_sess_id = int(sessions[0]["id"]) if sessions else None
    else:
        final_sess_id = int(sess_id)

    messages: list[dict[str, Any]] = []
    active_msg: dict[str, Any] | None = None
    still_running = False

    if final_sess_id:
        det = get_session_detail(ctx, final_sess_id)
        if det.ok and isinstance(det.data, dict):
            messages = list(det.data.get("messages") or [])
            if running_msg_id is not None:
                run_msg = next((m for m in messages if int(m["id"]) == int(running_msg_id)), None)
                if run_msg is not None:
                    if str(run_msg.get("status") or "") == "RUNNING":
                        still_running = True
                    else:
                        running_msg_id = None
                        if str(run_msg.get("status") or "") == "ERROR":
                            feedback = error_state(
                                title="Truy vấn chưa thành công",
                                message=str(run_msg.get("error_message") or run_msg.get("content") or "Lỗi xử lý AI."),
                            )
                else:
                    running_msg_id = None

            asst_msgs = [m for m in messages if m.get("role") == "ASSISTANT"]
            if active_msg_id is not None:
                active_msg = next((m for m in asst_msgs if int(m["id"]) == int(active_msg_id)), None)
            if active_msg is None and asst_msgs:
                active_msg = asst_msgs[-1]
                active_msg_id = int(active_msg["id"])

    if not still_running:
        live_user_msg = None

    new_state = {
        "session_id": final_sess_id,
        "active_msg_id": active_msg_id,
        "running_msg_id": running_msg_id,
        "preferred_view": preferred_view,
        "table_pages": table_pages,
        "live_user_msg": live_user_msg,
    }

    can_retest = not (active_msg and active_msg.get("intent") and not still_running)
    cur_samples = _sample_questions_for_model(ctx, model_val)[0] if not messages else None
    return (
        new_state,
        not still_running,
        no_update,
        no_update,
        _render_sidebar_sessions(sessions, final_sess_id),
        _render_top_toolbar(active_msg, preferred_view=preferred_view),
        _render_chat_messages(
            messages,
            active_msg_id,
            user_name=ctx.full_name or ctx.username,
            username=ctx.username,
            sample_questions=cur_samples,
        ),
        None,
        _render_sql_panel(active_msg),
        can_retest,
        still_running,
        feedback,
        clear_q,
    )
