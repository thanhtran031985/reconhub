"""Render 5 loại visual semantic (Table / Matrix / KPI / Bar / Line) — Bước 4 task 109.

Nhận visual (dict đã lưu) + kết quả preview từ service `preview_studio_visual`
và dựng component hiển thị, kèm 4 trạng thái: Loading / Empty / Error+Retry /
Data, banner khi kết quả bị cắt ngắn (truncated) và cảnh báo từ planner.

Màu biểu đồ lấy từ token Fluent (sáng `#0F6CBD`, tối `#479EF5`); chế độ tối
được truyền qua tham số `dark_mode` do designer đồng bộ từ
`data-mantine-color-scheme` (xem `studio_drag_drop.js`).
"""

from __future__ import annotations

from typing import Any

import dash_ag_grid as dag
import dash_mantine_components as dmc
from dash import dcc, html

from app.ui.components.alert_box import alert_box
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.grid_defaults import GRID_DEFAULTS
from app.ui.components.kpi_card import kpi_card
from app.ui.components.report_widgets import _format_cell

HEIGHT_PX: dict[str, int] = {"S": 220, "M": 320, "L": 420}

_CHART_LIGHT = {
    "marker": "#0F6CBD",
    "marker_alt": "#62ABF5",
    "font": "#242424",
    "grid": "#E0E0E0",
    "paper": "#FFFFFF",
}
_CHART_DARK = {
    "marker": "#479EF5",
    "marker_alt": "#8EC9F8",
    "font": "#E5E5E5",
    "grid": "#3A3A3A",
    "paper": "#1A1B1E",
}
_CHART_SERIES = ("#0F6CBD", "#8764B8", "#038387", "#BC4B09", "#498205", "#C50F1F")
_CHART_SERIES_DARK = ("#479EF5", "#B29DE0", "#4CC2C7", "#F7A46B", "#8ED1A0", "#F1707B")


def _fmt_value(val: Any, *, format_mask: str | None = None, data_type: str | None = None) -> str:
    """Định dạng giá trị KPI theo format_mask (nếu có) hoặc mặc định dấu ','."""
    if val is None or val == "":
        return "—"
    if format_mask:
        return _format_cell(val, {"data_type": str(data_type or "NUMBER").upper(), "format_mask": format_mask})
    try:
        num = float(val)
        if num == 0:
            return "0"
        if num.is_integer():
            return f"{int(num):,}"
        return f"{num:,.2f}".rstrip("0").rstrip(".")
    except (ValueError, TypeError):
        return str(val)


def _visual_value_mask(visual: dict[str, Any], columns: list[dict[str, Any]]) -> str | None:
    if columns and columns[-1].get("format_mask"):
        return str(columns[-1]["format_mask"])
    for f in visual.get("fields") or []:
        if str(f.get("well_role") or "") in ("VALUE", "VALUES", "Y") and f.get("format_mask"):
            return str(f["format_mask"])
    return None


def _attach_formatter(col_def: dict[str, Any], format_mask: str | None, data_type: str) -> dict[str, Any]:
    """Gắn valueFormatter JS theo context khi cột có format_mask."""
    if format_mask:
        col_def["valueFormatter"] = {"function": "reconSemanticFormat(params)"}
        col_def["context"] = {"formatMask": str(format_mask), "dataType": str(data_type or "STRING").upper()}
    return col_def


def _height_px(visual: dict[str, Any]) -> int:
    return HEIGHT_PX.get(str(visual.get("height_size") or "M").upper(), 320)


def _truncated_banner(preview: dict[str, Any] | None, *, matrix: bool = False) -> Any:
    if not preview or not preview.get("truncated"):
        return None
    if matrix:
        pivot = preview.get("pivot") or {}
        shown_rows = len(list(pivot.get("row_headers") or []))
        shown_cols = len(list(pivot.get("col_headers") or []))
        total_rows = int(pivot.get("total_row_headers") or shown_rows)
        total_cols = int(pivot.get("total_col_headers") or shown_cols)
        max_rows = int(pivot.get("display_max_rows") or 50)
        max_cols = int(pivot.get("display_max_cols") or 20)
        message = (
            f"Ma trận vượt giới hạn hiển thị ({max_rows} hàng × {max_cols} cột): "
            f"chỉ hiển thị {shown_rows:,}/{total_rows:,} hàng và {shown_cols:,}/{total_cols:,} cột "
            f"(đã cắt {max(0, total_rows - shown_rows):,} hàng, {max(0, total_cols - shown_cols):,} cột). "
            "Thu hẹp bộ lọc hoặc dùng dạng Bảng để xem đủ dữ liệu."
        )
    else:
        message = (
            f"Kết quả đã bị cắt ngắn, chỉ hiển thị {int(preview.get('row_count') or 0)} dòng đầu. "
            "Thu hẹp bộ lọc để xem đủ dữ liệu."
        )
    return alert_box(title="Kết quả đã bị cắt ngắn", message=message, tone="warn")


def _warning_banner(preview: dict[str, Any] | None) -> Any:
    msg = (preview or {}).get("warning_message")
    if not msg:
        return None
    return alert_box(title="Lưu ý", message=str(msg), tone="info")


def _columns_of(preview: dict[str, Any]) -> list[dict[str, Any]]:
    return list(preview.get("columns") or [])


def _table_grid(
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    height: int,
    *,
    visual: dict[str, Any] | None = None,
) -> dag.AgGrid:
    has_mask = False
    col_defs: list[dict[str, Any]] = []
    # Fallback lấy format_mask theo thứ tự cột nếu caller chưa enrich columns.
    vis_fields = list((visual or {}).get("fields") or [])
    for idx, c in enumerate(columns):
        dtype = str(c.get("data_type") or "").upper()
        mask = c.get("format_mask")
        if mask is None and idx < len(vis_fields):
            mask = vis_fields[idx].get("format_mask")
        cdef: dict[str, Any] = {
            "field": str(c.get("name")),
            "headerName": str(c.get("label") or c.get("name")),
            "filter": "agNumberColumnFilter" if dtype == "NUMBER" else "agTextColumnFilter",
        }
        align = str(c.get("alignment") or "").strip().lower()
        if not align and idx < len(vis_fields):
            align = str(vis_fields[idx].get("alignment") or "").strip().lower()
        if not align:
            align = "right" if dtype == "NUMBER" else ("center" if dtype in ("DATE", "DATETIME") else "left")
        if align in ("left", "center", "right"):
            cdef["cellStyle"] = {"textAlign": align}
        if mask:
            has_mask = True
            _attach_formatter(cdef, str(mask), dtype)
        col_defs.append(cdef)
    grid_kwargs: dict[str, Any] = {}
    if has_mask:
        grid_kwargs["dangerously_allow_code"] = True
    return dag.AgGrid(
        columnDefs=col_defs,
        rowData=rows,
        dashGridOptions=GRID_DEFAULTS,
        className="ag-theme-quartz-auto-dark",
        style={"height": height},
        **grid_kwargs,
    )


def _render_table(visual: dict[str, Any], preview: dict[str, Any]) -> Any:
    rows = list(preview.get("rows") or [])
    return dmc.Stack(
        [
            _truncated_banner(preview),
            _warning_banner(preview),
            _table_grid(_columns_of(preview), rows, _height_px(visual), visual=visual),
        ],
        gap="xs",
    )


def _render_matrix(visual: dict[str, Any], preview: dict[str, Any]) -> Any:
    pivot = preview.get("pivot") or {}
    row_headers = list(pivot.get("row_headers") or [])
    col_headers = list(pivot.get("col_headers") or [])
    cells = list(pivot.get("cells") or [])
    cols = _columns_of(preview)
    row_label = str(pivot.get("row_label") or (cols[0].get("label") if cols else "") or "")
    # Mẫu Matrix Report Studio/Viewer: số căn phải, dấu phân cách nghìn,
    # hàng filter dưới header và nhãn đếm dòng × cột.
    val_mask = _visual_value_mask(visual, cols) or "#,##0.##"
    col_defs: list[dict[str, Any]] = [
        {
            "field": "__row_key",
            "headerName": row_label,
            "filter": "agTextColumnFilter",
            "floatingFilter": True,
            "cellStyle": {"textAlign": "left"},
            "headerStyle": {"textAlign": "center"},
        }
    ]
    for h in col_headers:
        cdef: dict[str, Any] = {
            "field": str(h),
            "headerName": str(h),
            "filter": "agNumberColumnFilter",
            "floatingFilter": True,
            "cellStyle": {"textAlign": "right"},
            "headerStyle": {"textAlign": "center"},
        }
        _attach_formatter(cdef, val_mask, "NUMBER")
        col_defs.append(cdef)
    rows = [
        {"__row_key": rh, **{str(ch): (cells[i][j] if j < len(cells[i]) else None) for j, ch in enumerate(col_headers)}}
        for i, rh in enumerate(row_headers)
    ]
    grid_options = {
        **GRID_DEFAULTS,
        "suppressFieldDotNotation": True,
        "defaultColDef": {**dict(GRID_DEFAULTS.get("defaultColDef") or {}), "floatingFilter": True},
    }
    orientation = str(pivot.get("orientation") or "").strip()
    caption_left = orientation or (f"Hàng: {row_label}" if row_label else "Bảng xoay chiều (Matrix)")
    return dmc.Stack(
        [
            _truncated_banner(preview, matrix=True),
            _warning_banner(preview),
            dmc.Group(
                [
                    dmc.Text(caption_left, size="xs", c="dimmed"),
                    dmc.Text(f"{len(row_headers):,} dòng × {len(col_headers):,} cột", size="xs", c="dimmed"),
                ],
                justify="space-between",
                align="center",
                gap="xs",
            ),
            dag.AgGrid(
                columnDefs=col_defs,
                rowData=rows,
                dashGridOptions=grid_options,
                className="ag-theme-quartz-auto-dark",
                style={"height": _height_px(visual)},
                dangerously_allow_code=True,
            ),
        ],
        gap="xs",
    )


def _render_kpi(visual: dict[str, Any], preview: dict[str, Any]) -> Any:
    rows = list(preview.get("rows") or [])
    columns = _columns_of(preview)
    value_col = str(columns[-1].get("name")) if columns else ""
    label = str(columns[-1].get("label") or value_col) if columns else ""
    dtype = str(columns[-1].get("data_type") or "NUMBER") if columns else "NUMBER"
    mask = _visual_value_mask(visual, columns)
    value = rows[0].get(value_col) if rows and value_col else None
    meta = f"{label} · {int(preview.get('row_count') or 0)} dòng" if label else None
    return dmc.Stack(
        [
            _truncated_banner(preview),
            _warning_banner(preview),
            kpi_card(
                label=str(visual.get("title") or visual.get("code") or "KPI"),
                value=_fmt_value(value, format_mask=mask, data_type=dtype),
                meta=meta,
                icon="lucide:gauge",
            ),
        ],
        gap="xs",
    )


def _chart_roles(
    visual: dict[str, Any], columns: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any] | None, list[dict[str, Any]]]:
    """Xác định cột X, SERIES (nếu có) và các cột Y measure cho Bar/Line."""
    if any(c.get("well_role") for c in columns):
        x_col = next((c for c in columns if str(c.get("well_role")) == "X"), columns[0])
        series_col = next((c for c in columns if str(c.get("well_role")) == "SERIES"), None)
        y_cols = [c for c in columns if str(c.get("well_role")) in ("Y", "VALUES", "VALUE")]
        if not y_cols:
            y_cols = [c for c in columns if c is not x_col and c is not series_col]
        return x_col, series_col, y_cols
    fields = list(visual.get("fields") or [])
    has_series = any(str(f.get("well_role") or "") == "SERIES" for f in fields)
    if has_series and len(columns) >= 3:
        x_count = max(1, sum(1 for f in fields if str(f.get("well_role") or "") == "X"))
        if x_count < len(columns) - 1:
            return columns[0], columns[x_count], columns[x_count + 1 :]
    return columns[0], None, columns[1:]


def _build_trace(
    kind: str,
    x_vals: list[Any],
    y_vals: list[Any],
    name: str,
    color: str,
    *,
    orientation: str = "v",
    area_stacked: bool = False,
) -> dict[str, Any]:
    if kind == "BAR":
        if orientation == "h":
            return {
                "type": "bar",
                "x": y_vals,
                "y": x_vals,
                "orientation": "h",
                "name": name,
                "marker": {"color": color},
            }
        return {"type": "bar", "x": x_vals, "y": y_vals, "name": name, "marker": {"color": color}}
    if kind == "AREA":
        trace: dict[str, Any] = {
            "type": "scatter",
            "mode": "lines",
            "x": x_vals,
            "y": y_vals,
            "name": name,
            "fill": "tozeroy",
            "line": {"color": color},
        }
        if area_stacked:
            trace["stackgroup"] = "one"
        return trace
    return {
        "type": "scatter",
        "mode": "lines+markers",
        "x": x_vals,
        "y": y_vals,
        "name": name,
        "line": {"color": color},
        "marker": {"color": color},
    }


def _wrap_chart_node(
    preview: dict[str, Any],
    figure: dict[str, Any],
    height: int,
    *,
    x_count: int = 0,
    wide_scroll: bool = False,
) -> Any:
    use_hscroll = bool(wide_scroll and x_count > 16)
    graph_style: dict[str, Any] = {"height": height}
    if use_hscroll:
        graph_style["minWidth"] = f"{max(900, x_count * 56)}px"
    graph_node: Any = dcc.Graph(
        figure=figure,
        config={"displayModeBar": False, "responsive": True},
        style=graph_style,
    )
    if use_hscroll:
        graph_node = html.Div(
            graph_node,
            style={"width": "100%", "overflowX": "auto", "overflowY": "hidden"},
        )
    return dmc.Stack(
        [
            _truncated_banner(preview),
            _warning_banner(preview),
            graph_node,
        ],
        gap="xs",
    )


def _render_pie(
    visual: dict[str, Any],
    preview: dict[str, Any],
    *,
    donut: bool,
    dark_mode: bool,
) -> Any:
    rows = list(preview.get("rows") or [])
    columns = _columns_of(preview)
    if not columns:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Visual chưa trả về cột nào với bộ lọc hiện tại.",
        )
    palette = _CHART_DARK if dark_mode else _CHART_LIGHT
    series_colors = _CHART_SERIES_DARK if dark_mode else _CHART_SERIES
    height = _height_px(visual)
    cfg = dict(visual.get("config") or {})

    x_cols = [c for c in columns if str(c.get("well_role") or "") == "X"] or [columns[0]]
    y_col = next(
        (c for c in columns if str(c.get("well_role") or "") in ("Y", "VALUES", "VALUE")),
        columns[-1] if len(columns) > 1 else columns[0],
    )
    y_name = str(y_col.get("name"))
    labels = [
        " · ".join(str(r.get(str(xc.get("name"))) if r.get(str(xc.get("name"))) is not None else "—") for xc in x_cols)
        for r in rows
    ]
    values = [r.get(y_name) for r in rows]
    show_percent = bool(cfg.get("show_percent", True))
    trace: dict[str, Any] = {
        "type": "pie",
        "labels": labels,
        "values": values,
        "hole": 0.55 if donut else 0,
        "textinfo": "label+percent" if show_percent else "label",
        "marker": {"colors": list(series_colors)},
    }
    layout_cfg: dict[str, Any] = {
        "height": height,
        "margin": {"l": 16, "r": 16, "t": 16, "b": 36},
        "paper_bgcolor": palette["paper"],
        "font": {"color": palette["font"], "size": 12},
        "showlegend": True,
        "legend": {"orientation": "h", "y": -0.12},
    }
    return _wrap_chart_node(preview, {"data": [trace], "layout": layout_cfg}, height)


def _render_treemap(
    visual: dict[str, Any],
    preview: dict[str, Any],
    *,
    dark_mode: bool,
) -> Any:
    rows = list(preview.get("rows") or [])
    columns = _columns_of(preview)
    if not columns:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Visual chưa trả về cột nào với bộ lọc hiện tại.",
        )
    palette = _CHART_DARK if dark_mode else _CHART_LIGHT
    series_colors = _CHART_SERIES_DARK if dark_mode else _CHART_SERIES
    height = _height_px(visual)

    x_cols = [c for c in columns if str(c.get("well_role") or "") == "X"]
    if not x_cols:
        x_cols = columns[:-1] or [columns[0]]
    y_col = next(
        (c for c in columns if str(c.get("well_role") or "") in ("Y", "VALUES", "VALUE")),
        columns[-1],
    )
    y_name = str(y_col.get("name"))

    ids: list[str] = []
    labels: list[str] = []
    parents: list[str] = []
    values: list[float] = []

    if len(x_cols) >= 2:
        p_name = str(x_cols[0].get("name"))
        c_name = str(x_cols[1].get("name"))
        parent_totals: dict[str, float] = {}
        child_totals: dict[tuple[str, str], float] = {}
        for r in rows:
            p_val = str(r.get(p_name) if r.get(p_name) is not None else "—")
            c_val = str(r.get(c_name) if r.get(c_name) is not None else "—")
            try:
                num = float(r.get(y_name) or 0)
            except (TypeError, ValueError):
                num = 0.0
            parent_totals[p_val] = parent_totals.get(p_val, 0.0) + num
            child_totals[(p_val, c_val)] = child_totals.get((p_val, c_val), 0.0) + num
        for p_val, total in parent_totals.items():
            ids.append(f"p::{p_val}")
            labels.append(p_val)
            parents.append("")
            values.append(total)
        for (p_val, c_val), val in child_totals.items():
            ids.append(f"c::{p_val}::{c_val}")
            labels.append(c_val)
            parents.append(f"p::{p_val}")
            values.append(val)
    else:
        x_name = str(x_cols[0].get("name"))
        for idx, r in enumerate(rows):
            lbl = str(r.get(x_name) if r.get(x_name) is not None else "—")
            try:
                num = float(r.get(y_name) or 0)
            except (TypeError, ValueError):
                num = 0.0
            ids.append(f"n::{idx}::{lbl}")
            labels.append(lbl)
            parents.append("")
            values.append(num)

    trace: dict[str, Any] = {
        "type": "treemap",
        "ids": ids,
        "labels": labels,
        "parents": parents,
        "values": values,
        "branchvalues": "total",
        "textinfo": "label+value+percent parent",
        "marker": {"colors": list(series_colors)},
    }
    layout_cfg: dict[str, Any] = {
        "height": height,
        "margin": {"l": 8, "r": 8, "t": 12, "b": 8},
        "paper_bgcolor": palette["paper"],
        "font": {"color": palette["font"], "size": 12},
    }
    return _wrap_chart_node(preview, {"data": [trace], "layout": layout_cfg}, height)


def _render_combo(
    visual: dict[str, Any],
    preview: dict[str, Any],
    *,
    dark_mode: bool,
    wide_scroll: bool = False,
) -> Any:
    rows = list(preview.get("rows") or [])
    columns = _columns_of(preview)
    if not columns:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Visual chưa trả về cột nào với bộ lọc hiện tại.",
        )
    palette = _CHART_DARK if dark_mode else _CHART_LIGHT
    series_colors = _CHART_SERIES_DARK if dark_mode else _CHART_SERIES
    height = _height_px(visual)

    x_col = next((c for c in columns if str(c.get("well_role") or "") == "X"), columns[0])
    y_cols = [c for c in columns if str(c.get("well_role") or "") == "Y"]
    y2_cols = [c for c in columns if str(c.get("well_role") or "") == "Y2"]
    if not y_cols and len(columns) >= 2:
        y_cols = [columns[1]]
    if not y2_cols and len(columns) >= 3:
        y2_cols = columns[2:]

    x_name = str(x_col.get("name"))
    x_vals = [r.get(x_name) for r in rows]
    traces: list[dict[str, Any]] = []
    t_idx = 0
    for col in y_cols:
        cname = str(col.get("name"))
        color = series_colors[t_idx % len(series_colors)]
        traces.append(_build_trace("BAR", x_vals, [r.get(cname) for r in rows], str(col.get("label") or cname), color))
        t_idx += 1
    for col in y2_cols:
        cname = str(col.get("name"))
        color = series_colors[t_idx % len(series_colors)]
        trace = _build_trace("LINE", x_vals, [r.get(cname) for r in rows], str(col.get("label") or cname), color)
        trace["yaxis"] = "y2"
        traces.append(trace)
        t_idx += 1

    y1_title = str(y_cols[0].get("label") or y_cols[0].get("name")) if y_cols else ""
    y2_title = str(y2_cols[0].get("label") or y2_cols[0].get("name")) if y2_cols else ""
    layout_cfg: dict[str, Any] = {
        "height": height,
        "margin": {"l": 52, "r": 52, "t": 16, "b": 48},
        "paper_bgcolor": palette["paper"],
        "plot_bgcolor": palette["paper"],
        "font": {"color": palette["font"], "size": 12},
        "xaxis": {"gridcolor": palette["grid"], "title": str(x_col.get("label") or x_name)},
        "yaxis": {"gridcolor": palette["grid"], "title": y1_title},
        "yaxis2": {"overlaying": "y", "side": "right", "showgrid": False, "title": y2_title},
        "barmode": "group",
        "showlegend": True,
        "legend": {"orientation": "h", "y": -0.18},
    }
    return _wrap_chart_node(preview, {"data": traces, "layout": layout_cfg}, height, x_count=len(x_vals), wide_scroll=wide_scroll)


def _render_chart(
    visual: dict[str, Any],
    preview: dict[str, Any],
    *,
    kind: str,
    dark_mode: bool,
    wide_scroll: bool = False,
) -> Any:
    rows = list(preview.get("rows") or [])
    columns = _columns_of(preview)
    palette = _CHART_DARK if dark_mode else _CHART_LIGHT
    series_colors = _CHART_SERIES_DARK if dark_mode else _CHART_SERIES
    height = _height_px(visual)
    cfg = dict(visual.get("config") or {})
    orientation = "h" if (kind == "BAR" and str(cfg.get("orientation") or "v").lower() == "h") else "v"
    bar_mode = "stack" if (kind == "BAR" and str(cfg.get("bar_mode") or "group").lower() == "stack") else "group"
    area_stacked = bool(kind == "AREA" and cfg.get("stacked"))
    if not columns:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Visual chưa trả về cột nào với bộ lọc hiện tại.",
        )
    x_col, series_col, y_cols = _chart_roles(visual, columns)
    x_name = str(x_col.get("name"))
    traces: list[dict[str, Any]] = []
    if series_col is not None and y_cols:
        s_name = str(series_col.get("name"))
        x_vals = list(dict.fromkeys(r.get(x_name) for r in rows))
        s_vals = list(dict.fromkeys(r.get(s_name) if r.get(s_name) is not None else "—" for r in rows))
        t_idx = 0
        for y_col in y_cols:
            y_name = str(y_col.get("name"))
            y_label = str(y_col.get("label") or y_name)
            lookup: dict[tuple[Any, Any], Any] = {}
            for r in rows:
                s_key = r.get(s_name) if r.get(s_name) is not None else "—"
                lookup[(r.get(x_name), s_key)] = r.get(y_name)
            for sv in s_vals:
                trace_label = str(sv) if len(y_cols) == 1 else f"{sv} · {y_label}"
                color = series_colors[t_idx % len(series_colors)]
                traces.append(
                    _build_trace(
                        kind,
                        x_vals,
                        [lookup.get((xv, sv)) for xv in x_vals],
                        trace_label,
                        color,
                        orientation=orientation,
                        area_stacked=area_stacked,
                    )
                )
                t_idx += 1
    else:
        x_vals = [r.get(x_name) for r in rows]
        for idx, col in enumerate(y_cols):
            name = str(col.get("name"))
            color = series_colors[idx % len(series_colors)]
            traces.append(
                _build_trace(
                    kind,
                    x_vals,
                    [r.get(name) for r in rows],
                    str(col.get("label") or name),
                    color,
                    orientation=orientation,
                    area_stacked=area_stacked,
                )
            )
    x_title = str(x_col.get("label") or x_name)
    layout_cfg: dict[str, Any] = {
        "height": height,
        "margin": {"l": 72 if orientation == "h" else 48, "r": 16, "t": 16, "b": 48},
        "paper_bgcolor": palette["paper"],
        "plot_bgcolor": palette["paper"],
        "font": {"color": palette["font"], "size": 12},
        "xaxis": {"gridcolor": palette["grid"], **({"title": x_title} if orientation == "v" else {})},
        "yaxis": {"gridcolor": palette["grid"], **({"title": x_title} if orientation == "h" else {})},
        "showlegend": len(traces) > 1 or series_col is not None,
        "legend": {"orientation": "h", "y": -0.18},
    }
    if kind == "BAR" and (len(traces) > 1 or bar_mode == "stack"):
        layout_cfg["barmode"] = bar_mode
    return _wrap_chart_node(
        preview,
        {"data": traces, "layout": layout_cfg},
        height,
        x_count=len(x_vals),
        wide_scroll=wide_scroll and orientation == "v",
    )


def _render_schema(
    visual: dict[str, Any],
    preview: dict[str, Any] | None,
    *,
    height: int,
    dark_mode: bool = False,
) -> Any:
    """Dựng khung bố cục tức thì theo các cột đã chọn (chưa truy vấn dữ liệu)."""
    cols = _columns_of(preview or {})
    if not cols:
        return empty_state(
            title="Chưa chọn cột hoặc chỉ số",
            description="Quay lại thiết kế để gắn trường vào visual này.",
        )
    vtype = str(visual.get("visual_type") or "TABLE").upper()
    if vtype in ("TABLE", "MATRIX"):
        return dmc.Stack(
            [
                dmc.Text(
                    "Xem trước cấu trúc cột đã chọn (chưa nạp dữ liệu — bấm Nạp dữ liệu thử để xem số liệu).",
                    size="xs",
                    c="dimmed",
                ),
                _table_grid(cols, [], min(height, 220), visual=visual),
            ],
            gap=4,
        )
    if vtype == "KPI":
        last = cols[-1]
        meas_label = str(last.get("label") or last.get("name") or "")
        return kpi_card(
            label=str(visual.get("title") or visual.get("code") or "KPI"),
            value="—",
            meta=f"{meas_label} · Chưa nạp dữ liệu",
            icon="lucide:gauge",
        )
    if vtype in ("BAR", "LINE", "AREA", "PIE", "DONUT", "TREEMAP", "COMBO"):
        empty_preview = {"columns": cols, "rows": []}
        if vtype in ("PIE", "DONUT"):
            chart = _render_pie(visual, empty_preview, donut=(vtype == "DONUT"), dark_mode=dark_mode)
        elif vtype == "TREEMAP":
            chart = _render_treemap(visual, empty_preview, dark_mode=dark_mode)
        elif vtype == "COMBO":
            chart = _render_combo(visual, empty_preview, dark_mode=dark_mode)
        else:
            chart = _render_chart(visual, empty_preview, kind=vtype, dark_mode=dark_mode)
        return dmc.Stack(
            [
                dmc.Text(
                    "Khung biểu đồ theo các trường đã chọn — bấm Nạp dữ liệu thử để tải số liệu.",
                    size="xs",
                    c="dimmed",
                ),
                chart,
            ],
            gap=4,
        )
    return _table_grid(cols, [], min(height, 220), visual=visual)


def render_semantic_visual(
    visual: dict[str, Any],
    preview: dict[str, Any] | None,
    *,
    state: str = "data",
    error_message: str | None = None,
    dark_mode: bool = False,
    show_truncation_banner: bool = True,
    wide_scroll: bool = False,
) -> Any:
    """Render một visual semantic theo loại + trạng thái.

    state: "loading" | "schema" | "empty" | "error" | "data". Khi state="data"
    nhưng preview không có dòng thì hiển thị trạng thái trống.
    """
    vtype = str(visual.get("visual_type") or "TABLE").upper()
    code = str(visual.get("code") or "")
    height = _height_px(visual)
    if state == "loading":
        return dmc.Skeleton(height=height, radius="sm")
    if state == "schema":
        return _render_schema(visual, preview, height=height, dark_mode=dark_mode)
    if state == "error":
        return error_state(
            title="Không xem trước được visual",
            message=error_message or "Vui lòng thử lại.",
            action=dmc.Button(
                "Thử lại",
                id={"type": "rs-visual-retry", "code": code},
                size="xs",
                variant="outline",
            ),
        )
    if state == "empty" or preview is None:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Visual chưa trả về dòng nào với bộ lọc hiện tại.",
        )
    render_preview = (
        {**preview, "truncated": False}
        if not show_truncation_banner and preview.get("truncated")
        else preview
    )
    rows = list(render_preview.get("rows") or [])
    if vtype == "MATRIX":
        pivot = render_preview.get("pivot") or {}
        if not rows and not (pivot.get("row_headers") or []):
            return empty_state(
                title="Chưa có dữ liệu",
                description="Visual chưa trả về dòng nào với bộ lọc hiện tại.",
            )
        return _render_matrix(visual, render_preview)
    if not rows:
        return empty_state(
            title="Chưa có dữ liệu",
            description="Visual chưa trả về dòng nào với bộ lọc hiện tại.",
        )
    if vtype == "KPI":
        return _render_kpi(visual, render_preview)
    if vtype in ("PIE", "DONUT"):
        return _render_pie(visual, render_preview, donut=(vtype == "DONUT"), dark_mode=dark_mode)
    if vtype == "TREEMAP":
        return _render_treemap(visual, render_preview, dark_mode=dark_mode)
    if vtype == "COMBO":
        return _render_combo(visual, render_preview, dark_mode=dark_mode, wide_scroll=wide_scroll)
    if vtype in ("BAR", "LINE", "AREA"):
        return _render_chart(visual, render_preview, kind=vtype, dark_mode=dark_mode, wide_scroll=wide_scroll)
    return _render_table(visual, render_preview)
