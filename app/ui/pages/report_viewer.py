"""Trang Xem báo cáo — task 27 bước 2, prototype Screen16 v-report.

Template dạng tab, form tham số động (grid 12 cột), bảng kết quả
server-side, export background.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlparse

import dash
import dash_mantine_components as dmc
from dash import Input, Output, State, callback, clientside_callback, dcc, html
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify

from app.core.session import get_current_ctx
from app.services.perm import is_admin, page_gate
from app.services.report import get_report
from app.services.report_column import get_result_layout
from app.services.report_export import download_export, get_export, request_export
from app.services.report_param import preview_layout
from app.services.report_run import (
    create_report_run,
    execute_report_run,
    get_report_page,
    get_report_run,
    get_run_sql,
)
from app.services.report_studio import effective_column_alignment, list_version_visuals, pivot_visual_rows
from app.services.report_template import get_version, list_templates
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_subtle
from app.ui.components.empty_state import empty_state
from app.ui.components.notification import notify_error
from app.ui.components.page_header import page_header
from app.ui.components.report_widgets import (
    _format_cell,
    _lov_options,
    render_param_control,
    render_param_form,
    render_result_grid,
    render_result_table,
    values_from_param_inputs,
)
from app.ui.components.saved_view_toolbar import saved_view_toolbar
from app.ui.components.semantic_visuals import render_semantic_visual

__all__ = [
    "_format_cell",
    "_lov_options",
    "render_param_control",
    "render_param_form",
    "render_result_grid",
    "render_result_table",
]

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path_template="/reports/<report_id>",
        path="/reports/1",
        title="Xem báo cáo – ReconHub",
    )
except Exception:
    pass

MENU_CODE = "report_center"
PAGE_SIZE_OPTIONS = [
    # Cỡ trang dùng value chuỗi (Select cũ và SegmentedControl đều chỉ
    # nhận chuỗi; số gây lỗi Mantine ở trình duyệt).
    {"label": "50 dòng/trang", "value": "50"},
    {"label": "100 dòng/trang", "value": "100"},
    {"label": "200 dòng/trang", "value": "200"},
]


# ─── Hàm thuần (test được) ──────────────────────────────────────────────────

_CHART_VISUAL_TYPES = ("BAR", "LINE", "PIE", "DONUT", "TREEMAP", "AREA", "COMBO")
_TABULAR_VISUAL_TYPES = ("TABLE", "MATRIX", "KPI")


def _list_visuals_safe(ctx: Any, version_detail: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(version_detail, dict):
        return []
    if str(version_detail.get("source_type") or "") != "SEMANTIC_MODEL":
        return []
    vid = version_detail.get("id")
    if not vid or ctx is None:
        return []
    res = list_version_visuals(ctx, int(vid))
    if not res.ok or not isinstance(res.data, list):
        return []
    return list(res.data)


def _visual_type_of(item: dict[str, Any]) -> str:
    return str(item.get("visual_type") or "TABLE").upper()


def _split_primary_and_secondary(
    items: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Chọn visual chính hiển thị ở tab Kết quả (ưu tiên TABLE đầu tiên, không có thì lấy visual đầu tiên)
    và trả về danh sách các visual phụ mở qua nút Modal."""
    if not items:
        return None, []
    primary = next((it for it in items if _visual_type_of(it) == "TABLE"), items[0])
    secondary = [it for it in items if it is not primary]
    return primary, secondary


def _secondary_counts(ctx: Any, version_detail: dict[str, Any] | None) -> dict[str, int]:
    """Đếm số visual phụ theo nhóm (Biểu đồ / Bảng xoay chiều / KPI)."""
    visuals = _list_visuals_safe(ctx, version_detail)
    _primary, secondary = _split_primary_and_secondary(visuals)
    return {
        "chart": sum(1 for v in secondary if _visual_type_of(v) in _CHART_VISUAL_TYPES),
        "matrix": sum(1 for v in secondary if _visual_type_of(v) == "MATRIX"),
        "kpi": sum(1 for v in secondary if _visual_type_of(v) == "KPI"),
    }


def _has_table_visual(ctx: Any, version_detail: dict[str, Any] | None) -> bool:
    """True nếu là báo cáo cổ điển hoặc version SEMANTIC_MODEL có ít nhất 1 visual TABLE."""
    if not isinstance(version_detail, dict):
        return True
    if str(version_detail.get("source_type") or "") != "SEMANTIC_MODEL":
        return True
    return any(_visual_type_of(v) == "TABLE" for v in _list_visuals_safe(ctx, version_detail))


def _has_tabular_export(ctx: Any, version_detail: dict[str, Any] | None) -> bool:
    """True cho mọi báo cáo có ít nhất 1 visual/template (tất cả báo cáo đều có Xuất Excel)."""
    if not isinstance(version_detail, dict):
        return True
    if str(version_detail.get("source_type") or "") != "SEMANTIC_MODEL":
        return True
    return len(_list_visuals_safe(ctx, version_detail)) > 0


def _count_chart_visuals(ctx: Any, version_detail: dict[str, Any] | None) -> int:
    """Đếm số visual biểu đồ phụ (BAR/LINE) của version SEMANTIC_MODEL."""
    return _secondary_counts(ctx, version_detail)["chart"]


def _primary_semantic_tabular_run(run_store: dict[str, Any] | None) -> dict[str, Any] | None:
    """Chọn visual chính để xuất Excel khi bấm nút Xuất Excel chung."""
    runs: list[Any] = list((run_store or {}).get("runs") or [])
    for target_type in _TABULAR_VISUAL_TYPES:
        for entry in runs:
            if isinstance(entry, dict) and str(entry.get("visual_type") or "").upper() == target_type:
                return dict(entry)
    return dict(runs[0]) if runs and isinstance(runs[0], dict) else None


def _semantic_has_table(run_store: dict[str, Any] | None) -> bool:
    return any(
        str(r.get("visual_type") or "").upper() == "TABLE" and r.get("run_id")
        for r in ((run_store or {}).get("runs") or [])
    )


def _semantic_table_total(run_store: dict[str, Any] | None) -> int:
    return max(
        (
            int(r.get("total") or 0)
            for r in ((run_store or {}).get("runs") or [])
            if str(r.get("visual_type") or "").upper() == "TABLE" and str(r.get("status") or "") == "DONE"
        ),
        default=0,
    )


def _extract_row_val(row_dict: dict[str, Any], field_name: str) -> Any:
    if field_name in row_dict:
        return row_dict[field_name]
    if field_name.upper() in row_dict:
        return row_dict[field_name.upper()]
    if field_name.lower() in row_dict:
        return row_dict[field_name.lower()]
    return None


def _format_tabulator_cell(value: Any, col: dict[str, Any], *, classic: bool) -> str:
    if classic:
        return _format_cell(value, col)
    if value is None or value == "":
        return ""
    if col.get("format_mask"):
        return _format_cell(value, col)
    dtype = str(col.get("data_type") or "STRING").upper()
    if dtype in ("NUMBER", "INTEGER", "MONEY"):
        try:
            num = float(value)
            if num == 0:
                return "0"
            if num.is_integer():
                return f"{int(num):,}"
            return f"{num:,.2f}".rstrip("0").rstrip(".")
        except (TypeError, ValueError):
            return str(value)
    return str(value)


def render_tabulator_result(
    columns: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    *,
    storage_key: str,
    sorts: list[dict[str, str]] | None = None,
    total_rows: int = 0,
    classic: bool = True,
    container_id: str = "viewer-tabulator-table",
    store_id: str = "viewer-tabulator-ready-data",
    skip_toolbar: bool = False,
    client_sort_only: bool = False,
) -> Any:
    """Dựng bảng Tabulator động cho Xem báo cáo (giống màn hình /batches)."""
    if not rows:
        return empty_state(
            "Không có dòng nào.",
            "Thử đổi tham số hoặc khoảng thời gian rồi chạy lại.",
        )

    def _align(col: dict[str, Any], dtype: str) -> str:
        raw_align = str(col.get("alignment") or "").upper()
        if raw_align in ("CENTER", "GIỮA", "GIUA"):
            return "center"
        if raw_align in ("RIGHT", "PHẢI", "PHAI"):
            return "right"
        if raw_align in ("LEFT", "TRÁI", "TRAI"):
            return "left"
        field_key = str(col.get("field_name") or col.get("name") or "")
        return effective_column_alignment(
            field_key,
            None,
            data_type=dtype,
            format_mask=col.get("format_mask"),
            well_role=col.get("well_role"),
        ).lower()

    col_specs: list[dict[str, Any]] = []
    for c in columns:
        field = str(c.get("field_name") or c.get("name") or "")
        if not field:
            continue
        dtype = str(c.get("data_type") or "STRING").upper()
        col_specs.append(
            {
                "field": field,
                "title": str(c.get("label") or field),
                "data_type": dtype,
                "format_mask": c.get("format_mask"),
                "align": _align(c, dtype),
            }
        )

    formatted_rows = [
        {
            str(c.get("field_name") or c.get("name") or ""): _format_tabulator_cell(
                _extract_row_val(row, str(c.get("field_name") or c.get("name") or "")),
                c,
                classic=classic,
            )
            for c in columns
            if str(c.get("field_name") or c.get("name") or "")
        }
        for row in rows
    ]

    totals_map: dict[str, str] | None = None
    if any(bool(c.get("is_total")) for c in columns):
        totals_map = {}
        is_first = True
        for c in columns:
            field = str(c.get("field_name") or c.get("name") or "")
            if not field:
                continue
            if c.get("is_total") and str(c.get("data_type") or "").upper() in ("NUMBER", "INTEGER", "MONEY"):
                total_val = 0.0
                for row in rows:
                    val = _extract_row_val(row, field)
                    if val is not None:
                        try:
                            total_val += float(val)
                        except (TypeError, ValueError):
                            pass
                totals_map[field] = _format_tabulator_cell(total_val, c, classic=classic)
            else:
                totals_map[field] = "Tổng cộng" if is_first else ""
            is_first = False

    payload = {
        "storage_key": storage_key,
        "columns": col_specs,
        "rows": formatted_rows,
        "totals": totals_map,
        "sorts": list(sorts or []),
        "total_rows": int(total_rows or len(rows)),
        "skip_toolbar": skip_toolbar,
        "client_sort_only": client_sort_only,
    }
    return html.Div(
        [
            html.Div(
                id=container_id,
                className="viewer-tabulator-host",
                style={"flex": 1, "minHeight": 0, "width": "100%"},
            ),
            dcc.Store(id=store_id, data=payload),
        ],
        style={
            "flex": 1,
            "minHeight": 0,
            "display": "flex",
            "flexDirection": "column",
            "overflow": "hidden",
        },
    )


# ─── Layout ────────────────────────────────────────────────────────────────


def layout(report_id: str | int | None = 1, **kwargs: Any) -> Any:
    """Layout chính màn hình Xem báo cáo."""
    ctx = get_current_ctx()
    if ctx is None:
        return html.Div(
            [
                dcc.Location(id="viewer-forbidden-redirect", href="/forbidden"),
                alert_box("Bạn cần đăng nhập để xem báo cáo.", tone="crit"),
            ]
        )
    gate = page_gate(ctx, MENU_CODE)
    if gate:
        return html.Div(
            [
                dcc.Location(id="viewer-forbidden-redirect", href=gate),
                alert_box("Bạn không có quyền xem báo cáo.", tone="crit"),
            ]
        )
    try:
        report_id_int = int(report_id)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return html.Div(alert_box("Báo cáo không hợp lệ.", tone="crit"))
    report_res = get_report(ctx, report_id_int)
    if not report_res.ok or not isinstance(report_res.data, dict):
        return html.Div(alert_box(report_res.message or "Không tìm thấy báo cáo.", tone="crit"))
    report = report_res.data
    tpl_res = list_templates(ctx, report_id_int)
    templates: list[dict[str, Any]] = tpl_res.data if tpl_res.ok and isinstance(tpl_res.data, list) else []
    active_templates = [t for t in templates if t.get("active_version_id")]
    if not active_templates:
        return html.Div(
            [
                dmc.Stack(
                    [
                        dmc.Title(str(report["name"]), order=1),
                        alert_box(
                            "Chưa có template ACTIVE cho báo cáo này.",
                            "Admin cần kích hoạt một version trước khi xem.",
                            tone="warn",
                        ),
                        dcc.Link("← Danh sách báo cáo", href="/reports"),
                    ],
                    gap="md",
                    p="lg",
                )
            ]
        )
    first = active_templates[0]
    version_res = get_version(ctx, int(first["active_version_id"]))
    version_detail: dict[str, Any] = version_res.data if version_res.ok and isinstance(version_res.data, dict) else {}
    preview_res = preview_layout(ctx, int(first["active_version_id"]))
    preview = preview_res.data if preview_res.ok and isinstance(preview_res.data, dict) else {"rows": []}
    # Task 43: ?rerun_from=<run_id> (từ Lịch sử: Chạy lại) — điền sẵn
    # tham số của run gốc vào form (khớp theo mã tham số ở version ACTIVE
    # hiện tại; mã lạ bỏ qua). Không tự chạy, không nạp kết quả cũ.
    rerun_alert: str | None = None
    rerun_from = kwargs.get("rerun_from")
    if rerun_from is not None:
        try:
            rerun_id = int(str(rerun_from))
        except (TypeError, ValueError):
            rerun_id = None
        if rerun_id is None:
            rerun_alert = "Không tải được tham số của run gốc."
        else:
            run_res = get_report_run(ctx, rerun_id)
            if (
                not run_res.ok
                or not isinstance(run_res.data, dict)
                or int(run_res.data.get("report_id", -1)) != report_id_int
            ):
                rerun_alert = "Không tải được tham số của run gốc."
            else:
                saved = dict(run_res.data.get("params") or {})
                for row in preview.get("rows", []):
                    for entry in row.get("params", []):
                        code = str(entry.get("code"))
                        if code in saved:
                            entry["value"] = saved[code]
    options_by_code: dict[str, list[dict[str, str]]] = {}
    for row in preview.get("rows", []):
        for entry in row.get("params", []):
            if entry.get("control_type") in ("SELECT", "MULTI_SELECT"):
                options_by_code[str(entry["code"])] = _lov_options(ctx, int(first["active_version_id"]), entry)
    # Task 40: tab SQL thực hiện chỉ ADMIN thấy (chặn ở server lúc dựng
    # layout, không chỉ ẩn bằng CSS).
    show_sql = is_admin(ctx)
    # Task 113 Bước 4: cả báo cáo cổ điển lẫn Studio có bảng/KPI đều dùng
    # chung switch Chạy ngầm + nút Xuất Excel (bỏ CSV). Biểu đồ tách riêng
    # sang Modal mở bằng nút Biểu đồ + badge.
    has_table_controls = _has_table_visual(ctx, version_detail)
    has_tabular_export = _has_tabular_export(ctx, version_detail)
    sec_counts = _secondary_counts(ctx, version_detail)
    result_tabs_list: list[Any] = [dmc.TabsTab("Kết quả", value="result")]
    result_panels: list[Any] = [
        dmc.TabsPanel(
            [
                html.Div(
                    saved_view_toolbar(
                        "viewer",
                        mb="xs",
                        btn_prefix="viewer-tv",
                        select_w=190,
                    ),
                    id="viewer-saved-view-bar",
                    style={"display": "none"},
                ),
                dcc.Loading(
                    id="viewer-loading",
                    type="circle",
                    # style của Loading đi vào lớp phủ spinner; muốn khung
                    # ngoài co giãn theo Paper phải dùng parent_style
                    # (bài học layout /history: nếu không khung cao bằng
                    # nội dung, grid 0px nên không thấy dòng nào).
                    parent_style={"flex": 1, "minHeight": 0, "display": "flex", "flexDirection": "column"},
                    children=html.Div(
                        id="viewer-result-container",
                        style={
                            "flex": 1,
                            "minHeight": 0,
                            "display": "flex",
                            "flexDirection": "column",
                            "overflow": "hidden",
                        },
                        children=empty_state(
                            "Nhập tham số và bấm Xem báo cáo.",
                            "Kết quả hiển thị theo từng trang từ máy chủ.",
                        ),
                    ),
                ),
                html.Div(
                    dmc.Group(
                        [
                            dmc.Pagination(
                                id="viewer-pagination",
                                total=1,
                                value=1,
                                size="xs",
                            ),
                        ],
                        justify="center",
                        mt="xs",
                    ),
                    id="viewer-pagination-wrap",
                    style={} if has_table_controls else {"display": "none"},
                ),
            ],
            value="result",
            style={"flex": 1, "minHeight": 0, "display": "flex", "flexDirection": "column", "overflow": "hidden"},
        )
    ]
    if show_sql:
        result_tabs_list.append(dmc.TabsTab("SQL thực hiện", value="sql", id="viewer-sql-tab"))
        result_panels.append(
            dmc.TabsPanel(
                html.Div(
                    id="viewer-sql-container",
                    children=empty_state(
                        "Chưa chạy báo cáo.",
                        "Bấm Xem báo cáo để xem SQL đã thực hiện.",
                    ),
                    style={"paddingTop": "8px", "overflowY": "auto"},
                ),
                value="sql",
                style={"flex": 1, "minHeight": 0, "overflow": "hidden"},
            )
        )
    result_tabs = dmc.Tabs(
        [dmc.TabsList(result_tabs_list), *result_panels],
        id="viewer-result-tabs",
        value="result",
        style={"flex": 1, "minHeight": 0, "display": "flex", "flexDirection": "column"},
    )
    return dmc.Box(
        [
            dcc.Location(id="viewer-location", refresh=False),
            dcc.Store(id="viewer-report-store", data=report),
            dcc.Store(id="viewer-templates-store", data=templates),
            dcc.Store(id="viewer-version-store", data=version_detail),
            dcc.Store(id="viewer-run-store", data={}),
            dcc.Store(id="viewer-page-store", data=1),
            dcc.Store(id="viewer-sort-store", data=[]),
            dcc.Store(id="viewer-export-store", data={}),
            dcc.Store(id="viewer-dark-mode-store", data=False),
            dcc.Store(id="viewer-tabulator-sort-trigger", data=None),
            html.Div(id="viewer-tabulator-dummy-output", style={"display": "none"}),
            html.Div(id="viewer-modal-tabulator-dummy-output", style={"display": "none"}),
            dcc.Download(id="viewer-download"),
            page_header(
                title=str(report["name"]),
                subtitle=str(report.get("description") or ""),
                actions=[
                    dcc.Link(button_subtle("← Danh sách", size="xs"), href="/reports"),
                ],
            ),
            dmc.Tabs(
                [
                    dmc.TabsList(
                        [
                            dmc.TabsTab(
                                t["name"],
                                value=str(t["id"]),
                                id=f"viewer-tab-{t['id']}",
                            )
                            for t in active_templates
                        ]
                    )
                ],
                id="viewer-tabs",
                value=str(first["id"]),
                style={"marginBottom": "4px"},
            ),
            dmc.Paper(
                [
                    dmc.Title("Tham số báo cáo", order=4, size="sm", mb="xs"),
                    html.Div(
                        alert_box(rerun_alert, tone="warn") if rerun_alert else None,
                        id="viewer-rerun-alert",
                    ),
                    html.Div(
                        id="viewer-param-form",
                        children=render_param_form(
                            preview,
                            options_by_code,
                            action=dmc.Button(
                                "Xem báo cáo",
                                id="viewer-run-btn",
                                variant="filled",
                                size="xs",
                            ),
                            control_size="xs",
                        ),
                    ),
                    html.Div(
                        id="viewer-run-error",
                        **{"aria-live": "polite"},  # type: ignore[arg-type]
                    ),
                ],
                withBorder=True,
                radius="sm",
                p="xs",
            ),
            dmc.Paper(
                [
                    dmc.Group(
                        [
                            dmc.Group(
                                [
                                    dmc.Stack(
                                        [
                                            dmc.Title("Kết quả", order=4, size="sm"),
                                            dmc.Text(
                                                "Chưa chạy",
                                                id="viewer-result-count",
                                                c="dimmed",
                                                size="xs",
                                                **{"aria-live": "polite"},
                                            ),
                                        ],
                                        gap=0,
                                    ),
                                    html.Div(
                                        dmc.Button(
                                            "Biểu đồ",
                                            id="viewer-chart-open-btn",
                                            leftSection=DashIconify(icon="lucide:bar-chart-3", width=14),
                                            rightSection=dmc.Badge(
                                                str(sec_counts["chart"]),
                                                id="viewer-chart-badge",
                                                size="xs",
                                                variant="filled",
                                                circle=True,
                                            ),
                                            variant="light",
                                            size="xs",
                                        ),
                                        id="viewer-chart-btn-wrap",
                                        style={} if sec_counts["chart"] > 0 else {"display": "none"},
                                    ),
                                    html.Div(
                                        dmc.Button(
                                            "Bảng xoay chiều",
                                            id="viewer-matrix-open-btn",
                                            leftSection=DashIconify(icon="lucide:table-properties", width=14),
                                            rightSection=dmc.Badge(
                                                str(sec_counts["matrix"]),
                                                id="viewer-matrix-badge",
                                                size="xs",
                                                variant="filled",
                                                circle=True,
                                            ),
                                            variant="light",
                                            size="xs",
                                        ),
                                        id="viewer-matrix-btn-wrap",
                                        style={} if sec_counts["matrix"] > 0 else {"display": "none"},
                                    ),
                                    html.Div(
                                        dmc.Button(
                                            "Chỉ số KPI",
                                            id="viewer-kpi-open-btn",
                                            leftSection=DashIconify(icon="lucide:gauge", width=14),
                                            rightSection=dmc.Badge(
                                                str(sec_counts["kpi"]),
                                                id="viewer-kpi-badge",
                                                size="xs",
                                                variant="filled",
                                                circle=True,
                                            ),
                                            variant="light",
                                            size="xs",
                                        ),
                                        id="viewer-kpi-btn-wrap",
                                        style={} if sec_counts["kpi"] > 0 else {"display": "none"},
                                    ),
                                ],
                                id="viewer-left-header-group",
                                gap="xs",
                                align="center",
                                wrap="wrap",
                            ),
                            dmc.Group(
                                [
                                    html.Div(
                                        dmc.SegmentedControl(
                                            id="viewer-page-size",
                                            data=PAGE_SIZE_OPTIONS,
                                            value="50",
                                            size="xs",
                                            radius="xl",
                                            **{"aria-label": "Số dòng mỗi trang"},
                                        ),
                                        id="viewer-page-size-wrap",
                                        style={} if has_table_controls else {"display": "none"},
                                    ),
                                    html.Div(
                                        [
                                            dmc.Group(
                                                [
                                                    # Task 70: chế độ xuất dạng Switch thay cho
                                                    # Select — tắt = Xuất ngay (mặc định như cũ),
                                                    # bật = Chạy ngầm (mẫu switch task 67).
                                                    dmc.Switch(
                                                        id="viewer-export-mode",
                                                        label="Chạy ngầm",
                                                        checked=False,
                                                        size="xs",
                                                        styles={"label": {"fontSize": "11px", "cursor": "pointer"}},
                                                        **{"aria-label": "Chế độ xuất Excel"},
                                                    ),
                                                    dmc.Button(
                                                        "Xuất Excel",
                                                        id="viewer-export-btn",
                                                        variant="filled",
                                                        size="xs",
                                                    ),
                                                ],
                                                gap="xs",
                                            )
                                        ],
                                        id="viewer-export-controls",
                                        style={} if has_tabular_export else {"display": "none"},
                                    ),
                                ],
                                gap="xs",
                                align="center",
                            ),
                        ],
                        justify="space-between",
                        align="center",
                        mb="xs",
                    ),
                    html.Div(
                        id="viewer-export-status",
                        style={"marginTop": 4},
                        **{"aria-live": "polite"},  # type: ignore[arg-type]
                    ),
                    result_tabs,
                ],
                className="viewer-result-card",
                withBorder=True,
                radius="sm",
                p="xs",
                style={"flex": 1, "minHeight": 0, "display": "flex", "flexDirection": "column", "overflow": "hidden"},
            ),
            dcc.Interval(
                id="viewer-export-poll",
                interval=2000,
                n_intervals=0,
                disabled=True,
            ),
            dmc.Modal(
                id="viewer-chart-modal",
                title=dmc.Group(
                    [
                        DashIconify(icon="lucide:bar-chart-3", width=18),
                        dmc.Text("Biểu đồ trực quan", fw=600, size="sm"),
                    ],
                    gap="xs",
                ),
                children=dmc.Stack(
                    [
                        html.Div(
                            id="viewer-chart-modal-export-status",
                            **{"aria-live": "polite"},  # type: ignore[arg-type]
                        ),
                        html.Div(
                            id="viewer-chart-modal-content",
                            children=empty_state(
                                "Chưa có biểu đồ.",
                                "Bấm Xem báo cáo để hiển thị biểu đồ.",
                            ),
                        ),
                    ],
                    gap="xs",
                ),
                opened=False,
                size="85%",
                centered=True,
                styles={"body": {"overflowX": "hidden"}},
            ),
            dmc.Modal(
                id="viewer-matrix-modal",
                title=dmc.Group(
                    [
                        DashIconify(icon="lucide:table-properties", width=18),
                        dmc.Text("Bảng xoay chiều (Matrix)", fw=600, size="sm"),
                    ],
                    gap="xs",
                ),
                children=dmc.Stack(
                    [
                        html.Div(
                            id="viewer-matrix-modal-export-status",
                            **{"aria-live": "polite"},  # type: ignore[arg-type]
                        ),
                        html.Div(
                            id="viewer-matrix-modal-content",
                            children=empty_state(
                                "Chưa có bảng xoay chiều.",
                                "Bấm Xem báo cáo để tải dữ liệu.",
                            ),
                        ),
                    ],
                    gap="xs",
                ),
                opened=False,
                size="90%",
                centered=True,
                styles={"body": {"overflowX": "hidden"}},
            ),
            dmc.Modal(
                id="viewer-kpi-modal",
                title=dmc.Group(
                    [
                        DashIconify(icon="lucide:gauge", width=18),
                        dmc.Text("Chỉ số KPI", fw=600, size="sm"),
                    ],
                    gap="xs",
                ),
                children=dmc.Stack(
                    [
                        html.Div(
                            id="viewer-kpi-modal-export-status",
                            **{"aria-live": "polite"},  # type: ignore[arg-type]
                        ),
                        html.Div(
                            id="viewer-kpi-modal-content",
                            children=empty_state(
                                "Chưa có chỉ số KPI.",
                                "Bấm Xem báo cáo để tải dữ liệu.",
                            ),
                        ),
                    ],
                    gap="xs",
                ),
                opened=False,
                size="lg",
                centered=True,
                styles={"body": {"overflowX": "hidden"}},
            ),
            dmc.Modal(
                id="viewer-save-view-modal",
                title=dmc.Group(
                    [
                        DashIconify(icon="lucide:layout-grid", width=18),
                        dmc.Text("Lưu Template / View mới", fw=600, size="sm"),
                    ],
                    gap="xs",
                ),
                children=dmc.Stack(
                    [
                        dmc.TextInput(
                            id="viewer-new-view-name",
                            label="Tên Template / View",
                            placeholder="Nhập tên template (vd: Xem nhanh, Theo dõi hóa đơn...)",
                            withAsterisk=True,
                            size="sm",
                        ),
                        dmc.Checkbox(
                            id="viewer-new-view-default",
                            label="Đặt làm giao diện mặc định khi mở báo cáo",
                            size="sm",
                        ),
                        dmc.Group(
                            [
                                dmc.Button(
                                    "Hủy",
                                    id="viewer-cancel-save-view-btn",
                                    variant="subtle",
                                    color="gray",
                                    size="xs",
                                ),
                                dmc.Button(
                                    "Lưu Template",
                                    id="viewer-confirm-save-view-btn",
                                    color="primary",
                                    size="xs",
                                ),
                            ],
                            justify="flex-end",
                            gap="xs",
                            mt="sm",
                        ),
                    ],
                    gap="md",
                ),
                opened=False,
                size="sm",
                centered=True,
            ),
            dmc.Modal(
                id="viewer-delete-view-modal",
                title=dmc.Group(
                    [
                        DashIconify(icon="lucide:trash-2", width=18),
                        dmc.Text("Xóa Template / View", fw=600, size="sm", c="red"),
                    ],
                    gap="xs",
                ),
                children=dmc.Stack(
                    [
                        dmc.Text(
                            "Bạn có chắc chắn muốn xóa Template / View này? Thao tác này không thể hoàn tác.",
                            size="sm",
                            c="dimmed",
                        ),
                        dmc.Group(
                            [
                                dmc.Button(
                                    "Hủy",
                                    id="viewer-cancel-delete-view-btn",
                                    variant="subtle",
                                    color="gray",
                                    size="xs",
                                ),
                                dmc.Button(
                                    "Xóa Template",
                                    id="viewer-confirm-delete-view-btn",
                                    color="red",
                                    size="xs",
                                ),
                            ],
                            justify="flex-end",
                            gap="xs",
                            mt="sm",
                        ),
                    ],
                    gap="md",
                ),
                opened=False,
                size="sm",
                centered=True,
            ),
        ],
        className="viewer-page-root",
        style={
            "height": "100%",
            "display": "flex",
            "flexDirection": "column",
            "overflow": "hidden",
            "padding": "12px 16px",
            "gap": "8px",
        },
    )


# ─── Callbacks ─────────────────────────────────────────────────────────────


def _values_from_inputs(param_values: list[Any] | None, param_ids: list[dict[str, Any]] | None) -> dict[str, Any]:
    return values_from_param_inputs(param_values, param_ids)


def _total_pages(total: int, page_size: int) -> int:
    return max(1, (int(total) + int(page_size) - 1) // int(page_size))


# Task 40: nút Xem/Xuất sang dạng loading ngay khi bấm (mẫu Loading State
# trong tài liệu DMC Button: clientside đặt loading=True — nút tự disable
# khi loading nên không bấm trùng được; callback chính trả loading=False
# ở cuối mọi đường). Cần allow_duplicate vì callback chính cũng ghi cùng
# prop loading.
clientside_callback(
    """
    function(n_clicks) { return true; }
    """,
    Output("viewer-run-btn", "loading", allow_duplicate=True),
    Input("viewer-run-btn", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) { return true; }
    """,
    Output("viewer-export-btn", "loading", allow_duplicate=True),
    Input("viewer-export-btn", "n_clicks"),
    prevent_initial_call=True,
)


def _run_semantic_report(
    ctx: Any,
    report_id: int,
    template_id: int,
    version_id: int,
    values: dict[str, Any],
    page_size: int = 50,
) -> tuple[dict[str, Any], int, Any, bool]:
    """Chạy báo cáo Studio: 1 run cho mỗi visual của version ACTIVE.

    Trả (run_store, page, error, loading) khớp handle_run_click. Visual
    lỗi không chặn visual khác — visual đó hiện trạng thái lỗi trên lưới.
    Visual TABLE phân trang theo ``page_size`` (giống báo cáo cổ điển).
    """
    visuals_res = list_version_visuals(ctx, version_id)
    if not visuals_res.ok or not isinstance(visuals_res.data, list):
        return {}, 1, notify_error(visuals_res.message or "Không tải được danh sách visual."), False
    visuals = visuals_res.data
    if not visuals:
        return {}, 1, notify_error("Báo cáo chưa có visual nào."), False
    tbl_page_size = max(1, min(200, int(page_size or 50)))
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    for vis in visuals:
        code = str(vis.get("code") or "")
        created = create_report_run(
            ctx, report_id, template_id=template_id, values=values, visual_id=int(vis["id"])
        )
        if not created.ok or not isinstance(created.data, dict):
            errors.append(f"{code}: {created.message}")
            continue
        run_id = int(created.data["id"])
        vtype = str(vis.get("visual_type") or "TABLE").upper()
        req_page_size = tbl_page_size if vtype == "TABLE" else 50
        executed = execute_report_run(ctx, run_id, page_size=req_page_size)
        if not executed.ok or not isinstance(executed.data, dict):
            errors.append(f"{code}: {executed.message}")
            continue
        run = executed.data.get("run") or {}
        entry: dict[str, Any] = {
            "visual_id": int(vis["id"]),
            "visual_code": code,
            "visual_type": vtype,
            "title": str(vis.get("title") or code),
            "grid_span": int(vis.get("grid_span") or 12),
            "height_size": str(vis.get("height_size") or "M"),
            "fields": list(vis.get("fields") or []),
            "run_id": run_id,
            "status": str(run.get("status") or "FAILED"),
            "error": run.get("error_message") or "",
            "total": int(executed.data.get("total") or 0),
            "columns": executed.data.get("columns") or [],
            "rows": executed.data.get("rows") or [],
            "pivot": executed.data.get("pivot"),
            "page": 1,
            "page_size": req_page_size,
        }
        runs.append(entry)
        if entry["status"] != "DONE":
            errors.append(f"{code}: {entry['error'] or 'chạy lỗi'}")
    if not runs:
        return {}, 1, notify_error("Chạy báo cáo lỗi: " + "; ".join(errors)), False
    store = {
        "semantic": True,
        "report_id": report_id,
        "template_id": template_id,
        "version_id": version_id,
        "values": values,
        "page": 1,
        "page_size": tbl_page_size,
        "runs": runs,
    }
    error = notify_error("Một số visual chạy lỗi: " + "; ".join(errors)) if errors else ""
    return store, 1, error, False


@callback(
    Output("viewer-run-store", "data"),
    Output("viewer-page-store", "data"),
    Output("viewer-run-error", "children"),
    Output("viewer-run-btn", "loading"),
    Input("viewer-run-btn", "n_clicks"),
    State("viewer-report-store", "data"),
    State("viewer-tabs", "value"),
    State({"type": "viewer-param", "index": dash.ALL}, "value"),
    State({"type": "viewer-param", "index": dash.ALL}, "id"),
    State("viewer-version-store", "data"),
    State("viewer-page-size", "value"),
    prevent_initial_call=True,
)
def handle_run_click(
    n_clicks: int | None,
    report: dict[str, Any] | int | None,
    template_id: str | None,
    param_values: list[Any] | None,
    param_ids: list[dict[str, Any]] | None,
    version_store: dict[str, Any] | None,
    page_size: int | str | None = 50,
) -> tuple[dict[str, Any], int, Any, bool]:
    """Tạo + chạy run đồng bộ (task 25 Q2); render do handle_result_render.

    run-store mang sẵn total/total_pages (từ execute) để đồng bộ pagination
    mà không cần truy vấn thêm. Báo cáo Studio chạy 1 run cho mỗi visual.
    """
    if not n_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None or not report or not template_id:
        raise PreventUpdate
    report_id = int(report["id"]) if isinstance(report, dict) else int(report)
    values = _values_from_inputs(param_values, param_ids)
    eff_page_size = max(1, min(200, int(page_size or 50)))
    if isinstance(version_store, dict) and str(version_store.get("source_type") or "") == "SEMANTIC_MODEL":
        return _run_semantic_report(
            ctx,
            report_id,
            int(template_id),
            int(version_store.get("id") or 0),
            values,
            page_size=eff_page_size,
        )
    created = create_report_run(ctx, report_id, template_id=int(template_id), values=values)
    if not created.ok or not isinstance(created.data, dict):
        return {}, 1, notify_error(created.message or "Không tạo được run."), False
    run_id = int(created.data["id"])
    executed = execute_report_run(ctx, run_id, page_size=eff_page_size)
    if not executed.ok or not isinstance(executed.data, dict):
        return {}, 1, notify_error(executed.message or "Chạy báo cáo lỗi."), False
    # execute trả ok=True kể cả khi run FAILED (lỗi truy vấn là kết quả
    # nghiệp vụ, task 25): phải kiểm tra status, không render trang lỗi.
    run = executed.data.get("run") or {}
    if run.get("status") != "DONE":
        detail = run.get("error_message") or "Run lỗi, chưa rõ nguyên nhân."
        return {}, 1, notify_error(f"Chạy báo cáo lỗi: {detail}"), False
    total = int(executed.data.get("total") or 0)
    return (
        {
            "run_id": run_id,
            "template_id": int(template_id),
            "report_id": report_id,
            "version_id": int(created.data["version_id"]),
            "total": total,
            "total_pages": _total_pages(total, eff_page_size),
            "values": values,
        },
        1,
        "",
        False,
    )


@callback(
    Output("viewer-param-form", "children"),
    Output("viewer-version-store", "data"),
    Output("viewer-run-store", "data", allow_duplicate=True),
    Output("viewer-page-store", "data", allow_duplicate=True),
    Output("viewer-run-error", "children", allow_duplicate=True),
    Output("viewer-export-controls", "style"),
    Output("viewer-page-size-wrap", "style"),
    Output("viewer-pagination-wrap", "style"),
    Output("viewer-chart-btn-wrap", "style"),
    Output("viewer-chart-badge", "children"),
    Output("viewer-matrix-btn-wrap", "style"),
    Output("viewer-matrix-badge", "children"),
    Output("viewer-kpi-btn-wrap", "style"),
    Output("viewer-kpi-badge", "children"),
    Input("viewer-tabs", "value"),
    State("viewer-version-store", "data"),
    State("viewer-templates-store", "data"),
    State("viewer-run-store", "data"),
    prevent_initial_call=True,
)
def handle_viewer_tab_switch_click(
    tab_value: str | None,
    version_store: dict[str, Any] | None,
    templates_store: list[dict[str, Any]] | None,
    run_store: dict[str, Any] | None,
) -> tuple[Any, ...]:
    """Task 77: chọn tab template khác -> vẽ lại form tham số + xóa kết quả cũ."""
    form, version_detail, new_run, page, error = handle_viewer_tab_switch(
        tab_value, version_store, templates_store, run_store
    )
    export_style: Any = dash.no_update
    page_size_style: Any = dash.no_update
    pagination_style: Any = dash.no_update
    chart_btn_style: Any = dash.no_update
    chart_badge: Any = dash.no_update
    matrix_btn_style: Any = dash.no_update
    matrix_badge: Any = dash.no_update
    kpi_btn_style: Any = dash.no_update
    kpi_badge: Any = dash.no_update
    if version_detail is not None:
        cur_ctx = get_current_ctx()
        export_style = {} if _has_tabular_export(cur_ctx, version_detail) else {"display": "none"}
        has_tbl = _has_table_visual(cur_ctx, version_detail)
        ctrl_style = {} if has_tbl else {"display": "none"}
        page_size_style = ctrl_style
        pagination_style = ctrl_style
        counts = _secondary_counts(cur_ctx, version_detail)
        chart_btn_style = {} if counts["chart"] > 0 else {"display": "none"}
        chart_badge = str(counts["chart"])
        matrix_btn_style = {} if counts["matrix"] > 0 else {"display": "none"}
        matrix_badge = str(counts["matrix"])
        kpi_btn_style = {} if counts["kpi"] > 0 else {"display": "none"}
        kpi_badge = str(counts["kpi"])
    return (
        form if form is not None else dash.no_update,
        version_detail if version_detail is not None else dash.no_update,
        new_run if new_run is not None else dash.no_update,
        page if page is not None else dash.no_update,
        error,
        export_style,
        page_size_style,
        pagination_style,
        chart_btn_style,
        chart_badge,
        matrix_btn_style,
        matrix_badge,
        kpi_btn_style,
        kpi_badge,
    )


def handle_viewer_tab_switch(
    tab_value: str | int | None,
    version_store: dict[str, Any] | None,
    templates_store: list[dict[str, Any]] | None,
    run_store: dict[str, Any] | None,
) -> tuple[Any, dict[str, Any] | None, dict[str, Any] | None, int | None, Any]:
    """Task 77: chọn tab template khác -> vẽ lại form tham số theo version
    ACTIVE của template đó, xóa kết quả cũ. Không tự chạy báo cáo.

    Trả (form, version_detail, run_store_mới, page, error); None ở một
    slot nghĩa là giữ nguyên (callback map sang dash.no_update).
    """
    if tab_value is None or str(tab_value) == "":
        raise PreventUpdate
    try:
        template_id = int(str(tab_value))
    except (TypeError, ValueError):
        raise PreventUpdate from None
    current_id: int | None = None
    if isinstance(version_store, dict):
        try:
            current_id = int(version_store.get("template_id") or 0) or None
        except (TypeError, ValueError):
            current_id = None
    if current_id is not None and template_id == current_id:
        raise PreventUpdate
    target: dict[str, Any] | None = None
    for t in templates_store or []:
        if isinstance(t, dict) and int(t.get("id") or 0) == template_id:
            target = t
            break
    if target is None:
        raise PreventUpdate
    active_version_id = target.get("active_version_id")
    if not active_version_id:
        return (
            None,
            None,
            None,
            None,
            notify_error(f"Template {target.get('code') or template_id} chưa có version ACTIVE."),
        )
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    version_res = get_version(ctx, int(active_version_id))
    if not version_res.ok or not isinstance(version_res.data, dict):
        return None, None, None, None, notify_error(version_res.message or "Không tải được version.")
    version_detail = version_res.data
    preview_res = preview_layout(ctx, int(active_version_id))
    if not preview_res.ok or not isinstance(preview_res.data, dict):
        return None, None, None, None, notify_error(preview_res.message or "Không tải được form tham số.")
    preview = preview_res.data
    options_by_code: dict[str, list[dict[str, str]]] = {}
    for row in preview.get("rows", []):
        for entry in row.get("params", []):
            if entry.get("control_type") in ("SELECT", "MULTI_SELECT"):
                options_by_code[str(entry["code"])] = _lov_options(ctx, int(active_version_id), entry)
    form = render_param_form(
        preview,
        options_by_code,
        action=dmc.Button(
            "Xem báo cáo",
            id="viewer-run-btn",
            variant="filled",
            size="xs",
        ),
        control_size="xs",
    )
    return form, version_detail, {}, 1, ""


@callback(
    Output("viewer-page-store", "data", allow_duplicate=True),
    Input("viewer-pagination", "value"),
    State("viewer-run-store", "data"),
    prevent_initial_call=True,
)
def handle_page_change(page_no: int | None, run_store: dict[str, Any] | None) -> int:
    """Chuyển trang kết quả (server-side, T27-06)."""
    if not page_no or not run_store:
        raise PreventUpdate
    if run_store.get("semantic"):
        if not _semantic_has_table(run_store):
            raise PreventUpdate
        return int(page_no)
    if not run_store.get("run_id"):
        raise PreventUpdate
    return int(page_no)


@callback(
    Output("viewer-sort-store", "data"),
    Output("viewer-page-store", "data", allow_duplicate=True),
    Input("viewer-tabulator-sort-trigger", "data"),
    State("viewer-sort-store", "data"),
    prevent_initial_call=True,
)
def handle_grid_sort_change(
    sort_payload: list[dict[str, Any]] | dict[str, Any] | None,
    sorts: list[dict[str, str]] | None,
) -> tuple[list[dict[str, str]], int]:
    """Sort từ header bảng (server-side): Tabulator/AG Grid state → sort-store.

    Không đổi → PreventUpdate (tránh refetch thừa khi dựng lại bảng).
    """
    if not sort_payload:
        raise PreventUpdate
    new_sorts: list[dict[str, str]] = []
    if isinstance(sort_payload, dict):
        for entry in sort_payload.get("sorts") or []:
            if not isinstance(entry, dict):
                continue
            direction = str(entry.get("direction") or "").upper()
            field = str(entry.get("field") or "").upper()
            if field and direction in ("ASC", "DESC"):
                new_sorts.append({"field": field, "direction": direction})
    elif isinstance(sort_payload, list):
        for entry in sort_payload:
            if not isinstance(entry, dict):
                continue
            direction = str(entry.get("sort") or entry.get("direction") or "").upper()
            field = str(entry.get("colId") or entry.get("field") or "").upper()
            if field and direction in ("ASC", "DESC"):
                new_sorts.append({"field": field, "direction": direction})
    new_sorts = new_sorts[:1]
    if new_sorts == list(sorts or []):
        raise PreventUpdate
    return new_sorts, 1


def _build_semantic_visual_dict(entry: dict[str, Any]) -> dict[str, Any]:
    code = str(entry.get("visual_code") or "")
    vtype = str(entry.get("visual_type") or "TABLE").upper()
    return {
        "code": code,
        "visual_type": vtype,
        "title": str(entry.get("title") or code),
        "grid_span": int(entry.get("grid_span") or 12),
        "height_size": str(entry.get("height_size") or "M"),
        "fields": list(entry.get("fields") or []),
    }


def _render_matrix_tabulator(
    entry: dict[str, Any],
    *,
    report_id: int,
    version_id: int,
    modal: bool = False,
) -> tuple[Any, str]:
    """Chuyển dữ liệu pivot MATRIX sang bảng Tabulator (dùng cho tab Kết quả hoặc Modal)."""
    code = str(entry.get("visual_code") or "")
    visual = _build_semantic_visual_dict(entry)
    rows = entry.get("rows") or []
    cols = entry.get("columns") or []
    pivot = entry.get("pivot")
    if pivot is None and rows:
        pivot = pivot_visual_rows(visual, cols, rows, unbounded=True)
    row_headers = list((pivot or {}).get("row_headers") or [])
    col_headers = list((pivot or {}).get("col_headers") or [])
    cells = list((pivot or {}).get("cells") or [])
    row_label = str((cols[0].get("label") if cols else "") or "")
    val_mask = cols[-1].get("format_mask") if cols else None
    tab_cols: list[dict[str, Any]] = [
        {"name": "__row_key", "label": row_label, "data_type": "STRING", "alignment": "LEFT"}
    ]
    for ch in col_headers:
        tab_cols.append(
            {
                "name": str(ch),
                "label": str(ch),
                "data_type": "NUMBER",
                "format_mask": val_mask,
                "alignment": "RIGHT",
            }
        )
    tab_rows: list[dict[str, Any]] = [
        {
            "__row_key": rh,
            **{str(ch): (cells[i][j] if i < len(cells) and j < len(cells[i]) else None) for j, ch in enumerate(col_headers)},
        }
        for i, rh in enumerate(row_headers)
    ]
    total_text = f"{len(tab_rows)} dòng × {len(col_headers)} cột"
    container_id = "viewer-modal-tabulator-table" if modal else "viewer-tabulator-table"
    store_id = "viewer-modal-tabulator-ready-data" if modal else "viewer-tabulator-ready-data"
    grid_node = render_tabulator_result(
        tab_cols,
        tab_rows,
        storage_key=f"reconhub_viewer_views_r{report_id}_v{version_id}_{code}",
        total_rows=len(tab_rows),
        classic=False,
        container_id=container_id,
        store_id=store_id,
        skip_toolbar=modal,
        client_sort_only=True,
    )
    if modal:
        content: Any = html.Div(
            [grid_node],
            style={"height": "62vh", "display": "flex", "flexDirection": "column", "overflow": "hidden"},
        )
        return content, total_text
    return grid_node, total_text


def _wrap_modal_visual_card(entry: dict[str, Any], body: Any, total_text: str) -> Any:
    """Dựng thẻ visual (Chart/Matrix/KPI) kèm nút Xuất Excel riêng cho từng visual."""
    code = str(entry.get("visual_code") or "")
    visual_id = int(entry.get("visual_id") or 0)
    run_id = entry.get("run_id")
    status = str(entry.get("status") or "")
    export_btn = dmc.Button(
        "Xuất Excel",
        id={"type": "viewer-chart-export-btn", "visual_id": visual_id},
        leftSection=DashIconify(icon="lucide:file-spreadsheet", width=14),
        variant="light",
        size="xs",
        disabled=(not visual_id or not run_id or status != "DONE"),
    )
    return dmc.Paper(
        [
            dmc.Group(
                [
                    dmc.Text(str(entry.get("title") or code), fw=600, size="sm"),
                    dmc.Group(
                        [
                            dmc.Text(total_text, c="dimmed", size="xs"),
                            export_btn,
                        ],
                        gap="xs",
                        align="center",
                    ),
                ],
                justify="space-between",
                align="center",
                mb="xs",
            ),
            body,
        ],
        withBorder=True,
        radius="sm",
        p="sm",
    )


def _render_chart_card(entry: dict[str, Any], *, dark_mode: bool | None) -> tuple[Any, str]:
    """Dựng thẻ biểu đồ (BAR/LINE) kèm nút Xuất Excel riêng cho từng chart."""
    code = str(entry.get("visual_code") or "")
    status = str(entry.get("status") or "")
    visual = _build_semantic_visual_dict(entry)
    if status != "DONE":
        body: Any = alert_box(
            f"Biểu đồ {code} chạy lỗi.",
            str(entry.get("error") or "Không rõ nguyên nhân."),
            tone="crit",
        )
        total_text = "Lỗi"
    else:
        rows = entry.get("rows") or []
        cols = entry.get("columns") or []
        total_text = f"{len(rows)} dòng"
        preview: dict[str, Any] = {
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
            "truncated": False,
            "warning_message": None,
        }
        body = render_semantic_visual(
            visual,
            preview,
            state="data" if rows else "empty",
            dark_mode=bool(dark_mode),
            show_truncation_banner=False,
            wide_scroll=True,
        )
    return _wrap_modal_visual_card(entry, body, total_text), total_text


def _render_semantic_results(run_store: dict[str, Any] | None, dark_mode: bool | None) -> tuple[Any, str]:
    """Hiển thị visual chính ở tab Kết quả (ưu tiên TABLE, không có thì lấy visual đầu tiên).

    Các visual phụ (Biểu đồ, Matrix phụ, KPI phụ) mở qua các nút bên trái tiêu đề Kết quả.
    """
    runs = list((run_store or {}).get("runs") or [])
    if not runs:
        return (
            empty_state(
                "Nhập tham số và bấm Xem báo cáo.",
                "Kết quả hiển thị theo từng trang từ máy chủ.",
            ),
            "Chưa chạy",
        )
    report_id = int((run_store or {}).get("report_id") or 0)
    version_id = int((run_store or {}).get("version_id") or 0)
    sorts = list((run_store or {}).get("sorts") or [])
    primary, _secondary = _split_primary_and_secondary(runs)
    if primary is None:
        return empty_state("Không có dữ liệu hiển thị.", ""), "0 dòng"
    code = str(primary.get("visual_code") or "")
    vtype = _visual_type_of(primary)
    if str(primary.get("status") or "") != "DONE":
        return (
            alert_box(
                f"Visual {code} chạy lỗi.",
                str(primary.get("error") or "Không rõ nguyên nhân."),
                tone="crit",
            ),
            "Lỗi",
        )
    rows = primary.get("rows") or []
    cols = primary.get("columns") or []
    total = int(primary.get("total") or 0)
    if vtype == "TABLE":
        storage_key = f"reconhub_viewer_views_r{report_id}_v{version_id}_{code}"
        return (
            render_tabulator_result(
                cols,
                rows,
                storage_key=storage_key,
                sorts=sorts,
                total_rows=total,
                classic=False,
            ),
            f"{total} dòng",
        )
    if vtype == "MATRIX":
        return _render_matrix_tabulator(primary, report_id=report_id, version_id=version_id, modal=False)
    if vtype in _CHART_VISUAL_TYPES:
        return _render_chart_card(primary, dark_mode=dark_mode)

    visual = _build_semantic_visual_dict(primary)
    total_text = f"{len(rows)} dòng"
    preview: dict[str, Any] = {
        "columns": cols,
        "rows": rows,
        "row_count": len(rows),
        "truncated": False,
        "warning_message": None,
    }
    body = render_semantic_visual(
        visual,
        preview,
        state="data" if rows else "empty",
        dark_mode=bool(dark_mode),
        show_truncation_banner=False,
        wide_scroll=True,
    )
    card = dmc.Paper(
        [
            dmc.Group(
                [
                    dmc.Text(str(primary.get("title") or code), fw=600, size="sm"),
                    dmc.Text(total_text, c="dimmed", size="xs"),
                ],
                justify="space-between",
                mb="xs",
            ),
            body,
        ],
        withBorder=True,
        radius="sm",
        p="sm",
    )
    return card, total_text


@callback(
    Output("viewer-chart-modal", "opened"),
    Output("viewer-chart-modal-content", "children"),
    Input("viewer-chart-open-btn", "n_clicks"),
    State("viewer-run-store", "data"),
    State("viewer-dark-mode-store", "data"),
    prevent_initial_call=True,
)
def handle_chart_modal_open(
    n_clicks: int | None,
    run_store: dict[str, Any] | None,
    dark_mode: bool | None,
) -> tuple[bool, Any]:
    """Mở Modal riêng hiển thị các biểu đồ phụ (BAR/LINE) kèm nút Xuất Excel cho từng chart."""
    if not n_clicks:
        raise PreventUpdate
    if not run_store or not run_store.get("semantic"):
        return True, empty_state(
            "Chưa chạy báo cáo.",
            "Bấm Xem báo cáo để tải dữ liệu biểu đồ.",
        )
    _primary, secondary = _split_primary_and_secondary(list(run_store.get("runs") or []))
    chart_runs = [r for r in secondary if _visual_type_of(r) in _CHART_VISUAL_TYPES]
    if not chart_runs:
        return True, empty_state(
            "Không có biểu đồ.",
            "Template hiện tại chưa cấu hình biểu đồ phụ nào.",
        )
    cards = [_render_chart_card(entry, dark_mode=dark_mode)[0] for entry in chart_runs]
    return True, dmc.Stack(cards, gap="sm")


@callback(
    Output("viewer-matrix-modal", "opened"),
    Output("viewer-matrix-modal-content", "children"),
    Input("viewer-matrix-open-btn", "n_clicks"),
    State("viewer-run-store", "data"),
    prevent_initial_call=True,
)
def handle_matrix_modal_open(
    n_clicks: int | None,
    run_store: dict[str, Any] | None,
) -> tuple[bool, Any]:
    """Mở Modal riêng hiển thị Bảng xoay chiều (Matrix) bằng Tabulator."""
    if not n_clicks:
        raise PreventUpdate
    if not run_store or not run_store.get("semantic"):
        return True, empty_state(
            "Chưa chạy báo cáo.",
            "Bấm Xem báo cáo để tải bảng xoay chiều.",
        )
    report_id = int((run_store or {}).get("report_id") or 0)
    version_id = int((run_store or {}).get("version_id") or 0)
    _primary, secondary = _split_primary_and_secondary(list(run_store.get("runs") or []))
    matrix_runs = [r for r in secondary if _visual_type_of(r) == "MATRIX"]
    if not matrix_runs:
        return True, empty_state(
            "Không có bảng xoay chiều.",
            "Template hiện tại chưa cấu hình Bảng xoay chiều phụ.",
        )
    cards: list[Any] = []
    for entry in matrix_runs:
        code = str(entry.get("visual_code") or "")
        if str(entry.get("status") or "") != "DONE":
            body: Any = alert_box(
                f"Bảng xoay chiều {code} chạy lỗi.",
                str(entry.get("error") or "Không rõ nguyên nhân."),
                tone="crit",
            )
            total_text = "Lỗi"
        else:
            body, total_text = _render_matrix_tabulator(
                entry,
                report_id=report_id,
                version_id=version_id,
                modal=True,
            )
        cards.append(_wrap_modal_visual_card(entry, body, total_text))
    return True, dmc.Stack(cards, gap="sm")


@callback(
    Output("viewer-kpi-modal", "opened"),
    Output("viewer-kpi-modal-content", "children"),
    Input("viewer-kpi-open-btn", "n_clicks"),
    State("viewer-run-store", "data"),
    State("viewer-dark-mode-store", "data"),
    prevent_initial_call=True,
)
def handle_kpi_modal_open(
    n_clicks: int | None,
    run_store: dict[str, Any] | None,
    dark_mode: bool | None,
) -> tuple[bool, Any]:
    """Mở Modal riêng hiển thị các thẻ KPI phụ kèm nút Xuất Excel."""
    if not n_clicks:
        raise PreventUpdate
    if not run_store or not run_store.get("semantic"):
        return True, empty_state(
            "Chưa chạy báo cáo.",
            "Bấm Xem báo cáo để tải dữ liệu KPI.",
        )
    _primary, secondary = _split_primary_and_secondary(list(run_store.get("runs") or []))
    kpi_runs = [r for r in secondary if _visual_type_of(r) == "KPI"]
    if not kpi_runs:
        return True, empty_state(
            "Không có KPI.",
            "Template hiện tại chưa cấu hình chỉ số KPI phụ.",
        )
    cards: list[Any] = []
    for entry in kpi_runs:
        code = str(entry.get("visual_code") or "")
        visual = _build_semantic_visual_dict(entry)
        if str(entry.get("status") or "") != "DONE":
            body: Any = alert_box(
                f"KPI {code} chạy lỗi.",
                str(entry.get("error") or "Không rõ nguyên nhân."),
                tone="crit",
            )
            total_text = "Lỗi"
        else:
            rows = entry.get("rows") or []
            cols = entry.get("columns") or []
            total_text = f"{len(rows)} dòng"
            preview: dict[str, Any] = {
                "columns": cols,
                "rows": rows,
                "row_count": len(rows),
                "truncated": False,
                "warning_message": None,
            }
            body = render_semantic_visual(
                visual,
                preview,
                state="data" if rows else "empty",
                dark_mode=bool(dark_mode),
                show_truncation_banner=False,
            )
        cards.append(_wrap_modal_visual_card(entry, body, total_text))
    return True, dmc.Stack(cards, gap="sm")


@callback(
    Output("viewer-result-container", "children"),
    Output("viewer-result-count", "children"),
    Input("viewer-run-store", "data"),
    Input("viewer-page-store", "data"),
    Input("viewer-sort-store", "data"),
    Input("viewer-dark-mode-store", "data"),
    Input("viewer-page-size", "value"),
    State("viewer-result-container", "children"),
)
def handle_result_render(
    run_store: dict[str, Any] | None,
    page_no: int | None,
    sorts: list[dict[str, str]] | None,
    dark_mode: bool | None,
    page_size: int | str | None,
    prev_children: Any = None,
) -> tuple[Any, str]:
    """Render kết quả từ run/page/sort hiện tại (một nơi duy nhất).

    Thứ tự tham số khớp thứ tự khai báo của decorator (run-store,
    page-store, sort-store, page-size): trước đây chữ ký là
    (run_store, page_no, page_size, sorts) nên Dash gán nhầm sort-store
    vào page_size và page-size vào sorts — sort trên trình duyệt thật
    không có tác dụng, còn test gọi trực tiếp thì vẫn xanh.

    Lỗi tải trang: giữ dữ liệu cũ + nút Thử lại (tải lại trang, theo mẫu
    lookups.py — nút Thử lại không phải Input của callback).
    """
    try:
        triggered_id = dash.callback_context.triggered_id
    except Exception:
        triggered_id = None
    size = max(1, min(200, int(page_size or 50)))
    page = 1 if triggered_id == "viewer-page-size" else max(1, int(page_no or 1))
    if not run_store or not run_store.get("run_id"):
        if run_store and run_store.get("semantic"):
            runs = list(run_store.get("runs") or [])
            cur_sorts = list(sorts or [])
            need_fetch = any(
                str(e.get("visual_type") or "").upper() == "TABLE"
                and str(e.get("status") or "") == "DONE"
                and e.get("run_id")
                and (
                    int(e.get("page") or 1) != page
                    or int(e.get("page_size") or 50) != size
                    or list(e.get("sorts") or []) != cur_sorts
                )
                for e in runs
            )
            if need_fetch:
                ctx = get_current_ctx()
                if ctx is None:
                    raise PreventUpdate
                updated_runs: list[dict[str, Any]] = []
                for entry in runs:
                    if (
                        str(entry.get("visual_type") or "").upper() == "TABLE"
                        and str(entry.get("status") or "") == "DONE"
                        and entry.get("run_id")
                        and (
                            int(entry.get("page") or 1) != page
                            or int(entry.get("page_size") or 50) != size
                            or list(entry.get("sorts") or []) != cur_sorts
                        )
                    ):
                        res = get_report_page(ctx, int(entry["run_id"]), page=page, page_size=size, sorts=cur_sorts)
                        if not res.ok or not isinstance(res.data, dict):
                            retry_href = (
                                f"/reports/{run_store.get('report_id')}" if run_store.get("report_id") else "/reports"
                            )
                            error_view = alert_box(
                                "Không tải được kết quả.",
                                res.message,
                                tone="crit",
                                action=dmc.Anchor("Thử lại", href=retry_href, size="sm"),
                            )
                            if prev_children is None:
                                return error_view, "Lỗi tải kết quả"
                            return html.Div([error_view, prev_children]), "Lỗi tải kết quả"
                        updated_runs.append(
                            {
                                **entry,
                                "total": int(res.data.get("total") or entry.get("total") or 0),
                                "columns": res.data.get("columns") or entry.get("columns") or [],
                                "rows": res.data.get("rows") or [],
                                "page": page,
                                "page_size": size,
                                "sorts": cur_sorts,
                            }
                        )
                    else:
                        updated_runs.append(entry)
                return _render_semantic_results(
                    {**run_store, "runs": updated_runs, "page": page, "page_size": size, "sorts": cur_sorts},
                    dark_mode,
                )
            return _render_semantic_results(run_store, dark_mode)
        return (
            empty_state(
                "Nhập tham số và bấm Xem báo cáo.",
                "Kết quả hiển thị theo từng trang từ máy chủ.",
            ),
            "Chưa chạy",
        )
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    res = get_report_page(ctx, int(run_store["run_id"]), page=page, page_size=size, sorts=sorts or [])
    if not res.ok or not isinstance(res.data, dict):
        retry_href = f"/reports/{run_store.get('report_id')}" if run_store.get("report_id") else "/reports"
        error_view = alert_box(
            "Không tải được kết quả.",
            res.message,
            tone="crit",
            action=dmc.Anchor("Thử lại", href=retry_href, size="sm"),
        )
        if prev_children is None:
            return error_view, "Lỗi tải kết quả"
        return html.Div([error_view, prev_children]), "Lỗi tải kết quả"
    data = res.data
    total = int(data.get("total", 0))
    version_id = int(run_store.get("version_id") or 0)
    if not version_id:
        run_res = get_report_run(ctx, int(run_store["run_id"]))
        if run_res.ok and isinstance(run_res.data, dict):
            version_id = int(run_res.data["version_id"])
    report_id = int(run_store.get("report_id") or 0)
    layout_res = get_result_layout(ctx, version_id, "web")
    layout = layout_res.data if layout_res.ok and isinstance(layout_res.data, dict) else {"columns": []}
    return (
        render_tabulator_result(
            list(layout.get("columns") or []),
            list(data.get("rows") or []),
            storage_key=f"reconhub_viewer_views_r{report_id}_v{version_id}",
            sorts=list(sorts or []),
            total_rows=total,
            classic=True,
        ),
        f"{total} dòng",
    )


@callback(
    Output("viewer-pagination", "total"),
    Output("viewer-pagination", "value"),
    Input("viewer-run-store", "data"),
    Input("viewer-page-size", "value"),
    State("viewer-page-store", "data"),
)
def handle_pagination_sync(
    run_store: dict[str, Any] | None,
    page_size: int | str | None,
    page_no: int | None,
) -> tuple[int, int]:
    """Đồng bộ Pagination từ run-store (total có sẵn, không query).

    Nút Xuất Excel luôn mở (task 39) nên không còn điều khiển disabled ở đây.
    Báo cáo Studio có visual TABLE dùng chung thanh phân trang theo total của TABLE.
    """
    if run_store and run_store.get("semantic"):
        if not _semantic_has_table(run_store):
            return 1, 1
        max_total = _semantic_table_total(run_store)
        total_pages = _total_pages(max_total, int(page_size or 50))
        return total_pages, min(int(page_no or 1), total_pages)
    if not run_store or not run_store.get("run_id"):
        return 1, 1
    total = int(run_store.get("total") or 0)
    total_pages = _total_pages(total, int(page_size or 50))
    return total_pages, min(int(page_no or 1), total_pages)


@callback(
    Output("viewer-page-store", "data", allow_duplicate=True),
    Input("viewer-page-size", "value"),
    prevent_initial_call=True,
)
def handle_page_size_change(page_size: int | None) -> int:
    """Đổi số dòng/trang → về trang 1."""
    return 1


@callback(
    Output("viewer-run-store", "data", allow_duplicate=True),
    Output("viewer-page-store", "data", allow_duplicate=True),
    Input("viewer-location", "href"),
    State("viewer-run-store", "data"),
    prevent_initial_call=True,
)
def handle_location_run(href: str | None, run_store: dict[str, Any] | None) -> tuple[dict[str, Any], int]:
    """Mở Viewer với ?run=<id> (từ Lịch sử: Xem / Chạy lại)."""
    if not href or run_store:
        raise PreventUpdate
    qs = parse_qs(urlparse(href).query)
    run_ids = qs.get("run")
    if not run_ids:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    try:
        run_id = int(run_ids[0])
    except ValueError:
        raise PreventUpdate from None
    res = get_report_run(ctx, run_id)
    if not res.ok or not isinstance(res.data, dict):
        raise PreventUpdate
    data = res.data
    # Task 109 Bước 5: run Studio mở lại bằng tham số snapshot của nó và
    # chạy mới từng visual (dữ liệu hiện tại; snapshot là version + params).
    version_res = get_version(ctx, int(data["version_id"]))
    if version_res.ok and isinstance(version_res.data, dict):
        if str(version_res.data.get("source_type") or "") == "SEMANTIC_MODEL":
            values = dict(data.get("params") or {})
            store, _page, _err, _loading = _run_semantic_report(
                ctx,
                int(data["report_id"]),
                int(data["template_id"]),
                int(data["version_id"]),
                values,
            )
            return store, 1
    total = int(data.get("row_count") or 0)
    return (
        {
            "run_id": run_id,
            "template_id": int(data["template_id"]),
            "report_id": int(data["report_id"]),
            "version_id": int(data["version_id"]),
            "total": total,
            "total_pages": _total_pages(total, 50),
        },
        1,
    )


def _export_progress(pct: int = 0, step: str = "") -> Any:
    """Thanh tiến trình export theo % thật (task 40): worker ghi
    PROGRESS_PCT/PROGRESS_STEP xuống DB, poll đọc qua get_export.

    Trước task 40 là indeterminate (value=100, animated) vì service export
    không báo % số.
    """
    pct = max(0, min(100, int(pct or 0)))
    label = step or "Đang xuất file…"
    return dmc.Stack(
        [
            dmc.Progress(value=pct, size="sm", color="blue"),
            dmc.Text(f"{label} — {pct}%", c="dimmed", size="sm"),
        ],
        gap=4,
    )


def _background_status(export: dict[str, Any]) -> Any:
    """Trạng thái sau khi submit chạy ngầm (task 52): không poll, không tự tải.

    File đã DONE sẵn thì hiện link tải; còn lại hiện link tới Lịch sử báo
    cáo để user theo dõi tiến trình và tải khi xong.
    """
    if str(export.get("status") or "") == "DONE":
        return dmc.Group(
            [
                dmc.Text("File Excel đã có sẵn.", size="sm"),
                dcc.Link(
                    "Tải file Excel",
                    href=f"/download/report-export/{int(export['id'])}",
                    target="_blank",
                ),
            ],
            gap="xs",
        )
    return dmc.Group(
        [
            dmc.Text("Đã đưa export vào hàng đợi chạy ngầm.", size="sm"),
            dcc.Link("Mở Lịch sử báo cáo", href="/report-runs"),
        ],
        gap="xs",
    )


def _auto_download(ctx: Any, export_id: int) -> tuple[Any, Any]:
    """Tải file export tự động khi DONE (task 40, bỏ link "Tải file Excel").

    Qua service download_export nên vẫn giữ kiểm quyền owner/ADMIN + audit
    DOWNLOAD_EXPORT như route /download/report-export/<id>. Trả
    (dcc.send_file, dòng trạng thái) hoặc (no_update, notification lỗi).
    """
    res = download_export(ctx, export_id)
    if not res.ok or not isinstance(res.data, dict):
        return dash.no_update, notify_error(res.message or "Không tải được file.")
    file_name = str(res.data["file_name"])
    return (
        dcc.send_file(str(res.data["file_path"]), filename=file_name),  # type: ignore[attr-defined,no-untyped-call]
        dmc.Text(f"Đã tải {file_name}.", size="sm"),
    )


def _queued_run_id_from_export_store(
    export_store: dict[str, Any] | None, values: dict[str, Any]
) -> int | None:
    """Run đã nộp chạy ngầm trước đó với cùng tham số (task 54, D3).

    Chống bấm Xuất 2 lần sinh 2 run: export-store lưu run_id + values
    của lần nộp trước; khớp thì dùng lại run đó, request_export dedup
    trả export đang chờ sẵn.
    """
    if not isinstance(export_store, dict):
        return None
    run_id = export_store.get("run_id")
    if run_id is None or export_store.get("values") != values:
        return None
    return int(run_id)


@callback(
    Output("viewer-export-store", "data", allow_duplicate=True),
    Output("viewer-export-status", "children", allow_duplicate=True),
    Output("viewer-export-poll", "disabled", allow_duplicate=True),
    Output("viewer-download", "data", allow_duplicate=True),
    Output("viewer-run-store", "data", allow_duplicate=True),
    Output("viewer-page-store", "data", allow_duplicate=True),
    Output("viewer-export-btn", "loading"),
    Input("viewer-export-btn", "n_clicks"),
    State("viewer-run-store", "data"),
    State("viewer-report-store", "data"),
    State("viewer-tabs", "value"),
    State({"type": "viewer-param", "index": dash.ALL}, "value"),
    State({"type": "viewer-param", "index": dash.ALL}, "id"),
    State("viewer-page-store", "data"),
    State("viewer-export-mode", "checked"),
    State("viewer-export-store", "data"),
    State("viewer-version-store", "data"),
    prevent_initial_call=True,
)
def handle_export_click(
    n_clicks: int | None,
    run_store: dict[str, Any] | None,
    report: dict[str, Any] | int | None,
    template_id: str | None,
    param_values: list[Any] | None,
    param_ids: list[dict[str, Any]] | None,
    page_no: int | None,
    run_bg: bool | None = False,
    export_store: dict[str, Any] | None = None,
    version_store: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], Any, bool, Any, dict[str, Any], int, bool]:
    """Xuất Excel theo điều kiện tìm kiếm hiện tại (không cần xem trước).

    Run hiện tại đúng điều kiện thì xuất lại run đó; khác (hoặc chưa có
    run, hoặc mở từ ?run=) thì tạo run mới từ form rồi xuất.
    - Chế độ "Xuất ngay": tạo + chạy run mới (đếm tổng + tải trang 1)
      rồi xuất — vì vậy bấm Xuất cũng query dữ liệu và grid hiện dữ liệu
      sẽ xuất (task 39).
    - Chế độ "Chạy ngầm" (task 54): chỉ tạo run QUEUED rồi đưa export
      vào hàng đợi luôn — KHÔNG chạy báo cáo trước (worker tự chạy query
      ở nền), grid và run-store giữ nguyên. Bấm lại cùng tham số thì
      dùng lại run đã nộp (export-store lưu run_id + values).
    Giai đoạn chạy báo cáo chưa có % thật (chưa biết tổng dòng) nên chỉ
    hiện loading trên nút; % thật bắt đầu khi worker export chạy.
    """
    if not n_clicks:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None or not report or not template_id:
        raise PreventUpdate
    # Task 70: switch "Chạy ngầm" (checked) thay cho Select mode.
    mode = "background" if run_bg else "now"
    report_id = int(report["id"]) if isinstance(report, dict) else int(report)
    values = _values_from_inputs(param_values, param_ids)
    current = dict(run_store or {})
    page = int(page_no or 1)
    is_semantic = bool(current.get("semantic")) or (
        isinstance(version_store, dict) and str(version_store.get("source_type") or "") == "SEMANTIC_MODEL"
    )
    if is_semantic:
        run_id: int | None = None
        if current.get("semantic") and current.get("values") == values:
            primary = _primary_semantic_tabular_run(current)
            if primary and primary.get("run_id") and (
                str(primary.get("status") or "") == "DONE" or mode == "background"
            ):
                run_id = int(primary["run_id"])
        if run_id is None and mode == "background":
            run_id = _queued_run_id_from_export_store(export_store, values)
            if run_id is None:
                visuals = _list_visuals_safe(ctx, version_store)
                target_vis = next(
                    (
                        v
                        for vt in _TABULAR_VISUAL_TYPES
                        for v in visuals
                        if str(v.get("visual_type") or "").upper() == vt
                    ),
                    visuals[0] if visuals else None,
                )
                if target_vis is None:
                    return (
                        {},
                        notify_error("Báo cáo chưa có visual nào để xuất Excel."),
                        True,
                        dash.no_update,
                        current,
                        page,
                        False,
                    )
                created = create_report_run(
                    ctx,
                    report_id,
                    template_id=int(template_id),
                    values=values,
                    visual_id=int(target_vis["id"]),
                )
                if not created.ok or not isinstance(created.data, dict):
                    return (
                        {},
                        notify_error(created.message or "Không tạo được run."),
                        True,
                        dash.no_update,
                        current,
                        page,
                        False,
                    )
                run_id = int(created.data["id"])
        elif run_id is None:
            vid = int((version_store or {}).get("id") or current.get("version_id") or 0)
            if not vid:
                return (
                    {},
                    notify_error("Không xác định được version báo cáo Studio."),
                    True,
                    dash.no_update,
                    current,
                    page,
                    False,
                )
            new_store, page, err, _loading = _run_semantic_report(ctx, report_id, int(template_id), vid, values)
            if not new_store:
                return (
                    {},
                    err or notify_error("Chạy báo cáo lỗi."),
                    True,
                    dash.no_update,
                    current,
                    page,
                    False,
                )
            primary = _primary_semantic_tabular_run(new_store)
            if primary is None or not primary.get("run_id"):
                return (
                    {},
                    notify_error("Báo cáo không có bảng dữ liệu để xuất Excel."),
                    True,
                    dash.no_update,
                    new_store,
                    page,
                    False,
                )
            if str(primary.get("status") or "") != "DONE":
                return (
                    {},
                    notify_error(str(primary.get("error") or "Chạy bảng dữ liệu lỗi.")),
                    True,
                    dash.no_update,
                    new_store,
                    page,
                    False,
                )
            current = new_store
            run_id = int(primary["run_id"])
    else:
        run_id = current.get("run_id")
    if not is_semantic and (not run_id or current.get("values") != values):
        if (mode or "now") == "background":
            # Task 54: chạy ngầm — vào hàng đợi luôn, không chạy báo cáo
            # trước (không đếm tổng, không tải trang 1). Bấm lại cùng tham
            # số thì dùng lại run đã nộp (export-store, D3).
            run_id = _queued_run_id_from_export_store(export_store, values)
            if run_id is None:
                created = create_report_run(ctx, report_id, template_id=int(template_id), values=values)
                if not created.ok or not isinstance(created.data, dict):
                    return (
                        {},
                        notify_error(created.message or "Không tạo được run."),
                        True,
                        dash.no_update,
                        current,
                        page,
                        False,
                    )
                run_id = int(created.data["id"])
            res = request_export(ctx, int(run_id), "XLSX")
            if not res.ok or not isinstance(res.data, dict):
                return {}, notify_error(res.message or "Không tạo được export."), True, dash.no_update, current, page, False
            export = res.data
            return (
                {"export_id": export["id"], "run_id": int(run_id), "values": values},
                _background_status(export),
                True,
                dash.no_update,
                current,
                page,
                False,
            )
        created = create_report_run(ctx, report_id, template_id=int(template_id), values=values)
        if not created.ok or not isinstance(created.data, dict):
            return (
                {},
                notify_error(created.message or "Không tạo được run."),
                True,
                dash.no_update,
                current,
                page,
                False,
            )
        run_id = int(created.data["id"])
        executed = execute_report_run(ctx, run_id)
        if not executed.ok or not isinstance(executed.data, dict):
            return {}, notify_error(executed.message or "Chạy báo cáo lỗi."), True, dash.no_update, current, page, False
        run = executed.data.get("run") or {}
        if run.get("status") != "DONE":
            detail = run.get("error_message") or "Run lỗi, chưa rõ nguyên nhân."
            return {}, notify_error(f"Chạy báo cáo lỗi: {detail}"), True, dash.no_update, current, page, False
        total = int(executed.data.get("total") or 0)
        current = {
            "run_id": run_id,
            "template_id": int(template_id),
            "report_id": report_id,
            "version_id": int(created.data["version_id"]),
            "total": total,
            "total_pages": _total_pages(total, 50),
            "values": values,
        }
        page = 1
    if run_id is None:
        return {}, notify_error("Không xác định được lần chạy để xuất Excel."), True, dash.no_update, current, page, False
    final_run_id = int(run_id)
    res = request_export(ctx, final_run_id, "XLSX")
    if not res.ok or not isinstance(res.data, dict):
        return {}, notify_error(res.message or "Không tạo được export."), True, dash.no_update, current, page, False
    export = res.data
    if (mode or "now") == "background":
        return (
            {"export_id": export["id"], "run_id": final_run_id, "values": values},
            _background_status(export),
            True,
            dash.no_update,
            current,
            page,
            False,
        )
    if export["status"] == "DONE":
        download, status = _auto_download(ctx, int(export["id"]))
        return (
            {"export_id": export["id"]},
            status,
            True,
            download,
            current,
            page,
            False,
        )
    return (
        {"export_id": export["id"]},
        _export_progress(
            int(export.get("progress_pct") or 0), str(export.get("progress_step") or "Đã đưa vào hàng đợi export…")
        ),
        False,
        dash.no_update,
        current,
        page,
        False,
    )


@callback(
    Output("viewer-export-store", "data", allow_duplicate=True),
    Output("viewer-export-status", "children", allow_duplicate=True),
    Output("viewer-export-poll", "disabled", allow_duplicate=True),
    Output("viewer-download", "data", allow_duplicate=True),
    Input({"type": "viewer-chart-export-btn", "visual_id": dash.ALL}, "n_clicks"),
    State({"type": "viewer-chart-export-btn", "visual_id": dash.ALL}, "id"),
    State("viewer-run-store", "data"),
    State("viewer-report-store", "data"),
    State("viewer-tabs", "value"),
    State({"type": "viewer-param", "index": dash.ALL}, "value"),
    State({"type": "viewer-param", "index": dash.ALL}, "id"),
    State("viewer-export-mode", "checked"),
    prevent_initial_call=True,
)
def handle_chart_export_click(
    n_clicks_list: list[int | None] | None,
    btn_ids: list[dict[str, Any]] | None,
    run_store: dict[str, Any] | None,
    report: dict[str, Any] | int | None,
    template_id: str | None,
    param_values: list[Any] | None,
    param_ids: list[dict[str, Any]] | None,
    run_bg: bool | None = False,
) -> tuple[dict[str, Any], Any, bool, Any]:
    """Xuất Excel riêng cho từng biểu đồ (BAR/LINE) theo nút trong Modal hoặc thẻ Chart."""
    if not n_clicks_list or not any(n and int(n) > 0 for n in n_clicks_list):
        raise PreventUpdate
    trig_vid: int | None = None
    try:
        trig = dash.ctx.triggered_id
        if isinstance(trig, dict) and trig.get("visual_id"):
            trig_vid = int(trig["visual_id"])
    except Exception:
        trig = None
    if trig_vid is None:
        for n, bid in zip(n_clicks_list, btn_ids or [], strict=False):
            if n and int(n) > 0 and isinstance(bid, dict) and bid.get("visual_id"):
                trig_vid = int(bid["visual_id"])
                break
    else:
        matched_clicks = next(
            (n for n, bid in zip(n_clicks_list, btn_ids or [], strict=False)
             if isinstance(bid, dict) and int(bid.get("visual_id") or 0) == trig_vid),
            None,
        )
        if not matched_clicks or int(matched_clicks) <= 0:
            raise PreventUpdate
    if trig_vid is None:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None or not report or not template_id:
        raise PreventUpdate

    mode = "background" if run_bg else "now"
    report_id = int(report["id"]) if isinstance(report, dict) else int(report)
    values = _values_from_inputs(param_values, param_ids)
    current = dict(run_store or {})

    chart_run_id: int | None = None
    if current.get("semantic") and current.get("values") == values:
        entry = next(
            (
                r for r in (current.get("runs") or [])
                if isinstance(r, dict) and int(r.get("visual_id") or 0) == trig_vid
            ),
            None,
        )
        if entry and entry.get("run_id") and (str(entry.get("status") or "") == "DONE" or mode == "background"):
            chart_run_id = int(entry["run_id"])
    if chart_run_id is None:
        created = create_report_run(
            ctx,
            report_id,
            template_id=int(template_id),
            values=values,
            visual_id=trig_vid,
        )
        if not created.ok or not isinstance(created.data, dict):
            return {}, notify_error(created.message or "Không tạo được run biểu đồ."), True, dash.no_update
        chart_run_id = int(created.data["id"])
        if mode != "background":
            executed = execute_report_run(ctx, chart_run_id, page_size=50)
            if not executed.ok or not isinstance(executed.data, dict):
                return {}, notify_error(executed.message or "Chạy biểu đồ lỗi."), True, dash.no_update
            run_row = executed.data.get("run") or {}
            if str(run_row.get("status") or "") != "DONE":
                return {}, notify_error(str(run_row.get("error_message") or "Chạy biểu đồ lỗi.")), True, dash.no_update

    res = request_export(ctx, chart_run_id, "XLSX")
    if not res.ok or not isinstance(res.data, dict):
        return {}, notify_error(res.message or "Không tạo được export biểu đồ."), True, dash.no_update
    export = res.data
    if mode == "background":
        return {"export_id": export["id"], "run_id": chart_run_id, "values": values}, _background_status(export), True, dash.no_update
    if export["status"] == "DONE":
        download, status = _auto_download(ctx, int(export["id"]))
        return {"export_id": export["id"], "run_id": chart_run_id}, status, True, download
    return (
        {"export_id": export["id"], "run_id": chart_run_id},
        _export_progress(
            int(export.get("progress_pct") or 0),
            str(export.get("progress_step") or "Đang đưa biểu đồ vào hàng đợi xuất Excel…"),
        ),
        False,
        dash.no_update,
    )


@callback(
    Output("viewer-chart-modal-export-status", "children"),
    Output("viewer-matrix-modal-export-status", "children"),
    Output("viewer-kpi-modal-export-status", "children"),
    Input("viewer-export-status", "children"),
    prevent_initial_call=True,
)
def sync_chart_modal_export_status(status_children: Any) -> tuple[Any, Any, Any]:
    """Phản chiếu trạng thái/tiến trình xuất Excel vào bên trong các Modal visual đang mở."""
    return status_children, status_children, status_children


@callback(
    Output("viewer-export-status", "children", allow_duplicate=True),
    Output("viewer-export-poll", "disabled", allow_duplicate=True),
    Output("viewer-download", "data", allow_duplicate=True),
    Input("viewer-export-poll", "n_intervals"),
    State("viewer-export-store", "data"),
    prevent_initial_call=True,
)
def handle_export_poll(_n: int | None, export_store: dict[str, Any] | None) -> tuple[Any, bool, Any]:
    """Poll trạng thái export mỗi 2s: % thật + bước, DONE thì tự tải file."""
    if not export_store or not export_store.get("export_id"):
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    res = get_export(ctx, int(export_store["export_id"]))
    if not res.ok or not isinstance(res.data, dict):
        return notify_error(res.message or "Không kiểm tra được export."), True, dash.no_update
    status = res.data["status"]
    if status == "DONE":
        download, status_text = _auto_download(ctx, int(export_store["export_id"]))
        return status_text, True, download
    if status == "FAILED":
        return (
            notify_error(res.data.get("error_message") or "Export lỗi."),
            True,
            dash.no_update,
        )
    return (
        _export_progress(
            int(res.data.get("progress_pct") or 0),
            str(res.data.get("progress_step") or "Đang xuất file…"),
        ),
        False,
        dash.no_update,
    )


def _render_sql_field(label: str, text: str) -> Any:
    """Một mục trong tab SQL thực hiện: tiêu đề + khối mono (theo mẫu
    nhánh cổ điển của handle_sql_tab_render)."""
    return html.Div(
        [
            dmc.Title(label, order=5, size="sm", mt="sm"),
            html.Pre(
                text,
                className="rh-code viewer-sql-pre",
            ),
        ]
    )


@callback(
    Output("viewer-sql-container", "children"),
    Input("viewer-run-store", "data"),
    Input("viewer-page-store", "data"),
    Input("viewer-page-size", "value"),
    prevent_initial_call=True,
)
def handle_sql_tab_render(
    run_store: dict[str, Any] | None,
    page_no: int | None = 1,
    page_size: int | str | None = "50",
) -> Any:
    """Render tab SQL thực hiện (chỉ ADMIN — service get_run_sql chặn).

    Tab chỉ xuất hiện trong layout khi ADMIN nên đường thường không tới
    đây; callback vẫn chặn lại để không rò rỉ SQL qua store.

    Báo cáo Studio: 1 mục cho mỗi visual (SQL gốc + COUNT + câu phân trang
    + tên bind + RLS/tables — không lộ giá trị bind).
    """
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    cur_page = max(1, int(page_no or 1))
    cur_size = int(page_size or 50)
    if run_store and run_store.get("semantic"):
        sections: list[Any] = []
        for entry in run_store.get("runs") or []:
            code = str(entry.get("visual_code") or "")
            if not entry.get("run_id"):
                continue
            res = get_run_sql(ctx, int(entry["run_id"]), page=cur_page, page_size=cur_size)
            if not res.ok or not isinstance(res.data, dict):
                sections.append(
                    alert_box(
                        f"Visual {code}: không lấy được SQL.",
                        res.message or "",
                        tone="crit",
                    )
                )
                continue
            d = res.data
            eff_page = int(d.get("page") or cur_page)
            eff_size = int(d.get("page_size") or cur_size)
            sections.append(
                dmc.Paper(
                    [
                        dmc.Text(f"Visual {code} — {entry.get('title') or ''}", fw=600, size="sm"),
                        _render_sql_field("Câu truy vấn đã biên dịch", str(d.get("sql_text") or "")),
                        _render_sql_field("Câu COUNT", str(d.get("count_sql") or "")),
                        _render_sql_field(
                            f"Câu phân trang (trang {eff_page}, {eff_size} dòng)",
                            str(d.get("paged_sql") or ""),
                        ),
                        _render_sql_field(
                            "Binds (chỉ tên, không lộ giá trị)",
                            ", ".join(str(b) for b in d.get("bind_names") or []) or "(không có)",
                        ),
                        _render_sql_field(
                            "RLS áp dụng / Bảng dùng",
                            f"RLS: {'có' if d.get('rls_applied') else 'không'} — "
                            f"{', '.join(str(t) for t in d.get('tables_used') or [])}",
                        ),
                    ],
                    withBorder=True,
                    radius="sm",
                    p="sm",
                )
            )
        if not sections:
            return empty_state(
                "Chưa chạy báo cáo.",
                "Bấm Xem báo cáo để xem SQL đã thực hiện.",
            )
        if len(sections) == 1:
            return sections[0]
        return dmc.Stack(sections, gap="md")
    if not run_store or not run_store.get("run_id"):
        return empty_state(
            "Chưa chạy báo cáo.",
            "Bấm Xem báo cáo để xem SQL đã thực hiện.",
        )
    res = get_run_sql(ctx, int(run_store["run_id"]), page=cur_page, page_size=cur_size)
    if not res.ok or not isinstance(res.data, dict):
        return alert_box(res.message or "Không xem được SQL.", tone="crit")
    data = res.data
    binds_text = (
        "\n".join(f"{key} = {value!r}" for key, value in (data.get("binds") or {}).items()) or "(không có bind)"
    )
    children: list[Any] = [
        dmc.Title("Câu truy vấn", order=5, size="sm"),
        html.Pre(
            str(data.get("sql_text") or ""),
            className="rh-code viewer-sql-pre",
        ),
        dmc.Title("Binds", order=5, size="sm", mt="sm"),
        html.Pre(
            binds_text,
            className="rh-code viewer-sql-pre",
        ),
    ]
    if data.get("warning"):
        children.append(alert_box(str(data["warning"]), tone="warn"))
    children.extend(
        [
            dmc.Title("Câu COUNT", order=5, size="sm", mt="sm"),
            html.Pre(
                str(data.get("count_sql") or ""),
                className="rh-code viewer-sql-pre",
            ),
            dmc.Title(f"Câu phân trang (trang {cur_page}, {cur_size} dòng)", order=5, size="sm", mt="sm"),
            html.Pre(
                str(data.get("paged_sql") or ""),
                className="rh-code viewer-sql-pre",
            ),
        ]
    )
    return dmc.Stack(children, gap="xs")


# ─── Clientside callbacks cho Tabulator + Saved View Toolbar (/reports) ────

clientside_callback(
    """
    function(payload) {
        if (!payload || !payload.columns) return "";
        function mountTabulator() {
            var container = document.getElementById("viewer-tabulator-table");
            if (container && window.viewerTabulator && window.viewerTabulator.init) {
                var initFn = function() {
                    window.viewerTabulator.init("viewer-tabulator-table", payload);
                };
                if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
                    window.reconLazy.ensureTabulator().then(initFn).catch(function(err) {
                        console.error("[report_viewer] Không tải được Tabulator:", err);
                    });
                } else {
                    initFn();
                }
            } else {
                setTimeout(mountTabulator, 80);
            }
        }
        setTimeout(mountTabulator, 30);
        return "";
    }
    """,
    Output("viewer-tabulator-dummy-output", "children"),
    Input("viewer-tabulator-ready-data", "data"),
)

clientside_callback(
    """
    function(payload) {
        if (!payload || !payload.columns) return "";
        var tries = 0;
        function mountModalTabulator() {
            var container = document.getElementById("viewer-modal-tabulator-table");
            if (container && container.offsetParent !== null && container.clientWidth > 0 && window.viewerTabulator && window.viewerTabulator.init) {
                var initFn = function() {
                    window.viewerTabulator.init("viewer-modal-tabulator-table", payload);
                };
                if (window.reconLazy && typeof window.reconLazy.ensureTabulator === "function") {
                    window.reconLazy.ensureTabulator().then(initFn).catch(function(err) {
                        console.error("[report_viewer] Không tải được Tabulator modal:", err);
                    });
                } else {
                    initFn();
                }
            } else if (tries < 30) {
                tries += 1;
                setTimeout(mountModalTabulator, 60);
            }
        }
        setTimeout(mountModalTabulator, 40);
        return "";
    }
    """,
    Output("viewer-modal-tabulator-dummy-output", "children"),
    Input("viewer-modal-tabulator-ready-data", "data"),
)

clientside_callback(
    """
    function(children) {
        var hasTab = false;
        if (children) {
            try {
                hasTab = JSON.stringify(children).indexOf("viewer-tabulator-table") !== -1;
            } catch (e) {}
        }
        if (!hasTab && document.getElementById("viewer-tabulator-table")) {
            hasTab = true;
        }
        return hasTab ? {} : {"display": "none"};
    }
    """,
    Output("viewer-saved-view-bar", "style"),
    Input("viewer-result-container", "children"),
)

clientside_callback(
    """
    function(n_clicks) {
        if (n_clicks && window.viewerTabulator) {
            window.viewerTabulator.saveCurrentView();
        }
        return "";
    }
    """,
    Output("viewer-grid-notification", "children", allow_duplicate=True),
    Input("viewer-tv-save-view", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        var nu = window.dash_clientside.no_update;
        if (!n_clicks) return [nu, nu, nu, nu];
        return [true, "", null, false];
    }
    """,
    Output("viewer-save-view-modal", "opened"),
    Output("viewer-new-view-name", "value"),
    Output("viewer-new-view-name", "error"),
    Output("viewer-new-view-default", "checked"),
    Input("viewer-tv-save-as-view", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) return window.dash_clientside.no_update;
        return false;
    }
    """,
    Output("viewer-save-view-modal", "opened", allow_duplicate=True),
    Input("viewer-cancel-save-view-btn", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, name, isDefault) {
        var nu = window.dash_clientside.no_update;
        if (!n_clicks) return [nu, nu];
        var vName = (name || "").trim();
        if (!vName) {
            return [true, "Vui lòng nhập tên cho Template / View."];
        }
        if (window.viewerTabulator && window.viewerTabulator.saveNewView) {
            window.viewerTabulator.saveNewView(vName, !!isDefault);
        }
        return [false, null];
    }
    """,
    Output("viewer-save-view-modal", "opened", allow_duplicate=True),
    Output("viewer-new-view-name", "error", allow_duplicate=True),
    Input("viewer-confirm-save-view-btn", "n_clicks"),
    State("viewer-new-view-name", "value"),
    State("viewer-new-view-default", "checked"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, viewId) {
        if (n_clicks && window.viewerTabulator) {
            window.viewerTabulator.setDefaultView(viewId || "default");
        }
        return "";
    }
    """,
    Output("viewer-grid-notification", "children", allow_duplicate=True),
    Input("viewer-tv-set-default", "n_clicks"),
    State("viewer-view-select", "value"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (n_clicks && window.viewerTabulator) {
            window.viewerTabulator.resetToDefault();
        }
        return "";
    }
    """,
    Output("viewer-grid-notification", "children", allow_duplicate=True),
    Input("viewer-tv-reset-default", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, viewId) {
        if (!n_clicks) return window.dash_clientside.no_update;
        var activeId = (window.viewerTabulator && window.viewerTabulator.activeViewId)
            ? window.viewerTabulator.activeViewId
            : viewId;
        if (!activeId || activeId === "default") {
            if (window.viewerTabulator && window.viewerTabulator.showStatusNotification) {
                window.viewerTabulator.showStatusNotification("Không thể xóa View mặc định hệ thống.");
            }
            return false;
        }
        return true;
    }
    """,
    Output("viewer-delete-view-modal", "opened"),
    Input("viewer-tv-delete-view", "n_clicks"),
    State("viewer-view-select", "value"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks) {
        if (!n_clicks) return window.dash_clientside.no_update;
        return false;
    }
    """,
    Output("viewer-delete-view-modal", "opened", allow_duplicate=True),
    Input("viewer-cancel-delete-view-btn", "n_clicks"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(n_clicks, viewId) {
        if (!n_clicks) return window.dash_clientside.no_update;
        var activeId = (window.viewerTabulator && window.viewerTabulator.activeViewId)
            ? window.viewerTabulator.activeViewId
            : viewId;
        if (window.viewerTabulator && window.viewerTabulator.deleteView) {
            window.viewerTabulator.deleteView(activeId);
        }
        return false;
    }
    """,
    Output("viewer-delete-view-modal", "opened", allow_duplicate=True),
    Input("viewer-confirm-delete-view-btn", "n_clicks"),
    State("viewer-view-select", "value"),
    prevent_initial_call=True,
)

clientside_callback(
    """
    function(viewId) {
        if (viewId && window.viewerTabulator) {
            window.viewerTabulator.applyView(viewId);
        }
        return "";
    }
    """,
    Output("viewer-grid-notification", "children", allow_duplicate=True),
    Input("viewer-view-select", "value"),
    prevent_initial_call=True,
)
