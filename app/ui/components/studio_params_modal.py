"""Component & Pure Helpers cho Modal Cấu hình Tham số, LOV & Layout 12 cột của Report Studio — Bước 4 Task 111.

Đồng bộ đầy đủ khả năng thiết lập của /report-admin/<id> (Bước 3 — Tham số & LOV):
- Cột trái (Master): Bảng tham số đầy đủ thuộc tính + Canvas 12 cột (Hàng, Cột, kiểm tra vượt 12 cột, Tự xếp layout).
- Cột phải (Detail): Setup LOV cho tham số đang chọn (NONE, SHARED kiểu Oracle APEX, STATIC, SQL có chọn Data Source, LOOKUP).
"""

from __future__ import annotations

import copy
from typing import Any

import dash_mantine_components as dmc
from dash import dcc, html
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.services.data_source import options_data_sources
from app.services.lookup import list_lookup_types
from app.services.shared_lov import options_shared_lovs
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.empty_state import empty_state
from app.ui.components.lov_helpers import format_static_lov_text, parse_static_lov_text

PARAM_OPERATOR_OPTIONS = [
    {"label": "= (Bằng)", "value": "="},
    {"label": "IN (Danh sách)", "value": "IN"},
    {"label": "BETWEEN (Khoảng)", "value": "BETWEEN"},
    {"label": ">= (Từ)", "value": ">="},
    {"label": "<= (Đến)", "value": "<="},
    {"label": "LIKE (Bắt đầu)", "value": "LIKE_PREFIX"},
    {"label": "IS NULL", "value": "IS_NULL"},
]

PARAM_DATA_TYPE_OPTIONS = [
    {"label": "STRING", "value": "STRING"},
    {"label": "NUMBER", "value": "NUMBER"},
    {"label": "DATE", "value": "DATE"},
    {"label": "DATETIME", "value": "DATETIME"},
    {"label": "BOOLEAN", "value": "BOOLEAN"},
]

PARAM_CONTROL_TYPE_OPTIONS = [
    {"label": "TEXT", "value": "TEXT"},
    {"label": "NUMBER", "value": "NUMBER"},
    {"label": "DATE", "value": "DATE"},
    {"label": "DATE_RANGE", "value": "DATE_RANGE"},
    {"label": "SELECT", "value": "SELECT"},
    {"label": "MULTI_SELECT", "value": "MULTI_SELECT"},
]

PARAM_DEFAULT_TYPE_OPTIONS = [
    {"label": "Không", "value": "NONE"},
    {"label": "Cố định", "value": "STATIC"},
    {"label": "Hôm nay", "value": "TODAY"},
    {"label": "Dòng đầu LOV", "value": "FIRST_LOV"},
]

PARAM_LOV_TYPE_OPTIONS = [
    {"label": "NONE — Không dùng LOV", "value": "NONE"},
    {"label": "SHARED — Dùng Shared LOV (Thư viện dùng chung)", "value": "SHARED"},
    {"label": "STATIC — Danh sách tĩnh (value|label)", "value": "STATIC"},
    {"label": "SQL — Truy vấn SQL trên Data Source", "value": "SQL"},
    {"label": "LOOKUP — Danh mục hệ thống (/lookups)", "value": "LOOKUP"},
]


def compute_param_layout_violations(params: list[dict[str, Any]]) -> list[dict[str, int]]:
    """Kiểm tra tổng GRID_SPAN từng hàng của các tham số hiển thị (tối đa 12 cột/hàng)."""
    by_row: dict[int, int] = {}
    for p in params:
        if not p.get("is_visible", True):
            continue
        r = max(1, int(p.get("display_row") or 1))
        span = min(12, max(1, int(p.get("grid_span") or 6)))
        by_row[r] = by_row.get(r, 0) + span
    return [
        {"row": r, "total": total}
        for r, total in sorted(by_row.items())
        if total > 12
    ]


def auto_layout_studio_params(params: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tự xếp các tham số đang hiển thị vào các hàng sao cho tổng mỗi hàng <= 12 cột."""
    out = copy.deepcopy(params)
    ordered = sorted(
        enumerate(out),
        key=lambda pair: (int(pair[1].get("display_row") or 1), int(pair[1].get("display_order") or 0), pair[0]),
    )
    row_no = 1
    row_total = 0
    pos = 0
    for _idx, p in ordered:
        if not p.get("is_visible", True):
            continue
        span = min(12, max(1, int(p.get("grid_span") or 6)))
        p["grid_span"] = span
        if row_total + span > 12 and row_total > 0:
            row_no += 1
            row_total = 0
            pos = 0
        row_total += span
        pos += 1
        p["display_row"] = row_no
        p["display_order"] = pos * 10
    return out


def sync_studio_params_from_inputs(
    params: list[dict[str, Any]],
    *,
    label_ids: list[dict[str, Any]] | None = None,
    labels: list[str | None] | None = None,
    fcols: list[str | None] | None = None,
    ops: list[str | None] | None = None,
    dtypes: list[str | None] | None = None,
    ctypes: list[str | None] | None = None,
    vis_list: list[bool | None] | None = None,
    req_list: list[bool | None] | None = None,
    deftypes: list[str | None] | None = None,
    defvals: list[str | None] | None = None,
    orders: list[int | float | None] | None = None,
    row_ids: list[dict[str, Any]] | None = None,
    rows: list[int | float | None] | None = None,
    spans: list[int | float | None] | None = None,
) -> list[dict[str, Any]]:
    """Đồng bộ các giá trị người dùng đang sửa trên bảng & canvas 12 cột vào danh sách params."""
    out = copy.deepcopy(params)
    by_code = {str(p.get("code") or ""): p for p in out}

    if label_ids:
        for i, id_dict in enumerate(label_ids):
            code = str((id_dict or {}).get("code") or "")
            target = by_code.get(code)
            if target is None:
                continue
            if labels is not None and i < len(labels) and labels[i] is not None:
                clean_lbl = str(labels[i]).strip()
                if clean_lbl:
                    target["label"] = clean_lbl
            if fcols is not None and i < len(fcols):
                target["filter_column"] = (str(fcols[i]).strip() if fcols[i] else None)
            if ops is not None and i < len(ops) and ops[i]:
                new_op = str(ops[i]).upper()
                target["filter_operator"] = new_op
                lov_t = str((target.get("lov") or {}).get("lov_type") or "NONE")
                if new_op == "IN" and lov_t != "NONE":
                    target["control_type"] = "MULTI_SELECT"
            if dtypes is not None and i < len(dtypes) and dtypes[i]:
                target["data_type"] = str(dtypes[i]).upper()
            if ctypes is not None and i < len(ctypes) and ctypes[i]:
                new_ct = str(ctypes[i]).upper()
                # Không cho phép giữ SELECT/MULTI_SELECT nếu chưa có LOV (sẽ bị chặn lúc lưu)
                lov_t = str((target.get("lov") or {}).get("lov_type") or "NONE")
                if new_ct not in ("SELECT", "MULTI_SELECT") or lov_t != "NONE":
                    target["control_type"] = new_ct
            if vis_list is not None and i < len(vis_list) and vis_list[i] is not None:
                target["is_visible"] = bool(vis_list[i])
            if req_list is not None and i < len(req_list) and req_list[i] is not None:
                target["required"] = bool(req_list[i])
            if deftypes is not None and i < len(deftypes) and deftypes[i]:
                target["default_type"] = str(deftypes[i]).upper()
            if defvals is not None and i < len(defvals):
                raw_dv = str(defvals[i]).strip() if defvals[i] is not None else ""
                target["default_value"] = raw_dv or None
            if orders is not None and i < len(orders):
                raw_ord = orders[i]
                if raw_ord is not None:
                    try:
                        target["display_order"] = max(0, int(raw_ord))
                    except (TypeError, ValueError):
                        pass

    if row_ids:
        for i, rid_dict in enumerate(row_ids):
            code = str((rid_dict or {}).get("code") or "")
            target = by_code.get(code)
            if target is None:
                continue
            if rows is not None and i < len(rows):
                raw_row = rows[i]
                if raw_row is not None:
                    try:
                        target["display_row"] = max(1, int(raw_row))
                    except (TypeError, ValueError):
                        pass
            if spans is not None and i < len(spans):
                raw_span = spans[i]
                if raw_span is not None:
                    try:
                        target["grid_span"] = min(12, max(1, int(raw_span)))
                    except (TypeError, ValueError):
                        pass
    return out


def reorder_studio_param_card(
    params: list[dict[str, Any]],
    *,
    from_code: str,
    to_code: str | None = None,
    to_row: int | None = None,
) -> list[dict[str, Any]]:
    """Di chuyển card tham số trên Canvas 12 cột bằng kéo thả (cùng hàng hoặc sang hàng khác)."""
    out = copy.deepcopy(params)
    moved = next((p for p in out if str(p.get("code") or "") == str(from_code)), None)
    if moved is None:
        return params
    if to_code and str(to_code) == str(from_code):
        return params

    old_row = max(1, int(moved.get("display_row") or 1))
    target_param = (
        next((p for p in out if str(p.get("code") or "") == str(to_code)), None)
        if to_code
        else None
    )
    if target_param is not None:
        dest_row = max(1, int(target_param.get("display_row") or 1))
    elif to_row is not None:
        dest_row = max(1, int(to_row))
    else:
        return params

    def _ordered_row(row_no: int) -> list[dict[str, Any]]:
        indexed = [
            (i, p)
            for i, p in enumerate(out)
            if p.get("is_visible", True) and max(1, int(p.get("display_row") or 1)) == row_no
        ]
        indexed.sort(key=lambda pair: (int(pair[1].get("display_order") or 0), pair[0]))
        return [pair[1] for pair in indexed]

    dest_ordered = _ordered_row(dest_row)
    target_idx = (
        next((idx for idx, p in enumerate(dest_ordered) if str(p.get("code") or "") == str(to_code)), None)
        if target_param is not None
        else None
    )

    dest_without_moved = [p for p in dest_ordered if str(p.get("code") or "") != str(from_code)]
    if target_idx is not None:
        insert_at = max(0, min(len(dest_without_moved), target_idx))
        dest_without_moved.insert(insert_at, moved)
    else:
        dest_without_moved.append(moved)

    moved["display_row"] = dest_row
    for idx, item in enumerate(dest_without_moved):
        item["display_order"] = (idx + 1) * 10

    if old_row != dest_row:
        old_ordered = [p for p in _ordered_row(old_row) if str(p.get("code") or "") != str(from_code)]
        for idx, item in enumerate(old_ordered):
            item["display_order"] = (idx + 1) * 10

    out.sort(key=lambda p: (max(1, int(p.get("display_row") or 1)), int(p.get("display_order") or 0)))
    return out


def apply_lov_to_studio_param(
    params: list[dict[str, Any]],
    *,
    target_code: str,
    lov_type: str | None,
    shared_lov_id: int | str | None,
    ds_id: int | str | None,
    sql_text: str | None,
    lookup_type: str | None,
    static_text: str | None,
    cache_seconds: int | None = 300,
    max_rows: int | None = 5000,
    shared_lov_meta: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Gán cấu hình LOV vào tham số đang chọn và tự động đồng bộ control_type."""
    out = copy.deepcopy(params)
    target = next((p for p in out if str(p.get("code") or "") == str(target_code)), None)
    if target is None:
        return params, "Không tìm thấy tham số đang chọn."

    t = str(lov_type or "NONE").upper()
    cache_val = max(0, min(3600, int(cache_seconds if cache_seconds is not None else 300)))
    max_val = max(1, min(5000, int(max_rows or 5000)))

    if t == "NONE":
        target["lov"] = {"lov_type": "NONE"}
        if str(target.get("control_type") or "") in ("SELECT", "MULTI_SELECT"):
            dtype = str(target.get("data_type") or "STRING")
            if dtype in ("DATE", "DATETIME"):
                target["control_type"] = (
                    "DATE_RANGE" if target.get("filter_operator") == "BETWEEN" else "DATE"
                )
            elif dtype == "NUMBER":
                target["control_type"] = "NUMBER"
            else:
                target["control_type"] = "TEXT"
        if str(target.get("default_type") or "") == "FIRST_LOV":
            target["default_type"] = "NONE"
        return out, None

    if t == "SHARED":
        if shared_lov_id in (None, ""):
            return params, "Vui lòng chọn một Shared LOV từ thư viện."
        sid = int(shared_lov_id)
        target["lov"] = {
            "lov_type": "SHARED",
            "shared_lov_id": sid,
            "cache_seconds": cache_val,
            "max_rows": max_val,
            "shared_lov": shared_lov_meta,
        }
    elif t == "STATIC":
        items = parse_static_lov_text(static_text)
        if not items:
            return params, "LOV STATIC cần nhập ít nhất 1 dòng value|label."
        target["lov"] = {
            "lov_type": "STATIC",
            "static_json": items,
            "cache_seconds": cache_val,
            "max_rows": max_val,
        }
    elif t == "SQL":
        clean_sql = (sql_text or "").strip()
        if ds_id in (None, "") or not clean_sql:
            return params, "LOV SQL cần chọn Data Source và nhập câu lệnh SELECT."
        target["lov"] = {
            "lov_type": "SQL",
            "data_source_id": int(ds_id),
            "sql_text": clean_sql,
            "cache_seconds": cache_val,
            "max_rows": max_val,
        }
    elif t == "LOOKUP":
        clean_lk = (lookup_type or "").strip()
        if not clean_lk:
            return params, "LOV LOOKUP cần chọn một Lookup Type."
        target["lov"] = {
            "lov_type": "LOOKUP",
            "lookup_type": clean_lk,
            "cache_seconds": cache_val,
            "max_rows": max_val,
        }
    else:
        return params, f"Loại LOV {t} không hợp lệ."

    # Tự động chuyển sang MULTI_SELECT nếu toán tử IN, ngược lại SELECT nếu đang TEXT/NUMBER.
    cur_ctl = str(target.get("control_type") or "TEXT")
    op = str(target.get("filter_operator") or "=").upper()
    if op == "IN":
        target["control_type"] = "MULTI_SELECT"
    elif cur_ctl not in ("SELECT", "MULTI_SELECT"):
        target["control_type"] = "SELECT"
    return out, None


def _model_field_code_options(bundle: dict[str, Any]) -> list[dict[str, str]]:
    opts: list[dict[str, str]] = []
    seen: set[str] = set()
    for tbl in bundle.get("tables") or []:
        alias = str(tbl.get("alias") or tbl.get("source_object") or "")
        for fld in tbl.get("fields") or []:
            if not fld.get("is_visible", True) or str(fld.get("field_role") or "") == "HIDDEN":
                continue
            fcode = str(fld.get("field_code") or "").upper()
            if not fcode or fcode in seen:
                continue
            seen.add(fcode)
            dname = str(fld.get("display_name") or fcode)
            opts.append({"label": f"{fcode} — {dname} ({alias})", "value": fcode})
    return opts


def _render_canvas_12col(
    params: list[dict[str, Any]],
    violations: list[dict[str, int]],
    *,
    is_editable: bool,
) -> Any:
    visible = [p for p in params if p.get("is_visible", True)]
    if not visible:
        return empty_state(
            "Chưa có tham số hiển thị trên thanh lọc.",
            "Thêm tham số hoặc bật cột Hiện ở bảng trên.",
        )

    rows_map: dict[int, list[dict[str, Any]]] = {}
    for p in sorted(
        visible,
        key=lambda x: (int(x.get("display_row") or 1), int(x.get("display_order") or 0)),
    ):
        r = max(1, int(p.get("display_row") or 1))
        rows_map.setdefault(r, []).append(p)

    violation_rows = {v["row"] for v in violations}
    sections: list[Any] = []
    for r in sorted(rows_map.keys()):
        p_list = rows_map[r]
        total_span = sum(min(12, max(1, int(p.get("grid_span") or 6))) for p in p_list)
        is_over = total_span > 12 or r in violation_rows
        badge = (
            dmc.Badge(f"Vượt {total_span - 12} cột", color="red", variant="light", size="xs")
            if is_over
            else dmc.Badge(f"{total_span}/12 Hợp lệ", color="green", variant="light", size="xs")
        )
        cards: list[Any] = []
        for p in p_list:
            code = str(p.get("code") or "")
            span = min(12, max(1, int(p.get("grid_span") or 6)))
            dtype = str(p.get("data_type") or "STRING")
            ctype = str(p.get("control_type") or "TEXT")
            lov_t = str((p.get("lov") or {}).get("lov_type") or "NONE")
            if ctype == "DATE_RANGE":
                ph = "Từ ngày … Đến ngày …"
            elif dtype in ("DATE", "DATETIME"):
                ph = "Chọn ngày…"
            elif ctype in ("SELECT", "MULTI_SELECT") or lov_t != "NONE":
                ph = "Chọn giá trị (LOV) ▾"
            else:
                ph = f"Nhập {str(p.get('label') or code).lower()}…"

            cards.append(
                html.Div(
                    className="rs-pmodal-canvas-card",
                    style={"gridColumn": f"span {span}"},
                    **{
                        "draggable": "true" if is_editable else "false",
                        "data-param-code": code,
                        "data-row": str(r),
                    },  # type: ignore[arg-type]
                    children=[
                        dmc.Group(
                            [
                                dmc.Group(
                                    [
                                        html.Span(
                                            "⋮⋮",
                                            className="rs-pmodal-drag-handle",
                                            title="Kéo để di chuyển vị trí tham số",
                                        ),
                                        dmc.Text(
                                            f"{p.get('label') or code}{' *' if p.get('required') else ''}",
                                            size="xs",
                                            fw=600,
                                            truncate="end",
                                        ),
                                    ],
                                    gap=4,
                                    wrap="nowrap",
                                    style={"minWidth": 0, "flex": 1},
                                ),
                                dmc.Badge(f"{span}/12", size="xs", variant="light", color="blue", style={"flexShrink": 0}),
                            ],
                            justify="space-between",
                            gap=4,
                            wrap="nowrap",
                            mb=4,
                        ),
                        html.Div(ph, className="rs-pmodal-placeholder"),
                        html.Div(
                            [
                                dmc.Group(
                                    [
                                        dmc.Text("Hàng", size="xs", c="dimmed", className="rs-pmodal-ctrl-lbl"),
                                        dmc.NumberInput(
                                            id={"type": "rs-pm-row", "code": code},
                                            value=r,
                                            min=1,
                                            max=20,
                                            size="xs",
                                            w=46,
                                            disabled=not is_editable,
                                        ),
                                    ],
                                    gap=3,
                                    wrap="nowrap",
                                    align="center",
                                ),
                                dmc.Group(
                                    [
                                        dmc.Text("Cột", size="xs", c="dimmed", className="rs-pmodal-ctrl-lbl"),
                                        dmc.NumberInput(
                                            id={"type": "rs-pm-span", "code": code},
                                            value=span,
                                            min=1,
                                            max=12,
                                            size="xs",
                                            w=46,
                                            disabled=not is_editable,
                                        ),
                                    ],
                                    gap=3,
                                    wrap="nowrap",
                                    align="center",
                                ),
                            ],
                            className="rs-pmodal-card-controls",
                        ),
                    ],
                )
            )
        sections.append(
            dmc.Paper(
                withBorder=True,
                p="xs",
                radius="sm",
                className="rs-pmodal-canvas-row-over" if is_over else "rs-pmodal-canvas-row",
                **{"data-canvas-row": str(r)},
                children=[
                    dmc.Group(
                        [
                            dmc.Group(
                                [
                                    dmc.Text(f"Hàng {r}", fw=600, size="xs"),
                                    dmc.Badge(
                                        f"{total_span}/12",
                                        size="xs",
                                        variant="light",
                                        color="red" if is_over else "blue",
                                    ),
                                ],
                                gap="xs",
                            ),
                            badge,
                        ],
                        justify="space-between",
                        mb="xs",
                    ),
                    html.Div(cards, className="rs-pmodal-canvas-grid"),
                ],
            )
        )
    return html.Div(sections)


def _lov_badge_text(lov: dict[str, Any] | None) -> tuple[str, str]:
    if not lov:
        return "NONE", "gray"
    t = str(lov.get("lov_type") or "NONE").upper()
    if t == "NONE":
        return "NONE", "gray"
    if t == "SHARED":
        smeta = lov.get("shared_lov") or {}
        scode = smeta.get("code")
        return (f"SHARED:{scode}" if scode else "SHARED"), "indigo"
    if t == "SQL":
        return "SQL", "blue"
    if t == "STATIC":
        return "STATIC", "teal"
    if t == "LOOKUP":
        return "LOOKUP", "violet"
    return t, "gray"


def render_studio_params_modal_body(
    detail: dict[str, Any],
    params: list[dict[str, Any]],
    *,
    editing_code: str | None = None,
    ctx: Ctx | None = None,
    is_editable: bool = True,
) -> Any:
    """Dựng nội dung Modal 2 cột Master–Detail cấu hình Tham số, LOV & Layout 12 cột."""
    bundle = detail.get("model") or {}
    model_ds_id = (bundle.get("model") or {}).get("data_source_id")
    fcode_opts = _model_field_code_options(bundle)

    editing = None
    if editing_code:
        editing = next((p for p in params if str(p.get("code") or "") == str(editing_code)), None)
    if editing is None and params:
        editing = params[0]

    sel_code = str((editing or {}).get("code") or "")
    lov = dict((editing or {}).get("lov") or {})
    lov_type = str(lov.get("lov_type") or "NONE").upper()

    shared_opts: list[dict[str, str]] = []
    ds_opts: list[dict[str, str]] = []
    lk_opts: list[dict[str, str]] = []
    if ctx is not None:
        s_res = options_shared_lovs(ctx, include_id=lov.get("shared_lov_id"))
        if s_res.ok and s_res.data:
            shared_opts = [{"label": o["label"], "value": o["value"]} for o in s_res.data]
        ds_res = options_data_sources(ctx, purpose="SOURCE")
        if ds_res.ok and ds_res.data:
            ds_opts = [
                {"label": f"{d.name} ({d.env} · {d.db_type})", "value": str(d.id)}
                for d in ds_res.data
            ]
        lk_res = list_lookup_types(ctx)
        if lk_res.ok and lk_res.data:
            lk_opts = [
                {"label": f"{t['lookup_type']} — {t.get('type_name') or t['lookup_type']}", "value": str(t["lookup_type"])}
                for t in lk_res.data
                if (t.get("is_active") or "Y") == "Y"
            ]

    violations = compute_param_layout_violations(params)

    table_rows: list[Any] = []
    for p in params:
        pcode = str(p.get("code") or "")
        is_sel = pcode == sel_code
        lov_txt, lov_color = _lov_badge_text(p.get("lov"))
        cur_fcol = p.get("filter_column")
        row_fcol_opts = list(fcode_opts)
        if cur_fcol and all(o["value"] != str(cur_fcol) for o in row_fcol_opts):
            row_fcol_opts.append({"label": str(cur_fcol), "value": str(cur_fcol)})

        table_rows.append(
            dmc.TableTr(
                className="rs-pmodal-row-selected" if is_sel else "rs-pmodal-row",
                children=[
                    dmc.TableTd(
                        dmc.Button(
                            pcode,
                            id={"type": "rs-pm-sel", "code": pcode},
                            variant="subtle",
                            size="compact-xs",
                            className="rh-code",
                            fw=700,
                            **{"aria-label": f"Chọn tham số {pcode} để cấu hình LOV"},
                        )
                    ),
                    dmc.TableTd(
                        dmc.TextInput(
                            id={"type": "rs-pm-label", "code": pcode},
                            value=str(p.get("label") or ""),
                            size="xs",
                            w=96,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Select(
                            id={"type": "rs-pm-fcol", "code": pcode},
                            data=row_fcol_opts,
                            value=str(cur_fcol) if cur_fcol else None,
                            searchable=True,
                            clearable=True,
                            placeholder="Trường…",
                            size="xs",
                            w=118,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Select(
                            id={"type": "rs-pm-op", "code": pcode},
                            data=PARAM_OPERATOR_OPTIONS,
                            value=str(p.get("filter_operator") or "="),
                            clearable=False,
                            size="xs",
                            w=108,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Select(
                            id={"type": "rs-pm-dtype", "code": pcode},
                            data=PARAM_DATA_TYPE_OPTIONS,
                            value=str(p.get("data_type") or "STRING"),
                            clearable=False,
                            size="xs",
                            w=86,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Select(
                            id={"type": "rs-pm-ctype", "code": pcode},
                            data=PARAM_CONTROL_TYPE_OPTIONS,
                            value=str(p.get("control_type") or "TEXT"),
                            clearable=False,
                            size="xs",
                            w=104,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Checkbox(
                            id={"type": "rs-pm-vis", "code": pcode},
                            checked=bool(p.get("is_visible", True)),
                            size="xs",
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Checkbox(
                            id={"type": "rs-pm-req", "code": pcode},
                            checked=bool(p.get("required", False)),
                            size="xs",
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Select(
                            id={"type": "rs-pm-deftype", "code": pcode},
                            data=PARAM_DEFAULT_TYPE_OPTIONS,
                            value=str(p.get("default_type") or "NONE"),
                            clearable=False,
                            size="xs",
                            w=98,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.TextInput(
                            id={"type": "rs-pm-defval", "code": pcode},
                            value=str(p.get("default_value") or ""),
                            placeholder="Giá trị…",
                            size="xs",
                            w=74,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.Badge(lov_txt, size="xs", color=lov_color, variant="light", tt="none")
                    ),
                    dmc.TableTd(
                        dmc.NumberInput(
                            id={"type": "rs-pm-order", "code": pcode},
                            value=int(p.get("display_order") or 10),
                            min=0,
                            max=999,
                            size="xs",
                            w=50,
                            disabled=not is_editable,
                        )
                    ),
                    dmc.TableTd(
                        dmc.ActionIcon(
                            DashIconify(icon="lucide:trash-2", width=13),
                            id={"type": "rs-pm-del", "code": pcode},
                            variant="subtle",
                            color="red",
                            size="xs",
                            disabled=not is_editable,
                            **{"aria-label": f"Xóa tham số {pcode}"},
                        )
                    ),
                ],
            )
        )

    master_col = dmc.Stack(
        [
            dmc.Group(
                [
                    dmc.Select(
                        id={"type": "rs-pm-new-field", "k": "main"},
                        data=fcode_opts,
                        placeholder="Chọn trường trong Semantic Model để thêm tham số…",
                        searchable=True,
                        clearable=True,
                        size="xs",
                        disabled=not is_editable,
                        style={"flex": 1},
                    ),
                    dmc.Select(
                        id={"type": "rs-pm-new-op", "k": "main"},
                        data=PARAM_OPERATOR_OPTIONS,
                        value="=",
                        clearable=False,
                        size="xs",
                        w=145,
                        disabled=not is_editable,
                    ),
                    dmc.Button(
                        "Thêm tham số",
                        id={"type": "rs-pm-new-btn", "k": "main"},
                        size="xs",
                        variant="light",
                        leftSection=DashIconify(icon="lucide:plus", width=13),
                        disabled=not is_editable,
                    ),
                    dmc.Button(
                        "Tự xếp 12 cột",
                        id={"type": "rs-pm-autolayout-btn", "k": "main"},
                        size="xs",
                        variant="subtle",
                        leftSection=DashIconify(icon="lucide:layout-grid", width=13),
                        disabled=not is_editable or not params,
                    ),
                ],
                gap="xs",
            ),
            (
                dmc.Alert(
                    "Layout vượt 12 cột ở: "
                    + ", ".join(f"hàng {v['row']} (tổng {v['total']})" for v in violations)
                    + ". Hãy chỉnh lại Hàng/Cột hoặc bấm Tự xếp 12 cột.",
                    color="red",
                    title="Layout chưa hợp lệ",
                    variant="light",
                )
                if violations
                else html.Div()
            ),
            (
                dmc.ScrollArea(
                    dmc.Table(
                        [
                            dmc.TableThead(
                                dmc.TableTr(
                                    [
                                        dmc.TableTh("Mã"),
                                        dmc.TableTh("Nhãn"),
                                        dmc.TableTh("Trường lọc"),
                                        dmc.TableTh("Toán tử"),
                                        dmc.TableTh("Kiểu"),
                                        dmc.TableTh("Control"),
                                        dmc.TableTh("Hiện"),
                                        dmc.TableTh("Bắt buộc"),
                                        dmc.TableTh("Kiểu MĐ"),
                                        dmc.TableTh("Mặc định"),
                                        dmc.TableTh("LOV"),
                                        dmc.TableTh("STT"),
                                        dmc.TableTh(""),
                                    ]
                                )
                            ),
                            dmc.TableTbody(table_rows),
                        ],
                        className="rs-pmodal-table",
                        withTableBorder=True,
                        highlightOnHover=True,
                        horizontalSpacing=4,
                        verticalSpacing=3,
                    ),
                    mah=260,
                    type="auto",
                )
                if table_rows
                else empty_state(
                    "Chưa có tham số báo cáo nào.",
                    "Chọn trường trong Semantic Model ở thanh trên và bấm + Thêm tham số.",
                )
            ),
            dmc.Divider(),
            dmc.Group(
                [
                    dmc.Text("Thiết kế bố cục thanh lọc (Canvas 12 cột)", fw=600, size="xs"),
                    dmc.Text(
                        "Kéo thả tay cầm ⋮⋮ để sắp xếp; bấm Mã tham số ở bảng trên để cấu hình LOV.",
                        size="xs",
                        c="dimmed",
                    ),
                ],
                justify="space-between",
            ),
            _render_canvas_12col(params, violations, is_editable=is_editable),
        ],
        gap="xs",
    )

    default_ds = (
        str(lov["data_source_id"])
        if lov.get("data_source_id") is not None
        else (str(model_ds_id) if model_ds_id is not None else (ds_opts[0]["value"] if ds_opts else None))
    )
    shared_val = str(lov["shared_lov_id"]) if lov.get("shared_lov_id") is not None else None

    detail_col = dmc.Paper(
        className="rs-pmodal-detail",
        withBorder=True,
        p="xs",
        radius="sm",
        children=dmc.Stack(
            [
                dmc.Group(
                    [
                        dmc.Text(
                            f"Setup LOV: {sel_code}" if sel_code else "Setup LOV (chưa chọn)",
                            fw=700,
                            size="xs",
                            className="rh-code",
                            truncate="end",
                            style={"flex": 1, "minWidth": 0},
                        ),
                        dcc.Link(
                            dmc.Button(
                                "Thư viện LOV",
                                variant="subtle",
                                size="compact-xs",
                                leftSection=DashIconify(icon="lucide:external-link", width=11),
                            ),
                            href="/report-lovs",
                            target="_blank",
                        ),
                    ],
                    justify="space-between",
                    gap=4,
                    wrap="nowrap",
                ),
                dmc.Select(
                    id={"type": "rs-pm-lov-type", "k": "main"},
                    label="Loại LOV",
                    data=PARAM_LOV_TYPE_OPTIONS,
                    value=lov_type,
                    clearable=False,
                    size="xs",
                    disabled=not is_editable or not sel_code,
                ),
                # 1. NONE
                html.Div(
                    id={"type": "rs-pm-lov-none-box", "k": "main"},
                    style={"display": "block" if lov_type == "NONE" else "none"},
                    children=dmc.Alert(
                        "Không dùng LOV. Ô nhập hiển thị theo Kiểu dữ liệu / Control của tham số.",
                        color="blue",
                        variant="light",
                    ),
                ),
                # 2. SHARED (Oracle APEX style)
                html.Div(
                    id={"type": "rs-pm-lov-shared-box", "k": "main"},
                    style={"display": "block" if lov_type == "SHARED" else "none"},
                    children=dmc.Select(
                        id={"type": "rs-pm-lov-shared", "k": "main"},
                        label="Chọn Shared LOV đã đăng ký *",
                        data=shared_opts,
                        value=shared_val,
                        placeholder="Tìm & chọn từ Thư viện LOV…",
                        searchable=True,
                        clearable=True,
                        size="xs",
                        disabled=not is_editable,
                    ),
                ),
                # 3. STATIC
                html.Div(
                    id={"type": "rs-pm-lov-static-box", "k": "main"},
                    style={"display": "block" if lov_type == "STATIC" else "none"},
                    children=dmc.Textarea(
                        id={"type": "rs-pm-lov-static", "k": "main"},
                        label="Danh sách tĩnh (mỗi dòng: value|label) *",
                        value=format_static_lov_text(lov.get("static_json")),
                        minRows=4,
                        autosize=True,
                        placeholder="HN|Hà Nội\nHCM|TP. Hồ Chí Minh",
                        size="xs",
                        className="rh-code",
                        disabled=not is_editable,
                    ),
                ),
                # 4. SQL
                html.Div(
                    id={"type": "rs-pm-lov-sql-box", "k": "main"},
                    style={"display": "block" if lov_type == "SQL" else "none"},
                    children=dmc.Stack(
                        [
                            dmc.Select(
                                id={"type": "rs-pm-lov-ds", "k": "main"},
                                label="Data Source nguồn *",
                                data=ds_opts,
                                value=default_ds,
                                placeholder="Chọn Data Source…",
                                searchable=True,
                                clearable=False,
                                size="xs",
                                disabled=not is_editable,
                            ),
                            dmc.Textarea(
                                id={"type": "rs-pm-lov-sql", "k": "main"},
                                label="Câu lệnh SQL LOV (alias VALUE, LABEL) *",
                                value=str(lov.get("sql_text") or "SELECT CODE AS VALUE, NAME AS LABEL FROM ..."),
                                minRows=3,
                                autosize=True,
                                size="xs",
                                className="rh-code",
                                disabled=not is_editable,
                            ),
                            dmc.Group(
                                [
                                    dmc.NumberInput(
                                        id={"type": "rs-pm-lov-cache", "k": "main"},
                                        label="Cache (giây)",
                                        value=int(lov["cache_seconds"]) if lov.get("cache_seconds") is not None else 300,
                                        min=0,
                                        max=3600,
                                        size="xs",
                                        w=100,
                                        disabled=not is_editable,
                                    ),
                                    dmc.NumberInput(
                                        id={"type": "rs-pm-lov-maxrows", "k": "main"},
                                        label="Max rows",
                                        value=int(lov.get("max_rows") or 5000),
                                        min=1,
                                        max=5000,
                                        size="xs",
                                        w=100,
                                        disabled=not is_editable,
                                    ),
                                ],
                                gap="xs",
                            ),
                            dmc.Button(
                                "Kiểm tra LOV SQL",
                                id={"type": "rs-pm-test-sql-btn", "k": "main"},
                                variant="light",
                                size="xs",
                                leftSection=DashIconify(icon="lucide:play", width=13),
                                disabled=not is_editable,
                            ),
                            html.Div(id={"type": "rs-pm-test-sql-result", "k": "main"}),
                        ],
                        gap="xs",
                    ),
                ),
                # 5. LOOKUP
                html.Div(
                    id={"type": "rs-pm-lov-lookup-box", "k": "main"},
                    style={"display": "block" if lov_type == "LOOKUP" else "none"},
                    children=dmc.Select(
                        id={"type": "rs-pm-lov-lookup", "k": "main"},
                        label="Lookup Type *",
                        data=lk_opts,
                        value=str(lov.get("lookup_type") or "") or None,
                        placeholder="Chọn Lookup Type…",
                        searchable=True,
                        clearable=True,
                        size="xs",
                        disabled=not is_editable,
                    ),
                ),
                dmc.Button(
                    f"Áp dụng LOV cho {sel_code}" if sel_code else "Áp dụng LOV",
                    id={"type": "rs-pm-apply-lov-btn", "k": "main"},
                    variant="light",
                    color="primary",
                    size="xs",
                    leftSection=DashIconify(icon="lucide:check", width=14),
                    disabled=not is_editable or not sel_code,
                ),
            ],
            gap="xs",
        ),
    )

    return html.Div(
        [master_col, detail_col],
        className="rs-pmodal-layout",
    )


def render_studio_params_modal() -> dmc.Modal:
    """Modal toàn màn hình cấu hình Tham số, LOV & Layout 12 cột trong Report Studio."""
    return dmc.Modal(
        id="rs-params-modal",
        title=dmc.Text("Cấu hình Tham số, LOV & Layout thanh lọc báo cáo", fw=700, size="md"),
        opened=False,
        size="96%",
        radius="md",
        trapFocus=False,
        children=dmc.Stack(
            [
                html.Div(id="rs-params-modal-content"),
                dmc.Divider(),
                dmc.Group(
                    [
                        button_subtle("Đóng", id="rs-pmodal-cancel-btn", size="xs"),
                        button_primary(
                            "Lưu Tham số & Layout",
                            id="rs-pmodal-save-btn",
                            icon="lucide:save",
                            size="xs",
                        ),
                    ],
                    justify="flex-end",
                    gap="sm",
                ),
            ],
            gap="sm",
        ),
    )
