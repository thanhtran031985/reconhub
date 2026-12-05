"""Trang Report Studio Designer (/report-studio/<report_id>) — Bước 3 task 109.

Khung 3 panel Fluent Compact, không cuộn cả trang (Trường & Chỉ số |
Report Canvas 12 cột | Thiết lập biểu đồ & dữ liệu), header (Xem trước,
Kiểm tra, Lưu nháp, Phát hành), Status Bar, tìm kiếm trường in-memory,
ẩn field HIDDEN, nhóm Dimensions / Ngày (phân cấp ảo) / Measures.

Route /report-studio/<id>/edit redirect 302 về /report-studio/<id> (xem
app/ui/app.py), giống mẫu Model Studio task 107: chế độ sửa hay chỉ đọc
phụ thuộc trạng thái version (DRAFT/DRY_RUN_OK sửa được, ACTIVE chỉ đọc).
"""

from __future__ import annotations

import copy
import threading
from collections import OrderedDict
from datetime import datetime
from typing import Any

import dash
import dash_mantine_components as dmc
from dash import ALL, MATCH, ClientsideFunction, Input, Output, State, callback, clientside_callback, dcc, html
from dash.exceptions import PreventUpdate
from dash_iconify import DashIconify

from app.core.context import Ctx
from app.core.session import get_current_ctx
from app.db.engine import get_recon_engine
from app.schemas.errors import ErrorCode, ServiceError
from app.schemas.semantic_model import allowed_aggregations_for
from app.services.perm import page_gate
from app.services.report_param import build_param_layout, resolve_lov_local_cached
from app.services.report_studio import (
    build_param_filters,
    effective_column_alignment,
    get_studio_designer_detail,
    get_studio_visual_sql,
    open_or_create_studio_draft,
    preview_studio_visual,
    publish_studio_report,
    save_studio_draft,
    save_studio_params,
    sync_studio_draft_model,
    validate_studio_report,
)
from app.services.semantic_query import load_bundle_cached, peek_bundle_cached
from app.ui.components.alert_box import alert_box
from app.ui.components.button import button_primary, button_subtle
from app.ui.components.drawer import drawer_right
from app.ui.components.empty_state import empty_state
from app.ui.components.error_state import error_state
from app.ui.components.lov_helpers import run_sql_test_helper
from app.ui.components.notification import toast_error, toast_success, toast_warning
from app.ui.components.page_header import page_header
from app.ui.components.report_widgets import _lov_options, render_param_form, values_from_param_inputs
from app.ui.components.semantic_visuals import render_semantic_visual
from app.ui.components.status_chip import status_chip
from app.ui.components.studio_params_modal import (
    PARAM_OPERATOR_OPTIONS,
    _lov_badge_text,
    apply_lov_to_studio_param,
    auto_layout_studio_params,
    compute_param_layout_violations,
    render_studio_params_modal,
    render_studio_params_modal_body,
    reorder_studio_param_card,
    sync_studio_params_from_inputs,
)

try:
    dash.register_page(  # type: ignore[no-untyped-call]
        __name__,
        path_template="/report-studio/<report_id>",
        path="/report-studio/1",
        title="Report Studio – ReconHub",
    )
except Exception:
    pass

MENU_CODE = "report_studio"

_EDITABLE_STATUSES = ("DRAFT", "DRY_RUN_OK")
_DATE_TYPES = ("DATE", "DATETIME")

_VISUAL_TYPE_ORDER: tuple[str, ...] = (
    "TABLE",
    "MATRIX",
    "KPI",
    "BAR",
    "LINE",
    "PIE",
    "DONUT",
    "TREEMAP",
    "AREA",
    "COMBO",
)
_VISUAL_TYPE_META: dict[str, dict[str, str]] = {
    "TABLE": {
        "label": "Bảng",
        "option_label": "Bảng (TABLE)",
        "icon": "lucide:table",
        "default_title": "Bảng dữ liệu",
        "guide": "Bảng: gắn cột phân nhóm vào Trục X và số liệu vào Giá trị Y.",
    },
    "MATRIX": {
        "label": "Matrix",
        "option_label": "Ma trận (MATRIX)",
        "icon": "lucide:grid-3x3",
        "default_title": "Bảng xoay chiều (Matrix)",
        "guide": "Ma trận: cần đủ 1 Hàng, 1 Cột và 1 Giá trị tổng hợp.",
    },
    "KPI": {
        "label": "Thẻ KPI",
        "option_label": "Thẻ KPI (KPI)",
        "icon": "lucide:gauge",
        "default_title": "Thẻ chỉ số KPI",
        "guide": "KPI: đặt 1 Measure hoặc cột số tổng hợp vào ô Giá trị.",
    },
    "BAR": {
        "label": "Biểu đồ cột",
        "option_label": "Biểu đồ cột (BAR)",
        "icon": "lucide:bar-chart-3",
        "default_title": "Biểu đồ cột",
        "guide": "Biểu đồ cột: cần Trục X và Giá trị Y; thêm Chuỗi nếu muốn tách nhóm màu.",
    },
    "LINE": {
        "label": "Biểu đồ đường",
        "option_label": "Biểu đồ đường (LINE)",
        "icon": "lucide:trending-up",
        "default_title": "Biểu đồ đường",
        "guide": "Biểu đồ đường: đặt cột Thời gian/Nhóm ở Trục X và số liệu ở Giá trị Y.",
    },
    "PIE": {
        "label": "Biểu đồ tròn",
        "option_label": "Biểu đồ tròn (PIE)",
        "icon": "lucide:pie-chart",
        "default_title": "Biểu đồ tròn",
        "guide": "Biểu đồ tròn: đặt cột Phân nhóm ở Trục X và đúng 1 Measure ở Giá trị Y.",
    },
    "DONUT": {
        "label": "Biểu đồ vòng",
        "option_label": "Biểu đồ vòng (DONUT)",
        "icon": "lucide:circle-dot",
        "default_title": "Biểu đồ vòng",
        "guide": "Biểu đồ vòng: đặt cột Phân nhóm ở Trục X và đúng 1 Measure ở Giá trị Y.",
    },
    "TREEMAP": {
        "label": "Treemap",
        "option_label": "Biểu đồ phân cấp (TREEMAP)",
        "icon": "lucide:layout-grid",
        "default_title": "Biểu đồ phân cấp Treemap",
        "guide": "Treemap: đặt 1–2 cột Phân cấp ở Trục X và đúng 1 Measure ở Giá trị Y.",
    },
    "AREA": {
        "label": "Biểu đồ vùng",
        "option_label": "Biểu đồ vùng (AREA)",
        "icon": "lucide:area-chart",
        "default_title": "Biểu đồ vùng",
        "guide": "Biểu đồ vùng: đặt Thời gian/Nhóm ở Trục X và số liệu ở Giá trị Y (thêm Chuỗi nếu cần).",
    },
    "COMBO": {
        "label": "Cột + Đường",
        "option_label": "Biểu đồ kết hợp (COMBO)",
        "icon": "lucide:combine",
        "default_title": "Biểu đồ kết hợp Cột & Đường",
        "guide": "Combo: cần Trục X, Giá trị Y (cột, trục trái) và Giá trị Y2 (đường, trục phải).",
    },
}

# Well cho phép theo loại visual (đồng bộ _VISUAL_WELLS ở service report_studio).
_VISUAL_WELLS_UI: dict[str, tuple[str, ...]] = {
    "TABLE": ("X", "Y"),
    "MATRIX": ("ROWS", "COLUMNS", "VALUES"),
    "KPI": ("VALUE",),
    "BAR": ("X", "Y", "SERIES"),
    "LINE": ("X", "Y", "SERIES"),
    "PIE": ("X", "Y"),
    "DONUT": ("X", "Y"),
    "TREEMAP": ("X", "Y"),
    "AREA": ("X", "Y", "SERIES"),
    "COMBO": ("X", "Y", "Y2"),
}
_DIMENSION_WELLS_UI = ("X", "ROWS", "COLUMNS", "SERIES")
_MEASURE_WELLS_UI = ("Y", "Y2", "VALUES", "VALUE")
_SINGLE_SLOT_WELLS = ("ROWS", "COLUMNS", "VALUES", "VALUE")
_WELL_LABELS: dict[str, str] = {
    "X": "Trục X / Cột nhóm — Dimension",
    "Y": "Giá trị Y — Measure",
    "Y2": "Giá trị Y2 (Đường) — Measure",
    "ROWS": "Hàng — Dimension",
    "COLUMNS": "Cột — Dimension",
    "VALUES": "Giá trị — Measure",
    "VALUE": "Giá trị — Measure",
    "SERIES": "Chuỗi phân màu — Dimension",
}
# Remap well khi đổi loại visual: (well cũ, loại mới) -> well mới.
_REMAP_WELL: dict[tuple[str, str], str] = {
    ("X", "MATRIX"): "ROWS",
    ("Y", "MATRIX"): "VALUES",
    ("Y2", "MATRIX"): "VALUES",
    ("SERIES", "MATRIX"): "COLUMNS",
    ("VALUE", "MATRIX"): "VALUES",
    ("Y", "KPI"): "VALUE",
    ("Y2", "KPI"): "VALUE",
    ("VALUES", "KPI"): "VALUE",
    ("ROWS", "TABLE"): "X",
    ("COLUMNS", "TABLE"): "X",
    ("VALUES", "TABLE"): "Y",
    ("VALUE", "TABLE"): "Y",
    ("Y2", "TABLE"): "Y",
    ("ROWS", "BAR"): "X",
    ("COLUMNS", "BAR"): "SERIES",
    ("VALUES", "BAR"): "Y",
    ("VALUE", "BAR"): "Y",
    ("Y2", "BAR"): "Y",
    ("ROWS", "LINE"): "X",
    ("COLUMNS", "LINE"): "SERIES",
    ("VALUES", "LINE"): "Y",
    ("VALUE", "LINE"): "Y",
    ("Y2", "LINE"): "Y",
    ("ROWS", "AREA"): "X",
    ("COLUMNS", "AREA"): "SERIES",
    ("VALUES", "AREA"): "Y",
    ("VALUE", "AREA"): "Y",
    ("Y2", "AREA"): "Y",
    ("ROWS", "PIE"): "X",
    ("VALUES", "PIE"): "Y",
    ("VALUE", "PIE"): "Y",
    ("ROWS", "DONUT"): "X",
    ("VALUES", "DONUT"): "Y",
    ("VALUE", "DONUT"): "Y",
    ("ROWS", "TREEMAP"): "X",
    ("VALUES", "TREEMAP"): "Y",
    ("VALUE", "TREEMAP"): "Y",
    ("ROWS", "COMBO"): "X",
    ("VALUES", "COMBO"): "Y",
    ("VALUE", "COMBO"): "Y",
}
_FILTER_OPERATORS = ("=", ">=", "<=", "LIKE_PREFIX")
_FILTER_OPERATOR_LABELS: dict[str, str] = {
    "=": "Bằng (=)",
    ">=": "Lớn hơn hoặc bằng (>=)",
    "<=": "Nhỏ hơn hoặc bằng (<=)",
    "LIKE_PREFIX": "Bắt đầu bằng",
}


def load_designer_draft(
    ctx: Ctx, report_id: str | int | None
) -> tuple[dict[str, Any] | None, str | None, bool]:
    """Nạp bản nháp hiện tại (DRAFT) hoặc version mới nhất (ACTIVE: chỉ đọc) trong 1 kết nối DB."""
    try:
        rid = int(str(report_id or "0"))
    except ValueError:
        return None, "Mã báo cáo không hợp lệ.", False
    if rid <= 0:
        return None, "Mã báo cáo không hợp lệ.", False
    detail_res = get_studio_designer_detail(ctx, rid)
    if not detail_res.ok or not detail_res.data:
        return None, detail_res.message or "Không mở được bản nháp.", False
    detail = detail_res.data
    is_editable = str(detail["version"]["status"]) in _EDITABLE_STATUSES
    return detail, None, is_editable


def _client_model_bundle(bundle: dict[str, Any]) -> dict[str, Any]:
    """Bản gọn của Semantic Model lưu ở rs-model-store cho clientside callback."""
    return {
        "model": bundle.get("model") or {},
        "version": bundle.get("version") or {},
        "tables": bundle.get("tables") or [],
        "measures": bundle.get("measures") or [],
    }


def _strip_model_from_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Tách khóa 'model' (~140 KB) khỏi rs-draft-store để mọi callback chỉ gửi/nhận vài KB."""
    return {k: v for k, v in detail.items() if k != "model"}


def _hydrate_detail(detail: dict[str, Any] | None) -> dict[str, Any] | None:
    """Bổ sung lại 'model' từ RAM cache cho bản nháp nhẹ gửi lên từ trình duyệt."""
    if not detail:
        return None
    if isinstance(detail.get("model"), dict) and detail["model"]:
        return detail
    mvid = int(((detail.get("version") or {}).get("model_version_id")) or 0)
    if mvid <= 0:
        return detail
    bundle = peek_bundle_cached(mvid)
    if bundle is None:
        with get_recon_engine().connect() as conn:
            bundle = load_bundle_cached(conn, mvid)
    out = dict(detail)
    out["model"] = bundle
    return out


def _pack_draft_for_caller(new_detail: dict[str, Any], raw_detail: dict[str, Any] | None) -> dict[str, Any]:
    """Giữ nguyên 'model' nếu caller truyền đầy đủ (unit test); bỏ 'model' nếu từ rs-draft-store nhẹ."""
    if isinstance(raw_detail, dict) and "model" in raw_detail:
        return new_detail
    return _strip_model_from_detail(new_detail)


def _bundle_index(
    bundle: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
    """Chỉ mục O(1) theo lần render: (visible_fields, fields_by_id, measures_by_id)."""
    vis_fields = _visible_fields(bundle)
    fields_by_id = {int(f["id"]): f for f in vis_fields}
    measures_by_id = {int(m["id"]): m for m in (bundle.get("measures") or [])}
    return vis_fields, fields_by_id, measures_by_id


def _visible_fields(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """Toàn bộ field đang hiển thị của bundle (ẩn HIDDEN + bảng ẩn)."""
    out: list[dict[str, Any]] = []
    for table in bundle.get("tables") or []:
        if table.get("is_hidden"):
            continue
        for f in table.get("fields") or []:
            if not f.get("is_visible") or str(f.get("field_role") or "").upper() == "HIDDEN":
                continue
            item = dict(f)
            item["table_alias"] = str(table.get("alias") or table.get("source_object") or "")
            item["table_id"] = int(table["id"])
            out.append(item)
    return out


def _is_detail_editable(detail: dict[str, Any] | None) -> bool:
    """Bản nháp DRAFT/DRY_RUN_OK mới sửa được; ACTIVE/ARCHIVED là chỉ đọc."""
    status = str(((detail or {}).get("version") or {}).get("status") or "DRAFT").upper()
    return status in _EDITABLE_STATUSES


_ROLE_SHORT_TAGS: dict[str, str] = {
    "X": "X",
    "Y": "Y",
    "SERIES": "Chuỗi",
    "ROWS": "Hàng",
    "COLUMNS": "Cột",
    "VALUES": "GT",
    "VALUE": "M",
}


def _compute_fields_usage(
    detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
) -> tuple[dict[tuple[str, int], list[tuple[str, bool]]], set[tuple[str, int]]]:
    """Tính trạng thái đang dùng của từng field/measure trên visual chọn và visual khác."""
    active_roles: dict[tuple[str, int], list[tuple[str, bool]]] = {}
    other_used: set[tuple[str, int]] = set()
    if not detail:
        return active_roles, other_used
    sel_code = str((selection or {}).get("visual_code") or "")
    for vis in detail.get("visuals") or []:
        vcode = str(vis.get("code") or "")
        vtype = str(vis.get("visual_type") or "TABLE").upper()
        is_selected = bool(sel_code) and vcode == sel_code
        for f in vis.get("fields") or []:
            if f.get("measure_id"):
                key = ("measure", int(f["measure_id"]))
            elif f.get("field_id"):
                key = ("field", int(f["field_id"]))
            else:
                continue
            if not is_selected:
                other_used.add(key)
                continue
            role = str(f.get("well_role") or "")
            is_meas_style = key[0] == "measure" or role in _MEASURE_WELLS_UI
            tag = "M" if (vtype == "TABLE" and is_meas_style) else _ROLE_SHORT_TAGS.get(role, role)
            bucket = active_roles.setdefault(key, [])
            if (tag, is_meas_style) not in bucket:
                bucket.append((tag, is_meas_style))
    for key in active_roles:
        other_used.discard(key)
    return active_roles, other_used


def _field_hay(f: dict[str, Any]) -> str:
    return (
        f"{f.get('table_alias', '')} {f.get('source_column', '')} "
        f"{f.get('field_code', '')} {f.get('display_name', '')}"
    ).lower()


def _field_row_state(
    *,
    code: str,
    kind: str,
    matched: bool,
    is_editable: bool,
    active_roles: list[tuple[str, bool]] | None,
    other_used: bool,
) -> tuple[str, Any, Any, str, Any, str, str, str, dict[str, Any]]:
    """Tính nhanh className, chấm/badge vai trò và props nút +/✓ của 1 dòng field."""
    is_active = bool(active_roles)
    is_meas_style = any(m for _, m in (active_roles or [])) or (is_active and kind == "measure")
    cls_parts = ["rs-field-row"]
    if is_active:
        cls_parts.append("rs-field-active-meas" if is_meas_style else "rs-field-active-dim")
    if matched:
        cls_parts.append("rs-match")
    row_cls = " ".join(cls_parts)

    dot_node: Any = None
    if is_active:
        dot_cls = "rs-used-dot rs-dot-meas" if is_meas_style else "rs-used-dot rs-dot-dim"
        dot_node = html.Span(className=dot_cls, title="Đang dùng trong visual đang chọn")
    elif other_used:
        dot_node = html.Span(className="rs-used-dot rs-dot-other", title="Đang dùng ở visual khác")

    role_node: Any = None
    role_key = ""
    if is_active and active_roles:
        tag_text = "·".join(t for t, _ in active_roles)
        tag_cls = "rs-role-tag rs-role-meas" if is_meas_style else "rs-role-tag rs-role-dim"
        role_node = html.Span(tag_text, className=tag_cls)
        role_key = f"{'M' if is_meas_style else 'D'}:{tag_text}"

    show_remove = bool(is_editable and is_active)
    btn_children = html.Span(
        className="rs-icon-check" if show_remove else "rs-icon-plus",
        **{"aria-hidden": "true"},  # type: ignore[arg-type]
    )
    btn_variant = "light" if show_remove else "subtle"
    btn_color = ("violet" if is_meas_style else "primary") if show_remove else "gray"
    btn_attrs = {
        "title": (
            "Đang dùng trong visual này — bấm để gỡ khỏi visual"
            if show_remove
            else "Thêm vào visual đang chọn (hoặc tạo Bảng mới nếu chưa chọn)"
        )
    }
    btn_aria = (
        f"Gỡ trường {code} khỏi visual" if show_remove else f"Thêm trường {code} vào visual"
    )
    return row_cls, dot_node, role_node, role_key, btn_children, btn_variant, btn_color, btn_aria, btn_attrs


_FIELD_ROW_LOCK = threading.Lock()
_MAX_FIELD_ROW_CACHE = 2048
_FIELD_ROW_CACHE: OrderedDict[tuple[str, int, str, str, str, str, bool], Any] = OrderedDict()


def _field_row(
    f: dict[str, Any],
    *,
    kind: str,
    matched: bool = False,
    is_editable: bool = True,
    active_roles: list[tuple[str, bool]] | None = None,
    other_used: bool = False,
    checked: bool = False,
) -> Any:
    """Một dòng field: checkbox + chấm/badge trạng thái + tên/kiểu + badge vai trò & nút thêm/gỡ."""
    fid = int(f["id"])
    label = str(f.get("display_name") or f.get("field_code") or f.get("source_column"))
    code = str(f.get("field_code") or f.get("source_column") or "")
    dtype = str(f.get("data_type") or "")
    hay = _field_hay(f)

    cacheable = not matched and not active_roles and not other_used and not checked
    cache_key = (kind, fid, label, code, dtype, hay, bool(is_editable))
    if cacheable:
        with _FIELD_ROW_LOCK:
            cached_node = _FIELD_ROW_CACHE.get(cache_key)
            if cached_node is not None:
                _FIELD_ROW_CACHE.move_to_end(cache_key)
                return cached_node

    (
        row_cls,
        dot_node,
        role_node,
        _role_key,
        btn_children,
        btn_variant,
        btn_color,
        btn_aria,
        btn_attrs,
    ) = _field_row_state(
        code=code,
        kind=kind,
        matched=matched,
        is_editable=is_editable,
        active_roles=active_roles,
        other_used=other_used,
    )

    node = html.Div(
        html.Div(
            [
                html.Span(
                    className="rs-drag-handle rs-grip-dots",
                    **{"aria-hidden": "true"},  # type: ignore[arg-type]
                ),
                dmc.Checkbox(
                    id={"type": "rs-field-check", "kind": kind, "id": fid},
                    checked=checked,
                    size="xs",
                    disabled=not is_editable,
                    **{"aria-label": f"Chọn trường {code}"},
                ),
                html.Div(
                    [
                        html.Div(
                            [
                                html.Span(dot_node, className="rs-dot-slot"),
                                html.Span(label, className="rh-code rs-field-name rs-field-title"),
                            ],
                            className="rs-field-title-line",
                        ),
                        html.Span(f"{code} · {dtype}", className="rh-code rs-field-name rs-field-sub"),
                    ],
                    className="rs-field-text-col",
                ),
                html.Div(
                    [
                        html.Span(role_node, className="rs-role-slot"),
                        dmc.ActionIcon(
                            btn_children,
                            id={"type": "rs-field-add-btn", "kind": kind, "id": fid},
                            variant=btn_variant,
                            color=btn_color,
                            radius="xl",
                            size="sm",
                            className="rs-field-action-badge",
                            disabled=not is_editable,
                            attributes=btn_attrs,
                            **{"aria-label": btn_aria},
                        ),
                    ],
                    className="rs-field-actions",
                ),
            ],
            className="rs-field-row-inner",
        ),
        className=row_cls,
        **{
            "data-kind": kind,
            "data-field-id": str(fid),
            "data-code": code,
            "data-search": hay,
        },  # type: ignore[arg-type]
    )
    if cacheable:
        with _FIELD_ROW_LOCK:
            _FIELD_ROW_CACHE[cache_key] = node
            _FIELD_ROW_CACHE.move_to_end(cache_key)
            while len(_FIELD_ROW_CACHE) > _MAX_FIELD_ROW_CACHE:
                _FIELD_ROW_CACHE.popitem(last=False)
    return node


def _used_keys_for_filter(
    active_roles: dict[tuple[str, int], list[tuple[str, bool]]],
    other_used: set[tuple[str, int]],
    selection: dict[str, Any] | None,
) -> set[tuple[str, int]]:
    """Khóa field/measure tính là "Đã kéo" cho switch lọc 3 nấc.

    Follow-up 109f2 mục 1: chỉ tính theo visual ĐANG CHỌN (active_roles);
    chưa chọn visual nào thì giữ hợp mọi visual để panel không rỗng bất ngờ.
    Dấu chấm phân biệt field dùng ở visual khác (other_used) không đổi.
    """
    if selection and str(selection.get("visual_code") or ""):
        return set(active_roles)
    return set(active_roles) | set(other_used)


def fields_usage_options(
    detail: dict[str, Any] | None,
    bundle: dict[str, Any],
    selection: dict[str, Any] | None = None,
) -> list[dict[str, str]]:
    """Lựa chọn cho switch 3 nấc ở panel Trường & Chỉ số (kèm số lượng).

    Follow-up 109f2 mục 1: "Đã kéo" = field/measure đã có trong Data Well
    của visual ĐANG CHỌN; chưa chọn visual nào thì tính hợp mọi visual.
    "Chưa kéo" = còn lại. Tính in-memory từ draft store.
    """
    fields = _visible_fields(bundle)
    measures = list(bundle.get("measures") or [])
    total = len(fields) + len(measures)
    used_keys: set[tuple[str, int]] = set()
    if detail:
        active_roles, other_used = _compute_fields_usage(detail, selection)
        used_keys = _used_keys_for_filter(active_roles, other_used, selection)
    used = sum(1 for f in fields if ("field", int(f["id"])) in used_keys) + sum(
        1 for m in measures if ("measure", int(m["id"])) in used_keys
    )
    return [
        {"label": f"Tất cả ({total})", "value": "all"},
        {"label": f"Đã kéo ({used})", "value": "used"},
        {"label": f"Chưa kéo ({total - used})", "value": "unused"},
    ]


def render_fields_panel(
    bundle: dict[str, Any],
    *,
    query: str = "",
    is_editable: bool = True,
    detail: dict[str, Any] | None = None,
    selection: dict[str, Any] | None = None,
    checked_items: list[dict[str, Any]] | None = None,
    usage_filter: str = "all",
) -> Any:
    """Panel trái: trường nhóm theo Dimensions / Ngày (phân cấp ảo) / Measures.

    Tìm kiếm lọc in-memory trên bundle đã tải (không query DB); field HIDDEN
    không bao giờ hiện; đánh dấu màu/chấm tròn cho trường đang gắn trong visual.
    usage_filter: "all" | "used" (đã kéo vào Data Well của visual ĐANG CHỌN;
    chưa chọn visual nào thì tính hợp mọi visual)
    | "unused" (chưa kéo vào well của visual đang chọn).
    """
    q = (query or "").strip().lower()
    fields = _visible_fields(bundle)
    measures = [m for m in (bundle.get("measures") or [])]
    active_roles, other_used = _compute_fields_usage(detail, selection)
    used_keys = _used_keys_for_filter(active_roles, other_used, selection)

    def _kept(kind: str, fid: int) -> bool:
        if usage_filter == "used":
            return (kind, fid) in used_keys
        if usage_filter == "unused":
            return (kind, fid) not in used_keys
        return True

    checked_keys = {
        (str(item.get("kind") or "field"), int(item.get("id") or 0))
        for item in (checked_items or [])
    }

    dim_fields = [
        f
        for f in fields
        if str(f.get("data_type") or "").upper() not in _DATE_TYPES
        and (not q or q in _field_hay(f))
        and _kept("field", int(f["id"]))
    ]
    date_fields = [
        f
        for f in fields
        if str(f.get("data_type") or "").upper() in _DATE_TYPES
        and (not q or q in _field_hay(f))
        and _kept("field", int(f["id"]))
    ]
    shown_measures = [
        m
        for m in measures
        if (not q or q in str(m.get("code", "")).lower() or q in str(m.get("name", "")).lower())
        and _kept("measure", int(m["id"]))
    ]
    if usage_filter == "used" and not dim_fields and not date_fields and not shown_measures:
        return empty_state(
            title="Chưa có trường nào được kéo",
            description="Bấm + để thêm trường vào visual.",
        )
    if usage_filter == "unused" and not dim_fields and not date_fields and not shown_measures:
        return empty_state(
            title="Tất cả trường đã được kéo",
            description="Mọi trường đều đã có trong Data Well.",
        )
    if q and not dim_fields and not date_fields and not shown_measures:
        return empty_state(
            title="Không tìm thấy trường",
            description="Thử từ khóa khác hoặc xóa bộ lọc tìm kiếm.",
        )

    group_nodes: list[Any] = []
    if dim_fields:
        group_nodes.append(
            html.Div(
                [
                    html.Div("Dimensions", className="rs-field-group-header"),
                    html.Div(
                        [
                            _field_row(
                                f,
                                kind="field",
                                matched=bool(q and q in _field_hay(f)),
                                is_editable=is_editable,
                                active_roles=active_roles.get(("field", int(f["id"]))),
                                other_used=("field", int(f["id"])) in other_used,
                                checked=("field", int(f["id"])) in checked_keys,
                            )
                            for f in dim_fields
                        ],
                        className="rs-field-group-list",
                    ),
                ],
                className="rs-field-group",
            )
        )
    if date_fields:
        group_nodes.append(
            html.Div(
                [
                    html.Div("Ngày (phân cấp ảo)", className="rs-field-group-header"),
                    html.Div(
                        [
                            _field_row(
                                f,
                                kind="field",
                                matched=bool(q and q in _field_hay(f)),
                                is_editable=is_editable,
                                active_roles=active_roles.get(("field", int(f["id"]))),
                                other_used=("field", int(f["id"])) in other_used,
                                checked=("field", int(f["id"])) in checked_keys,
                            )
                            for f in date_fields
                        ],
                        className="rs-field-group-list",
                    ),
                ],
                className="rs-field-group",
            )
        )
    if shown_measures:
        group_nodes.append(
            html.Div(
                [
                    html.Div("Measures", className="rs-field-group-header"),
                    html.Div(
                        [
                            _field_row(
                                {
                                    "id": int(m["id"]),
                                    "display_name": str(m.get("name") or m.get("code")),
                                    "field_code": str(m.get("code")),
                                    "source_column": str(m.get("code")),
                                    "data_type": "MEASURE",
                                },
                                kind="measure",
                                matched=bool(q),
                                is_editable=is_editable,
                                active_roles=active_roles.get(("measure", int(m["id"]))),
                                other_used=("measure", int(m["id"])) in other_used,
                                checked=("measure", int(m["id"])) in checked_keys,
                            )
                            for m in shown_measures
                        ],
                        className="rs-field-group-list",
                    ),
                ],
                className="rs-field-group",
            )
        )
    if not group_nodes:
        return empty_state(
            title="Mô hình chưa có trường nào",
            description="Mô hình đã pin chưa có field hoặc measure hiển thị.",
        )
    group_nodes.append(
        html.Div(
            id="rs-fields-client-empty",
            className="rs-fields-client-empty",
            style={"display": "none"},
        )
    )
    return html.Div(group_nodes)


def _visual_wells_summary(visual: dict[str, Any], bundle: dict[str, Any]) -> str:
    """Tóm tắt wells của visual: 'X: CUSTOMER_NAME · Y: REV_SUM (SUM)'."""
    by_role: dict[str, list[dict[str, Any]]] = {}
    for f in visual.get("fields") or []:
        by_role.setdefault(str(f.get("well_role") or ""), []).append(f)
    parts: list[str] = []
    for role in _VISUAL_WELLS_UI.get(str(visual.get("visual_type") or ""), ()):
        items = by_role.get(role, [])
        if not items:
            continue
        labels = [
            _field_label(bundle, field_id=f.get("field_id"), measure_id=f.get("measure_id"))
            for f in items
        ]
        parts.append(f"{role}: {', '.join(labels)}")
    return " · ".join(parts) if parts else "Chưa có trường"


def _normalize_preview_params(params: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Chuẩn hóa bộ lọc báo cáo (bổ sung display_row/display_order cho param nháp)."""
    out: list[dict[str, Any]] = []
    for idx, p in enumerate(params):
        item = dict(p)
        if item.get("id") is None:
            item["id"] = idx + 1
        item.setdefault("required", False)
        item.setdefault("display_row", 1)
        item.setdefault("display_order", (idx + 1) * 10)
        item.setdefault("grid_span", 6)
        item.setdefault("is_visible", True)
        if item.get("is_visible", True):
            out.append(item)
    return out


def preview_filters_from_inputs(
    detail: dict[str, Any] | None,
    param_values: list[Any] | None,
    param_ids: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Đổi giá trị từ form Bộ lọc báo cáo xem trước thành danh sách QueryFilter."""
    detail = _hydrate_detail(detail)
    if not detail:
        return []
    bundle = detail.get("model") or {}
    params = list(detail.get("params") or [])
    if not params:
        return []
    values = values_from_param_inputs(param_values, param_ids)
    return build_param_filters(values, params, bundle)


_RS_PARAM_PLACEHOLDER_TEXT = "__RS_PARAM__"
_RS_PARAM_PLACEHOLDER_DATE = "2000-01-01"
_RS_PARAM_PLACEHOLDER_DATE_TO = "2999-12-31"


def _placeholder_param_value(operator: str, data_type: str) -> Any:
    """Giá trị placeholder cho 1 tham số báo cáo khi biên dịch SQL xem trước.

    Follow-up 109f2 mục 2: param ở chế độ thiết kế chưa có giá trị (giá trị
    chỉ nhập ở thanh lọc lúc xem trước/chạy). Placeholder chỉ để sinh mệnh
    đề WHERE — planner bind mọi giá trị qua :bN nên giá trị không bao giờ
    hiện trong SQL modal (modal chỉ hiện TÊN bind).
    """
    op = str(operator or "=").upper()
    dtype = str(data_type or "STRING").upper()
    if op == "RELATIVE_DATE":
        return "THIS_MONTH"
    if op == "IS_NULL":
        return 1  # build_param_filters cần giá trị khác rỗng; sẽ shape thành None.
    if dtype in ("DATE", "DATETIME"):
        scalar: Any = _RS_PARAM_PLACEHOLDER_DATE
    elif dtype == "NUMBER":
        scalar = 0
    else:
        scalar = _RS_PARAM_PLACEHOLDER_TEXT
    if op == "BETWEEN":
        if dtype in ("DATE", "DATETIME"):
            return {"from": _RS_PARAM_PLACEHOLDER_DATE, "to": _RS_PARAM_PLACEHOLDER_DATE_TO}
        if dtype == "NUMBER":
            return {"from": 0, "to": 0}
        return {"from": scalar, "to": scalar}
    if op == "IN":
        return [scalar]
    return scalar


def report_param_placeholder_filters(
    detail: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Dựng filter báo cáo từ params với giá trị placeholder (xem SQL modal).

    Trả (filters, skipped_codes): filter dùng được qua build_param_filters;
    param bị bỏ qua vì filter_column không khớp field đang hiển thị trong
    bundle thì ghi vào skipped (cùng lý do Xem trước cũng bỏ qua param đó).
    """
    detail = _hydrate_detail(detail)
    if not detail:
        return [], []
    bundle = detail.get("model") or {}
    params = list(detail.get("params") or [])
    if not params:
        return [], []
    resolved: dict[str, Any] = {}
    for param in params:
        code = str(param.get("code") or "")
        if not code:
            continue
        resolved[code] = _placeholder_param_value(
            str(param.get("filter_operator") or "="),
            str(param.get("data_type") or "STRING"),
        )
    filters = build_param_filters(resolved, params, bundle)
    applied_fields = {int(f.get("field_id") or 0) for f in filters}
    by_code = {
        str(field.get("field_code") or "").upper(): int(field.get("id") or 0)
        for table in (bundle.get("tables") or [])
        for field in (table.get("fields") or [])
        if field.get("is_visible", True)
    }
    skipped: list[str] = []
    for param in params:
        code = str(param.get("code") or "")
        target = str(param.get("filter_column") or code).upper()
        field_id = by_code.get(target)
        if field_id is None or field_id not in applied_fields:
            skipped.append(code)
    return filters, skipped


def render_preview_progress() -> Any:
    """Thanh progress "Đang nạp dữ liệu thử" ở chế độ Xem trước.

    Follow-up 109f2 mục 3b: mặc định ẩn; hiện ngay khi bấm Nạp dữ liệu thử
    (clientside, không chờ server) và ẩn khi fetch xong hoặc lỗi (server).
    """
    return html.Div(
        dmc.Stack(
            [
                dmc.Progress(value=100, animated=True, striped=True, size="sm"),
                dmc.Text("Đang nạp dữ liệu thử…", size="xs", c="dimmed"),
            ],
            gap=4,
        ),
        id="rs-preview-progress-wrap",
        style={"display": "none"},
        **{"aria-live": "polite"},  # type: ignore[arg-type]
    )


def render_preview_filter_bar(detail: dict[str, Any], *, local_only: bool = False) -> Any:
    """Thanh bộ lọc ở chế độ Xem trước: hiện các Bộ lọc báo cáo đã chọn + nút Nạp dữ liệu thử."""
    params = _normalize_preview_params(list(detail.get("params") or []))
    run_btn = dmc.Button(
        "Nạp dữ liệu thử",
        id={"type": "rs-preview-run-btn", "k": "main"},
        size="xs",
        variant="light",
        color="primary",
        leftSection=DashIconify(icon="lucide:play", width=13),
        **{"aria-label": "Nạp dữ liệu thử"},
    )
    if not params:
        return dmc.Group(
            [
                dmc.Text(
                    "Bộ lọc báo cáo đã chọn: Chưa có bộ lọc báo cáo nào được cấu hình.",
                    size="xs",
                    c="dimmed",
                    style={"flex": 1},
                ),
                run_btn,
            ],
            justify="space-between",
            align="center",
            gap="xs",
            className="rs-preview-filter-bar",
        )
    layout_detail = build_param_layout({"params": params}, columns=12)
    ctx = get_current_ctx()
    version_id = int((detail.get("version") or {}).get("id") or 0)
    by_code = {str(p.get("code") or ""): p for p in params}
    options_by_code: dict[str, list[dict[str, str]]] = {}
    for code, p in by_code.items():
        lov = p.get("lov") or {}
        ltype = str(lov.get("lov_type") or "NONE")
        if ltype == "NONE":
            continue
        if ctx is not None:
            options_by_code[code] = _lov_options(ctx, version_id, p, local_only=local_only)
        elif ltype == "STATIC":
            items = lov.get("static_json") or []
            options_by_code[code] = [
                {"label": str(i.get("label", i.get("value"))), "value": str(i.get("value"))}
                for i in items
                if isinstance(i, dict)
            ]

    today_iso = datetime.now().date().isoformat()
    for row in layout_detail.get("rows") or []:
        for entry in row.get("params") or []:
            if entry.get("value") is not None:
                continue
            code = str(entry.get("code") or "")
            src_p = by_code.get(code) or entry
            deft = str(src_p.get("default_type") or "NONE").upper()
            if deft == "TODAY":
                entry["value"] = (
                    today_iso
                    if str(src_p.get("data_type") or "DATE") == "DATE"
                    else f"{today_iso}T00:00:00"
                )
            elif deft == "STATIC" and src_p.get("default_value") not in (None, ""):
                entry["value"] = src_p.get("default_value")
            elif deft == "FIRST_LOV":
                opts = options_by_code.get(code) or []
                if opts:
                    first_v = opts[0]["value"]
                    entry["value"] = (
                        [first_v]
                        if str(src_p.get("control_type") or "") == "MULTI_SELECT"
                        or str(src_p.get("filter_operator") or "") == "IN"
                        else first_v
                    )

    return dmc.Stack(
        [
            dmc.Group(
                [
                    dmc.Text(f"Bộ lọc báo cáo đã chọn ({len(params)})", size="xs", fw=600),
                    dmc.Text(
                        "Điền tham số (nếu cần) rồi bấm Nạp dữ liệu thử để chạy số liệu thật.",
                        size="xs",
                        c="dimmed",
                    ),
                ],
                justify="space-between",
                align="center",
                gap="xs",
            ),
            render_param_form(
                layout_detail,
                options_by_code,
                action=run_btn,
                id_type="rs-preview-param",
            ),
        ],
        gap="xs",
        className="rs-preview-filter-bar",
    )


def _build_schema_preview(
    visual: dict[str, Any],
    bundle: dict[str, Any],
    *,
    fields_by_id: dict[int, dict[str, Any]] | None = None,
    measures_by_id: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Tạo metadata cột cho chế độ Xem trước khung tức thì (không query DB)."""
    if fields_by_id is None or measures_by_id is None:
        _, fields_by_id, measures_by_id = _bundle_index(bundle)
    by_role: dict[str, list[dict[str, Any]]] = {}
    for f in sorted(visual.get("fields") or [], key=lambda x: int(x.get("display_order") or 0)):
        by_role.setdefault(str(f.get("well_role") or ""), []).append(f)
    role_order = ("X", "ROWS", "COLUMNS", "SERIES", "Y", "Y2", "VALUES", "VALUE")
    ordered_fields = [f for role in role_order for f in by_role.get(role, [])]
    columns: list[dict[str, Any]] = []
    for f in ordered_fields:
        display_name, tech_code, is_meas = _field_display_pair(
            bundle,
            field_id=f.get("field_id"),
            measure_id=f.get("measure_id"),
            fields_by_id=fields_by_id,
            measures_by_id=measures_by_id,
        )
        out_name = str(f.get("alias") or tech_code)
        override = f.get("label_override")
        if override:
            header = str(override)
        elif display_name and display_name.upper() != tech_code.upper():
            header = f"{display_name} ({tech_code})"
        else:
            header = tech_code
        dtype = "NUMBER" if is_meas else "STRING"
        if f.get("field_id"):
            fmeta = fields_by_id.get(int(f["field_id"]))
            if fmeta is not None:
                dtype = str(fmeta.get("data_type") or "STRING").upper()
        columns.append(
            {
                "name": out_name,
                "label": header,
                "data_type": dtype,
                "well_role": str(f.get("well_role") or ""),
                "format_mask": f.get("format_mask"),
                "alignment": effective_column_alignment(
                    out_name,
                    f.get("alignment"),
                    data_type=dtype,
                    format_mask=f.get("format_mask"),
                    well_role=str(f.get("well_role") or ""),
                    aggregation=f.get("aggregation"),
                ),
            }
        )
    return {"columns": columns, "rows": []}


def _visual_type_meta(vtype: str | None) -> dict[str, str]:
    key = str(vtype or "TABLE").upper()
    return _VISUAL_TYPE_META.get(
        key,
        {
            "label": key,
            "option_label": key,
            "icon": "lucide:bar-chart-2",
            "default_title": f"Visual {key}",
            "guide": "",
        },
    )


def _visual_readiness_hint(visual: dict[str, Any]) -> str | None:
    """Gợi ý ngắn nếu visual còn thiếu well bắt buộc (trước khi bấm Kiểm tra)."""
    fields = list(visual.get("fields") or [])
    if not fields:
        return "Chưa có trường — bấm + ở panel trái hoặc kéo trường vào Data Wells bên phải."
    vtype = str(visual.get("visual_type") or "TABLE").upper()
    roles = {str(f.get("well_role") or "") for f in fields}
    if vtype in ("BAR", "LINE"):
        if "X" not in roles:
            return "Cần thêm Trục X (Dimension) để phân nhóm."
        if "Y" not in roles:
            return "Cần thêm Giá trị Y (Measure hoặc cột số tổng hợp)."
    elif vtype == "KPI" and "VALUE" not in roles:
        return "KPI cần 1 Giá trị (Measure hoặc cột số tổng hợp)."
    elif vtype == "MATRIX" and not ({"ROWS", "COLUMNS", "VALUES"} <= roles):
        return "Ma trận cần đủ 3 ô: Hàng, Cột và Giá trị."
    return None


def _field_display_pair(
    bundle: dict[str, Any],
    *,
    field_id: int | None,
    measure_id: int | None,
    fields_by_id: dict[int, dict[str, Any]] | None = None,
    measures_by_id: dict[int, dict[str, Any]] | None = None,
) -> tuple[str, str, bool]:
    """Trả về (nhãn_hiển_thị, mã_kỹ_thuật, is_measure) của field hoặc measure (O(1) khi truyền index)."""
    if measure_id is not None:
        mid = int(measure_id)
        m = measures_by_id.get(mid) if measures_by_id is not None else next(
            (x for x in (bundle.get("measures") or []) if int(x["id"]) == mid), None
        )
        if m is not None:
            code = str(m.get("code") or f"M#{mid}")
            name = str(m.get("name") or code)
            return name, code, True
        return f"Measure #{mid}", f"M#{mid}", True
    fid = int(field_id or 0)
    f = fields_by_id.get(fid) if fields_by_id is not None else next(
        (x for x in _visible_fields(bundle) if int(x["id"]) == fid), None
    )
    if f is not None:
        code = str(f.get("field_code") or f.get("source_column") or f"F#{fid}")
        name = str(f.get("display_name") or code)
        return name, code, False
    return f"Field #{field_id}", f"F#{field_id}", False


def _field_options_with_table(
    bundle: dict[str, Any],
    *,
    vis_fields: list[dict[str, Any]] | None = None,
) -> list[dict[str, str]]:
    """Options Select kèm TABLE.FIELD_CODE để không trùng nhãn giữa các bảng."""
    opts: list[dict[str, str]] = []
    for f in (vis_fields if vis_fields is not None else _visible_fields(bundle)):
        name = str(f.get("display_name") or f.get("field_code") or f.get("source_column") or "")
        code = str(f.get("field_code") or f.get("source_column") or "")
        alias = str(f.get("table_alias") or "")
        qualified = f"{alias}.{code}" if alias else code
        opts.append({"label": f"{name} ({qualified})", "value": str(f["id"])})
    return opts


def _well_field_short_tag(f: dict[str, Any], bundle: dict[str, Any]) -> str:
    label = _field_label(bundle, field_id=f.get("field_id"), measure_id=f.get("measure_id"))
    agg = str(f.get("aggregation") or "").upper()
    if agg and agg != "NONE":
        return f"{label} ({agg})"
    dp = str(f.get("date_part") or "").upper()
    if dp:
        return f"{label} ({dp})"
    return label


def _chip_suffix(f: dict[str, Any]) -> str:
    parts: list[str] = []
    agg = str(f.get("aggregation") or "").upper()
    if agg and agg != "NONE":
        parts.append(agg)
    dp = str(f.get("date_part") or "").upper()
    if dp:
        parts.append(dp)
    sort_dir = str(f.get("sort_direction") or "").upper()
    if sort_dir == "ASC":
        parts.append("↑")
    elif sort_dir == "DESC":
        parts.append("↓")
    return f" · {' '.join(parts)}" if parts else ""


def _render_canvas_chip(
    visual_code: str,
    f: dict[str, Any],
    idx: int,
    bundle: dict[str, Any],
    *,
    is_editable: bool = True,
    role_prefix: str | None = None,
    fields_by_id: dict[int, dict[str, Any]] | None = None,
    measures_by_id: dict[int, dict[str, Any]] | None = None,
) -> Any:
    """Một chip/badge cột có thể kéo đổi vị trí ngay bên trong Card Canvas."""
    display_name, tech_code, is_meas = _field_display_pair(
        bundle,
        field_id=f.get("field_id"),
        measure_id=f.get("measure_id"),
        fields_by_id=fields_by_id,
        measures_by_id=measures_by_id,
    )
    well_role = str(f.get("well_role") or "")
    is_meas_well = is_meas or well_role in _MEASURE_WELLS_UI
    well_group = "MEAS" if well_role in _MEASURE_WELLS_UI else ("DIM" if well_role == "X" else well_role)
    chip_cls = "rs-field-chip rs-chip-meas" if is_meas_well else "rs-field-chip"
    parts: list[Any] = []
    if is_editable:
        parts.append(
            html.Span(
                DashIconify(icon="lucide:grip-vertical", width=11),
                className="rs-chip-grip",
            )
        )
    if role_prefix:
        parts.append(dmc.Badge(role_prefix, size="xs", variant="light", radius="sm"))
    elif is_meas_well:
        parts.append(dmc.Badge("M", size="xs", variant="light", color="violet", radius="sm"))
    parts.append(dmc.Text(display_name, size="xs", fw=600, className="rs-chip-label"))
    parts.append(
        dmc.Text(
            f"{tech_code}{_chip_suffix(f)}",
            size="xs",
            c="dimmed",
            className="rh-code rs-chip-code",
        )
    )
    # Follow-up 109f mục 5: không vẽ nút X trên chip trong card canvas —
    # gỡ field chỉ ở Data Well panel Thiết lập (rs-well-remove).
    return html.Div(
        dmc.Group(parts, gap=4, align="center", wrap="nowrap"),
        className=chip_cls,
        **{
            "data-visual-code": visual_code,
            "data-field-idx": str(idx),
            "data-well-role": well_role,
            "data-well-group": well_group,
        },  # type: ignore[arg-type]
    )


def _render_visual_schematic(
    visual: dict[str, Any],
    bundle: dict[str, Any],
    *,
    is_editable: bool = True,
    fields_by_id: dict[int, dict[str, Any]] | None = None,
    measures_by_id: dict[int, dict[str, Any]] | None = None,
) -> Any:
    """Khung mô phỏng trực quan bên trong Card Thiết kế dùng chip/badge kéo thả được."""
    if fields_by_id is None or measures_by_id is None:
        _, fields_by_id, measures_by_id = _bundle_index(bundle)
    code = str(visual.get("code") or "")
    vtype = str(visual.get("visual_type") or "TABLE").upper()
    fields = list(visual.get("fields") or [])
    indexed_by_role: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for idx, f in enumerate(fields):
        indexed_by_role.setdefault(str(f.get("well_role") or ""), []).append((idx, f))

    if vtype == "TABLE":
        ordered_cols = [*indexed_by_role.get("X", []), *indexed_by_role.get("Y", [])]
        if not ordered_cols:
            return html.Div(
                dmc.Text("Bảng trống — bấm + ở panel trái để thêm cột hiển thị", size="xs", c="dimmed"),
                className="rs-card-wire",
            )
        chips = [
            _render_canvas_chip(
                code, f, idx, bundle, is_editable=is_editable, fields_by_id=fields_by_id, measures_by_id=measures_by_id
            )
            for idx, f in ordered_cols
        ]
        return html.Div(
            html.Div(chips, className="rs-wire-chips"),
            className="rs-card-wire",
        )

    if vtype == "MATRIX":
        role_tags = [("ROWS", "Hàng"), ("COLUMNS", "Cột"), ("VALUES", "Giá trị")]
        chips = [
            _render_canvas_chip(
                code,
                f,
                idx,
                bundle,
                is_editable=is_editable,
                role_prefix=tag,
                fields_by_id=fields_by_id,
                measures_by_id=measures_by_id,
            )
            for role, tag in role_tags
            for idx, f in indexed_by_role.get(role, [])
        ]
        if not chips:
            return html.Div(
                dmc.Text("Ma trận trống — thêm Hàng, Cột và Giá trị", size="xs", c="dimmed"),
                className="rs-card-wire",
            )
        return html.Div(html.Div(chips, className="rs-wire-chips"), className="rs-card-wire")

    if vtype == "KPI":
        vals = indexed_by_role.get("VALUE", [])
        if vals:
            idx0, f0 = vals[0]
            chip_or_text: Any = _render_canvas_chip(
                code, f0, idx0, bundle, is_editable=is_editable, fields_by_id=fields_by_id, measures_by_id=measures_by_id
            )
            mask = f0.get("format_mask")
        else:
            chip_or_text = dmc.Text("Chưa chọn Giá trị", size="xs", c="dimmed")
            mask = None
        return html.Div(
            html.Div(
                [
                    dmc.Stack(
                        [
                            chip_or_text,
                            dmc.Text(f"Định dạng: {mask}" if mask else "Tổng hợp KPI", size="xs", c="dimmed"),
                        ],
                        gap=2,
                    ),
                    html.Div("--", className="rs-wire-kpi-val rh-code"),
                ],
                className="rs-wire-kpi",
            ),
            className="rs-card-wire",
        )

    graphic = (
        html.Div(
            [html.Div(className=f"rs-wire-bar rs-wire-bar-{i}") for i in (1, 2, 3, 4)],
            className="rs-wire-bars",
        )
        if vtype == "BAR"
        else html.Div(DashIconify(icon="lucide:trending-up", width=22), className="rs-wire-line-box")
    )
    chart_chips = [
        _render_canvas_chip(
            code,
            f,
            idx,
            bundle,
            is_editable=is_editable,
            role_prefix=tag,
            fields_by_id=fields_by_id,
            measures_by_id=measures_by_id,
        )
        for role, tag in (("X", "X"), ("Y", "Y"), ("Y2", "Y2"), ("SERIES", "Chuỗi"))
        for idx, f in indexed_by_role.get(role, [])
    ]
    chip_area: Any = (
        html.Div(chart_chips, className="rs-wire-chips", style={"flex": 1, "minWidth": 0})
        if chart_chips
        else dmc.Text("Chưa gắn trục X / Giá trị Y", size="xs", c="dimmed")
    )
    return html.Div(
        html.Div([graphic, chip_area], className="rs-wire-chart"),
        className="rs-card-wire",
    )


def _render_quick_add_buttons(*, is_editable: bool, slot: str = "canvas") -> list[Any]:
    return [
        dmc.Button(
            _VISUAL_TYPE_META[vt]["label"],
            id={"type": "rs-quick-add-visual", "vtype": vt, "slot": slot},
            size="xs",
            variant="light",
            color="primary",
            disabled=not is_editable,
            leftSection=DashIconify(icon=_VISUAL_TYPE_META[vt]["icon"], width=13),
            **{"aria-label": f"Thêm visual {_VISUAL_TYPE_META[vt]['label']}"},
        )
        for vt in _VISUAL_TYPE_ORDER
    ]


def _render_canvas_toolbar(*, is_editable: bool, has_visuals: bool) -> Any:
    if is_editable:
        return html.Div(
            [
                dmc.Group(
                    [
                        dmc.Text("Thêm visual:", size="xs", fw=600, c="dimmed"),
                        *_render_quick_add_buttons(is_editable=True, slot="canvas"),
                    ],
                    gap=6,
                    wrap="wrap",
                    align="center",
                ),
            ],
            className="rs-canvas-toolbar",
        )
    if has_visuals:
        return html.Div(
            dmc.Text(
                "Đang xem cấu hình đã phát hành — click vào từng card để xem Data Wells bên phải, hoặc bấm Xem trước để xem số liệu.",
                size="xs",
                c="dimmed",
            ),
            className="rs-canvas-toolbar",
        )
    return None


def render_canvas_panel(
    detail: dict[str, Any],
    *,
    preview_mode: bool = False,
    previews: dict[str, Any] | None = None,
    selection: dict[str, Any] | None = None,
    dark_mode: bool = False,
    is_editable: bool | None = None,
) -> Any:
    """Panel giữa: mỗi vùng Table / Chart hiển thị thành 1 Tab riêng (không cuộn chồng dọc)."""
    detail = _hydrate_detail(detail) or detail
    editable = _is_detail_editable(detail) if is_editable is None else bool(is_editable)
    visuals = sorted(detail.get("visuals") or [], key=lambda v: int(v.get("display_order") or 0))
    sel_code = str((selection or {}).get("visual_code") or "")
    bundle = detail.get("model") or {}
    _, fields_by_id, measures_by_id = _bundle_index(bundle)
    nodes: list[Any] = []
    fetched = bool((previews or {}).get("fetched"))
    if not preview_mode:
        toolbar = _render_canvas_toolbar(is_editable=editable, has_visuals=bool(visuals))
        if toolbar is not None:
            nodes.append(toolbar)
    if not visuals:
        nodes.append(
            dmc.Tabs(
                [
                    empty_state(
                        title="Chưa có visual",
                        description=(
                            "Chọn loại biểu đồ ở thanh trên (Bảng, Matrix, Thẻ KPI, Cột, Đường) hoặc "
                            "chọn trường ở panel trái rồi bấm + để thêm visual đầu tiên."
                        ),
                        icon="lucide:bar-chart-2",
                        action=html.Div(
                            dmc.Stack(
                                [
                                    dmc.Text("Quy trình nhanh 3 bước:", size="xs", fw=600),
                                    dmc.Text("1. Tạo visual theo loại mong muốn bằng các nút phía trên.", size="xs", c="dimmed"),
                                    dmc.Text("2. Bấm + ở panel Trường & Chỉ số để đưa cột/measure vào visual đang chọn.", size="xs", c="dimmed"),
                                    dmc.Text("3. Bấm Xem trước để kiểm tra bố cục cột và bộ lọc rồi Lưu nháp và Phát hành.", size="xs", c="dimmed"),
                                ],
                                gap=2,
                            ),
                            className="rs-empty-steps",
                        ),
                    )
                ],
                id="rs-canvas-tabs",
                value=None,
                className="rs-canvas-tabs",
            )
        )
        return html.Div(nodes, className="rs-canvas-stack")

    vis_codes = [str(v.get("code")) for v in visuals]
    active_code = sel_code if sel_code in vis_codes else vis_codes[0]
    preview_results = (previews or {}).get("results") or {}
    tab_headers: list[Any] = []
    tab_panels: list[Any] = []

    for vis in visuals:
        code = str(vis.get("code"))
        is_sel = code == active_code
        vtype = str(vis.get("visual_type") or "TABLE")
        meta = _visual_type_meta(vtype)
        title_txt = str(vis.get("title") or code)
        f_count = len(vis.get("fields") or [])
        prev_item = preview_results.get(code) if preview_mode else None
        has_prev_err = isinstance(prev_item, dict) and prev_item.get("state") == "error"
        tab_badge = dmc.Badge(
            "Lỗi" if has_prev_err else str(f_count),
            size="xs",
            variant="light",
            color="red" if has_prev_err else ("gray" if f_count else "orange"),
        )
        tab_headers.append(
            dmc.TabsTab(
                title_txt,
                value=code,
                leftSection=DashIconify(icon=meta["icon"], width=13),
                rightSection=tab_badge,
                className="rs-canvas-tab",
                **{"data-visual-tab": code},
            )
        )

        if preview_mode:
            panel_body: Any = dmc.Stack(
                [
                    dmc.Group(
                        [
                            dmc.Group(
                                [
                                    dmc.Text(title_txt, fw=600, size="sm"),
                                    dmc.Badge(meta["label"], size="xs", variant="light"),
                                ],
                                gap="xs",
                            ),
                            dmc.Tooltip(
                                label="Xem SQL tự sinh",
                                children=dmc.ActionIcon(
                                    DashIconify(icon="lucide:code", width=14),
                                    id={"type": "rs-visual-sql-btn", "code": code},
                                    variant="subtle",
                                    color="gray",
                                    size="sm",
                                    **{"aria-label": f"Xem SQL tự sinh của visual {code}"},
                                ),
                            ),
                        ],
                        justify="space-between",
                        align="center",
                        wrap="nowrap",
                    ),
                    _preview_visual_node(
                        vis,
                        preview_results.get(code),
                        dark_mode=dark_mode,
                        bundle=bundle,
                        fetched=fetched,
                        fields_by_id=fields_by_id,
                        measures_by_id=measures_by_id,
                    ),
                ],
                gap="xs",
            )
        else:
            readiness_hint = _visual_readiness_hint(vis)
            # Nút hành động + nút SQL nằm NGOÀI div clickable chọn visual:
            # tránh click bubble lên n_clicks của card_body gây race state cũ.
            card_body = html.Div(
                [
                    dmc.Group(
                        [
                            html.Span(
                                DashIconify(icon="lucide:grip-vertical", width=13),
                                className="rs-drag-handle",
                            ),
                            dmc.Stack(
                                [
                                    dmc.Text(title_txt, fw=600, size="sm"),
                                    dmc.Text(
                                        f"{code} · {vtype} · Cao {vis.get('height_size')}",
                                        size="xs",
                                        c="dimmed",
                                    ),
                                ],
                                gap=2,
                                style={"flex": 1, "minWidth": 0},
                            ),
                            dmc.Badge(
                                meta["label"],
                                size="xs",
                                variant="light",
                                leftSection=DashIconify(icon=meta["icon"], width=12),
                            ),
                        ],
                        gap="xs",
                        align="flex-start",
                        wrap="nowrap",
                    ),
                ],
                id={"type": "rs-visual-card", "code": code},
                n_clicks=0,
                className="rs-visual-card-body",
                style={"flex": 1, "minWidth": 0},
                **{"data-visual-code": code, "role": "button", "tabIndex": "0"},  # type: ignore[arg-type]
            )
            card_head = dmc.Group(
                [
                    card_body,
                    dmc.Tooltip(
                        label="Xem SQL tự sinh",
                        children=dmc.ActionIcon(
                            DashIconify(icon="lucide:code", width=14),
                            id={"type": "rs-visual-sql-btn", "code": code},
                            variant="subtle",
                            color="gray",
                            size="sm",
                            **{"aria-label": f"Xem SQL tự sinh của visual {code}"},
                        ),
                    ),
                ],
                gap="xs",
                align="flex-start",
                wrap="nowrap",
            )
            card_items: list[Any] = [
                card_head,
                _render_visual_schematic(
                    vis,
                    bundle,
                    is_editable=editable,
                    fields_by_id=fields_by_id,
                    measures_by_id=measures_by_id,
                ),
            ]
            if readiness_hint:
                card_items.append(html.Div(readiness_hint, className="rs-card-hint"))
            card_items.append(
                dmc.Group(
                    [
                        dmc.Tooltip(
                            label="Chuyển tab sang trái",
                            children=dmc.ActionIcon(
                                DashIconify(icon="lucide:arrow-left", width=14),
                                id={"type": "rs-visual-move-up", "code": code},
                                variant="subtle",
                                color="gray",
                                size="sm",
                                disabled=not editable,
                                **{"aria-label": f"Di chuyển visual {code} lên"},
                            ),
                        ),
                        dmc.Tooltip(
                            label="Chuyển tab sang phải",
                            children=dmc.ActionIcon(
                                DashIconify(icon="lucide:arrow-right", width=14),
                                id={"type": "rs-visual-move-down", "code": code},
                                variant="subtle",
                                color="gray",
                                size="sm",
                                disabled=not editable,
                                **{"aria-label": f"Di chuyển visual {code} xuống"},
                            ),
                        ),
                        dmc.Tooltip(
                            label="Nhân bản tab visual",
                            children=dmc.ActionIcon(
                                DashIconify(icon="lucide:copy", width=14),
                                id={"type": "rs-visual-duplicate", "code": code},
                                variant="subtle",
                                color="gray",
                                size="sm",
                                disabled=not editable,
                                **{"aria-label": f"Nhân bản visual {code}"},
                            ),
                        ),
                        dmc.Tooltip(
                            label="Xóa tab visual",
                            children=dmc.ActionIcon(
                                DashIconify(icon="lucide:trash-2", width=14),
                                id={"type": "rs-visual-delete", "code": code},
                                variant="subtle",
                                color="red",
                                size="sm",
                                disabled=not editable,
                                **{"aria-label": f"Xóa visual {code}"},
                            ),
                        ),
                    ],
                    gap=4,
                    justify="flex-end",
                    mt=4,
                )
            )
            panel_body = html.Div(
                card_items,
                className="rs-visual-card rs-selected" if is_sel else "rs-visual-card",
                **{"data-visual-code": code},  # type: ignore[arg-type]
            )

        tab_panels.append(
            dmc.TabsPanel(
                panel_body,
                value=code,
                className="rs-canvas-tab-panel",
            )
        )

    nodes.append(
        dmc.Tabs(
            [
                dmc.TabsList(tab_headers, className="rs-canvas-tabs-list"),
                *tab_panels,
            ],
            id="rs-canvas-tabs",
            value=active_code,
            className="rs-canvas-tabs",
        )
    )
    return html.Div(nodes, className="rs-canvas-stack")


def _preview_visual_node(
    visual: dict[str, Any],
    item: dict[str, Any] | None,
    *,
    dark_mode: bool = False,
    bundle: dict[str, Any] | None = None,
    fetched: bool = False,
    fields_by_id: dict[int, dict[str, Any]] | None = None,
    measures_by_id: dict[int, dict[str, Any]] | None = None,
) -> Any:
    """Một visual trong chế độ Xem trước: mặc định khung schema; khi đã nạp thì data/error."""
    if not fetched:
        return render_semantic_visual(
            visual,
            _build_schema_preview(
                visual,
                bundle or {},
                fields_by_id=fields_by_id,
                measures_by_id=measures_by_id,
            ),
            state="schema",
            dark_mode=dark_mode,
        )
    if item is None:
        return render_semantic_visual(visual, None, state="loading")
    if item.get("state") == "error":
        return render_semantic_visual(
            visual, None, state="error", error_message=str(item.get("error") or "")
        )
    return render_semantic_visual(
        visual,
        item.get("data"),
        state="data",
        dark_mode=dark_mode,
        show_truncation_banner=False,
    )


def _render_chart_config_controls(visual: dict[str, Any], *, editable: bool) -> list[Any]:
    """Hiển thị tùy chọn cấu hình nhanh theo từng loại biểu đồ mở rộng."""
    vtype = str(visual.get("visual_type") or "").upper()
    code = str(visual.get("code") or "")
    cfg = dict(visual.get("config") or {})
    if vtype == "BAR":
        return [
            dmc.Group(
                [
                    dmc.Select(
                        id={"type": "rs-cfg-bar-mode", "code": code},
                        label="Kiểu cột",
                        data=[
                            {"label": "Nhóm", "value": "group"},
                            {"label": "Xếp chồng", "value": "stack"},
                        ],
                        value=str(cfg.get("bar_mode") or "group"),
                        size="xs",
                        disabled=not editable,
                        style={"flex": 1},
                    ),
                    dmc.Select(
                        id={"type": "rs-cfg-bar-orient", "code": code},
                        label="Hướng",
                        data=[
                            {"label": "Cột dọc", "value": "v"},
                            {"label": "Cột ngang", "value": "h"},
                        ],
                        value=str(cfg.get("orientation") or "v"),
                        size="xs",
                        disabled=not editable,
                        style={"flex": 1},
                    ),
                ],
                gap="xs",
            )
        ]
    if vtype == "AREA":
        return [
            dmc.Checkbox(
                id={"type": "rs-cfg-area-stacked", "code": code},
                label="Xếp chồng các vùng",
                checked=bool(cfg.get("stacked")),
                size="xs",
                disabled=not editable,
            )
        ]
    if vtype in ("PIE", "DONUT"):
        return [
            dmc.Checkbox(
                id={"type": "rs-cfg-pie-percent", "code": code},
                label="Hiển thị phần trăm (%)",
                checked=bool(cfg.get("show_percent", True)),
                size="xs",
                disabled=not editable,
            )
        ]
    return []


def _well_field_row(
    visual: dict[str, Any],
    f: dict[str, Any],
    idx: int,
    bundle: dict[str, Any],
    *,
    is_editable: bool = True,
    fields_by_id: dict[int, dict[str, Any]] | None = None,
    measures_by_id: dict[int, dict[str, Any]] | None = None,
) -> Any:
    """Một chip gọn trong Data Well (mở rộng tùy chỉnh Agg/Sort/Format khi cần)."""
    if fields_by_id is None or measures_by_id is None:
        _, fields_by_id, measures_by_id = _bundle_index(bundle)
    code = str(visual.get("code"))
    display_name, label, is_meas = _field_display_pair(
        bundle,
        field_id=f.get("field_id"),
        measure_id=f.get("measure_id"),
        fields_by_id=fields_by_id,
        measures_by_id=measures_by_id,
    )
    well_role = str(f.get("well_role") or "")
    field_meta = fields_by_id.get(int(f.get("field_id") or 0)) if f.get("measure_id") is None else None
    badges: list[Any] = []
    if is_meas:
        badges.append(dmc.Badge("M", size="xs", variant="light", color="violet"))
    agg = str(f.get("aggregation") or "").upper()
    if agg and agg != "NONE":
        badges.append(dmc.Badge(agg, size="xs", variant="light"))
    dp = str(f.get("date_part") or "").upper()
    if dp:
        badges.append(dmc.Badge(dp, size="xs", variant="light"))
    sdir = str(f.get("sort_direction") or "").upper()
    if sdir in ("ASC", "DESC"):
        badges.append(dmc.Badge("↑" if sdir == "ASC" else "↓", size="xs", variant="outline"))
    if f.get("format_mask"):
        badges.append(dmc.Badge(str(f["format_mask"]), size="xs", variant="outline"))
    align_val = str(f.get("alignment") or "").upper()
    if align_val in ("LEFT", "CENTER", "RIGHT"):
        align_lbl = {"LEFT": "Trái", "CENTER": "Giữa", "RIGHT": "Phải"}[align_val]
        badges.append(dmc.Badge(align_lbl, size="xs", variant="outline"))
    shown_title = str(f.get("label_override") or "").strip() or display_name

    summary_node = html.Summary(
        [
            dmc.Stack(
                [
                    dmc.Text(
                        shown_title,
                        size="xs",
                        fw=600,
                        style={"overflow": "hidden", "textOverflow": "ellipsis", "whiteSpace": "nowrap"},
                    ),
                    dmc.Text(label, size="xs", c="dimmed", className="rh-code"),
                ],
                gap=0,
                style={"flex": 1, "minWidth": 0},
            ),
            dmc.Group(
                [*badges, DashIconify(icon="lucide:sliders-horizontal", width=12)],
                gap=4,
                wrap="nowrap",
                align="center",
            ),
        ],
        className="rs-well-summary",
    )

    sub_controls: list[Any] = []
    if f.get("measure_id") is None and well_role in _MEASURE_WELLS_UI:
        options = [
            a
            for a in allowed_aggregations_for(str((field_meta or {}).get("data_type") or ""))
            if a != "NONE"
        ]
        sub_controls.append(
            dmc.Select(
                id={"type": "rs-well-agg", "code": code, "idx": idx},
                data=[{"label": a, "value": a} for a in options],
                value=str(f.get("aggregation") or "NONE"),
                size="xs",
                w=90,
                disabled=not is_editable,
                **{"aria-label": f"Aggregation của {label}"},
            )
        )
    elif (
        f.get("measure_id") is None
        and well_role in _DIMENSION_WELLS_UI
        and str((field_meta or {}).get("data_type") or "").upper() in _DATE_TYPES
    ):
        sub_controls.append(
            dmc.Select(
                id={"type": "rs-well-datepart", "code": code, "idx": idx},
                data=[
                    {"label": "Nguyên gốc", "value": ""},
                    {"label": "Ngày", "value": "DAY"},
                    {"label": "Tháng", "value": "MONTH"},
                    {"label": "Quý", "value": "QUARTER"},
                    {"label": "Năm", "value": "YEAR"},
                ],
                value=str(f.get("date_part") or ""),
                size="xs",
                w=96,
                disabled=not is_editable,
                **{"aria-label": f"Phân cấp ngày của {label}"},
            )
        )
    sub_controls.extend(
        [
            dmc.Select(
                id={"type": "rs-well-sort", "code": code, "idx": idx},
                data=[
                    {"label": "Không sắp xếp", "value": ""},
                    {"label": "Tăng dần", "value": "ASC"},
                    {"label": "Giảm dần", "value": "DESC"},
                ],
                value=str(f.get("sort_direction") or ""),
                size="xs",
                w=118,
                disabled=not is_editable,
                **{"aria-label": f"Sắp xếp của {label}"},
            ),
            dmc.TextInput(
                id={"type": "rs-well-format", "code": code, "idx": idx},
                value=str(f.get("format_mask") or ""),
                placeholder="#,##0.00",
                size="xs",
                debounce=300,
                disabled=not is_editable,
                style={"flex": 1, "minWidth": 72},
                **{"aria-label": f"Định dạng của {label}"},
            ),
            dmc.TextInput(
                id={"type": "rs-well-label", "code": code, "idx": idx},
                value=str(f.get("label_override") or ""),
                placeholder=f"Tiêu đề ({display_name})",
                size="xs",
                debounce=300,
                disabled=not is_editable,
                style={"flex": "1 1 130px", "minWidth": 110},
                **{"aria-label": f"Tiêu đề cột của {label}"},
            ),
            dmc.Select(
                id={"type": "rs-well-align", "code": code, "idx": idx},
                data=[
                    {"label": "Canh mặc định", "value": ""},
                    {"label": "Canh trái", "value": "LEFT"},
                    {"label": "Canh giữa", "value": "CENTER"},
                    {"label": "Canh phải", "value": "RIGHT"},
                ],
                value=str(f.get("alignment") or ""),
                size="xs",
                w=116,
                disabled=not is_editable,
                **{"aria-label": f"Canh lề của {label}"},
            ),
        ]
    )
    return html.Div(
        [
            html.Details(
                [
                    summary_node,
                    html.Div(
                        dmc.Group(sub_controls, gap=4, align="center", wrap="wrap"),
                        className="rs-well-controls",
                    ),
                ],
                className="rs-well-details",
            ),
            dmc.ActionIcon(
                DashIconify(icon="lucide:x", width=13),
                id={"type": "rs-well-remove", "code": code, "idx": idx},
                variant="subtle",
                color="gray",
                size="xs",
                disabled=not is_editable,
                **{"aria-label": f"Gỡ {label} khỏi visual"},
            ),
        ],
        className="rs-well-chip",
    )


def _render_report_params_section(
    detail: dict[str, Any],
    *,
    is_editable: bool,
    field_options: list[dict[str, str]] | None = None,
) -> list[Any]:
    """Khối cấu hình tham số báo cáo (RECON_RPT_PARAM) hiển thị trên Viewer."""
    bundle = detail.get("model") or {}
    params = list(detail.get("params") or [])
    nodes: list[Any] = [
        dmc.Divider(),
        dmc.Group(
            [
                dmc.Text("Tham số / Bộ lọc báo cáo (Viewer)", fw=700, size="xs"),
                dmc.Button(
                    "Cấu hình Tham số & LOV",
                    id={"type": "rs-param-open-modal-btn", "k": "main"},
                    variant="light",
                    color="primary",
                    size="compact-xs",
                    leftSection=DashIconify(icon="lucide:sliders", width=12),
                    **{"aria-label": "Mở cấu hình đầy đủ Tham số, LOV và Layout 12 cột"},
                ),
            ],
            justify="space-between",
            align="center",
        ),
    ]
    for p in params:
        pcode = str(p.get("code") or "")
        lov_txt, lov_color = _lov_badge_text(p.get("lov"))
        r_no = int(p.get("display_row") or 1)
        span_no = int(p.get("grid_span") or 6)
        nodes.append(
            dmc.Paper(
                withBorder=True,
                p="xs",
                radius="sm",
                children=dmc.Group(
                    [
                        dmc.Stack(
                            [
                                dmc.Text(
                                    f"{p.get('label') or pcode} ({p.get('filter_column') or pcode} {p.get('filter_operator') or '='})",
                                    size="xs",
                                    fw=600,
                                    className="rh-code",
                                ),
                                dmc.Group(
                                    [
                                        dmc.Badge(
                                            str(p.get("control_type") or "TEXT"),
                                            size="xs",
                                            variant="outline",
                                            color="gray",
                                            tt="none",
                                        ),
                                        dmc.Badge(
                                            lov_txt,
                                            size="xs",
                                            variant="light",
                                            color=lov_color,
                                            tt="none",
                                        ),
                                        dmc.Badge(
                                            f"H{r_no} · {span_no}/12",
                                            size="xs",
                                            variant="light",
                                            color="blue",
                                            tt="none",
                                        ),
                                    ],
                                    gap=4,
                                ),
                            ],
                            gap=2,
                            style={"flex": 1, "minWidth": 0},
                        ),
                        dmc.Group(
                            [
                                dmc.ActionIcon(
                                    DashIconify(icon="lucide:settings-2", width=13),
                                    id={"type": "rs-param-edit-btn", "code": pcode},
                                    variant="subtle",
                                    color="blue",
                                    size="xs",
                                    **{"aria-label": f"Cấu hình LOV & Layout cho {pcode}"},
                                ),
                                dmc.ActionIcon(
                                    DashIconify(icon="lucide:x", width=13),
                                    id={"type": "rs-param-remove", "code": pcode},
                                    variant="subtle",
                                    color="gray",
                                    size="xs",
                                    disabled=not is_editable,
                                    **{"aria-label": f"Xóa tham số {pcode}"},
                                ),
                            ],
                            gap=2,
                            wrap="nowrap",
                        ),
                    ],
                    gap="xs",
                    justify="space-between",
                    wrap="nowrap",
                ),
            )
        )
    if not params:
        nodes.append(dmc.Text("Chưa có tham số báo cáo nào.", size="xs", c="dimmed"))
    if field_options is None:
        field_options = _field_options_with_table(bundle)
    nodes.append(
        dmc.Stack(
            [
                dmc.Group(
                    [
                        dmc.Select(
                            id={"type": "rs-param-field", "k": "main"},
                            data=field_options,
                            placeholder="Tìm & chọn trường lọc...",
                            size="xs",
                            searchable=True,
                            nothingFoundMessage="Không tìm thấy trường",
                            clearable=True,
                            disabled=not is_editable,
                            style={"flex": 1},
                        ),
                        dmc.Select(
                            id={"type": "rs-param-op", "k": "main"},
                            data=PARAM_OPERATOR_OPTIONS,
                            value="=",
                            size="xs",
                            w=125,
                            disabled=not is_editable,
                        ),
                    ],
                    gap="xs",
                    wrap="nowrap",
                ),
                dmc.Group(
                    [
                        dmc.TextInput(
                            id={"type": "rs-param-label", "k": "main"},
                            placeholder="Nhãn hiển thị ở Viewer...",
                            size="xs",
                            disabled=not is_editable,
                            style={"flex": 1},
                        ),
                        dmc.Button(
                            "Thêm bộ lọc",
                            id={"type": "rs-param-add-btn", "k": "main"},
                            variant="light",
                            color="primary",
                            size="xs",
                            leftSection=DashIconify(icon="lucide:plus", width=13),
                            disabled=not is_editable,
                            **{"aria-label": "Thêm tham số báo cáo"},
                        ),
                    ],
                    gap="xs",
                    wrap="nowrap",
                ),
            ],
            gap="xs",
        )
    )
    return nodes


def render_sync_model_control(detail: dict[str, Any], *, is_editable: bool) -> Any:
    """Nút đồng bộ thêm trường của bảng khi Semantic Model có chỉnh sửa / phát hành bản mới."""
    detail = _hydrate_detail(detail) or detail
    bundle = detail.get("model") or {}
    m_info = bundle.get("model") or {}
    m_ver = bundle.get("version") or {}
    cur_vid = int(m_ver.get("id") or 0)
    cur_vno = int(m_ver.get("version_no") or 0)
    active_vid = m_info.get("active_version_id")
    active_vno = m_info.get("active_version_no")
    has_newer = active_vid is not None and int(active_vid) != cur_vid

    if has_newer:
        tip = (
            f"Model có bản mới (v{cur_vno} → v{active_vno}) — bấm để nạp thêm trường & đồng bộ sang báo cáo"
            if is_editable
            else f"Model có bản mới v{active_vno} — bấm 'Tạo bản nháp mới' ở góc phải trên trước khi đồng bộ"
        )
        return dmc.Tooltip(
            label=tip,
            children=dmc.Button(
                f"Đồng bộ v{active_vno}",
                id="rs-sync-model-btn",
                size="compact-xs",
                variant="light",
                color="orange",
                leftSection=DashIconify(icon="lucide:refresh-cw", width=12),
                disabled=not is_editable,
                **{"aria-label": "Đồng bộ trường từ Semantic Model mới nhất"},
            ),
        )
    tip_norm = (
        "Tải lại thêm trường của bảng từ Semantic Model (trường hợp có chỉnh lại model)"
        if is_editable
        else "Bấm 'Tạo bản nháp mới' trước khi đồng bộ trường từ Model"
    )
    return dmc.Tooltip(
        label=tip_norm,
        children=dmc.ActionIcon(
            DashIconify(icon="lucide:refresh-cw", width=13),
            id="rs-sync-model-btn",
            size="sm",
            variant="subtle",
            color="blue",
            disabled=not is_editable,
            **{"aria-label": "Đồng bộ trường từ Semantic Model"},
        ),
    )


def render_settings_panel(
    detail: dict[str, Any],
    selection: dict[str, Any] | None = None,
    *,
    is_editable: bool | None = None,
    active_tab: str | None = None,
) -> Any:
    """Panel phải: tab Visual (loại, Data Wells, bộ lọc) + tab Bộ lọc báo cáo (Viewer)."""
    detail = _hydrate_detail(detail) or detail
    editable = _is_detail_editable(detail) if is_editable is None else bool(is_editable)
    visuals = list(detail.get("visuals") or [])
    sel_code = (selection or {}).get("visual_code")
    selected = next((v for v in visuals if str(v.get("code")) == str(sel_code)), None) if sel_code else None
    bundle = detail.get("model") or {}
    vis_fields, fields_by_id, measures_by_id = _bundle_index(bundle)
    field_options = _field_options_with_table(bundle, vis_fields=vis_fields)
    params_count = len(detail.get("params") or [])
    default_tab = active_tab or ("visual" if selected is not None else "report")

    if selected is None:
        visual_nodes: list[Any] = [
            dmc.Text("Thiết lập biểu đồ & dữ liệu", fw=700, size="xs"),
            dmc.Text(
                "Chọn một visual trên canvas để thiết lập loại biểu đồ, Data Wells, format và bộ lọc.",
                size="xs",
                c="dimmed",
            ),
        ]
        if editable:
            visual_nodes.append(
                dmc.Group(
                    _render_quick_add_buttons(is_editable=True, slot="settings"),
                    gap=4,
                    wrap="wrap",
                )
            )
    else:
        code = str(selected.get("code"))
        vtype = str(selected.get("visual_type") or "TABLE").upper()
        meta = _visual_type_meta(vtype)
        visual_nodes = [
            dmc.Text(f"Visual {code}", fw=700, size="xs"),
            dmc.TextInput(
                id="rs-set-title",
                label="Tiêu đề biểu đồ",
                value=str(selected.get("title") or ""),
                size="xs",
                debounce=300,
                disabled=not editable,
            ),
            dmc.Select(
                id="rs-set-type",
                label="Loại visual",
                data=[
                    {"label": _VISUAL_TYPE_META[t]["option_label"], "value": t}
                    for t in _VISUAL_TYPE_ORDER
                ],
                value=vtype,
                leftSection=DashIconify(icon=meta["icon"], width=14),
                size="xs",
                disabled=not editable,
            ),
        ]
        if meta.get("guide"):
            visual_nodes.append(
                html.Div(
                    dmc.Text(meta["guide"], size="xs", c="dimmed"),
                    className="rs-type-guide",
                )
            )
        visual_nodes.extend(
            [
                # Follow-up 109f mục 1: bỏ dropdown "Rộng (cột)" — mọi card
                # luôn full width; chỉ còn chọn Cao (S/M/L).
                dmc.Select(
                    id="rs-set-height-size",
                    label="Cao",
                    data=[{"label": s, "value": s} for s in ("S", "M", "L")],
                    value=str(selected.get("height_size") or "M"),
                    size="xs",
                    disabled=not editable,
                    style={"flex": 1},
                ),
                *_render_chart_config_controls(selected, editable=editable),
                dmc.Divider(),
            ]
        )
        fields = list(selected.get("fields") or [])
        for role in _VISUAL_WELLS_UI.get(vtype, ()):
            visual_nodes.append(dmc.Text(_WELL_LABELS.get(role, role), fw=600, size="xs"))
            well_rows: list[Any] = []
            for idx, f in enumerate(fields):
                if str(f.get("well_role")) == role:
                    well_rows.append(
                        _well_field_row(
                            selected,
                            f,
                            idx,
                            bundle,
                            is_editable=editable,
                            fields_by_id=fields_by_id,
                            measures_by_id=measures_by_id,
                        )
                    )
            visual_nodes.append(
                html.Div(
                    well_rows
                    + [
                        dmc.Text(
                            "Kéo field vào đây hoặc bấm + ở panel trái.",
                            size="xs",
                            c="dimmed",
                        )
                    ],
                    className="rs-well-drop",
                    **{"data-visual-code": code, "data-well-role": role},  # type: ignore[arg-type]
                )
            )
        filters = list((selected.get("config") or {}).get("filters") or [])
        visual_nodes.append(dmc.Divider())
        visual_nodes.append(dmc.Text("Bộ lọc visual", fw=600, size="xs"))
        for i, flt in enumerate(filters):
            _, label, _ = _field_display_pair(
                bundle,
                field_id=flt.get("field_id"),
                measure_id=None,
                fields_by_id=fields_by_id,
                measures_by_id=measures_by_id,
            )
            visual_nodes.append(
                dmc.Group(
                    [
                        dmc.Text(
                            f"{label} {flt.get('operator')} {flt.get('value')}",
                            size="xs",
                            className="rh-code",
                            style={"flex": 1, "minWidth": 0},
                        ),
                        dmc.ActionIcon(
                            DashIconify(icon="lucide:x", width=13),
                            id={"type": "rs-visual-filter-remove", "code": code, "idx": i},
                            variant="subtle",
                            color="gray",
                            size="xs",
                            disabled=not editable,
                            **{"aria-label": "Xóa bộ lọc visual"},
                        ),
                    ],
                    gap="xs",
                    justify="space-between",
                    wrap="nowrap",
                )
            )
        visual_nodes.append(
            dmc.Stack(
                [
                    dmc.Group(
                        [
                            dmc.Select(
                                id="rs-filter-field",
                                data=field_options,
                                placeholder="Tìm trường...",
                                size="xs",
                                searchable=True,
                                nothingFoundMessage="Không tìm thấy trường",
                                style={"flex": 1},
                                clearable=True,
                                disabled=not editable,
                            ),
                            dmc.Select(
                                id="rs-filter-op",
                                data=[
                                    {"label": _FILTER_OPERATOR_LABELS[o], "value": o}
                                    for o in _FILTER_OPERATORS
                                ],
                                value="=",
                                size="xs",
                                w=115,
                                disabled=not editable,
                            ),
                        ],
                        gap="xs",
                        wrap="nowrap",
                    ),
                    dmc.Group(
                        [
                            dmc.TextInput(
                                id="rs-filter-value",
                                placeholder="Giá trị lọc...",
                                size="xs",
                                disabled=not editable,
                                style={"flex": 1},
                            ),
                            dmc.ActionIcon(
                                DashIconify(icon="lucide:plus", width=14),
                                id="rs-filter-add-btn",
                                variant="light",
                                size="sm",
                                disabled=not editable,
                                **{"aria-label": "Thêm bộ lọc visual"},
                            ),
                        ],
                        gap="xs",
                        wrap="nowrap",
                    ),
                ],
                gap="xs",
            )
        )
        visual_nodes.append(dmc.Divider())
        visual_nodes.append(
            dmc.Button(
                "Xóa visual",
                id={"type": "rs-visual-delete-btn", "code": code},
                size="xs",
                variant="outline",
                color="red",
                disabled=not editable,
                leftSection=DashIconify(icon="lucide:trash-2", width=14),
            )
        )

    m_meta = bundle.get("model") or {}
    m_ver_meta = bundle.get("version") or {}
    m_cur_vno = m_ver_meta.get("version_no", "—")
    m_act_vno = m_meta.get("active_version_no")
    m_outdated = (
        m_meta.get("active_version_id") is not None
        and m_ver_meta.get("id") is not None
        and int(m_meta["active_version_id"]) != int(m_ver_meta["id"])
    )
    model_line = f"Mô hình: {m_meta.get('code', '—')} (v{m_cur_vno}" + (
        f" · có bản mới v{m_act_vno})" if m_outdated else ")"
    )
    report_nodes: list[Any] = [
        dmc.Text("Báo cáo", fw=700, size="xs"),
        (
            dmc.Text(model_line, size="xs", c="orange", fw=600)
            if m_outdated
            else dmc.Text(model_line, size="xs")
        ),
        dmc.Text(f"Phiên bản: v{detail['version']['version_no']} ({detail['version']['status']})", size="xs"),
        *_render_report_params_section(detail, is_editable=editable, field_options=field_options),
    ]
    report_tab_label = f"Bộ lọc báo cáo ({params_count})" if params_count else "Bộ lọc báo cáo"
    return dmc.Tabs(
        id="rs-settings-tabs",
        value=default_tab,
        children=[
            dmc.TabsList(
                [
                    dmc.TabsTab("Visual", value="visual", leftSection=DashIconify(icon="lucide:sliders-horizontal", width=13)),
                    dmc.TabsTab(report_tab_label, value="report", leftSection=DashIconify(icon="lucide:filter", width=13)),
                ],
                px="xs",
            ),
            dmc.TabsPanel(dmc.Stack(visual_nodes, gap="xs", p="xs"), value="visual"),
            dmc.TabsPanel(dmc.Stack(report_nodes, gap="xs", p="xs"), value="report"),
        ],
    )


def render_status_bar(
    detail: dict[str, Any], *, dirty: bool = False, status_note: str | None = None
) -> Any:
    """Thanh trạng thái dưới cùng: version, model, số visual, ghi chú thao tác, trạng thái lưu."""
    detail = _hydrate_detail(detail) or detail
    version = detail["version"]
    model = (detail.get("model") or {}).get("model") or {}
    status = str(version.get("status") or "DRAFT")
    items: list[Any] = [
        status_chip(status, size="xs"),
        dmc.Text(
            f"{detail['report']['code']} · v{version.get('version_no')} · Model {model.get('code', '—')}",
            size="xs",
            className="rh-code",
        ),
        dmc.Text(f"{len(detail.get('visuals') or [])} visual", size="xs", c="dimmed"),
    ]
    if status_note:
        items.append(
            dmc.Text(
                status_note,
                id="rs-status-note",
                size="xs",
                c="dimmed",
                style={
                    "flex": 1,
                    "minWidth": 0,
                    "overflow": "hidden",
                    "textOverflow": "ellipsis",
                    "whiteSpace": "nowrap",
                },
            )
        )
    items.append(
        dmc.Text(
            "Chưa lưu thay đổi" if dirty else "Đã lưu",
            size="xs",
            c="orange" if dirty else "dimmed",
            fw=600 if dirty else 400,
        )
    )
    return dmc.Group(
        items,
        gap="md",
        justify="space-between",
        id="rs-status-bar",
        className="rs-status-bar",
    )


def render_designer_header(
    detail: dict[str, Any],
    *,
    is_editable: bool,
    preview_mode: bool = False,
    selection: dict[str, Any] | None = None,
) -> Any:
    """Header designer: tiêu đề báo cáo + Xem trước / Kiểm tra / Lưu nháp / Phát hành."""
    report = detail["report"]
    version = detail["version"]
    status = str(version.get("status") or "DRAFT")
    title_group = dmc.Group(
        [
            dmc.Text(str(report.get("name") or ""), fw=700, size="md"),
            dmc.Badge(str(report.get("code") or ""), size="xs", variant="light", className="rh-code"),
            status_chip(status, size="xs"),
            # Follow-up 109f mục 4: dòng "Đang gắn vào..." dời từ panel
            # trái lên header, ngay sau badge trạng thái; cập nhật động
            # theo visual đang chọn qua callback handle_fields_hint.
            html.Span(
                _render_fields_hint(detail, selection),
                id="rs-header-hint",
                className="rs-header-hint",
            ),
        ],
        gap="xs",
    )
    more_menu = dmc.Menu(
        [
            dmc.MenuTarget(
                dmc.ActionIcon(
                    DashIconify(icon="lucide:ellipsis", width=16),
                    id="rs-more-btn",
                    variant="subtle",
                    color="gray",
                    size="sm",
                    **{"aria-label": "Thêm thao tác"},
                )
            ),
            dmc.MenuDropdown(
                [
                    dmc.MenuItem(
                        "Xem ở /reports",
                        id="rs-menu-view-report",
                        leftSection=DashIconify(icon="lucide:eye", width=13),
                    ),
                    dmc.MenuItem(
                        "Quay lại Report Studio",
                        id="rs-menu-back-center",
                        leftSection=DashIconify(icon="lucide:arrow-left", width=13),
                    ),
                ]
            ),
        ],
        position="bottom-end",
    )
    actions: list[Any] = [
        dmc.Button(
            "Quay lại thiết kế" if preview_mode else "Xem trước",
            id="rs-preview-btn",
            size="xs",
            radius="xl",
            variant="outline",
            color="gray",
            leftSection=DashIconify(icon="lucide:eye" if not preview_mode else "lucide:pen-line", width=14),
            **{"aria-label": "Xem trước báo cáo"},
        ),
        dmc.Button(
            "Kiểm tra",
            id="rs-validate-btn",
            size="xs",
            radius="xl",
            variant="outline",
            color="gray",
            disabled=not is_editable,
            leftSection=DashIconify(icon="lucide:shield-check", width=14),
            **{"aria-label": "Kiểm tra báo cáo"},
        ),
        dmc.Button(
            "Lưu nháp",
            id="rs-save-btn",
            size="xs",
            radius="xl",
            variant="outline",
            color="gray",
            disabled=not is_editable,
            leftSection=DashIconify(icon="lucide:save", width=14),
            **{"aria-label": "Lưu nháp báo cáo"},
        ),
        button_primary(
            "Phát hành",
            id="rs-publish-btn",
            icon="lucide:upload-cloud",
            size="xs",
            radius="xl",
            disabled=not is_editable,
            **{"aria-label": "Phát hành báo cáo"},  # type: ignore[arg-type]
        ),
    ]
    if not is_editable:
        actions.append(
            dcc.Link(
                dmc.Button(
                    "Mở Viewer",
                    id="rs-open-viewer-btn",
                    size="xs",
                    radius="xl",
                    variant="light",
                    color="primary",
                    leftSection=DashIconify(icon="lucide:external-link", width=14),
                    **{"aria-label": "Mở trang xem báo cáo cho người đọc"},
                ),
                href=f"/reports/{int(report['id'])}",
                style={"textDecoration": "none"},
            )
        )
        actions.append(
            button_primary(
                "Tạo bản nháp mới",
                id="rs-new-draft-btn",
                icon="lucide:git-branch-plus",
                size="xs",
                radius="xl",
                **{"aria-label": "Tạo bản nháp mới từ phiên bản ACTIVE"},  # type: ignore[arg-type]
            )
        )
    actions.append(more_menu)
    return page_header(title=title_group, subtitle=None, actions=actions, mb=0)


def _visual_payload_from_store(visual: dict[str, Any]) -> dict[str, Any]:
    """Chuyển visual trong Store về payload DTO (bỏ khóa phụ như id)."""
    return {
        "code": visual.get("code"),
        "title": visual.get("title"),
        "visual_type": visual.get("visual_type"),
        "display_order": visual.get("display_order", 0),
        "grid_span": visual.get("grid_span", 12),
        "height_size": visual.get("height_size", "M"),
        "config": visual.get("config") or {},
        "fields": [
            {
                "well_role": f.get("well_role"),
                "field_id": f.get("field_id"),
                "measure_id": f.get("measure_id"),
                "aggregation": f.get("aggregation", "NONE"),
                "date_part": f.get("date_part"),
                "alias": f.get("alias"),
                "label_override": f.get("label_override"),
                "format_mask": f.get("format_mask"),
                "alignment": f.get("alignment"),
                "sort_direction": f.get("sort_direction"),
                "display_order": f.get("display_order", 0),
            }
            for f in (visual.get("fields") or [])
        ],
    }


def _next_visual_code(visuals: list[dict[str, Any]]) -> str:
    used = {str(v.get("code") or "") for v in visuals}
    n = 1
    while f"V_{n:03d}" in used:
        n += 1
    return f"V_{n:03d}"


def _field_label(bundle: dict[str, Any], *, field_id: int | None, measure_id: int | None) -> str:
    """Nhãn dùng trong danh sách field bị loại: mã field/measure (ổn định, rõ ràng)."""
    if measure_id is not None:
        for m in bundle.get("measures") or []:
            if int(m["id"]) == int(measure_id):
                return str(m.get("code"))
        return f"Measure #{measure_id}"
    for f in _visible_fields(bundle):
        if int(f["id"]) == int(field_id or 0):
            return str(f.get("field_code") or f.get("source_column"))
    return f"Field #{field_id}"


def _default_aggregation(data_type: str) -> str | None:
    """Aggregation mặc định cho field khi thả vào well measure (bỏ NONE)."""
    for agg in allowed_aggregations_for(data_type):
        if agg != "NONE":
            return agg
    return None


def apply_field_drop(
    detail: dict[str, Any],
    *,
    kind: str,
    field_id: int,
    visual_code: str,
    well_role: str,
) -> tuple[dict[str, Any], str | None]:
    """Thả field/measure vào Data Well của visual (kéo-thả hoặc nút +).

    Trả (detail_mới, None) khi hợp lệ; (detail_cũ, lý_do) khi drop không hợp
    lệ — visual giữ nguyên, không đổi gì (TC-FN-03).
    """
    bundle = detail.get("model") or {}
    visuals = list(detail.get("visuals") or [])
    visual = next((v for v in visuals if str(v.get("code")) == str(visual_code)), None)
    if visual is None:
        return detail, f"Không tìm thấy visual {visual_code}."
    vtype = str(visual.get("visual_type") or "TABLE")
    allowed = _VISUAL_WELLS_UI.get(vtype, ())
    if well_role not in allowed:
        return detail, f"Visual {vtype} không dùng well {well_role}."
    fields = list(visual.get("fields") or [])
    if kind == "measure":
        if well_role not in _MEASURE_WELLS_UI:
            return (
                detail,
                f"Measure chỉ đặt được ở well giá trị (Y / VALUES / VALUE), "
                f"không đặt được ở well {well_role}.",
            )
        measure = next(
            (m for m in (bundle.get("measures") or []) if int(m["id"]) == int(field_id)),
            None,
        )
        if measure is None:
            return detail, "Không tìm thấy measure trong mô hình."
        if any(int(f.get("measure_id") or 0) == int(field_id) for f in fields if f.get("well_role") == well_role):
            return detail, "Measure này đã có trong well."
        if well_role in _SINGLE_SLOT_WELLS and any(f.get("well_role") == well_role for f in fields):
            return detail, f"Well {well_role} chỉ chứa một measure."
        entry = {
            "well_role": well_role,
            "field_id": None,
            "measure_id": int(field_id),
            "aggregation": "NONE",
            "date_part": None,
            "alias": None,
            "label_override": None,
            "format_mask": None,
            "alignment": None,
            "sort_direction": None,
            "display_order": (max([int(f.get("display_order") or 0) for f in fields], default=0) + 10),
        }
    else:
        field = next(
            (f for f in _visible_fields(bundle) if int(f["id"]) == int(field_id)),
            None,
        )
        if field is None:
            return detail, "Không tìm thấy trường trong mô hình."
        if any(int(f.get("field_id") or 0) == int(field_id) for f in fields if f.get("well_role") == well_role):
            return detail, "Trường này đã có trong well."
        if well_role in _SINGLE_SLOT_WELLS and any(f.get("well_role") == well_role for f in fields):
            return detail, f"Well {well_role} chỉ chứa một trường."
        if well_role in _MEASURE_WELLS_UI:
            agg = _default_aggregation(str(field.get("data_type") or ""))
            if agg is None:
                return (
                    detail,
                    f"Trường {field.get('field_code')} không tổng hợp được ở well {well_role}.",
                )
        else:
            agg = "NONE"
        entry = {
            "well_role": well_role,
            "field_id": int(field_id),
            "measure_id": None,
            "aggregation": agg,
            "date_part": None,
            "alias": None,
            "label_override": None,
            "format_mask": None,
            "alignment": None,
            "sort_direction": None,
            "display_order": (max([int(f.get("display_order") or 0) for f in fields], default=0) + 10),
        }
    new_detail = copy.deepcopy(detail)
    new_visual = next(v for v in new_detail["visuals"] if str(v.get("code")) == str(visual_code))
    new_visual["fields"] = [*fields, entry]
    return new_detail, None


def remap_visual_fields(
    visual: dict[str, Any], new_type: str, bundle: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Tính lại fields khi đổi loại visual: (fields_giữ_lại, nhãn_field_bị_loại).

    Well cùng tên giữ nguyên; well khác tên được remap theo _REMAP_WELL;
    well đơn (ROWS/COLUMNS/VALUES/VALUE) chỉ giữ field đầu tiên.
    """
    new_type = str(new_type).upper()
    allowed = _VISUAL_WELLS_UI.get(new_type, ())
    kept: list[dict[str, Any]] = []
    dropped: list[str] = []
    seen_single: set[str] = set()
    for f in visual.get("fields") or []:
        old_role = str(f.get("well_role") or "")
        new_role = old_role if old_role in allowed else _REMAP_WELL.get((old_role, new_type))
        if new_role is None or new_role not in allowed:
            dropped.append(
                _field_label(bundle, field_id=f.get("field_id"), measure_id=f.get("measure_id"))
            )
            continue
        if new_role in _SINGLE_SLOT_WELLS:
            if new_role in seen_single:
                dropped.append(
                    _field_label(bundle, field_id=f.get("field_id"), measure_id=f.get("measure_id"))
                )
                continue
            seen_single.add(new_role)
        item = dict(f)
        item["well_role"] = new_role
        kept.append(item)
    return kept, dropped


def move_visual(
    detail: dict[str, Any], code: str, direction: str
) -> tuple[dict[str, Any], bool]:
    """Đổi thứ tự visual: lên/xuống một bậc (đổi display_order với visual kề)."""
    ordered = sorted(detail.get("visuals") or [], key=lambda v: int(v.get("display_order") or 0))
    idx = next((i for i, v in enumerate(ordered) if str(v.get("code")) == str(code)), None)
    if idx is None:
        return detail, False
    swap = idx - 1 if direction == "up" else idx + 1
    if swap < 0 or swap >= len(ordered):
        return detail, False
    new_detail = copy.deepcopy(detail)
    by_code = {str(v.get("code")): v for v in new_detail["visuals"]}
    a, b = by_code[str(ordered[idx]["code"])], by_code[str(ordered[swap]["code"])]
    a["display_order"], b["display_order"] = b.get("display_order"), a.get("display_order")
    return new_detail, True


def reorder_visual(
    detail: dict[str, Any], from_code: str, to_code: str
) -> tuple[dict[str, Any], bool]:
    """Kéo-thả đổi thứ tự: đưa visual from_code tới vị trí của to_code."""
    ordered = sorted(detail.get("visuals") or [], key=lambda v: int(v.get("display_order") or 0))
    from_idx = next((i for i, v in enumerate(ordered) if str(v.get("code")) == str(from_code)), None)
    to_idx = next((i for i, v in enumerate(ordered) if str(v.get("code")) == str(to_code)), None)
    if from_idx is None or to_idx is None or from_idx == to_idx:
        return detail, False
    new_detail = copy.deepcopy(detail)
    by_code = {str(v.get("code")): v for v in new_detail["visuals"]}
    moved = by_code[str(from_code)]
    rest = [by_code[str(v["code"])] for v in ordered if str(v.get("code")) != str(from_code)]
    rest.insert(to_idx, moved)
    for i, v in enumerate(rest):
        v["display_order"] = (i + 1) * 10
    return new_detail, True


def _field_well_group(visual_type: str, field_entry: dict[str, Any]) -> str:
    role = str(field_entry.get("well_role") or "")
    if visual_type.upper() == "TABLE":
        return "MEAS" if role in _MEASURE_WELLS_UI else "DIM"
    return role


def reorder_visual_field(
    detail: dict[str, Any], visual_code: str, from_idx: int, to_idx: int
) -> tuple[dict[str, Any], bool, str | None]:
    """Kéo-thả đổi vị trí cột/chip bên trong cùng một visual card."""
    visuals = list(detail.get("visuals") or [])
    src_vis = next((v for v in visuals if str(v.get("code")) == str(visual_code)), None)
    if src_vis is None:
        return detail, False, f"Không tìm thấy visual {visual_code}."
    src_fields = list(src_vis.get("fields") or [])
    if (
        from_idx < 0
        or to_idx < 0
        or from_idx >= len(src_fields)
        or to_idx >= len(src_fields)
        or from_idx == to_idx
    ):
        return detail, False, None
    vtype = str(src_vis.get("visual_type") or "TABLE")
    g_from = _field_well_group(vtype, src_fields[from_idx])
    g_to = _field_well_group(vtype, src_fields[to_idx])
    if g_from != g_to:
        return (
            detail,
            False,
            "Cột phân nhóm (Dim) chỉ sắp xếp trong nhóm Dim; Chỉ số (Measure) sắp xếp trong nhóm Measure.",
        )
    new_detail = copy.deepcopy(detail)
    vis = next(v for v in new_detail["visuals"] if str(v.get("code")) == str(visual_code))
    fields = list(vis.get("fields") or [])
    moved = fields.pop(from_idx)
    fields.insert(to_idx, moved)
    for i, f in enumerate(fields):
        f["display_order"] = (i + 1) * 10
    vis["fields"] = fields
    return new_detail, True, None


def remove_visual_field(
    detail: dict[str, Any], visual_code: str, idx: int
) -> tuple[dict[str, Any], bool]:
    """Gỡ một trường/cột khỏi visual bằng nút × trên chip Canvas."""
    visuals = list(detail.get("visuals") or [])
    src_vis = next((v for v in visuals if str(v.get("code")) == str(visual_code)), None)
    if src_vis is None:
        return detail, False
    src_fields = list(src_vis.get("fields") or [])
    if idx < 0 or idx >= len(src_fields):
        return detail, False
    new_detail = copy.deepcopy(detail)
    vis = next(v for v in new_detail["visuals"] if str(v.get("code")) == str(visual_code))
    fields = [f for i, f in enumerate(vis.get("fields") or []) if i != idx]
    for i, f in enumerate(fields):
        f["display_order"] = (i + 1) * 10
    vis["fields"] = fields
    return new_detail, True


def duplicate_visual(detail: dict[str, Any], code: str) -> dict[str, Any]:
    """Nhân bản visual: giữ bindings, mã mới, tiêu đề thêm '(bản sao)'."""
    visuals = list(detail.get("visuals") or [])
    src = next((v for v in visuals if str(v.get("code")) == str(code)), None)
    if src is None:
        return detail
    new_detail = copy.deepcopy(detail)
    clone = copy.deepcopy(src)
    clone["code"] = _next_visual_code(visuals)
    clone["title"] = f"{str(src.get('title') or src.get('code'))} (bản sao)"
    clone["display_order"] = (max([int(v.get("display_order") or 0) for v in visuals], default=0) + 10)
    new_detail["visuals"] = [*visuals, clone]
    return new_detail


def delete_visual(detail: dict[str, Any], code: str) -> dict[str, Any]:
    """Xóa visual khỏi bản nháp (chỉ trên Draft, chưa chạm DB)."""
    new_detail = copy.deepcopy(detail)
    new_detail["visuals"] = [v for v in (detail.get("visuals") or []) if str(v.get("code")) != str(code)]
    return new_detail


def apply_preview_result(
    store: dict[str, Any] | None,
    visual_code: str,
    result: dict[str, Any],
    request_seq: int | None,
) -> tuple[dict[str, Any], bool]:
    """Chống stale response: chỉ nhận kết quả có request_seq >= seq hiện tại."""
    current = int((store or {}).get("seq") or 0)
    if request_seq is None or int(request_seq) < current:
        return dict(store or {}), False
    new_store: dict[str, Any] = dict(store or {})
    new_store["seq"] = int(request_seq)
    results = dict(new_store.get("results") or {})
    results[str(visual_code)] = result
    new_store["results"] = results
    return new_store, True


def add_empty_visual_to_draft(
    detail: dict[str, Any], visual_type: str
) -> tuple[dict[str, Any], str]:
    """Tạo một visual trống mới theo loại được chọn trên toolbar Canvas."""
    vtype = str(visual_type or "TABLE").upper()
    if vtype not in _VISUAL_WELLS_UI:
        vtype = "TABLE"
    cur = copy.deepcopy(detail)
    visuals = list(cur.get("visuals") or [])
    code = _next_visual_code(visuals)
    meta = _visual_type_meta(vtype)
    base_title = meta["default_title"]
    same_count = sum(1 for v in visuals if str(v.get("visual_type") or "").upper() == vtype)
    title = base_title if same_count == 0 else f"{base_title} {same_count + 1}"
    span = 12
    visuals.append(
        {
            "code": code,
            "title": title,
            "visual_type": vtype,
            "display_order": (max([int(v.get("display_order") or 0) for v in visuals], default=0) + 10),
            "grid_span": span,
            "height_size": "M",
            "config": {},
            "fields": [],
        }
    )
    cur["visuals"] = visuals
    return cur, code


def _render_fields_hint(detail: dict[str, Any] | None, selection: dict[str, Any] | None) -> Any:
    """Dòng hướng dẫn ngắn ngay đầu panel trái cho biết nút + đang gắn vào visual nào."""
    editable = _is_detail_editable(detail) if detail else False
    if not editable:
        return dmc.Text("Báo cáo đang ở chế độ chỉ đọc.", size="xs", c="dimmed")
    sel_code = (selection or {}).get("visual_code")
    visual = (
        next((v for v in ((detail or {}).get("visuals") or []) if str(v.get("code")) == str(sel_code)), None)
        if sel_code
        else None
    )
    if visual is None:
        return dmc.Text(
            "Chưa chọn visual · Bấm + để tạo Bảng mới hoặc chọn loại ở Canvas.",
            size="xs",
            c="dimmed",
        )
    title = str(visual.get("title") or visual.get("code") or "")
    return dmc.Text(
        f"Đang gắn vào: {title} · Bấm + hoặc kéo thả vào Data Well.",
        size="xs",
        fw=500,
    )


def add_field_to_draft(
    detail: dict[str, Any],
    *,
    kind: str,
    field_id: int,
    selection: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Thêm field/measure vào bản nháp trong Store (chưa lưu DB).

    - Chưa chọn visual -> tạo visual TABLE mới.
    - Đang chọn TABLE/BAR/LINE -> thêm field vào X, measure vào Y.
    - Đang chọn KPI -> gắn vào VALUE nếu trống; đầy rồi mới tạo TABLE mới.
    - Đang chọn MATRIX -> gắn vào VALUES/ROWS/COLUMNS còn trống; đầy hết tạo TABLE mới.
    """
    cur = copy.deepcopy(detail)
    bundle = cur.get("model") or {}
    visuals = list(cur.get("visuals") or [])
    sel_code = (selection or {}).get("visual_code")
    selected = next((v for v in visuals if str(v.get("code")) == str(sel_code)), None) if sel_code else None
    field_meta: dict[str, Any] | None = None
    if kind == "measure":
        entry: dict[str, Any] = {
            "well_role": "Y",
            "field_id": None,
            "measure_id": int(field_id),
            "aggregation": "NONE",
            "date_part": None,
            "alias": None,
            "label_override": None,
            "format_mask": None,
            "alignment": None,
            "sort_direction": None,
            "display_order": 0,
        }
        label = next(
            (str(m.get("code")) for m in (bundle.get("measures") or []) if int(m["id"]) == int(field_id)),
            f"#{field_id}",
        )
    else:
        field_meta = next(
            (f for f in _visible_fields(bundle) if int(f["id"]) == int(field_id)),
            None,
        )
        if field_meta is None:
            return cur, "Không tìm thấy trường trong mô hình."
        entry = {
            "well_role": "X",
            "field_id": int(field_id),
            "measure_id": None,
            "aggregation": "NONE",
            "date_part": None,
            "alias": None,
            "label_override": None,
            "format_mask": None,
            "alignment": None,
            "sort_direction": None,
            "display_order": 0,
        }
        label = str(field_meta.get("field_code") or field_meta.get("source_column"))

    sel_type = str(selected.get("visual_type") or "").upper() if selected is not None else ""
    if selected is not None and sel_type in ("TABLE", "BAR", "LINE", "AREA", "PIE", "DONUT", "TREEMAP", "COMBO"):
        fields = list(selected.get("fields") or [])
        if kind == "measure":
            target_role = "Y"
            if sel_type == "COMBO" and any(f.get("well_role") == "Y" for f in fields):
                target_role = "Y2"
            if any(int(f.get("measure_id") or 0) == int(field_id) for f in fields if f.get("well_role") == target_role):
                return cur, "Measure này đã có trong visual."
            entry["well_role"] = target_role
        elif any(int(f.get("field_id") or 0) == int(field_id) for f in fields if f.get("well_role") == "X"):
            return cur, "Trường này đã có trong visual."
        entry["display_order"] = max([int(f.get("display_order") or 0) for f in fields], default=0) + 10
        fields.append(entry)
        selected["fields"] = fields
        cur["visuals"] = visuals
        return cur, f"Đã thêm {label} vào visual {selected.get('code')}."

    if selected is not None and sel_type == "KPI":
        fields = list(selected.get("fields") or [])
        if not any(f.get("well_role") == "VALUE" for f in fields):
            if kind == "measure":
                entry["well_role"] = "VALUE"
                entry["display_order"] = 10
                fields.append(entry)
                selected["fields"] = fields
                cur["visuals"] = visuals
                return cur, f"Đã thêm {label} vào visual {selected.get('code')}."
            agg = _default_aggregation(str((field_meta or {}).get("data_type") or ""))
            if agg is not None:
                entry["well_role"] = "VALUE"
                entry["aggregation"] = agg
                entry["display_order"] = 10
                fields.append(entry)
                selected["fields"] = fields
                cur["visuals"] = visuals
                return cur, f"Đã thêm {label} vào visual {selected.get('code')}."

    if selected is not None and sel_type == "MATRIX":
        fields = list(selected.get("fields") or [])
        roles = {str(f.get("well_role") or "") for f in fields}
        if kind == "measure" and "VALUES" not in roles:
            entry["well_role"] = "VALUES"
            entry["display_order"] = max([int(f.get("display_order") or 0) for f in fields], default=0) + 10
            fields.append(entry)
            selected["fields"] = fields
            cur["visuals"] = visuals
            return cur, f"Đã thêm {label} vào visual {selected.get('code')}."
        if kind != "measure":
            if any(int(f.get("field_id") or 0) == int(field_id) for f in fields):
                return cur, "Trường này đã có trong visual."
            matrix_role = "ROWS" if "ROWS" not in roles else ("COLUMNS" if "COLUMNS" not in roles else None)
            if matrix_role is not None:
                entry["well_role"] = matrix_role
                entry["display_order"] = max([int(f.get("display_order") or 0) for f in fields], default=0) + 10
                fields.append(entry)
                selected["fields"] = fields
                cur["visuals"] = visuals
                return cur, f"Đã thêm {label} vào visual {selected.get('code')}."

    code = _next_visual_code(visuals)
    entry["display_order"] = 10
    visuals.append(
        {
            "code": code,
            "title": f"Visual {label}",
            "visual_type": "TABLE",
            "display_order": (max([int(v.get("display_order") or 0) for v in visuals], default=0) + 10),
            "grid_span": 12,
            "height_size": "M",
            "config": {},
            "fields": [entry],
        }
    )
    cur["visuals"] = visuals
    return cur, f"Đã tạo visual {code} với trường {label}."


def add_field_with_selection(
    detail: dict[str, Any],
    *,
    kind: str,
    field_id: int,
    selection: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str | None, dict[str, Any] | None]:
    """Gọi add_field_to_draft và tự chọn visual mới nếu vừa tạo để lần bấm + sau gộp cùng card."""
    before = {str(v.get("code")) for v in (detail.get("visuals") or [])}
    new_detail, msg = add_field_to_draft(detail, kind=kind, field_id=field_id, selection=selection)
    created = [str(v.get("code")) for v in (new_detail.get("visuals") or []) if str(v.get("code")) not in before]
    new_selection = {"visual_code": created[-1]} if created else selection
    return new_detail, msg, new_selection


def toggle_field_with_selection(
    detail: dict[str, Any],
    *,
    kind: str,
    field_id: int,
    selection: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str | None, dict[str, Any] | None]:
    """Nếu trường/measure đã nằm trong visual đang chọn -> gỡ ra; chưa có -> thêm vào."""
    sel_code = str((selection or {}).get("visual_code") or "")
    visuals = list(detail.get("visuals") or [])
    selected = next((v for v in visuals if str(v.get("code") or "") == sel_code), None) if sel_code else None
    if selected is not None:
        fields = list(selected.get("fields") or [])
        fid = int(field_id)
        is_bound = any(
            int(f.get("measure_id") or 0) == fid if kind == "measure" else int(f.get("field_id") or 0) == fid
            for f in fields
        )
        if is_bound:
            cur = copy.deepcopy(detail)
            cur_vis = next(v for v in cur["visuals"] if str(v.get("code") or "") == sel_code)
            kept = [
                f
                for f in (cur_vis.get("fields") or [])
                if not (
                    int(f.get("measure_id") or 0) == fid
                    if kind == "measure"
                    else int(f.get("field_id") or 0) == fid
                )
            ]
            for i, f in enumerate(kept):
                f["display_order"] = (i + 1) * 10
            cur_vis["fields"] = kept
            bundle = cur.get("model") or {}
            lbl = _field_label(
                bundle,
                field_id=None if kind == "measure" else fid,
                measure_id=fid if kind == "measure" else None,
            )
            return cur, f"Đã gỡ {lbl} khỏi visual {sel_code}.", selection
    return add_field_with_selection(detail, kind=kind, field_id=field_id, selection=selection)


def add_checked_fields_with_selection(
    detail: dict[str, Any],
    checked_items: list[dict[str, Any]],
    selection: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str | None, dict[str, Any] | None]:
    """Thêm hàng loạt các field/measure đã tick và trả selection visual đích."""
    if not checked_items:
        return detail, None, selection
    cur_detail = copy.deepcopy(detail)
    cur_sel = dict(selection) if selection else None
    added = 0
    for item in checked_items:
        kind = str(item.get("kind") or "field")
        fid = int(item.get("id") or 0)
        if fid <= 0:
            continue
        cur_detail, msg, next_sel = add_field_with_selection(
            cur_detail, kind=kind, field_id=fid, selection=cur_sel
        )
        if msg and (msg.startswith("Đã tạo") or msg.startswith("Đã thêm")):
            cur_sel = next_sel
            added += 1
    if added == 0:
        return detail, "Không có trường mới nào phù hợp để thêm.", selection
    return cur_detail, f"Đã thêm {added} trường đã chọn.", cur_sel


def add_checked_fields_to_draft(
    detail: dict[str, Any],
    checked_items: list[dict[str, Any]],
    selection: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Thêm hàng loạt các field/measure đã tick vào visual đang chọn hoặc tạo visual mới."""
    new_detail, msg, _ = add_checked_fields_with_selection(detail, checked_items, selection=selection)
    return new_detail, msg


def _param_payload_from_store(p: dict[str, Any]) -> dict[str, Any]:
    """Chuẩn hóa param trong Store về payload ParamCreate cho save_studio_draft."""
    return {
        "code": str(p.get("code") or ""),
        "label": str(p.get("label") or p.get("code") or ""),
        "data_type": str(p.get("data_type") or "STRING"),
        "control_type": str(p.get("control_type") or "TEXT"),
        "required": bool(p.get("required", False)),
        "default_type": str(p.get("default_type") or "NONE"),
        "default_value": p.get("default_value"),
        "display_row": p.get("display_row"),
        "display_order": p.get("display_order"),
        "grid_span": int(p.get("grid_span") or 6),
        "filter_column": p.get("filter_column"),
        "filter_operator": p.get("filter_operator") or "=",
        "is_visible": bool(p.get("is_visible", True)),
        "lov": p.get("lov"),
    }


def add_studio_param(
    detail: dict[str, Any],
    *,
    field_id: int,
    operator: str = "=",
    label: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Thêm 1 tham số lọc báo cáo (RECON_RPT_PARAM) vào bản nháp Studio."""
    bundle = detail.get("model") or {}
    field = next((f for f in _visible_fields(bundle) if int(f["id"]) == int(field_id)), None)
    if field is None:
        return detail, "Không tìm thấy trường lọc trong mô hình."
    op = str(operator or "=").upper()
    valid_param_ops = {o["value"] for o in PARAM_OPERATOR_OPTIONS}
    if op not in valid_param_ops:
        return detail, f"Toán tử {op} không được hỗ trợ cho tham số Studio."
    fcode = str(field.get("field_code") or field.get("source_column") or "PARAM").upper()
    dtype = str(field.get("data_type") or "STRING").upper()
    if dtype not in ("STRING", "NUMBER", "DATE", "DATETIME", "BOOLEAN"):
        dtype = "STRING"
    if dtype in ("DATE", "DATETIME"):
        ctype = "DATE_RANGE" if op == "BETWEEN" else "DATE"
    elif dtype == "NUMBER":
        ctype = "NUMBER"
    else:
        ctype = "TEXT"
    existing_codes = {str(p.get("code") or "").upper() for p in (detail.get("params") or [])}
    base_code = f"P_{fcode}"[:56]
    pcode = base_code
    n = 2
    while pcode in existing_codes:
        pcode = f"{base_code}_{n}"
        n += 1
    new_detail = copy.deepcopy(detail)
    params = list(new_detail.get("params") or [])
    params.append(
        {
            "code": pcode,
            "label": (label or str(field.get("display_name") or fcode)).strip(),
            "data_type": dtype,
            "control_type": ctype,
            "required": False,
            "default_type": "NONE",
            "default_value": None,
            "display_row": 1,
            "display_order": (len(params) + 1) * 10,
            "grid_span": 6,
            "filter_column": fcode,
            "filter_operator": op,
            "is_visible": True,
            "lov": None,
        }
    )
    new_detail["params"] = params
    return new_detail, None


def remove_studio_param(detail: dict[str, Any], param_code: str) -> tuple[dict[str, Any], bool]:
    """Xóa tham số báo cáo theo mã khỏi bản nháp."""
    params = list(detail.get("params") or [])
    kept = [p for p in params if str(p.get("code") or "") != str(param_code)]
    if len(kept) == len(params):
        return detail, False
    new_detail = copy.deepcopy(detail)
    new_detail["params"] = kept
    return new_detail, True


def render_sql_modal() -> Any:
    """Modal xem SQL tự sinh của visual (follow-up 109f mục 6, chỉ Designer).

    Nội dung (tiêu đề + thân) do callback handle_visual_sql điền khi mở;
    nút Sao chép dùng dcc.Clipboard trỏ tới khối <pre id="rs-sql-code">.
    """
    return dmc.Modal(
        id="rs-sql-modal",
        title=dmc.Text("SQL tự sinh", fw=700, size="md", id="rs-sql-modal-title-text"),
        opened=False,
        radius="md",
        size="xl",
        children=dmc.Stack(
            [
                html.Div(id="rs-sql-modal-content"),
                dmc.Group(
                    [
                        dcc.Clipboard(
                            id="rs-sql-copy",
                            target_id="rs-sql-code",
                            title="Sao chép SQL",
                        ),
                        button_subtle("Đóng", id="rs-sql-close", size="xs"),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                ),
            ],
            gap="xs",
        ),
    )


def layout(report_id: str | None = None) -> Any:
    """Layout chính của Report Studio Designer (/report-studio/<report_id>)."""
    ctx = get_current_ctx()
    gate = page_gate(ctx, MENU_CODE)
    if gate is not None:
        return gate
    assert ctx is not None

    try:
        rid = int(str(report_id or "0"))
    except ValueError:
        rid = 0
    if rid <= 0:
        return dmc.Box(
            error_state(
                title="Mã báo cáo không hợp lệ",
                message="Vui lòng mở báo cáo từ danh sách Report Studio.",
                action=dcc.Link(button_primary("Về Report Studio", icon="lucide:arrow-left", size="xs"), href="/report-studio"),
            ),
            p="md",
        )

    detail, err, is_editable = load_designer_draft(ctx, rid)
    if err or detail is None:
        return dmc.Box(
            error_state(
                title="Không mở được Report Studio",
                message=err or "Không tìm thấy báo cáo.",
                action=dcc.Link(button_subtle("Về Report Studio", icon="lucide:arrow-left", size="xs"), href="/report-studio"),
            ),
            p="md",
        )

    bundle = detail.get("model") or {}
    publish_modal = dmc.Modal(
        id="rs-publish-modal",
        title=dmc.Text("Phát hành báo cáo Studio", fw=700, size="md"),
        opened=False,
        radius="md",
        children=dmc.Stack(
            [
                html.Div(id="rs-publish-alert"),
                dmc.Textarea(
                    id="rs-publish-note",
                    label="Change note",
                    placeholder="Mô tả thay đổi trong phiên bản phát hành...",
                    minRows=2,
                    withAsterisk=True,
                    size="xs",
                ),
                dmc.Group(
                    [
                        button_subtle("Hủy", id="rs-publish-cancel", size="xs"),
                        button_primary("Phát hành", id="rs-publish-submit", icon="lucide:upload-cloud", size="xs"),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                ),
            ],
            gap="xs",
        ),
    )

    stale_modal = dmc.Modal(
        id="rs-stale-modal",
        title=dmc.Text("Xung đột phiên bản bản nháp (STALE_DATA)", fw=700, size="md"),
        opened=False,
        radius="md",
        children=dmc.Stack(
            [
                html.Div(id="rs-stale-modal-content"),
                dmc.Group(
                    [
                        button_subtle("Giữ phiên bản đang sửa", id="rs-stale-keep-btn", size="xs"),
                        button_primary("Tải lại bản mới", id="rs-stale-reload-btn", icon="lucide:refresh-cw", size="xs"),
                    ],
                    justify="flex-end",
                    gap="md",
                ),
            ],
            gap="md",
        ),
    )

    type_confirm_modal = dmc.Modal(
        id="rs-type-confirm-modal",
        title=dmc.Text("Đổi loại visual", fw=700, size="md"),
        opened=False,
        radius="md",
        children=dmc.Stack(
            [
                html.Div(id="rs-type-confirm-body"),
                dmc.Group(
                    [
                        button_subtle("Hủy", id="rs-type-confirm-no", size="xs"),
                        button_primary("Xác nhận đổi loại", id="rs-type-confirm-yes", icon="lucide:check", size="xs"),
                    ],
                    justify="flex-end",
                    gap="xs",
                    mt="xs",
                ),
            ],
            gap="xs",
        ),
    )

    visuals_sorted = sorted(detail.get("visuals") or [], key=lambda v: int(v.get("display_order") or 0))
    initial_selection: dict[str, Any] | None = (
        {"visual_code": str(visuals_sorted[0]["code"])} if visuals_sorted else None
    )

    return dmc.Box(
        [
            dcc.Location(id="rs-redirect", refresh=True),
            dcc.Store(id="rs-model-store", data=_client_model_bundle(bundle)),
            dcc.Store(id="rs-draft-store", data=_strip_model_from_detail(detail)),
            dcc.Store(id="rs-selection-store", data=initial_selection),
            # Follow-up 109f2 mục 4: trạng thái ẩn/hiện 2 panel bên.
            dcc.Store(
                id="rs-panels-store",
                data={"fields_collapsed": False, "settings_collapsed": False},
            ),
            dcc.Store(id="rs-preview-store", data=False),
            dcc.Store(id="rs-dirty-store", data=False),
            dcc.Store(id="rs-checked-fields-store", data=[]),
            dcc.Store(id="rs-dnd-store", data=None),
            dcc.Store(id="rs-preview-data-store", data={"seq": 0, "fetched": False, "results": {}}),
            dcc.Store(id="rs-preview-seq-store", data=0),
            dcc.Store(id="rs-dark-mode-store", data=False),
            dcc.Store(id="rs-type-pending-store", data=None),
            dcc.Store(id="rs-params-modal-store", data={"editing_code": None, "params": []}),
            dcc.Store(id="rs-pmodal-drag-store", data=None),
            dmc.NotificationContainer(id="rs-studio-notif", position="top-right", **{"aria-live": "polite"}),
            html.Div(render_designer_header(detail, is_editable=is_editable, selection=initial_selection), id="rs-header-wrap", className="rs-header-wrap"),
            html.Div(
                alert_box(
                    title="Chỉ đọc — phiên bản đã phát hành",
                    message=(
                        "Báo cáo đang ở trạng thái ACTIVE cho người đọc sử dụng. "
                        "Bấm Xem trước hoặc Mở Viewer để xem số liệu; bấm Tạo bản nháp mới để chỉnh sửa."
                    ),
                    tone="info",
                )
                if not is_editable
                else None,
                id="rs-readonly-banner",
            ),
            html.Div(
                alert_box(
                    title="Chế độ xem trên màn hình nhỏ",
                    message="Thiết kế báo cáo yêu cầu màn hình máy tính (≥ 1280px).",
                    tone="info",
                ),
                className="rs-mobile-notice",
            ),
            html.Div(
                [
                    html.Div(
                        [
                            dmc.Group(
                                [
                                    html.Div(
                                        [
                                            dmc.Text("Trường & Chỉ số", fw=700, size="xs"),
                                            dmc.Group(
                                                [
                                                    html.Span(
                                                        render_sync_model_control(detail, is_editable=is_editable),
                                                        id="rs-sync-model-wrap",
                                                    ),
                                                    dmc.Button(
                                                        "+ Đã chọn",
                                                        id="rs-field-add-checked-btn",
                                                        size="xs",
                                                        variant="light",
                                                        disabled=True,
                                                        **{"aria-label": "Thêm các trường đã chọn"},
                                                    ),
                                                ],
                                                gap=4,
                                                wrap="nowrap",
                                                align="center",
                                            ),
                                        ],
                                        className="rs-panel-title",
                                    ),
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:chevrons-left", width=14),
                                        id="rs-fields-collapse-btn",
                                        variant="subtle",
                                        color="gray",
                                        size="sm",
                                        **{"aria-label": "Thu gọn panel Trường & Chỉ số"},
                                    ),
                                ],
                                justify="space-between",
                                p="xs",
                                style={"borderBottom": "1px solid var(--line)"},
                            ),
                            dmc.Box(
                                [
                                    dmc.TextInput(
                                        id="rs-fields-search",
                                        placeholder="Tìm trường hoặc chỉ số...",
                                        value="",
                                        leftSection=DashIconify(icon="lucide:search", width=13),
                                        size="xs",
                                        debounce=200,
                                        **{"aria-label": "Tìm trường hoặc chỉ số"},
                                    ),
                                    dmc.Group(
                                        [
                                            html.Span(className="rs-used-dot rs-dot-dim"),
                                            dmc.Text("Dim", size="xs", c="dimmed"),
                                            html.Span(className="rs-used-dot rs-dot-meas"),
                                            dmc.Text("Measure", size="xs", c="dimmed"),
                                        ],
                                        gap=4,
                                        align="center",
                                    ),
                                    # Follow-up 109f mục 2: switch 3 nấc lọc
                                    # trường theo trạng thái kéo vào Data Well.
                                    dmc.SegmentedControl(
                                        id="rs-fields-usage-seg",
                                        data=fields_usage_options(detail, bundle, initial_selection),
                                        value="all",
                                        size="xs",
                                        fullWidth=True,
                                        mt=6,
                                        **{"aria-label": "Lọc trường theo trạng thái sử dụng"},
                                    ),
                                ],
                                px="xs",
                                py=6,
                                className="rs-fields-search-box",
                                style={"borderBottom": "1px solid var(--line)"},
                            ),
                            html.Div(
                                render_fields_panel(
                                    bundle,
                                    query="",
                                    is_editable=is_editable,
                                    detail=detail,
                                    selection=initial_selection,
                                ),
                                id="rs-fields-body",
                                className="rs-fields-scroll",
                            ),
                        ],
                        id="rs-fields-panel",
                        className="rs-fields-panel",
                    ),
                    html.Div(
                        [
                            dmc.Group(
                                [dmc.Text("Report Canvas", fw=700, size="xs")],
                                p="xs",
                                style={"borderBottom": "1px solid var(--line)"},
                            ),
                            # Thanh lọc xem trước nằm NGOÀI rs-canvas-body: vẽ lại
                            # canvas khi fetch xong không được remount thanh lọc
                            # (kẻo xóa bộ lọc user đang nhập + mất focus).
                            html.Div(id="rs-preview-filter-wrap"),
                            # Follow-up 109f2 mục 3b: thanh progress khi nạp
                            # dữ liệu thử — cũng nằm ngoài rs-canvas-body để
                            # không bị remount khi vẽ lại canvas.
                            render_preview_progress(),
                            html.Div(
                                render_canvas_panel(detail, selection=initial_selection, is_editable=is_editable),
                                id="rs-canvas-body",
                                className="rs-canvas-scroll",
                            ),
                        ],
                        id="rs-canvas",
                        className="rs-canvas-col",
                    ),
                    html.Div(
                        [
                            dmc.Group(
                                [
                                    html.Div(
                                        [dmc.Text("Thiết lập", fw=700, size="xs")],
                                        className="rs-panel-title",
                                    ),
                                    dmc.ActionIcon(
                                        DashIconify(icon="lucide:chevrons-right", width=14),
                                        id="rs-settings-collapse-btn",
                                        variant="subtle",
                                        color="gray",
                                        size="sm",
                                        **{"aria-label": "Thu gọn panel Thiết lập"},
                                    ),
                                ],
                                justify="space-between",
                                p="xs",
                                style={"borderBottom": "1px solid var(--line)"},
                            ),
                            html.Div(
                                render_settings_panel(detail, initial_selection, is_editable=is_editable),
                                id="rs-settings-body",
                                className="rs-settings-scroll",
                            ),
                        ],
                        id="rs-settings-panel",
                        className="rs-settings-panel",
                    ),
                ],
                className="rs-workspace",
            ),
            html.Div(render_status_bar(detail, dirty=False), id="rs-status-wrap"),
            drawer_right(
                id="rs-validate-drawer",
                title="Kiểm tra báo cáo",
                opened=False,
                size=520,
                children=html.Div(id="rs-validate-drawer-body"),
            ),
            publish_modal,
            stale_modal,
            type_confirm_modal,
            render_sql_modal(),
            render_studio_params_modal(),
        ],
        id="rs-page",
        className="rs-page",
        **{"data-editable": "true" if is_editable else "false"},
    )


def _extract_role_key(role_child: Any) -> str:
    """Trích chuỗi khóa vai trò hiện có từ span con của rs-field-role."""
    if not isinstance(role_child, dict):
        return ""
    props = role_child.get("props") or {}
    tag = str(props.get("children") or "")
    cls = str(props.get("className") or "")
    if not tag:
        return ""
    return f"{'M' if 'meas' in cls else 'D'}:{tag}"


def handle_fields_search(
    query: str | None,
    usage_filter: str | None = None,
    detail: dict[str, Any] | None = None,
    selection: dict[str, Any] | None = None,
    checked_items: list[dict[str, Any]] | None = None,
) -> tuple[Any, list[dict[str, str]]]:
    """Hàm thuần Python tìm kiếm & lọc trường (giữ tương thích cho unit test; trình duyệt chạy clientside)."""
    detail = _hydrate_detail(detail)
    if not detail:
        raise PreventUpdate
    bundle = detail.get("model") or {}
    mode = str(usage_filter or "all")
    return (
        render_fields_panel(
            bundle,
            query=query or "",
            is_editable=_is_detail_editable(detail),
            detail=detail,
            selection=selection,
            checked_items=checked_items,
            usage_filter=mode,
        ),
        fields_usage_options(detail, bundle, selection),
    )


def handle_fields_hint(
    selection: dict[str, Any] | None,
    detail: dict[str, Any] | None,
) -> Any:
    """Hàm thuần cập nhật dòng 'Đang gắn vào...' (trình duyệt đồng bộ trực tiếp qua clientside)."""
    return _render_fields_hint(detail, selection)


# Tối ưu tốc độ (0ms round-trip): lọc tìm kiếm trường, switch Tất cả/Đã kéo/Chưa kéo,
# cập nhật chấm/nhãn vai trò/nút +/✓ trên từng dòng field và gợi ý ở header hoàn toàn ở trình duyệt.
clientside_callback(
    ClientsideFunction(namespace="recon_studio", function_name="syncFieldsAndHint"),
    Output("rs-fields-usage-seg", "data", allow_duplicate=True),
    Output("rs-header-hint", "children", allow_duplicate=True),
    Input("rs-fields-search", "value"),
    Input("rs-fields-usage-seg", "value"),
    Input("rs-selection-store", "data"),
    Input("rs-draft-store", "data"),
    Input("rs-model-store", "data"),
    prevent_initial_call=True,
)


@callback(
    Output("rs-model-store", "data", allow_duplicate=True),
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-fields-body", "children", allow_duplicate=True),
    Output("rs-fields-usage-seg", "data", allow_duplicate=True),
    Output("rs-sync-model-wrap", "children"),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-sync-model-btn", "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State("rs-fields-search", "value"),
    State("rs-fields-usage-seg", "value"),
    State("rs-preview-store", "data"),
    State("rs-dark-mode-store", "data"),
    prevent_initial_call=True,
)
def handle_sync_model(
    n_clicks: int | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
    query: str | None = "",
    usage_filter: str | None = "all",
    preview_mode: bool | None = False,
    dark_mode: bool | None = False,
) -> tuple[Any, Any, Any, Any, Any, Any, Any, Any, Any, Any]:
    """Đồng bộ thêm trường của bảng khi Semantic Model có chỉnh sửa / phát hành bản mới."""
    if not n_clicks or not raw_detail:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail):
        raise PreventUpdate

    version_id = int(detail["version"]["id"])
    sync_payload: dict[str, Any] = {
        "row_version": int(detail["version"]["row_version"]),
        "visuals": [_visual_payload_from_store(v) for v in (detail.get("visuals") or [])],
    }
    if detail.get("params") is not None:
        sync_payload["params"] = [_param_payload_from_store(p) for p in detail["params"]]

    res = sync_studio_draft_model(ctx, version_id, sync_payload)
    if not res.ok or not res.data:
        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            [toast_error(res.message or "Không đồng bộ được trường từ Semantic Model.")],
        )

    sdata = res.data
    new_detail: dict[str, Any] = sdata["detail"]
    new_bundle = new_detail.get("model") or {}
    editable = _is_detail_editable(new_detail)
    upgraded = bool(sdata.get("upgraded"))
    added_f = int(sdata.get("added_fields_count") or 0)
    added_m = int(sdata.get("added_measures_count") or 0)
    dropped = list(sdata.get("dropped_fields") or [])
    unpub_vno = sdata.get("unpublished_model_version_no")
    new_vno = int(sdata.get("new_model_version_no") or 1)
    old_vno = int(sdata.get("old_model_version_no") or new_vno)

    notifs: list[Any] = []
    if upgraded:
        parts = [f"v{old_vno} → v{new_vno}"]
        if added_f:
            parts.append(f"+{added_f} trường mới")
        if added_m:
            parts.append(f"+{added_m} measure mới")
        note_msg = f"Đã đồng bộ Semantic Model ({', '.join(parts)})."
        notifs.append(toast_success(note_msg))
        if dropped:
            notifs.append(
                toast_warning(
                    "Đã gỡ các trường bị ẩn/xóa trên Model mới: " + ", ".join(dropped[:6])
                )
            )
    else:
        note_msg = f"Đã tải lại danh sách trường (Model v{new_vno})."
        if unpub_vno is not None:
            notifs.append(
                toast_warning(
                    f"Báo cáo đang dùng Model v{new_vno} (ACTIVE). "
                    f"Model đang có bản nháp v{unpub_vno} chưa phát hành — hãy Phát hành ở Model Studio để lấy trường mới."
                )
            )
        else:
            notifs.append(toast_success(f"Đã làm mới danh sách trường — đang ở Model v{new_vno} mới nhất."))

    packed_draft = _pack_draft_for_caller(new_detail, raw_detail)
    return (
        _client_model_bundle(new_bundle),
        packed_draft,
        render_fields_panel(
            new_bundle,
            query=query or "",
            is_editable=editable,
            detail=new_detail,
            selection=selection,
            usage_filter=str(usage_filter or "all"),
        ),
        fields_usage_options(new_detail, new_bundle, selection),
        render_sync_model_control(new_detail, is_editable=editable),
        render_canvas_panel(
            new_detail,
            preview_mode=bool(preview_mode),
            selection=selection,
            dark_mode=bool(dark_mode),
            is_editable=editable,
        ),
        render_settings_panel(new_detail, selection, is_editable=editable),
        render_status_bar(new_detail, dirty=False if upgraded else False, status_note=note_msg),
        False if upgraded else dash.no_update,
        notifs,
    )


@callback(
    Output("rs-sql-modal", "opened"),
    Output("rs-sql-modal-title-text", "children"),
    Output("rs-sql-modal-content", "children"),
    Input({"type": "rs-visual-sql-btn", "code": ALL}, "n_clicks"),
    Input("rs-sql-close", "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-preview-store", "data"),
    State({"type": "rs-preview-param", "index": ALL}, "value"),
    State({"type": "rs-preview-param", "index": ALL}, "id"),
    prevent_initial_call=True,
)
def handle_visual_sql(
    sql_clicks: list[int | None] | None,
    close_clicks: int | None,
    detail: dict[str, Any] | None,
    preview_mode: bool | None = False,
    param_values: list[Any] | None = None,
    param_ids: list[dict[str, Any]] | None = None,
) -> tuple[bool, Any, Any]:
    """Mở modal SQL tự sinh của visual (follow-up 109f mục 6).

    Biên dịch từ visual nháp HIỆN TẠI (kể cả thay đổi chưa lưu) qua cùng
    đường planner như Xem trước; chỉ hiện TÊN bind, không lộ giá trị.
    Ở chế độ Xem trước: áp dụng đúng giá trị bộ lọc đang nhập trên thanh lọc.
    Visual chưa đủ field -> modal hiện lý do thay vì SQL.
    """
    trig = dash.callback_context.triggered_id
    if trig == "rs-sql-close" or not any(sql_clicks or []):
        return False, dash.no_update, dash.no_update
    detail = _hydrate_detail(detail)
    if not isinstance(trig, dict) or not detail:
        raise PreventUpdate
    code = str(trig.get("code") or "")
    visual = next(
        (v for v in (detail.get("visuals") or []) if str(v.get("code")) == code),
        None,
    )
    if visual is None:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    skipped_params: list[str] = []
    try:
        if preview_mode:
            report_filters = preview_filters_from_inputs(detail, param_values, param_ids)
        else:
            report_filters, skipped_params = report_param_placeholder_filters(detail)
    except ServiceError as exc:
        return (
            True,
            f"SQL tự sinh — {code}",
            alert_box(
                title="Chưa đủ dữ liệu để sinh SQL",
                message=exc.message or "Bộ lọc báo cáo không hợp lệ.",
                tone="warning",
            ),
        )
    res = get_studio_visual_sql(
        ctx, int(detail["version"]["id"]), code, visual=visual, extra_filters=report_filters
    )
    if not res.ok:
        return (
            True,
            f"SQL tự sinh — {code}",
            alert_box(
                title="Chưa đủ dữ liệu để sinh SQL",
                message=res.message or "Visual chưa đủ trường.",
                tone="warning",
            ),
        )
    data = res.data or {}
    binds = list(data.get("binds") or [])
    meta = (
        f"Dialect: {data.get('dialect')} · "
        f"Bind: {', '.join(':' + str(b) for b in binds) or '—'} · "
        f"Bảng: {', '.join(str(t) for t in (data.get('tables_used') or [])) or '—'}"
        + (" · RLS đang áp dụng" if data.get("rls_applied") else "")
    )
    body_children: list[Any] = [dmc.Text(meta, size="xs", c="dimmed")]
    if report_filters:
        applied_labels = []
        for param in detail.get("params") or []:
            pcode = str(param.get("code") or "")
            if pcode and pcode not in skipped_params:
                applied_labels.append(
                    f"{param.get('label') or pcode} "
                    f"({param.get('filter_column') or pcode} "
                    f"{param.get('filter_operator') or '='})"
                )
        body_children.append(
            dmc.Text(
                "Bộ lọc báo cáo áp dụng: " + "; ".join(applied_labels)
                + " — giá trị nhập lúc xem trước/chạy, SQL chỉ hiện tên bind.",
                size="xs",
                c="dimmed",
            )
        )
    if skipped_params:
        skipped_labels = [
            f"{p.get('label') or p.get('code')} ({p.get('filter_column') or p.get('code')})"
            for p in (detail.get("params") or [])
            if str(p.get("code") or "") in skipped_params
        ]
        body_children.append(
            alert_box(
                title="Bỏ qua bộ lọc báo cáo",
                message=(
                    "Các lọc sau không có trong SQL vì cột lọc không có trong mô hình "
                    "(Xem trước cũng bỏ qua): " + "; ".join(skipped_labels) + "."
                ),
                tone="warning",
            )
        )
    warnings = list(data.get("warnings") or [])
    if warnings:
        body_children.append(
            alert_box(
                title="Lưu ý",
                message="; ".join(str(w) for w in warnings),
                tone="warning",
            )
        )
    body_children.append(
        html.Pre(str(data.get("sql") or ""), id="rs-sql-code", className="rs-sql-code")
    )
    return True, f"SQL tự sinh — {data.get('visual_title') or code}", body_children


@callback(
    Output("rs-panels-store", "data"),
    Output("rs-fields-panel", "className"),
    Output("rs-settings-panel", "className"),
    Output("rs-fields-collapse-btn", "children"),
    Output("rs-settings-collapse-btn", "children"),
    Input("rs-fields-collapse-btn", "n_clicks"),
    Input("rs-settings-collapse-btn", "n_clicks"),
    State("rs-panels-store", "data"),
    prevent_initial_call=True,
)
def handle_panels_toggle(
    fields_clicks: int | None,
    settings_clicks: int | None,
    state: dict[str, Any] | None,
) -> tuple[dict[str, Any], str, str, Any, Any]:
    """Ẩn/hiện 2 panel bên để mở rộng Report Canvas (follow-up 109f2 mục 4).

    Thu gọn chỉ đổi class CSS (panel vẫn mount để các callback nhắm vào
    rs-fields-body / rs-settings-body không vỡ); canvas flex: 1 tự giãn
    chiếm phần rộng vừa ẩn. Hai bên độc lập.
    """
    trig = dash.callback_context.triggered_id
    cur = dict(state or {})
    fields_collapsed = bool(cur.get("fields_collapsed"))
    settings_collapsed = bool(cur.get("settings_collapsed"))
    if trig == "rs-fields-collapse-btn" and fields_clicks:
        fields_collapsed = not fields_collapsed
    elif trig == "rs-settings-collapse-btn" and settings_clicks:
        settings_collapsed = not settings_collapsed
    else:
        raise PreventUpdate
    new_state = {
        "fields_collapsed": fields_collapsed,
        "settings_collapsed": settings_collapsed,
    }
    fields_cls = (
        "rs-fields-panel rs-panel-collapsed" if fields_collapsed else "rs-fields-panel"
    )
    settings_cls = (
        "rs-settings-panel rs-panel-collapsed"
        if settings_collapsed
        else "rs-settings-panel"
    )
    fields_icon = DashIconify(
        icon="lucide:chevrons-right" if fields_collapsed else "lucide:chevrons-left",
        width=14,
    )
    settings_icon = DashIconify(
        icon="lucide:chevrons-left" if settings_collapsed else "lucide:chevrons-right",
        width=14,
    )
    return new_state, fields_cls, settings_cls, fields_icon, settings_icon


clientside_callback(
    ClientsideFunction(namespace="recon_studio", function_name="afterPanelsToggle"),
    Output("rs-panels-store", "data", allow_duplicate=True),
    Input("rs-panels-store", "data"),
    prevent_initial_call=True,
)


@callback(
    Output("rs-draft-store", "data"),
    Output("rs-canvas-body", "children"),
    Output("rs-status-wrap", "children"),
    Output("rs-dirty-store", "data"),
    Output("rs-studio-notif", "sendNotifications"),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-selection-store", "data", allow_duplicate=True),
    Input({"type": "rs-field-add-btn", "kind": ALL, "id": ALL}, "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State("rs-dirty-store", "data"),
    prevent_initial_call=True,
)
def handle_field_add(
    add_clicks: list[int | None] | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
    dirty: bool | None,
) -> tuple[Any, Any, Any, Any, Any, Any, Any]:
    """Nút +/✓: thêm hoặc gỡ field/measure khỏi visual đang chọn."""
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail) or not any(add_clicks or []):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    kind = str(trig.get("kind") or "field")
    fid = int(trig.get("id") or 0)
    if fid <= 0:
        raise PreventUpdate
    new_detail, msg, new_selection = toggle_field_with_selection(
        detail, kind=kind, field_id=fid, selection=selection
    )
    if msg is None:
        raise PreventUpdate
    sel_out: Any = dash.no_update if new_selection == selection else new_selection
    return (
        _pack_draft_for_caller(new_detail, raw_detail),
        render_canvas_panel(new_detail, selection=new_selection),
        render_status_bar(new_detail, dirty=True, status_note=msg),
        True,
        dash.no_update,
        render_settings_panel(new_detail, new_selection),
        sel_out,
    )


clientside_callback(
    ClientsideFunction(namespace="recon_studio", function_name="syncCheckedFields"),
    Output("rs-checked-fields-store", "data"),
    Output("rs-field-add-checked-btn", "disabled"),
    Output("rs-field-add-checked-btn", "children"),
    Input({"type": "rs-field-check", "kind": ALL, "id": ALL}, "checked"),
    State({"type": "rs-field-check", "kind": ALL, "id": ALL}, "id"),
    State("rs-draft-store", "data"),
    prevent_initial_call=True,
)


def handle_field_check(
    checked_list: list[bool | None] | None,
    detail: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], bool, str]:
    """Hàm thuần theo dõi field đã tick (trình duyệt chạy clientside syncCheckedFields)."""
    items = (dash.callback_context.inputs_list[0] if dash.callback_context.inputs_list else []) or []
    out: list[dict[str, Any]] = []
    for item, val in zip(items, checked_list or [], strict=False):
        if not val:
            continue
        ident = (item or {}).get("id") or {}
        out.append({"kind": str(ident.get("kind") or "field"), "id": int(ident.get("id") or 0)})
    editable = _is_detail_editable(detail) if detail else True
    btn_label = f"+ Đã chọn ({len(out)})" if out else "+ Đã chọn"
    return out, (len(out) == 0 or not editable), btn_label


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-checked-fields-store", "data", allow_duplicate=True),
    Output("rs-selection-store", "data", allow_duplicate=True),
    Output({"type": "rs-field-check", "kind": ALL, "id": ALL}, "checked", allow_duplicate=True),
    Input("rs-field-add-checked-btn", "n_clicks"),
    State("rs-checked-fields-store", "data"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State({"type": "rs-field-check", "kind": ALL, "id": ALL}, "id"),
    prevent_initial_call=True,
)
def handle_bulk_field_add(
    n_clicks: int | None,
    checked_items: list[dict[str, Any]] | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
    check_ids: list[dict[str, Any]] | None,
) -> tuple[Any, Any, Any, Any, Any, Any, Any, Any, list[bool]]:
    """Thêm hàng loạt các trường đã tick rồi bỏ tick tại chỗ."""
    detail = _hydrate_detail(raw_detail)
    if not n_clicks or not detail or not _is_detail_editable(detail) or not checked_items:
        raise PreventUpdate
    new_detail, msg, new_selection = add_checked_fields_with_selection(
        detail, checked_items, selection=selection
    )
    sel_out: Any = dash.no_update if new_selection == selection else new_selection
    return (
        _pack_draft_for_caller(new_detail, raw_detail),
        render_canvas_panel(new_detail, selection=new_selection),
        render_status_bar(new_detail, dirty=True, status_note=msg or "Đã thêm trường đã chọn."),
        True,
        dash.no_update,
        render_settings_panel(new_detail, new_selection),
        [],
        sel_out,
        [False for _ in (check_ids or [])],
    )


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Output("rs-selection-store", "data", allow_duplicate=True),
    Input({"type": "rs-quick-add-visual", "vtype": ALL, "slot": ALL}, "n_clicks"),
    State("rs-draft-store", "data"),
    prevent_initial_call=True,
)
def handle_quick_add_visual(
    add_clicks: list[int | None] | None,
    raw_detail: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any, Any, Any]:
    """Thanh thêm nhanh trên Canvas/Settings: tạo visual trống đúng loại và chọn ngay."""
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail) or not any(add_clicks or []):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    vtype = str(trig.get("vtype") or "TABLE").upper()
    new_detail, new_code = add_empty_visual_to_draft(detail, vtype)
    new_selection = {"visual_code": new_code}
    meta = _visual_type_meta(vtype)
    return (
        _pack_draft_for_caller(new_detail, raw_detail),
        render_canvas_panel(new_detail, selection=new_selection),
        render_status_bar(
            new_detail,
            dirty=True,
            status_note=f"Đã tạo {meta['label']} ({new_code}).",
        ),
        True,
        render_settings_panel(new_detail, new_selection),
        dash.no_update,
        new_selection,
    )


@callback(
    Output("rs-selection-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Input("rs-canvas-tabs", "value"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    prevent_initial_call=True,
)
def handle_canvas_tab_change(
    tab_code: str | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
) -> tuple[Any, Any]:
    """Đổi Tab trên Report Canvas: chuyển tab ở client tức thì, đồng bộ selection + panel Thiết lập."""
    if not tab_code or not raw_detail:
        raise PreventUpdate
    cur_code = str((selection or {}).get("visual_code") or "")
    if str(tab_code) == cur_code:
        raise PreventUpdate
    detail = _hydrate_detail(raw_detail)
    if not detail:
        raise PreventUpdate
    if not any(str(v.get("code")) == str(tab_code) for v in (detail.get("visuals") or [])):
        raise PreventUpdate
    new_sel = {"visual_code": str(tab_code)}
    return new_sel, render_settings_panel(detail, new_sel)


@callback(
    Output("rs-selection-store", "data"),
    Output("rs-settings-body", "children"),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Input({"type": "rs-visual-card", "code": ALL}, "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    prevent_initial_call=True,
)
def handle_visual_select(
    card_clicks: list[int | None] | None,
    raw_detail: dict[str, Any] | None,
    cur_selection: dict[str, Any] | None = None,
) -> tuple[Any, Any, Any]:
    """Bấm card visual trên canvas -> chọn visual, hiện panel phải (bỏ qua nếu đã chọn)."""
    if not raw_detail or not any(card_clicks or []):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    code = str(trig.get("code") or "")
    if code == str((cur_selection or {}).get("visual_code") or ""):
        raise PreventUpdate
    detail = _hydrate_detail(raw_detail)
    if not detail:
        raise PreventUpdate
    selection = {"visual_code": code}
    return (
        selection,
        render_settings_panel(detail, selection),
        render_canvas_panel(detail, selection=selection),
    )


@callback(
    Output("rs-validate-drawer", "opened"),
    Output("rs-validate-drawer-body", "children"),
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-validate-btn", "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-dirty-store", "data"),
    prevent_initial_call=True,
)
def handle_validate(
    n_clicks: int | None,
    raw_detail: dict[str, Any] | None,
    dirty: bool | None = None,
) -> tuple[bool, Any, Any, Any, Any, Any]:
    """Kiểm tra: tự lưu thay đổi chưa lưu (nếu có) rồi gọi validate_studio_report; chỉ báo notification."""
    detail = _hydrate_detail(raw_detail)
    if not n_clicks or not detail:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    working = dict(detail)
    version_id = int(working["version"]["id"])
    saved_dirty: Any = dash.no_update
    if dirty:
        rv = int(working["version"]["row_version"])
        save_payload: dict[str, Any] = {
            "row_version": rv,
            "visuals": [_visual_payload_from_store(v) for v in (working.get("visuals") or [])],
        }
        if working.get("params") is not None:
            save_payload["params"] = [_param_payload_from_store(p) for p in working["params"]]
        sres = save_studio_draft(ctx, version_id, save_payload)
        if not sres.ok:
            msg = sres.message or "Vui lòng kiểm tra lại cấu hình các visual rồi bấm Lưu nháp."
            return False, dash.no_update, dash.no_update, dash.no_update, dash.no_update, [toast_error(msg)]
        working["version"] = dict(working["version"])
        working["version"]["row_version"] = int((sres.data or {}).get("row_version") or rv + 1)
        saved_dirty = False
    res = validate_studio_report(ctx, version_id)
    if not res.ok or not res.data:
        msg = res.message or "Không kiểm tra được báo cáo. Vui lòng thử lại."
        return False, dash.no_update, dash.no_update, dash.no_update, saved_dirty, [toast_error(msg)]
    data = res.data
    errors = list(data.get("errors") or [])
    warnings = list(data.get("warnings") or [])
    if not errors:
        warn_suffix = f" ({len(warnings)} cảnh báo)" if warnings else ""
        notif = [
            toast_success(
                f"Báo cáo hợp lệ — đã kiểm tra {len(working.get('visuals') or [])} visual"
                f"{warn_suffix}. Trạng thái: {data.get('status')}."
            )
        ]
    else:
        summary = "; ".join(
            f"{e.get('visual_title') or e.get('visual_code')}: {e.get('message') or ''}" for e in errors[:3]
        )
        more = f" (+{len(errors) - 3} lỗi khác)" if len(errors) > 3 else ""
        notif = [toast_error(f"Phát hiện {len(errors)} lỗi: {summary}{more}")]
    new_detail = dict(working)
    new_detail["version"] = dict(working["version"])
    new_detail["version"]["status"] = str(data.get("status") or working["version"]["status"])
    new_detail["version"]["row_version"] = int(data.get("row_version") or working["version"]["row_version"])
    return (
        False,
        dash.no_update,
        _pack_draft_for_caller(new_detail, raw_detail),
        render_status_bar(new_detail, dirty=False),
        False,
        notif,
    )


clientside_callback(
    """
    function(n_clicks) { return true; }
    """,
    Output("rs-save-btn", "loading", allow_duplicate=True),
    Input("rs-save-btn", "n_clicks"),
    prevent_initial_call=True,
)


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Output("rs-stale-modal", "opened"),
    Output("rs-stale-modal-content", "children"),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-save-btn", "loading"),
    Input("rs-save-btn", "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State({"type": "rs-param-field", "k": ALL}, "value"),
    State({"type": "rs-param-op", "k": ALL}, "value"),
    State({"type": "rs-param-label", "k": ALL}, "value"),
    prevent_initial_call=True,
)
def handle_save_draft(
    n_clicks: int | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None = None,
    param_field_vals: list[str | None] | None = None,
    param_op_vals: list[str | None] | None = None,
    param_label_vals: list[str | None] | None = None,
) -> tuple[Any, Any, Any, Any, bool, Any, Any, bool]:
    """Lưu nháp: tự gộp bộ lọc đang chọn dở (nếu có), chỉ báo notification, không bật modal."""
    detail = _hydrate_detail(raw_detail)
    if not n_clicks or not detail:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    working = dict(detail)
    pending_added = False
    fid_raw = next((v for v in (param_field_vals or []) if v not in (None, "")), None)
    if fid_raw:
        op = str(next((v for v in (param_op_vals or []) if v), "="))
        lbl = next((v for v in (param_label_vals or []) if v is not None), None)
        added_detail, p_err = add_studio_param(working, field_id=int(fid_raw), operator=op, label=lbl)
        if not p_err:
            working = added_detail
            pending_added = True

    version_id = int(working["version"]["id"])
    row_version = int(working["version"]["row_version"])
    visuals = [_visual_payload_from_store(v) for v in (working.get("visuals") or [])]
    save_payload: dict[str, Any] = {"row_version": row_version, "visuals": visuals}
    if working.get("params") is not None:
        save_payload["params"] = [_param_payload_from_store(p) for p in working["params"]]
    res = save_studio_draft(ctx, version_id, save_payload)
    if not res.ok:
        err_msg = (
            "Bản nháp đã bị thay đổi ở phiên khác. Vui lòng tải lại trang trước khi lưu."
            if res.code == ErrorCode.STALE_DATA
            else (res.message or "Không lưu được bản nháp.")
        )
        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            [toast_error(err_msg)],
            False,
            dash.no_update,
            dash.no_update,
            False,
        )
    new_detail = dict(working)
    new_detail["version"] = dict(working["version"])
    new_detail["version"]["status"] = "DRAFT"
    new_detail["version"]["row_version"] = int((res.data or {}).get("row_version") or row_version + 1)
    settings_out: Any = (
        render_settings_panel(new_detail, selection, active_tab="report")
        if pending_added
        else dash.no_update
    )
    msg = (
        "Đã lưu bản nháp (kèm bộ lọc báo cáo vừa chọn)."
        if pending_added
        else "Đã lưu bản nháp."
    )
    return (
        _pack_draft_for_caller(new_detail, raw_detail),
        render_status_bar(new_detail, dirty=False),
        False,
        [toast_success(msg)],
        False,
        dash.no_update,
        settings_out,
        False,
    )


@callback(
    Output("rs-publish-modal", "opened"),
    Output("rs-publish-alert", "children"),
    Input("rs-publish-btn", "n_clicks"),
    Input("rs-publish-cancel", "n_clicks"),
    prevent_initial_call=True,
)
def handle_publish_modal_toggle(
    btn_clicks: int | None,
    cancel_clicks: int | None,
) -> tuple[bool, Any]:
    trig = dash.callback_context.triggered_id
    if trig == "rs-publish-cancel" and cancel_clicks:
        return False, None
    if trig == "rs-publish-btn" and btn_clicks:
        return True, None
    raise PreventUpdate


@callback(
    Output("rs-publish-modal", "opened", allow_duplicate=True),
    Output("rs-publish-alert", "children", allow_duplicate=True),
    Output("rs-redirect", "href", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-publish-submit", "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-publish-note", "value"),
    prevent_initial_call=True,
)
def handle_publish_submit(
    n_clicks: int | None,
    detail: dict[str, Any] | None,
    note: str | None,
) -> tuple[bool, Any, Any, Any]:
    """Phát hành: yêu cầu Change Note, gọi publish_studio_report rồi tải lại trang."""
    if not n_clicks or not detail:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    version_id = int(detail["version"]["id"])
    report_id = int(detail["report"]["id"])
    res = publish_studio_report(ctx, version_id, {"change_note": note or ""})
    if not res.ok:
        return True, alert_box(message=res.message or "Không thể phát hành.", tone="crit"), dash.no_update, dash.no_update
    return False, None, f"/report-studio/{report_id}", [toast_success("Đã phát hành báo cáo Studio.")]


@callback(
    Output("rs-redirect", "href", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-new-draft-btn", "n_clicks"),
    State("rs-draft-store", "data"),
    prevent_initial_call=True,
)
def handle_new_draft(
    n_clicks: int | None,
    detail: dict[str, Any] | None,
) -> tuple[Any, Any]:
    """Tạo bản nháp mới từ phiên bản ACTIVE rồi tải lại trang."""
    if not n_clicks or not detail:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    report_id = int(detail["report"]["id"])
    res = open_or_create_studio_draft(ctx, report_id)
    if not res.ok:
        return dash.no_update, [toast_error(res.message or "Không tạo được bản nháp.")]
    return f"/report-studio/{report_id}", [toast_success("Đã tạo bản nháp mới.")]


@callback(
    Output("rs-preview-store", "data"),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-header-wrap", "children"),
    Output("rs-preview-filter-wrap", "children"),
    Output("rs-preview-data-store", "data", allow_duplicate=True),
    Input("rs-preview-btn", "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-preview-store", "data"),
    State("rs-selection-store", "data"),
    State("rs-dark-mode-store", "data"),
    prevent_initial_call=True,
)
def handle_preview_toggle(
    n_clicks: int | None,
    raw_detail: dict[str, Any] | None,
    preview: bool | None,
    selection: dict[str, Any] | None,
    dark_mode: bool | None,
) -> tuple[bool, Any, Any, Any, dict[str, Any]]:
    """Chuyển đổi chế độ Xem trước khung (không tự query DB) / Quay lại thiết kế."""
    detail = _hydrate_detail(raw_detail)
    if not n_clicks or not detail:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    new_preview = not bool(preview)
    is_editable = str(detail["version"]["status"]) in _EDITABLE_STATUSES
    return (
        new_preview,
        render_canvas_panel(
            detail,
            preview_mode=new_preview,
            previews=None,
            selection=selection,
            dark_mode=bool(dark_mode),
        ),
        render_designer_header(detail, is_editable=is_editable, preview_mode=new_preview, selection=selection),
        render_preview_filter_bar(detail, local_only=True) if new_preview else None,
        {"seq": 0, "fetched": False, "results": {}},
    )


@callback(
    Output("rs-preview-filter-wrap", "children", allow_duplicate=True),
    Input("rs-preview-store", "data"),
    State("rs-draft-store", "data"),
    prevent_initial_call=True,
)
def handle_preview_lov_refresh(
    preview_on: bool | None,
    raw_detail: dict[str, Any] | None,
) -> Any:
    """Làm mới ngầm options LOV SQL đã hết hạn sau khi khung Xem trước đã mở tức thì."""
    if not preview_on or not raw_detail:
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    detail = _hydrate_detail(raw_detail)
    if not detail:
        raise PreventUpdate
    params = _normalize_preview_params(list(detail.get("params") or []))
    needs_live = False
    for p in params:
        lov = p.get("lov") or {}
        if str(lov.get("lov_type") or "NONE") in ("SQL", "SHARED"):
            loc = resolve_lov_local_cached(ctx, lov)
            if loc.ok and isinstance(loc.data, dict) and loc.data.get("needs_remote"):
                needs_live = True
                break
    if not needs_live:
        raise PreventUpdate
    version_id = int((detail.get("version") or {}).get("id") or 0)
    refreshed_any = False
    for p in params:
        lov = p.get("lov") or {}
        if str(lov.get("lov_type") or "NONE") in ("SQL", "SHARED"):
            loc = resolve_lov_local_cached(ctx, lov)
            if loc.ok and isinstance(loc.data, dict) and loc.data.get("needs_remote"):
                live_opts = _lov_options(ctx, version_id, p, local_only=False)
                if live_opts and live_opts != (loc.data.get("options") or []):
                    refreshed_any = True
    if not refreshed_any:
        raise PreventUpdate
    return render_preview_filter_bar(detail, local_only=True)


@callback(
    Output("rs-redirect", "href", allow_duplicate=True),
    Input("rs-menu-view-report", "n_clicks"),
    Input("rs-menu-back-center", "n_clicks"),
    State("rs-draft-store", "data"),
    prevent_initial_call=True,
)
def handle_header_menu(
    view_clicks: int | None,
    back_clicks: int | None,
    detail: dict[str, Any] | None,
) -> Any:
    """Menu ... : Xem ở /reports hoặc quay lại Report Studio."""
    if not detail:
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    report_id = int(detail["report"]["id"])
    if trig == "rs-menu-view-report" and view_clicks:
        return f"/reports/{report_id}"
    if trig == "rs-menu-back-center" and back_clicks:
        return "/report-studio"
    raise PreventUpdate


@callback(
    Output("rs-redirect", "href", allow_duplicate=True),
    Output("rs-stale-modal", "opened", allow_duplicate=True),
    Input("rs-stale-reload-btn", "n_clicks"),
    Input("rs-stale-keep-btn", "n_clicks"),
    State("rs-draft-store", "data"),
    prevent_initial_call=True,
)
def handle_stale_modal(
    reload_clicks: int | None,
    keep_clicks: int | None,
    detail: dict[str, Any] | None,
) -> tuple[Any, bool]:
    """Modal STALE_DATA: tải lại bản mới hoặc giữ phiên bản đang sửa."""
    trig = dash.callback_context.triggered_id
    if trig == "rs-stale-keep-btn" and keep_clicks:
        return dash.no_update, False
    if trig == "rs-stale-reload-btn" and reload_clicks and detail:
        return f"/report-studio/{int(detail['report']['id'])}", False
    raise PreventUpdate


# ─── Bước 4: Canvas 12 cột, Data Wells, Filters & Preview ───────────────────


def _triggered_input_value(group_idx: int, code: str, idx: int) -> Any:
    """Giá trị của input pattern-matching vừa bắn (theo inputs_list)."""
    groups = dash.callback_context.inputs_list or []
    if group_idx < 0 or group_idx >= len(groups):
        return None
    for item in groups[group_idx] or []:
        ident = (item or {}).get("id") or {}
        raw_idx = ident.get("idx")
        item_idx = int(raw_idx) if raw_idx is not None else -1
        if str(ident.get("code") or "") == code and item_idx == idx:
            return (item or {}).get("value")
    return None


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-dnd-store", "data"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    prevent_initial_call=True,
)
def handle_dnd_drop(
    payload: dict[str, Any] | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any, Any]:
    """Nhận sự kiện kéo-thả từ studio_drag_drop.js (field vào well / đổi thứ tự)."""
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail) or not payload or not isinstance(payload, dict):
        raise PreventUpdate
    kind = str(payload.get("kind") or "")
    if kind == "field-drop":
        new_detail, err = apply_field_drop(
            detail,
            kind=str(payload.get("field_kind") or "field"),
            field_id=int(payload.get("field_id") or 0),
            visual_code=str(payload.get("visual_code") or ""),
            well_role=str(payload.get("well_role") or ""),
        )
        if err:
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                [toast_error(err)],
            )
        return (
            _pack_draft_for_caller(new_detail, raw_detail),
            render_canvas_panel(new_detail, selection=selection),
            render_status_bar(
                new_detail,
                dirty=True,
                status_note=f"Đã thêm trường vào visual {payload.get('visual_code')}.",
            ),
            True,
            render_settings_panel(new_detail, selection),
            dash.no_update,
        )
    if kind == "visual-reorder":
        new_detail, ok = reorder_visual(
            detail,
            str(payload.get("from_code") or ""),
            str(payload.get("to_code") or ""),
        )
        if not ok:
            raise PreventUpdate
        return (
            _pack_draft_for_caller(new_detail, raw_detail),
            render_canvas_panel(new_detail, selection=selection),
            render_status_bar(new_detail, dirty=True, status_note="Đã đổi thứ tự visual."),
            True,
            render_settings_panel(new_detail, selection),
            dash.no_update,
        )
    if kind == "visual-field-reorder":
        vcode = str(payload.get("visual_code") or "")
        raw_from = payload.get("from_idx")
        raw_to = payload.get("to_idx")
        from_idx = int(str(raw_from)) if raw_from is not None else -1
        to_idx = int(str(raw_to)) if raw_to is not None else -1
        new_detail, ok, err = reorder_visual_field(detail, vcode, from_idx, to_idx)
        if err:
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                [toast_error(err)],
            )
        if not ok:
            raise PreventUpdate
        next_sel = selection or {"visual_code": vcode}
        return (
            _pack_draft_for_caller(new_detail, raw_detail),
            render_canvas_panel(new_detail, selection=next_sel),
            render_status_bar(new_detail, dirty=True, status_note="Đã đổi thứ tự cột trên card."),
            True,
            render_settings_panel(new_detail, next_sel),
            dash.no_update,
        )
    raise PreventUpdate


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Output("rs-selection-store", "data", allow_duplicate=True),
    Input({"type": "rs-visual-move-up", "code": ALL}, "n_clicks"),
    Input({"type": "rs-visual-move-down", "code": ALL}, "n_clicks"),
    Input({"type": "rs-visual-duplicate", "code": ALL}, "n_clicks"),
    Input({"type": "rs-visual-delete", "code": ALL}, "n_clicks"),
    Input({"type": "rs-visual-delete-btn", "code": ALL}, "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    prevent_initial_call=True,
)
def handle_visual_actions(
    up_clicks: list[int | None] | None,
    down_clicks: list[int | None] | None,
    dup_clicks: list[int | None] | None,
    delete_clicks: list[int | None] | None,
    delete_btn_clicks: list[int | None] | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any, Any, Any]:
    """Nút lên/xuống, nhân bản, xóa visual trên canvas và panel phải."""
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if isinstance(trig, dict):
        code = str(trig.get("code") or "")
        kind = str(trig.get("type") or "")
        clicks = {
            "rs-visual-move-up": up_clicks,
            "rs-visual-move-down": down_clicks,
            "rs-visual-duplicate": dup_clicks,
            "rs-visual-delete": delete_clicks,
            "rs-visual-delete-btn": delete_btn_clicks,
        }.get(kind)
        if not any(clicks or []):
            raise PreventUpdate
        if kind == "rs-visual-move-up":
            new_detail, ok = move_visual(detail, code, "up")
            msg = "Đã di chuyển visual lên." if ok else None
        elif kind == "rs-visual-move-down":
            new_detail, ok = move_visual(detail, code, "down")
            msg = "Đã di chuyển visual xuống." if ok else None
        elif kind == "rs-visual-duplicate":
            new_detail = duplicate_visual(detail, code)
            msg = f"Đã nhân bản visual {code}."
        else:
            new_detail = delete_visual(detail, code)
            msg = f"Đã xóa visual {code} khỏi bản nháp."
        new_selection = selection
        if kind == "rs-visual-duplicate" and new_detail.get("visuals"):
            new_selection = {"visual_code": str(new_detail["visuals"][-1].get("code") or "")}
        elif kind in ("rs-visual-delete", "rs-visual-delete-btn") and (
            selection or {}
        ).get("visual_code") == code:
            remaining = sorted(
                new_detail.get("visuals") or [],
                key=lambda v: int(v.get("display_order") or 0),
            )
            new_selection = {"visual_code": str(remaining[0].get("code"))} if remaining else None
        return (
            _pack_draft_for_caller(new_detail, raw_detail),
            render_canvas_panel(new_detail, selection=new_selection),
            render_status_bar(new_detail, dirty=True, status_note=msg),
            True,
            render_settings_panel(new_detail, new_selection),
            dash.no_update,
            new_selection,
        )
    raise PreventUpdate


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-type-confirm-modal", "opened"),
    Output("rs-type-confirm-body", "children"),
    Output("rs-type-pending-store", "data"),
    Input("rs-set-title", "value"),
    Input("rs-set-type", "value"),
    Input("rs-set-height-size", "value"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    prevent_initial_call=True,
)
def handle_settings_change(
    title: str | None,
    vtype: str | None,
    height_size: str | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any, bool, Any, Any]:
    """Tiêu đề / loại / cao của visual đang chọn (guard mount-firing).

    Đổi loại visual có field bị loại -> mở modal xác nhận thay vì áp ngay.
    """
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail):
        raise PreventUpdate
    sel_code = (selection or {}).get("visual_code")
    visual = next(
        (v for v in (detail.get("visuals") or []) if str(v.get("code")) == str(sel_code)),
        None,
    )
    if visual is None:
        raise PreventUpdate
    new_title = str(title or "")
    new_type = str(vtype or visual.get("visual_type"))
    new_height = str(height_size or "M")
    changed = (
        new_title != str(visual.get("title") or "")
        or new_type != str(visual.get("visual_type"))
        or new_height != str(visual.get("height_size") or "M")
    )
    if not changed:
        raise PreventUpdate
    type_changed = False
    if new_type != str(visual.get("visual_type")):
        bundle = detail.get("model") or {}
        kept, dropped = remap_visual_fields(visual, new_type, bundle)
        if dropped:
            pending = {
                "visual_code": str(visual.get("code")),
                "new_type": new_type,
                "kept": kept,
                "dropped": dropped,
            }
            body = dmc.Stack(
                [
                    dmc.Text(
                        "Đổi loại visual sẽ loại bỏ các trường sau vì không tương thích:",
                        size="sm",
                    ),
                    dmc.List([dmc.ListItem(d) for d in dropped]),
                    dmc.Text(
                        "Bấm Xác nhận để đổi loại và loại các trường trên.",
                        size="xs",
                        c="dimmed",
                    ),
                ],
                gap="xs",
            )
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                True,
                body,
                pending,
            )
        visual["visual_type"] = new_type
        visual["fields"] = kept
        type_changed = True
    visual["title"] = new_title
    visual["height_size"] = new_height
    return (
        _pack_draft_for_caller(detail, raw_detail),
        render_canvas_panel(detail, selection=selection),
        render_status_bar(detail, dirty=True),
        True,
        # Chỉ vẽ lại panel phải khi đổi loại visual (wells đổi cấu trúc).
        # Đổi tiêu đề/cao: control đã hiển thị giá trị mới, vẽ lại
        # chỉ làm mất focus khi user đang gõ tiêu đề (debounce 300ms).
        render_settings_panel(detail, selection) if type_changed else dash.no_update,
        False,
        dash.no_update,
        dash.no_update,
    )


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Input({"type": "rs-cfg-bar-mode", "code": ALL}, "value"),
    Input({"type": "rs-cfg-bar-orient", "code": ALL}, "value"),
    Input({"type": "rs-cfg-area-stacked", "code": ALL}, "checked"),
    Input({"type": "rs-cfg-pie-percent", "code": ALL}, "checked"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    prevent_initial_call=True,
)
def handle_chart_config_change(
    bar_modes: list[str | None],
    bar_orients: list[str | None],
    area_stacked: list[bool | None],
    pie_percent: list[bool | None],
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any]:
    """Cập nhật tùy chọn nhanh của biểu đồ (bar_mode, orientation, stacked, show_percent)."""
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail):
        raise PreventUpdate
    trig = dash.ctx.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    code = str(trig.get("code") or "")
    visual = next(
        (v for v in (detail.get("visuals") or []) if str(v.get("code")) == code),
        None,
    )
    if visual is None:
        raise PreventUpdate
    cfg = dict(visual.get("config") or {})
    t_type = str(trig.get("type") or "")
    changed = False
    if t_type == "rs-cfg-bar-mode" and bar_modes:
        val = str(bar_modes[0] or "group")
        if val != str(cfg.get("bar_mode") or "group"):
            cfg["bar_mode"] = val
            changed = True
    elif t_type == "rs-cfg-bar-orient" and bar_orients:
        val = str(bar_orients[0] or "v")
        if val != str(cfg.get("orientation") or "v"):
            cfg["orientation"] = val
            changed = True
    elif t_type == "rs-cfg-area-stacked" and area_stacked:
        val_b = bool(area_stacked[0])
        if val_b != bool(cfg.get("stacked")):
            cfg["stacked"] = val_b
            changed = True
    elif t_type == "rs-cfg-pie-percent" and pie_percent:
        val_b = bool(pie_percent[0])
        if val_b != bool(cfg.get("show_percent", True)):
            cfg["show_percent"] = val_b
            changed = True
    if not changed:
        raise PreventUpdate
    visual["config"] = cfg
    return (
        _pack_draft_for_caller(detail, raw_detail),
        render_canvas_panel(detail, selection=selection),
        render_status_bar(detail, dirty=True),
        True,
    )


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-type-confirm-modal", "opened", allow_duplicate=True),
    Output("rs-type-pending-store", "data", allow_duplicate=True),
    Input("rs-type-confirm-yes", "n_clicks"),
    Input("rs-type-confirm-no", "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State("rs-type-pending-store", "data"),
    prevent_initial_call=True,
)
def handle_type_confirm(
    yes_clicks: int | None,
    no_clicks: int | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
    pending: dict[str, Any] | None,
) -> tuple[Any, Any, Any, Any, Any, bool, Any]:
    """Modal xác nhận đổi loại visual: áp remap hoặc hủy (vẽ lại panel)."""
    trig = dash.callback_context.triggered_id
    detail = _hydrate_detail(raw_detail)
    if not _is_detail_editable(detail):
        raise PreventUpdate
    if trig == "rs-type-confirm-no" and no_clicks:
        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            render_settings_panel(detail, selection) if detail else dash.no_update,
            False,
            None,
        )
    if trig == "rs-type-confirm-yes" and yes_clicks and detail and pending:
        code = str(pending.get("visual_code") or "")
        visual = next(
            (v for v in (detail.get("visuals") or []) if str(v.get("code")) == code),
            None,
        )
        if visual is None:
            raise PreventUpdate
        visual["visual_type"] = str(pending.get("new_type"))
        visual["fields"] = list(pending.get("kept") or [])
        return (
            _pack_draft_for_caller(detail, raw_detail),
            render_canvas_panel(detail, selection=selection),
            render_status_bar(detail, dirty=True),
            True,
            render_settings_panel(detail, selection),
            False,
            None,
        )
    raise PreventUpdate


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Input({"type": "rs-well-agg", "code": ALL, "idx": ALL}, "value"),
    Input({"type": "rs-well-sort", "code": ALL, "idx": ALL}, "value"),
    Input({"type": "rs-well-remove", "code": ALL, "idx": ALL}, "n_clicks"),
    Input({"type": "rs-well-format", "code": ALL, "idx": ALL}, "value"),
    Input({"type": "rs-well-datepart", "code": ALL, "idx": ALL}, "value"),
    Input({"type": "rs-well-label", "code": ALL, "idx": ALL}, "value"),
    Input({"type": "rs-well-align", "code": ALL, "idx": ALL}, "value"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    prevent_initial_call=True,
)
def handle_well_change(
    agg_vals: list[str | None] | None,
    sort_vals: list[str | None] | None,
    remove_clicks: list[int | None] | None,
    format_vals: list[str | None] | None,
    datepart_vals: list[str | None] | None,
    label_vals: list[str | None] | dict[str, Any] | None = None,
    align_vals: list[str | None] | dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
    selection: dict[str, Any] | None = None,
) -> tuple[Any, Any, Any, Any, Any]:
    """Aggregation / DatePart / Sort / Format / Label / Align / Gỡ field trong Data Well (guard mount-firing)."""
    if detail is None and isinstance(label_vals, dict):
        detail = label_vals
        selection = align_vals if isinstance(align_vals, dict) else None
        label_vals = None
        align_vals = None
    raw_detail = detail
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    code = str(trig.get("code") or "")
    raw_idx = trig.get("idx")
    idx = int(raw_idx) if raw_idx is not None else -1
    visual = next(
        (v for v in (detail.get("visuals") or []) if str(v.get("code")) == code),
        None,
    )
    if visual is None or idx < 0 or idx >= len(visual.get("fields") or []):
        raise PreventUpdate
    kind = str(trig.get("type") or "")
    field = visual["fields"][idx]
    if kind == "rs-well-remove":
        if not any(remove_clicks or []):
            raise PreventUpdate
        visual["fields"] = [f for i, f in enumerate(visual["fields"]) if i != idx]
    elif kind == "rs-well-agg":
        new_val = _triggered_input_value(0, code, idx)
        if new_val is None or str(new_val) == str(field.get("aggregation") or ""):
            raise PreventUpdate
        field["aggregation"] = str(new_val)
    elif kind == "rs-well-sort":
        new_val = _triggered_input_value(1, code, idx)
        if new_val is None or str(new_val) == str(field.get("sort_direction") or ""):
            raise PreventUpdate
        field["sort_direction"] = str(new_val) or None
    elif kind == "rs-well-format":
        new_val = _triggered_input_value(3, code, idx)
        if new_val is None or str(new_val) == str(field.get("format_mask") or ""):
            raise PreventUpdate
        field["format_mask"] = str(new_val) or None
    elif kind == "rs-well-datepart":
        new_val = _triggered_input_value(4, code, idx)
        if new_val is None or str(new_val) == str(field.get("date_part") or ""):
            raise PreventUpdate
        field["date_part"] = str(new_val) or None
    elif kind == "rs-well-label":
        new_val = _triggered_input_value(5, code, idx)
        if new_val is None:
            raise PreventUpdate
        cleaned = str(new_val).strip() or None
        if cleaned == (field.get("label_override") or None):
            raise PreventUpdate
        field["label_override"] = cleaned
    elif kind == "rs-well-align":
        new_val = _triggered_input_value(6, code, idx)
        if new_val is None:
            raise PreventUpdate
        cleaned_align = str(new_val).strip().upper() or None
        if cleaned_align == (field.get("alignment") or None):
            raise PreventUpdate
        field["alignment"] = cleaned_align
    else:
        raise PreventUpdate
    note = f"Đã gỡ trường khỏi visual {code}." if kind == "rs-well-remove" else None
    return (
        _pack_draft_for_caller(detail, raw_detail),
        render_canvas_panel(detail, selection=selection),
        render_status_bar(detail, dirty=True, status_note=note),
        True,
        render_settings_panel(detail, selection)
        if kind == "rs-well-remove"
        else dash.no_update,
    )


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-filter-add-btn", "n_clicks"),
    Input({"type": "rs-visual-filter-remove", "code": ALL, "idx": ALL}, "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State("rs-filter-field", "value"),
    State("rs-filter-op", "value"),
    State("rs-filter-value", "value"),
    prevent_initial_call=True,
)
def handle_visual_filter(
    add_clicks: int | None,
    remove_clicks: list[int | None] | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
    field_id: str | None,
    op: str | None,
    value: str | None,
) -> tuple[Any, Any, Any, Any, Any]:
    """Thêm / xóa bộ lọc của visual đang chọn (lưu trong config.filters)."""
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    sel_code = str((selection or {}).get("visual_code") or "")
    visual = next(
        (v for v in (detail.get("visuals") or []) if str(v.get("code")) == sel_code),
        None,
    )
    if visual is None:
        raise PreventUpdate
    config = dict(visual.get("config") or {})
    filters = list(config.get("filters") or [])
    if trig == "rs-filter-add-btn" and add_clicks:
        if not field_id or value is None or str(value).strip() == "":
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                [toast_error("Chọn trường và nhập giá trị lọc.")],
            )
        filters.append(
            {
                "field_id": int(field_id),
                "operator": str(op or "="),
                "value": str(value).strip(),
            }
        )
        config["filters"] = filters
        visual["config"] = config
    elif isinstance(trig, dict) and trig.get("type") == "rs-visual-filter-remove":
        if not any(remove_clicks or []):
            raise PreventUpdate
        raw_idx = trig.get("idx")
        idx = int(raw_idx) if raw_idx is not None else -1
        if idx < 0 or idx >= len(filters):
            raise PreventUpdate
        filters = [f for i, f in enumerate(filters) if i != idx]
        config["filters"] = filters
        visual["config"] = config
    else:
        raise PreventUpdate
    return (
        _pack_draft_for_caller(detail, raw_detail),
        render_settings_panel(detail, selection),
        render_status_bar(detail, dirty=True),
        True,
        dash.no_update,
    )


# Follow-up 109f2 mục 3b: hiện thanh progress NGAY khi bấm Nạp dữ liệu thử
# (clientside — chạy đồng bộ trong trình duyệt, không chờ server — nên không
# bị race với response của fetch; fetch lỗi hay xong đều có callback server
# ẩn lại).
clientside_callback(
    """
    function(run_clicks, retry_clicks) {
        var clicked = (run_clicks || []).some(function (n) { return !!n; }) ||
            (retry_clicks || []).some(function (n) { return !!n; });
        if (!clicked) return window.dash_clientside.no_update;
        return {"display": "block"};
    }
    """,
    Output("rs-preview-progress-wrap", "style"),
    Input({"type": "rs-preview-run-btn", "k": ALL}, "n_clicks"),
    Input({"type": "rs-visual-retry", "code": ALL}, "n_clicks"),
    prevent_initial_call=True,
)


@callback(
    Output("rs-preview-progress-wrap", "style", allow_duplicate=True),
    Input("rs-preview-data-store", "data"),
    prevent_initial_call=True,
)
def handle_preview_loading_hide(previews: dict[str, Any] | None) -> dict[str, str]:
    """Ẩn thanh progress khi fetch xong (dữ liệu mới về, kể cả lỗi từng visual)."""
    if not previews:
        raise PreventUpdate
    return {"display": "none"}


@callback(
    Output("rs-preview-data-store", "data"),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Output("rs-preview-progress-wrap", "style", allow_duplicate=True),
    Input({"type": "rs-preview-run-btn", "k": ALL}, "n_clicks"),
    Input({"type": "rs-visual-retry", "code": ALL}, "n_clicks"),
    State("rs-preview-store", "data"),
    State("rs-draft-store", "data"),
    State({"type": "rs-preview-param", "index": ALL}, "value"),
    State({"type": "rs-preview-param", "index": ALL}, "id"),
    State("rs-preview-seq-store", "data"),
    prevent_initial_call=True,
)
def handle_preview_fetch(
    run_clicks: list[int | None] | None,
    retry_clicks: list[int | None] | None,
    preview_on: bool | None,
    detail: dict[str, Any] | None,
    param_vals: list[Any] | None,
    param_ids: list[dict[str, Any]] | None,
    seq: int | None,
) -> tuple[Any, Any, Any]:
    """Chạy nạp dữ liệu thử theo Bộ lọc báo cáo đã chọn khi bấm Nạp dữ liệu thử."""
    if not preview_on or not detail:
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    ttype = str(trig.get("type") or "")
    if ttype == "rs-preview-run-btn" and not any(run_clicks or []):
        raise PreventUpdate
    if ttype == "rs-visual-retry" and not any(retry_clicks or []):
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    try:
        report_filters = preview_filters_from_inputs(detail, param_vals, param_ids)
    except ServiceError as exc:
        # Follow-up 109f2 mục 3b: fetch lỗi validation thì data-store không
        # đổi (không có callback ẩn) nên tự ẩn progress ở đây.
        return dash.no_update, [toast_error(exc.message)], {"display": "none"}
    new_seq = int(seq or 0) + 1
    version_id = int(detail["version"]["id"])
    results: dict[str, Any] = {}
    for vis in detail.get("visuals") or []:
        code = str(vis.get("code"))
        res = preview_studio_visual(
            ctx,
            version_id,
            code,
            {"request_seq": new_seq, "filters": report_filters},
            visual=_visual_payload_from_store(vis),
        )
        if not res.ok:
            results[code] = {
                "state": "error",
                "error": res.message or "Không xem trước được visual.",
            }
        else:
            results[code] = {"state": "data", "data": res.data}
    return {"seq": new_seq, "fetched": True, "results": results}, dash.no_update, dash.no_update


@callback(
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Output("rs-preview-seq-store", "data"),
    Input("rs-preview-data-store", "data"),
    State("rs-draft-store", "data"),
    State("rs-preview-store", "data"),
    State("rs-selection-store", "data"),
    State("rs-dark-mode-store", "data"),
    State("rs-preview-seq-store", "data"),
    prevent_initial_call=True,
)
def handle_preview_render(
    previews: dict[str, Any] | None,
    detail: dict[str, Any] | None,
    preview_on: bool | None,
    selection: dict[str, Any] | None,
    dark_mode: bool | None,
    applied_seq: int | None,
) -> tuple[Any, int]:
    """Vẽ canvas xem trước; bỏ qua khi chưa nạp hoặc response có request_seq cũ hơn."""
    if not detail or not preview_on or not previews or not previews.get("fetched"):
        raise PreventUpdate
    incoming_seq = int(previews.get("seq") or 0)
    if incoming_seq < int(applied_seq or 0):
        raise PreventUpdate
    return (
        render_canvas_panel(
            detail,
            preview_mode=True,
            previews=previews,
            selection=selection,
            dark_mode=bool(dark_mode),
        ),
        incoming_seq,
    )


@callback(
    Output("rs-selection-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-canvas-body", "children", allow_duplicate=True),
    Input({"type": "rs-val-issue", "code": ALL}, "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-preview-store", "data"),
    prevent_initial_call=True,
)
def handle_validation_issue_click(
    issue_clicks: list[int | None] | None,
    detail: dict[str, Any] | None,
    preview_on: bool | None,
) -> tuple[Any, Any, Any]:
    """Bấm lỗi trong Validation Drawer -> nhảy đúng visual (chọn + highlight)."""
    if not detail or not any(issue_clicks or []):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    selection = {"visual_code": str(trig.get("code") or "")}
    return (
        selection,
        render_settings_panel(detail, selection),
        render_canvas_panel(
            detail, preview_mode=bool(preview_on), selection=selection
        ),
    )


@callback(
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-dirty-store", "data", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input({"type": "rs-param-add-btn", "k": ALL}, "n_clicks"),
    Input({"type": "rs-param-remove", "code": ALL}, "n_clicks"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State({"type": "rs-param-field", "k": ALL}, "value"),
    State({"type": "rs-param-op", "k": ALL}, "value"),
    State({"type": "rs-param-label", "k": ALL}, "value"),
    State("rs-dirty-store", "data"),
    prevent_initial_call=True,
)
def handle_report_param_action(
    add_clicks: list[int | None] | None,
    remove_clicks: list[int | None] | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
    field_vals: list[str | None] | None,
    op_vals: list[str | None] | None,
    label_vals: list[str | None] | None,
    dirty: bool | None = None,
) -> tuple[Any, Any, Any, Any, Any]:
    """Thêm / xóa tham số báo cáo và lưu thẳng xuống DB (save_studio_params)."""
    detail = _hydrate_detail(raw_detail)
    if not detail or not _is_detail_editable(detail):
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    if not isinstance(trig, dict):
        raise PreventUpdate
    kind = str(trig.get("type") or "")
    if kind == "rs-param-add-btn":
        if not any(add_clicks or []):
            raise PreventUpdate
        fid_raw = next((v for v in (field_vals or []) if v not in (None, "")), None)
        if not fid_raw:
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                [toast_error("Vui lòng chọn trường lọc cho tham số.")],
            )
        op = str(next((v for v in (op_vals or []) if v), "="))
        lbl = next((v for v in (label_vals or []) if v is not None), None)
        new_detail, err = add_studio_param(detail, field_id=int(fid_raw), operator=op, label=lbl)
        if err:
            return dash.no_update, dash.no_update, dash.no_update, dash.no_update, [toast_error(err)]
        msg = "Đã thêm và lưu bộ lọc báo cáo."
    elif kind == "rs-param-remove":
        if not any(remove_clicks or []):
            raise PreventUpdate
        pcode = str(trig.get("code") or "")
        new_detail, ok = remove_studio_param(detail, pcode)
        if not ok:
            raise PreventUpdate
        msg = f"Đã xóa và lưu bộ lọc {pcode}."
    else:
        raise PreventUpdate

    ctx = get_current_ctx()
    saved_dirty: Any = bool(dirty)
    if ctx is not None:
        version_id = int(new_detail["version"]["id"])
        row_version = int(new_detail["version"]["row_version"])
        res = save_studio_params(
            ctx,
            version_id,
            {
                "row_version": row_version,
                "params": [_param_payload_from_store(p) for p in (new_detail.get("params") or [])],
            },
        )
        if not res.ok:
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                [toast_error(res.message or "Không lưu được bộ lọc báo cáo.")],
            )
        data = res.data or {}
        new_detail = dict(new_detail)
        new_detail["version"] = dict(new_detail["version"])
        new_detail["version"]["status"] = str(data.get("status") or "DRAFT")
        new_detail["version"]["row_version"] = int(data.get("row_version") or row_version + 1)
        if data.get("params") is not None:
            new_detail["params"] = list(data["params"])
    return (
        _pack_draft_for_caller(new_detail, raw_detail),
        render_settings_panel(new_detail, selection, active_tab="report"),
        render_status_bar(new_detail, dirty=bool(saved_dirty)),
        dash.no_update,
        [toast_success(msg)],
    )


# ─── Task 111 Bước 4: Modal Cấu hình Tham số, LOV & Layout 12 cột ────────────


@callback(
    Output("rs-params-modal", "opened", allow_duplicate=True),
    Output("rs-params-modal-store", "data", allow_duplicate=True),
    Output("rs-params-modal-content", "children", allow_duplicate=True),
    Input({"type": "rs-param-open-modal-btn", "k": ALL}, "n_clicks"),
    Input({"type": "rs-param-edit-btn", "code": ALL}, "n_clicks"),
    Input("rs-pmodal-cancel-btn", "n_clicks"),
    State("rs-draft-store", "data"),
    prevent_initial_call=True,
)
def handle_open_or_close_params_modal(
    open_clicks: list[int | None] | None,
    edit_clicks: list[int | None] | None,
    cancel_clicks: int | None,
    detail: dict[str, Any] | None,
) -> tuple[bool, Any, Any]:
    """Mở hoặc đóng Modal cấu hình đầy đủ Tham số, LOV và Layout 12 cột."""
    trig = dash.callback_context.triggered_id
    if trig == "rs-pmodal-cancel-btn":
        if not cancel_clicks:
            raise PreventUpdate
        return False, dash.no_update, dash.no_update
    if not detail or not isinstance(trig, dict):
        raise PreventUpdate
    detail = _hydrate_detail(detail)
    if not detail:
        raise PreventUpdate
    kind = str(trig.get("type") or "")
    if kind == "rs-param-open-modal-btn":
        if not any(open_clicks or []):
            raise PreventUpdate
        editing_code = None
    elif kind == "rs-param-edit-btn":
        if not any(edit_clicks or []):
            raise PreventUpdate
        editing_code = str(trig.get("code") or "") or None
    else:
        raise PreventUpdate

    params = copy.deepcopy(list(detail.get("params") or []))
    if editing_code is None and params:
        editing_code = str(params[0].get("code") or "")
    ctx = get_current_ctx()
    editable = _is_detail_editable(detail)
    modal_state = {"editing_code": editing_code, "params": params}
    body = render_studio_params_modal_body(
        detail,
        params,
        editing_code=editing_code,
        ctx=ctx,
        is_editable=editable,
    )
    return True, modal_state, body


@callback(
    Output({"type": "rs-pm-lov-none-box", "k": MATCH}, "style"),
    Output({"type": "rs-pm-lov-shared-box", "k": MATCH}, "style"),
    Output({"type": "rs-pm-lov-static-box", "k": MATCH}, "style"),
    Output({"type": "rs-pm-lov-sql-box", "k": MATCH}, "style"),
    Output({"type": "rs-pm-lov-lookup-box", "k": MATCH}, "style"),
    Input({"type": "rs-pm-lov-type", "k": MATCH}, "value"),
    prevent_initial_call=True,
)
def handle_pm_lov_type_switch(
    lov_type: str | None,
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    """Chuyển khung cấu hình LOV trong Modal mà không vẽ lại toàn bộ bảng."""
    t = str(lov_type or "NONE").upper()
    return (
        {"display": "block" if t == "NONE" else "none"},
        {"display": "block" if t == "SHARED" else "none"},
        {"display": "block" if t == "STATIC" else "none"},
        {"display": "block" if t == "SQL" else "none"},
        {"display": "block" if t == "LOOKUP" else "none"},
    )


@callback(
    Output({"type": "rs-pm-test-sql-result", "k": ALL}, "children"),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input({"type": "rs-pm-test-sql-btn", "k": ALL}, "n_clicks"),
    State({"type": "rs-pm-lov-ds", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-sql", "k": ALL}, "value"),
    prevent_initial_call=True,
)
def handle_pm_test_sql(
    n_clicks_list: list[int | None] | None,
    ds_vals: list[str | None] | None,
    sql_texts: list[str | None] | None,
) -> tuple[list[Any], list[Any]]:
    """Kiểm tra cú pháp & xem trước dữ liệu SQL LOV ngay trong Modal của Studio."""
    clicks = n_clicks_list or []
    if not clicks or not any(clicks):
        raise PreventUpdate
    ctx = get_current_ctx()
    if ctx is None:
        raise PreventUpdate
    ds_val = (ds_vals or [None])[0]
    sql_text = (sql_texts or [None])[0]
    preview, notifs = run_sql_test_helper(ctx, ds_val=ds_val, sql_text=sql_text)
    return [preview for _ in clicks], notifs


@callback(
    Output("rs-params-modal-store", "data", allow_duplicate=True),
    Output("rs-params-modal-content", "children", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input({"type": "rs-pm-sel", "code": ALL}, "n_clicks"),
    Input({"type": "rs-pm-new-btn", "k": ALL}, "n_clicks"),
    Input({"type": "rs-pm-del", "code": ALL}, "n_clicks"),
    Input({"type": "rs-pm-autolayout-btn", "k": ALL}, "n_clicks"),
    Input({"type": "rs-pm-row", "code": ALL}, "value"),
    Input({"type": "rs-pm-span", "code": ALL}, "value"),
    Input({"type": "rs-pm-apply-lov-btn", "k": ALL}, "n_clicks"),
    Input("rs-pmodal-drag-store", "data"),
    State("rs-params-modal-store", "data"),
    State("rs-draft-store", "data"),
    State({"type": "rs-pm-new-field", "k": ALL}, "value"),
    State({"type": "rs-pm-new-op", "k": ALL}, "value"),
    State({"type": "rs-pm-label", "code": ALL}, "id"),
    State({"type": "rs-pm-label", "code": ALL}, "value"),
    State({"type": "rs-pm-fcol", "code": ALL}, "value"),
    State({"type": "rs-pm-op", "code": ALL}, "value"),
    State({"type": "rs-pm-dtype", "code": ALL}, "value"),
    State({"type": "rs-pm-ctype", "code": ALL}, "value"),
    State({"type": "rs-pm-vis", "code": ALL}, "checked"),
    State({"type": "rs-pm-req", "code": ALL}, "checked"),
    State({"type": "rs-pm-deftype", "code": ALL}, "value"),
    State({"type": "rs-pm-defval", "code": ALL}, "value"),
    State({"type": "rs-pm-order", "code": ALL}, "value"),
    State({"type": "rs-pm-row", "code": ALL}, "id"),
    State({"type": "rs-pm-lov-type", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-shared", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-ds", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-sql", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-lookup", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-static", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-cache", "k": ALL}, "value"),
    State({"type": "rs-pm-lov-maxrows", "k": ALL}, "value"),
    prevent_initial_call=True,
)
def handle_pm_modal_actions(
    sel_clicks: list[int | None] | None,
    new_clicks: list[int | None] | None,
    del_clicks: list[int | None] | None,
    autolayout_clicks: list[int | None] | None,
    row_vals: list[int | float | None] | None,
    span_vals: list[int | float | None] | None,
    apply_lov_clicks: list[int | None] | None,
    pmodal_drag_data: dict[str, Any] | None,
    modal_state: dict[str, Any] | None,
    detail: dict[str, Any] | None,
    new_field_vals: list[str | None] | None,
    new_op_vals: list[str | None] | None,
    label_ids: list[dict[str, Any]] | None,
    labels: list[str | None] | None,
    fcols: list[str | None] | None,
    ops: list[str | None] | None,
    dtypes: list[str | None] | None,
    ctypes: list[str | None] | None,
    vis_list: list[bool | None] | None,
    req_list: list[bool | None] | None,
    deftypes: list[str | None] | None,
    defvals: list[str | None] | None,
    orders: list[int | float | None] | None,
    row_ids: list[dict[str, Any]] | None,
    lov_types: list[str | None] | None,
    lov_shared_vals: list[str | None] | None,
    lov_ds_vals: list[str | None] | None,
    lov_sql_vals: list[str | None] | None,
    lov_lk_vals: list[str | None] | None,
    lov_static_vals: list[str | None] | None,
    lov_cache_vals: list[int | float | None] | None,
    lov_maxrow_vals: list[int | float | None] | None,
) -> tuple[Any, Any, Any]:
    """Xử lý chọn dòng, thêm/xóa tham số, tự xếp layout 12 cột và gán LOV trong Modal."""
    if not detail or not modal_state:
        raise PreventUpdate
    detail = _hydrate_detail(detail)
    if not detail:
        raise PreventUpdate
    trig = dash.callback_context.triggered_id
    triggered = dash.callback_context.triggered or []
    if not any(t.get("value") is not None for t in triggered):
        raise PreventUpdate

    is_drag = trig == "rs-pmodal-drag-store"
    if not is_drag and not isinstance(trig, dict):
        raise PreventUpdate

    kind = "rs-pmodal-drag" if is_drag else str(trig.get("type") or "")
    params = sync_studio_params_from_inputs(
        list(modal_state.get("params") or []),
        label_ids=label_ids,
        labels=labels,
        fcols=fcols,
        ops=ops,
        dtypes=dtypes,
        ctypes=ctypes,
        vis_list=vis_list,
        req_list=req_list,
        deftypes=deftypes,
        defvals=defvals,
        orders=orders,
        row_ids=row_ids,
        rows=row_vals,
        spans=span_vals,
    )
    editing_code = modal_state.get("editing_code")
    notifs: Any = dash.no_update
    ctx = get_current_ctx()

    if kind == "rs-pm-sel":
        if not any(sel_clicks or []):
            raise PreventUpdate
        editing_code = str(trig.get("code") or "")
    elif kind == "rs-pm-new-btn":
        if not any(new_clicks or []):
            raise PreventUpdate
        fcode = next((v for v in (new_field_vals or []) if v), None)
        if not fcode:
            return dash.no_update, dash.no_update, [toast_error("Vui lòng chọn trường trong Semantic Model.")]
        op_new = str(next((v for v in (new_op_vals or []) if v), "="))
        bundle = detail.get("model") or {}
        fld = next(
            (f for f in _visible_fields(bundle) if str(f.get("field_code") or "").upper() == str(fcode).upper()),
            None,
        )
        if fld is None:
            return dash.no_update, dash.no_update, [toast_error("Không tìm thấy trường trong mô hình.")]
        tmp_detail = dict(detail)
        tmp_detail["params"] = params
        added_detail, err = add_studio_param(tmp_detail, field_id=int(fld["id"]), operator=op_new)
        if err:
            return dash.no_update, dash.no_update, [toast_error(err)]
        params = auto_layout_studio_params(list(added_detail.get("params") or []))
        editing_code = str(params[-1]["code"])
    elif kind == "rs-pm-del":
        if not any(del_clicks or []):
            raise PreventUpdate
        del_code = str(trig.get("code") or "")
        params = [p for p in params if str(p.get("code") or "") != del_code]
        if editing_code == del_code:
            editing_code = str(params[0]["code"]) if params else None
    elif kind == "rs-pm-autolayout-btn":
        if not any(autolayout_clicks or []):
            raise PreventUpdate
        params = auto_layout_studio_params(params)
        notifs = [toast_success("Đã tự động xếp lại các tham số vào lưới 12 cột.")]
    elif kind == "rs-pm-apply-lov-btn":
        if not any(apply_lov_clicks or []):
            raise PreventUpdate
        if not editing_code:
            raise PreventUpdate
        ltype = next((v for v in (lov_types or []) if v), "NONE")
        s_val = next((v for v in (lov_shared_vals or []) if v not in (None, "")), None)
        ds_val = next((v for v in (lov_ds_vals or []) if v not in (None, "")), None)
        sql_val = next((v for v in (lov_sql_vals or []) if v is not None), None)
        lk_val = next((v for v in (lov_lk_vals or []) if v not in (None, "")), None)
        st_val = next((v for v in (lov_static_vals or []) if v is not None), None)
        c_val = next((int(v) for v in (lov_cache_vals or []) if v is not None), 300)
        m_val = next((int(v) for v in (lov_maxrow_vals or []) if v is not None), 5000)

        shared_meta: dict[str, Any] | None = None
        if str(ltype).upper() == "SHARED" and s_val and ctx is not None:
            from app.services.shared_lov import get_shared_lov

            s_res = get_shared_lov(ctx, int(s_val))
            if s_res.ok and s_res.data:
                shared_meta = {
                    "id": int(s_res.data["id"]),
                    "code": str(s_res.data["code"]),
                    "name": str(s_res.data["name"]),
                    "lov_type": str(s_res.data["lov_type"]),
                }
        updated_params, err_lov = apply_lov_to_studio_param(
            params,
            target_code=str(editing_code),
            lov_type=ltype,
            shared_lov_id=s_val,
            ds_id=ds_val,
            sql_text=sql_val,
            lookup_type=lk_val,
            static_text=st_val,
            cache_seconds=c_val,
            max_rows=m_val,
            shared_lov_meta=shared_meta,
        )
        if err_lov:
            return dash.no_update, dash.no_update, [toast_error(err_lov)]
        params = updated_params
        notifs = [toast_success(f"Đã áp dụng cấu hình LOV cho {editing_code}. Bấm Lưu Tham số & Layout để ghi DB.")]
    elif kind == "rs-pmodal-drag":
        if not isinstance(pmodal_drag_data, dict):
            raise PreventUpdate
        from_code = str(pmodal_drag_data.get("from_code") or "")
        to_code = str(pmodal_drag_data.get("to_code") or "") or None
        raw_row = pmodal_drag_data.get("to_row")
        to_row = int(raw_row) if raw_row not in (None, "") else None
        if not from_code or (not to_code and to_row is None):
            raise PreventUpdate
        params = reorder_studio_param_card(
            params,
            from_code=from_code,
            to_code=to_code,
            to_row=to_row,
        )
    elif kind in ("rs-pm-row", "rs-pm-span"):
        # Tránh vẽ lại khi mount lần đầu chưa đổi giá trị so với modal_state
        old_pairs = [
            (int(p.get("display_row") or 1), int(p.get("grid_span") or 6))
            for p in (modal_state.get("params") or [])
        ]
        new_pairs = [
            (int(p.get("display_row") or 1), int(p.get("grid_span") or 6))
            for p in params
        ]
        if old_pairs == new_pairs:
            raise PreventUpdate
    else:
        raise PreventUpdate

    new_state = {"editing_code": editing_code, "params": params}
    body = render_studio_params_modal_body(
        detail,
        params,
        editing_code=editing_code,
        ctx=ctx,
        is_editable=_is_detail_editable(detail),
    )
    return new_state, body, notifs


@callback(
    Output("rs-params-modal", "opened", allow_duplicate=True),
    Output("rs-draft-store", "data", allow_duplicate=True),
    Output("rs-settings-body", "children", allow_duplicate=True),
    Output("rs-status-wrap", "children", allow_duplicate=True),
    Output("rs-preview-filter-wrap", "children", allow_duplicate=True),
    Output("rs-studio-notif", "sendNotifications", allow_duplicate=True),
    Input("rs-pmodal-save-btn", "n_clicks"),
    State("rs-params-modal-store", "data"),
    State("rs-draft-store", "data"),
    State("rs-selection-store", "data"),
    State("rs-preview-store", "data"),
    State("rs-dirty-store", "data"),
    State({"type": "rs-pm-label", "code": ALL}, "id"),
    State({"type": "rs-pm-label", "code": ALL}, "value"),
    State({"type": "rs-pm-fcol", "code": ALL}, "value"),
    State({"type": "rs-pm-op", "code": ALL}, "value"),
    State({"type": "rs-pm-dtype", "code": ALL}, "value"),
    State({"type": "rs-pm-ctype", "code": ALL}, "value"),
    State({"type": "rs-pm-vis", "code": ALL}, "checked"),
    State({"type": "rs-pm-req", "code": ALL}, "checked"),
    State({"type": "rs-pm-deftype", "code": ALL}, "value"),
    State({"type": "rs-pm-defval", "code": ALL}, "value"),
    State({"type": "rs-pm-order", "code": ALL}, "value"),
    State({"type": "rs-pm-row", "code": ALL}, "id"),
    State({"type": "rs-pm-row", "code": ALL}, "value"),
    State({"type": "rs-pm-span", "code": ALL}, "value"),
    prevent_initial_call=True,
)
def handle_pm_save_all(
    save_clicks: int | None,
    modal_state: dict[str, Any] | None,
    raw_detail: dict[str, Any] | None,
    selection: dict[str, Any] | None,
    is_preview: bool | None,
    dirty: bool | None,
    label_ids: list[dict[str, Any]] | None,
    labels: list[str | None] | None,
    fcols: list[str | None] | None,
    ops: list[str | None] | None,
    dtypes: list[str | None] | None,
    ctypes: list[str | None] | None,
    vis_list: list[bool | None] | None,
    req_list: list[bool | None] | None,
    deftypes: list[str | None] | None,
    defvals: list[str | None] | None,
    orders: list[int | float | None] | None,
    row_ids: list[dict[str, Any]] | None,
    row_vals: list[int | float | None] | None,
    span_vals: list[int | float | None] | None,
) -> tuple[Any, Any, Any, Any, Any, list[Any]]:
    """Lưu toàn bộ cấu hình Tham số, LOV & Layout 12 cột từ Modal xuống DB."""
    detail = _hydrate_detail(raw_detail)
    if not save_clicks or not detail or not modal_state or not _is_detail_editable(detail):
        raise PreventUpdate
    params = sync_studio_params_from_inputs(
        list(modal_state.get("params") or []),
        label_ids=label_ids,
        labels=labels,
        fcols=fcols,
        ops=ops,
        dtypes=dtypes,
        ctypes=ctypes,
        vis_list=vis_list,
        req_list=req_list,
        deftypes=deftypes,
        defvals=defvals,
        orders=orders,
        row_ids=row_ids,
        rows=row_vals,
        spans=span_vals,
    )
    violations = compute_param_layout_violations(params)
    if violations:
        rows_txt = ", ".join(f"hàng {v['row']} ({v['total']}/12)" for v in violations)
        return (
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            dash.no_update,
            [toast_error(f"Layout vượt 12 cột ở {rows_txt}. Hãy bấm Tự xếp 12 cột trước khi lưu.")],
        )

    ctx = get_current_ctx()
    new_detail = copy.deepcopy(detail)
    new_detail["params"] = params
    if ctx is not None:
        version_id = int(new_detail["version"]["id"])
        row_version = int(new_detail["version"]["row_version"])
        res = save_studio_params(
            ctx,
            version_id,
            {
                "row_version": row_version,
                "params": [_param_payload_from_store(p) for p in params],
            },
        )
        if not res.ok:
            return (
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                dash.no_update,
                [toast_error(res.message or "Không lưu được cấu hình tham số.")],
            )
        data = res.data or {}
        new_detail["version"]["status"] = str(data.get("status") or "DRAFT")
        new_detail["version"]["row_version"] = int(data.get("row_version") or row_version + 1)
        if data.get("params") is not None:
            new_detail["params"] = list(data["params"])

    preview_wrap = render_preview_filter_bar(new_detail) if bool(is_preview) else dash.no_update
    return (
        False,
        _pack_draft_for_caller(new_detail, raw_detail),
        render_settings_panel(new_detail, selection, active_tab="report"),
        render_status_bar(new_detail, dirty=bool(dirty)),
        preview_wrap,
        [toast_success(f"Đã lưu {len(new_detail['params'])} tham số báo cáo, LOV & bố cục 12 cột.")],
    )
